"""Multi-tenancy: nothing shared "with the team" ever crosses an organisation boundary, budgets apply per
organisation, and the one-time migration puts pre-tenancy data into the first organisation."""
import pytest

from app.db import Database
from app.usage import Bill, CapExceeded, UsageService


@pytest.fixture
def two_orgs(tmp_path):
    db = Database(tmp_path / "t.db")
    db.seed_default_plan()
    plan = db.default_plan()["id"]
    a = db.create_org("Acme", "acme", None, [plan], plan)
    b = db.create_org("Globex", "globex", None, [plan], plan)
    ua = db.create_user("alice@acme", "Alice", "x", "admin", org_id=a["id"])
    ua2 = db.create_user("arnold@acme", "Arnold", "x", "user", org_id=a["id"])
    ub = db.create_user("bob@globex", "Bob", "x", "admin", org_id=b["id"])
    return db, a, b, ua, ua2, ub


def test_team_projects_stay_inside_the_org(two_orgs):
    db, a, b, ua, ua2, ub = two_orgs
    p = db.create_project(ua["id"], "Acme roadmap", team_access="edit")
    assert p["org_id"] == a["id"]
    assert db.get_project(p["id"], ua2["id"])                       # same org: visible
    assert db.get_project(p["id"], ub["id"]) is None                # other org: not even confirmed
    assert p["id"] not in [x["id"] for x in db.list_projects(ub["id"])]


def test_team_shortcuts_and_skills_are_per_org(two_orgs):
    db, a, b, ua, ua2, ub = two_orgs
    pa = db.create_prompt(None, a["id"], "review", "Review", "", "Review this")
    db.create_prompt(None, b["id"], "review", "Review", "", "Globex review")    # same command, other org: allowed
    assert [p["body"] for p in db.list_prompts(ua2["id"]) if p["command"] == "review"] == ["Review this"]
    assert [p["body"] for p in db.list_prompts(ub["id"]) if p["command"] == "review"] == ["Globex review"]
    assert db.get_prompt(pa["id"], ub["id"]) is None
    assert db.prompt_command_taken(None, a["id"], "review") and not db.prompt_command_taken(None, a["id"], "other")

    sk = db.create_skill(None, a["id"], "triage", "Triage", "How we triage bugs here", "x" * 30)
    assert db.get_skill(sk["id"], ua2["id"]) and db.get_skill(sk["id"], ub["id"]) is None
    assert sk["id"] not in [x["id"] for x in db.list_skills(ub["id"])]
    assert not db.skill_name_taken(None, b["id"], "triage")         # Globex can have its own 'triage'


def test_connectors_are_per_org(two_orgs):
    db, a, b, ua, ua2, ub = two_orgs
    fields = {"name": "jira", "label": "Jira", "description": "", "url": "https://x/mcp", "transport": "http",
              "headers": {}, "enabled": 1, "status": "ok", "error": None, "checked_at": None,
              "tool_list": [], "disabled_tools": [], "org_id": a["id"]}
    srv = db.create_mcp_server(fields, ua["id"])
    assert [s["id"] for s in db.list_mcp_servers(a["id"])] == [srv["id"]]
    assert db.list_mcp_servers(b["id"]) == []
    assert db.get_mcp_server(srv["id"], b["id"]) is None


def test_shared_chat_files_only_for_the_sharers_org(two_orgs):
    db, a, b, ua, ua2, ub = two_orgs
    conv = db.create_conversation(ua["id"], None, None)
    att = db.add_attachment({"id": "att1", "user_id": ua["id"], "project_id": None, "filename": "x.txt",
                             "mime": "text/plain", "kind": "document", "size": 1, "path": "/tmp/x", "text": "x", "meta": {}})
    db.add_message(conv["id"], "user", "see file", attachment_ids=[att["id"]])
    db.save_share("share-token", conv["id"], ua["id"], "Shared", db.messages(conv["id"]))
    assert db.shared_attachment(att["id"], ua2["id"])
    assert not db.shared_attachment(att["id"], ub["id"])


def test_admin_lists_are_per_org(two_orgs):
    db, a, b, ua, ua2, ub = two_orgs
    assert {u["username"] for u in db.list_users(a["id"])} == {"alice@acme", "arnold@acme"}
    assert {u["username"] for u in db.list_users(b["id"])} == {"bob@globex"}
    ka = db.create_api_key(ua2["id"], "laptop", "qd-abc", "hash-a")
    db.create_api_key(ub["id"], "ci", "qd-def", "hash-b")
    assert [k["id"] for k in db.list_api_keys(org_id=a["id"])] == [ka["id"]]
    assert not db.revoke_api_key(ka["id"], org_id=b["id"])          # Globex admin can't revoke an Acme key
    assert db.revoke_api_key(ka["id"], org_id=a["id"])


