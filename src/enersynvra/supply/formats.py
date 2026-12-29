"""File formats learned from sample files.

A company's suppliers, DISCOMs and customers each use their own spreadsheet layouts. Rather than build any one of them
in, a format is learned from a sample: EnerVelo reads the sample's column headings, suggests which field each one is,
and the user confirms. The result is saved as a template.

- Import templates (a supplier's flash-test list, a DCR serial list): the next file whose headings match is recognised
  by itself, whatever title rows sit above the headings. A file with new headings asks for its own template.
- Export templates (the DCR report a DISCOM wants, the as-built sheet, the warranty register): the output comes out
  with the sample's headings, in the sample's order; a heading matched to nothing stays as an empty column.
  Every export has a ready default, so nothing needs setting up first.
"""

from __future__ import annotations

import io
import json
import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from .procurement import ProcError

# purpose: (direction, label, [(field, label, required, synonyms)])
Field = tuple[str, str, bool, tuple[str, ...]]
PURPOSES: dict[str, tuple[str, str, list[Field]]] = {
    "flash_list": ("import", "Module flash-test list (from the panel maker)", [
        ("serial", "Serial number", True, ("module sr no", "module sl no", "panel serial", "panel serial no", "panel sr no", "module serial number", "pv module serial no", "serial number", "serial no", "module serial", "module sn", "sn", "s n", "barcode", "module id",
                                           "serial", "id no", "module no")),
        ("pmax", "Measured power (Pmax, W)", True, ("pmax", "pmax w", "p max", "pm", "pmpp", "measured power", "power w", "power",
                                                    "max power", "pmp")),
        ("voc", "Open-circuit voltage (Voc)", False, ("voc", "voc v", "open circuit voltage", "uoc")),
        ("isc", "Short-circuit current (Isc)", False, ("isc", "isc a", "short circuit current")),
        ("vmp", "Voltage at max power (Vmp)", False, ("vmp", "vmpp", "vmp v", "vm", "umpp")),
        ("imp", "Current at max power (Imp)", False, ("imp", "impp", "imp a", "im")),
        ("ff", "Fill factor", False, ("ff", "fill factor", "ff %")),
        ("model", "Model", False, ("model", "module type", "type", "product")),
    ]),
    "dcr_serials": ("import", "DCR serial list (from the panel maker)", [
        ("serial", "Serial number", True, ("module sr no", "module sl no", "panel serial", "panel serial no", "panel sr no", "module serial number", "pv module serial no", "serial number", "serial no", "module serial", "module sn", "sn", "barcode", "serial")),
        ("cert_no", "DCR certificate or declaration number", False, ("dcr certificate no", "dcr cert no", "certificate no",
                                                                     "certificate number", "dcr no", "declaration no", "dcr certificate")),
        ("cell_maker", "Cell manufacturer", False, ("cell manufacturer", "cell maker", "cell make", "cell supplier")),
        ("module_maker", "Module manufacturer", False, ("module manufacturer", "module maker", "manufacturer", "make")),
        ("invoice_no", "Invoice number", False, ("invoice no", "invoice number", "tax invoice no", "bill no")),
        ("cert_date", "Certificate date", False, ("certificate date", "date of issue", "dcr date", "issue date")),
    ]),
    "dcr_report": ("export", "DCR serial report (for the DISCOM or subsidy portal)", [
        ("project", "Project code", False, ("project", "project code", "project id")),
        ("customer", "Customer", False, ("customer", "consumer name", "beneficiary", "customer name", "name of consumer")),
        ("consumer_no", "Site address", False, ("address", "site address", "location")),
        ("capacity_kwp", "Capacity (kWp)", False, ("capacity", "capacity kwp", "plant capacity", "system capacity", "kwp")),
        ("scheme", "Scheme", False, ("scheme", "category")),
        ("serial", "Module serial number", True, ("module sr no", "module sl no", "panel serial", "panel serial no", "panel sr no", "module serial number", "pv module serial no", "serial number", "module serial", "module serial no", "serial no", "sn", "module sn")),
        ("item", "Item", False, ("item", "description", "module description")),
        ("make", "Make", False, ("make", "brand", "module make")),
        ("almm_model", "ALMM model", False, ("almm model", "model", "model no", "module model")),
        ("almm_manufacturer", "ALMM manufacturer", False, ("almm manufacturer", "manufacturer", "module manufacturer")),
        ("rated_wp", "Rated power (Wp)", False, ("wp", "rated power", "module capacity", "wattage", "module wattage", "rated wp")),
        ("measured_pmax", "Measured power (Pmax, W)", False, ("pmax", "measured power", "flash pmax", "actual wp")),
        ("dcr_cert_no", "DCR certificate number", False, ("dcr certificate no", "dcr cert no", "certificate no", "dcr no")),
        ("cert_date", "DCR certificate date", False, ("certificate date", "dcr date")),
        ("cell_maker", "Cell manufacturer", False, ("cell manufacturer", "cell maker")),
        ("invoice_no", "Supplier invoice number", False, ("invoice no", "invoice number")),
        ("receipt", "Goods receipt", False, ("grn", "goods receipt", "receipt no")),
        ("received_on", "Received on", False, ("received on", "grn date", "date of receipt")),
        ("inverter", "Inverter", False, ("inverter",)),
        ("string", "String", False, ("string", "string no")),
        ("installed_on", "Installed on", False, ("installed on", "installation date", "date of installation")),
    ]),
    "asbuilt": ("export", "As-built sheet", [
        ("project", "Project code", False, ("project", "project code")),
        ("inverter", "Inverter", True, ("inverter", "inverter no", "inv")),
        ("inverter_serial", "Inverter serial number", False, ("inverter serial", "inverter sn", "inverter serial no")),
        ("mppt", "MPPT", True, ("mppt", "mppt no")),
        ("string", "String", True, ("string", "string no", "str")),
        ("position", "Position in string", True, ("position", "module position", "pos", "module no")),
        ("serial", "Module serial number", True, ("module sr no", "module sl no", "panel serial", "panel serial no", "panel sr no", "module serial number", "pv module serial no", "module serial", "serial number", "module sn", "serial no", "sn")),
        ("item", "Item", False, ("item", "module")),
        ("make", "Make", False, ("make", "brand")),
        ("rated_wp", "Rated power (Wp)", False, ("wp", "rated power", "rated wp")),
        ("measured_pmax", "Measured power (Pmax, W)", False, ("pmax", "measured power")),
        ("voc", "Voc", False, ("voc",)),
        ("isc", "Isc", False, ("isc",)),
        ("dcr_cert_no", "DCR certificate number", False, ("dcr certificate no", "dcr no")),
    ]),
    "warranty_register": ("export", "Warranty register", [
        ("project", "Project code", False, ("project", "project code")),
        ("customer", "Customer", False, ("customer", "customer name")),
        ("serial", "Serial number", True, ("module sr no", "module sl no", "panel serial", "panel serial no", "panel sr no", "module serial number", "pv module serial no", "serial number", "serial no", "sn")),
        ("item", "Item", False, ("item", "description")),
        ("make", "Make", False, ("make", "brand")),
        ("installed_on", "Installed on", False, ("installed on", "installation date")),
        ("commissioned_on", "Commissioned on", False, ("commissioned on", "commissioning date", "cod")),
        ("product_until", "Product warranty until", False, ("product warranty until", "product warranty", "warranty till")),
        ("performance_until", "Performance warranty until", False, ("performance warranty until", "performance warranty")),
        ("status", "Status", False, ("status", "warranty status")),
        ("open_claims", "Open claims", False, ("open claims", "claims")),
    ]),
}
HEADER_SCAN = 15  # title rows above the headings in suppliers' files


