"""Goods received, stock and issues to site, and the three-way match of supplier bills.

- Goods are received against an approved purchase order, at the project site or at the store. What is accepted counts;
  what is rejected stays to be delivered. Never more than was ordered. Inverters and batteries are received with their
  serial numbers; modules may be.
- A receipt posts to the books through the existing rules: stock up, goods received not billed up. Goods received at
  site are issued to the project in the same step, so they become project cost straight away.
- The store holds what was delivered there, at average cost. Issuing to a project moves it to project cost.
- A supplier's bill is matched against the order and the goods accepted: quantity no more than accepted and not yet
  billed, rate no more than the order rate, the same GST rate, and lines that add up to the bill. A matched bill is
  recorded in Finance at once. A bill that does not match is held; the Finance head can release it with a note, or
  Purchase cancels it and asks the supplier for a corrected invoice.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..finance import documents as docs
from ..platform import approval_store
from ..platform import approvals as ap
from ..platform.numbering import next_number
from .procurement import CHARGE_BASES, ProcError, _money, _names, _num, _qty, cat_labels, landed_factor, line_rate

SERIAL_REQUIRED = {"inverter", "battery"}
SERIAL_ALLOWED = {"inverter", "battery", "module"}
STORE = "STORE"
CENT = Decimal("0.01")
MATCH_LABELS = {"matched": "Matched, sent to Finance", "held": "Held: does not match", "released": "Released by the Finance head",
                "cancelled": "Cancelled"}


def _today() -> dt.date:
    return dt.date.today()


def _date(v: Any, what: str) -> dt.date:
    try:
        d = dt.date.fromisoformat(str(v))
    except ValueError:
        raise ProcError(f"{what}: choose a date.") from None
    if d > _today():
        raise ProcError(f"{what} cannot be in the future.")
    return d


def lock_stock(s: Session) -> None:
    """Whatever moves stock takes this lock first, until its transaction ends: two people issuing, using or counting
    at the same moment are handled one after the other, so balances are read fresh and never go below zero."""
    s.execute(text("SELECT pg_advisory_xact_lock(hashtext('stock:' || current_setting('app.tenant_id')))"))


def _order(s: Session, oid: Any) -> Any:
    r = s.execute(text("SELECT o.*, v.name AS vendor_name FROM purchase_orders o JOIN vendors v ON v.id = o.vendor_id WHERE o.id = :i"),
                  {"i": oid}).first()
    if not r:
        raise ProcError("Purchase order not found.", 404)
    return r


def _item_class(category: str) -> str:
    return "SOLAR_PANEL" if category == "module" else "OTHER"


def _post(poster: docs.Poster, key: str, event: str, on: dt.date, number: str, amount_key: str,
          by_class: dict[str, Decimal], attrs: dict[str, str], dims: dict[str, str]) -> str | None:
    """One journal per item class (panels have their own stock account)."""
    ids = []
    for cls, value in sorted(by_class.items()):
        if value <= 0:
            continue
        try:
            ids.append(poster.post(f"{key}-{cls}", event, on, number, {amount_key: value}, {**attrs, "item_class": cls}, dims))
        except docs.FinanceError as e:
            raise ProcError(e.message) from None
    return ",".join(ids) or None


# ---- what is still to receive and to bill on an order --------------------------------------------------

def order_progress(s: Session, oid: Any) -> dict[str, dict[str, Decimal]]:
    """Per order line (material id): ordered, accepted, rejected, billed (on matches not cancelled)."""
    r = _order(s, oid)
    out = {x["material_id"]: {"ordered": Decimal(x["qty"]), "accepted": Decimal(0), "rejected": Decimal(0), "billed": Decimal(0)}
           for x in r.lines}
    for g in s.execute(text("SELECT lines FROM goods_receipts WHERE order_id = :i"), {"i": oid}):
        for x in g.lines:
            if x["material_id"] in out:
                out[x["material_id"]]["accepted"] += Decimal(x["accepted"])
                out[x["material_id"]]["rejected"] += Decimal(x["rejected"])
    for m in s.execute(text("SELECT lines FROM bill_matches WHERE order_id = :i AND status <> 'cancelled'"), {"i": oid}):
        for x in m.lines:
            if x["material_id"] in out:
                out[x["material_id"]]["billed"] += Decimal(x["qty"])
    return out


def receipt_status(progress: dict[str, dict[str, Decimal]]) -> str:
    acc = sum((p["accepted"] for p in progress.values()), Decimal(0))
    if acc == 0:
        return "none"
    return "full" if all(p["accepted"] >= p["ordered"] for p in progress.values()) else "partial"


def item_rules(s: Session, order_lines: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per order line, from the item master: serial numbers required or allowed, and how it is accounted for."""
    from .items import lookup
    found = lookup(s, [x["item_code"] for x in order_lines if x.get("item_code")])
    out = {}
    for x in order_lines:
        it = found.get(x.get("item_code") or "")
        tracked = it.serial_tracked if it is not None else x["category"] in SERIAL_REQUIRED
        out[x["material_id"]] = {"serials_required": tracked, "serials_allowed": tracked or x["category"] in SERIAL_ALLOWED,
                                 "item_type": it.item_type if it is not None else ("service" if x["category"] == "service" else "consumable" if x["category"] == "general" else "stock")}
    return out


def _serials(raw: Any) -> list[str]:
    if isinstance(raw, str):
        raw = re.split(r"[\s,;]+", raw)
    out: list[str] = []
    for x in raw or []:
        x = str(x).strip().upper()
        if x:
            out.append(x[:40])
    return out


# ---- goods received ---------------------------------------------------------------------------------------

