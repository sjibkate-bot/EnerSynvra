"""Pollution Control Board consents and other statutory permissions for a plant.

Consent to Establish (CTE) before building, Consent to Operate (CTO) before running and its renewals, hazardous waste
authorisation, groundwater NOC. Each is tracked with where it stands and how long it is valid, so the renewal starts in
time: a CTO that lapses means the plant runs without consent. The signed consent itself is kept in the project's
documents as a statutory approval.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

TYPES = {"cte": "Consent to Establish (CTE)", "cto": "Consent to Operate (CTO)", "cto_renewal": "CTO renewal",
         "hazardous_waste": "Hazardous waste authorisation", "groundwater_noc": "Groundwater NOC", "other": "Other permission"}
STATUS = {"to_apply": "To apply", "applied": "Applied", "granted": "Granted", "rejected": "Rejected", "surrendered": "Surrendered"}


class ConsentError(Exception):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.message, self.status = message, status


def _date(v: Any, what: str) -> dt.date | None:
    if v in (None, ""):
        return None
    try:
        return dt.date.fromisoformat(str(v))
    except ValueError:
        raise ConsentError(f"{what}: enter a date.") from None


def _clean(body: dict[str, Any]) -> dict[str, Any]:
    t = body.get("consent_type")
    if t not in TYPES:
        raise ConsentError("Choose the kind of consent.")
    st = body.get("status") or "to_apply"
    if st not in STATUS:
        raise ConsentError("Choose where it stands.")
    f = {"consent_type": t, "status": st, "authority": " ".join(str(body.get("authority") or "").split())[:120],
         "reference": " ".join(str(body.get("reference") or "").split())[:120],
         "applied_on": _date(body.get("applied_on"), "Applied on"), "granted_on": _date(body.get("granted_on"), "Granted on"),
         "valid_till": _date(body.get("valid_till"), "Valid till"),
         "conditions": str(body.get("conditions") or "").strip()[:2000], "note": " ".join(str(body.get("note") or "").split())[:500]}
    try:
        raw = body.get("renew_days")
        f["renew_days"] = int(str(raw)) if raw not in (None, "") else 90
    except (TypeError, ValueError):
        raise ConsentError("Start the renewal: enter a number of days.") from None
    if not 0 <= f["renew_days"] <= 365:
        raise ConsentError("Start the renewal between 0 and 365 days before it expires.")
    if st in ("applied", "granted", "rejected") and not f["applied_on"]:
        raise ConsentError("Enter the date it was applied for.")
    if st == "granted":
        if not f["granted_on"]:
            raise ConsentError("Enter the date it was granted.")
        if not f["reference"]:
            raise ConsentError("Enter the consent number.")
        if f["consent_type"] in ("cto", "cto_renewal", "hazardous_waste") and not f["valid_till"]:
            raise ConsentError("Enter the date it is valid till, so the renewal is not missed.")
    if f["applied_on"] and f["applied_on"] > dt.date.today():
        raise ConsentError("The application date is in the future.")
    if f["granted_on"] and f["applied_on"] and f["granted_on"] < f["applied_on"]:
        raise ConsentError("It cannot be granted before it was applied for.")
    if f["valid_till"] and f["granted_on"] and f["valid_till"] < f["granted_on"]:
        raise ConsentError("It cannot expire before it was granted.")
    return f


def _project(s: Session, code: str) -> Any:
    p = s.execute(text("SELECT code, name, kind FROM projects WHERE code = :c"), {"c": code}).first()
    if not p:
        raise ConsentError("Project not found.", 404)
    return p


def _state(r: Any, today: dt.date) -> tuple[str, str, int | None]:
    """What needs doing: ok, renew (inside the renewal window), expired, waiting, to_apply."""
    if r.status == "granted" and r.valid_till:
        days = (r.valid_till - today).days
        if days < 0:
            return "expired", f"Expired {-days} day{'s' if -days != 1 else ''} ago", days
        if days <= r.renew_days:
            return "renew", f"Expires in {days} day{'s' if days != 1 else ''}: start the renewal", days
        return "ok", f"Valid for {days} more days", days
    if r.status == "granted":
        return "ok", "Granted", None
    if r.status == "applied":
        return "waiting", f"Applied {(today - r.applied_on).days} days ago" if r.applied_on else "Applied", None
    if r.status == "to_apply":
        return "to_apply", "Not applied yet", None
    return "closed", STATUS[r.status], None


def _row(r: Any, names: dict[str, str], today: dt.date) -> dict[str, Any]:
    state, says, days = _state(r, today)
    return {"id": str(r.id), "project": r.project_code, "consent_type": r.consent_type, "type_label": TYPES[r.consent_type],
            "authority": r.authority, "reference": r.reference, "status": r.status, "status_label": STATUS[r.status],
            "applied_on": r.applied_on.isoformat() if r.applied_on else None, "granted_on": r.granted_on.isoformat() if r.granted_on else None,
            "valid_till": r.valid_till.isoformat() if r.valid_till else None, "renew_days": r.renew_days, "conditions": r.conditions,
            "note": r.note, "state": state, "says": says, "days_left": days,
            "updated_by": names.get(r.updated_by or r.created_by, r.updated_by or r.created_by), "updated_at": r.updated_at.isoformat()}


def _names(s: Session) -> dict[str, str]:
    return {r.email: r.full_name for r in s.execute(text("SELECT email, full_name FROM users"))}


def for_project(s: Session, code: str) -> dict[str, Any]:
    p = _project(s, code)
    today = dt.date.today()
    names = _names(s)
    rows = s.execute(text("SELECT * FROM consents WHERE project_code = :c ORDER BY created_at"), {"c": code}).all()
    return {"project": code, "kind": p.kind, "items": [_row(r, names, today) for r in rows], "types": TYPES, "statuses": STATUS}


def overview(s: Session) -> dict[str, Any]:
    """Every consent, the ones that need doing first."""
    today = dt.date.today()
    names = _names(s)
    order = {"expired": 0, "renew": 1, "to_apply": 2, "waiting": 3, "ok": 4, "closed": 5}
    rows = s.execute(text("SELECT c.*, p.name AS project_name FROM consents c JOIN projects p ON p.code = c.project_code")).all()
    items = sorted(({**_row(r, names, today), "project_name": r.project_name} for r in rows),
                   key=lambda x: (order[x["state"]], x["days_left"] if x["days_left"] is not None else 99999, x["project"]))
    return {"items": items, "due": sum(1 for x in items if x["state"] in ("expired", "renew"))}


def save(s: Session, code: str, cid: str | None, body: dict[str, Any], email: str) -> dict[str, Any]:
    _project(s, code)
    f = _clean(body)
    if cid:
        if not s.execute(text("SELECT 1 FROM consents WHERE id::text = :i AND project_code = :c"), {"i": cid, "c": code}).first():
            raise ConsentError("Consent not found.", 404)
        s.execute(text("UPDATE consents SET consent_type = :consent_type, status = :status, authority = :authority, reference = :reference, "
                       "applied_on = :applied_on, granted_on = :granted_on, valid_till = :valid_till, renew_days = :renew_days, "
                       "conditions = :conditions, note = :note, updated_by = :by, updated_at = now() WHERE id::text = :i"),
                  {**f, "by": email, "i": cid})
    else:
        s.execute(text("INSERT INTO consents (tenant_id, project_code, consent_type, status, authority, reference, applied_on, granted_on, "
                       "valid_till, renew_days, conditions, note, created_by, updated_by) VALUES (current_setting('app.tenant_id')::uuid, :c, "
                       ":consent_type, :status, :authority, :reference, :applied_on, :granted_on, :valid_till, :renew_days, :conditions, :note, :by, :by)"),
                  {**f, "c": code, "by": email})
    return for_project(s, code)
