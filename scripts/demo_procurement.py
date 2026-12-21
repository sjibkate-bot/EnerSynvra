"""Demo data for procurement: approved vendors and makes, materials lists on two projects, requests and purchase orders
at each stage of approval. Fictional companies, makes and people; rates are typical, not a quote."""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from enersynvra.platform.auth import Principal
from enersynvra.supply import procurement as proc
from enersynvra.supply import stores

PURCHASE, PURCHASE_HEAD, FINANCE_HEAD, CEO = "purchase@iniksa.com", "projects@iniksa.com", "finance@iniksa.com", "owner@iniksa.com"

def specimen_pdf(title: str, lines: list[str]) -> bytes:
    """A one-page PDF marked SPECIMEN, standing in for a scanned document in the demo."""
    def esc(t: str) -> str:
        return t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    body = ["BT /F1 22 Tf 60 760 Td (" + esc(title) + ") Tj ET", "BT /F1 40 Tf 1 0 0 1 150 420 Tm 0.85 g (SPECIMEN) Tj ET"]
    body += [f"BT /F1 12 Tf 60 {720 - 20 * i} Td ({esc(t)}) Tj ET" for i, t in enumerate(lines + ["Fictional demo document."])]
    stream = "\n".join(body).encode("latin-1")
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{x:010d} 00000 n \n".encode() for x in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


VENDORS: list[dict[str, Any]] = [
    {"name": "Suryadeep Modules Pvt Ltd", "contact_name": "Nikhil Shah", "phone": "98250 41188", "email": "sales@suryadeep.example",
     "address": "Plot 22, Sachin GIDC, Surat", "city": "Surat", "payment_days": 30,
     "supplies": [{"category": "module", "makes": ["Aditya Solar", "Bharat PV"], "lead_days": 21}], "approve": True,
     "charge_terms": [{"kind": "freight", "basis": "percent", "value": "1.5"}, {"kind": "insurance", "basis": "included"}],
     "gstin": "24AAKCS6614R1Z8", "payment_terms": "10% advance with the order; balance within 30 days of delivery and inspection.",
     "bank": ("Suryadeep Modules Pvt Ltd", "Kotak Mahindra Bank", "4511829930", "KKBK0002561", "Sachin, Surat")},
    {"name": "Konkan Cables and Wires", "contact_name": "Prakash Sawant", "phone": "98200 73314", "email": "orders@konkancables.example",
     "address": "Wagle Estate, Thane", "city": "Thane", "payment_days": 45,
     "supplies": [{"category": "cable", "makes": [], "lead_days": 7}], "approve": True,
     "charge_terms": [{"kind": "freight", "basis": "paid_by_us"}], "gstin": "27AAFFK2287P1Z3",
     "msme_category": "small", "udyam_number": "UDYAM-MH-33-0048812",
     "payment_terms": "Full payment within 45 days of delivery (MSME: small enterprise).",
     "bank": ("Konkan Cables and Wires", "Bank of Maharashtra", "60341127788", "MAHB0001187", "Wagle Estate, Thane")},
    {"name": "Shakti Mounting Structures", "contact_name": "Ganesh Pawar", "phone": "97650 22019", "email": "ganesh@shaktimounts.example",
     "address": "Ambad MIDC, Nashik", "city": "Nashik", "payment_days": 30,
     "supplies": [{"category": "structure", "makes": ["Shakti"], "lead_days": 10}], "approve": True,
     "charge_terms": [{"kind": "freight", "basis": "included"}, {"kind": "loading", "basis": "included"}], "gstin": "27AAQCS9931H1Z1",
     "msme_category": "medium", "udyam_number": "UDYAM-MH-20-0103345",
     "payment_terms": "20% advance with the order; balance within 30 days of each delivery.",
     "bank": ("Shakti Mounting Structures Pvt Ltd", "HDFC Bank", "50200041237718", "HDFC0000913", "Ambad, Nashik")},
    {"name": "Sahyadri Office Supplies", "contact_name": "Vaishali Kale", "phone": "98500 41762", "email": "orders@sahyadrioffice.example",
     "address": "Shop 4, Kothrud, Pune", "city": "Pune", "payment_days": 15,
     "supplies": [{"category": "consumable", "makes": [], "lead_days": 2}], "approve": True,
     "charge_terms": [{"kind": "freight", "basis": "included"}], "gstin": "27ABMPK4417C1Z6",
     "payment_terms": "Full payment within 15 days of delivery.",
     "bank": ("Sahyadri Office Supplies", "Cosmos Co-operative Bank", "0451002318874", "COSB0000045", "Kothrud, Pune")},
    {"name": "Patil Electricals", "contact_name": "Sachin Patil", "phone": "98220 64410", "email": "patil.electricals@example.com",
     "address": "Bhosari, Pune", "city": "Pune", "payment_days": 15,
     "supplies": [{"category": "service", "makes": []}, {"category": "bos", "makes": []}], "approve": True, "gstin": "27ABCPP4410D1Z6",
     "msme_category": "micro", "udyam_number": "UDYAM-MH-26-0071139",
     "payment_terms": "Running bills monthly against measured work; paid within 15 days of a correct bill (MSME: micro enterprise).",
     "bank": ("Patil Electricals", "Janata Sahakari Bank", "021120100004471", "JSBP0000021", "Bhosari, Pune")},
    {"name": "Deccan Power Electronics", "contact_name": "Farhan Qureshi", "phone": "99230 18877", "email": "farhan@deccanpe.example",
     "address": "Kharadi, Pune", "city": "Pune", "payment_days": 30,
     "supplies": [{"category": "inverter", "makes": ["Volta Grid", "Sunline"], "lead_days": 28}, {"category": "bos", "makes": [], "lead_days": 14}], "approve": True,
     "charge_terms": [{"kind": "freight", "basis": "amount", "value": "6000"}, {"kind": "insurance", "basis": "percent", "value": "0.5"}],
     "gstin": "27AAHCD5528K1ZQ", "payment_terms": "30% advance with the order; balance before dispatch.",
     "bank": ("Deccan Power Electronics Pvt Ltd", "ICICI Bank", "039805004417", "ICIC0000398", "Kharadi, Pune")},
    {"name": "Nashik Earthing Solutions", "contact_name": "Amol Jadhav", "phone": "98903 55120", "email": "",
     "address": "Satpur, Nashik", "city": "Nashik", "payment_days": 30, "gstin": "27AAKFN7741L1Z9",
     "supplies": [{"category": "bos", "makes": []}], "approve": False, "msme_category": "micro", "udyam_number": "UDYAM-MH-19-0220456",
     "bank": ("Nashik Earthing Solutions", "Saraswat Bank", "", "", "")},
]

