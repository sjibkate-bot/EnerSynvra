"""Work orders: services and subcontracted work on a project, paid on measured work with retention.

A work order lists the work at rates per unit (per kWp installed, per metre of trench, per visit, or a lump sum as one
unit). It is approved like a purchase order and its value is committed against the project's budget. Work done is
measured at site and certified by a second person; Finance bills certified measurements, holding back the retention
percentage, which is released after handover. A work order the subcontractor cannot finish is closed: what was measured
stays, and the rest goes back to the budget.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..platform import approval_store
from ..platform import approvals as ap
from ..platform.numbering import next_number
from .procurement import ProcError, policy

CENT = Decimal("0.01")
STATUS = {"draft": "Draft", "pending_approval": "Waiting for approval", "approved": "Approved", "closed": "Closed", "cancelled": "Cancelled"}
MEASURE_STATUS = {"recorded": "Waiting to be certified", "certified": "Certified, not billed", "billed": "Billed", "rejected": "Rejected"}
UNITS = ["kWp", "m", "m²", "m³", "nos", "set", "day", "visit", "trip", "lump sum"]
GST_RATES = (Decimal(0), Decimal(5), Decimal(12), Decimal(18), Decimal(28))


def _today() -> dt.date:
    return dt.date.today()


def _money(v: Decimal) -> str:
    return f"{Decimal(v).quantize(CENT, ROUND_HALF_UP):f}"


def _qty(v: Decimal) -> str:
    v = Decimal(v)
    return f"{v.normalize():f}" if v == v.to_integral_value() else f"{v.quantize(Decimal('0.001')).normalize():f}"


def _num(v: Any, what: str, allow_zero: bool = False) -> Decimal:
    try:
        d = Decimal(str(v).replace(",", "").strip())
    except InvalidOperation:
        raise ProcError(f"{what}: enter a number.") from None
    if not d.is_finite() or d < 0 or (d == 0 and not allow_zero) or d > Decimal("100000000000"):
        raise ProcError(f"{what} must be {'zero or ' if allow_zero else ''}more than zero.")
    return d


def _get(s: Session, wid: Any) -> Any:
    r = s.execute(text("SELECT w.*, v.name AS vendor, v.gstin AS vendor_gstin FROM work_orders w "
                       "JOIN vendors v ON v.id = w.vendor_id WHERE w.id = CAST(:i AS uuid)"), {"i": str(wid)}).first()
    if not r:
        raise ProcError("Work order not found.", 404)
    return r


def _project(s: Session, code: str) -> Any:
    p = s.execute(text("SELECT p.*, pa.name AS customer FROM projects p JOIN parties pa ON pa.id = p.party_id WHERE p.code = :c"),
                  {"c": code}).first()
    if not p:
        raise ProcError("Project not found.", 404)
    return p


# ---- the order -------------------------------------------------------------------------------------------------

def _lines(raw: list[dict[str, Any]], keep: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    out = []
    for i, x in enumerate(raw or [], 1):
        desc = " ".join(str(x.get("description") or "").split())[:300]
        if not desc:
            continue
        if len(desc) < 3:
            raise ProcError(f"Line {i}: describe the work.")
        unit = " ".join(str(x.get("unit") or "").split())[:20]
        if not unit:
            raise ProcError(f"{desc}: choose the unit it is measured in.")
        qty = _num(x.get("qty"), f"{desc}: quantity")
        rate = _num(x.get("rate"), f"{desc}: rate", allow_zero=True)
        lid = str(x.get("id") or "")
        if not keep or lid not in keep:
            lid = str(uuid.uuid4())
        out.append({"id": lid, "description": desc, "unit": unit, "qty": _qty(qty), "rate": _money(rate),
                    "sac": " ".join(str(x.get("sac") or "").split())[:10], "amount": _money(qty * rate)})
    if not out:
        raise ProcError("Add at least one line of work.")
    return out


def _fields(s: Session, body: dict[str, Any], keep: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    from ..finance import setup
    title = " ".join(str(body.get("title") or "").split())[:160]
    if len(title) < 5:
        raise ProcError("Give the work order a title, for example Installation and commissioning of the rooftop plant.")
    v = s.execute(text("SELECT id, name, approved_at IS NOT NULL AS approved, supplies FROM vendors WHERE id::text = :i"),
                  {"i": str(body.get("vendor_id") or "")}).first()
    if not v:
        raise ProcError("Choose the subcontractor or service provider.")
    if not v.approved:
        raise ProcError(f"{v.name} is not approved yet. Approve the vendor first.")
    if not any(x.get("category") == "service" for x in v.supplies or []):
        raise ProcError(f"{v.name} is not approved for services and installation. Add that to the vendor's approved categories first.")
    lines = _lines(body.get("lines") or [], keep)
    gst = Decimal(str(body.get("gst_rate") if body.get("gst_rate") not in (None, "") else 18))
    if gst not in GST_RATES:
        raise ProcError("Choose a GST rate: 0, 5, 12, 18 or 28%.")
    ret = _num(body.get("retention_pct") if body.get("retention_pct") not in (None, "") else 10, "Retention", allow_zero=True)
    if ret > 20:
        raise ProcError("Retention is at most 20%.")
    nature = body.get("tds_nature") or "contractor_firm"
    try:
        found = setup.tds_nature(s, nature)
    except Exception:
        found = None
    if found is None:
        raise ProcError("Choose the TDS type for this subcontractor.")
    dates: dict[str, dt.date | None] = {}
    for k in ("start_on", "finish_on"):
        if body.get(k):
            try:
                dates[k] = dt.date.fromisoformat(str(body[k]))
            except ValueError:
                raise ProcError("Enter the dates as dates.") from None
        else:
            dates[k] = None
    if dates["start_on"] and dates["finish_on"] and dates["finish_on"] < dates["start_on"]:
        raise ProcError("The finish date is before the start date.")
    return {"title": title, "scope": str(body.get("scope") or "").strip()[:4000], "vendor_id": v.id, "lines": lines, "gst_rate": gst,
            "retention_pct": ret, "tds_nature": nature, "taxable": sum((Decimal(x["amount"]) for x in lines), Decimal(0)),
            "terms": str(body.get("terms") or "").strip()[:2000], **dates}


def _save(s: Session, wid: Any, f: dict[str, Any]) -> None:
    s.execute(text(
        "UPDATE work_orders SET title = :t, scope = :sc, vendor_id = :v, lines = CAST(:l AS jsonb), gst_rate = :g, retention_pct = :r, "
        "tds_nature = :n, taxable = :tx, start_on = :st, finish_on = :fi, terms = :te, updated_at = now() WHERE id = :i"),
        {"i": wid, "t": f["title"], "sc": f["scope"], "v": f["vendor_id"], "l": json.dumps(f["lines"]), "g": f["gst_rate"], "r": f["retention_pct"],
         "n": f["tds_nature"], "tx": f["taxable"], "st": f["start_on"], "fi": f["finish_on"], "te": f["terms"]})


def create(s: Session, code: str, body: dict[str, Any], email: str) -> dict[str, Any]:
    p = _project(s, code)
    if p.stage == "handed_over":
        raise ProcError("This project is handed over: raise work on an open project.")
    f = _fields(s, body)
    wid: Any = s.execute(text(
        "INSERT INTO work_orders (tenant_id, number, project_code, vendor_id, title, created_by) "
        "VALUES (current_setting('app.tenant_id')::uuid, :n, :c, :v, :t, :e) RETURNING id"),
        {"n": next_number(s, "WO"), "c": code, "v": f["vendor_id"], "t": f["title"], "e": email}).scalar_one()
    _save(s, wid, f)
    return detail(s, wid, email)


def update(s: Session, wid: Any, body: dict[str, Any], email: str) -> dict[str, Any]:
    r = _get(s, wid)
    if r.status != "draft":
        raise ProcError("Only a draft can be edited. An approver can send it back.", 409)
    _save(s, r.id, _fields(s, body, {x["id"]: x for x in r.lines}))
    return detail(s, r.id, email)


def _steps(s: Session, wid: Any) -> list[Any]:
    return list(s.execute(text(
        "SELECT a.*, u.full_name AS acted_name FROM approval_steps a LEFT JOIN users u ON u.email = a.acted_by "
        "WHERE a.doc_type = 'work_order' AND a.doc_id = :i AND a.round = (SELECT max(round) FROM approval_steps "
        "WHERE doc_type = 'work_order' AND doc_id = :i) ORDER BY a.seq"), {"i": wid}))


def submit(s: Session, wid: Any, email: str) -> dict[str, Any]:
    r = _get(s, wid)
    if r.status != "draft":
        raise ProcError("This work order has already been sent for approval.", 409)
    _fields(s, {"title": r.title, "vendor_id": str(r.vendor_id), "lines": r.lines, "gst_rate": str(r.gst_rate),
                "retention_pct": str(r.retention_pct), "tds_nature": r.tds_nature})
    pol = policy(s)
    try:
        chain = ap.plan(pol["steps"], approval_store.holders(s), email, _today())
    except ap.ApprovalError as err:
        raise ProcError(str(err)) from None
    rnd = int(s.execute(text("SELECT coalesce(max(round), 0) FROM approval_steps WHERE doc_type = 'work_order' AND doc_id = :i"),
                        {"i": r.id}).scalar_one()) + 1
    for seq, duty in enumerate(chain, 1):
        s.execute(text("INSERT INTO approval_steps (tenant_id, doc_type, doc_id, round, seq, duty, reasons) "
                       "VALUES (current_setting('app.tenant_id')::uuid, 'work_order', :i, :r, :q, :d, 'Purchase approvals')"),
                  {"i": r.id, "r": rnd, "q": seq, "d": duty})
    s.execute(text("UPDATE work_orders SET status = 'pending_approval', submitted_by = :e, submitted_at = now(), return_note = NULL, "
                   "updated_at = now() WHERE id = :i"), {"i": r.id, "e": email})
    return detail(s, r.id, email)


def _can_act(s: Session, r: Any, email: str) -> tuple[Any, str] | None:
    if r.status != "pending_approval" or email == r.submitted_by:
        return None
    steps = _steps(s, r.id)
    cur = next((x for x in steps if x.status == "pending"), None)
    if cur is None or any(x.acted_by == email for x in steps if x.status == "approved"):
        return None
    as_ = ap.acting_as(cur.duty, approval_store.holders(s), email, _today())
    return (cur, as_) if as_ else None


def decide(s: Session, wid: Any, email: str, approve: bool, note: str) -> dict[str, Any]:
    r = _get(s, wid)
    if r.status != "pending_approval":
        raise ProcError("This work order is not waiting for approval.", 409)
    if email == r.submitted_by:
        raise ProcError("You sent this work order for approval, so someone else must approve it.", 409)
    got = _can_act(s, r, email)
    if not got:
        raise ProcError("This step is for someone else, or you have already approved an earlier step.", 403)
    step, as_ = got
    note = note.strip()[:1000]
    if approve:
        s.execute(text("UPDATE approval_steps SET status = 'approved', acted_by = :e, acted_as = :a, note = :n, acted_at = now() WHERE id = :i"),
                  {"i": step.id, "e": email, "a": as_, "n": note or None})
        if not any(x.status == "pending" for x in _steps(s, r.id)):
            s.execute(text("UPDATE work_orders SET status = 'approved', approved_at = now(), updated_at = now() WHERE id = :i"), {"i": r.id})
            # Committed against the project, as an approved purchase order is.
            s.execute(text("UPDATE projects SET committed_cost = committed_cost + :t, estimate_to_complete = greatest(estimate_to_complete - :t, 0) "
                           "WHERE code = :c"), {"t": r.taxable, "c": r.project_code})
    else:
        if len(note) < 5:
            raise ProcError("Say what should change, so Purchase knows what to do.")
        s.execute(text("UPDATE approval_steps SET status = 'returned', acted_by = :e, acted_as = :a, note = :n, acted_at = now() WHERE id = :i"),
                  {"i": step.id, "e": email, "a": as_, "n": note})
        s.execute(text("UPDATE approval_steps SET status = 'cancelled' WHERE doc_type = 'work_order' AND doc_id = :i AND status = 'pending'"),
                  {"i": r.id})
        s.execute(text("UPDATE work_orders SET status = 'draft', return_note = :n, updated_at = now() WHERE id = :i"),
                  {"i": r.id, "n": f"{ap.DUTIES[step.duty]}: {note}"})
    return detail(s, r.id, email)


def cancel(s: Session, wid: Any, email: str) -> dict[str, Any]:
    r = _get(s, wid)
    if r.status != "draft":
        raise ProcError("Only a draft can be cancelled. An approved work order is closed instead.", 409)
    s.execute(text("UPDATE work_orders SET status = 'cancelled', updated_at = now() WHERE id = :i"), {"i": r.id})
    return detail(s, r.id, email)


def _measured(s: Session, wid: Any) -> dict[str, dict[str, Decimal]]:
    """Per line: quantity certified or billed, and quantity recorded but not yet certified."""
    out: dict[str, dict[str, Decimal]] = {}
    for m in s.execute(text("SELECT status, lines FROM work_measurements WHERE work_order_id = :i AND status <> 'rejected'"), {"i": wid}):
        for x in m.lines:
            d = out.setdefault(x["line_id"], {"done": Decimal(0), "waiting": Decimal(0)})
            d["done" if m.status in ("certified", "billed") else "waiting"] += Decimal(x["qty"])
    return out


def close(s: Session, wid: Any, email: str, reason: str) -> dict[str, Any]:
    """The subcontractor cannot finish: keep what was measured, give the rest back to the budget."""
    r = _get(s, wid)
    if r.status != "approved":
        raise ProcError("Only an approved work order can be closed. A draft can be cancelled instead.", 409)
    reason = " ".join(reason.split())[:500]
    if len(reason) < 5:
        raise ProcError("Say why the work order is closed, for example the subcontractor left the site.")
    if s.execute(text("SELECT 1 FROM work_measurements WHERE work_order_id = :i AND status = 'recorded'"), {"i": r.id}).first():
        raise ProcError("A measurement is waiting to be certified. Certify or reject it first.")
    done = _measured(s, r.id)
    used = sum((Decimal(x["rate"]) * done.get(x["id"], {"done": Decimal(0)})["done"] for x in r.lines), Decimal(0))
    released = max(Decimal(r.taxable) - used, Decimal(0)).quantize(CENT, ROUND_HALF_UP)
    s.execute(text("UPDATE work_orders SET status = 'closed', closed_reason = :r, closed_at = now(), released_value = :v, updated_at = now() "
                   "WHERE id = :i"), {"i": r.id, "r": reason, "v": released})
    s.execute(text("UPDATE projects SET committed_cost = greatest(committed_cost - :t, 0), estimate_to_complete = estimate_to_complete + :t "
                   "WHERE code = :c"), {"t": released, "c": r.project_code})
    return detail(s, r.id, email)


# ---- measurement and certification ------------------------------------------------------------------------------

def measure(s: Session, wid: Any, body: dict[str, Any], email: str) -> dict[str, Any]:
    r = _get(s, wid)
    if r.status != "approved":
        raise ProcError("Work is measured against an approved work order.", 409)
    try:
        on = dt.date.fromisoformat(str(body.get("measured_on") or _today().isoformat()))
    except ValueError:
        raise ProcError("Enter the date the work was measured.") from None
    if on > _today():
        raise ProcError("The measurement date cannot be in the future.")
    by_id = {x["id"]: x for x in r.lines}
    done = _measured(s, r.id)
    lines = []
    for raw in body.get("lines") or []:
        x = by_id.get(str(raw.get("line_id") or ""))
        if not x:
            raise ProcError("A measured line is not on this work order.")
        if raw.get("qty") in (None, "", 0, "0"):
            continue
        q = _num(raw.get("qty"), f"{x['description']}: quantity done")
        d = done.get(x["id"], {"done": Decimal(0), "waiting": Decimal(0)})
        left = Decimal(x["qty"]) - d["done"] - d["waiting"]
        if q > left:
            raise ProcError(f"{x['description']}: only {_qty(left)} {x['unit']} is left on the work order"
                            f"{' after the measurements waiting to be certified' if d['waiting'] else ''}. More needs a change to the work order.")
        lines.append({"line_id": x["id"], "description": x["description"], "unit": x["unit"], "qty": _qty(q), "rate": x["rate"],
                      "value": _money(q * Decimal(x["rate"]))})
    if not lines:
        raise ProcError("Enter the quantity done on at least one line.")
    value = sum((Decimal(x["value"]) for x in lines), Decimal(0))
    if value <= 0:
        raise ProcError("The measured work has no value at the work order's rates.")
    s.execute(text("INSERT INTO work_measurements (tenant_id, number, work_order_id, measured_on, lines, value, note, recorded_by) "
                   "VALUES (current_setting('app.tenant_id')::uuid, :n, :w, :d, CAST(:l AS jsonb), :v, :nt, :e)"),
              {"n": next_number(s, "MB"), "w": r.id, "d": on, "l": json.dumps(lines), "v": value,
               "nt": " ".join(str(body.get("note") or "").split())[:500], "e": email})
    return detail(s, r.id, email)


def certify(s: Session, mid: Any, email: str, approve: bool, note: str) -> dict[str, Any]:
    m = s.execute(text("SELECT * FROM work_measurements WHERE id = CAST(:i AS uuid)"), {"i": str(mid)}).first()
    if not m:
        raise ProcError("Measurement not found.", 404)
    if m.status != "recorded":
        raise ProcError("This measurement has already been decided.", 409)
    if m.recorded_by == email:
        raise ProcError("You recorded this measurement, so someone else must certify it.", 409)
    note = " ".join(note.split())[:500]
    if approve:
        s.execute(text("UPDATE work_measurements SET status = 'certified', certified_by = :e, certified_at = now() WHERE id = :i"),
                  {"i": m.id, "e": email})
    else:
        if len(note) < 5:
            raise ProcError("Say what is wrong with the measurement, so it can be measured again.")
        s.execute(text("UPDATE work_measurements SET status = 'rejected', certified_by = :e, certified_at = now(), reject_note = :n WHERE id = :i"),
                  {"i": m.id, "e": email, "n": note})
    return detail(s, m.work_order_id, email)


# ---- bills and retention -----------------------------------------------------------------------------------------

def bill(s: Session, poster: Any, wid: Any, body: dict[str, Any], email: str) -> dict[str, Any]:
    """Finance bills certified measurements: GST at the work order's rate, TDS, and retention held back."""
    from ..finance import documents as docs
    from ..finance import setup
    from ..platform import india
    r = _get(s, wid)
    ids = [str(x) for x in body.get("measurement_ids") or []]
    if not ids:
        raise ProcError("Choose the certified measurements this bill covers.")
    ms = s.execute(text("SELECT * FROM work_measurements WHERE work_order_id = :w AND id::text = ANY(:ids)"), {"w": r.id, "ids": ids}).all()
    if len(ms) != len(set(ids)):
        raise ProcError("A measurement is not on this work order.")
    if any(m.status != "certified" for m in ms):
        raise ProcError("Only certified measurements that are not yet billed can be billed.")
    reference = " ".join(str(body.get("reference") or "").split())[:60]
    if not reference:
        raise ProcError("Enter the subcontractor's invoice number.")
    try:
        on = dt.date.fromisoformat(str(body.get("bill_date") or _today().isoformat()))
    except ValueError:
        raise ProcError("Enter the bill date.") from None
    stated = body.get("taxable")
    taxable = sum((Decimal(m.value) for m in ms), Decimal(0)).quantize(CENT, ROUND_HALF_UP)
    if stated not in (None, "") and abs(Decimal(str(stated)) - taxable) > Decimal("1"):
        raise ProcError(f"The bill says ₹{_money(Decimal(str(stated)))} before GST, but the certified work comes to ₹{_money(taxable)}. "
                        "Ask the subcontractor for a corrected bill, or certify the rest first.")
    try:
        docs._check_date(on, s)
    except docs.FinanceError as e:
        raise ProcError(e.message) from None
    gst = docs.gst_on(taxable, Decimal(r.gst_rate))
    supply = india.supply_type(setup.company_state(s), india.state_of_gstin(r.vendor_gstin) or setup.company_state(s))
    cgst, sgst, igst = setup.split_gst(gst, supply)
    nature = setup.tds_nature(s, r.tds_nature)
    tds = docs.money(taxable * Decimal(nature["rate"]) / 100) if nature else Decimal(0)
    retention = docs.money(taxable * Decimal(r.retention_pct) / 100)
    payable = taxable + gst - tds - retention
    v: Any = s.execute(text("SELECT payment_days FROM vendors WHERE id = :i"), {"i": r.vendor_id}).scalar_one()
    doc_id, number = str(uuid.uuid4()), next_number(s, docs.PREFIX["vendor_bill"])
    try:
        jid = poster.post(f"DOC-{doc_id}", "VENDOR_BILL_POSTED", on, number,
                          {"goods": taxable, "cgst": cgst, "sgst": sgst, "igst": igst, "gst_cost_project": Decimal(0),
                           "tds": tds, "retention": retention, "payable": payable}, {"bill_type": "SUBCONTRACT"}, {"project": r.project_code})
    except docs.FinanceError as e:
        raise ProcError(e.message) from None
    docs._insert(s, doc_id, "vendor_bill", number, on, due=on + dt.timedelta(days=int(v)), vendor_id=r.vendor_id, project=r.project_code,
                 bill_kind="subcontract", description=f"{r.number}: " + ", ".join(m.number for m in ms), reference=reference,
                 taxable=taxable, gst=gst, tds=tds, total=payable, journal_id=jid, by=poster.by, cgst=cgst, sgst=sgst, igst=igst,
                 tds_nature=nature["key"] if nature else None, gst_treatment="itc", retention=retention, work_order_id=r.id)
    for m in ms:
        s.execute(text("UPDATE work_measurements SET status = 'billed', bill_id = :b WHERE id = :i"), {"b": doc_id, "i": m.id})
    return detail(s, r.id, email)