def record_receipt(s: Session, poster: docs.Poster, oid: Any, body: dict[str, Any], email: str) -> dict[str, Any]:
    lock_stock(s)
    o = _order(s, oid)
    if o.status == "closed":
        raise ProcError("This order is closed, so nothing more can be received against it. Order the rest on a new purchase order.", 409)
    if o.status != "approved":
        raise ProcError("Goods are received only against an approved purchase order.", 409)
    on = _date(body.get("received_on") or _today().isoformat(), "Date received")
    if o.approved_at and on < o.approved_at.date():
        raise ProcError("The goods cannot be received before the order was approved.")
    general = o.project_code is None
    location = "office" if general else (body.get("location") or o.deliver_to)
    if location not in ("site", "store", "office"):
        raise ProcError("Received at the site or the store.")
    challan = " ".join(str(body.get("challan_no") or "").split())[:40]
    if not challan:
        raise ProcError("Enter the delivery challan number, so the receipt can be traced to the vendor's paperwork.")
    progress = order_progress(s, oid)
    by_line = {x["material_id"]: x for x in o.lines}
    rules = item_rules(s, o.lines)
    factor = landed_factor(o)
    lines, seen_serials = [], set()
    for i, raw in enumerate(body.get("lines") or [], 1):
        x = by_line.get(str(raw.get("material_id") or ""))
        if not x:
            raise ProcError(f"Line {i} is not on {o.number}.")
        received = _num(raw.get("received") if raw.get("received") not in (None, "") else 0, f"{x['name']}: received", allow_zero=True)
        if received == 0:
            continue
        rejected = _num(raw.get("rejected") or 0, f"{x['name']}: rejected", allow_zero=True)
        if rejected > received:
            raise ProcError(f"{x['name']}: rejected cannot be more than received.")
        accepted = received - rejected
        p = progress[x["material_id"]]
        left = p["ordered"] - p["accepted"]
        if accepted > left:
            raise ProcError(f"{x['name']}: only {_qty(left)} {x['unit']} is still to be received on {o.number}. "
                            "Anything more needs another order.")
        reason = " ".join(str(raw.get("reject_reason") or "").split())[:200]
        if rejected > 0 and len(reason) < 3:
            raise ProcError(f"{x['name']}: say why {_qty(rejected)} {x['unit']} was rejected (damaged, wrong make, short…).")
        rule = rules[x["material_id"]]
        serials = _serials(raw.get("serials"))
        if serials and not rule["serials_allowed"]:
            serials = []
        if rule["serials_required"] and accepted > 0 and not serials:
            raise ProcError(f"{x['name']}: enter the serial number of each one accepted.")
        if serials and Decimal(len(serials)) != accepted:
            raise ProcError(f"{x['name']}: {len(serials)} serial numbers for {_qty(accepted)} accepted. Enter one for each.")
        dup = {sn for sn in serials if sn in seen_serials} | {sn for sn in serials if serials.count(sn) > 1}
        if dup:
            raise ProcError(f"{x['name']}: serial number {sorted(dup)[0]} is entered twice.")
        seen_serials.update(serials)
        if serials and not general:
            hit = s.execute(text("SELECT ref_number, sn FROM stock_moves, jsonb_array_elements_text(serials) sn "
                                 "WHERE kind = 'receipt' AND sn = ANY(:sns) LIMIT 1"), {"sns": serials}).first()
            if hit:
                raise ProcError(f"Serial number {hit.sn} was already received on {hit.ref_number}.")
        lines.append({"material_id": x["material_id"], "item_code": x["item_code"], "name": x["name"], "category": x["category"],
                      "item_type": rule["item_type"],
                      "unit": x["unit"], "rate": x["rate"], "landed_rate": _money(Decimal(x["rate"]) * factor),
                      "received": _qty(received), "accepted": _qty(accepted),
                      "rejected": _qty(rejected), "reject_reason": reason if rejected else "", "serials": serials})
    if not lines:
        raise ProcError("Enter what was received on at least one line.")
    if location == "site" and o.project_code and not general:
        from .solar import check_dcr
        check_dcr(s, o.project_code, [x for x in lines if Decimal(x["accepted"]) > 0])
    value = sum((Decimal(x["accepted"]) * Decimal(x["landed_rate"]) for x in lines), Decimal(0)).quantize(CENT, ROUND_HALF_UP)
    number = next_number(s, "GRN")
    gid: Any = s.execute(text("SELECT gen_random_uuid()")).scalar_one()
    def to_project(x: dict[str, Any]) -> bool:
        """Delivered to site, or a consumable or service: charged to the project at once, never held in the store."""
        return bool(location == "site" or x["item_type"] != "stock")

    by_class: dict[str, Decimal] = {}
    issued_class: dict[str, Decimal] = {}
    for x in lines:
        v = (Decimal(x["accepted"]) * Decimal(x["landed_rate"])).quantize(CENT, ROUND_HALF_UP)
        cls = _item_class(x["category"])
        by_class[cls] = by_class.get(cls, Decimal(0)) + v
        if to_project(x):
            issued_class[cls] = issued_class.get(cls, Decimal(0)) + v
    if general:
        # Office and overheads go to the cost centre's expense, assets to the asset account; nothing enters the store.
        doc_type = "PO_OVERHEAD" if o.charge_to == "overhead" else "PO_ASSET"
        gdims = {"cost_centre": o.cost_centre} if o.cost_centre else {}
        jid = _post(poster, f"GRN-{gid}", "GRN_POSTED", on, number, "value", {"OTHER": value}, {"document_type": doc_type}, gdims)
        iid = None
    else:
        warehouse = STORE if location == "store" else f"SITE-{o.project_code}"
        dims = {"project": o.project_code, "warehouse": warehouse}
        jid = _post(poster, f"GRN-{gid}", "GRN_POSTED", on, number, "value", by_class, {"document_type": "PO"}, dims)
        iid = _post(poster, f"GRN-{gid}-SITE", "MATERIAL_ISSUED", on, number, "cost", issued_class, {}, dims) if issued_class else None
    s.execute(text(
        "INSERT INTO goods_receipts (id, tenant_id, number, order_id, project_code, vendor_id, location, received_on, challan_no, vehicle_no, "
        "lines, value, note, journal_id, issue_journal_id, created_by) VALUES (:id, current_setting('app.tenant_id')::uuid, :n, :o, :c, :v, "
        ":loc, :on, :ch, :veh, CAST(:l AS jsonb), :val, :nt, :j, :ij, :e)"),
        {"id": gid, "n": number, "o": o.id, "c": o.project_code, "v": o.vendor_id, "loc": location, "on": on, "ch": challan,
         "veh": " ".join(str(body.get("vehicle_no") or "").split())[:20], "l": json.dumps(lines), "val": value,
         "nt": " ".join(str(body.get("note") or "").split())[:1000], "j": jid, "ij": iid, "e": email})
    for x in lines:
        if Decimal(x["accepted"]) == 0 or general:
            continue
        _move(s, o.project_code if to_project(x) else STORE, x, Decimal(x["accepted"]),
              (Decimal(x["accepted"]) * Decimal(x["landed_rate"])).quantize(CENT, ROUND_HALF_UP), "receipt", "goods_receipt", gid, number,
              o.project_code, x["serials"], email)
    return receipt(s, gid)


def _move(s: Session, location: str, x: dict[str, Any], qty: Decimal, value: Decimal, kind: str, ref_type: str, ref_id: Any,
          ref_number: str, for_project: str | None, serials: list[str], email: str) -> None:
    s.execute(text(
        "INSERT INTO stock_moves (tenant_id, location, item_code, name, category, unit, qty, value, kind, ref_type, ref_id, ref_number, "
        "for_project, serials, created_by) VALUES (current_setting('app.tenant_id')::uuid, :loc, :ic, :n, :cat, :u, :q, :v, :k, :rt, :ri, "
        ":rn, :fp, CAST(:sn AS jsonb), :e)"),
        {"loc": location, "ic": x.get("item_code"), "n": x["name"], "cat": x["category"], "u": x["unit"], "q": qty, "v": value, "k": kind,
         "rt": ref_type, "ri": ref_id, "rn": ref_number, "fp": for_project, "sn": json.dumps(serials), "e": email})


def _charge_label(r: Any) -> str | None:
    from .general import charge_label
    if getattr(r, "project_code", None) or not getattr(r, "charge_to", None):
        return None
    return charge_label(r.charge_to, r.cost_centre)


def _receipt_row(r: Any, names: dict[str, str], labels: dict[str, str]) -> dict[str, Any]:
    return {"id": str(r.id), "number": r.number, "order_id": str(r.order_id), "order_number": getattr(r, "order_number", None),
            "project": r.project_code, "charge_label": _charge_label(r), "vendor": getattr(r, "vendor_name", None), "location": r.location,
            "received_on": r.received_on.isoformat(), "challan_no": r.challan_no, "vehicle_no": r.vehicle_no,
            "lines": [{**x, "category_label": labels.get(x["category"], x["category"])} for x in r.lines],
            "value": _money(r.value), "note": r.note, "posted": bool(r.journal_id),
            "rejected": any(Decimal(x["rejected"]) > 0 for x in r.lines),
            "created_by": names.get(r.created_by, r.created_by), "created_at": r.created_at.isoformat()}


def receipt(s: Session, gid: Any) -> dict[str, Any]:
    r = s.execute(text("SELECT g.*, o.number AS order_number, o.charge_to, o.cost_centre, v.name AS vendor_name FROM goods_receipts g "
                       "JOIN purchase_orders o ON o.id = g.order_id JOIN vendors v ON v.id = g.vendor_id WHERE g.id = :i"), {"i": gid}).first()
    if not r:
        raise ProcError("Goods receipt not found.", 404)
    return _receipt_row(r, _names(s), cat_labels(s))