# Bills of materials for two projects that were set up before quotations opened projects (so none came with one).
MATERIALS = {
    "PRJ-005": [("MOD-580", 690), ("INV-110", 3), ("STR-RCC", 400), ("CBL-DC4", 4800), ("CBL-AC", 160), ("DCDB", 3),
                ("ACDB", 1), ("EARTH-KIT", 8), ("LA", 2), ("MON-LOG", 1)],
    "PRJ-002": [("MOD-545", 331), ("INV-60", 3), ("STR-MS", 180), ("CBL-DC4", 2160), ("CBL-AC", 120), ("DCDB", 3),
                ("ACDB", 1), ("EARTH-KIT", 6), ("LA", 2), ("MON-LOG", 1)],
}


def _vendor_id(s: Session, name: str) -> str:
    return str(s.execute(text("SELECT id FROM vendors WHERE name = :n"), {"n": name}).scalar_one())


def _line(s: Session, code: str, item: str, qty: int, rate: str, make: str = "") -> dict[str, Any]:
    mid = s.execute(text("SELECT id FROM project_materials WHERE project_code = :c AND item_code = :i ORDER BY seq LIMIT 1"),
                    {"c": code, "i": item}).scalar_one()
    return {"material_id": str(mid), "qty": qty, "rate": rate, "make": make}