def release_retention(s: Session, poster: Any, wid: Any, email: str, note: str) -> dict[str, Any]:
    """Retention becomes payable: after the project is handed over, or when the work order is closed."""
    from ..finance import documents as docs
    r = _get(s, wid)
    if r.retention_released_at:
        raise ProcError("The retention on this work order has already been released.", 409)
    held = Decimal(s.execute(text("SELECT coalesce(sum(retention), 0) FROM finance_documents WHERE work_order_id = :w AND bill_kind = 'subcontract'"),
                             {"w": r.id}).scalar_one())
    if held <= 0:
        raise ProcError("No retention is held on this work order.")
    stage: Any = s.execute(text("SELECT stage FROM projects WHERE code = :c"), {"c": r.project_code}).scalar_one()
    note = " ".join(note.split())[:300]
    if stage != "handed_over" and r.status != "closed" and len(note) < 5:
        raise ProcError("The project is not handed over yet. Say why the retention is released early.")
    on = _today()
    doc_id, number = str(uuid.uuid4()), next_number(s, docs.PREFIX["vendor_bill"])
    try:
        jid = poster.post(f"RET-{r.id}", "RETENTION_RELEASED", on, number, {"amount": held}, {}, {"project": r.project_code})
    except docs.FinanceError as e:
        raise ProcError(e.message) from None
    docs._insert(s, doc_id, "vendor_bill", number, on, due=on, vendor_id=r.vendor_id, project=r.project_code, bill_kind="retention",
                 description=f"Retention released on {r.number}" + (f": {note}" if note else ""), reference=r.number,
                 total=held, journal_id=jid, by=poster.by, work_order_id=r.id)
    s.execute(text("UPDATE work_orders SET retention_released_at = now(), retention_bill_id = :b, updated_at = now() WHERE id = :i"),
              {"b": doc_id, "i": r.id})
    return detail(s, r.id, email)