def receipts(s: Session, order_id: Any = None, project: str | None = None) -> list[dict[str, Any]]:
    names = _names(s)
    rows = s.execute(text(
        "SELECT g.*, o.number AS order_number, o.charge_to, o.cost_centre, v.name AS vendor_name FROM goods_receipts g "
        "JOIN purchase_orders o ON o.id = g.order_id "
        "JOIN vendors v ON v.id = g.vendor_id WHERE (CAST(:o AS uuid) IS NULL OR g.order_id = CAST(:o AS uuid)) "
        "AND (CAST(:p AS text) IS NULL OR g.project_code = :p) ORDER BY g.received_on DESC, g.number DESC"),
        {"o": str(order_id) if order_id else None, "p": project}).all()
    labels = cat_labels(s)
    return [_receipt_row(r, names, labels) for r in rows]


# ---- stock and issues ---------------------------------------------------------------------------------------

def serial_places(s: Session, location: str | None = None, include_installed: bool = False) -> dict[str, dict[str, Any]]:
    """Where each serial number is now, from its latest movement. When units move between places both movements are
    made together, and the arrival counts. A unit used at site is installed there; one a count found missing is gone."""
    rows = s.execute(text(
        "SELECT DISTINCT ON (sn) sn, m.location, m.item_code, m.name, m.kind, m.qty, m.ref_number, m.ref_id, m.for_project "
        "FROM stock_moves m, jsonb_array_elements_text(m.serials) sn "
        "ORDER BY sn, m.created_at DESC, (m.qty > 0) DESC"))
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r.qty < 0 and r.kind == "count_adjust":
            continue  # found missing on a count
        installed = r.qty < 0 and r.kind == "consumed"
        if installed and not include_installed:
            continue
        out[r.sn] = {"location": r.location, "item_code": r.item_code, "name": r.name, "kind": r.kind, "ref_number": r.ref_number,
                     "ref_id": str(r.ref_id), "for_project": r.for_project, "installed": installed}
    return {k: v for k, v in out.items() if location is None or v["location"] == location}


def _serials_by_item(places: dict[str, dict[str, Any]]) -> dict[str | None, list[str]]:
    by: dict[str | None, list[str]] = {}
    for sn, p in sorted(places.items()):
        by.setdefault(p["item_code"], []).append(sn)
    return by


def store_stock(s: Session) -> list[dict[str, Any]]:
    rows = s.execute(text(
        "SELECT item_code, name, category, unit, sum(qty) AS qty, sum(value) AS value, "
        "string_agg(DISTINCT for_project, ', ') FILTER (WHERE kind = 'receipt') AS bought_for "
        "FROM stock_moves WHERE location = 'STORE' GROUP BY item_code, name, category, unit HAVING sum(qty) > 0 ORDER BY category, name"))
    labels = cat_labels(s)
    sns = _serials_by_item(serial_places(s, STORE))
    tracked = {r.code for r in s.execute(text("SELECT code FROM items WHERE serial_tracked"))}
    return [{"item_code": r.item_code, "name": r.name, "category": r.category, "category_label": labels.get(r.category, r.category),
             "unit": r.unit, "qty": _qty(r.qty), "value": _money(r.value), "rate": _money(r.value / r.qty), "bought_for": r.bought_for or "",
             "serials": sns.get(r.item_code, []), "serial_tracked": r.item_code in tracked}
            for r in rows]


def at_site(s: Session, project: str) -> list[dict[str, Any]]:
    rows = s.execute(text(
        "SELECT item_code, name, category, unit, sum(qty) AS qty, sum(value) AS value, "
        "sum(qty) FILTER (WHERE kind = 'receipt') AS delivered, sum(qty) FILTER (WHERE kind = 'issue_in') AS issued, "
        "sum(-qty) FILTER (WHERE kind = 'consumed') AS used, sum(qty) FILTER (WHERE kind = 'count_adjust') AS adjusted, "
        "sum(-qty) FILTER (WHERE kind IN ('return_out', 'transfer_out')) AS sent_back, sum(qty) FILTER (WHERE kind = 'transfer_in') AS transferred_in "
        "FROM stock_moves WHERE location = :p GROUP BY item_code, name, category, unit ORDER BY category, name"), {"p": project})
    labels = cat_labels(s)
    sns = _serials_by_item(serial_places(s, project))
    return [{"item_code": r.item_code, "name": r.name, "category_label": labels.get(r.category, r.category), "unit": r.unit,
             "qty": _qty(r.qty), "value": _money(r.value), "delivered": _qty(Decimal(r.delivered or 0)), "issued": _qty(Decimal(r.issued or 0)),
             "used": _qty(Decimal(r.used or 0)), "adjusted": _qty(Decimal(r.adjusted or 0)),
             "sent_back": _qty(Decimal(r.sent_back or 0)), "transferred_in": _qty(Decimal(r.transferred_in or 0)),
             "serials": sns.get(r.item_code, []) if r.item_code else []} for r in rows]


def issue(s: Session, poster: docs.Poster, body: dict[str, Any], email: str) -> dict[str, Any]:
    lock_stock(s)
    code = str(body.get("project") or "")
    p = s.execute(text("SELECT code, stage FROM projects WHERE code = :c"), {"c": code}).first()
    if not p:
        raise ProcError("Choose the project the material is going to.")
    if p.stage == "handed_over":
        raise ProcError("This project is handed over: issue material to an open project.")
    on = _date(body.get("issued_on") or _today().isoformat(), "Date issued")
    stock = {x["item_code"]: x for x in store_stock(s)}
    lines = []
    from .stockctl import _line_dicts
    seen: set[str] = set()
    for i, raw in enumerate(_line_dicts(body.get("lines")), 1):
        st = stock.get(str(raw.get("item_code") or ""))
        if not st:
            raise ProcError(f"Line {i}: choose an item that is in the store.")
        if st["item_code"] in seen:
            raise ProcError(f"{st['name']} is entered twice.")
        seen.add(st["item_code"])
        from .stockctl import _q
        qty = _q(raw.get("qty"), f"{st['name']}: quantity")
        if qty > Decimal(st["qty"]):
            raise ProcError(f"{st['name']}: only {st['qty']} {st['unit']} is in the store.")
        rate = Decimal(st["rate"])
        value = (qty * rate).quantize(CENT, ROUND_HALF_UP) if qty < Decimal(st["qty"]) else Decimal(st["value"])
        # Serial numbers go with the units: choose which ones leave the store.
        serials = _serials(raw.get("serials"))
        in_store = set(st["serials"])
        if serials or (st["serial_tracked"] and Decimal(len(in_store)) >= qty):
            if Decimal(len(serials)) != qty:
                raise ProcError(f"{st['name']}: choose the serial number of each one issued ({len(serials)} chosen for {_qty(qty)}).")
            if len(set(serials)) != len(serials):
                raise ProcError(f"{st['name']}: a serial number is chosen twice.")
            stray = [sn for sn in serials if sn not in in_store]
            if stray:
                raise ProcError(f"{st['name']}: serial number {stray[0]} is not in the store.")
        lines.append({"item_code": st["item_code"], "name": st["name"], "category": st["category"], "unit": st["unit"],
                      "qty": _qty(qty), "rate": _money(rate), "value": _money(value), "serials": serials})
    if not lines:
        raise ProcError("Add at least one item to issue.")
    from .solar import check_dcr
    check_dcr(s, code, lines)
    req = None
    if body.get("request_id"):
        from . import stockctl
        req = stockctl.check_issue_against(s, body["request_id"], code, lines)
    total = sum((Decimal(x["value"]) for x in lines), Decimal(0))
    number = next_number(s, "ISS")
    iid: Any = s.execute(text("SELECT gen_random_uuid()")).scalar_one()
    by_class: dict[str, Decimal] = {}
    for x in lines:
        by_class[_item_class(x["category"])] = by_class.get(_item_class(x["category"]), Decimal(0)) + Decimal(x["value"])
    jid = _post(poster, f"ISS-{iid}", "MATERIAL_ISSUED", on, number, "cost", by_class, {}, {"project": code, "warehouse": STORE})
    s.execute(text("INSERT INTO material_issues (id, tenant_id, number, project_code, issued_on, lines, value, note, journal_id, created_by, "
                   "request_id) VALUES (:id, current_setting('app.tenant_id')::uuid, :n, :c, :on, CAST(:l AS jsonb), :v, :nt, :j, :e, :rq)"),
              {"id": iid, "n": number, "c": code, "on": on, "l": json.dumps(lines), "v": total,
               "nt": " ".join(str(body.get("note") or "").split())[:500], "j": jid, "e": email, "rq": req.id if req else None})
    if req is not None:
        from . import stockctl
        stockctl.record_issue_against(s, req, lines)
    for x in lines:
        _move(s, STORE, x, -Decimal(x["qty"]), -Decimal(x["value"]), "issue_out", "issue", iid, number, code, x["serials"], email)
        _move(s, code, x, Decimal(x["qty"]), Decimal(x["value"]), "issue_in", "issue", iid, number, code, x["serials"], email)
    return {"number": number, "project": code, "value": _money(total), "lines": lines}


