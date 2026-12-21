"""Change orders on a won project.

A customer change order is the customer asking for more or less: it can change the contract value and the billing
milestones, the budget, the materials list and the target date, and it needs the customer's signed copy attached before
it goes for approval. A materials change order is an internal revision of the bill of materials, for example after
engineering approves a new revision of the design: it changes only the materials list and the budget.

Nothing changes on the project until the last approval. A line's quantity can never go below what is already on
purchase orders (approved, waiting or in draft); the change order keeps the quantities before and after.
"""

from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..platform import approval_store
from ..platform import approvals as ap
from ..platform.numbering import next_number

CENT = Decimal("0.01")
KINDS = {"customer": "Customer change", "materials": "Materials revision"}
STATUS = {"draft": "Draft", "pending_approval": "Waiting for approval", "approved": "Approved", "cancelled": "Cancelled"}
BILLING = {"own": "Billed on its own milestone", "spread": "Spread over the milestones not yet billed"}


class ChangeError(Exception):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.message, self.status = message, status


def _money(v: Decimal) -> str:
    return f"{v.quantize(CENT, ROUND_HALF_UP):f}"


def _qty(v: Decimal) -> str:
    return f"{v.normalize():f}" if v == v.to_integral_value() else f"{v.quantize(Decimal('0.001')).normalize():f}"


def _num(v: Any, what: str, allow_negative: bool = False, allow_zero: bool = True) -> Decimal:
    try:
        d = Decimal(str(v).replace(",", "").strip() or "0")
    except InvalidOperation:
        raise ChangeError(f"{what}: enter a number.") from None
    if not d.is_finite() or abs(d) > Decimal("1000000000000"):
        raise ChangeError(f"{what}: enter a sensible number.")
    if d < 0 and not allow_negative:
        raise ChangeError(f"{what} cannot be negative.")
    if d == 0 and not allow_zero:
        raise ChangeError(f"{what} must be more than zero.")
    return d


def _today() -> dt.date:
    return dt.date.today()


def _project(s: Session, code: str) -> Any:
    p = s.execute(text(
        "SELECT p.*, pa.name AS customer FROM projects p JOIN parties pa ON pa.id = p.party_id WHERE p.code = :c"), {"c": code}).first()
    if not p:
        raise ChangeError("Project not found.", 404)
    return p


def _get(s: Session, cid: Any) -> Any:
    r = s.execute(text("SELECT * FROM change_orders WHERE id = CAST(:i AS uuid)"), {"i": str(cid)}).first()
    if not r:
        raise ChangeError("Change order not found.", 404)
    return r


# ---- lines --------------------------------------------------------------------------------------------------

def _materials(s: Session, code: str) -> dict[str, dict[str, Any]]:
    from ..supply import procurement
    procurement.ensure_materials(s, code, "system")
    return {m["id"]: m for m in procurement.materials(s, code)}


def _floor(m: dict[str, Any]) -> Decimal:
    """A line cannot go below what is on purchase orders, approved, waiting or in draft."""
    return Decimal(m["ordered"]) + Decimal(m["in_progress"])


