"""Invitation and password-reset links.

An organisation admin creates a one-time link and sends it any way they like (no email server needed): the person
opens it, chooses their own password and is signed in. Admins never handle anyone's password.

    invite  /join/<token>   7 days   creates an account in the admin's organisation, with the role chosen
    reset   /reset/<token>  24 hours sets a new password for one existing user and signs them out everywhere

Only a SHA-256 of each token is stored; the token is returned once, to the admin who created the link. Links work
exactly once (accepting is a single IMMEDIATE transaction), can be revoked, and stop working when the organisation
is suspended.
"""
from __future__ import annotations

import asyncio
import hashlib
import secrets
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .. import audit, auth
from ..auth import Admin
from ..state import S
from .admin import USERNAME, member

router = APIRouter(tags=["invites"])

INVITE_TTL_S = 7 * 86_400
RESET_TTL_S = 24 * 3600
INVALID = "This link is invalid, has expired or has already been used. Ask your administrator for a new one."


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class InviteIn(BaseModel):
    role: Literal["admin", "user"] = "user"
    display_name: str | None = Field(None, max_length=80)
    note: str = Field("", max_length=200)


class AcceptIn(BaseModel):
    password: str = Field(max_length=256)
    username: str | None = Field(None, pattern=USERNAME)          # invitations only
    display_name: str | None = Field(None, min_length=1, max_length=80)


# ---------------------------------------------------------------- admins
@router.post("/api/admin/invites", status_code=201)
def create_invite(body: InviteIn, me: Admin, s: S, request: Request):
    token = secrets.token_urlsafe(32)
    inv = s.db.create_invite(_hash(token), "invite", me["org_id"], me["id"], INVITE_TTL_S, role=body.role,
                             display_name=(body.display_name or "").strip() or None, note=body.note.strip())
    audit.record(s.db, request, me, "invite.created", target_type="invite", target_id=inv["id"],
                 target_label=inv["display_name"] or "new member", role=body.role)
    return {**inv, "token": token}           # the only time the token is returned


@router.get("/api/admin/invites")
def list_invites(me: Admin, s: S):
    return s.db.list_invites(me["org_id"])


@router.delete("/api/admin/invites/{iid}", status_code=204)
def revoke_invite(iid: str, me: Admin, s: S, request: Request):
    if not (inv := s.db.revoke_invite(iid, me["org_id"])):
        raise HTTPException(404, "Invitation not found")
    audit.record(s.db, request, me, "invite.revoked", target_type="invite", target_id=iid,
                 target_label=inv["display_name"] or "new member")


@router.post("/api/admin/users/{uid}/reset-link", status_code=201)
def create_reset_link(uid: str, me: Admin, s: S, request: Request):
    user = member(s, uid, me)
    if user["disabled"]:
        raise HTTPException(400, "Enable the account first")
    token = secrets.token_urlsafe(32)
    inv = s.db.create_invite(_hash(token), "reset", me["org_id"], me["id"], RESET_TTL_S, user_id=uid)
    audit.record(s.db, request, me, "user.reset_link_created", target_type="user", target_id=uid,
                 target_label=user["username"])
    return {**inv, "token": token}


# ---------------------------------------------------------------- the person opening the link (not signed in)
def _open(s, request: Request, token: str) -> dict:
    ip = request.client.host if request.client else "?"
    s.throttle.check(f"ip:{ip}")
    inv = s.db.open_invite(_hash(token))
    if not inv:
        s.throttle.fail(f"ip:{ip}")
        raise HTTPException(404, INVALID)
    return inv


@router.get("/api/invites/{token}")
def view_link(token: str, s: S, request: Request):
    inv = _open(s, request, token)
    return {"kind": inv["kind"], "org_name": inv["org_name"], "role": inv["role"], "display_name": inv["display_name"],
            "username": inv["username"] if inv["kind"] == "reset" else None, "expires_at": inv["expires_at"]}


@router.post("/api/invites/{token}/accept")
async def accept_link(token: str, body: AcceptIn, s: S, request: Request, response: Response):
    inv = _open(s, request, token)
    auth.validate_password(body.password)
    if inv["kind"] == "invite" and not body.username:
        raise HTTPException(422, "Choose a username")
    pw = await asyncio.to_thread(auth.hash_password, body.password)
    result, user = s.db.accept_invite(_hash(token), pw, body.username, (body.display_name or "").strip() or None)
    if result == "username_taken":
        raise HTTPException(409, "That username is taken; try another (e.g. your email address)")
    if result != "ok":
        raise HTTPException(404, INVALID)
    if inv["kind"] == "invite":
        audit.record(s.db, request, user, "user.joined", target_type="user", target_id=user["id"],
                     target_label=user["username"], role=user["role"], invite=inv["id"])
    else:
        audit.record(s.db, request, user, "auth.password_reset", target_type="user", target_id=user["id"],
                     target_label=user["username"])
    user = auth.start_session(s.db, request, response, user["id"])
    org = s.db.get_org(user["org_id"])
    return {**user, "org": {"id": org["id"], "name": org["name"]}}
