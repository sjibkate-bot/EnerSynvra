"""Procurement: approved vendors and makes, materials lists, requests for more, and purchase orders approved in a chain."""

from __future__ import annotations

from decimal import Decimal

import pytest

from .conftest import POSTGRES, login

pytestmark = pytest.mark.skipif(not POSTGRES, reason="needs PostgreSQL")
P = "/api/supply"


PDF = b"%PDF-1.4\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n"
BANK = {"bank_account_name": "Vidarbha Solar Traders", "bank_name": "State Bank of India", "bank_account_number": "30219874561",
        "bank_ifsc": "SBIN0001234", "bank_branch": "Sitabuldi, Nagpur"}


def _upload(client, h, vid, category):
    return client.post(f"/api/records/vendor/{vid}/attachments", headers=h, data={"category": category},
                       files={"file": (f"{category}.pdf", PDF, "application/pdf")})


def _vendor(client, h, name):
    return next(v for v in client.get(f"{P}/vendors", headers=h).json()["vendors"] if v["name"] == name)


def _material(client, h, code, item):
    return next(m for m in client.get(f"{P}/projects/{code}", headers=h).json()["materials"] if m["item_code"] == item)


def test_vendors_makes_and_approval(client):
    rohan, meera = login(client, "purchase@iniksa.com"), login(client, "projects@iniksa.com")
    data = client.get(f"{P}/vendors", headers=rohan).json()
    assert data["approver"] == "Purchase head" and not data["can_approve"]
    assert client.get(f"{P}/vendors", headers=meera).json()["can_approve"]
    new = {"name": "Vidarbha Solar Traders", "city": "Nagpur", "contact_name": "Ravi Kale", "phone": "98220 11111", "pan": "AAKFV1234Q",
           "supplies": [{"category": "module", "makes": ["Aditya Solar", "aditya solar", " Bharat PV "]}], **BANK}
    r = client.post(f"{P}/vendors", headers=rohan, json=new)
    assert r.status_code == 201 and r.json()["supplies"][0]["makes"] == ["Aditya Solar", "Bharat PV"] and not r.json()["approved"]
    vid = r.json()["id"]
    assert client.post(f"{P}/vendors", headers=rohan, json=new).status_code == 409
    assert client.post(f"{P}/vendors", headers=rohan, json={**new, "name": "No supplies", "supplies": []}).status_code == 422
    assert client.post(f"{P}/vendors/{vid}/approve", headers=rohan).status_code == 403
    r = client.post(f"{P}/vendors/{vid}/approve", headers=meera)
    assert r.status_code == 422 and "PAN card" in r.text and "Cancelled cheque" in r.text
    for cat in ("pan_card", "cancelled_cheque"):
        assert _upload(client, rohan, vid, cat).status_code == 201
    assert client.post(f"{P}/vendors/{vid}/approve", headers=meera).json()["approved"]
    # Contact details can change freely; what the vendor is approved for cannot change without approval again.
    r = client.put(f"{P}/vendors/{vid}", headers=rohan, json={**new, "phone": "98220 22222"})
    assert r.json()["approved"] and not r.json()["approval_reset"]
    r = client.put(f"{P}/vendors/{vid}", headers=rohan, json={**new, "supplies": [{"category": "module", "makes": ["Bharat PV", "Nova"]}]})
    assert not r.json()["approved"] and r.json()["approval_reset"]
    # An unapproved vendor cannot be ordered from.
    line = _material(client, rohan, "PRJ-002", "MOD-545")
    r = client.post(f"{P}/projects/PRJ-002/orders", headers=rohan,
                    json={"vendor_id": vid, "lines": [{"material_id": line["id"], "qty": 10, "rate": "13800", "make": "Nova"}]})
    assert r.status_code == 422 and "not an approved vendor" in r.text


def test_order_chain_return_and_commit(client):
    rohan, meera, amit, suresh = (login(client, e) for e in
                                  ("purchase@iniksa.com", "projects@iniksa.com", "finance@iniksa.com", "owner@iniksa.com"))
    deccan = _vendor(client, rohan, "Deccan Power Electronics")
    inv = _material(client, rohan, "PRJ-002", "INV-60")
    assert inv["qty"] == "3" and inv["left"] == "3"

    def order(**over):
        line = {"material_id": inv["id"], "qty": 3, "rate": "190000", "make": "Volta Grid", **over}
        return client.post(f"{P}/projects/PRJ-002/orders", headers=rohan, json={"vendor_id": deccan["id"], "lines": [line], "charges": []})

    assert order(make="Unknown Brand").status_code == 422
    assert "only 3" in order(qty=4).text
    shakti = _vendor(client, rohan, "Shakti Mounting Structures")
    r = client.post(f"{P}/projects/PRJ-002/orders", headers=rohan,
                    json={"vendor_id": shakti["id"], "lines": [{"material_id": inv["id"], "qty": 1, "rate": "1", "make": "Shakti"}]})
    assert r.status_code == 422 and "not approved to supply inverters" in r.text
    r = order()
    assert r.status_code == 201
    o = r.json()
    assert o["status"] == "draft" and o["taxable"] == "570000.00" and o["gst"] == "102600.00" and o["total"] == "672600.00"
    oid = o["id"]
    # The draft reserves its quantity: a second order cannot take the same inverters.
    assert "only 0" in order(qty=1).text
    r = client.put(f"{P}/orders/{oid}", headers=rohan, json={"lines": [{"material_id": inv["id"], "qty": 3, "rate": "195000", "make": "Sunline"}]})
    assert r.json()["taxable"] == "585000.00" and r.json()["budget"]["over_lines"][0]["over_by"] == "9000.00"

    r = client.post(f"{P}/orders/{oid}/submit", headers=rohan).json()
    assert r["status"] == "pending_approval" and [s["duty"] for s in r["approval"]["steps"]] == ["purchase_head", "finance_head", "ceo"]
    assert client.put(f"{P}/orders/{oid}", headers=rohan, json={"lines": r["lines"]}).status_code == 409
    assert client.post(f"{P}/orders/{oid}/decision", headers=amit, json={"approve": True}).status_code == 403   # not his step yet
    assert client.post(f"{P}/orders/{oid}/decision", headers=rohan, json={"approve": True}).status_code == 403
    assert client.post(f"{P}/orders/{oid}/decision", headers=meera, json={"approve": True}).json()["approval"]["current"] == "finance_head"
    inbox = client.get("/api/approvals", headers=amit).json()
    assert any(x["number"] == r["number"] for x in inbox["orders"])
    assert client.post(f"{P}/orders/{oid}/decision", headers=amit, json={"approve": False, "note": "no"}).status_code == 422
    r = client.post(f"{P}/orders/{oid}/decision", headers=amit, json={"approve": False, "note": "Get a second quote for Sunline."}).json()
    assert r["status"] == "draft" and r["return_note"].startswith("Finance head")

    before = client.get(f"{P}/projects/PRJ-002", headers=rohan).json()["money"]
    client.put(f"{P}/orders/{oid}", headers=rohan, json={"lines": [{"material_id": inv["id"], "qty": 3, "rate": "188000", "make": "Volta Grid"}]})
    r = client.post(f"{P}/orders/{oid}/submit", headers=rohan).json()
    assert all(s["status"] == "pending" for s in r["approval"]["steps"])          # a new round starts from the top
    for who in (meera, amit, suresh):
        r = client.post(f"{P}/orders/{oid}/decision", headers=who, json={"approve": True}).json()
    assert r["status"] == "approved" and r["approved_at"]
    after = client.get(f"{P}/projects/PRJ-002", headers=rohan).json()
    assert Decimal(after["money"]["committed"]) - Decimal(before["committed"]) == Decimal("564000")
    assert next(m for m in after["materials"] if m["id"] == inv["id"])["ordered"] == "3"
    assert client.put(f"{P}/orders/{oid}", headers=rohan, json={"note": "x"}).status_code == 409
    assert client.post(f"{P}/orders/{oid}/cancel", headers=rohan).status_code == 409
    assert client.get(f"{P}/orders/{oid}/print", headers=rohan).json()["vendor"]["name"] == "Deccan Power Electronics"


