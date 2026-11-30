"""Invitation and password-reset links: one use, expiry, revocation, organisation scope."""
import pytest

from app.db import Database


@pytest.fixture
def env(tmp_path):
    db = Database(tmp_path / "t.db")
    db.seed_default_plan()
    plan = db.default_plan()["id"]
    a = db.create_org("Acme", "acme", None, [plan], plan)
    b = db.create_org("Globex", "globex", None, [plan], plan)
    admin = db.create_user("admin@acme", "Admin", "old-hash", "admin", org_id=a["id"])
    return db, a, b, admin


def invite(db, org, admin, token="tok", **kw):
    return db.create_invite(token, "invite", org["id"], admin["id"], 3600, **kw)


def test_invite_creates_a_user_in_the_org_once(env):
    db, a, b, admin = env
    invite(db, a, admin, role="admin", display_name="Dana")
    assert db.open_invite("tok")["org_name"] == "Acme"
    result, user = db.accept_invite("tok", "pw-hash", "dana@acme")
    assert result == "ok" and user["org_id"] == a["id"] and user["role"] == "admin" and user["display_name"] == "Dana"
    assert db.accept_invite("tok", "pw-hash", "dana2@acme") == ("invalid", None)     # single use
    assert db.open_invite("tok") is None
    assert db.list_invites(a["id"]) == []


def test_taken_username_leaves_the_link_usable(env):
    db, a, b, admin = env
    invite(db, a, admin)
    assert db.accept_invite("tok", "h", "admin@acme") == ("username_taken", None)
    assert db.open_invite("tok") and db.accept_invite("tok", "h", "new@acme")[0] == "ok"


@pytest.mark.parametrize("break_it", ["expire", "revoke", "suspend"])
def test_expired_revoked_or_suspended_links_fail(env, break_it):
    db, a, b, admin = env
    inv = invite(db, a, admin)
    if break_it == "expire":
        db._exec("UPDATE invites SET expires_at = 0")
    elif break_it == "revoke":
        assert db.revoke_invite(inv["id"], a["id"])
    else:
        db.update_org(a["id"], {"status": "suspended"})
    assert db.open_invite("tok") is None
    assert db.accept_invite("tok", "h", "x@acme") == ("invalid", None)


def test_admins_only_see_and_revoke_their_own_orgs_invites(env):
    db, a, b, admin = env
    inv = invite(db, a, admin)
    assert [i["id"] for i in db.list_invites(a["id"])] == [inv["id"]]
    assert db.list_invites(b["id"]) == []
    assert db.revoke_invite(inv["id"], b["id"]) is None and db.open_invite("tok")


def test_reset_sets_password_ends_sessions_and_replaces_older_links(env):
    db, a, b, admin = env
    user = db.create_user("sam@acme", "Sam", "old", "user", org_id=a["id"])
    db.create_session("sess", user["id"], 3600, None, None)
    db.create_invite("first", "reset", a["id"], admin["id"], 3600, user_id=user["id"])
    db.create_invite("second", "reset", a["id"], admin["id"], 3600, user_id=user["id"])
    assert db.open_invite("first") is None                          # replaced by the newer link
    assert db.open_invite("second")["username"] == "sam@acme"
    result, u = db.accept_invite("second", "new-hash")
    assert result == "ok" and u["id"] == user["id"]
    assert db.password_hash(user["id"]) == "new-hash" and db.session_user("sess") is None
    assert db.accept_invite("second", "again") == ("invalid", None)


def test_reset_link_for_a_disabled_user_fails(env):
    db, a, b, admin = env
    user = db.create_user("sam@acme", "Sam", "old", "user", org_id=a["id"])
    db.create_invite("r", "reset", a["id"], admin["id"], 3600, user_id=user["id"])
    db.update_user(user["id"], {"disabled": 1})
    assert db.open_invite("r") is None and db.accept_invite("r", "h") == ("invalid", None)
    assert db.password_hash(user["id"]) == "old"