def clean_lines(s: Session, code: str, raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Changes to existing lines ({material_id, qty}) and new lines ({item_code, qty, rate} or typed {name, unit, qty, rate})."""
    from ..supply.procurement import cat_labels
    mats = _materials(s, code)
    items = {r.code: r for r in s.execute(text("SELECT code, name, category, unit, unit_cost FROM items WHERE active"))}
    labels = cat_labels(s)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, x in enumerate(raw or [], 1):
        mid = str(x.get("material_id") or "")
        if mid:
            m = mats.get(mid)
            if not m:
                raise ChangeError(f"Line {i}: that line is not on this project's materials list.")
            if mid in seen:
                raise ChangeError(f"{m['name']} is changed twice. Use one line.")
            seen.add(mid)
            to = _num(x.get("qty"), f"{m['name']}: new quantity")
            frm = Decimal(m["qty"])
            if to == frm:
                continue
            floor = _floor(m)
            if to < floor:
                raise ChangeError(f"{m['name']}: {_qty(floor)} {m['unit']} is already on purchase orders, so the quantity cannot go below that.")
            rate = Decimal(m["budget_rate"])
            out.append({"action": "remove" if to == 0 else "change", "material_id": mid, "item_code": m["item_code"], "name": m["name"],
                        "category": m["category"], "unit": m["unit"], "qty_from": _qty(frm), "qty_to": _qty(to),
                        "budget_rate": _money(rate), "value": _money((to - frm) * rate)})
            continue
        code_ = str(x.get("item_code") or "").strip().upper()
        it = items.get(code_) if code_ else None
        if code_ and not it:
            raise ChangeError(f"Line {i}: {code_} is not an active item in the item master.")
        name = it.name if it else " ".join(str(x.get("name") or "").split())[:200]
        if not name:
            continue                                     # an empty row
        unit = it.unit if it else " ".join(str(x.get("unit") or "").split())[:20]
        if not unit:
            raise ChangeError(f"{name}: enter the unit.")
        category = it.category if it else "general"
        if it and category not in labels:
            raise ChangeError(f"{name}: items in this category are not bought for projects.")
        qty = _num(x.get("qty"), f"{name}: quantity", allow_zero=False)
        rate = _num(x.get("rate") if x.get("rate") not in (None, "") else (it.unit_cost if it else 0), f"{name}: budget rate")
        out.append({"action": "add", "material_id": None, "item_code": it.code if it else None, "name": name, "category": category,
                    "unit": unit, "qty_from": "0", "qty_to": _qty(qty), "budget_rate": _money(rate), "value": _money(qty * rate)})
    return out


def from_design(s: Session, code: str) -> dict[str, Any]:
    """Lines that bring the materials list in line with the latest approved revision of the project's design."""
    d = s.execute(text(
        "SELECT d2.id, d2.number, d2.revision, d2.bom, d2.approved_at, d1.revision AS won_revision FROM projects p "
        "JOIN quotations q ON q.id = p.quotation_id JOIN designs d1 ON d1.id = q.design_id "
        "JOIN designs d2 ON d2.opportunity_id = d1.opportunity_id AND d2.status = 'approved' WHERE p.code = :c"), {"c": code}).first()
    if not d:
        raise ChangeError("This project has no approved design to compare with.")
    done = s.execute(text("SELECT number FROM change_orders WHERE project_code = :c AND design_id = :d AND status <> 'cancelled'"),
                     {"c": code, "d": d.id}).scalar_one_or_none()
    mats = [m for m in _materials(s, code).values()]
    by_code: dict[str, list[dict[str, Any]]] = {}
    for m in mats:
        if m["item_code"]:
            by_code.setdefault(m["item_code"], []).append(m)
    from ..supply.procurement import cat_labels
    labels = cat_labels(s)
    want: dict[str, dict[str, Any]] = {}
    for b in d.bom:
        if b.get("category") in labels and b.get("code"):
            w = want.setdefault(b["code"], {**b, "qty": Decimal(0)})
            w["qty"] += Decimal(str(b["qty"]))
    lines: list[dict[str, Any]] = []
    for c, b in want.items():
        have = by_code.get(c, [])
        total = sum((Decimal(m["qty"]) for m in have), Decimal(0))
        if not have:
            lines.append({"item_code": c, "qty": _qty(b["qty"]), "rate": str(b["unit_cost"])})
        elif total != b["qty"]:
            # Change the last line of that item; earlier ones keep what they have.
            m = have[-1]
            lines.append({"material_id": m["id"], "qty": _qty(max(Decimal(m["qty"]) + b["qty"] - total, _floor(m)))})
    for c, have in by_code.items():
        if c not in want and any(m["source"] == "bom" for m in have):
            for m in have:
                if m["source"] == "bom" and Decimal(m["qty"]) > _floor(m):
                    lines.append({"material_id": m["id"], "qty": _qty(_floor(m))})
    return {"design_id": str(d.id), "design": f"{d.number} revision {d.revision}", "won_revision": d.won_revision,
            "approved_at": d.approved_at.isoformat() if d.approved_at else None, "already": done,
            "lines": clean_lines(s, code, lines)}


# ---- create, edit, submit -----------------------------------------------------------------------------------

def _fields(s: Session, code: str, kind: str, body: dict[str, Any]) -> dict[str, Any]:
    title = " ".join(str(body.get("title") or "").split())[:160]
    if len(title) < 5:
        raise ChangeError("Give the change a short title, for example Add a 20 kWp carport.")
    reason = str(body.get("reason") or "").strip()[:2000]
    lines = clean_lines(s, code, body.get("lines") or [])
    materials = sum((Decimal(x["value"]) for x in lines), Decimal(0))
    other = _num(body.get("other_cost") or 0, "Other cost", allow_negative=True)
    note = " ".join(str(body.get("other_cost_note") or "").split())[:300]
    if other != 0 and len(note) < 3:
        raise ChangeError("Say what the other cost is for, for example extra labour or crane hire.")
    out: dict[str, Any] = {"title": title, "reason": reason, "lines": lines, "materials_change": materials.quantize(CENT, ROUND_HALF_UP),
                           "other_cost": other.quantize(CENT, ROUND_HALF_UP), "other_cost_note": note,
                           "cost_change": (materials + other).quantize(CENT, ROUND_HALF_UP),
                           "contract_change": Decimal(0), "billing": None, "new_target": None,
                           "customer_ref": " ".join(str(body.get("customer_ref") or "").split())[:120],
                           "design_id": None}
    if body.get("design_id"):
        ok = s.execute(text(
            "SELECT d2.id FROM projects p JOIN quotations q ON q.id = p.quotation_id JOIN designs d1 ON d1.id = q.design_id "
            "JOIN designs d2 ON d2.opportunity_id = d1.opportunity_id WHERE p.code = :c AND d2.id::text = :d"),
            {"c": code, "d": str(body["design_id"])}).first()
        if not ok:
            raise ChangeError("That design is not this project's.")
        out["design_id"] = str(body["design_id"])
    if kind == "customer":
        out["contract_change"] = _num(body.get("contract_change") or 0, "Change in contract value", allow_negative=True).quantize(CENT, ROUND_HALF_UP)
        if out["contract_change"] != 0:
            billing = body.get("billing") or ("own" if out["contract_change"] > 0 else "spread")
            if billing not in BILLING:
                raise ChangeError("Choose how the change is billed.")
            if billing == "own" and out["contract_change"] < 0:
                raise ChangeError("A reduction cannot be a milestone of its own: spread it over the milestones not yet billed.")
            out["billing"] = billing
        if body.get("new_target"):
            try:
                out["new_target"] = dt.date.fromisoformat(str(body["new_target"]))
            except ValueError:
                raise ChangeError("New target date: enter a date.") from None
    return out


def _save(s: Session, cid: Any, f: dict[str, Any]) -> None:
    import json
    s.execute(text(
        "UPDATE change_orders SET title = :t, reason = :r, lines = CAST(:l AS jsonb), materials_change = :mc, other_cost = :oc, "
        "other_cost_note = :on, cost_change = :cc, contract_change = :k, billing = :b, new_target = :nt, customer_ref = :cr, "
        "design_id = CAST(:d AS uuid), updated_at = now() WHERE id = :i"),
        {"i": cid, "t": f["title"], "r": f["reason"], "l": json.dumps(f["lines"]), "mc": f["materials_change"], "oc": f["other_cost"],
         "on": f["other_cost_note"], "cc": f["cost_change"], "k": f["contract_change"], "b": f["billing"], "nt": f["new_target"],
         "cr": f["customer_ref"], "d": f["design_id"]})


def create(s: Session, code: str, kind: str, body: dict[str, Any], email: str) -> dict[str, Any]:
    p = _project(s, code)
    if kind not in KINDS:
        raise ChangeError("Choose a customer change or a materials revision.")
    if p.stage == "handed_over":
        raise ChangeError("This project is handed over. A change after handover is a new order.")
    f = _fields(s, code, kind, body)
    cid: Any = s.execute(text(
        "INSERT INTO change_orders (tenant_id, number, project_code, kind, title, created_by) "
        "VALUES (current_setting('app.tenant_id')::uuid, :n, :c, :k, :t, :e) RETURNING id"),
        {"n": next_number(s, "CO"), "c": code, "k": kind, "t": f["title"], "e": email}).scalar_one()
    _save(s, cid, f)
    return detail(s, cid, email)


def update(s: Session, cid: Any, body: dict[str, Any], email: str) -> dict[str, Any]:
    r = _get(s, cid)
    if r.status != "draft":
        raise ChangeError("Only a draft can be edited. An approver can send it back.", 409)
    _save(s, r.id, _fields(s, r.project_code, r.kind, body))
    return detail(s, r.id, email)


def _has_signed_copy(s: Session, cid: Any) -> bool:
    return bool(s.execute(text("SELECT 1 FROM record_attachments WHERE entity_type = 'change_order' AND entity_id = :i "
                               "AND category = 'customer_approval' AND deleted_at IS NULL LIMIT 1"), {"i": cid}).first())


def chain_for(r: Any) -> list[str]:
    """Customer changes: Purchase head when materials change, then Finance head and CEO. Materials revisions: Purchase head,
    and Finance head when the budget goes up."""
    if r.kind == "customer":
        return (["purchase_head"] if r.lines else []) + ["finance_head", "ceo"]
    return ["purchase_head"] + (["finance_head"] if Decimal(r.cost_change) > 0 else [])


def submit(s: Session, cid: Any, email: str) -> dict[str, Any]:
    r = _get(s, cid)
    if r.status != "draft":
        raise ChangeError("This change order has already been sent for approval.", 409)
    # Checked again: orders may have been raised since the draft was saved.
    _save(s, r.id, _fields(s, r.project_code, r.kind, {**_as_body(r)}))
    r = _get(s, cid)
    nothing = not r.lines and Decimal(r.other_cost) == 0 and Decimal(r.contract_change) == 0 and r.new_target is None
    if nothing:
        raise ChangeError("This change order changes nothing yet. Add a line, a cost, a contract value or a new date.")
    if r.kind == "customer" and not _has_signed_copy(s, r.id):
        raise ChangeError("Attach the customer's signed approval first: their signed copy of this change order, or their email agreeing to it.")
    try:
        chain = ap.plan(chain_for(r), approval_store.holders(s), email, _today())
    except ap.ApprovalError as err:
        raise ChangeError(str(err)) from None
    rnd = int(s.execute(text("SELECT coalesce(max(round), 0) FROM approval_steps WHERE doc_type = 'change_order' AND doc_id = :i"),
                        {"i": r.id}).scalar_one()) + 1
    for seq, duty in enumerate(chain, 1):
        s.execute(text("INSERT INTO approval_steps (tenant_id, doc_type, doc_id, round, seq, duty, reasons) "
                       "VALUES (current_setting('app.tenant_id')::uuid, 'change_order', :i, :r, :q, :d, :why)"),
                  {"i": r.id, "r": rnd, "q": seq, "d": duty, "why": KINDS[r.kind]})
    s.execute(text("UPDATE change_orders SET status = 'pending_approval', submitted_by = :e, submitted_at = now(), return_note = NULL, "
                   "updated_at = now() WHERE id = :i"), {"i": r.id, "e": email})
    return detail(s, r.id, email)


def _as_body(r: Any) -> dict[str, Any]:
    lines = []
    for x in r.lines:
        if x["action"] == "add":
            lines.append({"item_code": x["item_code"], "name": x["name"], "unit": x["unit"], "qty": x["qty_to"], "rate": x["budget_rate"]})
        else:
            lines.append({"material_id": x["material_id"], "qty": x["qty_to"]})
    return {"title": r.title, "reason": r.reason, "lines": lines, "other_cost": str(r.other_cost), "other_cost_note": r.other_cost_note,
            "contract_change": str(r.contract_change), "billing": r.billing, "new_target": r.new_target.isoformat() if r.new_target else None,
            "customer_ref": r.customer_ref, "design_id": str(r.design_id) if r.design_id else None}


def cancel(s: Session, cid: Any, email: str) -> dict[str, Any]:
    r = _get(s, cid)
    if r.status != "draft":
        raise ChangeError("Only a draft can be cancelled. An approver can send it back first.", 409)
    s.execute(text("UPDATE change_orders SET status = 'cancelled', updated_at = now() WHERE id = :i"), {"i": r.id})
    return detail(s, r.id, email)


# ---- approval ------------------------------------------------------------------------------------------------

def _steps(s: Session, cid: Any) -> list[Any]:
    return list(s.execute(text(
        "SELECT a.*, u.full_name AS acted_name FROM approval_steps a LEFT JOIN users u ON u.email = a.acted_by "
        "WHERE a.doc_type = 'change_order' AND a.doc_id = :i AND a.round = (SELECT max(round) FROM approval_steps "
        "WHERE doc_type = 'change_order' AND doc_id = :i) ORDER BY a.seq"), {"i": cid}))


def _can_act(s: Session, r: Any, email: str) -> tuple[Any, str] | None:
    if r.status != "pending_approval" or email == r.submitted_by:
        return None
    steps = _steps(s, r.id)
    cur = next((x for x in steps if x.status == "pending"), None)
    if cur is None or any(x.acted_by == email for x in steps if x.status == "approved"):
        return None
    as_ = ap.acting_as(cur.duty, approval_store.holders(s), email, _today())
    return (cur, as_) if as_ else None


def decide(s: Session, cid: Any, email: str, approve: bool, note: str) -> dict[str, Any]:
    r = _get(s, cid)
    if r.status != "pending_approval":
        raise ChangeError("This change order is not waiting for approval.", 409)
    if email == r.submitted_by:
        raise ChangeError("You sent this change order for approval, so someone else must decide it.", 409)
    got = _can_act(s, r, email)
    if not got:
        steps = _steps(s, r.id)
        cur = next((x for x in steps if x.status == "pending"), None)
        if cur and any(x.acted_by == email for x in steps if x.status == "approved"):
            raise ChangeError("You have already approved an earlier step; each step needs a different person.", 409)
        raise ChangeError(f"This step is for the {ap.DUTIES[cur.duty] if cur else 'approver'}. You do not hold that duty or stand in for it today.", 403)
    step, as_ = got
    note = note.strip()[:1000]
    if approve:
        s.execute(text("UPDATE approval_steps SET status = 'approved', acted_by = :e, acted_as = :a, note = :n, acted_at = now() WHERE id = :i"),
                  {"i": step.id, "e": email, "a": as_, "n": note or None})
        if not any(x.status == "pending" for x in _steps(s, r.id)):
            applied = _apply(s, r, email)
            import json
            s.execute(text("UPDATE change_orders SET status = 'approved', approved_at = now(), applied = CAST(:a AS jsonb), updated_at = now() "
                           "WHERE id = :i"), {"i": r.id, "a": json.dumps(applied)})
    else:
        if len(note) < 5:
            raise ChangeError("Say what should change, so whoever raised it knows what to do.")
        s.execute(text("UPDATE approval_steps SET status = 'returned', acted_by = :e, acted_as = :a, note = :n, acted_at = now() WHERE id = :i"),
                  {"i": step.id, "e": email, "a": as_, "n": note})
        s.execute(text("UPDATE approval_steps SET status = 'cancelled' WHERE doc_type = 'change_order' AND doc_id = :i AND status = 'pending'"),
                  {"i": r.id})
        s.execute(text("UPDATE change_orders SET status = 'draft', return_note = :n, updated_at = now() WHERE id = :i"),
                  {"i": r.id, "n": f"{ap.DUTIES[step.duty]}: {note}"})
    return detail(s, r.id, email)


def _apply(s: Session, r: Any, email: str) -> dict[str, Any]:
    """The last approval: the materials list, the budget, and for a customer change the contract, milestones and target date."""
    mats = _materials(s, r.project_code)
    seq = int(s.execute(text("SELECT coalesce(max(seq), 0) FROM project_materials WHERE project_code = :c"), {"c": r.project_code}).scalar_one())
    for x in r.lines:
        if x["action"] == "add":
            seq += 1
            s.execute(text(
                "INSERT INTO project_materials (tenant_id, project_code, seq, item_code, name, category, unit, qty, budget_rate, source, "
                "change_order_id, created_by) VALUES (current_setting('app.tenant_id')::uuid, :c, :q, :ic, :n, :cat, :u, :qty, :rt, 'change', :co, :by)"),
                {"c": r.project_code, "q": seq, "ic": x["item_code"], "n": x["name"], "cat": x["category"], "u": x["unit"],
                 "qty": Decimal(x["qty_to"]), "rt": Decimal(x["budget_rate"]), "co": r.id, "by": email})
            continue
        m = mats.get(x["material_id"])
        if not m:
            raise ChangeError(f"{x['name']} is no longer on the materials list.")
        if Decimal(m["qty"]) != Decimal(x["qty_from"]):
            raise ChangeError(f"{x['name']} has changed since this change order was raised ({m['qty']} now, {x['qty_from']} then). "
                              "Send it back so it can be raised again.", 409)
        if Decimal(x["qty_to"]) < _floor(m):
            raise ChangeError(f"{x['name']}: {_qty(_floor(m))} {m['unit']} is now on purchase orders, more than the new quantity. "
                              "Send it back to correct it.", 409)
        s.execute(text("UPDATE project_materials SET qty = :q, revised_by = :co WHERE id = CAST(:i AS uuid)"),
                  {"q": Decimal(x["qty_to"]), "co": r.id, "i": x["material_id"]})
    p = _project(s, r.project_code)
    cost = Decimal(r.cost_change)
    applied: dict[str, Any] = {"budget_from": _money(p.budget_cost), "budget_to": _money(p.budget_cost + cost)}
    s.execute(text("UPDATE projects SET budget_cost = budget_cost + :c, estimate_to_complete = greatest(estimate_to_complete + :c, 0) "
                   "WHERE code = :p"), {"c": cost, "p": r.project_code})
    if r.kind == "customer":
        k = Decimal(r.contract_change)
        if k != 0:
            new_contract = p.contract_value + k
            if new_contract <= 0:
                raise ChangeError("The contract value would fall to zero or below.")
            applied["contract_from"], applied["contract_to"] = _money(p.contract_value), _money(new_contract)
            applied["milestones"] = _milestones(s, r, p.contract_value, new_contract, email)
            s.execute(text("UPDATE projects SET contract_value = :v WHERE code = :p"), {"v": new_contract, "p": r.project_code})
        if r.new_target:
            applied["target_from"], applied["target_to"] = p.target_commissioning.isoformat(), r.new_target.isoformat()
            s.execute(text("UPDATE projects SET target_commissioning = :d WHERE code = :p"), {"d": r.new_target, "p": r.project_code})
    return applied


def _milestones(s: Session, r: Any, old: Decimal, new: Decimal, email: str) -> list[dict[str, str]]:
    """Billing follows the change. Invoiced milestones, and those with a proforma sent, keep their amounts; the share of
    every milestone is worked out again from the new contract value so the plan still adds up to 100%."""
    rows = s.execute(text(
        "SELECT m.id, m.seq, m.name, m.amount, m.percent, "
        "EXISTS (SELECT 1 FROM finance_documents d WHERE d.milestone_id = m.id) "
        "OR EXISTS (SELECT 1 FROM proforma_invoices f WHERE f.milestone_id = m.id AND f.status = 'issued') AS fixed "
        "FROM project_milestones m WHERE m.project_code = :p ORDER BY m.seq, m.created_at"), {"p": r.project_code}).all()
    if not rows:
        return []
    k = Decimal(r.contract_change)
    amounts = {x.id: Decimal(x.amount) for x in rows}
    open_ = [x for x in rows if not x.fixed]
    new_row: dict[str, Any] | None = None
    if r.billing == "own":
        new_row = {"name": f"{r.number}: {r.title}"[:120], "amount": k}
    else:
        base = sum((amounts[x.id] for x in open_), Decimal(0))
        if not open_ or base + k <= 0:
            raise ChangeError("The milestones not yet billed cannot absorb this reduction. Finance raises a credit note instead; "
                              "send this back and record the change without a contract value.")
        left = k
        for i, x in enumerate(open_):
            share = left if i == len(open_) - 1 else (k * amounts[x.id] / base).quantize(CENT, ROUND_HALF_UP)
            amounts[x.id] += share
            left -= share
            if amounts[x.id] <= 0:
                raise ChangeError(f"{x.name} would fall to zero. Finance can change the milestones first; then approve again.")
    total = sum(amounts.values(), Decimal(0)) + (new_row["amount"] if new_row else Decimal(0))
    assert total == new, (total, new)
    # Invoiced milestones keep their share as it was. The others get their share of the new contract to three decimals,
    # and the last one takes what is left of 100% - as when Finance saves the milestones, where the last open milestone
    # takes the remainder of the contract value.
    fixed_ids = {x.id for x in rows if x.fixed}
    pcts = {mid: (Decimal(next(x.percent for x in rows if x.id == mid)) if mid in fixed_ids
                  else (a / new * 100).quantize(Decimal("0.001"), ROUND_HALF_UP)) for mid, a in amounts.items()}
    new_pct = (new_row["amount"] / new * 100).quantize(Decimal("0.001"), ROUND_HALF_UP) if new_row else Decimal(0)
    gap = Decimal(100) - sum(pcts.values(), Decimal(0)) - new_pct
    if new_row:
        new_pct += gap
    elif open_:
        pcts[open_[-1].id] += gap
    if (new_pct if new_row else min((pcts[x.id] for x in open_), default=Decimal(1))) <= 0:
        raise ChangeError("The billing shares do not work out. Finance can adjust the milestones first; then approve again.")
    for x in rows:
        if x.id in fixed_ids:
            continue
        s.execute(text("UPDATE project_milestones SET amount = :a, percent = :p WHERE id = :i"),
                  {"a": amounts[x.id], "p": pcts[x.id], "i": x.id})
    out = [{"name": x.name, "from": _money(Decimal(x.amount)), "to": _money(amounts[x.id])} for x in rows if amounts[x.id] != Decimal(x.amount)]
    if new_row:
        seq = max(x.seq for x in rows) + 1
        s.execute(text("INSERT INTO project_milestones (tenant_id, project_code, seq, name, percent, amount, created_by) VALUES "
                       "(current_setting('app.tenant_id')::uuid, :p, :q, :n, :pc, :a, :by)"),
                  {"p": r.project_code, "q": seq, "n": new_row["name"], "pc": new_pct, "a": new_row["amount"], "by": email})
        out.append({"name": new_row["name"], "from": "0.00", "to": _money(new_row["amount"])})
    return out


# ---- reading -------------------------------------------------------------------------------------------------

def _names(s: Session) -> dict[str, str]:
    return {r.email: r.full_name for r in s.execute(text("SELECT email, full_name FROM users"))}


def _row(r: Any, names: dict[str, str]) -> dict[str, Any]:
    return {"id": str(r.id), "number": r.number, "project": r.project_code, "kind": r.kind, "kind_label": KINDS[r.kind], "title": r.title,
            "status": r.status, "status_label": STATUS[r.status], "contract_change": _money(r.contract_change),
            "cost_change": _money(r.cost_change), "lines": len(r.lines), "created_by": names.get(r.created_by, r.created_by),
            "created_at": r.created_at.isoformat(), "approved_at": r.approved_at.isoformat() if r.approved_at else None,
            "returned": bool(r.return_note) and r.status == "draft"}


def project_list(s: Session, code: str) -> dict[str, Any]:
    p = _project(s, code)
    names = _names(s)
    rows = s.execute(text("SELECT * FROM change_orders WHERE project_code = :c ORDER BY created_at DESC"), {"c": code}).all()
    approved = [r for r in rows if r.status == "approved"]
    design = None
    try:
        fd = s.execute(text(
            "SELECT d2.id, d2.number, d2.revision, d1.id AS won FROM projects p JOIN quotations q ON q.id = p.quotation_id "
            "JOIN designs d1 ON d1.id = q.design_id JOIN designs d2 ON d2.opportunity_id = d1.opportunity_id AND d2.status = 'approved' "
            "WHERE p.code = :c"), {"c": code}).first()
        if fd and fd.id != fd.won and not any(r.design_id == fd.id and r.status != "cancelled" for r in rows):
            design = {"id": str(fd.id), "label": f"{fd.number} revision {fd.revision}"}
    except Exception:  # pragma: no cover - a project without a quotation
        design = None
    return {"project": code, "name": p.name, "customer": p.customer, "open": p.stage != "handed_over",
            "contract_value": _money(p.contract_value), "budget_cost": _money(p.budget_cost),
            "approved_contract_change": _money(sum((Decimal(r.contract_change) for r in approved), Decimal(0))),
            "approved_cost_change": _money(sum((Decimal(r.cost_change) for r in approved), Decimal(0))),
            "new_design": design, "items": [_row(r, names) for r in rows]}


def detail(s: Session, cid: Any, viewer: str) -> dict[str, Any]:
    r = _get(s, cid)
    p = _project(s, r.project_code)
    names = _names(s)
    steps = _steps(s, r.id)
    can = _can_act(s, r, viewer)
    out = _row(r, names)
    out.update({
        "reason": r.reason, "line_items": r.lines, "materials_change": _money(r.materials_change), "other_cost": _money(r.other_cost),
        "other_cost_note": r.other_cost_note, "billing": r.billing, "billing_label": BILLING.get(r.billing or "", ""),
        "new_target": r.new_target.isoformat() if r.new_target else None, "customer_ref": r.customer_ref,
        "design_id": str(r.design_id) if r.design_id else None, "return_note": r.return_note, "applied": r.applied,
        "project_name": p.name, "customer": p.customer, "contract_value": _money(p.contract_value), "budget_cost": _money(p.budget_cost),
        "target": p.target_commissioning.isoformat(), "submitted_by": names.get(r.submitted_by or "", r.submitted_by),
        "margin_change": _money(Decimal(r.contract_change) - Decimal(r.cost_change)),
        "signed_copy": _has_signed_copy(s, r.id),
        "chain": [ap.DUTIES[d] for d in chain_for(r)],
        "steps": [{"duty": ap.DUTIES[x.duty], "status": x.status, "by": x.acted_name or x.acted_by, "as": x.acted_as, "note": x.note,
                   "at": x.acted_at.isoformat() if x.acted_at else None} for x in steps],
        "can_decide": bool(can), "acting_as": can[1] if can else None,
        "waiting_for": next((ap.DUTIES[x.duty] for x in steps if x.status == "pending"), None) if r.status == "pending_approval" else None,
    })
    if r.status == "draft":
        # What the editor needs: the materials list with how low each line can go, and the item master to add from.
        from ..supply.procurement import cat_labels
        labels = cat_labels(s)
        out["materials"] = [{"id": m["id"], "item_code": m["item_code"], "name": m["name"], "category_label": m["category_label"], "unit": m["unit"],
                             "qty": m["qty"], "floor": _qty(_floor(m)), "budget_rate": m["budget_rate"]}
                            for m in _materials(s, r.project_code).values() if Decimal(m["qty"]) > 0 or Decimal(m["ordered"]) > 0]
        out["items"] = [{"code": i.code, "name": i.name, "unit": i.unit, "category_label": labels.get(i.category, i.category), "unit_cost": _money(i.unit_cost)}
                        for i in s.execute(text("SELECT code, name, unit, category, unit_cost FROM items WHERE active ORDER BY category, name"))
                        if i.category in labels]
    return out


def waiting_for(s: Session, email: str) -> list[dict[str, Any]]:
    names = _names(s)
    out = []
    for r in s.execute(text("SELECT * FROM change_orders WHERE status = 'pending_approval' ORDER BY submitted_at")).all():
        got = _can_act(s, r, email)
        if got:
            out.append({**_row(r, names), "kind_of": "change_order", "duty": ap.DUTIES[got[0].duty], "acting_as": got[1],
                        "submitted_by": names.get(r.submitted_by or "", r.submitted_by),
                        "submitted_at": r.submitted_at.isoformat() if r.submitted_at else None})
    return out


def mask(d: dict[str, Any], level: str) -> dict[str, Any]:
    """Cost figures follow project cost visibility: margin-level roles see the margin change, prices-level roles neither."""
    if level == "full":
        return d
    hide = ["cost_change", "materials_change", "other_cost", "budget_cost", "approved_cost_change"]
    if level == "prices":
        hide.append("margin_change")
    out: dict[str, Any] = {k: (None if k in hide else v) for k, v in d.items()}
    if out.get("materials"):
        out["materials"] = [{**x, "budget_rate": None} for x in out["materials"]]
    if out.get("items"):
        out["items"] = [{**x, "unit_cost": None} for x in out["items"]]
    if out.get("line_items"):
        out["line_items"] = [{**x, "budget_rate": None, "value": None} for x in out["line_items"]]
    if out.get("items"):
        out["items"] = [{**x, "cost_change": None} for x in out["items"]]
    if out.get("applied"):
        out["applied"] = {k: v for k, v in out["applied"].items() if not k.startswith("budget")}
    return out