def issues(s: Session, project: str | None = None) -> list[dict[str, Any]]:
    names = _names(s)
    rows = s.execute(text("SELECT i.*, q.number AS request_number FROM material_issues i LEFT JOIN store_requests q ON q.id = i.request_id "
                          "WHERE (CAST(:p AS text) IS NULL OR i.project_code = :p) ORDER BY i.issued_on DESC, i.number DESC"),
                     {"p": project})
    return [{"id": str(r.id), "number": r.number, "project": r.project_code, "issued_on": r.issued_on.isoformat(), "lines": r.lines,
             "value": _money(r.value), "note": r.note, "created_by": names.get(r.created_by, r.created_by),
             "request_id": str(r.request_id) if r.request_id else None, "request_number": r.request_number} for r in rows]


# ---- three-way match ------------------------------------------------------------------------------------------

def _releaser(s: Session, email: str) -> tuple[str | None, str]:
    holders = approval_store.holders(s)
    duty = "finance_head" if "finance_head" in holders else "ceo"
    return ap.acting_as(duty, holders, email, _today()), ap.DUTIES[duty]


def check_bill(s: Session, oid: Any, body: dict[str, Any]) -> dict[str, Any]:
    """The bill's lines against the order and the goods accepted, with every difference in plain words."""
    o = _order(s, oid)
    progress = order_progress(s, oid)
    by_line = {x["material_id"]: x for x in o.lines}
    stated = _num(body.get("taxable"), "The bill's total before GST")
    lines, problems = [], []
    for raw in body.get("lines") or []:
        x = by_line.get(str(raw.get("material_id") or ""))
        if not x:
            raise ProcError("A bill line is not on this order.")
        qty = _num(raw.get("qty") if raw.get("qty") not in (None, "") else 0, f"{x['name']}: quantity billed", allow_zero=True)
        if qty == 0:
            continue
        rate = _num(raw.get("rate"), f"{x['name']}: rate billed", allow_zero=True)
        p = progress[x["material_id"]]
        receivable = max(p["accepted"] - p["billed"], Decimal(0))
        line_problems = []
        if qty > receivable:
            line_problems.append(f"{x['name']}: billed {_qty(qty)} {x['unit']}, but only {_qty(receivable)} accepted and not yet billed")
        if rate > Decimal(x["rate"]) + Decimal("0.005"):
            line_problems.append(f"{x['name']}: rate ₹{_money(rate)} is above the order rate ₹{x['rate']}")
        problems += line_problems
        lines.append({"material_id": x["material_id"], "name": x["name"], "unit": x["unit"], "qty": _qty(qty), "rate": _money(rate),
                      "gst_rate": f"{line_rate(x, o.gst_rate).normalize():f}",
                      "order_rate": x["rate"], "receivable": _qty(receivable), "covered": _qty(min(qty, receivable)),
                      "amount": _money(qty * rate), "problems": line_problems})
    if not lines:
        raise ProcError("Enter the quantity billed on at least one line.")
    charges, charge_problems, within = _check_charges(s, o, body.get("charges") or [])
    problems += charge_problems
    charges_total = sum((Decimal(c["amount"]) for c in charges), Decimal(0))
    total = (sum((Decimal(x["qty"]) * Decimal(x["rate"]) for x in lines), Decimal(0)) + charges_total).quantize(CENT, ROUND_HALF_UP)
    if abs(total - stated) > Decimal("1"):
        problems.append(f"The bill's total before GST (₹{_money(stated)}) does not add up to its lines"
                        f"{' and charges' if charges else ''} (₹{_money(total)})")
    rates = {Decimal(x["gst_rate"]) for x in lines}
    main_of_order = Decimal(o.gst_rate)
    expected = (sum(((Decimal(x["qty"]) * Decimal(x["rate"]) * Decimal(x["gst_rate"]) / 100) for x in lines), Decimal(0))
                + charges_total * main_of_order / 100).quantize(CENT, ROUND_HALF_UP)
    if body.get("gst") not in (None, ""):
        gst = _num(body.get("gst"), "GST on the invoice", allow_zero=True)
        if abs(gst - expected) > Decimal("1"):
            problems.append(f"GST on the invoice is ₹{_money(gst)}; at the items' GST rates it should be ₹{_money(expected)}")
    else:
        stated_rate = _num(body.get("gst_rate", o.gst_rate), "GST rate on the bill", allow_zero=True)
        gst = (stated * stated_rate / 100).quantize(CENT, ROUND_HALF_UP)
        if len(rates) > 1:
            problems.append("The items on this bill are at different GST rates: enter the invoice's GST amount")
        elif stated_rate not in rates:
            problems.append(f"GST on the bill is {stated_rate.normalize():f}%, on the order {next(iter(rates)).normalize():f}%")
    main = max(rates, key=lambda r: sum(Decimal(x["amount"]) for x in lines if Decimal(x["gst_rate"]) == r))
    order_value = order_value_of(lines) + within
    return {"lines": lines, "charges": charges, "charges_within": _money(within), "taxable": _money(stated),
            "gst_rate": f"{main.normalize():f}", "gst": _money(gst),
            "expected_gst": _money(expected), "rates": sorted(f"{r.normalize():f}" for r in rates),
            "problems": problems, "matches": not problems,
            "order_value": _money(order_value), "price_difference": _money(stated - order_value)}


