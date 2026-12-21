"""Work orders: subcontracted work at unit rates, measured and certified at site, billed with retention."""

from decimal import Decimal

from .conftest import login

P = "/api/supply"


def _people(client):
    return (login(client, e) for e in ("purchase@iniksa.com", "projects@iniksa.com", "finance@iniksa.com", "owner@iniksa.com"))


def _vendor(client, h, name):
    return next(v for v in client.get(f"{P}/vendors", headers=h).json()["vendors"] if v["name"] == name)


def _project(client, h, code):
    return next(p for p in client.get("/api/projects", headers=h).json() if p["code"] == code)


def _balance(client, h, account):
    rows = client.get("/api/finance/trial-balance", headers=h).json()["rows"]
    r = next((x for x in rows if x["account"] == account), None)
    return Decimal(r["balance"]) if r else Decimal(0)


def test_work_order_measured_billed_with_retention(client):
    rohan, meera, amit, suresh = _people(client)
    patil = _vendor(client, rohan, "Patil Electricals")
    modules = _vendor(client, rohan, "Suryadeep Modules Pvt Ltd")
    body = {"title": "Earthing and lightning protection work", "vendor_id": patil["id"], "retention_pct": "10", "gst_rate": "18",
            "lines": [{"description": "Earth pit with chemical compound", "unit": "nos", "qty": 6, "rate": "4500"},
                      {"description": "Lightning arrester installation", "unit": "nos", "qty": 2, "rate": "6000"}]}
    url = f"{P}/projects/PRJ-004/work-orders"
    assert "not approved for services" in client.post(url, headers=rohan, json={**body, "vendor_id": modules["id"]}).text
    assert client.post(url, headers=login(client, "sales@iniksa.com"), json=body).status_code == 403   # Purchase raises work orders
    assert "at most 20%" in client.post(url, headers=rohan, json={**body, "retention_pct": "25"}).text
    w = client.post(url, headers=rohan, json=body).json()
    assert w["number"].startswith("WO-") and w["taxable"] == "39000.00" and w["status"] == "draft"
    before = _project(client, amit, "PRJ-004")
    client.post(f"{P}/work-orders/{w['id']}/submit", headers=rohan)
    assert any(x["id"] == w["id"] for x in client.get("/api/approvals", headers=meera).json()["work_orders"])
    for h in (meera, amit, suresh):
        r = client.post(f"{P}/work-orders/{w['id']}/decision", headers=h, json={"approve": True})
    assert r.json()["status"] == "approved"
    after = _project(client, amit, "PRJ-004")
    assert Decimal(after["committed_cost"]) == Decimal(before["committed_cost"]) + 39000
    assert client.put(f"{P}/work-orders/{w['id']}", headers=rohan, json=body).status_code == 409

    pits, la = w["lines"][0]["id"], w["lines"][1]["id"]
    m_url = f"{P}/work-orders/{w['id']}/measurements"
    assert "only 6" in client.post(m_url, headers=meera, json={"lines": [{"line_id": pits, "qty": 7}]}).text
    d = client.post(m_url, headers=meera, json={"lines": [{"line_id": pits, "qty": 4}], "note": "Pits 1 to 4"}).json()
    m1 = d["measurements"][-1]
    assert m1["value"] == "18000.00" and m1["status"] == "recorded"
    assert "only 2" in client.post(m_url, headers=meera, json={"lines": [{"line_id": pits, "qty": 3}]}).text   # 4 waiting
    assert "someone else" in client.post(f"{P}/measurements/{m1['id']}/decision", headers=meera, json={"approve": True}).text
    # A rejected measurement frees the quantity again.
    d = client.post(m_url, headers=rohan, json={"lines": [{"line_id": la, "qty": 2}]}).json()
    m2 = d["measurements"][-1]
    assert "Say what is wrong" in client.post(f"{P}/measurements/{m2['id']}/decision", headers=meera, json={"approve": False}).text
    client.post(f"{P}/measurements/{m2['id']}/decision", headers=meera, json={"approve": False, "note": "Arresters not earthed yet"})
    d = client.post(f"{P}/measurements/{m1['id']}/decision", headers=rohan, json={"approve": True}).json()
    line = next(x for x in d["lines"] if x["id"] == la)
    assert line["left"] == "2" and d["certified"] == "18000.00"

    # Finance bills the certified measurement; retention is held back.
    b_url = f"{P}/work-orders/{w['id']}/bills"
    assert client.post(b_url, headers=rohan, json={"measurement_ids": [m1["id"]], "reference": "PE/41"}).status_code == 403
    assert "certified work comes to" in client.post(b_url, headers=amit, json={"measurement_ids": [m1["id"]], "reference": "PE/41",
                                                                               "taxable": "20000"}).text
    held_before = _balance(client, amit, "210300")
    d = client.post(b_url, headers=amit, json={"measurement_ids": [m1["id"]], "reference": "PE/41", "taxable": "18000"}).json()
    b = d["bills"][-1]
    assert b["taxable"] == "18000.00" and b["gst"] == "3240.00" and b["retention"] == "1800.00" and b["tds"] == "360.00"
    assert b["total"] == "19080.00"                                          # 18000 + 3240 − 360 − 1800
    assert _balance(client, amit, "210300") - held_before == Decimal("-1800")  # credit balance
    assert "certified measurements" in client.post(b_url, headers=amit, json={"measurement_ids": [m1["id"]], "reference": "PE/42"}).text
    pay = client.post(f"/api/finance/bills/{b['id']}/payments", headers=amit, json={"amount": "19080", "date": d["bills"][-1]["date"]})
    assert pay.status_code in (200, 201), pay.text

    # Retention: early release needs a reason; then it becomes a payable of its own.
    r_url = f"{P}/work-orders/{w['id']}/release-retention"
    assert "not handed over" in client.post(r_url, headers=amit, json={}).text
    d = client.post(r_url, headers=amit, json={"note": "Subcontractor gave a bank guarantee instead"}).json()
    assert d["retention_released"] and d["bills"][-1]["kind"] == "retention" and d["bills"][-1]["total"] == "1800.00"
    assert _balance(client, amit, "210300") == held_before
    assert client.post(r_url, headers=amit, json={"note": "again please"}).status_code == 409

    # Closing gives back what was not measured.
    committed = Decimal(_project(client, amit, "PRJ-004")["committed_cost"])
    assert "Say why" in client.post(f"{P}/work-orders/{w['id']}/close", headers=rohan, json={"reason": ""}).text
    d = client.post(f"{P}/work-orders/{w['id']}/close", headers=rohan, json={"reason": "Earthing taken over by the customer's team"}).json()
    assert d["status"] == "closed" and d["released_value"] == "21000.00"
    assert Decimal(_project(client, amit, "PRJ-004")["committed_cost"]) == committed - 21000
    assert "approved work order" in client.post(m_url, headers=meera, json={"lines": [{"line_id": pits, "qty": 1}]}).text


def test_demo_work_order_and_access(client):
    rohan, meera, amit, suresh = _people(client)
    rows = client.get(f"{P}/work-orders?project=PRJ-002", headers=meera).json()
    w = next(x for x in rows if x["vendor"] == "Patil Electricals")
    assert w["status"] == "approved" and w["to_certify"] == 1
    d = client.get(f"{P}/work-orders/{w['id']}", headers=meera).json()
    assert d["retention_held"] == "10800.00" and d["bills"][0]["reference"] == "PE/RA-01"
    assert any(m["can_certify"] for m in d["measurements"])
    sales = login(client, "sales@iniksa.com")
    assert client.post(f"{P}/work-orders/{w['id']}/measurements", headers=sales, json={"lines": []}).status_code == 403
