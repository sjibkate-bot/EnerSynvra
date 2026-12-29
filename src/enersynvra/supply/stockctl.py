"""Stock control: material issue requests from site, consumption at site, physical counts, reorder levels,
reconciliation of the store and each site, and stock valuation.

- A site asks the store for material with a material request. The Purchase head (or the CEO when no one holds that
  duty) approves it, and the store issues against it, all at once or in parts. Nothing is issued beyond what was
  approved.
- The site records what it used, against the project and, if it likes, a plan task. Material at site is already
  project cost, so consumption moves quantity only; it is what makes site stock and site reconciliation possible.
- A physical count compares what is there with the books, item by item. The difference becomes a stock movement.
  At the store it is also posted to the books: a shortage is written off, an excess is brought in, at average cost.
- The store is valued at weighted average cost: each receipt adds its landed cost, each issue leaves at the average.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..finance import documents as docs
from ..platform import approval_store
from ..platform import approvals as ap
from ..platform.numbering import next_number
from .procurement import ProcError, _money, _names, _num, _qty, cat_labels
from .stores import STORE, _date, _item_class, _move, _post, _today

CENT = Decimal("0.01")
MRQ_LABELS = {"pending": "Waiting for approval", "approved": "Approved, to issue", "rejected": "Returned", "withdrawn": "Withdrawn",
              "part_issued": "Partly issued", "issued": "Issued", "closed": "Closed"}


def _clean(v: Any, n: int = 500) -> str:
    return " ".join(str(v or "").split())[:n]


def _open_project(s: Session, code: str) -> Any:
    p = s.execute(text("SELECT code, name, stage FROM projects WHERE code = :c"), {"c": code}).first()
    if not p:
        raise ProcError("Choose a project.", 404)
    return p


def _items(s: Session) -> dict[str, Any]:
    return {r.code: r for r in s.execute(text("SELECT code, name, category, unit, reorder_level FROM items"))}


def balances(s: Session, location: str) -> dict[str, dict[str, Any]]:
    """What the books say is at one location now, item by item: quantity, value and average rate."""
    out: dict[str, dict[str, Any]] = {}
    for r in s.execute(text("SELECT item_code, name, category, unit, sum(qty) AS qty, sum(value) AS value FROM stock_moves "
                            "WHERE location = :l AND item_code IS NOT NULL GROUP BY item_code, name, category, unit"), {"l": location}):
        q, v = Decimal(r.qty), Decimal(r.value)
        out[r.item_code] = {"item_code": r.item_code, "name": r.name, "category": r.category, "unit": r.unit, "qty": q, "value": v,
                            "rate": (v / q) if q > 0 else Decimal(0)}
    return out


# ---- material requests --------------------------------------------------------------------------------------------

def _approver(s: Session, email: str) -> tuple[str | None, str]:
    holders = approval_store.holders(s)
    duty = "purchase_head" if "purchase_head" in holders else "ceo"
    return ap.acting_as(duty, holders, email, _today()), ap.DUTIES[duty]


def raise_request(s: Session, body: dict[str, Any], email: str) -> dict[str, Any]:
    p = _open_project(s, str(body.get("project") or ""))
    if p.stage == "handed_over":
        raise ProcError("This project is handed over: ask for material on an open project.")
    needed = None
    if body.get("needed_by"):
        try:
            needed = dt.date.fromisoformat(str(body["needed_by"]))
        except ValueError:
            raise ProcError("Needed by: choose a date.") from None
    items = _items(s)
    lines, seen = [], set()
    for i, raw in enumerate(body.get("lines") or [], 1):
        code = str(raw.get("item_code") or "")
        it = items.get(code)
        if not it:
            raise ProcError(f"Line {i}: choose an item from the item list.")
        if code in seen:
            raise ProcError(f"{it.name} is on the request twice.")
        seen.add(code)
        qty = _num(raw.get("qty"), f"{it.name}: quantity")
        lines.append({"item_code": code, "name": it.name, "category": it.category, "unit": it.unit, "qty": _qty(qty), "issued": "0"})
    if not lines:
        raise ProcError("Add at least one item.")
    reason = _clean(body.get("reason"))
    if not reason:
        raise ProcError("Say what the material is for.")
    number = next_number(s, "MIR")
    rid: Any = s.execute(text(
        "INSERT INTO store_requests (tenant_id, number, project_code, needed_by, lines, reason, status, requested_by) VALUES "
        "(current_setting('app.tenant_id')::uuid, :n, :p, :nb, CAST(:l AS jsonb), :r, 'pending', :e) RETURNING id"),
        {"n": number, "p": p.code, "nb": needed, "l": json.dumps(lines), "r": reason, "e": email}).scalar_one()
    return {"id": str(rid), "number": number}


def _request(s: Session, rid: Any) -> Any:
    r = s.execute(text("SELECT * FROM store_requests WHERE id = CAST(:i AS uuid)"), {"i": str(rid)}).first()
    if not r:
        raise ProcError("Material request not found.", 404)
    return r


def _row(r: Any, names: dict[str, str], store: dict[str, dict[str, Any]], projects: dict[str, str]) -> dict[str, Any]:
    lines = []
    for x in r.lines:
        left = Decimal(x["qty"]) - Decimal(x.get("issued") or 0)
        lines.append({**x, "left": _qty(max(left, Decimal(0))), "in_store": _qty(store.get(x["item_code"], {}).get("qty", Decimal(0)))})
    return {"id": str(r.id), "number": r.number, "project": r.project_code, "project_name": projects.get(r.project_code, ""),
            "needed_by": r.needed_by.isoformat() if r.needed_by else None, "lines": lines, "reason": r.reason,
            "status": r.status, "status_label": MRQ_LABELS[r.status], "requested_by": names.get(r.requested_by, r.requested_by),
            "requested_by_email": r.requested_by, "created_at": r.created_at.isoformat(),
            "decided_by": names.get(r.decided_by, r.decided_by) if r.decided_by else None,
            "decided_at": r.decided_at.isoformat() if r.decided_at else None, "decision_note": r.decision_note}


def requests(s: Session, email: str, project: str | None = None) -> dict[str, Any]:
    names = _names(s)
    store = balances(s, STORE)
    projects = {r.code: r.name for r in s.execute(text("SELECT code, name FROM projects"))}
    rows = s.execute(text("SELECT * FROM store_requests WHERE (CAST(:p AS text) IS NULL OR project_code = :p) "
                          "ORDER BY created_at DESC"), {"p": project}).all()
    acting, who = _approver(s, email)
    return {"requests": [_row(r, names, store, projects) for r in rows], "approver": who, "can_decide": bool(acting)}


def request_detail(s: Session, rid: Any, email: str) -> dict[str, Any]:
    r = _request(s, rid)
    store = balances(s, STORE)
    projects = {x.code: x.name for x in s.execute(text("SELECT code, name FROM projects"))}
    acting, who = _approver(s, email)
    issues = [{"id": str(x.id), "number": x.number, "issued_on": x.issued_on.isoformat(), "value": _money(x.value)}
              for x in s.execute(text("SELECT id, number, issued_on, value FROM material_issues WHERE request_id = :i ORDER BY issued_on"),
                                 {"i": r.id})]
    return {**_row(r, _names(s), store, projects), "approver": who, "can_decide": bool(acting) and r.requested_by != email,
            "issues": issues}


def decide(s: Session, rid: Any, approve: bool, note: str, email: str) -> dict[str, Any]:
    r = _request(s, rid)
    if r.status != "pending":
        raise ProcError("This request has already been decided.")
    acting, who = _approver(s, email)
    if not acting:
        raise ProcError(f"Only the {who} approves material requests.", 403)
    if r.requested_by == email:
        raise ProcError("Someone other than the person who asked approves the request.", 403)
    note = _clean(note)
    if not approve and not note:
        raise ProcError("Say why the request is returned.")
    s.execute(text("UPDATE store_requests SET status = :st, decided_by = :e, decided_as = :a, decided_at = now(), decision_note = :n "
                   "WHERE id = :i"), {"st": "approved" if approve else "rejected", "e": email, "a": acting, "n": note, "i": r.id})
    return {"number": r.number, "status": "approved" if approve else "rejected"}


def withdraw(s: Session, rid: Any, email: str) -> dict[str, Any]:
    r = _request(s, rid)
    if r.requested_by != email:
        raise ProcError("Only the person who asked can withdraw the request.", 403)
    if r.status != "pending":
        raise ProcError("Only a request waiting for approval can be withdrawn.")
    s.execute(text("UPDATE store_requests SET status = 'withdrawn' WHERE id = :i"), {"i": r.id})
    return {"number": r.number, "status": "withdrawn"}


def close(s: Session, rid: Any, note: str, email: str) -> dict[str, Any]:
    """Nothing more will be issued: the rest of an approved request is not needed after all."""
    r = _request(s, rid)
    if r.status not in ("approved", "part_issued"):
        raise ProcError("Only an approved request with material still to issue can be closed.")
    s.execute(text("UPDATE store_requests SET status = 'closed', decision_note = CASE WHEN decision_note = '' THEN :n "
                   "ELSE decision_note || ' · Closed: ' || :n END WHERE id = :i"), {"n": _clean(note) or "Closed", "i": r.id})
    return {"number": r.number, "status": "closed"}


def check_issue_against(s: Session, rid: Any, project: str, lines: list[dict[str, Any]]) -> Any:
    """Issues against a request stay within what was approved and still to issue, for the request's project."""
    r = _request(s, rid)
    if r.status not in ("approved", "part_issued"):
        raise ProcError(f"{r.number} is not approved for issue.")
    if r.project_code != project:
        raise ProcError(f"{r.number} is for {r.project_code}, not {project}.")
    left = {x["item_code"]: Decimal(x["qty"]) - Decimal(x.get("issued") or 0) for x in r.lines}
    for x in lines:
        if x["item_code"] not in left:
            raise ProcError(f"{x['name']} is not on {r.number}.")
        if Decimal(x["qty"]) > left[x["item_code"]]:
            raise ProcError(f"{x['name']}: {r.number} has {_qty(left[x['item_code']])} {x['unit']} still to issue.")
    return r