def _check_charges(s: Session, o: Any, raw: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str], Decimal]:
    """Charges on the invoice against the order's charges: nothing for charges the order says are included or paid by us,
    and no more than is left of each. Returns the charges, the problems, and how much of them the order covers."""
    order_ch = {c["label"].lower(): c for c in o.charges}
    billed_before: dict[str, Decimal] = {}
    for m in s.execute(text("SELECT charges FROM bill_matches WHERE order_id = :i AND status <> 'cancelled'"), {"i": o.id}):
        for c in m.charges:
            billed_before[c["label"].lower()] = billed_before.get(c["label"].lower(), Decimal(0)) + Decimal(c["amount"])
    out, problems, within = [], [], Decimal(0)
    for x in raw:
        label = " ".join(str(x.get("label") or "").split())[:60]
        amount = _num(x.get("amount") if x.get("amount") not in (None, "") else 0, f"{label or 'Charge'}: amount billed", allow_zero=True)
        if amount == 0 or not label:
            continue
        c = order_ch.get(label.lower())
        if c is None:
            problems.append(f"{label} ₹{_money(amount)} is billed, but the order has no such charge")
        elif c["basis"] in ("included", "paid_by_us"):
            problems.append(f"{label} ₹{_money(amount)} is billed, but the order says {CHARGE_BASES[c['basis']].lower()}")
        else:
            left = Decimal(c["amount"]) - billed_before.get(label.lower(), Decimal(0))
            if amount > left + Decimal("1"):
                problems.append(f"{label}: ₹{_money(amount)} billed, but only ₹{_money(max(left, Decimal(0)))} is left on the order")
            within += min(amount, max(left, Decimal(0)))
        out.append({"kind": c["kind"] if c else "other", "label": c["label"] if c else label, "amount": _money(amount)})
    return out, problems, within.quantize(CENT, ROUND_HALF_UP)


def order_value_of(lines: list[dict[str, Any]]) -> Decimal:
    """What the receipts put into goods received not billed for these bill lines: the quantity received (at most what is
    billed) at the order rate."""
    def covered(x: dict[str, Any]) -> Decimal:
        return Decimal(x["covered"]) if "covered" in x else min(Decimal(x["qty"]), Decimal(x["receivable"]))
    return sum((covered(x) * Decimal(x["order_rate"]) for x in lines), Decimal(0)).quantize(CENT, ROUND_HALF_UP)


def _post_bill(s: Session, poster: docs.Poster, o: Any, ref: str, on: dt.date, taxable: Decimal, gst_rate: Decimal,
               order_value: Decimal, key: str) -> tuple[Any, Decimal, str | None]:
    """Record the bill in Finance. Goods received not billed clears at the order value of what was received; any
    difference (rate above or below the order, or quantity billed beyond what was received) is the project's cost."""
    diff = (taxable - order_value).quantize(CENT, ROUND_HALF_UP)
    diff_jid = None

    def post_difference() -> str:
        try:
            if o.project_code is None:
                return poster.post(f"PPV-{key}", "PURCHASE_PRICE_DIFFERENCE", on, o.number, {"difference": diff},
                                   {"charge_to": o.charge_to}, {"cost_centre": o.cost_centre} if o.cost_centre else {})
            return poster.post(f"PPV-{key}", "PURCHASE_PRICE_DIFFERENCE", on, o.number, {"difference": diff}, {},
                               {"project": o.project_code})
        except docs.FinanceError as e:
            raise ProcError(e.message) from None

    if diff > 0:     # raise goods received not billed first, so the bill can clear it
        diff_jid = post_difference()
    try:
        bill_id = docs.record_bill(s, poster, vendor_id=o.vendor_id, kind="goods", project=o.project_code,
                                   description=f"{o.number}: goods as received", taxable=taxable, gst_rate=gst_rate, tds=None, on=on,
                                   due=on + dt.timedelta(days=int(o.payment_days if o.payment_days is not None else 30)), reference=ref)
    except docs.FinanceError as e:
        raise ProcError(e.message) from None
    if diff < 0:
        diff_jid = post_difference()
    return bill_id, diff, diff_jid


def _post_groups(s: Session, poster: docs.Poster, o: Any, ref: str, on: dt.date, lines: list[dict[str, Any]], stated: Decimal,
                 key: str, charges_within: Decimal = Decimal(0)) -> tuple[list[Any], Decimal, str | None, Decimal]:
    """One Finance bill per GST rate on the invoice. Rounding between the invoice total and its lines goes to the largest part."""
    groups: dict[Decimal, list[dict[str, Any]]] = {}
    for x in lines:
        groups.setdefault(Decimal(x.get("gst_rate") or o.gst_rate), []).append(x)
    values = {r: sum((Decimal(x["qty"]) * Decimal(x["rate"]) for x in ls), Decimal(0)).quantize(CENT, ROUND_HALF_UP) for r, ls in groups.items()}
    main = max(values, key=lambda r: values[r])
    values[main] += stated - sum(values.values(), Decimal(0))      # charges and any rounding go with the main goods
    ids, total_diff, jids, total_ov = [], Decimal(0), [], Decimal(0)
    for r in sorted(groups, key=lambda r: (r != main, r)):
        ov = order_value_of(groups[r]) + (charges_within if r == main else Decimal(0))
        reference = ref if len(groups) == 1 else f"{ref} ({r.normalize():f}%)"
        bill_id, diff, jid = _post_bill(s, poster, o, reference, on, values[r], r, ov, f"{key}-{r.normalize():f}" if len(groups) > 1 else key)
        ids.append(bill_id)
        total_diff += diff
        total_ov += ov
        if jid:
            jids.append(jid)
    return ids, total_diff, ",".join(jids) or None, total_ov


def match_bill(s: Session, poster: docs.Poster, oid: Any, body: dict[str, Any], email: str) -> dict[str, Any]:
    o = _order(s, oid)
    if o.status not in ("approved", "closed"):
        raise ProcError("Bills are matched against an approved purchase order.", 409)
    ref = " ".join(str(body.get("reference") or "").split())[:40]
    if not ref:
        raise ProcError("Enter the supplier's invoice number.")
    if s.execute(text("SELECT 1 FROM bill_matches WHERE vendor_id = :v AND lower(reference) = lower(:r) AND status <> 'cancelled'"),
                 {"v": o.vendor_id, "r": ref}).first():
        raise ProcError(f"Invoice {ref} from {o.vendor_name} has already been entered.", 409)
    on = _date(body.get("bill_date"), "Invoice date")
    chk = check_bill(s, oid, body)
    status = "matched" if chk["matches"] else "held"
    mid: Any = s.execute(text("SELECT gen_random_uuid()")).scalar_one()
    ids: list[Any] = []
    diff, diff_jid = None, None
    if status == "matched":
        ids, diff, diff_jid, _ = _post_groups(s, poster, o, ref, on, chk["lines"], Decimal(chk["taxable"]), str(mid),
                                              Decimal(chk["charges_within"]))
    s.execute(text(
        "INSERT INTO bill_matches (id, tenant_id, order_id, vendor_id, reference, bill_date, lines, gst_rate, taxable, gst, problems, status, "
        "bill_id, bill_ids, order_value, price_difference, difference_journal_id, charges, created_by) VALUES "
        "(:id, current_setting('app.tenant_id')::uuid, :o, :v, :r, :d, CAST(:l AS jsonb), :gr, :t, :g, CAST(:p AS jsonb), :st, :b, "
        "CAST(:bs AS jsonb), :ov, :pd, :dj, CAST(:chs AS jsonb), :e)"),
        {"id": mid, "o": o.id, "v": o.vendor_id, "r": ref, "d": on, "l": json.dumps(chk["lines"]), "gr": Decimal(chk["gst_rate"]),
         "t": Decimal(chk["taxable"]), "g": Decimal(chk["gst"]), "p": json.dumps(chk["problems"]), "st": status,
         "b": ids[0] if ids else None, "bs": json.dumps([str(i) for i in ids]),
         "ov": Decimal(chk["order_value"]), "pd": diff, "dj": diff_jid, "chs": json.dumps(chk["charges"]), "e": email})
    return match(s, mid, email)


def _held(s: Session, mid: Any) -> Any:
    m = s.execute(text("SELECT * FROM bill_matches WHERE id = :i"), {"i": mid}).first()
    if not m:
        raise ProcError("Bill not found.", 404)
    if m.status != "held":
        raise ProcError("Only a held bill can be released or cancelled.", 409)
    return m