# HSN codes are typical headings for these goods, for the demo only; the company's CA confirms codes and rates.
ITEM_DETAILS = {
    "MOD-545": ("854143", "Aditya Solar, Bharat PV"), "MOD-580": ("854143", "Aditya Solar, Bharat PV"),
    "INV-60": ("850440", "Volta Grid, Sunline"), "INV-110": ("850440", "Volta Grid, Sunline"),
    "STR-RCC": ("730890", "Shakti"), "STR-MS": ("730890", "Shakti"), "CBL-DC4": ("854449", ""), "CBL-AC": ("854449", ""),
    "DCDB": ("853710", ""), "ACDB": ("853710", ""), "EARTH-KIT": ("853690", ""), "LA": ("853540", ""), "MON-LOG": ("903289", ""),
    "SVC-INSTALL": ("995461", ""), "INV-10": ("850440", "Volta Grid, Sunline"), "INV-30": ("850440", "Volta Grid, Sunline"),
    "STR-GM": ("730890", "Shakti"), "NET-METER": ("902830", ""),
}
NEW_ITEMS = [  # code, name, category, type, unit, cost, hsn, serials, reorder, lead days, makes
    ("PMP-CF-5", "Centrifugal pump, 5 HP, cast iron", "pump", "stock", "nos", "42000", "841370", True, "2", 21, "Kirloskar, CRI"),
    ("BLW-TL-10", "Twin lobe air blower, 10 HP", "blower", "stock", "nos", "168000", "841459", True, "0", 35, "Everest, Kay"),
    ("MEM-RO-8040", "RO membrane element, 8 inch, brackish water", "membrane", "stock", "nos", "38500", "842129", True, "4", 28, ""),
    ("TNK-FRP-5K", "FRP storage tank, 5,000 litres", "tank", "stock", "nos", "61000", "392510", False, "0", 14, ""),
    ("CHEM-ANTISC", "Antiscalant for RO, 25 kg can", "chemical", "consumable", "kg", "310", "382499", False, "0", 7, ""),
    ("MDA-SAND", "Graded silica sand filter media", "filter_media", "stock", "kg", "18", "250510", False, "500", 10, ""),
    ("ENC-MS-800", "MS panel enclosure 800 x 600 x 300, IP55", "enclosure", "stock", "nos", "14500", "853890", False, "2", 10, ""),
    ("MCCB-250", "MCCB 250 A, 4 pole, 36 kA", "switchgear", "stock", "nos", "21800", "853620", False, "3", 14, "L&T, Schneider"),
    ("PLC-CPU-14", "PLC CPU, 14 inputs and 10 outputs", "plc_drive", "stock", "nos", "28900", "853710", True, "1", 21, ""),
    # Water treatment: what the RO, STP and ETP templates are built from. Costs are indicative, for the demo only.
    ("PMP-HP-RO", "RO high pressure pump, multistage, 7.5 HP", "pump", "stock", "nos", "96000", "841370", True, "0", 28, "Grundfos, CRI"),
    ("PMP-DOSE", "Dosing pump, electronic, 6 lph", "dosing", "stock", "nos", "18500", "841381", True, "2", 14, "Milton Roy, E-Dose"),
    ("VSL-PV-8040", "Pressure vessel for 8 inch membranes, FRP, 4 elements", "tank", "stock", "nos", "52000", "392690", True, "0", 28, ""),
    ("VSL-MGF", "Multigrade filter vessel, FRP, with valves", "tank", "stock", "nos", "68000", "842121", False, "0", 21, ""),
    ("VSL-ACF", "Activated carbon filter vessel, FRP, with valves", "tank", "stock", "nos", "72000", "842121", False, "0", 21, ""),
    ("FLT-MICRON", "Micron cartridge filter housing, 5 micron", "piping", "stock", "nos", "14500", "842121", False, "2", 10, ""),
    ("MDA-CARBON", "Granular activated carbon", "filter_media", "stock", "kg", "160", "380210", False, "100", 14, ""),
    ("MDA-MBBR", "MBBR bio-media, polypropylene", "filter_media", "stock", "m³", "26000", "392690", False, "0", 21, ""),
    ("DIF-FINE", "Fine bubble membrane diffuser, 9 inch", "piping", "stock", "nos", "1450", "842199", False, "20", 14, ""),
    ("MDA-TUBE", "Tube settler media, PVC", "filter_media", "stock", "m³", "11500", "392690", False, "0", 14, ""),
    ("PIPE-UPVC", "UPVC piping, valves and fittings, per m³/h of plant", "piping", "stock", "set", "9500", "391723", False, "0", 7, "Supreme, Astral"),
    ("INS-FLOW", "Electromagnetic flow meter", "instrument", "stock", "nos", "38000", "902610", True, "0", 21, "Krohne, Endress+Hauser"),
    ("INS-PH", "Online pH and TDS analyser", "instrument", "stock", "nos", "42000", "902780", True, "0", 21, ""),
    ("PNL-WTP", "Plant control panel with PLC and starters", "switchgear", "stock", "nos", "185000", "853710", True, "0", 28, ""),
    ("CHEM-HYPO", "Sodium hypochlorite, 50 kg carboy", "chemical", "consumable", "kg", "28", "282890", False, "0", 5, ""),
    ("CHEM-PAC", "Poly aluminium chloride (coagulant)", "chemical", "consumable", "kg", "55", "382499", False, "0", 7, ""),
    ("SVC-WTP-EREC", "Erection, testing and commissioning of the plant", "service", "service", "KLD", "2200", "995461", False, "0", 0, ""),
    ("SVC-CIVIL", "Civil works: tanks, foundations and sludge drying beds", "service", "service", "m³", "8500", "995421", False, "0", 0, ""),
    # Control panels
    ("CTR-CONT-32", "Power contactor, 32 A, 3 pole", "control", "stock", "nos", "2650", "853649", False, "10", 7, "Siemens, L&T"),
    ("CTR-OLR", "Thermal overload relay", "control", "stock", "nos", "1850", "853649", False, "10", 7, "Siemens, L&T"),
    ("SWG-MCB-3P", "MCB 32 A, 3 pole, C curve", "switchgear", "stock", "nos", "1450", "853620", False, "20", 7, "Schneider, Havells"),
    ("CTR-WIRE", "Control wiring, lugs and ferrules set", "consumable", "consumable", "set", "3200", "854449", False, "0", 3, ""),
]