def record_issue_against(s: Session, r: Any, lines: list[dict[str, Any]]) -> None:
    issued = {x["item_code"]: Decimal(x["qty"]) for x in lines}
    new_lines, done = [], True
    for x in r.lines:
        got = Decimal(x.get("issued") or 0) + issued.get(x["item_code"], Decimal(0))
        new_lines.append({**x, "issued": _qty(got)})
        if got < Decimal(x["qty"]):
            done = False
    s.execute(text("UPDATE store_requests SET lines = CAST(:l AS jsonb), status = :st WHERE id = :i"),
              {"l": json.dumps(new_lines), "st": "issued" if done else "part_issued", "i": r.id})


def waiting_for(s: Session, email: str) -> list[dict[str, Any]]:
    acting, _ = _approver(s, email)
    if not acting:
        return []
    names = _names(s)
    store = balances(s, STORE)
    projects = {r.code: r.name for r in s.execute(text("SELECT code, name FROM projects"))}
    return [_row(r, names, store, projects) for r in s.execute(text(
        "SELECT * FROM store_requests WHERE status = 'pending' AND requested_by <> :e ORDER BY created_at"), {"e": email})]


# ---- consumption at site ------------------------------------------------------------------------------------------

def record_consumption(s: Session, code: str, body: dict[str, Any], email: str) -> dict[str, Any]:
    p = _open_project(s, code)
    on = _date(body.get("used_on") or _today().isoformat(), "Date used")
    have = balances(s, p.code)
    lines = []
    for i, raw in enumerate(body.get("lines") or [], 1):
        st = have.get(str(raw.get("item_code") or ""))
        if not st or st["qty"] <= 0:
            raise ProcError(f"Line {i}: choose an item that is at the site.")
        if not str(raw.get("qty") or "").strip():
            continue
        qty = _num(raw.get("qty"), f"{st['name']}: quantity used")
        if qty > st["qty"]:
            raise ProcError(f"{st['name']}: only {_qty(st['qty'])} {st['unit']} is at the site.")
        value = st["value"] if qty == st["qty"] else (qty * st["rate"]).quantize(CENT, ROUND_HALF_UP)
        lines.append({"item_code": st["item_code"], "name": st["name"], "category": st["category"], "unit": st["unit"],
                      "qty": _qty(qty), "rate": _money(st["rate"]), "value": _money(value)})
    if not lines:
        raise ProcError("Enter the quantity used for at least one item.")
    total = sum((Decimal(x["value"]) for x in lines), Decimal(0))
    number = next_number(s, "CON")
    cid: Any = s.execute(text(
        "INSERT INTO site_consumptions (tenant_id, number, project_code, used_on, task, lines, value, note, created_by) VALUES "
        "(current_setting('app.tenant_id')::uuid, :n, :p, :on, :t, CAST(:l AS jsonb), :v, :nt, :e) RETURNING id"),
        {"n": number, "p": p.code, "on": on, "t": _clean(body.get("task"), 200), "l": json.dumps(lines), "v": total,
         "nt": _clean(body.get("note")), "e": email}).scalar_one()
    for x in lines:
        _move(s, p.code, x, -Decimal(x["qty"]), -Decimal(x["value"]), "consumed", "consumption", cid, number, p.code, [], email)
    return {"number": number, "value": _money(total), "lines": lines}