def test_submitter_cannot_hold_a_step_and_drafts_cancel(client):
    meera = login(client, "projects@iniksa.com")
    konkan = _vendor(client, meera, "Konkan Cables and Wires")
    cable = _material(client, meera, "PRJ-002", "CBL-AC")
    r = client.post(f"{P}/projects/PRJ-002/orders", headers=meera,
                    json={"vendor_id": konkan["id"], "lines": [{"material_id": cable["id"], "qty": 120, "rate": "960", "make": "Polycab"}]})
    oid = r.json()["id"]
    r = client.post(f"{P}/orders/{oid}/submit", headers=meera)
    assert r.status_code == 422 and "different person other than you" in r.text
    assert client.post(f"{P}/orders/{oid}/cancel", headers=meera).json()["status"] == "cancelled"
    assert _material(client, meera, "PRJ-002", "CBL-AC")["left"] == "120"


def test_requests_add_to_the_materials_list(client):
    rohan, meera, arjun = login(client, "purchase@iniksa.com"), login(client, "projects@iniksa.com"), login(client, "service@iniksa.com")
    body = {"reason": "Second inverter room needs its own earthing pits.", "lines": [{"item_code": "EARTH-KIT", "qty": 2}]}
    assert client.post(f"{P}/projects/PRJ-002/requests", headers=arjun, json=body).status_code == 403   # service: view only
    assert client.post(f"{P}/projects/PRJ-002/requests", headers=rohan, json={**body, "reason": "x"}).status_code == 422
    assert client.post(f"{P}/projects/PRJ-002/requests", headers=rohan, json={**body, "lines": [{"item_code": "NOPE", "qty": 1}]}).status_code == 422
    r = client.post(f"{P}/projects/PRJ-002/requests", headers=rohan, json=body)
    assert r.status_code == 201
    req = next(x for x in r.json()["requests"] if x["status"] == "pending")
    assert req["value"] == "15000.00"
    assert client.post(f"{P}/requests/{req['id']}/decision", headers=rohan, json={"approve": True}).status_code == 403
    assert any(x["id"] == req["id"] for x in client.get("/api/approvals", headers=meera).json()["requests"])
    r = client.post(f"{P}/requests/{req['id']}/decision", headers=meera, json={"approve": True, "note": ""}).json()
    added = [m for m in r["materials"] if m["source"] == "request" and m["request_number"] == req["number"]]
    assert len(added) == 1 and added[0]["qty"] == "2" and added[0]["left"] == "2"
    assert client.post(f"{P}/requests/{req['id']}/decision", headers=meera, json={"approve": True}).status_code == 409
    r = client.post(f"{P}/projects/PRJ-002/requests", headers=rohan, json=body).json()
    other = next(x for x in r["requests"] if x["status"] == "pending")
    assert client.post(f"{P}/requests/{other['id']}/withdraw", headers=meera).status_code == 403
    assert client.post(f"{P}/requests/{other['id']}/withdraw", headers=rohan).status_code == 200


def test_access_isolation_and_policy(client):
    sales, arjun, admin = login(client, "sales@iniksa.com"), login(client, "service@iniksa.com"), login(client, "demo@iniksa.com")
    assert client.get(f"{P}/overview", headers=sales).status_code == 403
    assert client.get(f"{P}/overview", headers=arjun).status_code == 200
    po = next(o for o in client.get(f"{P}/overview", headers=arjun).json()["orders"] if o["number"] == "PO-0001")
    assert client.post(f"{P}/orders/{po['id']}/cancel", headers=arjun).status_code == 403
    other = login(client, "other@example.com")
    assert client.get(f"{P}/orders/{po['id']}", headers=other).status_code == 404
    assert client.get(f"{P}/projects/PRJ-005", headers=other).status_code == 404
    pol = client.get(f"{P}/policy", headers=admin).json()
    assert pol["steps"] == ["purchase_head", "finance_head", "ceo"]
    assert client.put(f"{P}/policy", headers=admin, json={**pol, "steps": []}).status_code == 422
    assert client.put(f"{P}/policy", headers=arjun, json=pol).status_code == 403
    r = client.put(f"{P}/policy", headers=admin, json={**pol, "steps": ["purchase_head", "finance_head"]}).json()
    assert r["status"] == "pending"          # a CEO is assigned, so the change waits for the CEO
    suresh = login(client, "owner@iniksa.com")
    change = next(c for c in client.get("/api/approvals", headers=suresh).json()["changes"] if c["area"] == "procurement")
    assert client.post(f"/api/approvals/changes/{change['id']}/reject", headers=suresh, json={"note": "Keep all three for now."}).status_code == 200
    assert client.get(f"{P}/policy", headers=admin).json()["steps"] == ["purchase_head", "finance_head", "ceo"]