# ---- reading -------------------------------------------------------------------------------------------------------

def _names(s: Session) -> dict[str, str]:
    return {r.email: r.full_name for r in s.execute(text("SELECT email, full_name FROM users"))}


def _row(r: Any, names: dict[str, str]) -> dict[str, Any]:
    return {"id": str(r.id), "number": r.number, "project": r.project_code, "vendor": r.vendor, "vendor_id": str(r.vendor_id),
            "title": r.title, "status": r.status, "status_label": STATUS[r.status], "taxable": _money(r.taxable),
            "retention_pct": f"{Decimal(r.retention_pct).normalize():f}", "created_by": names.get(r.created_by, r.created_by),
            "created_at": r.created_at.isoformat(), "returned": bool(r.return_note) and r.status == "draft"}


def detail(s: Session, wid: Any, viewer: str) -> dict[str, Any]:
    r = _get(s, wid)
    names = _names(s)
    p = _project(s, r.project_code)
    done = _measured(s, r.id)
    lines = []
    for x in r.lines:
        d = done.get(x["id"], {"done": Decimal(0), "waiting": Decimal(0)})
        lines.append({**x, "done": _qty(d["done"]), "waiting": _qty(d["waiting"]),
                      "left": _qty(max(Decimal(x["qty"]) - d["done"] - d["waiting"], Decimal(0))),
                      "done_value": _money(d["done"] * Decimal(x["rate"]))})
    ms = s.execute(text("SELECT * FROM work_measurements WHERE work_order_id = :i ORDER BY recorded_at"), {"i": r.id}).all()
    bills = s.execute(text(
        "SELECT d.id, d.number, d.doc_date, d.reference, d.bill_kind, d.taxable, d.gst, d.tds, d.retention, d.total, "
        "d.total - coalesce((SELECT sum(amount) FROM finance_allocations a WHERE a.target_id = d.id), 0) AS open "
        "FROM finance_documents d WHERE d.work_order_id = :i ORDER BY d.doc_date, d.number"), {"i": r.id}).all()
    held = sum((Decimal(b.retention) for b in bills if b.bill_kind == "subcontract"), Decimal(0))
    certified = sum((Decimal(m.value) for m in ms if m.status in ("certified", "billed")), Decimal(0))
    billed = sum((Decimal(b.taxable) for b in bills if b.bill_kind == "subcontract"), Decimal(0))
    steps = _steps(s, r.id)
    can = _can_act(s, r, viewer)
    out = _row(r, names)
    out.update({
        "project_name": p.name, "customer": p.customer, "project_stage": p.stage, "scope": r.scope, "terms": r.terms, "lines": lines,
        "gst_rate": f"{Decimal(r.gst_rate).normalize():f}", "tds_nature": r.tds_nature, "vendor_gstin": r.vendor_gstin,
        "start_on": r.start_on.isoformat() if r.start_on else None, "finish_on": r.finish_on.isoformat() if r.finish_on else None,
        "gst": _money(Decimal(r.taxable) * Decimal(r.gst_rate) / 100), "return_note": r.return_note,
        "closed_reason": r.closed_reason, "released_value": _money(r.released_value),
        "certified": _money(certified), "billed": _money(billed), "retention_held": _money(held),
        "retention_released": r.retention_released_at is not None,
        "left_value": _money(max(Decimal(r.taxable) - certified, Decimal(0))) if r.status != "closed" else "0.00",
        "measurements": [{"id": str(m.id), "number": m.number, "measured_on": m.measured_on.isoformat(), "lines": m.lines,
                          "value": _money(m.value), "note": m.note, "status": m.status, "status_label": MEASURE_STATUS[m.status],
                          "recorded_by": names.get(m.recorded_by, m.recorded_by), "recorded_by_email": m.recorded_by,
                          "certified_by": names.get(m.certified_by or "", m.certified_by), "reject_note": m.reject_note,
                          "can_certify": m.status == "recorded" and m.recorded_by != viewer} for m in ms],
        "bills": [{"id": str(b.id), "number": b.number, "date": b.doc_date.isoformat(), "reference": b.reference, "kind": b.bill_kind,
                   "taxable": _money(b.taxable), "gst": _money(b.gst), "tds": _money(b.tds), "retention": _money(b.retention),
                   "total": _money(b.total), "open": _money(b.open)} for b in bills],
        "steps": [{"duty": ap.DUTIES[x.duty], "status": x.status, "by": x.acted_name or x.acted_by, "as": x.acted_as, "note": x.note,
                   "at": x.acted_at.isoformat() if x.acted_at else None} for x in steps],
        "can_decide": bool(can), "acting_as": can[1] if can else None,
        "waiting_for": next((ap.DUTIES[x.duty] for x in steps if x.status == "pending"), None) if r.status == "pending_approval" else None,
        "units": UNITS,
        "tds_options": _tds_options(s),
    })
    return out


