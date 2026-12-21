"""Who sees costs and margins, set per role in the quotation policy.

full    costs, margins and the BOM rates (default for Admin, Finance, Projects)
margin  the margin % on a quotation and the costs of lines they add, but not item or design costs (default for Sales)
prices  selling prices only (default for Service, Viewer and custom roles)

Anyone who holds an approval duty, or stands in for one today, sees everything: they cannot decide without it.
Masking is done on the server, so hidden figures never reach the browser.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy.orm import Session

from ..platform import approval_store
from ..platform.auth import Principal

LEVELS = {"full": "Costs and margins", "margin": "Margin % only", "prices": "Prices only"}
DEFAULTS = {"admin": "full", "finance": "full", "projects": "full", "sales": "margin", "service": "prices", "viewer": "prices"}


def level(s: Session, user: Principal) -> str:
    from . import policy as pol      # late: policy imports approvals, which this module must not import at load

    today = dt.date.today()
    for h in approval_store.holders(s).values():
        if any(e == user.email for e, _ in h.people(today)):
            return "full"
    return pol.load(s).cost_visibility.get(user.role) or DEFAULTS.get(user.role, "prices")


def mask_quote(q: dict[str, Any], lvl: str) -> dict[str, Any]:
    q["visibility"] = lvl
    if lvl == "full":
        return q
    if "lines" in q:
        for ln in q["lines"]:
            if ln.get("source") != "added" or lvl == "prices":
                ln["unit_cost"] = None
                ln["cost"] = None
            ln["margin_pct"] = None
    t = q.get("totals")
    if t:
        t["cost"] = None
        t["margin"] = None
        if lvl == "prices":
            t["margin_pct"] = None
            t["below_floor"] = None
            t["loss_lines"] = []
    if lvl == "prices":
        q["margin_pct"] = None
        q["below_floor"] = None
    if q.get("freight"):
        q["freight"] = {**q["freight"], "amount": None}
    return q


def mask_design(d: dict[str, Any], lvl: str) -> dict[str, Any]:
    d["visibility"] = lvl
    if lvl == "full":
        return d
    for k in ("bom_total", "cost_per_wp", "cost_per_unit"):
        if k in d:
            d[k] = None
    if "results" in d:
        d["results"] = {**d["results"], "bom_total": None, "cost_per_wp": None, "cost_per_unit": None}
    if "bom" in d:
        d["bom"] = [{**b, "unit_cost": None, "amount": None} for b in d["bom"]]
    return d