def release(s: Session, poster: docs.Poster, mid: Any, email: str, note: str) -> dict[str, Any]:
    m = _held(s, mid)
    acting, who = _releaser(s, email)
    if not acting:
        raise ProcError(f"A held bill is released by the {who}.", 403)
    if m.created_by == email:
        raise ProcError("You entered this bill, so someone else must release it.", 403)
    if len(note.strip()) < 5:
        raise ProcError("Say why the bill can be paid although it does not match, for the record.")
    o = _order(s, m.order_id)
    goods_ov = order_value_of(m.lines)
    within = (m.order_value - goods_ov) if m.order_value is not None else Decimal(0)
    ids, diff, diff_jid, order_value = _post_groups(s, poster, o, m.reference, m.bill_date,
                                                    [{**x, "gst_rate": x.get("gst_rate") or str(m.gst_rate)} for x in m.lines], m.taxable, str(mid),
                                                    max(within, Decimal(0)))
    s.execute(text("UPDATE bill_matches SET status = 'released', bill_id = :b, bill_ids = CAST(:bs AS jsonb), decided_by = :e, decided_as = :a, "
                   "decided_at = now(), decision_note = :n, order_value = :ov, price_difference = :pd, difference_journal_id = :dj WHERE id = :i"),
              {"b": ids[0], "bs": json.dumps([str(i) for i in ids]), "e": email, "a": acting, "n": note.strip()[:500], "ov": order_value,
               "pd": diff, "dj": diff_jid, "i": mid})
    return match(s, mid, email)


def cancel(s: Session, mid: Any, email: str, note: str) -> dict[str, Any]:
    _held(s, mid)
    if len(note.strip()) < 5:
        raise ProcError("Say why, for example that the supplier will send a corrected invoice.")
    s.execute(text("UPDATE bill_matches SET status = 'cancelled', decided_by = :e, decided_at = now(), decision_note = :n WHERE id = :i"),
              {"e": email, "n": note.strip()[:500], "i": mid})
    return match(s, mid, email)


def _match_row(r: Any, names: dict[str, str], viewer: str, can_release: bool) -> dict[str, Any]:
    return {"id": str(r.id), "order_id": str(r.order_id), "order_number": getattr(r, "order_number", None),
            "project": getattr(r, "project_code", None), "charge_label": _charge_label(r), "vendor": getattr(r, "vendor_name", None),
            "reference": r.reference,
            "bill_date": r.bill_date.isoformat(), "lines": r.lines, "gst_rate": f"{r.gst_rate.normalize():f}", "taxable": _money(r.taxable),
            "gst": _money(r.gst), "total": _money(r.taxable + r.gst), "problems": r.problems, "status": r.status,
            "status_label": MATCH_LABELS[r.status], "bill_number": getattr(r, "bill_numbers", None) or getattr(r, "bill_number", None),
            "order_value": _money(r.order_value) if r.order_value is not None else None, "charges": r.charges,
            "price_difference": _money(r.price_difference) if r.price_difference is not None else None,
            "created_by": names.get(r.created_by, r.created_by), "created_email": r.created_by, "created_at": r.created_at.isoformat(),
            "decided_by": names.get(r.decided_by or "", r.decided_by), "decided_as": r.decided_as, "decision_note": r.decision_note,
            "can_release": r.status == "held" and can_release and r.created_by != viewer}


_MATCH_SQL = ("SELECT m.*, o.number AS order_number, o.project_code, o.charge_to, o.cost_centre, v.name AS vendor_name, f.number AS bill_number, "
              "(SELECT string_agg(fd.number, ', ' ORDER BY fd.number) FROM finance_documents fd WHERE fd.id::text IN "
              " (SELECT jsonb_array_elements_text(m.bill_ids))) AS bill_numbers FROM bill_matches m "
              "JOIN purchase_orders o ON o.id = m.order_id JOIN vendors v ON v.id = m.vendor_id "
              "LEFT JOIN finance_documents f ON f.id = m.bill_id ")


def match(s: Session, mid: Any, viewer: str) -> dict[str, Any]:
    r = s.execute(text(_MATCH_SQL + "WHERE m.id = :i"), {"i": mid}).first()
    if not r:
        raise ProcError("Bill not found.", 404)
    return _match_row(r, _names(s), viewer, bool(_releaser(s, viewer)[0]))


def matches(s: Session, viewer: str, order_id: Any = None, status: str | None = None) -> list[dict[str, Any]]:
    names = _names(s)
    can = bool(_releaser(s, viewer)[0])
    rows = s.execute(text(_MATCH_SQL + "WHERE (CAST(:o AS uuid) IS NULL OR m.order_id = CAST(:o AS uuid)) "
                          "AND (CAST(:st AS text) IS NULL OR m.status = :st) ORDER BY m.created_at DESC"),
                     {"o": str(order_id) if order_id else None, "st": status})
    return [_match_row(r, names, viewer, can) for r in rows]


def order_detail(s: Session, oid: Any, viewer: str) -> dict[str, Any]:
    """Receiving and billing on one order, line by line."""
    o = _order(s, oid)
    progress = order_progress(s, oid)
    rules = item_rules(s, o.lines)
    lines = []
    for x in o.lines:
        p = progress[x["material_id"]]
        r = rules[x["material_id"]]
        lines.append({"material_id": x["material_id"], "name": x["name"], "unit": x["unit"], "category": x["category"],
                      "serials_required": r["serials_required"], "serials_allowed": r["serials_allowed"], "item_type": r["item_type"],
                      "rate": x["rate"], "ordered": _qty(p["ordered"]), "accepted": _qty(p["accepted"]), "rejected": _qty(p["rejected"]),
                      "to_receive": _qty(Decimal(0) if o.status == "closed" else max(p["ordered"] - p["accepted"], Decimal(0))),
                      "billed": _qty(p["billed"]),
                      "to_bill": _qty(max(p["accepted"] - p["billed"], Decimal(0)))})
    acting, who = _releaser(s, viewer)
    return {"status": "closed" if o.status == "closed" else receipt_status(progress), "lines": lines, "receipts": receipts(s, order_id=oid),
            "bills": matches(s, viewer, order_id=oid), "releaser": who, "can_release": bool(acting)}


def waiting_for(s: Session, email: str) -> list[dict[str, Any]]:
    if not _releaser(s, email)[0]:
        return []
    return [m for m in matches(s, email, status="held") if m["created_email"] != email]


# ---- registers and ledgers ------------------------------------------------------------------------------------

def _billed_by_receipt(s: Session, order_ids: list[Any]) -> dict[tuple[str, str], Decimal]:
    """Quantity billed per (receipt, line), allocating each order line's billed quantity to its receipts oldest first."""
    if not order_ids:
        return {}
    billed: dict[tuple[str, str], Decimal] = {}
    for m in s.execute(text("SELECT order_id, lines FROM bill_matches WHERE order_id = ANY(:o) AND status IN ('matched', 'released')"),
                       {"o": order_ids}):
        for x in m.lines:
            key = (str(m.order_id), x["material_id"])
            billed[key] = billed.get(key, Decimal(0)) + Decimal(x.get("covered", x["qty"]))
    out: dict[tuple[str, str], Decimal] = {}
    for g in s.execute(text("SELECT id, order_id, lines FROM goods_receipts WHERE order_id = ANY(:o) ORDER BY received_on, number"),
                       {"o": order_ids}):
        for x in g.lines:
            key = (str(g.order_id), x["material_id"])
            take = min(Decimal(x["accepted"]), billed.get(key, Decimal(0)))
            billed[key] = billed.get(key, Decimal(0)) - take
            out[(str(g.id), x["material_id"])] = take
    return out


