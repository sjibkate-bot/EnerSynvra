"""Commercial: quotations priced from an approved design.

A salesperson prices each line; the margin is shown as they type. Finalising a quotation that triggers none of
the company's approval rules approves it straight away. Otherwise it goes through an approval chain that runs in
order (Purchase head, Finance head, CEO, as the rules require), each step a different person other than the
submitter. An approved quotation is locked, sets the opportunity's value and moves it to Proposal; changes start
a new revision.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..commercial import policy as pol
from ..commercial import pricing as pr
from ..commercial import visibility as vis
from ..crm import pipeline
from ..platform import approval_store, india
from ..platform import approvals as ap
from ..platform.access import allows
from ..platform.auth import Principal
from ..platform.numbering import next_number
from .deps import UserContext, require_access, signed_in, tenant_db, user_context
from .engineering import _move_stage
from .records import log_activity
from ..posting.money import fmt

router = APIRouter(prefix="/api/commercial", tags=["commercial"], dependencies=[Depends(require_access("commercial", "view"))])
EDIT = require_access("commercial", "edit")
STATUS = {"draft": "Draft", "pending_approval": "Waiting for approval", "approved": "Approved", "superseded": "Replaced by a newer revision"}
ADDED_CATEGORIES = {"service": "Service", "bos": "Balance of system", "other": "Other"}
FREIGHT_MODES = {"included": "Included in prices", "line": "Separate line on the proposal", "actuals": "At actuals, invoiced on delivery"}
FREIGHT_NAME = "Delivery and freight to site"

SQL = """
SELECT q.*, o.title, o.stage, o.capacity_kwp, o.value_inr, pa.name AS customer, pa.city, pa.gstin, pa.segment, pa.state AS party_state,
       d.number AS design_number, d.revision AS design_revision, d.status AS design_status, d.results AS design_results,
       d.kind AS design_kind,
       (SELECT full_name FROM users u WHERE u.email = q.created_by) AS created_name,
       (SELECT full_name FROM users u WHERE u.email = q.submitted_by) AS submitted_name,
       (SELECT full_name FROM users u WHERE u.email = q.approved_by) AS approved_name,
       (SELECT a.duty FROM approval_steps a WHERE a.doc_type = 'quotation' AND a.doc_id = q.id AND a.status = 'pending'
        ORDER BY a.round DESC, a.seq LIMIT 1) AS waiting_duty
