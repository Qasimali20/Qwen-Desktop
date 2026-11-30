"""Platform administration: customer organisations, their budgets and plans, platform-wide activity and health.

Only platform admins (users.platform_admin) reach these routes. Organisation admins manage their own users, limits,
connectors and team content under /api/admin, always within their organisation.
"""
from __future__ import annotations

import asyncio
import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .. import audit, auth, health
from ..auth import PlatformAdmin
from ..prompts import seed_defaults
from ..state import S
from .admin import USERNAME

router = APIRouter(prefix="/api/platform", tags=["platform"])

MAX_TOKENS = 10 ** 13
SLUG = r"^[a-z0-9][a-z0-9-]{1,40}$"


class FirstAdmin(BaseModel):
    username: str = Field(pattern=USERNAME)
    display_name: str = Field(min_length=1, max_length=80)
    password: str = Field(max_length=256)


class OrgIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str | None = Field(None, pattern=SLUG)
    token_budget: int | None = Field(None, ge=0, le=MAX_TOKENS)     # None = unlimited
    plan_ids: list[str] = Field(min_length=1, max_length=50)
    default_plan_id: str
    admin: FirstAdmin


class OrgPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    status: Literal["active", "suspended"] | None = None
    token_budget: int | None = Field(None, ge=0, le=MAX_TOKENS)     # explicit null = unlimited
    plan_ids: list[str] | None = Field(None, min_length=1, max_length=50)
    default_plan_id: str | None = None


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "org"


def _unique_slug(s, base: str) -> str:
    slug, n = base, 2
    while s.db.org_slug_taken(slug):
        slug, n = f"{base[:36]}-{n}", n + 1
    return slug


def _check_plans(s, plan_ids: list[str], default_plan_id: str) -> None:
    known = {p["id"] for p in s.db.list_plans()}
    if unknown := set(plan_ids) - known:
        raise HTTPException(404, f"Unknown plan(s): {', '.join(sorted(unknown))}")
    if default_plan_id not in plan_ids:
        raise HTTPException(400, "The default plan must be one of the organisation's plans")


def _public(s, org: dict) -> dict:
    return {**org, "plan_ids": s.db.org_plan_ids(org["id"]), "usage": s.usage.org_status(org["id"])}


def _org(s, oid: str) -> dict:
    if not (org := s.db.get_org(oid)):
        raise HTTPException(404, "Organisation not found")
    return org


@router.get("/orgs")
def list_orgs(_: PlatformAdmin, s: S):
    return [_public(s, o) for o in s.db.list_orgs()]


@router.post("/orgs", status_code=201)
async def create_org(body: OrgIn, me: PlatformAdmin, s: S, request: Request):
    _check_plans(s, body.plan_ids, body.default_plan_id)
    auth.validate_password(body.admin.password)
    if s.db.get_user_auth(body.admin.username):
        raise HTTPException(409, "That username is taken; try another (e.g. an email address)")
    slug = body.slug or _unique_slug(s, _slugify(body.name))
    if s.db.org_slug_taken(slug):
        raise HTTPException(409, f"The short name “{slug}” is taken")
    pw = await asyncio.to_thread(auth.hash_password, body.admin.password)
    org = s.db.create_org(body.name.strip(), slug, body.token_budget, body.plan_ids, body.default_plan_id)
    admin = s.db.create_user(body.admin.username, body.admin.display_name.strip(), pw, "admin", org_id=org["id"])
    seed_defaults(s.db, org["id"])
    audit.record(s.db, request, me, "org.created", target_type="org", target_id=org["id"], target_label=org["name"],
                 org_id=None, budget=org["token_budget"], admin=admin["username"])
    # In the customer's own log; the operator's account name isn't theirs to see.
    audit.record(s.db, request, None, "user.created", target_type="user", target_id=admin["id"],
                 target_label=admin["username"], org_id=org["id"], role="admin", actor_name="Platform administrator")
    return _public(s, org)


@router.patch("/orgs/{oid}")
def update_org(oid: str, body: OrgPatch, me: PlatformAdmin, s: S, request: Request):
    before = _org(s, oid)
    sent = body.model_dump(exclude_unset=True)
    if sent.get("name") is None and "name" in sent or sent.get("status") is None and "status" in sent:
        raise HTTPException(422, "Name and status can't be empty")
    if oid == me["org_id"] and sent.get("status") == "suspended":
        raise HTTPException(400, "You can't suspend your own organisation")
    plan_ids = sent.pop("plan_ids", None)
    if plan_ids is not None or "default_plan_id" in sent:
        _check_plans(s, plan_ids if plan_ids is not None else s.db.org_plan_ids(oid),
                     sent.get("default_plan_id") or before["default_plan_id"])
    org = s.db.update_org(oid, {k: (v.strip() if k == "name" else v) for k, v in sent.items()}, plan_ids)
    if sent.get("status") == "suspended" and before["status"] != "suspended":
        s.db.delete_org_sessions(oid)        # signed out everywhere, at once; API keys stop working too
    changes = {k: [before[k], org[k]] for k in sent if before[k] != org[k]}
    if plan_ids is not None:
        changes["plans"] = len(plan_ids)
    if changes:
        action = ("org.suspended" if org["status"] == "suspended" and before["status"] != "suspended"
                  else "org.reactivated" if org["status"] == "active" and before["status"] == "suspended" else "org.updated")
        audit.record(s.db, request, me, action, target_type="org", target_id=oid, target_label=org["name"],
                     org_id=None, changes=changes)
    return _public(s, org)


@router.get("/activity")
def activity(_: PlatformAdmin, s: S, limit: int = 100, before: int | None = None, category: str | None = None,
             q: str | None = None):
    limit = max(1, min(limit, 500))
    items = s.db.list_audit(limit=limit + 1, before=before, category=category or None, q=(q or "").strip()[:100] or None,
                            everything=True)
    orgs = {o["id"]: o["name"] for o in s.db.list_orgs()}
    for it in items:
        it["org_name"] = orgs.get(it["org_id"]) if it["org_id"] else None
    return {"items": items[:limit], "next": items[limit - 1]["id"] if len(items) > limit else None}


@router.get("/health")
async def health_report(_: PlatformAdmin, s: S):
    return await health.report(s)