def test_vendor_onboarding_details_documents_and_terms(client):
    rohan, meera, arjun, amit = (login(client, e) for e in
                                 ("purchase@iniksa.com", "projects@iniksa.com", "service@iniksa.com", "finance@iniksa.com"))
    base = {"name": "Godavari Fasteners", "city": "Nanded", "supplies": [{"category": "structure", "makes": []}], "payment_days": 30, **BANK}
    bad = [({"pan": "ABC"}, "PAN does not look right"), ({"gstin": "27AAKFV1234Q1Z5", "pan": "AAKFX1234Q"}, "does not match"),
           ({"bank_ifsc": "SBIN1234"}, "IFSC"), ({"bank_account_number": "12AB"}, "digits"),
           ({"udyam_number": "UDYAM-MH-26-0012345"}, "MSME category"),
           ({"msme_category": "micro", "udyam_number": "UDYAM-MH-26-0012345", "payment_days": 60}, "within 45 days")]
    for extra, text in bad:
        r = client.post(f"{P}/vendors", headers=rohan, json={**base, **extra})
        assert r.status_code == 422 and text in r.text, (extra, r.text)
    # A trader registered as micro is not covered by the 45-day rule; a medium enterprise is not either.
    assert client.post(f"{P}/vendors", headers=rohan, json={**base, "name": "Trader Co", "msme_category": "micro",
                       "udyam_number": "UDYAM-MH-26-0012346", "msme_trader": True, "payment_days": 60}).status_code == 201
    r = client.post(f"{P}/vendors", headers=rohan, json={**base, "gstin": "27AAKFG4410M1ZX", "msme_category": "small",
                                                       "udyam_number": "UDYAM-MH-26-0099881",
                                                       "payment_terms": "Full payment within 30 days of delivery."})
    assert r.status_code == 201
    v = r.json()
    assert v["pan"] == "AAKFG4410M" and v["msme_protected"] and v["bank"]["account_number"] == "30219874561"
    assert {d["category"] for d in v["documents"] if d["required"]} == {"gst_certificate", "pan_card", "cancelled_cheque", "msme_certificate"}
    vid = v["id"]
    # Vendor documents only on vendors; lead documents not on vendors.
    assert _upload(client, rohan, vid, "electricity_bill").status_code == 422
    lead = client.get("/api/crm/leads", headers=login(client, "sales@iniksa.com")).json()
    lid = (lead["leads"] if isinstance(lead, dict) else lead)[0]["id"]
    assert client.post(f"/api/records/lead/{lid}/attachments", headers=login(client, "sales@iniksa.com"), data={"category": "pan_card"},
                       files={"file": ("p.pdf", PDF, "application/pdf")}).status_code == 422
    assert _upload(client, arjun, vid, "pan_card").status_code == 403           # service: view only
    for cat in ("gst_certificate", "pan_card", "cancelled_cheque"):
        _upload(client, rohan, vid, cat)
    r = client.post(f"{P}/vendors/{vid}/approve", headers=meera)
    assert r.status_code == 422 and "Udyam" in r.text
    _upload(client, rohan, vid, "msme_certificate")
    assert client.post(f"{P}/vendors/{vid}/approve", headers=meera).json()["missing"] == []
    # Bank account in full for Purchase and Finance; masked for others.
    assert client.get(f"{P}/vendors/{vid}", headers=amit).json()["bank"]["account_number"] == "30219874561"
    masked = client.get(f"{P}/vendors/{vid}", headers=arjun).json()["bank"]
    assert masked["account_number"] == "•••• 4561" and masked["masked"]
    # Saving with the masked number keeps the stored one and the approval; a new account needs approval again.
    full = client.get(f"{P}/vendors/{vid}", headers=rohan).json()
    keep = {**base, "gstin": "27AAKFG4410M1ZX", "msme_category": "small", "udyam_number": "UDYAM-MH-26-0099881",
            "payment_terms": full["payment_terms"], "bank_account_number": "•••• 4561", "phone": "98000 00000"}
    assert client.put(f"{P}/vendors/{vid}", headers=rohan, json=keep).json()["approved"]
    r = client.put(f"{P}/vendors/{vid}", headers=rohan, json={**keep, "bank_account_number": "30219874999"}).json()
    assert not r["approved"] and r["reset_because"] == ["bank account"]
    client.post(f"{P}/vendors/{vid}/approve", headers=meera)

    # The vendor's payment terms come onto a new order; a different vendor brings its own; MSME limit holds on the order.
    mat = _material(client, rohan, "PRJ-002", "STR-MS")
    r = client.post(f"{P}/projects/PRJ-002/orders", headers=rohan, json={"vendor_id": vid, "lines": [{"material_id": mat["id"], "qty": 10, "rate": "2100"}]})
    assert r.status_code == 422 and "approved makes for this item are Shakti" in r.text      # item master's approved makes
    r = client.post(f"{P}/projects/PRJ-002/orders", headers=rohan, json={"vendor_id": vid, "lines": [{"material_id": mat["id"], "qty": 10, "rate": "2100", "make": "Shakti"}]})
    o = r.json()
    assert o["payment_terms"] == "Full payment within 30 days of delivery." and o["payment_days"] == 30
    r = client.put(f"{P}/orders/{o['id']}", headers=rohan, json={"payment_days": 60})
    assert r.status_code == 422 and "45 days" in r.text
    shakti = _vendor(client, rohan, "Shakti Mounting Structures")
    r = client.put(f"{P}/orders/{o['id']}", headers=rohan, json={"vendor_id": shakti["id"], "lines": [{"material_id": mat["id"], "qty": 10, "rate": "2100", "make": "Shakti"}]}).json()
    assert r["payment_terms"].startswith("20% advance") and r["vendor"]["name"] == "Shakti Mounting Structures"
    r = client.put(f"{P}/orders/{o['id']}", headers=rohan, json={"payment_terms": "Paid on delivery.", "payment_days": 0}).json()
    assert r["payment_terms"] == "Paid on delivery." and r["payment_days"] == 0
    client.post(f"{P}/orders/{o['id']}/cancel", headers=rohan)


def _approved_order(client, item, vendor, qty, rate, make=""):
    rohan, meera, amit, suresh = (login(client, e) for e in
                                  ("purchase@iniksa.com", "projects@iniksa.com", "finance@iniksa.com", "owner@iniksa.com"))
    mat = _material(client, rohan, "PRJ-002", item)
    v = _vendor(client, rohan, vendor)
    o = client.post(f"{P}/projects/PRJ-002/orders", headers=rohan,
                    json={"vendor_id": v["id"], "lines": [{"material_id": mat["id"], "qty": qty, "rate": rate, "make": make}]}).json()
    client.post(f"{P}/orders/{o['id']}/submit", headers=rohan)
    for h in (meera, amit, suresh):
        client.post(f"{P}/orders/{o['id']}/decision", headers=h, json={"approve": True})
    return o["id"], mat["id"]


def test_goods_received_stock_and_issue(client):
    rohan, arjun = login(client, "purchase@iniksa.com"), login(client, "service@iniksa.com")
    oid, mid = _approved_order(client, "CBL-DC4", "Konkan Cables and Wires", 1000, "61", "Polycab")
    url = f"{P}/orders/{oid}/receipts"
    good = {"location": "store", "challan_no": "KCW/881", "lines": [{"material_id": mid, "received": 600, "rejected": 50, "reject_reason": "Cut drums"}]}
    assert client.post(url, headers=arjun, json=good).status_code == 403
    assert "challan" in client.post(url, headers=rohan, json={**good, "challan_no": ""}).text
    assert "say why" in client.post(url, headers=rohan, json={**good, "lines": [{"material_id": mid, "received": 600, "rejected": 50}]}).text
    assert "only 1000" in client.post(url, headers=rohan, json={**good, "lines": [{"material_id": mid, "received": 1001}]}).text
    r = client.post(url, headers=rohan, json=good)
    assert r.status_code == 201 and r.json()["value"] == "33550.00" and r.json()["posted"]
    d = client.get(f"{P}/orders/{oid}/receiving", headers=rohan).json()
    assert d["status"] == "partial" and d["lines"][0]["accepted"] == "550" and d["lines"][0]["to_receive"] == "450"
    assert "only 450" in client.post(url, headers=rohan, json={**good, "challan_no": "KCW/882", "lines": [{"material_id": mid, "received": 451}]}).text
    store = {x["item_code"]: x for x in client.get(f"{P}/stock", headers=rohan).json()["store"]}
    assert Decimal(store["CBL-DC4"]["qty"]) >= 550
    before = Decimal(store["CBL-DC4"]["qty"])
    assert "in the store" in client.post(f"{P}/issues", headers=rohan, json={"project": "PRJ-002", "lines": [{"item_code": "CBL-DC4", "qty": str(before + 1)}]}).text
    r = client.post(f"{P}/issues", headers=rohan, json={"project": "PRJ-002", "lines": [{"item_code": "CBL-DC4", "qty": 200}]})
    assert r.status_code == 201
    store = {x["item_code"]: x for x in client.get(f"{P}/stock", headers=rohan).json()["store"]}
    assert Decimal(store["CBL-DC4"]["qty"]) == before - 200
    site = client.get(f"{P}/projects/PRJ-002/site", headers=rohan).json()
    assert any(x["item_code"] == "CBL-DC4" and Decimal(x["issued"]) >= 200 for x in site["at_site"])
    mats = client.get(f"{P}/projects/PRJ-002", headers=rohan).json()["materials"]
    assert next(m for m in mats if m["id"] == mid)["received"] == "550"


def test_serial_numbers(client):
    rohan = login(client, "purchase@iniksa.com")
    oid, mid = _approved_order(client, "MOD-545", "Suryadeep Modules Pvt Ltd", 3, "13800", "Aditya Solar")
    url = f"{P}/orders/{oid}/receipts"
    base = {"location": "site", "challan_no": "SDM/77"}
    assert "2 serial numbers for 3" in client.post(url, headers=rohan, json={**base, "lines": [{"material_id": mid, "received": 3, "serials": "A1 A2"}]}).text
    assert "entered twice" in client.post(url, headers=rohan, json={**base, "lines": [{"material_id": mid, "received": 3, "serials": "A1 A1 A2"}]}).text
    r = client.post(url, headers=rohan, json={**base, "lines": [{"material_id": mid, "received": 3, "serials": "sx-1001\nsx-1002, sx-1003"}]})
    assert r.status_code == 201 and r.json()["lines"][0]["serials"] == ["SX-1001", "SX-1002", "SX-1003"]
    assert client.get(f"{P}/orders/{oid}/receiving", headers=rohan).json()["status"] == "full"
    # Inverters must come with serial numbers.
    inv = next(o for o in client.get(f"{P}/overview", headers=rohan).json()["orders"]
               if o["project"] == "PRJ-002" and o["status"] == "approved" and "inverter" in o["summary"].lower())
    imid = client.get(f"{P}/orders/{inv['id']}/receiving", headers=rohan).json()["lines"][0]["material_id"]
    r = client.post(f"{P}/orders/{inv['id']}/receipts", headers=rohan, json={**base, "lines": [{"material_id": imid, "received": 1}]})
    assert r.status_code == 422 and "serial number of each" in r.text
    r = client.post(f"{P}/orders/{inv['id']}/receipts", headers=rohan, json={**base, "lines": [{"material_id": imid, "received": 1, "serials": "SX-1001"}]})
    assert "already received" in r.text


