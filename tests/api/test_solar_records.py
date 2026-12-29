"""Solar records: formats learned from sample files, DCR proof, flash-test data, the as-built map and warranty."""

from __future__ import annotations

import datetime as dt
import io
from decimal import Decimal

import pytest
from openpyxl import Workbook, load_workbook

from .conftest import POSTGRES, login

pytestmark = pytest.mark.skipif(not POSTGRES, reason="PostgreSQL not reachable")

S = "/api/supply"


def _h(client, who):
    return login(client, f"{who}@iniksa.com")


def _xlsx(rows, title_rows=()):
    wb = Workbook()
    ws = wb.active
    for r in title_rows:
        ws.append(r)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _file(data, name="list.xlsx"):
    return {"file": (name, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}


def _to_store(client, item, qty, serials, vendor, make, rate):
    """Ask for, order and receive serial-numbered goods into the store (on PRJ-002's list)."""
    rohan, meera = _h(client, "purchase"), _h(client, "projects")
    r = client.post(f"{S}/projects/PRJ-002/requests", headers=rohan, json={"reason": "Stock for solar records tests.",
                                                                          "lines": [{"item_code": item, "qty": qty}]})
    req = next(x for x in r.json()["requests"] if x["status"] == "pending")
    assert client.post(f"{S}/requests/{req['id']}/decision", headers=meera, json={"approve": True}).status_code == 200
    mats = client.get(f"{S}/projects/PRJ-002", headers=rohan).json()["materials"]
    mid = next(m["id"] for m in mats if m["item_code"] == item and Decimal(m["left"]) >= qty)
    v = next(x for x in client.get(f"{S}/vendors", headers=rohan).json()["vendors"] if x["name"] == vendor)
    o = client.post(f"{S}/projects/PRJ-002/orders", headers=rohan,
                    json={"vendor_id": v["id"], "lines": [{"material_id": mid, "qty": qty, "rate": rate, "make": make}]})
    assert o.status_code == 201, o.text
    oid = o.json()["id"]
    client.post(f"{S}/orders/{oid}/submit", headers=rohan)
    for who in ("projects", "finance", "owner"):
        client.post(f"{S}/orders/{oid}/decision", headers=_h(client, who), json={"approve": True})
    r = client.post(f"{S}/orders/{oid}/receipts", headers=rohan, json={"location": "store", "challan_no": f"SR/{serials[0]}",
                    "lines": [{"material_id": mid, "received": qty, "serials": " ".join(serials)}]})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _set_item(client, code, **kw):
    h = _h(client, "demo")
    it = client.get(f"{S}/item-master/{code}", headers=h).json()
    r = client.put(f"{S}/item-master/{code}", headers=h, json={**it, **kw})
    assert r.status_code == 200, r.text
    return r.json()


PANELS = [f"SR-P{n:03d}" for n in range(1, 7)]


@pytest.fixture(scope="module")
def panels(client):
    _set_item(client, "MOD-545", dcr=True, almm_model="ASPL-M545-DCR", almm_manufacturer="Aditya Solar Pvt Ltd",
              warranty_product_years=12, warranty_performance_years=30)
    _set_item(client, "INV-10", warranty_product_years=5)
    grn = _to_store(client, "MOD-545", 6, PANELS, "Suryadeep Modules Pvt Ltd", "Aditya Solar", "11500")
    _to_store(client, "MOD-580", 2, ["SR-Q001", "SR-Q002"], "Suryadeep Modules Pvt Ltd", "Aditya Solar", "12500")
    _to_store(client, "INV-10", 1, ["SR-I001"], "Deccan Power Electronics", "Volta Grid", "62000")
    return grn


def test_item_master_keeps_almm_dcr_and_warranty(client, panels):
    it = client.get(f"{S}/item-master/MOD-545", headers=_h(client, "demo")).json()
    assert it["dcr"] is True and it["almm_model"] == "ASPL-M545-DCR" and it["warranty_performance_years"] == 30
    r = client.put(f"{S}/item-master/MOD-545", headers=_h(client, "demo"), json={**it, "warranty_product_years": 99})
    assert r.status_code == 422


def test_dcr_scheme_blocks_non_dcr_panels(client, panels):
    h = _h(client, "projects")
    r = client.put(f"{S}/solar/projects/PRJ-003", headers=h, json={"scheme": "net_metering"})
    assert r.status_code == 200 and r.json()["dcr_required"], r.text
    rohan = _h(client, "purchase")
    r = client.post(f"{S}/issues", headers=rohan, json={"project": "PRJ-003", "lines": [{"item_code": "MOD-580", "qty": 1, "serials": ["SR-Q001"]}]})
    assert r.status_code == 422 and "not a DCR panel" in r.text, r.text
    r = client.post(f"{S}/issues", headers=rohan, json={"project": "PRJ-003", "lines": [
        {"item_code": "MOD-545", "qty": 6, "serials": PANELS}, {"item_code": "INV-10", "qty": 1, "serials": ["SR-I001"]}]})
    assert r.status_code == 201, r.text
    # A project that already holds non-DCR panels cannot be switched to a DCR scheme.
    assert client.post(f"{S}/issues", headers=rohan, json={"project": "PRJ-001", "lines": [
        {"item_code": "MOD-580", "qty": 1, "serials": ["SR-Q001"]}]}).status_code == 201
    r = client.put(f"{S}/solar/projects/PRJ-001", headers=h, json={"scheme": "pm_surya_ghar"})
    assert r.status_code == 422 and "not DCR" in r.text
    # ...and a non-DCR panel cannot be transferred into one.
    r = client.post(f"{S}/projects/PRJ-001/transfers", headers=h, json={"to_project": "PRJ-003", "reason": "x",
                                                                       "lines": [{"item_code": "MOD-580", "qty": 1, "serials": ["SR-Q001"]}]})
    assert r.status_code == 422 and "not a DCR panel" in r.text


FLASH_HEAD = ["Sr. No.", "Module S/N", "Pmax (W)", "Voc (V)", "Isc (A)", "Vmpp (V)", "Impp (A)", "FF (%)"]
FLASH_TITLE = [["Aditya Solar Pvt Ltd"], ["Flash test report, lot 7"], []]


def test_a_flash_format_is_learned_from_a_sample(client, panels):
    h = _h(client, "purchase")
    sample = _xlsx([FLASH_HEAD, [1, "SR-P001", 546.2, 49.8, 13.9, 41.6, 13.1, 79.1]], FLASH_TITLE)
    r = client.post(f"{S}/formats/learn?purpose=flash_list", headers=h, files=_file(sample))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["header_row"] == 4 and d["headings"] == FLASH_HEAD and d["matches"] is None
    sug = {x["heading"]: x["field"] for x in d["suggested"]}
    assert sug == {"Sr. No.": "", "Module S/N": "serial", "Pmax (W)": "pmax", "Voc (V)": "voc", "Isc (A)": "isc", "Vmpp (V)": "vmp",
                   "Impp (A)": "imp", "FF (%)": "ff"}, sug
    # The user confirms (or corrects) and names it.
    assert client.post(f"{S}/formats", headers=h, json={"purpose": "flash_list", "name": "Aditya flash", "columns": [
        {"heading": x["heading"], "field": ""} for x in d["suggested"]]}).status_code == 422  # serial and Pmax must be matched
    r = client.post(f"{S}/formats", headers=h, json={"purpose": "flash_list", "name": "Aditya flash", "columns": d["suggested"]})
    assert r.status_code == 201, r.text
    # Same headings again under another name: refused, the layout is already known.
    assert client.post(f"{S}/formats", headers=h, json={"purpose": "flash_list", "name": "Copy", "columns": d["suggested"]}).status_code == 409


def test_flash_list_imports_with_checks(client, panels):
    h = _h(client, "purchase")
    vals = [546.2, 548.0, 530.0, 545.5, 547.1, 544.9]
    rows = [FLASH_HEAD] + [[i + 1, sn, v, 49.8, 13.9, 41.6, 13.1, 79.1] for i, (sn, v) in enumerate(zip(PANELS, vals))]
    bad = _xlsx(rows + [[7, "SR-P001", 600, "", "", "", "", ""], [8, "SR-P099", "abc", "", "", "", "", ""]], FLASH_TITLE)
    r = client.post(f"{S}/solar/flash-import", headers=h, files=_file(bad))
    assert r.status_code == 200 and r.json()["format"] == "Aditya flash" and r.json()["problem_count"] == 2, r.text
    assert client.post(f"{S}/solar/flash-import?apply=true", headers=h, files=_file(bad)).status_code == 422
    good = _xlsx(rows, FLASH_TITLE)
    r = client.post(f"{S}/solar/flash-import?apply=true", headers=h, files=_file(good))
    assert r.status_code == 200 and r.json()["applied"] and r.json()["received"] == 6, r.text
    # A file in a layout nobody has set up asks for one, with suggestions.
    other = _xlsx([["Barcode", "Power", "Remarks"], ["SR-P001", 546, "ok"]])
    r = client.post(f"{S}/solar/flash-import", headers=h, files=_file(other))
    assert r.json()["needs_format"] is True and {x["field"] for x in r.json()["suggested"]} >= {"serial", "pmax"}


def test_dcr_declaration_from_the_makers_serial_list(client, panels):
    h = _h(client, "purchase")
    rep = client.get(f"{S}/solar/projects/PRJ-003/dcr", headers=h).json()
    assert rep["panels"] == 6 and not rep["ready"] and all("No DCR declaration" in r["problems"] for r in rep["rows"])
    head = ["Module Serial No", "DCR Certificate No", "Cell Manufacturer", "Invoice No"]
    data = _xlsx([head] + [[sn, "ASPL/DCR/2026/0451", "Bharat Cells Ltd", "ASPL/INV/9921"] for sn in PANELS])
    r = client.post(f"{S}/solar/dcr-import", headers=h, files=_file(data))
    d = r.json()
    assert d["needs_format"] is True
    r = client.post(f"{S}/formats", headers=h, json={"purpose": "dcr_serials", "name": "Aditya DCR list", "columns": d["suggested"]})
    assert r.status_code == 201, r.text
    r = client.post(f"{S}/solar/dcr-import?apply=true", headers=h, files=_file(data))
    assert r.status_code == 200 and r.json()["applied"] and r.json()["serials"] == 6, r.text
    # The same serials cannot be declared twice.
    r = client.post(f"{S}/solar/dcr-import", headers=h, files=_file(data))
    assert r.json()["problem_count"] == 6
    rep = client.get(f"{S}/solar/projects/PRJ-003/dcr", headers=h).json()
    assert rep["ready"], rep["rows"][0]["problems"]
    row = rep["rows"][0]
    assert row["dcr_cert_no"] == "ASPL/DCR/2026/0451" and row["almm_model"] == "ASPL-M545-DCR" and row["measured_pmax"] == "546.200"


def test_dcr_report_comes_out_in_the_discoms_layout(client, panels):
    h = _h(client, "purchase")
    sample = _xlsx([["Name of Consumer", "Module Sr No", "Make", "Module Wattage", "DCR Certificate No", "Remarks"]])
    d = client.post(f"{S}/formats/learn?purpose=dcr_report", headers=h, files=_file(sample, "MSEDCL format.xlsx")).json()
    sug = {x["heading"]: x["field"] for x in d["suggested"]}
    assert sug["Name of Consumer"] == "customer" and sug["Module Sr No"] == "serial" and sug["DCR Certificate No"] == "dcr_cert_no"
    assert sug["Remarks"] == ""
    r = client.post(f"{S}/formats", headers=h, json={"purpose": "dcr_report", "name": "MSEDCL", "columns": d["suggested"], "is_default": True})
    assert r.status_code == 201, r.text
    f = client.get(f"{S}/solar/projects/PRJ-003/dcr.xlsx", headers=h)
    assert f.status_code == 200
    ws = load_workbook(io.BytesIO(f.content)).active
    rows = list(ws.iter_rows(values_only=True))
    assert list(rows[0]) == ["Name of Consumer", "Module Sr No", "Make", "Module Wattage", "DCR Certificate No", "Remarks"]
    assert rows[1][1] == "SR-P001" and rows[1][3] == 545 and rows[1][4] == "ASPL/DCR/2026/0451" and rows[1][5] is None
    assert len(rows) == 7


def test_as_built_places_serials_and_records_them_as_installed(client, panels):
    h = _h(client, "projects")
    r = client.post(f"{S}/solar/projects/PRJ-003/asbuilt/layout", headers=h, json={"inverters": 1, "mppts": 1, "strings": 2, "modules": 3})
    assert r.status_code == 200 and r.json()["positions"] == 6, r.text
    lay = r.json()
    s1, s2 = (st["id"] for st in lay["inverters"][0]["strings"])
    assert set(lay["available"]["module"]) >= set(PANELS) and lay["available"]["inverter"] == ["SR-I001"]
    place = lambda sid, sns, **kw: client.post(f"{S}/solar/projects/PRJ-003/asbuilt/modules", headers=h,  # noqa: E731
                                                json={"string_id": sid, "serials": sns, **kw})
    assert "not a panel" in place(s1, ["SR-I001"]).text
    assert "at PRJ-001, not at PRJ-003" in place(s1, ["SR-Q001"]).text
    assert "not a serial number EnerVelo knows" in place(s1, ["NOPE-1"]).text
    assert "room for 3 more" in place(s1, PANELS[:4]).text
    r = place(s1, ["sr-p001", "SR-P002", "SR-P003"])  # scanned in lower case still matches
    assert r.status_code == 201 and r.json()["used"].startswith("CON-"), r.text
    assert "already placed" in place(s2, ["SR-P002"]).text
    r = client.post(f"{S}/solar/projects/PRJ-003/asbuilt/inverters", headers=h, json={"inverter": "INV-1", "serial": "SR-I001"})
    assert r.status_code == 201, r.text
    lay = client.get(f"{S}/solar/projects/PRJ-003/asbuilt", headers=h).json()
    st = lay["inverters"][0]["strings"][0]
    assert [m["serial"] for m in st["slots"]] == ["SR-P001", "SR-P002", "SR-P003"]
    assert st["mismatch"] is True and Decimal(st["pmax_spread_pct"]) > 2  # 548.0 vs 530.0
    assert lay["placed"] == 3 and lay["inverters_placed"] == 1 and lay["inverters"][0]["serial"] == "SR-I001"
    # Installed: no longer offered at the site; the layout cannot be redrawn under placed serials.
    site = client.get(f"{S}/projects/PRJ-003/site", headers=h).json()["at_site"]
    assert "SR-P001" not in next(x for x in site if x["item_code"] == "MOD-545")["serials"]
    assert client.post(f"{S}/solar/projects/PRJ-003/asbuilt/layout", headers=h,
                       json={"inverters": 1, "mppts": 1, "strings": 2, "modules": 3}).status_code == 409
    # A wrong placement can be taken out and put right; the panel stays installed.
    assert client.delete(f"{S}/solar/projects/PRJ-003/asbuilt/strings/{s1}/positions/3", headers=h).json()["removed"] == "SR-P003"
    r = place(s2, ["SR-P003"])
    assert r.status_code == 201 and r.json()["used"] is None
    f = client.get(f"{S}/solar/projects/PRJ-003/asbuilt.xlsx", headers=h)
    rows = list(load_workbook(io.BytesIO(f.content)).active.iter_rows(values_only=True))
    assert rows[0][:7] == ("Project code", "Inverter", "Inverter serial number", "MPPT", "String", "Position in string", "Module serial number")
    assert rows[1][2] == "SR-I001" and rows[1][6] == "SR-P001" and len(rows) == 7


def test_warranty_register_and_a_replacement_under_claim(client, panels):
    h = _h(client, "projects")
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    assert client.put(f"{S}/solar/projects/PRJ-003", headers=h, json={"commissioned_on": tomorrow}).status_code == 422
    on = (dt.date.today() - dt.timedelta(days=10)).isoformat()
    assert client.put(f"{S}/solar/projects/PRJ-003", headers=h, json={"commissioned_on": on}).status_code == 200
    reg = client.get(f"{S}/solar/warranty?project=PRJ-003", headers=h).json()
    rows = {r["serial"]: r for r in reg["rows"]}
    assert set(rows) == {"SR-P001", "SR-P002", "SR-P003", "SR-I001"}
    p1 = rows["SR-P001"]
    start = dt.date.fromisoformat(on)
    assert p1["starts_from"] == "commissioning" and p1["product_until"] == start.replace(year=start.year + 12).isoformat()
    assert p1["performance_until"] == start.replace(year=start.year + 30).isoformat() and p1["status"] == "active"
    assert rows["SR-I001"]["product_until"] == start.replace(year=start.year + 5).isoformat()
    # Claims: only on installed units; one open claim per unit; replacement must be at the site and the same kind.
    assert client.post(f"{S}/solar/claims", headers=h, json={"serial": "SR-P004", "fault": "Hot spot"}).status_code == 422
    r = client.post(f"{S}/solar/claims", headers=h, json={"serial": "SR-P001", "fault": "Hot spot on cell row 3, seen on IR scan"})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    assert client.post(f"{S}/solar/claims", headers=h, json={"serial": "SR-P001", "fault": "Again please"}).status_code == 409
    assert "not at PRJ-003" in client.post(f"{S}/solar/claims/{cid}", headers=h, json={"status": "replaced", "replacement": "SR-Q002"}).text
    assert "already installed" in client.post(f"{S}/solar/claims/{cid}", headers=h, json={"status": "replaced", "replacement": "SR-I001"}).text
    r = client.post(f"{S}/solar/claims/{cid}", headers=h, json={"status": "with_maker", "maker_ref": "ASPL-RMA-77"})
    assert r.status_code == 200
    r = client.post(f"{S}/solar/claims/{cid}", headers=h, json={"status": "replaced", "replacement": "SR-P004", "note": "Swapped on site"})
    assert r.status_code == 200, r.text
    lay = client.get(f"{S}/solar/projects/PRJ-003/asbuilt", headers=h).json()
    assert lay["inverters"][0]["strings"][0]["slots"][0]["serial"] == "SR-P004"
    reg = {r["serial"] for r in client.get(f"{S}/solar/warranty?project=PRJ-003", headers=h).json()["rows"]}
    assert "SR-P004" in reg and "SR-P001" not in reg
    card = client.get(f"{S}/solar/serials/sr-p001", headers=h).json()
    assert card["now_at"] == "replaced" and card["claims"][0]["status"] == "replaced" and card["flash"]["pmax"] == "546.200"
    card = client.get(f"{S}/solar/serials/SR-P004", headers=h).json()
    assert card["position"] == "INV-1 MPPT 1 string 1 position 1" and card["dcr"]["cert_no"] == "ASPL/DCR/2026/0451"
    assert client.post(f"{S}/solar/claims/{cid}", headers=h, json={"status": "closed", "note": "x"}).status_code == 409
    f = client.get(f"{S}/solar/warranty.xlsx?project=PRJ-003", headers=h)
    assert f.status_code == 200 and len(list(load_workbook(io.BytesIO(f.content)).active.iter_rows())) == 5


def test_people_without_access_cannot_change_solar_records(client, panels):
    sales = _h(client, "sales")
    assert client.put(f"{S}/solar/projects/PRJ-003", headers=sales, json={"scheme": "none"}).status_code == 403
    assert client.post(f"{S}/solar/projects/PRJ-003/asbuilt/layout", headers=sales, json={}).status_code == 403
    assert client.post(f"{S}/solar/flash-import", headers=sales, files=_file(_xlsx([["a", "b"]]))).status_code == 403