def norm(h: Any) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(h or "").lower()).split())


def _purpose(purpose: str, direction: str | None = None) -> tuple[str, str, list[Field]]:
    p = PURPOSES.get(purpose)
    if not p or (direction and p[0] != direction):
        raise ProcError("Choose what the file is for.", 404)
    return p


def catalog() -> list[dict[str, Any]]:
    return [{"purpose": k, "direction": d, "label": label,
             "fields": [{"field": f, "label": fl, "required": req} for f, fl, req, _ in fields]}
            for k, (d, label, fields) in PURPOSES.items()]


# ---- reading files ------------------------------------------------------------------------------------------------

def read_grid(data: bytes, filename: str) -> list[list[str]]:
    """Every row of the first sheet of an Excel or CSV file, as text."""
    name = filename.lower()
    if name.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook  # type: ignore[import-untyped]
        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception:
            raise ProcError("That file could not be read as an Excel workbook.") from None
        rows = wb.worksheets[0].iter_rows(values_only=True)
    elif name.endswith(".csv"):
        import csv
        rows = csv.reader(io.StringIO(data.decode("utf-8-sig", errors="replace")))
    else:
        raise ProcError("Upload an Excel (.xlsx) or CSV file.")
    grid = []
    for row in rows:
        cells = [_text(c) for c in row]
        grid.append(cells)
        if len(grid) > 50_000:
            raise ProcError("The file has more than 50,000 rows. Split it and upload the parts.")
    return grid