def consumptions(s: Session, code: str) -> list[dict[str, Any]]:
    names = _names(s)
    return [{"id": str(r.id), "number": r.number, "used_on": r.used_on.isoformat(), "task": r.task, "lines": r.lines,
             "value": _money(r.value), "note": r.note, "created_by": names.get(r.created_by, r.created_by)}
            for r in s.execute(text("SELECT * FROM site_consumptions WHERE project_code = :p ORDER BY used_on DESC, number DESC"), {"p": code})]


# ---- physical counts ----------------------------------------------------------------------------------------------

def _location(s: Session, loc: str) -> str:
    if loc == STORE:
        return STORE
    return str(_open_project(s, loc).code)


def count_sheet(s: Session, loc: str) -> list[dict[str, Any]]:
    """The items to count at a location, with what the books say (the counter sees it only after counting, if they like)."""
    loc = _location(s, loc)
    labels = cat_labels(s)
    return [{"item_code": b["item_code"], "name": b["name"], "category_label": labels.get(b["category"], b["category"]),
             "unit": b["unit"], "book": _qty(b["qty"]), "rate": _money(b["rate"])}
            for b in sorted(balances(s, loc).values(), key=lambda b: (b["category"], b["name"])) if b["qty"] > 0]


def record_count(s: Session, poster: docs.Poster, loc: str, body: dict[str, Any], email: str) -> dict[str, Any]:
    loc = _location(s, loc)
    on = _date(body.get("counted_on") or _today().isoformat(), "Date counted")
    book = balances(s, loc)
    lines = []
    for raw in body.get("lines") or []:
        b = book.get(str(raw.get("item_code") or ""))
        if not b:
            raise ProcError("A counted item is not in the books at this location.")
        if str(raw.get("counted") or "").strip() == "":
            continue
        try:
            counted = Decimal(str(raw.get("counted")).replace(",", ""))
        except Exception:
            raise ProcError(f"{b['name']}: enter the quantity counted.") from None
        if counted < 0:
            raise ProcError(f"{b['name']}: the count cannot be below zero.")
        diff = counted - b["qty"]
        if counted == 0 and b["qty"] > 0:
            vdiff = -b["value"]
        else:
            vdiff = (diff * b["rate"]).quantize(CENT, ROUND_HALF_UP)
        reason = _clean(raw.get("reason"), 200)
        if diff != 0 and not reason:
            raise ProcError(f"{b['name']}: say why the count differs from the books ({_qty(b['qty'])} {b['unit']}).")
        lines.append({"item_code": b["item_code"], "name": b["name"], "category": b["category"], "unit": b["unit"],
                      "book": _qty(b["qty"]), "counted": _qty(counted), "difference": _qty(diff), "rate": _money(b["rate"]),
                      "value_difference": _money(vdiff), "reason": reason})
    if not lines:
        raise ProcError("Enter the count for at least one item.")
    total = sum((Decimal(x["value_difference"]) for x in lines), Decimal(0))
    number = next_number(s, "CNT")
    cid: Any = s.execute(text("SELECT gen_random_uuid()")).scalar_one()
    jid = None
    if loc == STORE:
        short: dict[str, Decimal] = {}
        excess: dict[str, Decimal] = {}
        for x in lines:
            v = Decimal(x["value_difference"])
            cls = _item_class(x["category"])
            if v < 0:
                short[cls] = short.get(cls, Decimal(0)) - v
            elif v > 0:
                excess[cls] = excess.get(cls, Decimal(0)) + v
        ids = [j for j in (_post(poster, f"CNT-{cid}-S", "STOCK_COUNT_SHORT", on, number, "value", short, {}, {"warehouse": STORE}),
                           _post(poster, f"CNT-{cid}-E", "STOCK_COUNT_EXCESS", on, number, "value", excess, {}, {"warehouse": STORE})) if j]
        jid = ",".join(ids) or None
    s.execute(text("INSERT INTO stock_counts (id, tenant_id, number, location, counted_on, lines, value_difference, note, journal_id, created_by) "
                   "VALUES (:id, current_setting('app.tenant_id')::uuid, :n, :l, :on, CAST(:ln AS jsonb), :v, :nt, :j, :e)"),
              {"id": cid, "n": number, "l": loc, "on": on, "ln": json.dumps(lines), "v": total, "nt": _clean(body.get("note")),
               "j": jid, "e": email})
    for x in lines:
        if Decimal(x["difference"]) != 0:
            _move(s, loc, x, Decimal(x["difference"]), Decimal(x["value_difference"]), "count_adjust", "count", cid, number,
                  None if loc == STORE else loc, [], email)
    return {"number": number, "value_difference": _money(total), "lines": lines, "posted": bool(jid)}