def receipt_register(s: Session, f: dict[str, Any]) -> list[dict[str, Any]]:
    names = _names(s)
    rows = s.execute(text(
        "SELECT g.*, o.number AS order_number, o.charge_to, o.cost_centre, v.name AS vendor_name, p.name AS project_name FROM goods_receipts g "
        "JOIN purchase_orders o ON o.id = g.order_id JOIN vendors v ON v.id = g.vendor_id LEFT JOIN projects p ON p.code = g.project_code "
        "WHERE (CAST(:fr AS date) IS NULL OR g.received_on >= CAST(:fr AS date)) AND (CAST(:to AS date) IS NULL OR g.received_on <= CAST(:to AS date)) "
        "AND (CAST(:v AS uuid) IS NULL OR g.vendor_id = CAST(:v AS uuid)) AND (CAST(:p AS text) IS NULL OR g.project_code = :p) "
        "AND (CAST(:loc AS text) IS NULL OR g.location = :loc) ORDER BY g.received_on DESC, g.number DESC"),
        {"fr": f.get("from") or None, "to": f.get("to") or None, "v": f.get("vendor") or None, "p": f.get("project") or None,
         "loc": f.get("location") or None}).all()
    billed = _billed_by_receipt(s, list({r.order_id for r in rows}))
    labels = cat_labels(s)
    from .general import charge_label
    charge = {str(o.id): charge_label(o.charge_to, o.cost_centre) for o in s.execute(text(
        "SELECT id, charge_to, cost_centre FROM purchase_orders WHERE project_code IS NULL"))}

    def general_label(oid: Any) -> str:
        return charge.get(str(oid), "")
    out = []
    for r in rows:
        row = _receipt_row(r, names, labels)
        unbilled = Decimal(0)
        for x in row["lines"]:
            b = billed.get((str(r.id), x["material_id"]), Decimal(0))
            x["billed"] = _qty(b)
            x["unbilled"] = _qty(Decimal(x["accepted"]) - b)
            unbilled += (Decimal(x["accepted"]) - b) * Decimal(x.get("landed_rate") or x["rate"])
        row.update({"project_name": r.project_name or general_label(r.order_id), "unbilled_value": _money(unbilled.quantize(CENT, ROUND_HALF_UP)),
                    "bill_state": "billed" if unbilled <= 0 else ("none" if unbilled >= r.value else "partly"),
                    "accepted_qty": _qty(sum((Decimal(x["accepted"]) for x in row["lines"]), Decimal(0))),
                    "rejected_qty": _qty(sum((Decimal(x["rejected"]) for x in row["lines"]), Decimal(0)))})
        if f.get("rejected") and not row["rejected"]:
            continue
        if f.get("unbilled") and row["bill_state"] == "billed":
            continue
        out.append(row)
    return out


def receipt_detail(s: Session, gid: Any) -> dict[str, Any]:
    g = receipt(s, gid)
    r = s.execute(text("SELECT journal_id, issue_journal_id, order_id FROM goods_receipts WHERE id = :i"), {"i": gid}).one()
    row = next((x for x in receipt_register(s, {}) if x["id"] == g["id"]), g)
    journals = [j for j in (r.journal_id or "").split(",") + (r.issue_journal_id or "").split(",") if j]
    if not g["project"]:
        return {**row, "journals": journals, "customer": None, "city": None}
    p = s.execute(text("SELECT p.name, pa.name AS customer, p.city FROM projects p JOIN parties pa ON pa.id = p.party_id WHERE p.code = :c"),
                  {"c": g["project"]}).one()
    return {**row, "journals": journals, "project_name": p.name, "customer": p.customer, "city": p.city}


def serial_lookup(s: Session, q: str) -> list[dict[str, Any]]:
    q = q.strip().upper()
    if len(q) < 3:
        raise ProcError("Enter at least 3 characters of the serial number.")
    rows = s.execute(text(
        "SELECT sn, m.ref_number, m.ref_id, m.name, m.location, m.created_at, g.received_on, g.order_id, g.project_code, o.number AS order_number, "
        "v.name AS vendor FROM stock_moves m, jsonb_array_elements_text(m.serials) sn, goods_receipts g, purchase_orders o, vendors v "
        "WHERE m.kind = 'receipt' AND g.id = m.ref_id AND o.id = g.order_id AND v.id = g.vendor_id AND sn LIKE :q ORDER BY sn LIMIT 50"),
        {"q": f"%{q}%"})
    places = serial_places(s, include_installed=True)
    out = []
    for r in rows:
        now = places.get(r.sn, {"location": r.location, "kind": "receipt", "ref_number": r.ref_number, "ref_id": str(r.ref_id)})
        out.append({"serial": r.sn, "item": r.name, "receipt": r.ref_number, "receipt_id": str(r.ref_id), "received_on": r.received_on.isoformat(),
                    "order": r.order_number, "order_id": str(r.order_id), "vendor": r.vendor, "project": r.project_code,
                    "location": "store" if now["location"] == STORE else "site",
                    "now_at": "store" if now["location"] == STORE else now["location"],
                    "issue": now["ref_number"] if now["kind"] == "issue_in" else None,
                    "installed": bool(now.get("installed")), "installed_by": now["ref_number"] if now.get("installed") else None})
    return out


_MOVE_SQL = (
    "SELECT m.*, coalesce(g.received_on, i.issued_on, c.used_on, k.counted_on, sm.moved_on, m.created_at::date) AS on_date FROM stock_moves m "
    "LEFT JOIN goods_receipts g ON m.ref_type = 'goods_receipt' AND g.id = m.ref_id "
    "LEFT JOIN material_issues i ON m.ref_type = 'issue' AND i.id = m.ref_id "
    "LEFT JOIN site_consumptions c ON m.ref_type = 'consumption' AND c.id = m.ref_id "
    "LEFT JOIN stock_counts k ON m.ref_type = 'count' AND k.id = m.ref_id "
    "LEFT JOIN site_moves sm ON m.ref_type = 'site_move' AND sm.id = m.ref_id ")
KIND_LABELS = {"receipt": "Received", "issue_out": "Issued to site", "issue_in": "Issued from store", "consumed": "Used at site",
               "count_adjust": "Count difference", "return_out": "Returned to store", "return_in": "Returned from site",
               "transfer_out": "Sent to another site", "transfer_in": "Received from another site"}


def stock_card(s: Session, item_code: str, location: str, frm: str | None, to: str | None) -> dict[str, Any]:
    """Every movement of one item at one location (the store, or a project's site), with running balances."""
    rows = s.execute(text(_MOVE_SQL + "WHERE m.item_code = :ic AND m.location = :loc ORDER BY on_date, m.created_at"),
                     {"ic": item_code, "loc": location}).all()
    if not rows and not s.execute(text("SELECT 1 FROM items WHERE code = :c"), {"c": item_code}).first():
        raise ProcError("Item not found.", 404)
    f = dt.date.fromisoformat(frm) if frm else None
    t = dt.date.fromisoformat(to) if to else None
    oq, ov = Decimal(0), Decimal(0)
    out: list[dict[str, Any]] = []
    q, v = Decimal(0), Decimal(0)
    for r in rows:
        if f and r.on_date < f:
            oq += r.qty
            ov += r.value
            continue
        if t and r.on_date > t:
            break
        if not out:
            q, v = oq, ov
        q += r.qty
        v += r.value
        out.append({"date": r.on_date.isoformat(), "kind": r.kind, "kind_label": KIND_LABELS[r.kind], "document": r.ref_number,
                    "ref_type": r.ref_type, "ref_id": str(r.ref_id), "project": r.for_project,
                    "in": _qty(r.qty) if r.qty > 0 else "", "out": _qty(-r.qty) if r.qty < 0 else "",
                    "rate": _money(abs(r.value / r.qty)), "value_in": _money(r.value) if r.value > 0 else "",
                    "value_out": _money(-r.value) if r.value < 0 else "", "balance": _qty(q), "balance_value": _money(v)})
    if not out:
        q, v = oq, ov
    name = s.execute(text("SELECT name, unit FROM items WHERE code = :c"), {"c": item_code}).first()
    return {"item_code": item_code, "name": name.name if name else item_code, "unit": name.unit if name else "", "location": location,
            "opening": {"qty": _qty(oq), "value": _money(ov)}, "rows": out, "closing": {"qty": _qty(q), "value": _money(v)}}


