"""Token caps: the plan catalogue (platform admins), per-user plans, limits and grants (each organisation's admins,
for their own users and among the plans their organisation may assign), and each user's own usage."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .. import audit
from ..auth import Admin, PlatformAdmin, User
from ..state import S
from .admin import member
from ..usage import UNLIMITED, period

router = APIRouter(tags=["usage"])

MAX_TOKENS = 10 ** 12


class PlanIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field("", max_length=300)
    monthly_tokens: int | None = Field(None, ge=0, le=MAX_TOKENS)   # None = unlimited
    is_default: bool = False        # the plan new organisations start on


class PlanPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=60)
    description: str | None = Field(None, max_length=300)
    monthly_tokens: int | None = Field(None, ge=0, le=MAX_TOKENS)
    is_default: bool | None = None


class LimitsIn(BaseModel):
    plan_id: str | None = None                                       # None = the default plan
    token_limit: int | None = Field(None, ge=UNLIMITED, le=MAX_TOKENS)  # None = plan's; -1 = unlimited


class GrantIn(BaseModel):
    tokens: int = Field(gt=0, le=MAX_TOKENS)
    note: str = Field("", max_length=200)


# ---------------------------------------------------------------- the user's own usage
@router.get("/api/usage")
def my_usage(user: User, s: S):
    return s.usage.status(user["id"])


# ---------------------------------------------------------------- plans an organisation may assign (its admins)
@router.get("/api/admin/plans")
def org_plans(me: Admin, s: S):
    return s.db.list_plans(me["org_id"])


# ---------------------------------------------------------------- the plan catalogue (platform admins)
@router.get("/api/platform/plans")
def list_plans(_: PlatformAdmin, s: S):
    return s.db.list_plans()


@router.post("/api/platform/plans", status_code=201)
def create_plan(body: PlanIn, me: PlatformAdmin, s: S, request: Request):
    if s.db.plan_name_taken(body.name):
        raise HTTPException(409, f"A plan named “{body.name}” already exists")
    plan = s.db.create_plan(body.model_dump())
    audit.record(s.db, request, me, "plan.created", target_type="plan", target_id=plan["id"], target_label=plan["name"],
                 monthly_tokens=plan["monthly_tokens"], default=bool(plan["is_default"]) or None, org_id=None)
    return plan


@router.patch("/api/platform/plans/{pid}")
def update_plan(pid: str, body: PlanPatch, me: PlatformAdmin, s: S, request: Request):
    if not (before := s.db.get_plan(pid)):
        raise HTTPException(404, "Plan not found")
    fields = body.model_dump(exclude_unset=True)
    if fields.get("name") and s.db.plan_name_taken(fields["name"], exclude=pid):
        raise HTTPException(409, f"A plan named “{fields['name']}” already exists")
    if fields.get("is_default") is False and before["is_default"]:
        raise HTTPException(400, "Make another plan the default instead")
    if "name" in fields and fields["name"] is None or "description" in fields and fields["description"] is None:
        raise HTTPException(422, "Name and description can't be empty")
    plan = s.db.update_plan(pid, fields)
    changes = {k: [before[k], plan[k]] for k in fields if before[k] != plan[k]}
    if changes:
        audit.record(s.db, request, me, "plan.updated", target_type="plan", target_id=pid, target_label=plan["name"],
                     changes=changes, org_id=None)
    return plan


@router.delete("/api/platform/plans/{pid}", status_code=204)
def delete_plan(pid: str, me: PlatformAdmin, s: S, request: Request):
    if not (plan := s.db.get_plan(pid)):
        raise HTTPException(404, "Plan not found")
    if plan["is_default"]:
        raise HTTPException(400, "The default plan can't be deleted; make another plan the default first")
    users = next((p["users"] for p in s.db.list_plans() if p["id"] == pid), 0)
    s.db.delete_plan(pid)
    audit.record(s.db, request, me, "plan.deleted", target_type="plan", target_id=pid, target_label=plan["name"],
                 users_moved_to_default=users or None, org_id=None)


# ---------------------------------------------------------------- per-user limits and grants (admin)
@router.put("/api/admin/users/{uid}/limits")
def set_limits(uid: str, body: LimitsIn, me: Admin, s: S, request: Request):
    before = member(s, uid, me)
    if body.plan_id and body.plan_id not in s.db.org_plan_ids(me["org_id"]):
        raise HTTPException(404, "Plan not found")
    user = s.db.update_user(uid, {"plan_id": body.plan_id, "token_limit": body.token_limit})
    changes = {k: [before[k], user[k]] for k in ("plan_id", "token_limit") if before[k] != user[k]}
    if changes:
        if "plan_id" in changes:
            changes["plan"] = [(s.db.get_plan(p) or {}).get("name", "default") for p in changes.pop("plan_id")]
        audit.record(s.db, request, me, "user.limits_changed", target_type="user", target_id=uid,
                     target_label=user["username"], changes=changes)
    return s.usage.status(uid)


@router.post("/api/admin/users/{uid}/grants", status_code=201)
def grant_tokens(uid: str, body: GrantIn, me: Admin, s: S, request: Request):
    user = member(s, uid, me)
    label = period()[2]
    s.db.add_grant(uid, label, body.tokens, body.note.strip(), me["id"])
    audit.record(s.db, request, me, "user.tokens_granted", target_type="user", target_id=uid,
                 target_label=user["username"], tokens=body.tokens, period=label, note=body.note.strip() or None)
    return s.usage.status(uid)