def counts(s: Session, loc: str | None = None) -> list[dict[str, Any]]:
    names = _names(s)
    return [{"id": str(r.id), "number": r.number, "location": r.location,
             "location_label": "Store" if r.location == STORE else f"{r.location} site", "counted_on": r.counted_on.isoformat(),
             "lines": r.lines, "items": len(r.lines), "differences": sum(1 for x in r.lines if Decimal(x["difference"]) != 0),
             "value_difference": _money(r.value_difference), "note": r.note, "posted": bool(r.journal_id),
             "created_by": names.get(r.created_by, r.created_by)}
            for r in s.execute(text("SELECT * FROM stock_counts WHERE (CAST(:l AS text) IS NULL OR location = :l) "
                                    "ORDER BY counted_on DESC, number DESC"), {"l": loc})]


# ---- reorder levels -----------------------------------------------------------------------------------------------

def below_reorder(s: Session) -> list[dict[str, Any]]:
    """Store items at or below their reorder level, with what is already on order or asked for."""
    store = balances(s, STORE)
    on_order: dict[str, Decimal] = {}
    for r in s.execute(text(
            "SELECT l->>'item_code' AS ic, sum((l->>'qty')::numeric) AS q FROM purchase_orders o, jsonb_array_elements(o.lines) l "
            "WHERE o.status IN ('pending_approval', 'approved') AND o.deliver_to = 'store' AND l->>'item_code' IS NOT NULL GROUP BY 1")):
        on_order[r.ic] = Decimal(r.q)
    received: dict[str, Decimal] = {}
    for r in s.execute(text(
            "SELECT l->>'item_code' AS ic, sum((l->>'accepted')::numeric) AS q FROM goods_receipts g "
            "JOIN purchase_orders o ON o.id = g.order_id, jsonb_array_elements(g.lines) l "
            "WHERE o.status IN ('pending_approval', 'approved') AND o.deliver_to = 'store' AND l->>'item_code' IS NOT NULL GROUP BY 1")):
        received[r.ic] = Decimal(r.q)
    labels = cat_labels(s)
    out = []
    for it in _items(s).values():
        level = Decimal(it.reorder_level or 0)
        if level <= 0:
            continue
        have = store.get(it.code, {}).get("qty", Decimal(0))
        if have > level:
            continue
        pending = max(on_order.get(it.code, Decimal(0)) - received.get(it.code, Decimal(0)), Decimal(0))
        out.append({"item_code": it.code, "name": it.name, "category_label": labels.get(it.category, it.category), "unit": it.unit,
                    "in_store": _qty(have), "reorder_level": _qty(level), "on_order": _qty(pending),
                    "suggest": _qty(max(level * 2 - have - pending, Decimal(0)))})
    return sorted(out, key=lambda x: (Decimal(x["in_store"]) - Decimal(x["reorder_level"])))