def stock_summary(s: Session, frm: str | None, to: str | None, location: str | None) -> list[dict[str, Any]]:
    """Per item and location: opening, in, out and closing, in quantity and value, for the period."""
    rows = s.execute(text(_MOVE_SQL + "WHERE (CAST(:loc AS text) IS NULL OR m.location = :loc)"), {"loc": location or None}).all()
    f = dt.date.fromisoformat(frm) if frm else None
    t = dt.date.fromisoformat(to) if to else None
    agg: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        if t and r.on_date > t:
            continue
        a = agg.setdefault((r.item_code, r.location), {"item_code": r.item_code, "name": r.name, "unit": r.unit, "location": r.location,
                                                       "oq": Decimal(0), "ov": Decimal(0), "iq": Decimal(0), "iv": Decimal(0),
                                                       "xq": Decimal(0), "xv": Decimal(0)})
        if f and r.on_date < f:
            a["oq"] += r.qty
            a["ov"] += r.value
        elif r.qty > 0:
            a["iq"] += r.qty
            a["iv"] += r.value
        else:
            a["xq"] -= r.qty
            a["xv"] -= r.value
    out = []
    for a in sorted(agg.values(), key=lambda a: (a["location"] != STORE, a["location"], a["name"])):
        cq, cv = a["oq"] + a["iq"] - a["xq"], a["ov"] + a["iv"] - a["xv"]
        out.append({"item_code": a["item_code"], "name": a["name"], "unit": a["unit"], "location": a["location"],
                    "location_label": "Store" if a["location"] == STORE else f"{a['location']} site",
                    "opening": _qty(a["oq"]), "opening_value": _money(a["ov"]), "in": _qty(a["iq"]), "in_value": _money(a["iv"]),
                    "out": _qty(a["xq"]), "out_value": _money(a["xv"]), "closing": _qty(cq), "closing_value": _money(cv)})
    return out


# ---- monthly checks for Finance ---------------------------------------------------------------------------------

def _gl(s: Session, accounts: list[str], by_warehouse: bool = True) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for r in s.execute(text(
            "SELECT coalesce(l.dimensions->>'warehouse', '') AS wh, sum(CASE WHEN l.side = 'debit' THEN l.amount ELSE -l.amount END) AS bal "
            "FROM journal_lines l WHERE l.account = ANY(:a) GROUP BY 1"), {"a": accounts}):
        out[r.wh if by_warehouse else ""] = out.get(r.wh if by_warehouse else "", Decimal(0)) + r.bal
    return out


def stock_check(s: Session) -> dict[str, Any]:
    """Store stock (the stock ledger) against the stock accounts in the books, for the store. Stock in the books under
    other warehouses came from before store tracking, and is shown separately rather than as a difference."""
    from ..finance import setup as fs
    m = fs.mapping(s).accounts
    accounts = [m["inventory_panels"], m["inventory_other"]]
    gl = _gl(s, accounts)
    ledger = Decimal(s.execute(text("SELECT coalesce(sum(value), 0) FROM stock_moves WHERE location = 'STORE'")).scalar_one())
    sites = {k: v for k, v in gl.items() if k.startswith("SITE-")}
    other = {k: v for k, v in gl.items() if k != STORE and not k.startswith("SITE-") and v != 0}
    books_store = gl.get(STORE, Decimal(0))
    site_left = sum(sites.values(), Decimal(0))
    diff = books_store - ledger
    return {"accounts": accounts, "ledger_store": _money(ledger), "books_store": _money(books_store), "difference": _money(diff),
            "site_in_books": _money(site_left), "ok": diff == 0 and site_left == 0,
            "earlier": [{"warehouse": k, "value": _money(v)} for k, v in sorted(other.items())],
            "earlier_total": _money(sum(other.values(), Decimal(0)))}


def grni_ageing(s: Session, as_of: str | None = None) -> dict[str, Any]:
    """Goods received and not yet billed, by order, aged from the oldest unbilled receipt, against the books."""
    from ..finance import setup as fs
    day = dt.date.fromisoformat(as_of) if as_of else _today()
    regs = receipt_register(s, {"to": day.isoformat()})
    by_order: dict[str, dict[str, Any]] = {}
    for g in regs:
        if Decimal(g["unbilled_value"]) <= 0:
            continue
        o = by_order.setdefault(g["order_id"], {"order_id": g["order_id"], "order": g["order_number"], "vendor": g["vendor"],
                                               "project": g["project"], "value": Decimal(0), "oldest": g["received_on"], "receipts": []})
        o["value"] += Decimal(g["unbilled_value"])
        o["oldest"] = min(o["oldest"], g["received_on"])
        o["receipts"].append(g["number"])
    # Bills above the order value already cleared part of what is listed; held bills are shown as waiting.
    held = {str(r.order_id): r.amt for r in s.execute(text(
        "SELECT order_id, sum(taxable) AS amt FROM bill_matches WHERE status = 'held' GROUP BY order_id"))}
    buckets = {"0-30": Decimal(0), "31-60": Decimal(0), "61-90": Decimal(0), "over 90": Decimal(0)}
    rows = []
    for o in sorted(by_order.values(), key=lambda o: o["oldest"]):
        age = (day - dt.date.fromisoformat(o["oldest"])).days
        b = "0-30" if age <= 30 else "31-60" if age <= 60 else "61-90" if age <= 90 else "over 90"
        buckets[b] += o["value"]
        rows.append({**o, "value": _money(o["value"]), "age_days": age, "bucket": b,
                     "held_bill": _money(held[o["order_id"]]) if o["order_id"] in held else None})
    total = sum(buckets.values(), Decimal(0))
    grni = fs.mapping(s).accounts["grni"]
    books = -sum(_gl(s, [grni], by_warehouse=False).values(), Decimal(0))
    # Journals from the purchase order flow: receipts, price differences, and Finance bills recorded from bill matches.
    flow_ids: set[str] = set()
    for r in s.execute(text("SELECT journal_id FROM goods_receipts WHERE journal_id IS NOT NULL")):
        flow_ids.update(j for j in r.journal_id.split(",") if j)
    for r in s.execute(text("SELECT difference_journal_id FROM bill_matches WHERE difference_journal_id IS NOT NULL")):
        flow_ids.update(j for j in r.difference_journal_id.split(",") if j)
    for r in s.execute(text("SELECT f.journal_id FROM finance_documents f WHERE f.id::text IN "
                            "(SELECT jsonb_array_elements_text(bill_ids) FROM bill_matches)")):
        if r.journal_id:
            flow_ids.add(r.journal_id)
    flow = -Decimal(s.execute(text(
        "SELECT coalesce(sum(CASE WHEN side = 'debit' THEN amount ELSE -amount END), 0) FROM journal_lines "
        "WHERE account = :a AND journal_id = ANY(:j)"), {"a": grni, "j": list(flow_ids)}).scalar_one())
    outside = books - flow
    return {"as_of": day.isoformat(), "rows": rows, "buckets": {k: _money(v) for k, v in buckets.items()}, "total": _money(total),
            "books": _money(books), "books_orders": _money(flow), "outside_orders": _money(outside),
            "difference": _money(flow - total), "ok": flow == total}