def enrich_items(s: Session) -> None:
    import json as _json
    for code, (hsn, makes) in ITEM_DETAILS.items():
        s.execute(text("UPDATE items SET hsn = :h, makes = CAST(:m AS jsonb) WHERE code = :c"),
                  {"h": hsn, "m": _json.dumps([m.strip() for m in makes.split(",") if m.strip()]), "c": code})
    s.execute(text("UPDATE items SET item_type = 'service' WHERE category = 'service'"))
    s.execute(text("UPDATE items SET serial_tracked = true WHERE category IN ('inverter', 'battery')"))
    s.execute(text("UPDATE items SET purchase_unit = 'drum', purchase_factor = 100 WHERE code IN ('CBL-DC4', 'CBL-AC')"))
    s.execute(text("UPDATE items SET reorder_level = 50, lead_time_days = 10 WHERE code = 'STR-RCC'"))
    s.execute(text("UPDATE items SET lead_time_days = 21 WHERE category IN ('module', 'inverter')"))
    from enersynvra.supply import items as im
    for code, name, cat, typ, unit, cost, hsn, serial, reorder, lead, makes in NEW_ITEMS:
        im.create(s, {"code": code, "name": name, "category": cat, "item_type": typ, "unit": unit, "unit_cost": cost, "hsn": hsn,
                      "gst_rate": "18", "serial_tracked": serial, "reorder_level": reorder, "lead_time_days": lead, "makes": makes},
                  PURCHASE)