# ---- reconciliation and valuation ---------------------------------------------------------------------------------

_DATED = (
    "SELECT m.*, coalesce(g.received_on, i.issued_on, c.used_on, k.counted_on, m.created_at::date) AS on_date FROM stock_moves m "
    "LEFT JOIN goods_receipts g ON m.ref_type = 'goods_receipt' AND g.id = m.ref_id "
    "LEFT JOIN material_issues i ON m.ref_type = 'issue' AND i.id = m.ref_id "
    "LEFT JOIN site_consumptions c ON m.ref_type = 'consumption' AND c.id = m.ref_id "
    "LEFT JOIN stock_counts k ON m.ref_type = 'count' AND k.id = m.ref_id ")


def reconciliation(s: Session, loc: str, frm: str | None, to: str | None) -> dict[str, Any]:
    """Opening + received + issued in − issued out − used ± count differences = closing, item by item, for one location
    and period. A site also shows its planned quantity (the project's materials list), so use can be read against plan."""
    loc = _location(s, loc)
    f = dt.date.fromisoformat(frm) if frm else None
    t = dt.date.fromisoformat(to) if to else None
    rows = s.execute(text(_DATED + "WHERE m.location = :l AND m.item_code IS NOT NULL ORDER BY on_date, m.created_at"), {"l": loc}).all()
    keys = ("opening", "received", "issued_in", "issued_out", "consumed", "adjusted")
    agg: dict[str, dict[str, Any]] = {}
    for r in rows:
        if t and r.on_date > t:
            continue
        a = agg.setdefault(r.item_code, {"item_code": r.item_code, "name": r.name, "category": r.category, "unit": r.unit,
                                         **{k: Decimal(0) for k in keys}, **{k + "_value": Decimal(0) for k in keys}})
        if f and r.on_date < f:
            k = "opening"
        else:
            k = {"receipt": "received", "issue_in": "issued_in", "issue_out": "issued_out", "consumed": "consumed",
                 "count_adjust": "adjusted"}[r.kind]
        sign = Decimal(-1) if k in ("issued_out", "consumed") else Decimal(1)
        a[k] += sign * Decimal(r.qty)
        a[k + "_value"] += sign * Decimal(r.value)
    planned: dict[str, Decimal] = {}
    if loc != STORE:
        for r in s.execute(text("SELECT item_code, sum(qty) AS q FROM project_materials WHERE project_code = :p AND item_code IS NOT NULL "
                                "GROUP BY item_code"), {"p": loc}):
            planned[r.item_code] = Decimal(r.q)
        # Planned items nothing has reached yet still show, so the site sees what is still to come.
        missing = [c for c in planned if c not in agg]
        if missing:
            for r in s.execute(text("SELECT code, name, category, unit FROM items WHERE code = ANY(:c)"), {"c": missing}):
                agg[r.code] = {"item_code": r.code, "name": r.name, "category": r.category, "unit": r.unit,
                               **{k: Decimal(0) for k in keys}, **{k + "_value": Decimal(0) for k in keys}}
    last: dict[str, dict[str, Any]] = {}
    for c in s.execute(text("SELECT number, counted_on, lines FROM stock_counts WHERE location = :l "
                            "AND (CAST(:t AS date) IS NULL OR counted_on <= CAST(:t AS date)) ORDER BY counted_on, created_at"),
                       {"l": loc, "t": t}):
        for x in c.lines:
            last[x["item_code"]] = {"number": c.number, "on": c.counted_on.isoformat(), "counted": x["counted"],
                                    "difference": x["difference"], "value_difference": x["value_difference"]}
    labels = cat_labels(s)
    out = []
    totals = {k + "_value": Decimal(0) for k in keys} | {"closing_value": Decimal(0)}
    def moved(a: dict[str, Any]) -> bool:  # items that reached the location first, planned-only after
        return any(a[k] for k in keys)

    for a in sorted(agg.values(), key=lambda a: (not moved(a), a["category"], a["name"])):
        closing = a["opening"] + a["received"] + a["issued_in"] - a["issued_out"] - a["consumed"] + a["adjusted"]
        cval = a["opening_value"] + a["received_value"] + a["issued_in_value"] - a["issued_out_value"] - a["consumed_value"] + a["adjusted_value"]
        for k in keys:
            totals[k + "_value"] += a[k + "_value"]
        totals["closing_value"] += cval
        row = {"item_code": a["item_code"], "name": a["name"], "category_label": labels.get(a["category"], a["category"]), "unit": a["unit"],
               **{k: _qty(a[k]) for k in keys}, "closing": _qty(closing), "closing_value": _money(cval),
               "adjusted_value": _money(a["adjusted_value"]), "consumed_value": _money(a["consumed_value"]),
               "last_count": last.get(a["item_code"])}
        if loc != STORE:
            p = planned.get(a["item_code"])
            used = a["consumed"]
            row["planned"] = _qty(p) if p is not None else None
            row["used_vs_plan"] = _qty(used - p) if p is not None else None
        out.append(row)
    return {"location": loc, "location_label": "Store" if loc == STORE else f"{loc} site", "from": frm, "to": to, "rows": out,
            "totals": {k: _money(v) for k, v in totals.items()},
            "counts": counts(s, loc)[:5], "last_counted": max((x["on"] for x in last.values()), default=None)}


