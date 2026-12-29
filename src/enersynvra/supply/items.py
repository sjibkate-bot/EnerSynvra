"""Item master: categories for solar, water treatment and control panels, and items the company maintains itself.

- Categories: a standard set here, plus the company's own. Designs rely on the solar ones (modules, inverters), so the
  standard keys never change.
- Each item: code, name, description and specification; category; how it is accounted for (stocked items go through
  the store, consumables and services are charged to the project on receipt); HSN or SAC code and GST rate; stock
  unit and purchase unit; serial tracking; reorder level; lead time; approved makes; standard (budget) cost.
- Items are retired, never deleted. Every change is logged with who, when and each field from and to.
- Last purchase rates come from approved purchase orders.
"""

from __future__ import annotations

import io
import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from .procurement import ProcError

# key: (label, industry, default type, serial numbers by default)
STANDARD: dict[str, tuple[str, str, str, bool]] = {
    "module": ("Modules", "solar", "stock", False),
    "inverter": ("Inverters", "solar", "stock", True),
    "structure": ("Mounting structures", "solar", "stock", False),
    "cable": ("Cables", "common", "stock", False),
    "bos": ("Balance of system", "solar", "stock", False),
    "battery": ("Batteries", "solar", "stock", True),
    "pump": ("Pumps", "water", "stock", True),
    "blower": ("Blowers", "water", "stock", True),
    "membrane": ("Membranes", "water", "stock", True),
    "tank": ("Tanks and vessels", "water", "stock", False),
    "filter_media": ("Filter media", "water", "stock", False),
    "dosing": ("Dosing systems", "water", "stock", True),
    "chemical": ("Treatment chemicals", "water", "consumable", False),
    "piping": ("Pipes, valves and fittings", "water", "stock", False),
    "instrument": ("Instruments and meters", "common", "stock", True),
    "enclosure": ("Panel enclosures", "panels", "stock", False),
    "switchgear": ("Breakers and switchgear", "panels", "stock", False),
    "control": ("Contactors, relays and controls", "panels", "stock", False),
    "plc_drive": ("PLCs and drives", "panels", "stock", True),
    "consumable": ("Site consumables", "common", "consumable", False),
    "service": ("Services and installation", "common", "service", False),
}
INDUSTRIES = {"solar": "Solar", "water": "Water treatment", "panels": "Control panels", "common": "Common"}
TYPES = {"stock": "Stocked", "consumable": "Consumable", "service": "Service"}
TYPE_HELP = {"stock": "Goes through the store; issued to projects at average cost.",
             "consumable": "Charged to the project when received; never held in stock.",
             "service": "Work, not goods: charged to the project when the work is confirmed."}
CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9\-_/.]{1,29}$")
HSN_RE = re.compile(r"^[0-9]{4}([0-9]{2}){0,2}$")
GST_RATES = (Decimal(0), Decimal("0.25"), Decimal(3), Decimal(5), Decimal(12), Decimal(18), Decimal(28), Decimal(40))
FIELDS = ("name", "description", "spec", "category", "item_type", "unit", "purchase_unit", "purchase_factor", "hsn", "gst_rate",
          "unit_cost", "serial_tracked", "reorder_level", "lead_time_days", "makes", "make", "watt_peak", "ac_kw", "area_m2",
          "almm_model", "almm_manufacturer", "dcr", "warranty_product_years", "warranty_performance_years")


def categories(s: Session) -> dict[str, dict[str, Any]]:
    out = {k: {"key": k, "label": v[0], "industry": v[1], "default_type": v[2], "serial_default": v[3], "standard": True}
           for k, v in STANDARD.items()}
    for r in s.execute(text("SELECT * FROM item_categories ORDER BY label")):
        out[r.key] = {"key": r.key, "label": r.label, "industry": r.industry, "default_type": r.default_type,
                      "serial_default": r.serial_default, "standard": False}
    return out


def labels(s: Session) -> dict[str, str]:
    return {k: v["label"] for k, v in categories(s).items()}


