"""Approvals inbox: what is waiting for the signed-in user, whatever their role.

Quotation steps for a duty they hold (or stand in for today), and, for the CEO, business-rule changes
proposed by an administrator.
"""

from __future__ import annotations

import datetime as dt
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..commercial import policy as quote_policy
from ..platform import approval_store, tenant_config
from ..platform import approvals as ap
from ..platform.auth import Principal
from .deps import UserContext, signed_in, tenant_db, user_context

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


def _apply(area: str) -> Any:
    if area == "quotations":
        return lambda s, v, by: quote_policy.save(s, quote_policy.Policy(**v), by)
    if area == "procurement":
        from ..supply import procurement
        return procurement.save_policy
    return approval_store.write_holders


@router.get("")
def inbox(ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    me = ctx.principal.email
    today = dt.date.today()
    holders = approval_store.holders(s)
    mine = {d: as_ for d in ap.DUTIES if (as_ := ap.acting_as(d, holders, me, today))}
    quotes = []
    if mine:
        rows = s.execute(text(
            "SELECT q.id, q.number, q.revision, q.totals, q.submitted_by, q.submitted_at, q.internal_note, pa.name AS customer, "
            "a.duty, a.round, (SELECT full_name FROM users u WHERE u.email = q.submitted_by) AS submitted_name, "
            "EXISTS (SELECT 1 FROM approval_steps b WHERE b.doc_id = q.id AND b.round = a.round AND b.status = 'approved' "
            "        AND b.acted_by = :me) AS acted "
            "FROM quotations q JOIN opportunities o ON o.id = q.opportunity_id JOIN parties pa ON pa.id = o.party_id "
            "JOIN LATERAL (SELECT duty, round FROM approval_steps x WHERE x.doc_type = 'quotation' AND x.doc_id = q.id "
            "              AND x.status = 'pending' ORDER BY x.round DESC, x.seq LIMIT 1) a ON true "
            "WHERE q.status = 'pending_approval' ORDER BY q.submitted_at"), {"me": me})
        for r in rows:
            if r.duty in mine and r.submitted_by != me and not r.acted:
                quotes.append({"id": str(r.id), "kind": "quotation", "title": f"{r.customer}: quotation {r.number} revision {r.revision}",
                               "duty": ap.DUTIES[r.duty], "acting_as": mine[r.duty], "price": r.totals["price"],
                               "margin_pct": r.totals["margin_pct"], "submitted_by": r.submitted_name or r.submitted_by,
                               "submitted_at": r.submitted_at.isoformat() if r.submitted_at else None, "reason": r.internal_note})
    changes = approval_store.pending(s) if holders.get("ceo") and holders["ceo"].email == me else []
    from ..execution import plans as project_plans
    plan_list = project_plans.waiting_for(s, me)
    from ..supply import procurement
    buying = procurement.waiting_for(s, me)
    from ..supply import stores
    held = stores.waiting_for(s, me)
    from ..execution import changes as change_orders
    co = change_orders.waiting_for(s, me)
    from ..supply import workorders
    wo = workorders.waiting_for(s, me)
    from ..supply import stockctl
    mrq = stockctl.waiting_for(s, me)
    return {"duties": [{"duty": d, "label": ap.DUTIES[d], "acting_as": a} for d, a in mine.items()],
            "quotes": quotes, "changes": changes, "plans": plan_list, "orders": buying["orders"], "requests": buying["requests"], "held_bills": held, "change_orders": co, "work_orders": wo,
            "material_requests": mrq,
            "count": len(mrq) + len(wo) + len(co) + len(quotes) + len(changes) + len(plan_list) + len(buying["orders"]) + len(buying["requests"]) + len(held)}


@router.get("/changes/{cid}")
def change(cid: UUID, _: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    r = s.execute(text("SELECT pc.*, u.full_name FROM policy_changes pc LEFT JOIN users u ON u.email = pc.proposed_by WHERE pc.id = :i"),
                  {"i": cid}).first()
    if not r:
        raise HTTPException(404, "Change not found.")
    return {"id": str(r.id), "area": r.area, "area_label": approval_store.AREAS[r.area], "summary": r.summary, "status": r.status,
            "proposed_by": r.full_name or r.proposed_by, "proposed_at": r.proposed_at.isoformat(), "note": r.note}


class DecisionIn(BaseModel):
    note: str = Field(default="", max_length=1000)


def _decide(cid: UUID, user: Principal, s: Session, approve: bool, note: str) -> dict[str, Any]:
    ceo = approval_store.holders(s).get("ceo")
    if not ceo or ceo.email != user.email:
        raise HTTPException(403, "Only the CEO can decide changes to business rules.")
    r = s.execute(text("SELECT * FROM policy_changes WHERE id = :i"), {"i": cid}).first()
    if not r or r.status != "pending":
        raise HTTPException(409, "This change is no longer waiting for a decision.")
    if not approve and not note.strip():
        raise HTTPException(422, "Say why, so the administrator knows what to change.")
    s.execute(text("UPDATE policy_changes SET status = :st, decided_by = :u, decided_at = now(), note = :n WHERE id = :i"),
              {"i": cid, "st": "approved" if approve else "rejected", "u": user.email, "n": note.strip() or None})
    if approve:
        _apply(r.area)(s, r.proposed, r.proposed_by)
    tenant_config.audit(s, user.email, user.full_name, r.area, approval_store.AREAS[r.area],
                        f"{'Approved' if approve else 'Rejected'} by the CEO: {r.summary}" + (f". Note: {note.strip()}" if note.strip() else ""))
    return {"status": "approved" if approve else "rejected"}


@router.post("/changes/{cid}/approve")
def approve_change(cid: UUID, body: DecisionIn, user: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _decide(cid, user, s, True, body.note)


@router.post("/changes/{cid}/reject")
def reject_change(cid: UUID, body: DecisionIn, user: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _decide(cid, user, s, False, body.note)
