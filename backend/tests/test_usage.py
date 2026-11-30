"""Token accounting and monthly caps."""
from datetime import datetime

import pytest

from app.db import Database
from app.usage import UNLIMITED, Bill, CapExceeded, UsageService, period


@pytest.fixture
def env(tmp_path):
    db = Database(tmp_path / "t.db")
    db.seed_default_plan()
    uid = db.create_user("u1", "U", "x")["id"]
    return db, UsageService(db), uid


def use(svc, uid, n, source="chat"):
    svc.record(Bill(uid, source, "c1"), "m", n // 2, n - n // 2)


# ---------------------------------------------------------------- periods
def test_period_is_the_calendar_month():
    start, end, label = period(datetime(2026, 11, 30, 23, 59).timestamp())
    assert label == "2026-11"
    assert datetime.fromtimestamp(start) == datetime(2026, 11, 1)
    assert datetime.fromtimestamp(end) == datetime(2026, 12, 1)


def test_period_rolls_over_the_year():
    _, end, label = period(datetime(2026, 12, 15).timestamp())
    assert label == "2026-12" and datetime.fromtimestamp(end) == datetime(2027, 1, 1)


# ---------------------------------------------------------------- limits
def test_default_plan_is_unlimited(env):
    db, svc, uid = env
    use(svc, uid, 10_000_000)
    st = svc.check(uid)
    assert st["limit"] is None and st["state"] == "ok" and st["used"] == 10_000_000
    assert st["plan"]["name"] == "Unlimited"


def test_plan_limit_warn_and_block(env):
    db, svc, uid = env
    starter = db.create_plan({"name": "Starter", "monthly_tokens": 1000})
    db.update_user(uid, {"plan_id": starter["id"]})
    use(svc, uid, 799)
    assert svc.status(uid)["state"] == "ok"
    use(svc, uid, 1)
    assert svc.status(uid)["state"] == "warn" and svc.status(uid)["percent"] == 80.0
    use(svc, uid, 200)
    with pytest.raises(CapExceeded) as e:
        svc.check(uid)
    assert e.value.status["remaining"] == 0 and "monthly limit of 1,000 tokens" in str(e.value)


def test_personal_limit_overrides_plan_and_minus_one_is_unlimited(env):
    db, svc, uid = env
    starter = db.create_plan({"name": "Starter", "monthly_tokens": 1000})
    db.update_user(uid, {"plan_id": starter["id"], "token_limit": 5000})
    use(svc, uid, 2000)
    assert svc.status(uid)["limit"] == 5000 and svc.status(uid)["state"] == "ok"
    db.update_user(uid, {"token_limit": UNLIMITED})
    assert svc.status(uid)["limit"] is None


def test_grants_raise_this_months_limit_only(env):
    db, svc, uid = env
    db.update_user(uid, {"token_limit": 1000})
    use(svc, uid, 1000)
    assert svc.blocked(uid)
    db.add_grant(uid, period()[2], 500, "deadline week", uid)
    db.add_grant(uid, "1999-01", 10_000, "old", uid)           # another month: ignored
    st = svc.status(uid)
    assert st["limit"] == 1500 and st["granted"] == 500 and st["state"] == "ok" and st["remaining"] == 500


def test_only_this_months_usage_counts(env):
    db, svc, uid = env
    db.update_user(uid, {"token_limit": 1000})
    db.add_usage({"ts": period()[0] - 60, "user_id": uid, "source": "chat", "model_id": "m",
                  "prompt_tokens": 5000, "completion_tokens": 0, "estimated": 0, "ref": None})
    assert svc.status(uid)["used"] == 0


def test_bulk_statuses_match_single(env):
    db, svc, uid = env
    other = db.create_user("u2", "V", "x")["id"]
    pro = db.create_plan({"name": "Pro", "monthly_tokens": 10_000})
    db.update_user(other, {"plan_id": pro["id"]})
    use(svc, uid, 300)
    use(svc, other, 9000)
    bulk = svc.statuses(db.list_users())
    for u in (uid, other):
        single = svc.status(u)
        assert {k: bulk[u][k] for k in ("used", "limit", "state", "plan")} == \
               {k: single[k] for k in ("used", "limit", "state", "plan")}
    assert bulk[other]["state"] == "warn"


# ---------------------------------------------------------------- ledger
def test_deleting_a_chat_does_not_reduce_usage(env):
    db, svc, uid = env
    conv = db.create_conversation(uid, None, None)
    db.add_message(conv["id"], "user", "hi")
    svc.record(Bill(uid, "chat", conv["id"]), "m", 400, 100)
    db.delete_conversation(conv["id"])
    assert svc.status(uid)["used"] == 500


def test_record_ignores_unbilled_and_empty_calls(env):
    db, svc, uid = env
    svc.record(None, "m", 100, 100)
    svc.record(Bill(uid, "chat"), "m", 0, 0)
    assert svc.status(uid)["used"] == 0


def test_backfill_copies_history_once(env):
    db, svc, uid = env
    conv = db.create_conversation(uid, None, None)
    db.add_message(conv["id"], "assistant", "a", usage={"prompt_tokens": 70, "completion_tokens": 30})
    db.log_api_usage(None, uid, "m", "/chat/completions", 200, 10, 5, 0.1)
    db.log_api_usage(None, uid, "m", "/chat/completions", 500, 999, 999, 0.1)   # failed: not counted
    assert db.backfill_ledger() == 2
    assert db.backfill_ledger() == 0                                             # the other process skips
    assert svc.status(uid)["used"] == 115


def test_stopped_stream_is_estimated_not_free():
    from app.llm import LLMClient
    calls = []
    client = LLMClient.__new__(LLMClient)
    client.meter = lambda *a: calls.append(a)

    class M:
        id = "m"
    msgs = [{"role": "user", "content": "x" * 3000}]
    client._charge(Bill("u", "chat"), M, None, msgs, 300)                          # no usage report
    client._charge(Bill("u", "chat"), M, {"prompt_tokens": 50, "completion_tokens": 7}, msgs, 300)
    client._charge(Bill("u", "chat"), M, None, msgs, 0)                            # nothing came back: free
    assert calls[0][4] is True and calls[0][2] > 1000 and calls[0][3] == 101
    assert calls[1] == (Bill("u", "chat"), "m", 50, 7, False)
    assert len(calls) == 2


# ---------------------------------------------------------------- plans
def test_deleting_a_plan_moves_users_to_their_orgs_default(env):
    db, svc, uid = env
    org = db.get_org(db.get_user(uid)["org_id"])
    unlimited = org["default_plan_id"]
    pro = db.create_plan({"name": "Pro", "monthly_tokens": 5000, "is_default": True})
    assert [p["name"] for p in db.list_plans() if p["is_default"]] == ["Pro"]     # one catalogue default
    team = db.create_plan({"name": "Team", "monthly_tokens": 100})
    db.update_org(org["id"], {}, [unlimited, team["id"]])
    db.update_user(uid, {"plan_id": team["id"]})
    db.delete_plan(team["id"])
    assert db.get_user(uid)["plan_id"] is None
    assert svc.status(uid)["plan"]["id"] == unlimited and svc.status(uid)["limit"] is None
    db.delete_plan(pro["id"])                                                       # the catalogue default: refused
    assert db.get_plan(pro["id"])


def test_deleting_an_orgs_default_plan_falls_back_to_the_catalogue_default(env):
    db, svc, uid = env
    starter = db.create_plan({"name": "Starter", "monthly_tokens": 700})
    oid = db.get_user(uid)["org_id"]
    db.update_org(oid, {"default_plan_id": starter["id"]}, [starter["id"]])
    assert svc.status(uid)["limit"] == 700
    db.delete_plan(starter["id"])
    org = db.get_org(oid)
    assert org["default_plan_id"] == db.default_plan()["id"]
    assert org["default_plan_id"] in db.org_plan_ids(oid)
    assert svc.status(uid)["limit"] is None


def test_seed_runs_once(env):
    db, _, _ = env
    db.seed_default_plan()
    assert len(db.list_plans()) == 1