def add_category(s: Session, body: dict[str, Any], email: str) -> dict[str, Any]:
    label = " ".join(str(body.get("label") or "").split())[:60]
    if len(label) < 3:
        raise ProcError("Name the category, for example UV systems.")
    key = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")[:30]
    if not key or not key[0].isalpha():
        key = "c_" + key
    if key in categories(s) or label.lower() in {v["label"].lower() for v in categories(s).values()}:
        raise ProcError(f"There is already a category called {label}.", 409)
    industry = body.get("industry") or "common"
    if industry not in INDUSTRIES:
        raise ProcError("Choose solar, water treatment, control panels or common.")
    typ = body.get("default_type") or "stock"
    if typ not in TYPES:
        raise ProcError("Choose stocked, consumable or service.")
    s.execute(text("INSERT INTO item_categories (tenant_id, key, label, industry, default_type, serial_default, created_by) VALUES "
                   "(current_setting('app.tenant_id')::uuid, :k, :l, :i, :t, :sd, :e)"),
              {"k": key, "l": label, "i": industry, "t": typ, "sd": bool(body.get("serial_default")), "e": email})
    return categories(s)[key]


def _dec(v: Any, what: str, *, places: int = 3, allow_zero: bool = True) -> Decimal:
    try:
        n = Decimal(str(v if v not in (None, "") else 0).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        raise ProcError(f"{what}: enter a number.") from None
    if not n.is_finite() or n < 0 or (n == 0 and not allow_zero):
        raise ProcError(f"{what}: enter a number {'above' if not allow_zero else 'of'} zero{' or more' if allow_zero else ''}.")
    return n.quantize(Decimal(1).scaleb(-places))


def _clean(s: Session, body: dict[str, Any], old: Any | None) -> dict[str, Any]:
    cats = categories(s)
    name = " ".join(str(body.get("name", old.name if old else "")).split())[:120]
    if len(name) < 3:
        raise ProcError("Name the item.")
    cat = str(body.get("category", old.category if old else ""))
    if cat not in cats:
        raise ProcError("Choose a category from the list, or add one.")
    typ = str(body.get("item_type") or (old.item_type if old else cats[cat]["default_type"]))
    if typ not in TYPES:
        raise ProcError("Choose stocked, consumable or service.")
    unit = " ".join(str(body.get("unit", old.unit if old else "")).split())[:20]
    if not unit:
        raise ProcError("Enter the unit the item is counted in, for example nos, m or kg.")
    hsn = re.sub(r"\s", "", str(body.get("hsn", old.hsn if old else "")))
    if hsn and not HSN_RE.match(hsn):
        raise ProcError("The HSN or SAC code should be 4, 6 or 8 digits.")
    gst = _dec(body.get("gst_rate", old.gst_rate if old else 18), "GST rate", places=2)
    if gst not in GST_RATES:
        raise ProcError("Choose a GST rate: 0, 0.25, 3, 5, 12, 18, 28 or 40%.")
    pu = " ".join(str(body.get("purchase_unit", old.purchase_unit if old else "")).split())[:20]
    factor = _dec(body.get("purchase_factor", old.purchase_factor if old else 1), "Purchase unit size", allow_zero=False)
    if pu and pu.lower() == unit.lower() and factor != 1:
        raise ProcError("When the purchase unit is the same as the stock unit, its size is 1.")
    lead = body.get("lead_time_days", old.lead_time_days if old else 0)
    try:
        lead = int(lead or 0)
    except (TypeError, ValueError):
        raise ProcError("Lead time: enter whole days.") from None
    if not 0 <= lead <= 365:
        raise ProcError("Lead time: 0 to 365 days.")
    makes_raw = body.get("makes", old.makes if old else [])
    if isinstance(makes_raw, str):
        makes_raw = makes_raw.split(",")
    makes: list[str] = []
    for m in makes_raw or []:
        m = " ".join(str(m).split())[:60]
        if m and m.lower() not in {x.lower() for x in makes}:
            makes.append(m)
    serial = body.get("serial_tracked")
    serial = bool(serial) if serial is not None else (old.serial_tracked if old else cats[cat]["serial_default"])
    if typ != "stock":
        serial = False
    return {"name": name, "description": " ".join(str(body.get("description", old.description if old else "")).split())[:300],
            "spec": str(body.get("spec", old.spec if old else "")).strip()[:2000], "category": cat, "item_type": typ, "unit": unit,
            "purchase_unit": pu, "purchase_factor": factor, "hsn": hsn, "gst_rate": gst,
            "unit_cost": _dec(body.get("unit_cost", old.unit_cost if old else 0), "Standard cost", places=2),
            "serial_tracked": serial, "reorder_level": _dec(body.get("reorder_level", old.reorder_level if old else 0), "Reorder level")
            if typ == "stock" else Decimal(0),
            "lead_time_days": lead, "makes": makes, "make": " ".join(str(body.get("make", old.make if old else "")).split())[:80],
            "watt_peak": int(_dec(body.get("watt_peak", old.watt_peak if old else 0), "Watt peak", places=0)) if cat == "module" else 0,
            "ac_kw": _dec(body.get("ac_kw", old.ac_kw if old else 0), "AC kW", places=2) if cat == "inverter" else Decimal(0),
            "area_m2": _dec(body.get("area_m2", old.area_m2 if old else 0), "Area", places=3) if cat == "module" else Decimal(0),
            **_solar(body, old, cat)}


def _years(v: Any, what: str) -> int:
    try:
        n = int(Decimal(str(v or 0)))
    except Exception:
        raise ProcError(f"{what}: enter whole years.") from None
    if not 0 <= n <= 50:
        raise ProcError(f"{what}: 0 to 50 years.")
    return n


def _solar(body: dict[str, Any], old: Any | None, cat: str) -> dict[str, Any]:
    """ALMM listing and DCR for panels; warranty years for anything that carries a maker's warranty."""
    def g(k: str, d: Any) -> Any:
        return body.get(k, getattr(old, k) if old else d)
    module = cat == "module"
    return {"almm_model": " ".join(str(g("almm_model", "")).split())[:80] if module else "",
            "almm_manufacturer": " ".join(str(g("almm_manufacturer", "")).split())[:120] if module else "",
            "dcr": bool(g("dcr", False)) if module else False,
            "warranty_product_years": _years(g("warranty_product_years", 0), "Product warranty"),
            "warranty_performance_years": _years(g("warranty_performance_years", 0), "Performance warranty") if module else 0}


def _log(s: Session, code: str, action: str, changes: dict[str, Any], email: str) -> None:
    s.execute(text("INSERT INTO item_changes (tenant_id, item_code, action, changes, changed_by) VALUES "
                   "(current_setting('app.tenant_id')::uuid, :c, :a, CAST(:ch AS jsonb), :e)"),
              {"c": code, "a": action, "ch": json.dumps(changes, default=str), "e": email})


def _fmt(v: Any) -> Any:
    if isinstance(v, Decimal):
        return f"{v.normalize():f}"
    return v


def create(s: Session, body: dict[str, Any], email: str, action: str = "created") -> dict[str, Any]:
    code = re.sub(r"\s", "", str(body.get("code") or "")).upper()
    if not CODE_RE.match(code):
        raise ProcError("The item code should be 2 to 30 letters, digits or - _ / . (for example PMP-CF-5).")
    if s.execute(text("SELECT 1 FROM items WHERE code = :c"), {"c": code}).first():
        raise ProcError(f"Item code {code} is already used.", 409)
    v = _clean(s, body, None)
    s.execute(text(
        "INSERT INTO items (tenant_id, code, name, description, spec, category, item_type, unit, purchase_unit, purchase_factor, hsn, "
        "gst_rate, unit_cost, serial_tracked, reorder_level, lead_time_days, makes, make, watt_peak, ac_kw, area_m2, almm_model, "
        "almm_manufacturer, dcr, warranty_product_years, warranty_performance_years, updated_by) VALUES "
        "(current_setting('app.tenant_id')::uuid, :code, :name, :description, :spec, :category, :item_type, :unit, :purchase_unit, "
        ":purchase_factor, :hsn, :gst_rate, :unit_cost, :serial_tracked, :reorder_level, :lead_time_days, CAST(:makes AS jsonb), :make, "
        ":watt_peak, :ac_kw, :area_m2, :almm_model, :almm_manufacturer, :dcr, :warranty_product_years, :warranty_performance_years, :by)"), {**v, "code": code, "makes": json.dumps(v["makes"]), "by": email})
    _log(s, code, action, {k: [None, _fmt(val)] for k, val in v.items() if val not in ("", [], 0, Decimal(0), False)}, email)
    return item(s, code)


def update(s: Session, code: str, body: dict[str, Any], email: str) -> dict[str, Any]:
    old = s.execute(text("SELECT * FROM items WHERE code = :c"), {"c": code}).first()
    if not old:
        raise ProcError("Item not found.", 404)
    v = _clean(s, body, old)
    if v["category"] != old.category and _used(s, code):
        raise ProcError("This item is already on materials lists or orders, so its category cannot change. Retire it and add a new item.")
    changes = {k: [_fmt(getattr(old, k)), _fmt(val)] for k, val in v.items() if _fmt(getattr(old, k)) != _fmt(val)}
    if not changes:
        return item(s, code)
    s.execute(text(
        "UPDATE items SET name = :name, description = :description, spec = :spec, category = :category, item_type = :item_type, "
        "unit = :unit, purchase_unit = :purchase_unit, purchase_factor = :purchase_factor, hsn = :hsn, gst_rate = :gst_rate, "
        "unit_cost = :unit_cost, serial_tracked = :serial_tracked, reorder_level = :reorder_level, lead_time_days = :lead_time_days, "
        "makes = CAST(:makes AS jsonb), make = :make, watt_peak = :watt_peak, ac_kw = :ac_kw, area_m2 = :area_m2, "
        "almm_model = :almm_model, almm_manufacturer = :almm_manufacturer, dcr = :dcr, warranty_product_years = :warranty_product_years, "
        "warranty_performance_years = :warranty_performance_years, updated_at = now(), "
        "updated_by = :by WHERE code = :code"), {**v, "code": code, "makes": json.dumps(v["makes"]), "by": email})
    _log(s, code, "changed", changes, email)
    return item(s, code)


def set_active(s: Session, code: str, active: bool, email: str) -> dict[str, Any]:
    old = s.execute(text("SELECT active FROM items WHERE code = :c"), {"c": code}).first()
    if not old:
        raise ProcError("Item not found.", 404)
    if old.active == active:
        return item(s, code)
    s.execute(text("UPDATE items SET active = :a, updated_at = now(), updated_by = :e WHERE code = :c"), {"a": active, "e": email, "c": code})
    _log(s, code, "restored" if active else "retired", {}, email)
    return item(s, code)


def _used(s: Session, code: str) -> bool:
    return bool(s.execute(text("SELECT 1 FROM project_materials WHERE item_code = :c LIMIT 1"), {"c": code}).first())


def _last_rates(s: Session, codes: list[str] | None = None) -> dict[str, list[dict[str, Any]]]:
    rows = s.execute(text(
        "SELECT l->>'item_code' AS code, (l->>'rate')::numeric AS rate, o.number, o.approved_at, v.name AS vendor "
        "FROM purchase_orders o JOIN vendors v ON v.id = o.vendor_id, jsonb_array_elements(o.lines) l "
        "WHERE o.status = 'approved' AND (CAST(:codes AS text[]) IS NULL OR l->>'item_code' = ANY(CAST(:codes AS text[]))) "
        "ORDER BY o.approved_at DESC"), {"codes": codes})
    out: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        lst = out.setdefault(r.code, [])
        if len(lst) < 3:
            lst.append({"rate": f"{r.rate:.2f}", "order": r.number, "vendor": r.vendor,
                        "on": r.approved_at.date().isoformat() if r.approved_at else None})
    return out


def _row(r: Any, cats: dict[str, dict[str, Any]], rates: dict[str, list[dict[str, Any]]], stock: dict[str, Decimal]) -> dict[str, Any]:
    c = cats.get(r.category, {"label": r.category, "industry": "common"})
    on_hand = stock.get(r.code, Decimal(0))
    return {"code": r.code, "name": r.name, "description": r.description, "spec": r.spec, "category": r.category,
            "category_label": c["label"], "industry": c["industry"], "industry_label": INDUSTRIES[c["industry"]],
            "item_type": r.item_type, "type_label": TYPES[r.item_type], "unit": r.unit, "purchase_unit": r.purchase_unit,
            "purchase_factor": _fmt(r.purchase_factor), "hsn": r.hsn, "gst_rate": _fmt(r.gst_rate), "unit_cost": f"{r.unit_cost:.2f}",
            "serial_tracked": r.serial_tracked, "reorder_level": _fmt(r.reorder_level), "lead_time_days": r.lead_time_days,
            "makes": r.makes or [], "make": r.make, "watt_peak": r.watt_peak, "ac_kw": _fmt(r.ac_kw), "area_m2": _fmt(r.area_m2),
            "almm_model": r.almm_model, "almm_manufacturer": r.almm_manufacturer, "dcr": r.dcr,
            "warranty_product_years": r.warranty_product_years, "warranty_performance_years": r.warranty_performance_years,
            "active": r.active, "in_store": _fmt(on_hand),
            "below_reorder": r.item_type == "stock" and r.reorder_level > 0 and on_hand < r.reorder_level,
            "last_rates": rates.get(r.code, []), "updated_at": r.updated_at.isoformat()}


def _store(s: Session) -> dict[str, Decimal]:
    return {r.item_code: r.q for r in s.execute(text("SELECT item_code, sum(qty) AS q FROM stock_moves WHERE location = 'STORE' GROUP BY item_code"))}


def items(s: Session, include_retired: bool = False) -> list[dict[str, Any]]:
    cats, rates, stock = categories(s), _last_rates(s), _store(s)
    order = list(cats)
    rows = s.execute(text("SELECT * FROM items WHERE active OR :r ORDER BY code"), {"r": include_retired}).all()
    rows = sorted(rows, key=lambda r: (order.index(r.category) if r.category in order else 999, r.code))
    return [_row(r, cats, rates, stock) for r in rows]


def item(s: Session, code: str) -> dict[str, Any]:
    r = s.execute(text("SELECT * FROM items WHERE code = :c"), {"c": code}).first()
    if not r:
        raise ProcError("Item not found.", 404)
    out = _row(r, categories(s), _last_rates(s, [code]), _store(s))
    names = {u.email: u.full_name for u in s.execute(text("SELECT email, full_name FROM users"))}
    out["changes"] = [{"action": c.action, "changes": c.changes, "by": names.get(c.changed_by, c.changed_by), "at": c.changed_at.isoformat()}
                      for c in s.execute(text("SELECT * FROM item_changes WHERE item_code = :c ORDER BY changed_at DESC LIMIT 30"), {"c": code})]
    out["in_use"] = _used(s, code)
    return out


def lookup(s: Session, codes: list[str]) -> dict[str, Any]:
    return {r.code: r for r in s.execute(text("SELECT * FROM items WHERE code = ANY(:c)"), {"c": codes})}


# ---- Excel import and export -------------------------------------------------------------------------------

COLUMNS = [("code", "Item code"), ("name", "Name"), ("category", "Category"), ("item_type", "Type"), ("unit", "Unit"),
           ("purchase_unit", "Purchase unit"), ("purchase_factor", "Units per purchase unit"), ("hsn", "HSN or SAC"),
           ("gst_rate", "GST %"), ("unit_cost", "Standard cost"), ("serial_tracked", "Serial numbers"), ("reorder_level", "Reorder level"),
           ("lead_time_days", "Lead time (days)"), ("makes", "Approved makes"), ("description", "Description"),
           ("almm_model", "ALMM model"), ("almm_manufacturer", "ALMM manufacturer"), ("dcr", "DCR"),
           ("warranty_product_years", "Product warranty (years)"), ("warranty_performance_years", "Performance warranty (years)")]


def import_rows(s: Session, data: bytes, filename: str, email: str, apply: bool) -> dict[str, Any]:
    """Read an Excel or CSV file of items. Without apply, report what would happen; with apply, create new codes and
    update existing ones. Nothing is written if any row has a problem."""
    rows = _read(data, filename)
    if not rows:
        raise ProcError("The file has no item rows under the header row.")
    cats = categories(s)
    by_label = {v["label"].lower(): k for k, v in cats.items()} | {k: k for k in cats}
    type_by = {v.lower(): k for k, v in TYPES.items()} | {k: k for k in TYPES}
    existing = {r.code for r in s.execute(text("SELECT code FROM items"))}
    report, problems = [], []
    for n, raw in enumerate(rows, 2):
        body = dict(raw)
        code = re.sub(r"\s", "", str(body.get("code") or "")).upper()
        if not code:
            continue
        body["code"] = code
        cat = str(body.get("category") or "").strip().lower()
        if cat:
            body["category"] = by_label.get(cat, cat)
        typ = str(body.get("item_type") or "").strip().lower()
        if typ:
            body["item_type"] = type_by.get(typ, typ)
        else:
            body.pop("item_type", None)
        for flag in ("serial_tracked", "dcr"):
            if flag in body and body[flag] not in (None, ""):
                body[flag] = str(body[flag]).strip().lower() in ("yes", "y", "true", "1")
        for k in [k for k, v in body.items() if v in (None, "")]:
            body.pop(k)
        action = "update" if code in existing else "create"
        try:
            with s.begin_nested() as sp:
                if action == "create":
                    create(s, body, email, action="imported")
                else:
                    update(s, code, body, email)
                if not apply:
                    sp.rollback()
            report.append({"row": n, "code": code, "action": action})
        except ProcError as e:
            problems.append({"row": n, "code": code, "problem": e.message})
    if problems and apply:
        raise ProcError(f"{len(problems)} rows have problems; nothing was imported. Check the file and try again.")
    return {"rows": report, "problems": problems, "applied": apply and not problems,
            "creates": sum(1 for r in report if r["action"] == "create"), "updates": sum(1 for r in report if r["action"] == "update")}


def _read(data: bytes, filename: str) -> list[dict[str, Any]]:
    return read_table(data, filename, COLUMNS, ("code", "name"), "Item code and Name")


def read_table(data: bytes, filename: str, columns: list[tuple[str, str]], required: tuple[str, ...], required_text: str) -> list[dict[str, Any]]:
    """Rows of an Excel or CSV file whose first row names the columns (by label or key, any case)."""
    header_map = {label.lower(): key for key, label in columns} | {key: key for key, _ in columns}
    if filename.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook  # type: ignore[import-untyped]
        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception:
            raise ProcError("That file could not be read as an Excel workbook.") from None
        ws = wb.worksheets[0]
        grid = [[c for c in row] for row in ws.iter_rows(values_only=True)]
    elif filename.lower().endswith(".csv"):
        import csv
        grid = list(csv.reader(io.StringIO(data.decode("utf-8-sig", errors="replace"))))
    else:
        raise ProcError("Upload an Excel (.xlsx) or CSV file.")
    if not grid:
        return []
    head = [header_map.get(str(h or "").strip().lower()) for h in grid[0]]
    if any(k not in head for k in required):
        raise ProcError(f"The first row should have the column names, including {required_text}. Download the template to start.")
    out = []
    for row in grid[1:]:
        rec = {k: (row[i] if i < len(row) else None) for i, k in enumerate(head) if k}
        if any(v not in (None, "") for v in rec.values()):
            out.append({k: (str(v).strip() if v is not None else None) for k, v in rec.items()})
    return out


def export_rows(s: Session) -> list[list[Any]]:
    out: list[list[Any]] = [[label for _, label in COLUMNS]]
    cats = categories(s)
    for it in items(s):
        out.append([it["code"], it["name"], cats[it["category"]]["label"] if it["category"] in cats else it["category"],
                    TYPES[it["item_type"]], it["unit"], it["purchase_unit"], it["purchase_factor"], it["hsn"], it["gst_rate"],
                    it["unit_cost"], "Yes" if it["serial_tracked"] else "No", it["reorder_level"], it["lead_time_days"],
                    ", ".join(it["makes"]), it["description"], it["almm_model"], it["almm_manufacturer"], "Yes" if it["dcr"] else "No",
                    it["warranty_product_years"], it["warranty_performance_years"]])
    return out