def seed_procurement(s: Session) -> None:
    enrich_items(s)
    for v in VENDORS:
        vid = s.execute(text("SELECT id FROM vendors WHERE name = :n"), {"n": v["name"]}).scalar()
        body = {k: v.get(k) for k in ("name", "contact_name", "phone", "email", "address", "city", "payment_days", "supplies", "gstin",
                                      "msme_category", "udyam_number", "payment_terms", "charge_terms")}
        name, bank, acc, ifsc, branch = v["bank"]
        body.update({"bank_account_name": name, "bank_name": bank, "bank_account_number": acc, "bank_ifsc": ifsc, "bank_branch": branch})
        out = proc.save_vendor(s, vid, body, PURCHASE)
        docs = [("pan_card", "PAN card.pdf", ["Permanent Account Number", out["pan"] or ""])] if out["pan"] else []
        if out["gstin"]:
            docs.append(("gst_certificate", "GST registration certificate.pdf", ["Form GST REG-06", f"GSTIN {out['gstin']}", out["name"]]))
        if acc:
            docs.append(("cancelled_cheque", "Cancelled cheque.pdf", [bank, f"A/c {acc}  IFSC {ifsc}", "CANCELLED"]))
        if out["udyam_number"] and v["approve"]:
            docs.append(("msme_certificate", "Udyam registration certificate.pdf", [out["udyam_number"], f"Enterprise type: {out['msme_label']}"]))
        for cat, fname, lines in docs:
            proc.attach_document(s, out["id"], cat, fname, specimen_pdf(proc.DOC_LABELS[cat], lines), PURCHASE, "Rohan Desai")
        if v["approve"]:
            proc.approve_vendor(s, out["id"], PURCHASE_HEAD)

    items = {r.code: r for r in s.execute(text("SELECT code, name, category, unit, unit_cost FROM items"))}
    for code, lines in MATERIALS.items():
        proc.add_materials(s, code, [{"item_code": i, "name": items[i].name, "category": items[i].category, "unit": items[i].unit,
                                      "qty": q, "budget_rate": items[i].unit_cost} for i, q in lines], "bom", PURCHASE)

    # Requests for more than the bill of materials: one approved (its cable is now on the list), one waiting.
    proc.raise_request(s, "PRJ-005", {"reason": "East block strings run longer than the layout assumed; site measured the extra DC cable.",
                                      "lines": [{"item_code": "CBL-DC4", "qty": 600}]}, PURCHASE)
    rid = s.execute(text("SELECT id FROM material_requests WHERE number = 'MR-0001'")).scalar_one()
    proc.decide_request(s, rid, PURCHASE_HEAD, True, "Measured on site; fine.")
    proc.raise_request(s, "PRJ-005", {"reason": "Customer asked for a third lightning arrester to cover the water tank on the roof.",
                                      "lines": [{"item_code": "LA", "qty": 1}]}, PURCHASE)

    in_10 = (dt.date.today() + dt.timedelta(days=10)).isoformat()
    in_21 = (dt.date.today() + dt.timedelta(days=21)).isoformat()
    # PO-0001: structure, approved by all three.
    o1 = proc.create_order(s, "PRJ-005", {"vendor_id": _vendor_id(s, "Shakti Mounting Structures"), "delivery_date": in_10,
                                          "lines": [_line(s, "PRJ-005", "STR-RCC", 400, "4100", "Shakti")],
                                          "note": "Rate held from the Kaveri order; delivery in two lots."}, PURCHASE)
    proc.submit_order(s, o1["id"], PURCHASE)
    proc.decide_order(s, o1["id"], PURCHASE_HEAD, True, "Rate below budget.")
    proc.decide_order(s, o1["id"], FINANCE_HEAD, True, "")
    proc.decide_order(s, o1["id"], CEO, True, "Go ahead.")
    # PO-0002: inverters, approved by the Purchase head, waiting for the Finance head.
    o2 = proc.create_order(s, "PRJ-005", {"vendor_id": _vendor_id(s, "Deccan Power Electronics"), "delivery_date": in_21,
                                          "lines": [_line(s, "PRJ-005", "INV-110", 3, "305000", "Volta Grid")],
                                          "note": "Volta Grid matches the design; five-year warranty extension included."}, PURCHASE)
    proc.submit_order(s, o2["id"], PURCHASE)
    proc.decide_order(s, o2["id"], PURCHASE_HEAD, True, "Checked against the datasheet.")
    # PO-0003: modules above the budgeted rate, waiting for the Purchase head.
    o3 = proc.create_order(s, "PRJ-005", {"vendor_id": _vendor_id(s, "Suryadeep Modules Pvt Ltd"), "delivery_date": in_21,
                                          "lines": [_line(s, "PRJ-005", "MOD-580", 690, "15600", "Aditya Solar")],
                                          "note": "Module prices rose ₹200 a panel since the quote; only lot available for January delivery."},
                           PURCHASE)
    proc.submit_order(s, o3["id"], PURCHASE)
    # PO-0004: cables, a draft still being put together.
    proc.create_order(s, "PRJ-005", {"vendor_id": _vendor_id(s, "Konkan Cables and Wires"),
                                     "lines": [_line(s, "PRJ-005", "CBL-DC4", 4800, "61", "Polycab")]}, PURCHASE)


