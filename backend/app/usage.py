"""Token accounting and monthly caps.

Every model call made for a user is written to an append-only ledger (``usage_ledger``): chat replies (each
round of the tool loop), chat titles, image descriptions, long-chat summaries and API/IDE requests. Document
processing (OCR, embeddings for knowledge and code search) is not metered: it is triggered by uploads and
repository syncs, not by asking the model something, and charging for it would surprise people.

A user's monthly limit is resolved as:
    personal limit (users.token_limit; -1 = unlimited)  ── else ──  their plan's monthly_tokens (NULL = unlimited)
    + tokens an admin granted for this month (token_grants)

Enforcement is a hard stop with warnings: new chat messages and API requests are refused once the user has used
their limit (a reply already running finishes its current model call), and the UI warns from WARN_AT.
Periods are calendar months in the server's local time zone.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime

from .db import Database

log = logging.getLogger(__name__)

WARN_AT = 0.8
UNLIMITED = -1          # users.token_limit value meaning "no limit, whatever the plan says"


@dataclass(frozen=True)
class Bill:
    """Who a model call is charged to, and why."""
    user_id: str | None
    source: str                 # chat | title | vision | summary | api
    ref: str | None = None      # conversation id, API key id, …


class CapExceeded(Exception):
    def __init__(self, status: dict):
        self.status = status
        super().__init__(message(status))


def period(at: float | None = None) -> tuple[float, float, str]:
    """(start, end, "YYYY-MM") of the calendar month containing `at`, in local time."""
    d = datetime.fromtimestamp(at if at is not None else time.time()).astimezone()
    start = d.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    return start.timestamp(), end.timestamp(), start.strftime("%Y-%m")


def estimate_tokens(chars: int) -> int:
    return chars // 3 + 1 if chars else 0


def message(status: dict) -> str:
    reset = datetime.fromtimestamp(status["period_end"]).strftime("%-d %b")
    if status.get("blocked_by") == "org":
        return (f"Your organisation has used its monthly budget of {status['org']['budget']:,} tokens. It resets on "
                f"{reset}; your administrator can contact us to raise it.")
    return (f"You've used your monthly limit of {status['limit']:,} tokens. It resets on {reset}; "
            "an admin can add tokens before then.")


def _state(used: int, limit: int | None) -> tuple[str, float | None]:
    if limit is None:
        return "ok", None
    pct = used / limit if limit > 0 else 1.0
    return ("blocked" if used >= limit else "warn" if pct >= WARN_AT else "ok"), pct


class UsageService:
    def __init__(self, db: Database):
        self.db = db

    # ---------------------------------------------------------------- recording
    def record(self, bill: Bill | None, model_id: str | None, prompt: int, completion: int,
               estimated: bool = False) -> None:
        """Write one model call to the ledger. Never raises: accounting must not break a reply."""
        if bill is None or (prompt <= 0 and completion <= 0):
            return
        try:
            self.db.add_usage({"ts": time.time(), "user_id": bill.user_id, "source": bill.source, "model_id": model_id,
                               "prompt_tokens": max(0, int(prompt)), "completion_tokens": max(0, int(completion)),
                               "estimated": int(estimated), "ref": bill.ref})
        except Exception:   # accounting must never break a reply
            log.exception("could not record usage for %s", bill)

    # ---------------------------------------------------------------- limits
    @staticmethod
    def base_limit(user: dict, plan: dict | None) -> int | None:
        """The user's monthly limit before grants; None = unlimited. `plan` is their plan or the default plan."""
        if user.get("token_limit") is not None:
            return None if user["token_limit"] == UNLIMITED else int(user["token_limit"])
        return None if not plan or plan["monthly_tokens"] is None else int(plan["monthly_tokens"])

    def _status(self, user: dict, used: int, granted: int, plan: dict | None, org: dict | None, org_used: int,
                start: float, end: float, label: str) -> dict:
        base = self.base_limit(user, plan)
        limit = None if base is None else base + granted
        state, pct = _state(used, limit)
        org_budget = org.get("token_budget") if org else None
        org_state, org_pct = _state(org_used, org_budget)
        rank = {"ok": 0, "warn": 1, "blocked": 2}
        worst = max(state, org_state, key=rank.__getitem__)
        blocked_by = None if worst != "blocked" else "user" if state == "blocked" else "org"
        return {"period": label, "period_start": start, "period_end": end, "used": used, "limit": limit,
                "base_limit": base, "granted": granted,
                "remaining": None if limit is None else max(0, limit - used),
                "percent": None if pct is None else round(pct * 100, 1), "state": worst, "blocked_by": blocked_by,
                "plan": {"id": plan["id"], "name": plan["name"]} if plan else None,
                "personal_limit": user.get("token_limit"),
                "org": None if not org else {"id": org["id"], "name": org["name"], "budget": org_budget,
                                             "used": org_used, "state": org_state,
                                             "percent": None if org_pct is None else round(org_pct * 100, 1)}}

    def _plan_for(self, user: dict, org: dict | None, plans: dict[str, dict] | None = None) -> dict | None:
        """The user's plan, else their organisation's default plan."""
        get = (lambda pid: plans.get(pid) if pid else None) if plans is not None else self.db.get_plan
        return get(user.get("plan_id")) or get((org or {}).get("default_plan_id"))

    def status(self, uid: str) -> dict:
        user = self.db.get_user(uid) or {"id": uid}
        org = self.db.get_org(user.get("org_id"))
        start, end, label = period()
        return self._status(user, self.db.used_since(uid, start), self.db.granted(uid, label),
                            self._plan_for(user, org), org,
                            self.db.org_used_since(org["id"], start) if org else 0, start, end, label)

    def statuses(self, users: list[dict]) -> dict[str, dict]:
        """Status for many users with a handful of queries (admin user lists)."""
        start, end, label = period()
        used, granted = self.db.used_since_by_user(start), self.db.granted_by_user(label)
        plans = {p["id"]: p for p in self.db.list_plans()}
        orgs = {o["id"]: o for o in self.db.list_orgs()}
        org_used = self.db.org_used_since_all(start)
        out = {}
        for u in users:
            org = orgs.get(u.get("org_id"))
            out[u["id"]] = self._status(u, used.get(u["id"], 0), granted.get(u["id"], 0), self._plan_for(u, org, plans),
                                        org, org_used.get(u.get("org_id"), 0), start, end, label)
        return out

    def org_status(self, oid: str) -> dict:
        org = self.db.get_org(oid) or {}
        start, end, label = period()
        used = self.db.org_used_since(oid, start)
        state, pct = _state(used, org.get("token_budget"))
        return {"period": label, "period_start": start, "period_end": end, "used": used,
                "budget": org.get("token_budget"), "state": state, "percent": None if pct is None else round(pct * 100, 1)}

    def check(self, uid: str) -> dict:
        """The user's status; raises CapExceeded when they have no tokens left this month."""
        st = self.status(uid)
        if st["state"] == "blocked":
            raise CapExceeded(st)
        return st

    def blocked(self, uid: str) -> bool:
        return self.status(uid)["state"] == "blocked"