def _balance(client, h, account):
    rows = client.get("/api/finance/trial-balance", headers=h).json()["rows"]
    return Decimal({r["account"]: r["balance"] for r in rows}.get(account, "0"))


GRNI, WIP = "210200", "131000"


def test_three_way_match(client):
    rohan, amit, admin = login(client, "purchase@iniksa.com"), login(client, "finance@iniksa.com"), login(client, "demo@iniksa.com")
    oid, mid = _approved_order(client, "CBL-AC", "Konkan Cables and Wires", 100, "950", "Polycab")
    grni0 = _balance(client, amit, GRNI)
    client.post(f"{P}/orders/{oid}/receipts", headers=rohan, json={"location": "site", "challan_no": "KCW/900", "lines": [{"material_id": mid, "received": 60}]})
    assert _balance(client, amit, GRNI) - grni0 == Decimal("-57000")       # liability: credit balance shown negative
    url = f"{P}/orders/{oid}/bills"
    bill = {"reference": "KCW/INV/5501", "bill_date": "2026-12-01", "taxable": "38000", "gst_rate": "18",
            "lines": [{"material_id": mid, "qty": 40, "rate": "950"}]}
    assert client.post(url, headers=rohan, json=bill).status_code == 403          # bills are Finance's
    chk = client.post(f"{url}/check", headers=admin, json={**bill, "taxable": "39000"}).json()
    assert not chk["matches"] and "does not add up" in chk["problems"][0]
    r = client.post(url, headers=admin, json=bill).json()
    assert r["status"] == "matched" and r["bill_number"] and r["price_difference"] == "0.00"
    assert client.post(url, headers=admin, json=bill).status_code == 409          # same supplier invoice twice
    over = {"reference": "KCW/INV/5502", "bill_date": "2026-12-02", "taxable": "29400", "gst_rate": "12",
            "lines": [{"material_id": mid, "qty": 30, "rate": "980"}]}
    r = client.post(url, headers=admin, json=over).json()
    assert r["status"] == "held" and len(r["problems"]) == 3 and not r["bill_number"]
    assert any(b["id"] == r["id"] for b in client.get("/api/approvals", headers=amit).json()["held_bills"])
    assert client.post(f"{P}/bills/{r['id']}/release", headers=rohan, json={"note": "fine by me"}).status_code == 403
    assert client.post(f"{P}/bills/{r['id']}/release", headers=amit, json={"note": "x"}).status_code == 422
    wip0 = _balance(client, amit, WIP)
    rel = client.post(f"{P}/bills/{r['id']}/release", headers=amit, json={"note": "Agreed price rise; supplier to send a debit note."}).json()
    assert rel["status"] == "released" and rel["bill_number"] and rel["decided_by"] == "Amit Deshpande"
    # 30 billed at 980 but only 20 left received at 950: 19,000 clears goods received not billed, 10,400 is project cost.
    assert rel["order_value"] == "19000.00" and rel["price_difference"] == "10400.00"
    assert _balance(client, amit, WIP) - wip0 == Decimal("10400")
    assert _balance(client, amit, GRNI) == grni0                          # receipts 57,000 cleared exactly by the two bills
    d = client.get(f"{P}/orders/{oid}/receiving", headers=rohan).json()["lines"][0]
    assert d["billed"] == "70" and d["to_bill"] == "0"
    third = {**over, "reference": "KCW/INV/5503", "lines": [{"material_id": mid, "qty": 5, "rate": "950"}], "taxable": "4750", "gst_rate": "18"}
    r = client.post(url, headers=admin, json=third).json()
    assert r["status"] == "held" and "only 0 accepted" in r["problems"][0]
    assert client.post(f"{P}/bills/{r['id']}/cancel", headers=rohan, json={"note": "Supplier to send a corrected invoice."}).json()["status"] == "cancelled"


def test_bill_below_order_rate_credits_the_project(client):
    rohan, amit, admin = login(client, "purchase@iniksa.com"), login(client, "finance@iniksa.com"), login(client, "demo@iniksa.com")
    oid, mid = _approved_order(client, "EARTH-KIT", "Patil Electricals", 6, "7500")
    grni0, wip0 = _balance(client, amit, GRNI), _balance(client, amit, WIP)
    client.post(f"{P}/orders/{oid}/receipts", headers=rohan, json={"location": "store", "challan_no": "PE/31", "lines": [{"material_id": mid, "received": 6}]})
    r = client.post(f"{P}/orders/{oid}/bills", headers=admin, json={"reference": "PE/INV/77", "bill_date": "2026-12-01", "taxable": "43800",
                                                                   "gst_rate": "18", "lines": [{"material_id": mid, "qty": 6, "rate": "7300"}]}).json()
    assert r["status"] == "matched" and r["price_difference"] == "-1200.00"
    assert _balance(client, amit, GRNI) == grni0 and _balance(client, amit, WIP) - wip0 == Decimal("-1200")


def test_item_master(client):
    rohan, arjun = login(client, "purchase@iniksa.com"), login(client, "service@iniksa.com")
    m = client.get(f"{P}/item-master", headers=arjun).json()
    cats = {c["key"]: c for c in m["categories"]}
    assert {"pump", "membrane", "switchgear", "module"} <= set(cats) and cats["membrane"]["industry"] == "water"
    assert any(i["code"] == "PMP-CF-5" and i["serial_tracked"] for i in m["items"])
    new = {"code": "uv-55", "name": "UV steriliser, 55 W", "category": "pump", "unit": "nos", "hsn": "842121", "gst_rate": "18",
           "unit_cost": "9800", "makes": "Alfaa, Alfaa ,Kent"}
    assert client.post(f"{P}/item-master", headers=arjun, json=new).status_code == 403
    assert "category" in client.post(f"{P}/item-master", headers=rohan, json={**new, "category": "nope"}).text
    assert "HSN" in client.post(f"{P}/item-master", headers=rohan, json={**new, "hsn": "84"}).text
    assert "GST rate" in client.post(f"{P}/item-master", headers=rohan, json={**new, "gst_rate": "15"}).text
    cat = client.post(f"{P}/item-categories", headers=rohan, json={"label": "UV systems", "industry": "water", "serial_default": True}).json()
    assert cat["key"] == "uv_systems"
    assert client.post(f"{P}/item-categories", headers=rohan, json={"label": "uv systems", "industry": "water"}).status_code == 409
    r = client.post(f"{P}/item-master", headers=rohan, json={**new, "category": "uv_systems"})
    assert r.status_code == 201
    it = r.json()
    assert it["code"] == "UV-55" and it["makes"] == ["Alfaa", "Kent"] and it["serial_tracked"] and it["type_label"] == "Stocked"
    assert client.post(f"{P}/item-master", headers=rohan, json=new).status_code == 409
    r = client.put(f"{P}/item-master/UV-55", headers=rohan, json={"gst_rate": "12", "unit_cost": "9500"}).json()
    ch = r["changes"][0]
    assert ch["action"] == "changed" and ch["changes"]["gst_rate"] == ["18", "12"] and ch["changes"]["unit_cost"] == ["9800", "9500"]
    # A consumable is never serial tracked or reordered.
    r = client.put(f"{P}/item-master/UV-55", headers=rohan, json={"item_type": "consumable"}).json()
    assert not r["serial_tracked"]
    assert client.post(f"{P}/item-master/UV-55/retire", headers=rohan).json()["active"] is False
    assert not any(i["code"] == "UV-55" for i in client.get(f"{P}/item-master", headers=rohan).json()["items"])
    assert any(i["code"] == "UV-55" for i in client.get(f"{P}/item-master?retired=true", headers=rohan).json()["items"])
    # Used items keep their category.
    r = client.put(f"{P}/item-master/STR-MS", headers=rohan, json={"category": "tank"})
    assert r.status_code == 422 and "cannot change" in r.text
    # Last purchase rates come from approved orders.
    assert client.get(f"{P}/item-master/STR-RCC", headers=rohan).json()["last_rates"][0]["rate"] == "4100.00"