def seed_receiving(s: Session) -> None:
    """PO-0001 (mounting structure) delivered in two lots: one to site, one to the store with some rejected. One bill
    matches and goes to Finance; one bills above the order rate and is held for the Finance head. Part of the store's
    stock is issued to the project."""
    from enersynvra.api.finance import _poster

    tid = s.execute(text("SELECT current_setting('app.tenant_id')")).scalar_one()

    def who(email: str) -> Any:
        r = s.execute(text("SELECT id, email, full_name, role FROM users WHERE email = :e"), {"e": email}).one()
        return _poster(s, Principal(r[0], tid, r[1], r[2], r[3]))

    oid = s.execute(text("SELECT id FROM purchase_orders WHERE number = 'PO-0001'")).scalar_one()
    o = s.execute(text("SELECT lines FROM purchase_orders WHERE id = :i"), {"i": oid}).scalar_one()
    mid = o[0]["material_id"]
    today = dt.date.today().isoformat()
    site, finance = who(PURCHASE_HEAD), who(FINANCE_HEAD)
    stores.record_receipt(s, site, oid, {"location": "site", "received_on": today, "challan_no": "SMS/DC/1182", "vehicle_no": "MH15 GV 4410",
                                         "lines": [{"material_id": mid, "received": 250}],
                                         "note": "First lot unloaded at the foundry shed; checked against the drawing."}, PURCHASE_HEAD)
    stores.record_receipt(s, who(PURCHASE), oid, {"location": "store", "received_on": today, "challan_no": "SMS/DC/1190",
                                                  "lines": [{"material_id": mid, "received": 150, "rejected": 10,
                                                             "reject_reason": "Ten purlins bent in transit; returned on the same truck"}]},
                          PURCHASE)
    stores.match_bill(s, finance, oid, {"reference": "SMS/2026-27/0412", "bill_date": today, "taxable": "1025000", "gst_rate": "18",
                                        "lines": [{"material_id": mid, "qty": 250, "rate": "4100"}]}, FINANCE_HEAD)
    stores.match_bill(s, finance, oid, {"reference": "SMS/2026-27/0431", "bill_date": today, "taxable": "581000", "gst_rate": "18",
                                        "lines": [{"material_id": mid, "qty": 140, "rate": "4150"}]}, FINANCE_HEAD)
    stores.issue(s, who(PURCHASE), {"project": "PRJ-005", "issued_on": today, "note": "Second lot to site for the east block",
                                    "lines": [{"item_code": "STR-RCC", "qty": 100}]}, PURCHASE)