def test_activity_is_per_org_and_platform_sees_all(two_orgs):
    db, a, b, ua, ua2, ub = two_orgs
    db.add_audit({"actor_id": ua["id"], "actor_name": "alice", "action": "user.created", "org_id": a["id"], "details": {}})
    db.add_audit({"actor_id": ub["id"], "actor_name": "bob", "action": "user.created", "org_id": b["id"], "details": {}})
    db.add_audit({"actor_id": None, "actor_name": "root", "action": "org.created", "org_id": None, "details": {}})
    assert [e["actor_name"] for e in db.list_audit(org_id=a["id"])] == ["alice"]
    assert len(db.list_audit(everything=True)) == 3


def test_usage_is_attributed_to_the_org_and_budgets_block(two_orgs):
    db, a, b, ua, ua2, ub = two_orgs
    svc = UsageService(db)
    db.update_org(a["id"], {"token_budget": 1000})
    svc.record(Bill(ua["id"], "chat"), "m", 600, 0)
    svc.record(Bill(ua2["id"], "chat"), "m", 300, 0)
    svc.record(Bill(ub["id"], "chat"), "m", 50_000, 0)               # Globex usage never counts against Acme
    st = svc.status(ua2["id"])
    assert st["org"]["used"] == 900 and st["state"] == "warn" and st["used"] == 300
    svc.record(Bill(ua["id"], "chat"), "m", 100, 0)
    with pytest.raises(CapExceeded) as e:
        svc.check(ua2["id"])                                         # Arnold blocked by the org, not his own limit
    assert e.value.status["blocked_by"] == "org" and "organisation has used its monthly budget" in str(e.value)
    assert svc.status(ub["id"])["state"] == "ok"
    assert db.usage(0, a["id"])["by_source"][0]["prompt_tokens"] == 1000
    # the ledger keeps the org even if the user is deleted later
    db.delete_user(ua2["id"])
    assert db.org_used_since(a["id"], 0) == 1000


def test_plans_an_org_may_assign(two_orgs):
    db, a, b, ua, ua2, ub = two_orgs
    pro = db.create_plan({"name": "Pro", "monthly_tokens": 5_000_000})
    db.update_org(a["id"], {}, [a["default_plan_id"], pro["id"]])
    assert {p["name"] for p in db.list_plans(a["id"])} == {"Unlimited", "Pro"}
    assert {p["name"] for p in db.list_plans(b["id"])} == {"Unlimited"}
    db.update_user(ua2["id"], {"plan_id": pro["id"]})
    db.update_org(a["id"], {}, [a["default_plan_id"]])                # Pro withdrawn from Acme
    assert db.get_user(ua2["id"])["plan_id"] is None                 # back on Acme's default


def test_suspended_org_loses_sessions_and_keys(two_orgs):
    db, a, b, ua, ua2, ub = two_orgs
    db.create_session("tok-a", ua2["id"], 3600, "1.1.1.1", "ua")
    db.create_api_key(ua2["id"], "k", "qd-x", "hash-x")
    assert db.session_user("tok-a") and db.api_key_user("hash-x")
    db.update_org(a["id"], {"status": "suspended"})
    assert db.session_user("tok-a") is None and db.api_key_user("hash-x") is None
    db.update_org(a["id"], {"status": "active"})
    assert db.session_user("tok-a")


def test_pre_tenancy_data_moves_into_the_first_org(tmp_path):
    path = tmp_path / "old.db"
    db = Database(path)
    db.seed_default_plan()
    admin = db.create_user("admin", "Admin", "x", "admin")
    user = db.create_user("sam", "Sam", "x", "user")
    p = db.create_project(user["id"], "P", team_access="view")
    db.create_prompt(None, admin["org_id"], "review", "R", "", "b")
    # Simulate data written before organisations existed.
    db._c.executescript("UPDATE users SET org_id = NULL, platform_admin = 0; UPDATE projects SET org_id = NULL; "
                        "UPDATE prompts SET org_id = NULL; DELETE FROM org_plans; DELETE FROM organizations;")
    db = Database(path)                                              # next start migrates
    org = db.first_org_id()
    assert org and db.get_org(org)["name"] == "Default organisation"
    assert {u["org_id"] for u in db.list_users()} == {org}
    assert db.get_user(admin["id"])["platform_admin"] == 1 and db.get_user(user["id"])["platform_admin"] == 0
    assert db.get_project(p["id"])["org_id"] == org
    assert [x["org_id"] for x in db.list_prompts(user["id"])] == [org]
    Database(path)                                                   # idempotent on the next start
    assert len(db.list_orgs()) == 1