FROM quotations q JOIN opportunities o ON o.id = q.opportunity_id JOIN parties pa ON pa.id = o.party_id
JOIN designs d ON d.id = q.design_id
"""


def _j(v: Any) -> str:
    return json.dumps(v)


def _lines(raw: list[dict[str, Any]]) -> list[pr.Line]:
    return [pr.Line(str(x["code"]), str(x["name"]), str(x["category"]), str(x["unit"]), pr.d(x["qty"]),
                    pr.d(x["unit_cost"]), pr.d(x["unit_price"]), str(x.get("source", "design"))) for x in raw]


def _summary(r: Any) -> dict[str, Any]:
    t = r.totals
    return {"id": str(r.id), "number": r.number, "revision": r.revision, "status": r.status, "status_label": STATUS[r.status],
            "opportunity_id": str(r.opportunity_id), "opportunity": r.title, "customer": r.customer, "city": r.city,
            "dc_kwp": r.design_results["dc_kwp"], "kind": r.design_kind, "capacity": r.design_results.get("capacity"),
            "process_label": r.design_results.get("process_label"), "price": t["price"], "total": t["total"], "margin_pct": t["margin_pct"],
            "below_floor": t["below_floor"], "valid_until": r.valid_until.isoformat(), "updated_at": r.updated_at.isoformat(),
            "created_by": r.created_name or r.created_by, "submitted_by": r.submitted_name or r.submitted_by,
            "approved_by": r.approved_name or r.approved_by,
            "waiting_for": ap.DUTIES[r.waiting_duty] if r.status == "pending_approval" and r.waiting_duty else None}


def _rules_hit(s: Session, r: Any) -> tuple[list[ap.Rule], list[str]]:
    t = r.totals
    return ap.match(pol.load(s).rules, Decimal(t["margin_pct"]), Decimal(t["price"]), bool(t["loss_lines"]))


def _steps(s: Session, qid: Any) -> list[Any]:
    """Steps of the latest round."""
    return list(s.execute(text(
        "SELECT a.*, u.full_name AS acted_name FROM approval_steps a LEFT JOIN users u ON u.email = a.acted_by "
        "WHERE a.doc_type = 'quotation' AND a.doc_id = :i AND a.round = (SELECT max(round) FROM approval_steps "
        "WHERE doc_type = 'quotation' AND doc_id = :i) ORDER BY a.seq"), {"i": qid}))


def _approval(s: Session, r: Any, viewer: str) -> dict[str, Any]:
    hit, needed = _rules_hit(s, r)
    holders = approval_store.holders(s)
    steps = _steps(s, r.id) if r.status != "draft" or r.submitted_at else []
    current = next((x for x in steps if x.status == "pending"), None) if r.status == "pending_approval" else None
    can_act, as_ = False, None
    if current:
        as_ = ap.acting_as(current.duty, holders, viewer, dt.date.today())
        acted_before = any(x.acted_by == viewer for x in steps if x.status == "approved")
        can_act = bool(as_) and viewer != r.submitted_by and not acted_before
    return {
        "required": [{"name": x.name, "describe": x.describe(), "steps": [ap.DUTIES[d] for d in x.steps]} for x in hit],
        "needed": [{"duty": d, "label": ap.DUTIES[d], "holder": holders[d].name if d in holders else None} for d in needed],
        "steps": [{"seq": x.seq, "duty": x.duty, "label": ap.DUTIES[x.duty], "status": x.status, "reasons": x.reasons,
                   "holder": holders[x.duty].name if x.duty in holders else None,
                   "delegate": holders[x.duty].delegate_name if x.duty in holders and holders[x.duty].people(dt.date.today())[1:] else None,
                   "acted_by": x.acted_name or x.acted_by, "acted_as": x.acted_as, "note": x.note,
                   "acted_at": x.acted_at.isoformat() if x.acted_at else None} for x in steps],
        "current": current.duty if current else None, "current_label": ap.DUTIES[current.duty] if current else None,
        "can_act": can_act, "acting_as": as_ if can_act else None,
    }


def _full(s: Session, r: Any, viewer: str) -> dict[str, Any]:
    out = _summary(r)
    lines = _lines(r.lines)
    res = r.design_results
    sav = pr.savings(Decimal(res["annual_kwh"]), Decimal(r.tariff_per_kwh), Decimal(r.totals["total"])) if r.design_kind == "solar" else None
    out.update({
        "lines": r.lines, "totals": r.totals, "gst_rate": pr.plain(Decimal(r.gst_rate)), "payment_terms": r.payment_terms,
        "tariff_per_kwh": str(r.tariff_per_kwh), "customer_note": r.customer_note, "internal_note": r.internal_note,
        "submitted_at": r.submitted_at.isoformat() if r.submitted_at else None, "submitted_email": r.submitted_by,
        "approved_at": r.approved_at.isoformat() if r.approved_at else None, "approval_note": r.approval_note,
        "created_at": r.created_at.isoformat(), "gstin": r.gstin, "segment": r.segment, "stage": r.stage,
        "design": {"id": str(r.design_id), "number": r.design_number, "revision": r.design_revision, "status": r.design_status,
                   "dc_kwp": res["dc_kwp"], "ac_kw": res["ac_kw"], "annual_kwh": res["annual_kwh"],
                   "yield_kwh_per_kwp": res["yield_kwh_per_kwp"], "kind": r.design_kind, "capacity": res.get("capacity"),
                   "process_label": res.get("process_label"), "template": (res.get("template") or {}).get("name"),
                   "flow_m3h": res.get("flow_m3h"), "standard": res.get("standard")},
        "proposal_groups": pr.proposal_groups(lines), "savings": sav,
        "revisions": [{"id": str(x.id), "revision": x.revision, "status": x.status, "status_label": STATUS[x.status], "price": x.totals["price"]}
                      for x in s.execute(text("SELECT id, revision, status, totals FROM quotations WHERE number = :n ORDER BY revision DESC"),
                                         {"n": r.number})],
    })
    co = s.execute(text("SELECT c.name, c.gstin, t.name FROM companies c, tenants t WHERE c.code = 'IN01'")).first()
    profile = s.execute(text("SELECT value FROM tenant_config WHERE key = 'company.profile'")).scalar() or {}
    out["company"] = {"name": co[2] if co else "", "legal_name": co[0] if co else "", "gstin": (co[1] or "") if co else "",
                      "state": profile.get("state", "Maharashtra")}
    newer = s.execute(text("SELECT id FROM designs WHERE opportunity_id = :o AND status = 'approved'"), {"o": r.opportunity_id}).scalar()
    out["newer_design"] = bool(newer and str(newer) != str(r.design_id))
    out["approval"] = _approval(s, r, viewer)
    out.update(_addresses(s, r))
    return out


def _addresses(s: Session, r: Any) -> dict[str, Any]:
    bill = r.bill_to or {}
    ship = r.ship_to or {}
    place = bill.get("state") if ship.get("same_as_bill_to") else ship.get("state")
    place = place or r.party_state
    company_state = (s.execute(text("SELECT value FROM tenant_config WHERE key = 'company.profile'")).scalar() or {}).get("state", "Maharashtra")
    kind = india.supply_type(company_state, place)
    gst = Decimal(r.totals["gst"])
    split = ({"cgst": str((gst / 2).quantize(Decimal("0.01"))), "sgst": str(gst - (gst / 2).quantize(Decimal("0.01")))}
             if kind == "intra" else {"igst": str(gst)})
    freight = r.freight or {"mode": "included", "amount": "0", "price": "0", "note": ""}
    return {"bill_to": bill, "ship_to": ship, "place_of_supply": place, "place_code": india.CODE_OF.get(place or "", ""),
            "supply_type": kind, "gst_split": split, "freight": freight, "freight_modes": FREIGHT_MODES}


def _view(s: Session, qid: Any, user: Principal) -> dict[str, Any]:
    return vis.mask_quote(_full(s, _get(s, qid), user.email), vis.level(s, user))


def _get(s: Session, qid: UUID) -> Any:
    r = s.execute(text(SQL + " WHERE q.id = :i"), {"i": qid}).first()
    if not r:
        raise HTTPException(404, "Quotation not found.")
    return r


def _design_lines(bom: list[dict[str, Any]], margin: Decimal, keep: dict[str, Decimal] | None = None) -> list[pr.Line]:
    out = []
    for b in bom:
        cost = Decimal(b["unit_cost"])
        price = (keep or {}).get(b["code"]) or pr.price_for_margin(cost, margin)
        out.append(pr.Line(b["code"], b["name"], b["category"], b["unit"], Decimal(b["qty"]), cost, price, "design"))
    return out


def _freight_lines(f: dict[str, Any]) -> list[pr.Line]:
    """Freight as a quotation line: a cost with no price when included, a priced line when separate, none at actuals."""
    if f.get("mode") == "actuals":
        return []
    cost = pr.d(f.get("amount") or "0")
    price = pr.d(f.get("price") or "0") if f.get("mode") == "line" else Decimal("0")
    if cost == 0 and price == 0:
        return []
    return [pr.Line("FREIGHT", FREIGHT_NAME, "freight", "lot", Decimal("1"), cost, price, "freight")]


@router.get("/setup")
def setup(ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    p = pol.load(s)
    return {"margin_floor_pct": p.margin_floor_pct, "default_margin_pct": p.default_margin_pct, "gst_rates": [pr.plain(x) for x in pr.GST_RATES],
            "added_categories": [{"key": k, "label": v} for k, v in ADDED_CATEGORIES.items()],
            "can_edit": allows(ctx.levels, "commercial", "edit"), "visibility": vis.level(s, ctx.principal),
            "states": sorted(india.CODE_OF), "freight_modes": FREIGHT_MODES}


@router.get("/ready-designs")
def ready_designs(ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    """Approved designs on open opportunities that have no quotation yet."""
    rows = s.execute(text(
        "SELECT d.id, d.number, d.revision, d.results, d.kind, o.title, pa.name FROM designs d "
        "JOIN opportunities o ON o.id = d.opportunity_id JOIN parties pa ON pa.id = o.party_id "
        "WHERE d.status = 'approved' AND o.stage NOT IN ('won', 'lost') "
        "AND NOT EXISTS (SELECT 1 FROM quotations q WHERE q.opportunity_id = d.opportunity_id) ORDER BY pa.name"))
    return [{"id": str(r.id), "label": f"{r.name}: {r.title}", "design": f"{r.number} revision {r.revision}",
             "dc_kwp": r.results["dc_kwp"], "kind": r.kind, "capacity": r.results.get("capacity"),
             "bom_total": r.results["bom_total"] if vis.level(s, ctx.principal) == "full" else None}
            for r in rows]


@router.get("/quotes")
def list_quotes(ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    lvl = vis.level(s, ctx.principal)
    rows = s.execute(text(SQL + " WHERE q.status <> 'superseded' ORDER BY "
                                "array_position(ARRAY['pending_approval','draft','approved'], q.status), q.updated_at DESC"))
    return [vis.mask_quote(_summary(r), lvl) for r in rows]


class StartIn(BaseModel):
    design_id: UUID


@router.post("/quotes", status_code=201)
def start(body: StartIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    d = s.execute(text("SELECT d.id, d.status, d.bom, d.opportunity_id, d.number, d.results, d.kind, o.stage, o.title, "
                       "pa.name, pa.gstin, pa.city, pa.state, pa.billing_address, sv.data AS site FROM designs d "
                       "JOIN opportunities o ON o.id = d.opportunity_id JOIN parties pa ON pa.id = o.party_id "
                       "LEFT JOIN site_surveys sv ON sv.id = d.survey_id WHERE d.id = :i"), {"i": body.design_id}).first()
    if not d:
        raise HTTPException(422, "Choose a design from the list.")
    if d.status != "approved":
        raise HTTPException(409, "Only an approved design can be quoted, so the price matches what engineering signed off.")
    if d.stage in pipeline.CLOSED_STAGES:
        raise HTTPException(409, "This opportunity is closed.")
    if s.execute(text("SELECT 1 FROM quotations WHERE opportunity_id = :o"), {"o": d.opportunity_id}).first():
        raise HTTPException(409, "This opportunity already has a quotation. Open it, or start a new revision from it.")
    p = pol.load(s)
    bill_to = {"name": d.name, "address": d.billing_address or f"{d.city}, {d.state}", "gstin": d.gstin or "",
               "state": india.state_of_gstin(d.gstin) or d.state}
    site = (d.site or {}).get("address", "")
    ship_to = {"same_as_bill_to": not site, "name": f"{d.name}, {d.title}", "address": site, "gstin": d.gstin or "",
               "state": bill_to["state"], "contact": (d.site or {}).get("contact_on_site", "")}
    amount = pr.rupees(Decimal(p.freight_rate_per_kwp) * Decimal(d.results["dc_kwp"]))
    freight = {"mode": p.freight_mode, "amount": str(amount),
               "price": str(pr.price_for_margin(amount, p.default_margin)) if p.freight_mode == "line" else "0", "note": ""}
    lines = _design_lines(d.bom, p.default_margin) + _freight_lines(freight)
    t = pr.totals(lines, Decimal(p.gst_rate), p.floor)
    number = next_number(s, "QT")
    qid: Any = s.execute(text(
        "INSERT INTO quotations (tenant_id, number, revision, opportunity_id, design_id, lines, totals, gst_rate, payment_terms, "
        "tariff_per_kwh, valid_until, customer_note, bill_to, ship_to, freight, created_by) VALUES (current_setting('app.tenant_id')::uuid, "
        ":n, 1, :o, :d, CAST(:l AS jsonb), CAST(:t AS jsonb), :g, CAST(:pt AS jsonb), :tar, :v, :cn, CAST(:bt AS jsonb), CAST(:st AS jsonb), "
        "CAST(:fr AS jsonb), :by) RETURNING id"),
        {"n": number, "o": d.opportunity_id, "d": d.id, "l": _j([pr.line_json(x) for x in lines]), "t": _j(pr.totals_json(t)),
         "g": Decimal(p.gst_rate), "pt": _j(p.terms_for(d.kind)), "tar": Decimal(p.tariff_per_kwh),
         "v": dt.date.today() + dt.timedelta(days=p.validity_days), "cn": p.note_for(d.kind), "bt": _j(bill_to), "st": _j(ship_to),
         "fr": _j(freight), "by": user.email}).scalar_one()
    log_activity(s, "opportunity", d.opportunity_id, "change", f"Quotation {number} started from design {d.number}", user)
    return _view(s, qid, user)


@router.get("/quotes/{qid}")
def get(qid: UUID, ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _view(s, qid, ctx.principal)


class LineIn(BaseModel):
    code: str = ""
    name: str = Field(max_length=160)
    category: str = "service"
    unit: str = Field(default="lot", max_length=30)
    qty: str = "1"
    unit_cost: str | None = None          # ignored for design lines; hidden from some roles
    unit_price: str
    source: str = "design"


class QuoteIn(BaseModel):
    lines: list[LineIn]
    gst_rate: str
    payment_terms: list[dict[str, Any]]
    tariff_per_kwh: str
    valid_until: dt.date
    customer_note: str = Field(default="", max_length=3000)
    internal_note: str = Field(default="", max_length=2000)
    apply_margin_pct: str | None = None     # reprice every line to this margin (the "Apply margin" button)
    bill_to: dict[str, Any] | None = None
    ship_to: dict[str, Any] | None = None
    freight: dict[str, Any] | None = None


def _addr(raw: dict[str, Any] | None, stored: dict[str, Any] | None, what: str, ship: bool = False) -> dict[str, Any]:
    src = raw if raw is not None else (stored or {})
    out: dict[str, Any] = {k: " ".join(str(src.get(k, "") or "").split()) for k in ("name", "gstin", "state", "contact")}
    out["address"] = "\n".join(x.strip() for x in str(src.get("address", "") or "").splitlines() if x.strip())[:400]
    out["gstin"] = out["gstin"].upper()
    if ship:
        out["same_as_bill_to"] = bool(src.get("same_as_bill_to"))
    if out["state"] and out["state"] not in india.CODE_OF:
        raise pr.PricingError(f"{what}: choose a state from the list.")
    if out["gstin"]:
        if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]", out["gstin"]):
            raise pr.PricingError(f"{what}: enter a valid GSTIN, or leave it blank.")
        if india.state_of_gstin(out["gstin"]) != out["state"]:
            raise pr.PricingError(f"{what}: the GSTIN is registered in {india.state_of_gstin(out['gstin'])}, not {out['state'] or 'the state shown'}.")
    return out


def _freight(raw: dict[str, Any] | None, stored: dict[str, Any] | None, lvl: str) -> dict[str, Any]:
    old = stored or {"mode": "included", "amount": "0", "price": "0", "note": ""}
    src = raw if raw is not None else old
    mode = src.get("mode") or old["mode"]
    if mode not in FREIGHT_MODES:
        raise pr.PricingError("Choose how delivery and freight are charged.")
    amount = pr.d(old.get("amount") or "0") if lvl != "full" or src.get("amount") in (None, "") else pr.d(src["amount"])
    price = pr.d(src.get("price") or "0") if mode == "line" else Decimal("0")
    if amount < 0 or price < 0:
        raise pr.PricingError("Freight amounts cannot be negative.")
    if mode == "line" and price <= 0:
        raise pr.PricingError("Enter the freight price to show on the proposal, or choose another way to charge it.")
    return {"mode": mode, "amount": str(pr.rupees(amount)), "price": str(pr.rupees(price)), "note": " ".join(str(src.get("note", "")).split())[:200]}


def _build(s: Session, r: Any, body: QuoteIn, lvl: str = "full") -> tuple[list[pr.Line], pr.Totals, list[dict[str, str]], dict[str, Any]]:
    """Lines as the salesperson set them, with design lines held to the design's quantities and costs.

    Someone who cannot see costs keeps the stored cost of each added line; with prices only, they cannot add lines."""
    stored_added = [ln for ln in _lines(r.lines) if ln.source == "added"]
    bom_rows: list[dict[str, Any]] = s.execute(text("SELECT bom FROM designs WHERE id = :i"), {"i": r.design_id}).scalar_one()
    design = {b["code"]: b for b in bom_rows}
    p = pol.load(s)
    try:
        lines: list[pr.Line] = []
        seen: set[str] = set()
        for x in body.lines:
            if x.source == "freight":
                continue                          # rebuilt from the freight settings below
            if x.source == "design":
                b = design.get(x.code)
                if b is None or x.code in seen:
                    continue
                seen.add(x.code)
                lines.append(pr.Line(b["code"], b["name"], b["category"], b["unit"], Decimal(b["qty"]), Decimal(b["unit_cost"]),
                                     pr.d(x.unit_price), "design"))
            else:
                cat = x.category if x.category in ADDED_CATEGORIES else "other"
                name = " ".join(x.name.split())
                cost = None if x.unit_cost in (None, "") else pr.d(x.unit_cost)
                if lvl == "prices" or cost is None:
                    match = next((ln for ln in stored_added if ln.name == name), None)
                    if match is None:
                        raise pr.PricingError(f"{name or 'New line'}: ask someone who can see costs to add this line.")
                    cost = match.unit_cost
                lines.append(pr.Line(x.code or "ADD", name, cat, x.unit.strip() or "lot", pr.d(x.qty), cost, pr.d(x.unit_price), "added"))
        for code, b in design.items():            # a design line can be repriced, never dropped
            if code not in seen:
                lines.insert(0, pr.Line(b["code"], b["name"], b["category"], b["unit"], Decimal(b["qty"]), Decimal(b["unit_cost"]),
                                        pr.price_for_margin(Decimal(b["unit_cost"]), p.default_margin), "design"))
        if body.apply_margin_pct not in (None, ""):
            m = pr.d(body.apply_margin_pct)
            for ln in lines:
                ln.unit_price = pr.price_for_margin(ln.unit_cost, m)
        freight = _freight(body.freight, r.freight, lvl)
        if body.apply_margin_pct not in (None, "") and freight["mode"] == "line":
            freight["price"] = str(pr.price_for_margin(pr.d(freight["amount"]), pr.d(body.apply_margin_pct)))
        lines += _freight_lines(freight)
        extras = {"freight": freight, "bill_to": _addr(body.bill_to, r.bill_to, "Bill to"),
                  "ship_to": _addr(body.ship_to, r.ship_to, "Ship to", ship=True)}
        pr.check_lines(lines)
        terms = pr.check_terms(body.payment_terms)
        if pr.d(body.tariff_per_kwh) <= 0:
            raise pr.PricingError("Enter the customer's electricity tariff in rupees per kWh.")
        t = pr.totals(lines, pr.d(body.gst_rate), p.floor)
    except pr.PricingError as err:
        raise HTTPException(422, str(err)) from None
    return lines, t, terms, extras


@router.post("/quotes/{qid}/preview")
def preview(qid: UUID, body: QuoteIn, ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    r = _get(s, qid)
    lvl = vis.level(s, ctx.principal)
    lines, t, _, extras = _build(s, r, body, lvl)
    res = r.design_results
    hit, needed = ap.match(pol.load(s).rules, t.margin_pct, t.price, bool(t.loss_lines))
    out = {"lines": [pr.line_json(x) for x in lines], "totals": pr.totals_json(t),
           "savings": pr.savings(Decimal(res["annual_kwh"]), pr.d(body.tariff_per_kwh), t.total) if r.design_kind == "solar" else None,
           "needed": [ap.DUTIES[d] for d in needed], "freight": extras["freight"]}
    return vis.mask_quote(out, lvl)


@router.put("/quotes/{qid}")
def save(qid: UUID, body: QuoteIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    r = _get(s, qid)
    if r.status != "draft":
        raise HTTPException(409, "Only a draft can be changed." if r.status == "pending_approval"
                            else "This revision is approved and locked. Start a new revision to change it.")
    if body.valid_until < dt.date.today():
        raise HTTPException(422, "The validity date has passed; choose a later date.")
    lines, t, terms, extras = _build(s, r, body, vis.level(s, user))
    s.execute(text("UPDATE quotations SET lines = CAST(:l AS jsonb), totals = CAST(:t AS jsonb), gst_rate = :g, payment_terms = CAST(:pt AS jsonb), "
                   "tariff_per_kwh = :tar, valid_until = :v, customer_note = :cn, internal_note = :inn, bill_to = CAST(:bt AS jsonb), "
                   "ship_to = CAST(:st AS jsonb), freight = CAST(:fr AS jsonb), updated_at = now() WHERE id = :i"),
              {"i": qid, "l": _j([pr.line_json(x) for x in lines]), "t": _j(pr.totals_json(t)), "g": t.gst_rate, "pt": _j(terms),
               "tar": pr.d(body.tariff_per_kwh), "v": body.valid_until, "cn": body.customer_note.strip(), "inn": body.internal_note.strip(),
               "bt": _j(extras["bill_to"]), "st": _j(extras["ship_to"]), "fr": _j(extras["freight"])})
    # The customer's billing address is remembered for the next quotation and, later, invoices.
    if extras["bill_to"]["address"]:
        s.execute(text("UPDATE parties SET billing_address = :a FROM opportunities o WHERE o.id = :o AND parties.id = o.party_id "
                       "AND (parties.billing_address IS NULL OR parties.billing_address = '')"),
                  {"a": extras["bill_to"]["address"], "o": r.opportunity_id})
    return _view(s, qid, user)


def _approve(s: Session, r: Any, user: Principal, note: str) -> None:
    try:
        with s.begin_nested():
            s.execute(text("UPDATE quotations SET status = 'superseded' WHERE opportunity_id = :o AND status = 'approved'"), {"o": r.opportunity_id})
            s.execute(text("UPDATE quotations SET status = 'approved', approved_by = :u, approved_at = now(), approval_note = :n, updated_at = now() "
                           "WHERE id = :i"), {"i": r.id, "u": user.email, "n": note})
    except IntegrityError:
        raise HTTPException(409, "Another revision was approved at the same moment. Reload and try again.") from None
    price = Decimal(r.totals["price"])
    s.execute(text("UPDATE opportunities SET value_inr = :v WHERE id = :o"), {"v": price, "o": r.opportunity_id})
    if r.stage in ("lead", "survey", "design"):
        _move_stage(s, r.opportunity_id, "proposal", f"Quotation {r.number} approved", user)
    log_activity(s, "opportunity", r.opportunity_id, "change",
                 f"Quotation {r.number} revision {r.revision} approved: ₹{fmt(price)} before GST, margin {r.totals['margin_pct']}%. "
                 f"Opportunity value set from the quotation", user)


@router.post("/quotes/{qid}/finalise")
def finalise(qid: UUID, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    r = _get(s, qid)
    if r.status != "draft":
        raise HTTPException(409, "Only a draft can be finalised.")
    if Decimal(r.totals["price"]) <= 0:
        raise HTTPException(422, "Price the quotation before finalising it.")
    gaps = [label for label, a in (("Bill to address", (r.bill_to or {}).get("address")),
                                   ("Ship to address", (r.ship_to or {}).get("address") or (r.ship_to or {}).get("same_as_bill_to")))
            if not a]
    if gaps:
        raise HTTPException(422, {"code": "address_needed", "missing": gaps,
                                  "message": "Add the customer's addresses before finalising, so the proposal and invoices show them."})
    # Judged against today's rules, not those in force when the draft was last saved.
    hit, needed = _rules_hit(s, r)
    if not hit:
        s.execute(text("UPDATE quotations SET submitted_by = :u, submitted_at = now(), updated_at = now() WHERE id = :i"),
                  {"i": qid, "u": user.email})
        _approve(s, _get(s, qid), user, "No approval rule applies")
        return _view(s, qid, user)
    if not r.internal_note.strip():
        raise HTTPException(422, {"code": "reason_needed", "missing": ["Note for the approver"],
                                  "message": f"This needs approval ({'; '.join(x.describe() for x in hit)}). "
                                             "Add a note for the approvers explaining why, then finalise again."})
    try:
        chain = ap.plan(needed, approval_store.holders(s), user.email, dt.date.today())
    except ap.ApprovalError as err:
        raise HTTPException(422, str(err)) from None
    rnd = int(s.execute(text("SELECT coalesce(max(round), 0) FROM approval_steps WHERE doc_type = 'quotation' AND doc_id = :i"),
                        {"i": qid}).scalar_one()) + 1
    for seq, duty in enumerate(chain, 1):
        reasons = "; ".join(x.name for x in hit if duty in x.steps) or "No one holds the duty; the CEO approves instead"
        s.execute(text("INSERT INTO approval_steps (tenant_id, doc_type, doc_id, round, seq, duty, reasons) "
                       "VALUES (current_setting('app.tenant_id')::uuid, 'quotation', :i, :r, :q, :d, :why)"),
                  {"i": qid, "r": rnd, "q": seq, "d": duty, "why": reasons})
    s.execute(text("UPDATE quotations SET status = 'pending_approval', submitted_by = :u, submitted_at = now(), approval_note = NULL, "
                   "updated_at = now() WHERE id = :i"), {"i": qid, "u": user.email})
    log_activity(s, "opportunity", r.opportunity_id, "change",
                 f"Quotation {r.number} sent for approval ({'; '.join(x.describe() for x in hit)}): "
                 f"{' then '.join(ap.DUTIES[d] for d in chain)}", user)
    return _view(s, qid, user)


class NoteIn(BaseModel):
    note: str = Field(default="", max_length=2000)


def _current_step(s: Session, r: Any, user: Principal) -> tuple[Any, str]:
    if r.status != "pending_approval":
        raise HTTPException(409, "This quotation is not waiting for approval.")
    steps = _steps(s, r.id)
    current = next((x for x in steps if x.status == "pending"), None)
    if current is None:
        raise HTTPException(409, "This quotation has no open approval step.")
    as_ = ap.acting_as(current.duty, approval_store.holders(s), user.email, dt.date.today())
    if not as_:
        raise HTTPException(403, f"This step is for the {ap.DUTIES[current.duty]}. You do not hold that duty or stand in for it today.")
    if user.email == r.submitted_by:
        raise HTTPException(409, "You submitted this quotation, so someone else must approve it.")
    if any(x.acted_by == user.email for x in steps if x.status == "approved"):
        raise HTTPException(409, "You have already approved an earlier step; each step needs a different person.")
    return current, as_


@router.post("/quotes/{qid}/approve")
def approve(qid: UUID, body: NoteIn, user: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    r = _get(s, qid)
    step, as_ = _current_step(s, r, user)
    note = body.note.strip()
    if not note:
        raise HTTPException(422, "Add a short note: why this is acceptable.")
    s.execute(text("UPDATE approval_steps SET status = 'approved', acted_by = :u, acted_as = :a, note = :n, acted_at = now() WHERE id = :i"),
              {"i": step.id, "u": user.email, "a": as_, "n": note})
    label = ap.DUTIES[step.duty] + (" (standing in)" if as_ == "delegate" else "")
    remaining = [x for x in _steps(s, qid) if x.status == "pending"]
    if remaining:
        log_activity(s, "opportunity", r.opportunity_id, "change",
                     f"Quotation {r.number}: approved by {label}; waiting for {ap.DUTIES[remaining[0].duty]}", user)
    else:
        _approve(s, r, user, f"{label}: {note}")
    return _view(s, qid, user)


@router.post("/quotes/{qid}/return")
def send_back(qid: UUID, body: NoteIn, user: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    r = _get(s, qid)
    step, as_ = _current_step(s, r, user)
    note = body.note.strip()
    if not note:
        raise HTTPException(422, "Say what should change, so the salesperson knows what to do.")
    s.execute(text("UPDATE approval_steps SET status = 'returned', acted_by = :u, acted_as = :a, note = :n, acted_at = now() WHERE id = :i"),
              {"i": step.id, "u": user.email, "a": as_, "n": note})
    s.execute(text("UPDATE approval_steps SET status = 'cancelled' WHERE doc_type = 'quotation' AND doc_id = :i AND status = 'pending'"), {"i": qid})
    s.execute(text("UPDATE quotations SET status = 'draft', approval_note = :n, updated_at = now() WHERE id = :i"),
              {"i": qid, "n": f"{ap.DUTIES[step.duty]}: {note}"})
    log_activity(s, "opportunity", r.opportunity_id, "change", f"Quotation {r.number} sent back by the {ap.DUTIES[step.duty]}: {note}", user)
    return _view(s, qid, user)


@router.post("/quotes/{qid}/revise", status_code=201)
def revise(qid: UUID, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """A new draft from this revision. If engineering has approved a newer design, its lines are used, keeping prices item by item."""
    r = _get(s, qid)
    if r.status in ("draft", "pending_approval"):
        raise HTTPException(409, "This revision is still open; change it directly.")
    if s.execute(text("SELECT 1 FROM quotations WHERE number = :n AND status IN ('draft', 'pending_approval')"), {"n": r.number}).first():
        raise HTTPException(409, "A newer revision is already open.")
    design = s.execute(text("SELECT id, bom FROM designs WHERE opportunity_id = :o AND status = 'approved'"), {"o": r.opportunity_id}).first()
    if not design:
        raise HTTPException(409, "There is no approved design for this opportunity.")
    p = pol.load(s)
    old = _lines(r.lines)
    keep = {ln.code: ln.unit_price for ln in old if ln.source == "design"}
    lines = _design_lines(design.bom, p.default_margin, keep) + [ln for ln in old if ln.source == "added"] + _freight_lines(r.freight or {})
    t = pr.totals(lines, Decimal(r.gst_rate), p.floor)
    rev = int(s.execute(text("SELECT max(revision) FROM quotations WHERE number = :n"), {"n": r.number}).scalar_one()) + 1
    new: Any = s.execute(text(
        "INSERT INTO quotations (tenant_id, number, revision, opportunity_id, design_id, lines, totals, gst_rate, payment_terms, tariff_per_kwh, "
        "valid_until, customer_note, internal_note, bill_to, ship_to, freight, created_by) VALUES (current_setting('app.tenant_id')::uuid, :n, :rev, :o, :d, CAST(:l AS jsonb), "
        "CAST(:t AS jsonb), :g, CAST(:pt AS jsonb), :tar, :v, :cn, '', CAST(:bt AS jsonb), CAST(:st AS jsonb), CAST(:fr AS jsonb), :by) RETURNING id"),
        {"n": r.number, "rev": rev, "o": r.opportunity_id, "d": design.id, "l": _j([pr.line_json(x) for x in lines]),
         "t": _j(pr.totals_json(t)), "g": r.gst_rate, "pt": _j(r.payment_terms), "tar": r.tariff_per_kwh,
         "v": max(r.valid_until, dt.date.today() + dt.timedelta(days=p.validity_days)), "cn": r.customer_note,
         "bt": _j(r.bill_to), "st": _j(r.ship_to), "fr": _j(r.freight), "by": user.email}).scalar_one()
    log_activity(s, "opportunity", r.opportunity_id, "change", f"Quotation {r.number} revision {rev} started", user)
    return _view(s, new, user)


@router.get("/opportunities/{opp_id}")
def for_opportunity(opp_id: UUID, ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    rows = s.execute(text(SQL + " WHERE q.opportunity_id = :o AND q.status <> 'superseded' ORDER BY q.revision DESC"), {"o": opp_id})
    design = s.execute(text("SELECT id FROM designs WHERE opportunity_id = :o AND status = 'approved'"), {"o": opp_id}).scalar()
    lvl = vis.level(s, ctx.principal)
    return {"quotes": [vis.mask_quote(_summary(r), lvl) for r in rows], "approved_design_id": str(design) if design else None,
            "can_edit": allows(ctx.levels, "commercial", "edit"), "visibility": vis.level(s, ctx.principal),
            "states": sorted(india.CODE_OF), "freight_modes": FREIGHT_MODES}


# ---- won: the approved quotation becomes a project -------------------------------------------------

class ProjectIn(BaseModel):
    target_commissioning: dt.date | None = None
    template_id: str | None = None      # with a start date, the project's plan is drawn up from this template
    start_date: dt.date | None = None


@router.get("/quotes/{qid}/project")
def project_for_quote(qid: UUID, _: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> dict[str, Any] | None:
    r = s.execute(text("SELECT code, name, stage FROM projects WHERE quotation_id = :q"), {"q": qid}).first()
    return {"code": r.code, "name": r.name, "stage": r.stage} if r else None


@router.post("/quotes/{qid}/project", status_code=201)
def create_project(qid: UUID, body: ProjectIn, user: Principal = Depends(require_access("projects", "edit")),
                   s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """Mark the deal won and open its project: contract value and budget from the approved quotation, capacity from
    the approved design, the site state for place of supply, and billing milestones from the payment terms."""
    from ..finance import setup as fs
    from ..finance.documents import FinanceError

    r = _get(s, qid)
    if r.status != "approved":
        raise HTTPException(409, "Only an approved quotation can become a project.")
    if r.stage == "lost":
        raise HTTPException(409, "This opportunity is marked lost.")
    newer = s.execute(text("SELECT revision FROM quotations WHERE number = :n AND status IN ('draft', 'pending_approval')"),
                      {"n": r.number}).scalar_one_or_none()
    if newer:
        raise HTTPException(409, f"Revision {newer} of {r.number} is still open. Approve or withdraw it before opening the project.")
    done = s.execute(text("SELECT code FROM projects WHERE opportunity_id = :o OR quotation_id = :q"),
                     {"o": r.opportunity_id, "q": qid}).scalar_one_or_none()
    if done:
        raise HTTPException(409, f"This deal is already project {done}.")
    if body.template_id and not body.start_date:
        raise HTTPException(422, "Choose the start date for the plan.")
    if body.start_date and body.start_date < dt.date.today():
        raise HTTPException(422, "The plan cannot start in the past.")
    if not body.template_id and not body.target_commissioning:
        raise HTTPException(422, "Choose a plan template, or a target commissioning date.")
    if body.target_commissioning and body.target_commissioning <= dt.date.today():
        raise HTTPException(422, "The target commissioning date must be in the future.")
    s.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('project-codes', 0))"))
    last: Any = s.execute(text("SELECT COALESCE(MAX(CAST(substring(code from 5) AS integer)), 0) FROM projects WHERE code ~ '^PRJ-[0-9]+$'")).scalar_one()
    code = f"PRJ-{int(last) + 1:03d}"
    price, cost = Decimal(r.totals["price"]), Decimal(r.totals["cost"])
    place = _addresses(s, r)["place_of_supply"]
    party: Any = s.execute(text("SELECT party_id FROM opportunities WHERE id = :o"), {"o": r.opportunity_id}).scalar_one()
    s.execute(text(
        "INSERT INTO projects (tenant_id, code, party_id, name, city, capacity_kwp, stage, contract_value, budget_cost, actual_cost, "
        "committed_cost, estimate_to_complete, billed, collected, target_commissioning, site_state, opportunity_id, quotation_id, kind, capacity_kld) "
        "VALUES (current_setting('app.tenant_id')::uuid, :c, :p, :n, (SELECT city FROM parties WHERE id = :p), :k, 'planning', :cv, "
        ":bc, 0, 0, :bc, 0, 0, :tc, :st, :o, :q, :kind, :kld)"),
        {"c": code, "p": party, "n": r.title, "k": Decimal(r.design_results["dc_kwp"]), "cv": price, "bc": cost,
         "kind": r.design_kind, "kld": Decimal(r.design_results["capacity"]) if r.design_kind == "water" else None,
         "tc": body.target_commissioning or body.start_date, "st": place, "o": r.opportunity_id, "q": qid})
    try:
        fs.set_milestones(s, code, [{"name": t["label"], "percent": t["percent"]} for t in r.payment_terms], user.email, user.full_name)
    except FinanceError as err:
        raise HTTPException(err.status, err.message) from None
    finish = None
    if body.template_id and body.start_date:
        from ..execution import plans as project_plans
        try:
            made = project_plans.create_plan(s, code, body.template_id, body.start_date, user.email)
        except project_plans.PlanError as err:
            raise HTTPException(err.status, err.message) from None
        finish = made["finish"]
        if not body.target_commissioning:
            s.execute(text("UPDATE projects SET target_commissioning = :f WHERE code = :c"), {"f": finish, "c": code})
    if r.stage != "won":
        prev = r.stage
        s.execute(text("UPDATE opportunities SET stage = 'won', probability = 100, stage_changed_at = now() WHERE id = :i"),
                  {"i": r.opportunity_id})
        s.execute(text("INSERT INTO opportunity_stage_history (tenant_id, opportunity_id, from_stage, to_stage, note, changed_by) "
                       "VALUES (current_setting('app.tenant_id')::uuid, :o, :f, 'won', :n, :by)"),
                  {"o": r.opportunity_id, "f": prev, "n": f"Won on {r.number} revision {r.revision}; project {code} opened", "by": user.email})
    log_activity(s, "opportunity", r.opportunity_id, "change",
                 f"Won: project {code} opened from {r.number} revision {r.revision}, {len(r.payment_terms)} billing milestones", user)
    return {"code": code, "name": r.title, "contract_value": str(price), "milestones": len(r.payment_terms), "plan_finish": finish}
