"""Solar records: DCR/ALMM proof for panels, module flash-test data, the as-built map and the warranty register.

- DCR. Projects under net metering, open access or PM Surya Ghar must use panels made with Indian cells (ALMM List-II)
  in ALMM-listed modules (List-I). An item is marked DCR in the item master; panels that are not DCR cannot reach such a
  project (by issue, delivery to site or transfer). A supplier's DCR declaration records which serials it covers. The
  project's DCR report lists every panel serial with its proof, in the layout the DISCOM or portal asks for.
- Flash-test data. The panel maker's list of measured power per serial is imported in whatever layout the maker uses.
- As-built. The plant is laid out as inverters, MPPTs and strings; placing a serial in a position (typed or scanned)
  also records it as used at site, so the site enters each panel once.
- Warranty. Each installed serial carries the item's product and performance warranty from the project's commissioning
  date (from installation until commissioning is recorded). Claims are raised against a serial; a replacement taken from
  the site takes the failed unit's place in the as-built.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..platform.numbering import next_number
from . import formats
from .procurement import ProcError, _names
from .stores import STORE, _date, _serials, _today, serial_places

SCHEMES = {"none": "No scheme", "net_metering": "Net metering", "open_access": "Open access", "pm_surya_ghar": "PM Surya Ghar",
           "captive": "Captive (behind the meter, no export)", "utility": "Utility or ground-mount"}
DCR_SCHEMES = {"net_metering", "open_access", "pm_surya_ghar"}
CLAIM_STATUS = {"open": "Open", "with_maker": "With the maker", "replaced": "Replaced", "repaired": "Repaired", "rejected": "Rejected by the maker",
                "closed": "Closed"}
EXPIRING_DAYS = 90


def _clean(v: Any, n: int = 200) -> str:
    return " ".join(str(v or "").split())[:n]


def _project(s: Session, code: str) -> Any:
    p = s.execute(text("SELECT p.code, p.name, p.kind, p.stage, p.scheme, p.commissioned_on, p.capacity_kwp, p.city, pa.name AS customer "
                       "FROM projects p JOIN parties pa ON pa.id = p.party_id WHERE p.code = :c"), {"c": code}).first()
    if not p:
        raise ProcError("Project not found.", 404)
    return p


def _items(s: Session) -> dict[str, Any]:
    return {r.code: r for r in s.execute(text(
        "SELECT code, name, category, make, makes, watt_peak, almm_model, almm_manufacturer, dcr, warranty_product_years, "
        "warranty_performance_years FROM items"))}


def _add_years(d: dt.date, years: int) -> dt.date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 February
        return d.replace(year=d.year + years, day=28)


# ---- the project's scheme and commissioning ------------------------------------------------------------------------

def set_project(s: Session, code: str, body: dict[str, Any]) -> dict[str, Any]:
    p = _project(s, code)
    scheme = str(body.get("scheme", p.scheme))
    if scheme not in SCHEMES:
        raise ProcError("Choose the project's scheme.")
    comm = p.commissioned_on
    if "commissioned_on" in body:
        comm = _date(body["commissioned_on"], "Commissioned on") if body.get("commissioned_on") else None
    if scheme in DCR_SCHEMES and scheme != p.scheme:
        bad = _non_dcr_panels(s, code)
        if bad:
            raise ProcError(f"{len(bad)} panels at this project are not DCR ({', '.join(sorted(bad)[:3])}{'…' if len(bad) > 3 else ''}). "
                            "Under this scheme every panel must be DCR: return or replace them first.")
    s.execute(text("UPDATE projects SET scheme = :s, commissioned_on = :c WHERE code = :p"), {"s": scheme, "c": comm, "p": code})
    return {"scheme": scheme, "scheme_label": SCHEMES[scheme], "commissioned_on": comm.isoformat() if comm else None,
            "dcr_required": scheme in DCR_SCHEMES}


def _non_dcr_panels(s: Session, code: str) -> list[str]:
    items = _items(s)
    return [sn for sn, p in serial_places(s, code, include_installed=True).items()
            if p["item_code"] in items and items[p["item_code"]].category == "module" and not items[p["item_code"]].dcr]


def check_dcr(s: Session, project_code: str, lines: list[dict[str, Any]]) -> None:
    """Panels reaching a project under a DCR scheme must be DCR items. Called wherever panels arrive at a project."""
    scheme = s.execute(text("SELECT scheme FROM projects WHERE code = :c"), {"c": project_code}).scalar()
    if scheme not in DCR_SCHEMES:
        return
    items = _items(s)
    for x in lines:
        it = items.get(str(x.get("item_code") or ""))
        if it and it.category == "module" and not it.dcr:
            raise ProcError(f"{it.name} is not a DCR panel, and {project_code} is under {SCHEMES[scheme]}, which needs DCR panels "
                            "(modules from ALMM List-I made with cells from ALMM List-II). Mark the item DCR in the item master "
                            "only if the maker's DCR declaration covers it.")


# ---- serials: what each one is and where it came from -------------------------------------------------------------

def serial_facts(s: Session, serials: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """For each serial: the item, and the goods receipt that brought it in."""
    rows = s.execute(text(
        "SELECT DISTINCT ON (sn) sn, m.item_code, m.name, m.category, m.ref_number, m.ref_id, m.kind, "
        "coalesce(g.received_on, m.created_at::date) AS received_on, v.name AS vendor "
        "FROM stock_moves m CROSS JOIN LATERAL jsonb_array_elements_text(m.serials) sn "
        "LEFT JOIN goods_receipts g ON m.ref_type = 'goods_receipt' AND g.id = m.ref_id LEFT JOIN vendors v ON v.id = g.vendor_id "
        "WHERE m.qty > 0 AND (CAST(:sns AS text[]) IS NULL OR sn = ANY(CAST(:sns AS text[]))) "
        "ORDER BY sn, (m.kind = 'receipt') DESC, m.created_at"), {"sns": serials})
    return {r.sn: {"item_code": r.item_code, "name": r.name, "category": r.category,
                   "receipt": r.ref_number if r.kind == "receipt" else None, "receipt_id": str(r.ref_id) if r.kind == "receipt" else None,
                   "received_on": r.received_on.isoformat() if r.received_on else None, "vendor": r.vendor} for r in rows}


def _installed(s: Session, project: str | None = None) -> dict[str, dict[str, Any]]:
    """Serials used (installed) at a project: serial -> project, date, consumption number."""
    rows = s.execute(text(
        "SELECT DISTINCT ON (sn) sn, m.location, c.used_on, m.ref_number, m.kind, m.qty FROM stock_moves m "
        "CROSS JOIN LATERAL jsonb_array_elements_text(m.serials) sn LEFT JOIN site_consumptions c ON m.ref_type = 'consumption' AND c.id = m.ref_id "
        "ORDER BY sn, m.created_at DESC, (m.qty > 0) DESC"))
    return {r.sn: {"project": r.location, "installed_on": r.used_on.isoformat() if r.used_on else None, "ref": r.ref_number}
            for r in rows if r.kind == "consumed" and r.qty < 0 and (project is None or r.location == project)}


# ---- DCR declarations ---------------------------------------------------------------------------------------------

def _declared(s: Session) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for d in s.execute(text("SELECT * FROM dcr_declarations ORDER BY created_at")):
        for sn in d.serials:
            out[sn] = d
    return out


def record_declaration(s: Session, body: dict[str, Any], email: str) -> dict[str, Any]:
    cert = _clean(body.get("cert_no"), 80)
    if not cert:
        raise ProcError("Enter the DCR certificate or declaration number.")
    cert_date = _date(body["cert_date"], "Certificate date") if body.get("cert_date") else None
    serials = _serials(body.get("serials"))
    receipt_id = body.get("receipt_id") or None
    if receipt_id:
        r = s.execute(text("SELECT id, lines FROM goods_receipts WHERE id = CAST(:i AS uuid)"), {"i": str(receipt_id)}).first()
        if not r:
            raise ProcError("Goods receipt not found.", 404)
        if not serials:
            serials = [sn for x in r.lines if x.get("category") == "module" for sn in x.get("serials") or []]
    if not serials:
        raise ProcError("List the panel serial numbers the declaration covers, or choose the goods receipt they came on.")
    if len(serials) > 20000:
        raise ProcError("Up to 20,000 serials in one declaration.")
    if len(set(serials)) != len(serials):
        raise ProcError("A serial number is listed twice.")
    taken = _declared(s)
    clash = [sn for sn in serials if sn in taken]
    if clash:
        raise ProcError(f"Serial {clash[0]} is already covered by {taken[clash[0]].number} ({taken[clash[0]].cert_no}).")
    facts = serial_facts(s, serials)
    items = _items(s)
    codes = {facts[sn]["item_code"] for sn in serials if sn in facts}
    not_panels = [sn for sn in serials if sn in facts and (items.get(facts[sn]["item_code"]) is None or items[facts[sn]["item_code"]].category != "module")]
    if not_panels:
        raise ProcError(f"{not_panels[0]} is not a panel. A DCR declaration covers solar panels only.")
    item_code = body.get("item_code") or (next(iter(codes)) if len(codes) == 1 else None)
    number = next_number(s, "DCR")
    did: Any = s.execute(text(
        "INSERT INTO dcr_declarations (tenant_id, number, item_code, cert_no, cert_date, module_maker, cell_maker, invoice_no, receipt_id, serials, "
        "note, created_by) VALUES (current_setting('app.tenant_id')::uuid, :n, :ic, :c, :cd, :mm, :cm, :inv, CAST(:r AS uuid), CAST(:s AS jsonb), "
        ":nt, :e) RETURNING id"),
        {"n": number, "ic": item_code, "c": cert, "cd": cert_date, "mm": _clean(body.get("module_maker"), 120), "cm": _clean(body.get("cell_maker"), 120),
         "inv": _clean(body.get("invoice_no"), 60), "r": str(receipt_id) if receipt_id else None, "s": json.dumps(serials),
         "nt": _clean(body.get("note"), 500), "e": email}).scalar_one()
    unknown = [sn for sn in serials if sn not in facts]
    return {"id": str(did), "number": number, "serials": len(serials), "not_received_yet": len(unknown)}


def import_declarations(s: Session, data: bytes, filename: str, template_id: str | None, defaults: dict[str, Any], apply: bool,
                        email: str) -> dict[str, Any]:
    """A maker's serial-wise DCR list: one declaration per certificate number in the file (or the one given)."""
    got = formats.read_import(s, "dcr_serials", data, filename, template_id)
    if got.get("needs_format"):
        return got
    groups: dict[str, dict[str, Any]] = {}
    problems = []
    seen: set[str] = set()
    for r in got["rows"]:
        sn = r.get("serial", "").strip().upper()
        if not sn:
            problems.append({"row": r["_row"], "problem": "No serial number."})
            continue
        if sn in seen:
            problems.append({"row": r["_row"], "problem": f"{sn} is listed twice."})
            continue
        seen.add(sn)
        cert = r.get("cert_no") or str(defaults.get("cert_no") or "")
        if not cert:
            problems.append({"row": r["_row"], "problem": f"{sn}: no certificate number in the file; enter one for the whole file."})
            continue
        g = groups.setdefault(cert, {"cert_no": cert, "serials": [], "cell_maker": r.get("cell_maker") or defaults.get("cell_maker", ""),
                                     "module_maker": r.get("module_maker") or defaults.get("module_maker", ""),
                                     "invoice_no": r.get("invoice_no") or defaults.get("invoice_no", ""),
                                     "cert_date": _iso(r.get("cert_date")) or defaults.get("cert_date")})
        g["serials"].append(sn)
    taken = _declared(s)
    for sn in seen:
        if sn in taken:
            problems.append({"row": "", "problem": f"{sn} is already covered by {taken[sn].number}."})
    out = {"format": got["format"], "declarations": [{"cert_no": k, "serials": len(v["serials"])} for k, v in groups.items()],
           "serials": sum(len(v["serials"]) for v in groups.values()), "problems": problems[:200], "problem_count": len(problems), "applied": False}
    if apply:
        if problems:
            raise ProcError(f"{len(problems)} rows have problems; nothing was saved. Fix the file and upload it again.")
        out["created"] = [record_declaration(s, g, email)["number"] for g in groups.values()]
        out["applied"] = True
    return out