def valuation(s: Session, as_of: str | None) -> dict[str, Any]:
    """Store stock at weighted average cost on a date, by category, with the books' stock accounts for comparison."""
    day = dt.date.fromisoformat(as_of) if as_of else _today()
    rows = s.execute(text(_DATED + "WHERE m.location = :l AND m.item_code IS NOT NULL"), {"l": STORE}).all()
    agg: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r.on_date > day:
            continue
        a = agg.setdefault(r.item_code, {"item_code": r.item_code, "name": r.name, "category": r.category, "unit": r.unit,
                                         "qty": Decimal(0), "value": Decimal(0), "last_in": None})
        a["qty"] += Decimal(r.qty)
        a["value"] += Decimal(r.value)
        if r.qty > 0 and r.kind == "receipt":
            a["last_in"] = r.on_date.isoformat()
    labels = cat_labels(s)
    items = _items(s)
    out: list[dict[str, Any]] = []
    by_cat: dict[str, Decimal] = {}
    for a in sorted(agg.values(), key=lambda a: (a["category"], a["name"])):
        if a["qty"] <= 0:
            continue
        cat = labels.get(a["category"], a["category"])
        by_cat[cat] = by_cat.get(cat, Decimal(0)) + a["value"]
        age = (day - dt.date.fromisoformat(a["last_in"])).days if a["last_in"] else None
        lvl = items.get(a["item_code"])
        out.append({"item_code": a["item_code"], "name": a["name"], "category_label": cat, "unit": a["unit"], "qty": _qty(a["qty"]),
                    "rate": _money(a["value"] / a["qty"]), "value": _money(a["value"]), "last_received": a["last_in"], "age_days": age,
                    "reorder_level": _qty(Decimal(lvl.reorder_level)) if lvl and lvl.reorder_level else None})
    total = sum(by_cat.values(), Decimal(0))
    return {"as_of": day.isoformat(), "method": "Weighted average cost", "rows": out,
            "by_category": [{"category": k, "value": _money(v)} for k, v in sorted(by_cat.items(), key=lambda kv: -kv[1])],
            "total": _money(total)}


def sites(s: Session) -> list[dict[str, Any]]:
    """Every project with material at site: value there now, used, and when it was last counted."""
    out = []
    for r in s.execute(text(
            "SELECT m.location, p.name, p.stage, sum(m.value) AS value, sum(-m.value) FILTER (WHERE m.kind = 'consumed') AS used, "
            "sum(m.value) FILTER (WHERE m.kind = 'count_adjust') AS adjusted FROM stock_moves m JOIN projects p ON p.code = m.location "
            "GROUP BY m.location, p.name, p.stage ORDER BY m.location")):
        lc = s.execute(text("SELECT max(counted_on) FROM stock_counts WHERE location = :l"), {"l": r.location}).scalar()
        out.append({"project": r.location, "name": r.name, "stage": r.stage, "value": _money(Decimal(r.value or 0)),
                    "used": _money(Decimal(r.used or 0)), "adjusted": _money(Decimal(r.adjusted or 0)),
                    "last_counted": lc.isoformat() if lc else None})
    return out