def seed_general(s: Session) -> None:
    """Purchases not for a project: drinking water and paper for the head office (approved, ordered, received) and a request
    for an insulation tester for the service team (waiting for the Purchase head)."""
    from enersynvra.api.finance import _poster
    from enersynvra.supply import general

    tid = s.execute(text("SELECT current_setting('app.tenant_id')")).scalar_one()

    def who(email: str) -> Any:
        r = s.execute(text("SELECT id, email, full_name, role FROM users WHERE email = :e"), {"e": email}).one()
        return _poster(s, Principal(r[0], tid, r[1], r[2], r[3]))

    today = dt.date.today().isoformat()
    water = [{"name": "Drinking water, 20 litre can", "unit": "can", "qty": 40, "rate": "40", "gst_rate": "18", "hsn": "2201"},
             {"name": "A4 paper, 75 gsm, 500 sheets", "unit": "ream", "qty": 20, "rate": "290", "gst_rate": "12", "hsn": "4802"}]
    req = general.raise_request(s, {"charge_to": "overhead", "cost_centre": "Head office", "lines": water,
                                    "reason": "Drinking water and printer paper for the head office for January."}, "service@iniksa.com")
    proc.decide_request(s, req["id"], PURCHASE_HEAD, True, "")
    vid = s.execute(text("SELECT id FROM vendors WHERE name = 'Sahyadri Office Supplies'")).scalar_one()
    o = general.create_order(s, {"request_id": req["id"], "vendor_id": str(vid), "note": "Usual monthly order; same rates as December.",
                                 "lines": [{**water[0], "rate": "38"}, {**water[1], "rate": "285"}]}, PURCHASE)
    proc.submit_order(s, o["id"], PURCHASE)
    for approver in (PURCHASE_HEAD, FINANCE_HEAD, "owner@iniksa.com"):
        proc.decide_order(s, o["id"], approver, True, "")
    stores.record_receipt(s, who(PURCHASE), o["id"], {"received_on": today, "challan_no": "SOS/2612/088",
                                                      "lines": [{"material_id": x["material_id"], "received": x["qty"]} for x in o["lines"]]},
                          PURCHASE)
    general.raise_request(s, {"charge_to": "asset", "cost_centre": "Service and O&M",
                              "reason": "The service team's insulation tester failed calibration; needed for AMC visits.",
                              "lines": [{"name": "Insulation resistance tester, 5 kV", "unit": "nos", "qty": 1, "rate": "48000",
                                         "gst_rate": "18", "hsn": "9030"}]}, "service@iniksa.com")


def seed_work_orders(s: Session) -> None:
    """A work order for installing PRJ-002 with Patil Electricals: approved, one measurement certified and billed with
    retention held, and a second measurement waiting to be certified."""
    from enersynvra.api.finance import _poster
    from enersynvra.supply import workorders

    tid = s.execute(text("SELECT current_setting('app.tenant_id')")).scalar_one()
    r = s.execute(text("SELECT id, email, full_name, role FROM users WHERE email = :e"), {"e": FINANCE_HEAD}).one()
    finance = _poster(s, Principal(r[0], tid, r[1], r[2], r[3]))
    vid = s.execute(text("SELECT id FROM vendors WHERE name = 'Patil Electricals'")).scalar_one()
    today = dt.date.today()
    w = workorders.create(s, "PRJ-002", {
        "title": "Installation, cabling and commissioning of the rooftop plant", "vendor_id": str(vid), "retention_pct": "10",
        "scope": "Structure and module installation, DC and AC cabling with terminations, earthing, and testing with our engineer. "
                 "Our material; the subcontractor's labour, tools and safety equipment.",
        "start_on": (today - dt.timedelta(days=20)).isoformat(), "finish_on": (today + dt.timedelta(days=40)).isoformat(),
        "lines": [{"description": "Structure and module installation", "unit": "kWp", "qty": 180, "rate": "1800", "sac": "995461"},
                  {"description": "AC cable laying and termination", "unit": "m", "qty": 120, "rate": "150", "sac": "995461"},
                  {"description": "Testing and commissioning with our engineer", "unit": "lump sum", "qty": 1, "rate": "25000", "sac": "998719"}],
        "terms": "Running bills against measured work certified by our site engineer. 10% retention released after handover."}, PURCHASE)
    workorders.submit(s, w["id"], PURCHASE)
    for approver in (PURCHASE_HEAD, FINANCE_HEAD, "owner@iniksa.com"):
        workorders.decide(s, w["id"], approver, True, "")
    install = w["lines"][0]["id"]
    d = workorders.measure(s, w["id"], {"measured_on": (today - dt.timedelta(days=6)).isoformat(), "note": "Blocks A and B",
                                        "lines": [{"line_id": install, "qty": 60}]}, PURCHASE)
    workorders.certify(s, d["measurements"][0]["id"], PURCHASE_HEAD, True, "")
    workorders.bill(s, finance, w["id"], {"measurement_ids": [d["measurements"][0]["id"]], "reference": "PE/RA-01",
                                          "bill_date": (today - dt.timedelta(days=3)).isoformat()}, FINANCE_HEAD)
    workorders.measure(s, w["id"], {"measured_on": today.isoformat(), "note": "Block C",
                                    "lines": [{"line_id": install, "qty": 45}, {"line_id": w["lines"][1]["id"], "qty": 40}]}, PURCHASE)