def test_item_import_and_export(client):
    import io

    from openpyxl import Workbook, load_workbook
    rohan = login(client, "purchase@iniksa.com")
    r = client.get(f"{P}/item-master-export", headers=rohan)
    assert r.status_code == 200 and load_workbook(io.BytesIO(r.content)).active["A1"].value == "Item code"
    wb = Workbook()
    ws = wb.active
    ws.append(["Item code", "Name", "Category", "Type", "Unit", "HSN or SAC", "GST %", "Standard cost", "Serial numbers"])
    ws.append(["VLV-BF-100", "Butterfly valve, 100 mm", "Pipes, valves and fittings", "Stocked", "nos", "848180", "18", "3400", "No"])
    ws.append(["CHEM-NAOCL", "Sodium hypochlorite, 10%", "chemical", "consumable", "kg", "282890", "18", "28", ""])
    ws.append(["BAD-1", "Bad row", "nothing", "", "nos", "", "18", "1", ""])
    buf = io.BytesIO()
    wb.save(buf)
    files = {"file": ("items.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
    r = client.post(f"{P}/item-master-import", headers=rohan, files=files).json()
    assert r["creates"] == 2 and r["problems"][0]["row"] == 4 and not r["applied"]
    assert not any(i["code"] == "VLV-BF-100" for i in client.get(f"{P}/item-master", headers=rohan).json()["items"])
    assert client.post(f"{P}/item-master-import?apply=true", headers=rohan, files=files).status_code == 422
    ws.delete_rows(4)
    buf = io.BytesIO()
    wb.save(buf)
    files = {"file": ("items.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
    r = client.post(f"{P}/item-master-import?apply=true", headers=rohan, files=files).json()
    assert r["applied"] and r["creates"] == 2
    got = {i["code"]: i for i in client.get(f"{P}/item-master", headers=rohan).json()["items"]}
    assert got["CHEM-NAOCL"]["item_type"] == "consumable" and got["VLV-BF-100"]["category"] == "piping"


def test_mixed_gst_rates_on_order_and_bill(client):
    rohan, meera, amit, suresh, admin = (login(client, e) for e in ("purchase@iniksa.com", "projects@iniksa.com", "finance@iniksa.com",
                                                                    "owner@iniksa.com", "demo@iniksa.com"))
    client.put(f"{P}/item-master/LA", headers=rohan, json={"gst_rate": "12"})
    la, dcdb = _material(client, rohan, "PRJ-002", "LA"), _material(client, rohan, "PRJ-002", "DCDB")
    patil = _vendor(client, rohan, "Patil Electricals")
    o = client.post(f"{P}/projects/PRJ-002/orders", headers=rohan, json={"vendor_id": patil["id"], "lines": [
        {"material_id": la["id"], "qty": 2, "rate": "12500"}, {"material_id": dcdb["id"], "qty": 3, "rate": "18000"}]}).json()
    assert o["taxable"] == "79000.00" and o["gst"] == "12720.00" and o["gst_rate"] == "18"
    assert [(g["rate"], g["gst"]) for g in o["gst_summary"]] == [("12", "3000.00"), ("18", "9720.00")]
    assert {x["name"]: x["hsn"] for x in o["lines"]}["Lightning arrester, ESE type"] == "853540"
    client.post(f"{P}/orders/{o['id']}/submit", headers=rohan)
    for h in (meera, amit, suresh):
        client.post(f"{P}/orders/{o['id']}/decision", headers=h, json={"approve": True})
    client.post(f"{P}/orders/{o['id']}/receipts", headers=rohan, json={"location": "site", "challan_no": "PE/40", "lines": [
        {"material_id": la["id"], "received": 2}, {"material_id": dcdb["id"], "received": 3}]})
    bill = {"reference": "PE/INV/90", "bill_date": "2026-12-02", "taxable": "79000", "lines": [
        {"material_id": la["id"], "qty": 2, "rate": "12500"}, {"material_id": dcdb["id"], "qty": 3, "rate": "18000"}]}
    chk = client.post(f"{P}/orders/{o['id']}/bills/check", headers=admin, json={**bill, "gst_rate": "18"}).json()
    assert "different GST rates" in chk["problems"][0]
    chk = client.post(f"{P}/orders/{o['id']}/bills/check", headers=admin, json={**bill, "gst": "14220"}).json()
    assert "should be ₹12720.00" in chk["problems"][0]
    r = client.post(f"{P}/orders/{o['id']}/bills", headers=admin, json={**bill, "gst": "12720"}).json()
    assert r["status"] == "matched" and r["bill_number"].count("BILL-") == 2          # one Finance bill per GST rate
    client.put(f"{P}/item-master/LA", headers=rohan, json={"gst_rate": "18"})


def test_charges_landed_cost_and_lead_time(client):
    rohan, meera, amit, suresh, admin = (login(client, e) for e in ("purchase@iniksa.com", "projects@iniksa.com", "finance@iniksa.com",
                                                                    "owner@iniksa.com", "demo@iniksa.com"))
    deccan = _vendor(client, rohan, "Deccan Power Electronics")
    assert {c["kind"]: c["basis"] for c in deccan["charge_terms"]} == {"freight": "amount", "insurance": "percent"}
    acdb = _material(client, rohan, "PRJ-002", "ACDB")
    line = {"material_id": acdb["id"], "qty": 1, "rate": "26000"}
    url = f"{P}/projects/PRJ-002/orders"
    past = client.post(url, headers=rohan, json={"vendor_id": deccan["id"], "lines": [{**line, "promised_on": "2020-01-01"}]})
    assert past.status_code == 422 and "past" in past.text
    o = client.post(url, headers=rohan, json={"vendor_id": deccan["id"], "lines": [line]}).json()
    # Vendor defaults: freight 6,000 and insurance 0.5% of 26,000 = 130; both at the goods' GST rate.
    assert o["goods_value"] == "26000.00" and o["charges_total"] == "6130.00" and o["taxable"] == "32130.00" and o["gst"] == "5783.40"
    assert o["budget"]["order_value"] == "26000.00" and o["budget"]["charges"] == "6130.00"
    # The vendor's 14-day lead time for balance of system sets the promised date.
    import datetime as dt
    assert o["lines"][0]["promised_on"] == (dt.date.today() + dt.timedelta(days=14)).isoformat() and o["lines"][0]["lead_from"] == "vendor"
    o = client.put(f"{P}/orders/{o['id']}", headers=rohan, json={"charges": [{"kind": "freight", "basis": "amount", "value": "4000"},
                                                                            {"kind": "insurance", "basis": "included"}]}).json()
    assert o["charges_total"] == "4000.00" and o["taxable"] == "30000.00"
    assert "Name the other charge" in client.put(f"{P}/orders/{o['id']}", headers=rohan, json={"charges": [{"kind": "other", "basis": "amount", "value": "1"}]}).text
    client.post(f"{P}/orders/{o['id']}/submit", headers=rohan)
    for h in (meera, amit, suresh):
        client.post(f"{P}/orders/{o['id']}/decision", headers=h, json={"approve": True})
    grni0 = _balance(client, amit, GRNI)
    g = client.post(f"{P}/orders/{o['id']}/receipts", headers=rohan, json={"location": "store", "challan_no": "DPE/9", "lines": [{"material_id": acdb["id"], "received": 1}]}).json()
    assert g["value"] == "30000.00" and g["lines"][0]["landed_rate"] == "30000.00"          # freight is part of the stock value
    store = {x["item_code"]: x for x in client.get(f"{P}/stock", headers=rohan).json()["store"]}
    assert store["ACDB"]["value"] == "30000.00"
    bill = {"reference": "DPE/INV/301", "bill_date": "2026-12-03", "taxable": "30000", "gst": "5400",
            "lines": [{"material_id": acdb["id"], "qty": 1, "rate": "26000"}], "charges": [{"label": "Freight", "amount": "4000"}]}
    held = client.post(f"{P}/orders/{o['id']}/bills/check", headers=admin, json={**bill, "charges": [{"label": "Freight", "amount": "4000"},
                                                                                                     {"label": "Transit insurance", "amount": "130"}], "taxable": "30130", "gst": "5423.40"}).json()
    assert any("order says included in rates" in p for p in held["problems"])
    r = client.post(f"{P}/orders/{o['id']}/bills", headers=admin, json=bill).json()
    assert r["status"] == "matched" and r["price_difference"] == "0.00" and r["charges"][0]["amount"] == "4000.00"
    assert _balance(client, amit, GRNI) == grni0                     # receipt (goods + freight) cleared exactly by the bill


def test_registers_ledger_and_monthly_checks(client):
    rohan, amit, arjun = login(client, "purchase@iniksa.com"), login(client, "finance@iniksa.com"), login(client, "service@iniksa.com")
    reg = client.get(f"{P}/receipt-register", headers=rohan).json()
    assert reg["receipts"] and {"vendors", "projects"} <= set(reg)
    store_only = client.get(f"{P}/receipt-register?location=store", headers=rohan).json()["receipts"]
    assert store_only and all(g["location"] == "store" for g in store_only)
    unbilled = client.get(f"{P}/receipt-register?unbilled=true", headers=rohan).json()["receipts"]
    assert all(g["bill_state"] != "billed" for g in unbilled)
    rejected = client.get(f"{P}/receipt-register?rejected=true", headers=rohan).json()["receipts"]
    assert rejected and all(g["rejected"] for g in rejected)
    g = reg["receipts"][0]
    d = client.get(f"{P}/receipts/{g['id']}/detail", headers=rohan).json()
    assert d["journals"] and d["customer"]
    # Serial lookup finds what an earlier test received.
    hits = client.get(f"{P}/serials?q=sx-100", headers=arjun).json()
    assert hits and hits[0]["serial"].startswith("SX-100") and hits[0]["order"].startswith("PO-")
    assert client.get(f"{P}/serials?q=ab", headers=arjun).status_code == 422
    # Stock card: running balance ends at what the store holds.
    store = {x["item_code"]: x for x in client.get(f"{P}/stock", headers=rohan).json()["store"]}
    card = client.get(f"{P}/stock-card?item=CBL-DC4", headers=rohan).json()
    assert Decimal(card["closing"]["qty"]) == Decimal(store["CBL-DC4"]["qty"]) and card["rows"][-1]["balance"] == card["closing"]["qty"]
    summary = client.get(f"{P}/stock-summary?location=STORE", headers=rohan).json()["rows"]
    row = next(r for r in summary if r["item_code"] == "CBL-DC4")
    assert Decimal(row["closing"]) == Decimal(store["CBL-DC4"]["qty"])
    # Monthly checks: Finance only; the store and receipts not billed agree with the books.
    assert client.get(f"{P}/checks", headers=arjun).status_code == 403
    c = client.get(f"{P}/checks", headers=amit).json()
    assert c["stock"]["ok"] and c["stock"]["difference"] == "0.00"
    assert c["grni"]["ok"], c["grni"]


def test_close_an_approved_order(client):
    rohan, meera, arjun = login(client, "purchase@iniksa.com"), login(client, "projects@iniksa.com"), login(client, "service@iniksa.com")
    oid, mid = _approved_order(client, "CBL-DC4", "Konkan Cables and Wires", 100, "61", "Polycab")
    o = client.get(f"{P}/orders/{oid}", headers=rohan).json()
    taxable = Decimal(o["taxable"])

    def state():
        p = client.get(f"{P}/projects/PRJ-002", headers=rohan).json()
        return Decimal(p["money"]["committed"]), Decimal(next(m for m in p["materials"] if m["id"] == mid)["left"])

    committed0, left0 = state()
    assert client.post(f"{P}/orders/{oid}/close", headers=arjun, json={"reason": "Vendor cannot deliver"}).status_code == 403
    assert client.post(f"{P}/orders/{oid}/close", headers=rohan, json={"reason": "no"}).status_code == 422
    r = client.post(f"{P}/orders/{oid}/receipts", headers=rohan,
                    json={"location": "store", "challan_no": "KCW/990", "lines": [{"material_id": mid, "received": 40}]})
    assert r.status_code == 201
    r = client.post(f"{P}/orders/{oid}/close", headers=rohan, json={"reason": "Konkan cannot supply the rest before the site deadline"})
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["status"] == "closed" and o["closed"]["short"] is True
    released = Decimal(o["closed"]["released"])
    assert released == (taxable * Decimal("0.6")).quantize(Decimal("0.01"))
    committed1, left1 = state()
    assert committed0 - committed1 == released and left1 - left0 == 60
    d = client.get(f"{P}/orders/{oid}/receiving", headers=rohan).json()
    assert d["status"] == "closed" and d["lines"][0]["to_receive"] == "0" and d["lines"][0]["to_bill"] == "40"
    assert "closed" in client.post(f"{P}/orders/{oid}/receipts", headers=rohan,
                                   json={"location": "store", "challan_no": "KCW/991", "lines": [{"material_id": mid, "received": 1}]}).text
    assert client.post(f"{P}/orders/{oid}/close", headers=rohan, json={"reason": "again please"}).status_code == 409
    assert any(x["id"] == oid and x["status"] == "closed" for x in client.get(f"{P}/overview", headers=meera).json()["orders"])

    # Nothing received: the whole order is released
    oid2, _ = _approved_order(client, "CBL-DC4", "Konkan Cables and Wires", 50, "61", "Polycab")
    o2 = client.post(f"{P}/orders/{oid2}/close", headers=rohan, json={"reason": "Vendor has no stock this month"}).json()
    assert o2["closed"]["short"] is False and o2["closed"]["released"] == o2["taxable"]
    # A draft is cancelled, not closed
    mat = _material(client, rohan, "PRJ-002", "CBL-DC4")
    v = _vendor(client, rohan, "Konkan Cables and Wires")
    d3 = client.post(f"{P}/projects/PRJ-002/orders", headers=rohan,
                     json={"vendor_id": v["id"], "lines": [{"material_id": mat["id"], "qty": 5, "rate": "61", "make": "Polycab"}]}).json()
    assert client.post(f"{P}/orders/{d3['id']}/close", headers=rohan, json={"reason": "Vendor declined"}).status_code == 409


def test_request_page(client):
    rohan, meera = login(client, "purchase@iniksa.com"), login(client, "projects@iniksa.com")
    r = client.post(f"{P}/projects/PRJ-002/requests", headers=rohan,
                    json={"reason": "Extra lightning arrester for the new block.", "lines": [{"item_code": "LA", "qty": 1}]}).json()
    req = next(x for x in r["requests"] if x["status"] == "pending")
    d = client.get(f"{P}/requests/{req['id']}", headers=meera).json()
    assert d["number"] == req["number"] and d["can_decide"] is True and d["can_withdraw"] is False
    assert client.get(f"{P}/requests/{req['id']}", headers=rohan).json()["can_withdraw"] is True
    client.post(f"{P}/requests/{req['id']}/decision", headers=meera, json={"approve": True})
    d = client.get(f"{P}/requests/{req['id']}", headers=meera).json()
    assert d["status"] == "approved" and len(d["materials"]) == 1 and d["can_decide"] is False
    mats = client.get(f"{P}/projects/PRJ-002", headers=rohan).json()["materials"]
    assert any(m.get("request_id") == req["id"] for m in mats)


def test_vendor_rating(client):
    rohan, arjun = login(client, "purchase@iniksa.com"), login(client, "service@iniksa.com")
    oid, mid = _approved_order(client, "CBL-AC", "Konkan Cables and Wires", 10, "950", "Polycab")
    o = client.get(f"{P}/orders/{oid}", headers=rohan).json()
    assert o["rating"] == {"given": None, "open": False}
    assert "once everything has arrived" in client.post(f"{P}/orders/{oid}/rating", headers=rohan, json={"score": 4}).text
    client.post(f"{P}/orders/{oid}/receipts", headers=rohan, json={"location": "site", "challan_no": "KCW/1201",
                "lines": [{"material_id": mid, "received": 10, "rejected": 0}]})
    assert client.get(f"{P}/orders/{oid}", headers=rohan).json()["rating"]["open"] is True
    assert client.post(f"{P}/orders/{oid}/rating", headers=arjun, json={"score": 4}).status_code == 403
    assert client.post(f"{P}/orders/{oid}/rating", headers=rohan, json={"score": 6}).status_code == 422
    assert "what went wrong" in client.post(f"{P}/orders/{oid}/rating", headers=rohan, json={"score": 2}).text
    r = client.post(f"{P}/orders/{oid}/rating", headers=rohan, json={"score": 4, "note": "On time, drums well packed"})
    assert r.status_code == 201 and r.json()["rating"]["given"]["score"] == 4
    assert client.post(f"{P}/orders/{oid}/rating", headers=rohan, json={"score": 5}).status_code == 409
    v = _vendor(client, rohan, "Konkan Cables and Wires")
    d = client.get(f"{P}/vendors/{v['id']}", headers=rohan).json()["performance"]
    assert d["scored"] >= 1 and d["score"] is not None and d["orders"] >= 1 and d["recent_scores"][0]["order"] == o["number"]
    assert v["performance"]["orders"] >= 1


OVERHEADS, ASSETS = "530100", "150100"


def test_purchases_not_for_a_project(client):
    rohan, meera, amit, suresh, arjun, admin = (login(client, e) for e in (
        "purchase@iniksa.com", "projects@iniksa.com", "finance@iniksa.com", "owner@iniksa.com", "service@iniksa.com", "demo@iniksa.com"))
    assert "Administration" in client.get(f"{P}/general", headers=arjun).json()["cost_centres"]
    # Anyone who can see Procurement may ask; the cost centre is needed for office items
    bad = client.post(f"{P}/general/requests", headers=arjun, json={"charge_to": "overhead", "reason": "Drinking water for December",
                                                                    "lines": [{"name": "Drinking water, 20 litre can", "qty": 20}]})
    assert bad.status_code == 422 and "cost centre" in bad.text
    r = client.post(f"{P}/general/requests", headers=arjun, json={
        "charge_to": "overhead", "cost_centre": "Administration", "reason": "Drinking water and paper for December",
        "lines": [{"name": "Drinking water, 20 litre can", "unit": "can", "qty": 20, "rate": "40"},
                  {"name": "A4 paper, 75 gsm", "unit": "ream", "qty": 10, "rate": "290"}]})
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["project"] is None and req["charge_label"] == "Office and overheads: Administration" and req["can_withdraw"]
    assert any(x["id"] == req["id"] for x in client.get(f"{P}/overview", headers=meera).json()["requests"])
    assert client.post(f"{P}/requests/{req['id']}/decision", headers=meera, json={"approve": True}).status_code == 200
    v = _vendor(client, rohan, "Konkan Cables and Wires")
    # Ordered from the approved request
    o = client.post(f"{P}/general/orders", headers=rohan, json={
        "request_id": req["id"], "vendor_id": v["id"], "charges": [],
        "lines": [{"name": "Drinking water, 20 litre can", "unit": "can", "qty": 20, "rate": "45", "gst_rate": "18"},
                  {"name": "A4 paper, 75 gsm", "unit": "ream", "qty": 10, "rate": "280", "gst_rate": "12"}]})
    assert o.status_code == 201, o.text
    o = o.json()
    assert o["project"] is None and o["deliver_to"] == "office" and o["budget"]["none"] is True
    assert o["charge_label"] == "Office and overheads: Administration" and o["taxable"] == "3700.00"
    assert client.post(f"{P}/general/orders", headers=rohan, json={"request_id": req["id"], "vendor_id": v["id"],
                       "lines": [{"name": "x", "qty": 1, "rate": "1"}]}).status_code == 409
    assert client.get(f"{P}/requests/{req['id']}", headers=meera).json()["orders"][0]["number"] == o["number"]
    assert client.post(f"{P}/general/orders", headers=arjun, json={}).status_code == 403
    committed0 = Decimal(client.get(f"{P}/projects/PRJ-002", headers=rohan).json()["money"]["committed"])
    client.post(f"{P}/orders/{o['id']}/submit", headers=rohan)
    for h in (meera, amit, suresh):
        assert client.post(f"{P}/orders/{o['id']}/decision", headers=h, json={"approve": True}).status_code == 200
    assert client.get(f"{P}/orders/{o['id']}", headers=rohan).json()["status"] == "approved"
    assert Decimal(client.get(f"{P}/projects/PRJ-002", headers=rohan).json()["money"]["committed"]) == committed0
    # Received at the office: straight to the cost centre's expense, never the store
    exp0, grni0 = _balance(client, amit, OVERHEADS), _balance(client, amit, GRNI)
    lines = o["lines"]
    g = client.post(f"{P}/orders/{o['id']}/receipts", headers=rohan, json={"location": "store", "challan_no": "KCW/WATER/1",
                    "lines": [{"material_id": x["material_id"], "received": x["qty"]} for x in lines]})
    assert g.status_code == 201, g.text
    assert g.json()["location"] == "office"
    assert _balance(client, amit, OVERHEADS) - exp0 == Decimal("3700") and _balance(client, amit, GRNI) - grni0 == Decimal("-3700")
    assert not any(x["name"].startswith("Drinking water") for x in client.get(f"{P}/stock", headers=rohan).json()["store"])
    reg = client.get(f"{P}/receipt-register", headers=rohan).json()
    row = next(x for x in reg["receipts"] if x["id"] == g.json()["id"])
    assert row["project"] is None and row["project_name"] == "Office and overheads: Administration"
    assert client.get(f"{P}/receipts/{row['id']}/detail", headers=rohan).status_code == 200
    # Billed 2 rupees a can above the order: the difference goes to the same expense, GRNI clears exactly
    b = client.post(f"{P}/orders/{o['id']}/bills", headers=admin, json={
        "reference": "KCW/INV/9001", "bill_date": _today(), "taxable": "3740", "gst": "607",
        "lines": [{"material_id": lines[0]["material_id"], "qty": 20, "rate": "47"},
                  {"material_id": lines[1]["material_id"], "qty": 10, "rate": "280"}]}).json()
    assert b["status"] == "held"                      # rate above the order is held for the Finance head
    # A company asset, typed without a request
    a = client.post(f"{P}/general/orders", headers=rohan, json={
        "charge_to": "asset", "vendor_id": v["id"], "charges": [],
        "lines": [{"name": "Insulation resistance tester, 5 kV", "qty": 1, "rate": "48000", "gst_rate": "18", "hsn": "9030"}]})
    assert a.status_code == 201 and a.json()["charge_label"] == "Company asset"
    a = a.json()
    client.post(f"{P}/orders/{a['id']}/submit", headers=rohan)
    for h in (meera, amit, suresh):
        client.post(f"{P}/orders/{a['id']}/decision", headers=h, json={"approve": True})
    as0 = _balance(client, amit, ASSETS)
    g2 = client.post(f"{P}/orders/{a['id']}/receipts", headers=rohan, json={"challan_no": "KCW/T/1",
                     "lines": [{"material_id": a["lines"][0]["material_id"], "received": 1, "serials": "IRT-55012"}]})
    assert g2.status_code == 201, g2.text
    assert _balance(client, amit, ASSETS) - as0 == Decimal("48000")
    over = client.get(f"{P}/overview", headers=rohan).json()
    assert any(x["id"] == a["id"] and x["charge_label"] == "Company asset" for x in over["orders"])


def _today():
    import datetime as dt
    return dt.date.today().isoformat()


def test_lines_not_on_the_materials_list(client):
    rohan, meera, amit, suresh = (login(client, e) for e in
                                  ("purchase@iniksa.com", "projects@iniksa.com", "finance@iniksa.com", "owner@iniksa.com"))
    # A request can name something not in the item master yet.
    body = {"reason": "Bird spikes for the array edge, asked for by the customer.",
            "lines": [{"name": "Bird spike strip, stainless", "unit": "m", "qty": 40, "rate": 120}]}
    assert "enter the unit" in client.post(f"{P}/projects/PRJ-002/requests", headers=rohan,
                                           json={**body, "lines": [{"name": "Bird spike", "qty": 1}]}).text
    r = client.post(f"{P}/projects/PRJ-002/requests", headers=rohan, json=body)
    assert r.status_code == 201
    req = next(x for x in r.json()["requests"] if x["status"] == "pending")
    assert req["value"] == "4800.00"
    m = client.post(f"{P}/requests/{req['id']}/decision", headers=meera, json={"approve": True}).json()["materials"]
    spike = next(x for x in m if x["name"] == "Bird spike strip, stainless")
    assert spike["item_code"] is None and spike["category"] == "general" and spike["left"] == "40"

    # An order can carry a line that is not on the list, with a reason; approvers see it as unbudgeted.
    deccan = _vendor(client, rohan, "Deccan Power Electronics")
    inv = _material(client, rohan, "PRJ-002", "INV-60")
    extra = {"extra": True, "name": "Inverter wall bracket, galvanised", "unit": "nos", "qty": 2, "rate": "1500", "gst_rate": "18"}
    post = lambda lines: client.post(f"{P}/projects/PRJ-002/orders", headers=rohan,
                                     json={"vendor_id": deccan["id"], "lines": lines, "charges": []})
    assert "say why" in post([extra]).text
    assert "only" in post([{"material_id": inv["id"], "qty": 99, "rate": "1", "make": "Volta Grid"}]).text
    r = post([{**extra, "reason": "Site wall needs brackets the design missed."}])
    assert r.status_code == 201, r.text
    o = r.json()
    assert o["taxable"] == "3000.00"
    assert o["budget"]["unbudgeted"][0]["value"] == "3000.00" and not o["budget"]["over_lines"]
    line = next(x for x in o["lines"] if x.get("extra"))
    # Saving the draft again keeps the same line.
    again = client.put(f"{P}/orders/{o['id']}", headers=rohan, json={"lines": o["lines"]}).json()
    assert next(x for x in again["lines"] if x.get("extra"))["material_id"] == line["material_id"]
    client.post(f"{P}/orders/{o['id']}/submit", headers=rohan)
    names = lambda: [x["name"] for x in client.get(f"{P}/projects/PRJ-002", headers=rohan).json()["materials"]]
    assert "Inverter wall bracket, galvanised" not in names()
    for h in (meera, amit, suresh):
        client.post(f"{P}/orders/{o['id']}/decision", headers=h, json={"approve": True})
    mats = client.get(f"{P}/projects/PRJ-002", headers=rohan).json()["materials"]
    joined = next(x for x in mats if x["id"] == line["material_id"])
    assert joined["source"] == "order" and joined["ordered"] == "2" and joined["left"] == "0" and joined["budget"] == "0.00"


def test_serial_numbers_follow_issues_to_site(client):
    rohan, meera = login(client, "purchase@iniksa.com"), login(client, "projects@iniksa.com")
    r = client.post(f"{P}/projects/PRJ-002/requests", headers=rohan, json={"reason": "Spare inverters for the second block.",
                                                                          "lines": [{"item_code": "INV-10", "qty": 3}]})
    req = next(x for x in r.json()["requests"] if x["status"] == "pending")
    client.post(f"{P}/requests/{req['id']}/decision", headers=meera, json={"approve": True})
    oid, mid = _approved_order(client, "INV-10", "Deccan Power Electronics", 3, "62000", "Volta Grid")
    r = client.post(f"{P}/orders/{oid}/receipts", headers=rohan,
                    json={"location": "store", "challan_no": "DPE/310", "lines": [{"material_id": mid, "received": 3, "serials": "VG-7001 VG-7002 VG-7003"}]})
    assert r.status_code == 201, r.text
    store = {x["item_code"]: x for x in client.get(f"{P}/stock", headers=rohan).json()["store"]}
    assert store["INV-10"]["serials"] == ["VG-7001", "VG-7002", "VG-7003"] and store["INV-10"]["serial_tracked"]
    issue = lambda line: client.post(f"{P}/issues", headers=rohan, json={"project": "PRJ-002", "lines": [{"item_code": "INV-10", **line}]})
    assert "choose the serial number of each" in issue({"qty": 2}).text
    assert "not in the store" in issue({"qty": 1, "serials": ["VG-9999"]}).text
    assert "chosen twice" in issue({"qty": 2, "serials": ["VG-7001", "VG-7001"]}).text
    r = issue({"qty": 2, "serials": ["VG-7001", "VG-7003"]})
    assert r.status_code == 201 and r.json()["lines"][0]["serials"] == ["VG-7001", "VG-7003"]
    store = {x["item_code"]: x for x in client.get(f"{P}/stock", headers=rohan).json()["store"]}
    assert store["INV-10"]["serials"] == ["VG-7002"]
    site = client.get(f"{P}/projects/PRJ-002/site", headers=rohan).json()["at_site"]
    assert next(x for x in site if x["item_code"] == "INV-10")["serials"] == ["VG-7001", "VG-7003"]
    hits = {h["serial"]: h for h in client.get(f"{P}/serials?q=vg-700", headers=rohan).json()}
    assert hits["VG-7001"]["now_at"] == "PRJ-002" and hits["VG-7001"]["issue"].startswith("ISS-")
    assert hits["VG-7002"]["now_at"] == "store" and hits["VG-7002"]["issue"] is None


def test_bill_of_materials_against_what_was_bought(client):
    rohan = login(client, "purchase@iniksa.com")
    p = client.get(f"{P}/projects/PRJ-002", headers=rohan).json()
    plan, mats = p["plan"], p["materials"]
    D = lambda k: sum(Decimal(m[k]) for m in mats)  # noqa: E731
    assert plan["lines"] == len(mats)
    assert Decimal(plan["ordered"]) == D("ordered_value")
    assert Decimal(plan["in_progress"]) == D("in_progress_value")
    assert Decimal(plan["expected"]) == Decimal(plan["ordered"]) + Decimal(plan["in_progress"]) + Decimal(plan["not_ordered"])
    assert Decimal(plan["planned"]) == sum(Decimal(m["budget"]) for m in mats if m["source"] == "bom")
    for m in mats:
        if m["source"] != "order":
            assert Decimal(m["price_difference"]) == Decimal(m["ordered_value"]) - Decimal(m["ordered_at_budget"])
    rows = {x["code"]: x for x in client.get(f"{P}/overview", headers=rohan).json()["projects"]}
    assert rows["PRJ-002"]["plan"] == plan