def _iso(v: Any) -> str | None:
    t = str(v or "").strip()[:10]
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(t, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def declarations(s: Session) -> list[dict[str, Any]]:
    names = _names(s)
    facts = serial_facts(s)
    return [{"id": str(d.id), "number": d.number, "cert_no": d.cert_no, "cert_date": d.cert_date.isoformat() if d.cert_date else None,
             "module_maker": d.module_maker, "cell_maker": d.cell_maker, "invoice_no": d.invoice_no, "item_code": d.item_code,
             "serials": len(d.serials), "received": sum(1 for sn in d.serials if sn in facts), "note": d.note,
             "created_by": names.get(d.created_by, d.created_by), "created_at": d.created_at.isoformat()}
            for d in s.execute(text("SELECT * FROM dcr_declarations ORDER BY created_at DESC"))]


def dcr_report(s: Session, code: str) -> dict[str, Any]:
    """Every panel serial at or installed at the project, with its DCR proof and where it sits."""
    p = _project(s, code)
    items = _items(s)
    places = serial_places(s, code, include_installed=True)
    facts = serial_facts(s, list(places))
    decl = _declared(s)
    tests = _tests(s, list(places))
    pos = _positions(s, code)
    inst = _installed(s, code)
    rows = []
    for sn in sorted(places):
        it = items.get(places[sn]["item_code"])
        if not it or it.category != "module":
            continue
        d = decl.get(sn)
        f = facts.get(sn, {})
        problems = []
        if not it.dcr:
            problems.append("Item not marked DCR")
        if not d:
            problems.append("No DCR declaration")
        if not it.almm_model:
            problems.append("No ALMM model on the item")
        rows.append({"project": p.code, "customer": p.customer, "consumer_no": p.city, "capacity_kwp": str(p.capacity_kwp),
                     "scheme": SCHEMES[p.scheme], "serial": sn, "item": it.name, "make": it.make or ", ".join(it.makes or []),
                     "almm_model": it.almm_model, "almm_manufacturer": it.almm_manufacturer, "rated_wp": it.watt_peak or None,
                     "measured_pmax": str(tests[sn]["pmax"]) if sn in tests else None, "dcr_cert_no": d.cert_no if d else None,
                     "cert_date": d.cert_date.isoformat() if d and d.cert_date else None, "cell_maker": d.cell_maker if d else None,
                     "invoice_no": d.invoice_no if d else None, "receipt": f.get("receipt"), "received_on": f.get("received_on"),
                     "inverter": pos.get(sn, {}).get("inverter"), "string": pos.get(sn, {}).get("label"),
                     "installed_on": inst.get(sn, {}).get("installed_on"), "installed": sn in inst, "problems": problems})
    ready = bool(rows) and not any(r["problems"] for r in rows)
    return {"project": p.code, "name": p.name, "customer": p.customer, "scheme": p.scheme, "scheme_label": SCHEMES[p.scheme],
            "dcr_required": p.scheme in DCR_SCHEMES, "rows": rows, "panels": len(rows),
            "with_problems": sum(1 for r in rows if r["problems"]), "ready": ready}


# ---- module flash-test data ---------------------------------------------------------------------------------------

def _tests(s: Session, serials: list[str] | None = None) -> dict[str, dict[str, Any]]:
    return {r.serial: {"pmax": r.pmax, "voc": r.voc, "isc": r.isc, "vmp": r.vmp, "imp": r.imp, "ff": r.ff, "source": r.source}
            for r in s.execute(text("SELECT * FROM module_tests WHERE (CAST(:s AS text[]) IS NULL OR serial = ANY(CAST(:s AS text[])))"),
                               {"s": serials})}


def _measure(v: str, what: str, lo: Decimal, hi: Decimal, required: bool) -> Decimal | None:
    t = str(v or "").replace(",", "").strip()
    if not t:
        if required:
            raise ProcError(f"no {what}")
        return None
    try:
        n = Decimal(t)
    except InvalidOperation:
        raise ProcError(f"{what} is not a number ({t})") from None
    if not n.is_finite() or not lo <= n <= hi:
        raise ProcError(f"{what} {t} is outside {lo}–{hi}")
    return n


def import_flash(s: Session, data: bytes, filename: str, template_id: str | None, apply: bool, email: str) -> dict[str, Any]:
    got = formats.read_import(s, "flash_list", data, filename, template_id)
    if got.get("needs_format"):
        return got
    facts = serial_facts(s)
    old = _tests(s)
    good, problems, seen = [], [], set()
    for r in got["rows"]:
        sn = r.get("serial", "").strip().upper()
        try:
            if not sn:
                raise ProcError("no serial number")
            if sn in seen:
                raise ProcError(f"{sn} is listed twice")
            seen.add(sn)
            pmax = _measure(r.get("pmax", ""), "Pmax", Decimal(1), Decimal(1500), True)
            rec = {"serial": sn, "pmax": pmax, "voc": _measure(r.get("voc", ""), "Voc", Decimal(0), Decimal(1500), False),
                   "isc": _measure(r.get("isc", ""), "Isc", Decimal(0), Decimal(100), False),
                   "vmp": _measure(r.get("vmp", ""), "Vmp", Decimal(0), Decimal(1500), False),
                   "imp": _measure(r.get("imp", ""), "Imp", Decimal(0), Decimal(100), False),
                   "ff": _measure(r.get("ff", ""), "Fill factor", Decimal(0), Decimal(100), False), "model": _clean(r.get("model"), 80)}
            good.append(rec)
        except ProcError as e:
            problems.append({"row": r["_row"], "problem": e.message})
    out = {"format": got["format"], "rows": len(good), "received": sum(1 for g in good if g["serial"] in facts),
           "not_received_yet": sum(1 for g in good if g["serial"] not in facts), "replacing": sum(1 for g in good if g["serial"] in old),
           "problems": problems[:200], "problem_count": len(problems), "applied": False}
    if apply:
        if problems:
            raise ProcError(f"{len(problems)} rows have problems; nothing was saved. Fix the file and upload it again.")
        if not good:
            raise ProcError("The file has no rows of results.")
        for g in good:
            s.execute(text(
                "INSERT INTO module_tests (tenant_id, serial, pmax, voc, isc, vmp, imp, ff, model, source, imported_by) VALUES "
                "(current_setting('app.tenant_id')::uuid, :serial, :pmax, :voc, :isc, :vmp, :imp, :ff, :model, :src, :e) "
                "ON CONFLICT (tenant_id, serial) DO UPDATE SET pmax = EXCLUDED.pmax, voc = EXCLUDED.voc, isc = EXCLUDED.isc, vmp = EXCLUDED.vmp, "
                "imp = EXCLUDED.imp, ff = EXCLUDED.ff, model = EXCLUDED.model, source = EXCLUDED.source, imported_by = EXCLUDED.imported_by, "
                "imported_at = now()"), {**g, "src": filename[:200], "e": email})
        out["applied"] = True
    return out


# ---- as-built -----------------------------------------------------------------------------------------------------

def _positions(s: Session, code: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for r in s.execute(text("SELECT m.serial, m.position, st.inverter, st.mppt, st.string_no FROM asbuilt_modules m "
                            "JOIN asbuilt_strings st ON st.id = m.string_id WHERE st.project_code = :p"), {"p": code}):
        out[r.serial] = {"inverter": r.inverter, "mppt": r.mppt, "string": r.string_no, "position": r.position,
                         "label": f"{r.inverter} MPPT {r.mppt} string {r.string_no}"}
    return out


def layout(s: Session, code: str) -> dict[str, Any]:
    p = _project(s, code)
    items = _items(s)
    strings = s.execute(text("SELECT * FROM asbuilt_strings WHERE project_code = :p ORDER BY inverter, mppt, string_no"), {"p": code}).all()
    placed = s.execute(text("SELECT m.* FROM asbuilt_modules m JOIN asbuilt_strings st ON st.id = m.string_id WHERE st.project_code = :p"),
                       {"p": code}).all()
    invs = {r.inverter: r for r in s.execute(text("SELECT * FROM asbuilt_inverters WHERE project_code = :p"), {"p": code})}
    serials = [m.serial for m in placed] + [i.serial for i in invs.values() if i.serial]
    facts = serial_facts(s, serials)
    tests = _tests(s, serials)
    decl = _declared(s)
    by_string: dict[Any, dict[int, Any]] = {}
    for pm_row in placed:
        by_string.setdefault(pm_row.string_id, {})[pm_row.position] = pm_row
    out_inv: dict[str, dict[str, Any]] = {}
    rated_total, measured_total = Decimal(0), Decimal(0)
    for st in strings:
        inv = out_inv.setdefault(st.inverter, {"inverter": st.inverter, "serial": invs[st.inverter].serial if st.inverter in invs else None,
                                               "item": None, "strings": []})
        if inv["serial"] and inv["serial"] in facts:
            inv["item"] = facts[inv["serial"]]["name"]
        mods, pm = [], []
        for pos in range(1, st.modules + 1):
            m = by_string.get(st.id, {}).get(pos)
            if m:
                f = facts.get(m.serial, {})
                it = items.get(f.get("item_code", ""))
                t = tests.get(m.serial)
                rated_total += Decimal(it.watt_peak or 0) if it else Decimal(0)
                if t:
                    pm.append(t["pmax"])
                    measured_total += t["pmax"]
                mods.append({"position": pos, "serial": m.serial, "item": f.get("name"), "rated_wp": it.watt_peak if it else None,
                             "pmax": str(t["pmax"]) if t else None, "dcr": m.serial in decl})
            else:
                mods.append({"position": pos, "serial": None})
        spread = None
        if len(pm) >= 2:
            spread = ((max(pm) - min(pm)) / max(pm) * 100).quantize(Decimal("0.01"))
        inv["strings"].append({"id": str(st.id), "mppt": st.mppt, "string_no": st.string_no, "modules": st.modules, "slots": mods,
                               "placed": sum(1 for x in mods if x["serial"]), "pmax_spread_pct": str(spread) if spread is not None else None,
                               "mismatch": spread is not None and spread > Decimal(2)})
    total = sum(st.modules for st in strings)
    done = len(placed)
    return {"project": p.code, "name": p.name, "customer": p.customer, "scheme": p.scheme, "scheme_label": SCHEMES[p.scheme],
            "dcr_required": p.scheme in DCR_SCHEMES, "commissioned_on": p.commissioned_on.isoformat() if p.commissioned_on else None,
            "capacity_kwp": str(p.capacity_kwp), "inverters": list(out_inv.values()), "positions": total, "placed": done,
            "inverters_placed": sum(1 for i in invs.values() if i.serial), "rated_kwp": str((rated_total / 1000).quantize(Decimal("0.001"))),
            "measured_kwp": str((measured_total / 1000).quantize(Decimal("0.001"))) if measured_total else None,
            "available": _available(s, code)}


def _available(s: Session, code: str) -> dict[str, list[str]]:
    """Serials at this site (or installed here) that are not yet placed: panels and inverters to choose from."""
    items = _items(s)
    placed = set(_positions(s, code)) | {r.serial for r in s.execute(text("SELECT serial FROM asbuilt_inverters WHERE serial IS NOT NULL"))}
    out: dict[str, list[str]] = {"module": [], "inverter": []}
    for sn, pl in sorted(serial_places(s, code, include_installed=True).items()):
        it = items.get(pl["item_code"])
        if it and it.category in out and sn not in placed:
            out[it.category].append(sn)
    return out


def generate(s: Session, code: str, body: dict[str, Any]) -> dict[str, Any]:
    """Lay out the plant: inverters × MPPTs × strings, modules per string. Only while nothing has been placed."""
    _project(s, code)
    def whole(k: str, lo: int, hi: int, what: str) -> int:
        try:
            n = int(str(body.get(k) or "").strip())
        except ValueError:
            raise ProcError(f"{what}: enter a whole number.") from None
        if not lo <= n <= hi:
            raise ProcError(f"{what}: {lo} to {hi}.")
        return n
    inv = whole("inverters", 1, 200, "Inverters")
    mppt = whole("mppts", 1, 24, "MPPTs per inverter")
    strs = whole("strings", 1, 12, "Strings per MPPT")
    mods = whole("modules", 1, 60, "Modules per string")
    if inv * mppt * strs > 5000:
        raise ProcError("That is more than 5,000 strings. Check the numbers.")
    if s.execute(text("SELECT 1 FROM asbuilt_modules m JOIN asbuilt_strings st ON st.id = m.string_id WHERE st.project_code = :p LIMIT 1"),
                 {"p": code}).first() or s.execute(text("SELECT 1 FROM asbuilt_inverters WHERE project_code = :p AND serial IS NOT NULL"), {"p": code}).first():
        raise ProcError("Serials are already placed, so the layout cannot be redrawn. Adjust single strings instead.", 409)
    s.execute(text("DELETE FROM asbuilt_strings WHERE project_code = :p"), {"p": code})
    s.execute(text("DELETE FROM asbuilt_inverters WHERE project_code = :p"), {"p": code})
    for i in range(1, inv + 1):
        label = f"INV-{i}"
        s.execute(text("INSERT INTO asbuilt_inverters (tenant_id, project_code, inverter) VALUES (current_setting('app.tenant_id')::uuid, :p, :i)"),
                  {"p": code, "i": label})
        for m in range(1, mppt + 1):
            for k in range(1, strs + 1):
                s.execute(text("INSERT INTO asbuilt_strings (tenant_id, project_code, inverter, mppt, string_no, modules) VALUES "
                               "(current_setting('app.tenant_id')::uuid, :p, :i, :m, :k, :n)"), {"p": code, "i": label, "m": m, "k": k, "n": mods})
    return layout(s, code)


def set_string(s: Session, code: str, sid: str, body: dict[str, Any]) -> dict[str, Any]:
    """Change one string's module count (strings differ on real roofs). Not below the positions already filled."""
    st = s.execute(text("SELECT * FROM asbuilt_strings WHERE id = CAST(:i AS uuid) AND project_code = :p"), {"i": sid, "p": code}).first()
    if not st:
        raise ProcError("String not found.", 404)
    try:
        n = int(str(body.get("modules")))
    except ValueError:
        raise ProcError("Modules: enter a whole number.") from None
    if not 1 <= n <= 60:
        raise ProcError("Modules per string: 1 to 60.")
    top = s.execute(text("SELECT max(position) FROM asbuilt_modules WHERE string_id = :i"), {"i": st.id}).scalar()
    if top and n < top:
        raise ProcError(f"Position {top} is filled, so the string cannot be shorter than {top}. Remove those serials first.")
    s.execute(text("UPDATE asbuilt_strings SET modules = :n WHERE id = :i"), {"n": n, "i": st.id})
    return layout(s, code)


def _install(s: Session, code: str, serials: list[str], task: str, email: str) -> str | None:
    """Serials still at site are recorded as used (installed) now; ones already recorded as used are left alone."""
    from . import stockctl
    here = serial_places(s, code)
    todo = [sn for sn in serials if sn in here]
    if not todo:
        return None
    by_item: dict[str, list[str]] = {}
    for sn in todo:
        by_item.setdefault(here[sn]["item_code"], []).append(sn)
    r = stockctl.record_consumption(s, code, {"task": task[:200], "lines": [{"item_code": ic, "qty": str(len(v)), "serials": v}
                                                                            for ic, v in by_item.items()]}, email)
    return str(r["number"])


def place_modules(s: Session, code: str, body: dict[str, Any], email: str) -> dict[str, Any]:
    """Put panels into a string, in order from the first free position (or a given one). Scanned or typed."""
    from .stores import lock_stock
    lock_stock(s)
    st = s.execute(text("SELECT * FROM asbuilt_strings WHERE id = CAST(:i AS uuid) AND project_code = :p"),
                   {"i": str(body.get("string_id") or ""), "p": code}).first()
    if not st:
        raise ProcError("Choose a string.", 404)
    serials = [x.upper() for x in _serials(body.get("serials"))]
    if not serials:
        raise ProcError("Scan or type at least one panel serial number.")
    if len(set(serials)) != len(serials):
        raise ProcError("A serial number is entered twice.")
    filled = {r.position for r in s.execute(text("SELECT position FROM asbuilt_modules WHERE string_id = :i"), {"i": st.id})}
    start = body.get("position")
    if start:
        try:
            start = int(start)
        except ValueError:
            raise ProcError("Position: enter a whole number.") from None
        want = list(range(start, start + len(serials)))
        busy = [p for p in want if p in filled]
        if busy:
            raise ProcError(f"Position {busy[0]} already has a panel.")
    else:
        want = [p for p in range(1, st.modules + 1) if p not in filled][:len(serials)]
    if len(want) < len(serials) or (want and want[-1] > st.modules):
        raise ProcError(f"This string has {st.modules} positions and {len(filled)} are filled: there is room for {st.modules - len(filled)} more.")
    _check_serials(s, code, serials, "module")
    for sn, pos in zip(serials, want):
        s.execute(text("INSERT INTO asbuilt_modules (tenant_id, string_id, position, serial, placed_by) VALUES "
                       "(current_setting('app.tenant_id')::uuid, :i, :p, :s, :e)"), {"i": st.id, "p": pos, "s": sn, "e": email})
    con = _install(s, code, serials, f"As-built: {st.inverter} MPPT {st.mppt} string {st.string_no}", email)
    return {"placed": len(serials), "positions": want, "used": con}


def _check_serials(s: Session, code: str, serials: list[str], category: str) -> None:
    items = _items(s)
    places = serial_places(s, include_installed=True)
    taken = {r.serial: r for r in s.execute(text(
        "SELECT m.serial, st.project_code, st.inverter, st.mppt, st.string_no, m.position FROM asbuilt_modules m "
        "JOIN asbuilt_strings st ON st.id = m.string_id WHERE m.serial = ANY(:s)"), {"s": serials})}
    inv_taken = {r.serial: r for r in s.execute(text("SELECT serial, project_code, inverter FROM asbuilt_inverters WHERE serial = ANY(:s)"), {"s": serials})}
    kind = "panel" if category == "module" else "inverter"
    for sn in serials:
        pl = places.get(sn)
        if not pl:
            raise ProcError(f"{sn} is not a serial number EnerVelo knows. Check it, or receive it on a goods receipt first.")
        if pl["location"] != code:
            where = "the store" if pl["location"] == STORE else pl["location"]
            raise ProcError(f"{sn} is at {where}, not at {code}. Issue or transfer it to this site first.")
        it = items.get(pl["item_code"])
        if not it or it.category != category:
            raise ProcError(f"{sn} is a {it.name if it else 'different item'}, not a {kind}.")
        if sn in taken:
            t = taken[sn]
            raise ProcError(f"{sn} is already placed at {t.project_code} {t.inverter} MPPT {t.mppt} string {t.string_no} position {t.position}.")
        if sn in inv_taken:
            raise ProcError(f"{sn} is already placed as {inv_taken[sn].inverter} at {inv_taken[sn].project_code}.")
    check_dcr(s, code, [{"item_code": places[sn]["item_code"]} for sn in serials])


def remove_module(s: Session, code: str, sid: str, position: int) -> dict[str, Any]:
    """Correct a wrong placement. The panel stays recorded as installed at the site."""
    r = s.execute(text("DELETE FROM asbuilt_modules m USING asbuilt_strings st WHERE st.id = m.string_id AND st.project_code = :p "
                       "AND m.string_id = CAST(:i AS uuid) AND m.position = :pos RETURNING m.serial"), {"p": code, "i": sid, "pos": position}).first()
    if not r:
        raise ProcError("Nothing is placed there.", 404)
    return {"removed": r.serial}


def place_inverter(s: Session, code: str, body: dict[str, Any], email: str) -> dict[str, Any]:
    from .stores import lock_stock
    lock_stock(s)
    label = str(body.get("inverter") or "")
    row = s.execute(text("SELECT * FROM asbuilt_inverters WHERE project_code = :p AND inverter = :i"), {"p": code, "i": label}).first()
    if not row:
        raise ProcError("Choose an inverter in the layout.", 404)
    sns = [x.upper() for x in _serials(body.get("serial"))]
    if len(sns) != 1:
        raise ProcError("Scan or type one inverter serial number.")
    if row.serial:
        raise ProcError(f"{label} already has serial {row.serial}. Raise a warranty claim to replace it.", 409)
    _check_serials(s, code, sns, "inverter")
    s.execute(text("UPDATE asbuilt_inverters SET serial = :s, placed_by = :e, placed_at = now() WHERE project_code = :p AND inverter = :i"),
              {"s": sns[0], "e": email, "p": code, "i": label})
    con = _install(s, code, sns, f"As-built: inverter {label}", email)
    return {"inverter": label, "serial": sns[0], "used": con}


def asbuilt_rows(s: Session, code: str) -> list[dict[str, Any]]:
    lay = layout(s, code)
    serials = [m["serial"] for inv in lay["inverters"] for st in inv["strings"] for m in st["slots"] if m["serial"]]
    tests = _tests(s, serials)
    decl = _declared(s)
    items = _items(s)
    facts = serial_facts(s, serials)
    rows = []
    for inv in lay["inverters"]:
        for st in inv["strings"]:
            for m in st["slots"]:
                sn = m["serial"]
                it = items.get(facts.get(sn, {}).get("item_code", "")) if sn else None
                t = tests.get(sn) if sn else None
                rows.append({"project": code, "inverter": inv["inverter"], "inverter_serial": inv["serial"], "mppt": st["mppt"],
                             "string": st["string_no"], "position": m["position"], "serial": sn, "item": it.name if it else None,
                             "make": it.make if it else None, "rated_wp": it.watt_peak if it else None,
                             "measured_pmax": str(t["pmax"]) if t else None, "voc": str(t["voc"]) if t and t["voc"] is not None else None,
                             "isc": str(t["isc"]) if t and t["isc"] is not None else None,
                             "dcr_cert_no": decl[sn].cert_no if sn and sn in decl else None})
    return rows


# ---- warranty -----------------------------------------------------------------------------------------------------

def register(s: Session, project: str | None = None, status: str | None = None) -> dict[str, Any]:
    items = _items(s)
    inst = _installed(s, project)
    facts = serial_facts(s, list(inst))
    projects = {r.code: r for r in s.execute(text("SELECT p.code, p.name, p.commissioned_on, pa.name AS customer FROM projects p "
                                                  "JOIN parties pa ON pa.id = p.party_id"))}
    replaced = {r.serial for r in s.execute(text("SELECT serial FROM warranty_claims WHERE status = 'replaced'"))}
    inst = {k: v for k, v in inst.items() if k not in replaced}
    claims: dict[str, int] = {}
    for r in s.execute(text("SELECT serial, count(*) AS n FROM warranty_claims WHERE status IN ('open', 'with_maker') GROUP BY serial")):
        claims[r.serial] = r.n
    today = _today()
    rows = []
    for sn, i in sorted(inst.items()):
        f = facts.get(sn, {})
        it = items.get(f.get("item_code", ""))
        if not it or (not it.warranty_product_years and not it.warranty_performance_years and it.category not in ("module", "inverter")):
            continue
        pr = projects.get(i["project"])
        start = pr.commissioned_on if pr and pr.commissioned_on else (dt.date.fromisoformat(i["installed_on"]) if i["installed_on"] else None)
        pu = _add_years(start, it.warranty_product_years) if start and it.warranty_product_years else None
        fu = _add_years(start, it.warranty_performance_years) if start and it.warranty_performance_years else None
        last = max([d for d in (pu, fu) if d], default=None)
        st = ("no_terms" if not last else "expired" if last < today else
              "expiring" if pu and today <= pu <= today + dt.timedelta(days=EXPIRING_DAYS) else "active")
        if status and st != status:
            continue
        rows.append({"project": i["project"], "project_name": pr.name if pr else "", "customer": pr.customer if pr else "", "serial": sn,
                     "item": it.name, "category": it.category, "make": it.make, "installed_on": i["installed_on"],
                     "commissioned_on": pr.commissioned_on.isoformat() if pr and pr.commissioned_on else None,
                     "starts_from": "commissioning" if pr and pr.commissioned_on else "installation",
                     "product_until": pu.isoformat() if pu else None, "performance_until": fu.isoformat() if fu else None,
                     "status": st, "status_label": {"active": "Under warranty", "expiring": f"Product warranty ends within {EXPIRING_DAYS} days",
                                                    "expired": "Out of warranty", "no_terms": "No warranty terms on the item"}[st],
                     "open_claims": claims.get(sn, 0)})
    return {"rows": rows, "counts": {k: sum(1 for r in rows if r["status"] == k) for k in ("active", "expiring", "expired", "no_terms")}}


def serial_card(s: Session, serial: str) -> dict[str, Any]:
    sn = serial.strip().upper()
    facts = serial_facts(s, [sn]).get(sn)
    if not facts:
        raise ProcError(f"{sn} is not a serial number EnerVelo knows.", 404)
    place = serial_places(s, include_installed=True).get(sn)
    items = _items(s)
    it = items.get(facts["item_code"])
    inst = _installed(s).get(sn)
    swapped = s.execute(text("SELECT number FROM warranty_claims WHERE serial = :s AND status = 'replaced'"), {"s": sn}).scalar()
    project = inst["project"] if inst else (place["location"] if place and place["location"] != STORE else None)
    pos = _positions(s, project).get(sn) if project else None
    inv = s.execute(text("SELECT project_code, inverter FROM asbuilt_inverters WHERE serial = :s"), {"s": sn}).first()
    t = _tests(s, [sn]).get(sn)
    d = _declared(s).get(sn)
    w = next((r for r in register(s, project)["rows"] if r["serial"] == sn), None) if inst else None
    return {"serial": sn, "item": facts["name"], "item_code": facts["item_code"], "category": it.category if it else None,
            "make": it.make if it else None, "receipt": facts["receipt"], "receipt_id": facts["receipt_id"], "received_on": facts["received_on"],
            "vendor": facts["vendor"], "replaced_by_claim": swapped,
            "now_at": "replaced" if swapped else "installed" if inst else ("gone" if not place else ("store" if place["location"] == STORE else place["location"])),
            "project": project, "installed_on": inst["installed_on"] if inst else None,
            "position": pos["label"] + f" position {pos['position']}" if pos else (f"{inv.inverter}" if inv else None),
            "flash": {k: (str(v) if isinstance(v, Decimal) else v) for k, v in t.items()} if t else None,
            "dcr": {"number": d.number, "cert_no": d.cert_no, "cell_maker": d.cell_maker} if d else None,
            "warranty": w, "claims": claims(s, serial=sn)}


def claims(s: Session, serial: str | None = None, open_only: bool = False) -> list[dict[str, Any]]:
    names = _names(s)
    return [{"id": str(r.id), "number": r.number, "serial": r.serial, "project": r.project_code, "raised_on": r.raised_on.isoformat(),
             "fault": r.fault, "status": r.status, "status_label": CLAIM_STATUS[r.status], "maker_ref": r.maker_ref, "replacement": r.replacement,
             "history": r.history, "created_by": names.get(r.created_by, r.created_by)}
            for r in s.execute(text("SELECT * FROM warranty_claims WHERE (CAST(:s AS text) IS NULL OR serial = :s) "
                                    "AND (NOT :o OR status IN ('open', 'with_maker')) ORDER BY raised_on DESC, number DESC"),
                               {"s": serial, "o": open_only})]


def raise_claim(s: Session, body: dict[str, Any], email: str) -> dict[str, Any]:
    sn = _clean(body.get("serial"), 80).upper()
    inst = _installed(s).get(sn)
    if not inst:
        raise ProcError(f"{sn or 'That serial'} is not recorded as installed at a project. Claims are raised on installed units.")
    fault = _clean(body.get("fault"), 1000)
    if len(fault) < 5:
        raise ProcError("Describe the fault.")
    if s.execute(text("SELECT 1 FROM warranty_claims WHERE serial = :s AND status IN ('open', 'with_maker')"), {"s": sn}).first():
        raise ProcError(f"{sn} already has an open claim.", 409)
    on = _date(body.get("raised_on") or _today().isoformat(), "Raised on")
    number = next_number(s, "WCL")
    cid: Any = s.execute(text(
        "INSERT INTO warranty_claims (tenant_id, number, serial, project_code, raised_on, fault, status, maker_ref, history, created_by) VALUES "
        "(current_setting('app.tenant_id')::uuid, :n, :s, :p, :on, :f, 'open', :mr, CAST(:h AS jsonb), :e) RETURNING id"),
        {"n": number, "s": sn, "p": inst["project"], "on": on, "f": fault, "mr": _clean(body.get("maker_ref"), 80),
         "h": json.dumps([{"status": "open", "note": fault, "by": email, "at": dt.datetime.now(dt.timezone.utc).isoformat()}]), "e": email}).scalar_one()
    return {"id": str(cid), "number": number}


def update_claim(s: Session, cid: str, body: dict[str, Any], email: str) -> dict[str, Any]:
    from .stores import lock_stock
    lock_stock(s)
    c = s.execute(text("SELECT * FROM warranty_claims WHERE id = CAST(:i AS uuid)"), {"i": cid}).first()
    if not c:
        raise ProcError("Claim not found.", 404)
    if c.status in ("replaced", "repaired", "rejected", "closed"):
        raise ProcError("This claim is finished.", 409)
    status = str(body.get("status") or "")
    if status not in CLAIM_STATUS or status == "open":
        raise ProcError("Choose what happened.")
    note = _clean(body.get("note"), 1000)
    if status in ("rejected", "closed") and not note:
        raise ProcError("Say why.")
    replacement = None
    if status == "replaced":
        reps = [x.upper() for x in _serials(body.get("replacement"))]
        if len(reps) != 1:
            raise ProcError("Scan or type the replacement's serial number.")
        replacement = reps[0]
        _swap(s, c, replacement, email)
    hist = list(c.history) + [{"status": status, "note": note, "replacement": replacement, "by": email,
                               "at": dt.datetime.now(dt.timezone.utc).isoformat()}]
    s.execute(text("UPDATE warranty_claims SET status = :st, maker_ref = coalesce(nullif(:mr, ''), maker_ref), replacement = :r, "
                   "history = CAST(:h AS jsonb) WHERE id = :i"),
              {"st": status, "mr": _clean(body.get("maker_ref"), 80), "r": replacement, "h": json.dumps(hist), "i": c.id})
    return {"number": c.number, "status": status, "replacement": replacement}


def _swap(s: Session, c: Any, new: str, email: str) -> None:
    """The replacement must be at the claim's site and the same kind of item; it is installed and takes the failed unit's
    place in the as-built."""
    items = _items(s)
    old_item = items.get(serial_facts(s, [c.serial]).get(c.serial, {}).get("item_code", ""))
    pl = serial_places(s, c.project_code).get(new)
    if not pl and new in _installed(s):
        raise ProcError(f"{new} is already installed. The replacement must be a unit still at the site.")
    if not pl:
        raise ProcError(f"{new} is not at {c.project_code}. Issue or transfer the replacement to the site first.")
    it = items.get(pl["item_code"])
    if not it or not old_item or it.category != old_item.category:
        raise ProcError(f"{new} is not the same kind of item as {c.serial}.")
    check_dcr(s, c.project_code, [{"item_code": pl["item_code"]}])
    pos = s.execute(text("SELECT m.string_id, m.position FROM asbuilt_modules m JOIN asbuilt_strings st ON st.id = m.string_id "
                         "WHERE m.serial = :s AND st.project_code = :p"), {"s": c.serial, "p": c.project_code}).first()
    _install(s, c.project_code, [new], f"Warranty replacement for {c.serial} ({c.number})", email)
    if pos:
        s.execute(text("UPDATE asbuilt_modules SET serial = :n, placed_by = :e, placed_at = now() WHERE string_id = :i AND position = :p"),
                  {"n": new, "e": email, "i": pos.string_id, "p": pos.position})
    s.execute(text("UPDATE asbuilt_inverters SET serial = :n, placed_by = :e, placed_at = now() WHERE project_code = :p AND serial = :o"),
              {"n": new, "e": email, "p": c.project_code, "o": c.serial})


def project_summary(s: Session, code: str) -> dict[str, Any]:
    p = _project(s, code)
    rep = dcr_report(s, code)
    lay = layout(s, code)
    return {"project": p.code, "name": p.name, "kind": p.kind, "customer": p.customer, "scheme": p.scheme, "scheme_label": SCHEMES[p.scheme],
            "schemes": SCHEMES, "dcr_required": p.scheme in DCR_SCHEMES, "commissioned_on": p.commissioned_on.isoformat() if p.commissioned_on else None,
            "panels": rep["panels"], "panels_with_problems": rep["with_problems"], "dcr_ready": rep["ready"],
            "positions": lay["positions"], "placed": lay["placed"]}
