"""One search box for everything: GET /api/search?q=...

Finds records by name, number, phone, email, GSTIN or serial number across the modules the
signed-in person may open, a few per kind, each with the page that opens it. Row-level security
keeps it to their company; module access keeps it to what their role may see. No amounts are
returned, so cost and price visibility rules are untouched.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..platform.access import allows
from .deps import UserContext, tenant_db, user_context

router = APIRouter(prefix="/api", tags=["search"])

PER_KIND = 6

STATUS = {
    "pending_approval": "waiting for approval", "draft": "draft", "approved": "approved", "rejected": "rejected",
    "cancelled": "cancelled", "closed": "closed", "won": "won", "lost": "lost", "returned": "sent back",
    "submitted": "submitted", "new": "new", "contacted": "contacted", "qualified": "qualified",
    "disqualified": "disqualified", "scheduled": "scheduled", "in_progress": "in progress", "completed": "completed",
}
DOC_LABEL = {
    "customer_invoice": "Invoice", "customer_receipt": "Receipt", "customer_advance": "Advance",
    "vendor_bill": "Bill", "supplier_payment": "Payment",
}


def _st(v: str | None) -> str:
    return STATUS.get(v or "", (v or "").replace("_", " "))


def _join(*parts: Any) -> str:
    return " · ".join(str(p) for p in parts if p not in (None, ""))


def _like(q: str) -> str:
    return "%" + re.sub(r"([\\%_])", r"\\\1", q) + "%"


def _digits(q: str) -> str | None:
    d = re.sub(r"\D", "", q)
    return f"%{d}%" if len(d) >= 4 and len(d) >= len(q.replace(" ", "")) - 2 else None


Finder = Callable[[Session, dict[str, Any]], list[dict[str, str]]]


def _leads(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    rows = s.execute(text(
        "SELECT id, company_name, contact_name, city, status, kind FROM leads WHERE company_name ILIKE :q OR contact_name ILIKE :q "
        "OR email ILIKE :q OR city ILIKE :q OR gstin ILIKE :q "
        "OR (CAST(:d AS text) IS NOT NULL AND regexp_replace(coalesce(phone, ''), '\\D', '', 'g') LIKE :d) "
        "ORDER BY updated_at DESC LIMIT :n"), p).all()
    return [{"title": r.company_name, "sub": _join("Lead", r.contact_name, r.city, _st(r.status)),
             "url": f"/app/crm/leads/{r.id}"} for r in rows]


def _opportunities(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    rows = s.execute(text(
        "SELECT o.id, o.title, o.stage, pa.name FROM opportunities o JOIN parties pa ON pa.id = o.party_id "
        "WHERE o.title ILIKE :q OR pa.name ILIKE :q OR pa.gstin ILIKE :q OR pa.email ILIKE :q "
        "OR (CAST(:d AS text) IS NOT NULL AND regexp_replace(coalesce(pa.phone, ''), '\\D', '', 'g') LIKE :d) "
        "ORDER BY o.stage_changed_at DESC NULLS LAST LIMIT :n"), p).all()
    return [{"title": r.name, "sub": _join("Opportunity", r.title, _st(r.stage).capitalize()),
             "url": f"/app/crm/opportunities/{r.id}"} for r in rows]


def _surveys(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    rows = s.execute(text(
        "SELECT v.id, v.number, v.status, pa.name FROM site_surveys v JOIN opportunities o ON o.id = v.opportunity_id "
        "JOIN parties pa ON pa.id = o.party_id WHERE v.number ILIKE :q OR pa.name ILIKE :q ORDER BY v.created_at DESC LIMIT :n"), p).all()
    return [{"title": r.number, "sub": _join("Site survey", r.name, _st(r.status)), "url": f"/app/engineering/surveys/{r.id}"} for r in rows]


def _designs(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    rows = s.execute(text(
        "SELECT d.id, d.number, d.revision, d.status, pa.name FROM designs d JOIN opportunities o ON o.id = d.opportunity_id "
        "JOIN parties pa ON pa.id = o.party_id WHERE d.number ILIKE :q OR pa.name ILIKE :q ORDER BY d.updated_at DESC LIMIT :n"), p).all()
    return [{"title": f"{r.number} rev {r.revision}", "sub": _join("Design", r.name, _st(r.status)),
             "url": f"/app/engineering/designs/{r.id}"} for r in rows]


def _quotations(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    rows = s.execute(text(
        "SELECT qu.id, qu.number, qu.revision, qu.status, pa.name FROM quotations qu JOIN opportunities o ON o.id = qu.opportunity_id "
        "JOIN parties pa ON pa.id = o.party_id WHERE qu.number ILIKE :q OR pa.name ILIKE :q ORDER BY qu.updated_at DESC LIMIT :n"), p).all()
    return [{"title": f"{r.number} rev {r.revision}", "sub": _join("Quotation", r.name, _st(r.status)),
             "url": f"/app/commercial/quotes/{r.id}"} for r in rows]


def _projects(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    rows = s.execute(text(
        "SELECT pr.code, pr.name, pr.city, pr.stage, pa.name AS customer FROM projects pr JOIN parties pa ON pa.id = pr.party_id "
        "WHERE pr.code ILIKE :q OR pr.name ILIKE :q OR pa.name ILIKE :q OR pr.city ILIKE :q ORDER BY pr.code LIMIT :n"), p).all()
    return [{"title": _join(r.code, r.name), "sub": _join("Project", r.customer, r.city, _st(r.stage).capitalize()),
             "url": f"/app/projects/{r.code}"} for r in rows]


def _change_orders(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    rows = s.execute(text(
        "SELECT id, number, project_code, title, status FROM change_orders WHERE number ILIKE :q OR title ILIKE :q "
        "ORDER BY created_at DESC LIMIT :n"), p).all()
    return [{"title": r.number, "sub": _join("Change order", r.project_code, r.title, _st(r.status)),
             "url": f"/app/projects/{r.project_code}/changes/{r.id}"} for r in rows]


def _purchase_orders(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    rows = s.execute(text(
        "SELECT o.id, o.number, o.status, o.project_code, v.name FROM purchase_orders o JOIN vendors v ON v.id = o.vendor_id "
        "WHERE o.number ILIKE :q OR v.name ILIKE :q OR o.project_code ILIKE :q ORDER BY o.created_at DESC LIMIT :n"), p).all()
    return [{"title": r.number, "sub": _join("Purchase order", r.name, r.project_code, _st(r.status)),
             "url": f"/app/procurement/orders/{r.id}"} for r in rows]


def _requests(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    rows = s.execute(text(
        "SELECT id, number, project_code, status FROM material_requests WHERE number ILIKE :q OR project_code ILIKE :q "
        "ORDER BY requested_at DESC LIMIT :n"), p).all()
    return [{"title": r.number, "sub": _join("Material request", r.project_code, _st(r.status)),
             "url": f"/app/procurement/requests/{r.id}"} for r in rows]


def _vendors(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    rows = s.execute(text(
        "SELECT id, name, city, approved_at FROM vendors WHERE name ILIKE :q OR gstin ILIKE :q OR city ILIKE :q "
        "OR contact_name ILIKE :q OR email ILIKE :q "
        "OR (CAST(:d AS text) IS NOT NULL AND regexp_replace(coalesce(phone, ''), '\\D', '', 'g') LIKE :d) ORDER BY name LIMIT :n"), p).all()
    return [{"title": r.name, "sub": _join("Vendor", r.city, "approved" if r.approved_at else "waiting for approval"),
             "url": f"/app/procurement/vendors/{r.id}"} for r in rows]


def _items(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    rows = s.execute(text(
        "SELECT code, name, make FROM items WHERE code ILIKE :q OR name ILIKE :q OR make ILIKE :q OR hsn ILIKE :q "
        "ORDER BY active DESC, code LIMIT :n"), p).all()
    return [{"title": r.name, "sub": _join("Item", r.code, r.make), "url": f"/app/procurement/items?q={r.code}"} for r in rows]


def _receipts(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    rows = s.execute(text(
        "SELECT g.id, g.number, g.received_on, g.project_code, v.name FROM goods_receipts g JOIN vendors v ON v.id = g.vendor_id "
        "WHERE g.number ILIKE :q OR g.challan_no ILIKE :q OR g.vehicle_no ILIKE :q ORDER BY g.created_at DESC LIMIT :n"), p).all()
    return [{"title": r.number, "sub": _join("Goods received", r.name, r.project_code, r.received_on.isoformat()),
             "url": f"/app/procurement/receipts/{r.id}"} for r in rows]


def _serials(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    if len(p["raw"]) < 3:
        return []
    rows = s.execute(text(
        "SELECT DISTINCT ON (sn) sn, m.ref_id, m.ref_number, m.name FROM stock_moves m, jsonb_array_elements_text(m.serials) sn "
        "WHERE m.kind = 'receipt' AND sn ILIKE :q ORDER BY sn LIMIT :n"), p).all()
    return [{"title": r.sn, "sub": _join("Serial number", r.name, f"received on {r.ref_number}"),
             "url": f"/app/procurement/receipts?serial={r.sn}"} for r in rows]


def _work_orders(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    rows = s.execute(text(
        "SELECT w.id, w.number, w.title, w.status, w.project_code, v.name FROM work_orders w JOIN vendors v ON v.id = w.vendor_id "
        "WHERE w.number ILIKE :q OR w.title ILIKE :q OR v.name ILIKE :q ORDER BY w.created_at DESC LIMIT :n"), p).all()
    return [{"title": r.number, "sub": _join("Work order", r.name, r.project_code, _st(r.status)),
             "url": f"/app/procurement/work-orders/{r.id}"} for r in rows]


def _finance(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    rows = s.execute(text(
        "SELECT f.id, f.number, f.doc_type, f.doc_date, f.reference, coalesce(pa.name, v.name) AS who FROM finance_documents f "
        "LEFT JOIN parties pa ON pa.id = f.party_id LEFT JOIN vendors v ON v.id = f.vendor_id "
        "WHERE f.number ILIKE :q OR f.reference ILIKE :q OR pa.name ILIKE :q OR v.name ILIKE :q "
        "ORDER BY f.doc_date DESC, f.created_at DESC LIMIT :n"), p).all()
    out = []
    for r in rows:
        if r.doc_type == "customer_invoice":
            url = f"/tax-invoice/{r.id}"
        elif r.doc_type.startswith("customer"):
            url = f"/app/finance/receivables?q={r.number}"
        else:
            url = f"/app/finance/payables?q={r.number}"
        out.append({"title": r.number, "sub": _join(DOC_LABEL.get(r.doc_type, r.doc_type.replace("_", " ").capitalize()), r.who,
                                                     r.reference, r.doc_date.isoformat()), "url": url})
    return out


def _users(s: Session, p: dict[str, Any]) -> list[dict[str, str]]:
    rows = s.execute(text(
        "SELECT id, full_name, email, active FROM users WHERE full_name ILIKE :q OR email ILIKE :q ORDER BY full_name LIMIT :n"), p).all()
    return [{"title": r.full_name, "sub": _join("User", r.email, None if r.active else "deactivated"),
             "url": f"/app/settings/users/{r.id}"} for r in rows]


# (key, label, module the role must be able to view, or None for admins only, finder)
KINDS: tuple[tuple[str, str, str | None, Finder], ...] = (
    ("projects", "Projects", "projects", _projects),
    ("leads", "Leads", "acquisition", _leads),
    ("opportunities", "Opportunities", "acquisition", _opportunities),
    ("quotations", "Quotations", "commercial", _quotations),
    ("designs", "Designs", "engineering", _designs),
    ("surveys", "Site surveys", "engineering", _surveys),
    ("purchase_orders", "Purchase orders", "supply", _purchase_orders),
    ("work_orders", "Work orders", "supply", _work_orders),
    ("requests", "Material requests", "supply", _requests),
    ("receipts", "Goods received", "supply", _receipts),
    ("serials", "Serial numbers", "supply", _serials),
    ("vendors", "Vendors", "supply", _vendors),
    ("items", "Items", "supply", _items),
    ("change_orders", "Change orders", "projects", _change_orders),
    ("finance", "Invoices, bills and payments", "finance", _finance),
    ("users", "Users", None, _users),
)


@router.get("/search")
def search(q: str = Query("", max_length=100), ctx: UserContext = Depends(user_context),
           s: Session = Depends(tenant_db)) -> dict[str, Any]:
    raw = " ".join(q.split())
    if len(raw) < 2:
        return {"q": raw, "groups": []}
    p = {"q": _like(raw), "d": _digits(raw), "n": PER_KIND, "raw": raw}
    groups = []
    for key, label, module, find in KINDS:
        if module is None and not ctx.is_admin:
            continue
        if module is not None and not allows(ctx.levels, module, "view"):
            continue
        items = find(s, p)
        if items:
            groups.append({"key": key, "label": label, "items": items})
    return {"q": raw, "groups": groups}