def _tds_options(s: Session) -> list[dict[str, str]]:
    from ..finance import setup
    return [{"key": n["key"], "label": f"{n['label']} ({n['rate']}%)", "rate": str(n["rate"])} for n in setup.tax(s)["tds"]]


def listing(s: Session, project: str | None = None) -> list[dict[str, Any]]:
    names = _names(s)
    rows = s.execute(text(
        "SELECT w.*, v.name AS vendor FROM work_orders w JOIN vendors v ON v.id = w.vendor_id "
        "WHERE (CAST(:p AS text) IS NULL OR w.project_code = :p) ORDER BY w.created_at DESC"), {"p": project}).all()
    waiting = {r.work_order_id: r.n for r in s.execute(text(
        "SELECT work_order_id, count(*) AS n FROM work_measurements WHERE status = 'recorded' GROUP BY work_order_id"))}
    out = []
    for r in rows:
        vals: list[Any] = list(s.execute(text(
            "SELECT value FROM work_measurements WHERE work_order_id = :i AND status IN ('certified', 'billed')"), {"i": r.id}).scalars())
        done = sum((Decimal(m) for m in vals), Decimal(0))
        out.append({**_row(r, names), "certified": _money(done), "to_certify": int(waiting.get(r.id, 0))})
    return out


def waiting_for(s: Session, email: str) -> list[dict[str, Any]]:
    names = _names(s)
    out = []
    for r in s.execute(text("SELECT w.*, v.name AS vendor, v.gstin AS vendor_gstin FROM work_orders w "
                            "JOIN vendors v ON v.id = w.vendor_id WHERE w.status = 'pending_approval' ORDER BY w.submitted_at")).all():
        got = _can_act(s, r, email)
        if got:
            out.append({**_row(r, names), "duty": ap.DUTIES[got[0].duty], "acting_as": got[1],
                        "submitted_by": names.get(r.submitted_by or "", r.submitted_by),
                        "submitted_at": r.submitted_at.isoformat() if r.submitted_at else None})
    return out