def _text(c: Any) -> str:
    if c is None:
        return ""
    if isinstance(c, float):
        return str(int(c)) if c.is_integer() else repr(c)
    if hasattr(c, "isoformat"):
        return str(c.isoformat())[:10]
    return str(c).strip()


def _header_row(grid: list[list[str]]) -> int:
    """The headings are the first row (within the top few) with at least two filled cells, mostly words not numbers."""
    for i, row in enumerate(grid[:HEADER_SCAN]):
        filled = [c for c in row if c]
        if len(filled) >= 2 and sum(1 for c in filled if re.search(r"[A-Za-z]", c)) >= max(2, len(filled) * 0.6):
            return i
    raise ProcError("No row of column headings was found near the top of the file.")


def suggest(purpose: str, headings: list[str]) -> list[dict[str, str]]:
    """For each heading, the field it most likely is: an exact synonym first, then a heading that contains one."""
    _, _, fields = _purpose(purpose)
    taken: set[str] = set()
    out = []
    for h in headings:
        n = norm(h)
        pick = ""
        for f, label, _, syn in fields:
            if f not in taken and (n in syn or n == norm(label)):
                pick = f
                break
        if not pick and n:
            for f, label, _, syn in fields:
                if f not in taken and any(len(x) > 2 and re.search(rf"\b{re.escape(x)}\b", n) for x in syn):
                    pick = f
                    break
        if n in ("sr no", "s no", "sl no", "sno", "sr", "no"):  # a running row number, never a serial number
            pick = ""
        if pick:
            taken.add(pick)
        out.append({"heading": h, "field": pick})
    return out


def learn(s: Session, purpose: str, data: bytes, filename: str) -> dict[str, Any]:
    """Read a sample: its headings, the suggested field for each, and any saved template it already matches."""
    direction, label, fields = _purpose(purpose)
    grid = read_grid(data, filename)
    hi = _header_row(grid)
    headings = [h for h in grid[hi]]
    while headings and not headings[-1]:
        headings.pop()
    sig = _signature(headings)
    known = s.execute(text("SELECT id, name FROM doc_templates WHERE purpose = :p AND signature = :g"), {"p": purpose, "g": sig}).first()
    return {"purpose": purpose, "direction": direction, "label": label, "headings": headings, "header_row": hi + 1,
            "sample_rows": [r[:len(headings)] for r in grid[hi + 1:hi + 4] if any(r)],
            "suggested": suggest(purpose, headings), "matches": {"id": str(known.id), "name": known.name} if known else None,
            "fields": [{"field": f, "label": fl, "required": req} for f, fl, req, _ in fields],
            "sheet_title": _sheet_title(data, filename)}


def _sheet_title(data: bytes, filename: str) -> str:
    if not filename.lower().endswith((".xlsx", ".xlsm")):
        return ""
    from openpyxl import load_workbook
    try:
        return str(load_workbook(io.BytesIO(data), read_only=True).worksheets[0].title)[:31]  # noqa
    except Exception:
        return ""


def _signature(headings: list[str]) -> str:
    return "|".join(norm(h) for h in headings)


# ---- saving templates ---------------------------------------------------------------------------------------------

def _row(r: Any) -> dict[str, Any]:
    d, label, _ = PURPOSES[r.purpose]
    return {"id": str(r.id), "purpose": r.purpose, "purpose_label": label, "direction": r.direction, "name": r.name, "columns": r.columns,
            "sheet_title": r.sheet_title, "is_default": r.is_default, "created_by": r.created_by, "updated_at": r.updated_at.isoformat()}


def templates(s: Session, purpose: str | None = None) -> list[dict[str, Any]]:
    return [_row(r) for r in s.execute(text("SELECT * FROM doc_templates WHERE (CAST(:p AS text) IS NULL OR purpose = :p) "
                                            "ORDER BY purpose, is_default DESC, name"), {"p": purpose})]


def save(s: Session, body: dict[str, Any], email: str, tid: Any = None) -> dict[str, Any]:
    purpose = str(body.get("purpose") or "")
    direction, _, fields = _purpose(purpose)
    known = {f for f, *_ in fields}
    name = " ".join(str(body.get("name") or "").split())[:80]
    if len(name) < 2:
        raise ProcError("Name the format, for example the supplier's or DISCOM's name.")
    raw = body.get("columns")
    if not isinstance(raw, list) or not raw or not all(isinstance(c, dict) for c in raw):
        raise ProcError("The format has no columns.")
    if len(raw) > 80:
        raise ProcError("A format can have up to 80 columns.")
    cols, used = [], set()
    for c in raw:
        heading = " ".join(str(c.get("heading") or "").split())[:120]
        field = str(c.get("field") or "")
        if field and field not in known:
            raise ProcError(f"Column {heading or '(blank)'}: choose a field from the list.")
        if field and field in used and direction == "import":
            label = next(fl for f, fl, *_ in fields if f == field)
            raise ProcError(f"{label} is matched to two columns. Match it to one.")
        if direction == "export" and not heading:
            raise ProcError("Every column of an export needs a heading.")
        used.add(field)
        cols.append({"heading": heading, "field": field})
    missing = [fl for f, fl, req, _ in fields if req and f not in used]
    if missing:
        raise ProcError(f"Match a column to {', '.join(missing)}." if direction == "import" else f"The format needs a column for {', '.join(missing)}.")
    sig = _signature([c["heading"] for c in cols])
    default = bool(body.get("is_default")) and direction == "export"
    title = " ".join(str(body.get("sheet_title") or "").split())[:31]
    clash = s.execute(text("SELECT id FROM doc_templates WHERE purpose = :p AND lower(name) = lower(:n) AND (CAST(:i AS uuid) IS NULL OR id <> CAST(:i AS uuid))"),
                      {"p": purpose, "n": name, "i": str(tid) if tid else None}).first()
    if clash:
        raise ProcError(f"A format called {name} already exists for this. Choose another name.", 409)
    if direction == "import":
        same = s.execute(text("SELECT name FROM doc_templates WHERE purpose = :p AND signature = :g AND (CAST(:i AS uuid) IS NULL OR id <> CAST(:i AS uuid))"),
                         {"p": purpose, "g": sig, "i": str(tid) if tid else None}).first()
        if same:
            raise ProcError(f"The format {same.name} already has exactly these headings.", 409)
    if default:
        s.execute(text("UPDATE doc_templates SET is_default = false WHERE purpose = :p"), {"p": purpose})
    params = {"d": direction, "p": purpose, "n": name, "c": json.dumps(cols), "g": sig, "t": title, "df": default, "e": email}
    if tid:
        r = s.execute(text("UPDATE doc_templates SET name = :n, columns = CAST(:c AS jsonb), signature = :g, sheet_title = :t, is_default = :df, "
                           "created_by = :e, updated_at = now() WHERE id = CAST(:i AS uuid) AND purpose = :p RETURNING *"), {**params, "i": str(tid)}).first()
        if not r:
            raise ProcError("Format not found.", 404)
    else:
        r = s.execute(text("INSERT INTO doc_templates (tenant_id, direction, purpose, name, columns, signature, sheet_title, is_default, created_by) "
                           "VALUES (current_setting('app.tenant_id')::uuid, :d, :p, :n, CAST(:c AS jsonb), :g, :t, :df, :e) RETURNING *"), params).first()
    return _row(r)


def delete(s: Session, tid: Any) -> None:
    if not s.execute(text("DELETE FROM doc_templates WHERE id = CAST(:i AS uuid) RETURNING id"), {"i": str(tid)}).first():
        raise ProcError("Format not found.", 404)


# ---- using templates ----------------------------------------------------------------------------------------------

def read_import(s: Session, purpose: str, data: bytes, filename: str, template_id: str | None = None) -> dict[str, Any]:
    """Rows of an incoming file as fields. The layout is recognised from saved templates; a file with unknown headings
    comes back with needs_format, its headings and suggestions, so the user can set up the format once."""
    _purpose(purpose, "import")
    grid = read_grid(data, filename)
    rows = s.execute(text("SELECT * FROM doc_templates WHERE purpose = :p"), {"p": purpose}).all()
    if template_id:
        rows = [r for r in rows if str(r.id) == template_id]
        if not rows:
            raise ProcError("Format not found.", 404)
    for i, line in enumerate(grid[:HEADER_SCAN]):
        sig = _signature(_trim(line))
        for t in rows:
            if t.signature == sig or (template_id and _covers(t.columns, line)):
                return {"format": t.name, "format_id": str(t.id), "rows": _rows(grid[i + 1:], t.columns, line)}
    out = learn(s, purpose, data, filename)
    return {"needs_format": True, **out}


def _trim(line: list[str]) -> list[str]:
    h = list(line)
    while h and not h[-1]:
        h.pop()
    return h


def _covers(columns: list[dict[str, str]], line: list[str]) -> bool:
    have = {norm(c) for c in line}
    return all(norm(c["heading"]) in have for c in columns if c["field"])


def _rows(body: list[list[str]], columns: list[dict[str, str]], headings: list[str]) -> list[dict[str, str]]:
    at = {norm(h): i for i, h in enumerate(headings)}
    idx = [(c["field"], at.get(norm(c["heading"]))) for c in columns if c["field"]]
    out = []
    for n, row in enumerate(body, 1):
        rec = {f: (row[i].strip() if i is not None and i < len(row) else "") for f, i in idx}
        if any(rec.values()):
            rec["_row"] = str(n)
            out.append(rec)
    return out


def default_columns(purpose: str) -> list[dict[str, str]]:
    _, _, fields = _purpose(purpose, "export")
    return [{"heading": fl, "field": f} for f, fl, *_ in fields]


def export_layout(s: Session, purpose: str, template_id: str | None) -> tuple[list[dict[str, str]], str, str]:
    """The columns, sheet title and name for an export: the chosen format, else the company's default, else EnerVelo's."""
    _, label, _ = _purpose(purpose, "export")
    r = None
    if template_id:
        r = s.execute(text("SELECT * FROM doc_templates WHERE id = CAST(:i AS uuid) AND purpose = :p"), {"i": template_id, "p": purpose}).first()
        if not r:
            raise ProcError("Format not found.", 404)
    else:
        r = s.execute(text("SELECT * FROM doc_templates WHERE purpose = :p AND is_default"), {"p": purpose}).first()
    if r:
        return list(r.columns), r.sheet_title or label[:31], r.name
    return default_columns(purpose), label[:31], "EnerVelo standard"


def to_xlsx(s: Session, purpose: str, records: list[dict[str, Any]], template_id: str | None, heading_lines: list[str] | None = None) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font  # type: ignore[import-untyped]
    cols, title, _ = export_layout(s, purpose, template_id)
    wb = Workbook()
    ws = wb.active
    ws.title = re.sub(r"[\[\]\*\?/\\:]", " ", title)[:31] or "Sheet1"
    for line in heading_lines or []:
        ws.append([line])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
    if heading_lines:
        ws.append([])
    ws.append([c["heading"] for c in cols])
    head_row = ws.max_row
    for c in ws[head_row]:
        c.font = Font(bold=True)
    for rec in records:
        ws.append([_cell(c["field"], rec.get(c["field"])) if c["field"] else None for c in cols])
    for i, c in enumerate(cols, 1):
        width = max([len(c["heading"])] + [len(str(r.get(c["field"]) or "")) for r in records[:500]] if c["field"] else [len(c["heading"])])
        ws.column_dimensions[ws.cell(row=head_row, column=i).column_letter].width = max(10, min(44, width + 2))
    ws.freeze_panes = ws.cell(row=head_row + 1, column=1)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


TEXT_FIELDS = {"serial", "inverter_serial", "dcr_cert_no", "invoice_no", "receipt", "project", "consumer_no", "almm_model"}


def _cell(field: str, v: Any) -> Any:
    """Measurements go in as numbers; serial numbers, codes and certificate numbers stay text, so leading zeros
    and long digit strings survive."""
    if v is None or v == "":
        return None
    if field in TEXT_FIELDS:
        return str(v)
    if isinstance(v, (int, float)):
        return v
    t = str(v)
    if re.fullmatch(r"-?\d+(\.\d+)?", t) and len(t) < 15:
        return float(t) if "." in t else int(t)
    return t
