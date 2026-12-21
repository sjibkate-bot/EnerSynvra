"""The water treatment pack: templates, a water opportunity sized and designed in KLD, quoted and opened as a project,
materials from a template, and the Pollution Control Board consents."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from .conftest import POSTGRES, login

pytestmark = pytest.mark.skipif(not POSTGRES, reason="PostgreSQL not reachable")

E = "/api/engineering"
LEAD = {"company_name": "Satara Sugar and Distillery", "contact_name": "Pradeep Mane", "phone": "+91 98220 44120",
        "email": "pradeep@satarasugar.example", "city": "Satara", "state": "Maharashtra", "industry": "Food processing", "source": "referral",
        "tariff_category": "HT", "monthly_bill_inr": "900000", "sanctioned_load_kva": "800", "roof_area_sqm": "4000",
        "owner": "Ananya Kulkarni"}


def _templates(client, h, kind):
    return {t["name"]: t for t in client.get(f"{E}/bom-templates?kind={kind}", headers=h).json()["templates"]}


def test_bom_templates_are_managed(client):
    sneha, sales = login(client), login(client, "sales@iniksa.com")
    t = _templates(client, sneha, "water")
    assert {"RO plant, brackish water", "STP, MBBR", "ETP, physico-chemical and biological"} <= set(t)
    body = {"kind": "panels", "name": "Starter panel, 2 pumps", "lines": [{"item_code": "ENC-MS-800", "basis": "per_set", "qty": "1"},
                                                                          {"item_code": "CTR-CONT-32", "basis": "per_set", "qty": "2"}]}
    assert client.post(f"{E}/bom-templates", headers=sales, json=body).status_code == 403
    assert "not an active item" in client.post(f"{E}/bom-templates", headers=sneha, json={**body, "lines": [{"item_code": "NOPE", "qty": 1}]}).text
    assert "how the quantity" in client.post(f"{E}/bom-templates", headers=sneha,
                                              json={**body, "lines": [{"item_code": "ENC-MS-800", "basis": "per_kld", "qty": 1}]}).text
    assert "treatment process" in client.post(f"{E}/bom-templates", headers=sneha, json={**body, "kind": "water"}).text
    r = client.post(f"{E}/bom-templates", headers=sneha, json=body)
    assert r.status_code == 201 and r.json()["line_count"] == 2
    assert client.post(f"{E}/bom-templates", headers=sneha, json=body).status_code == 409
    upd = client.put(f"{E}/bom-templates/{r.json()['id']}", headers=sneha, json={**body, "active": False}).json()
    assert upd["active"] is False


def test_water_opportunity_design_quote_project(client):
    ananya, meera, sneha = login(client, "sales@iniksa.com"), login(client, "projects@iniksa.com"), login(client)
    lead = client.post("/api/crm/leads", json=LEAD, headers=ananya).json()
    q = lambda **b: client.post(f"/api/crm/leads/{lead['id']}/qualify", headers=ananya, json={"title": "Distillery ETP upgrade", **b})  # noqa: E731
    assert "KLD" in q(kind="water").text
    assert "expected value" in q(kind="water", capacity_kld="150").text
    r = q(kind="water", capacity_kld="150", value_inr="9500000")
    assert r.status_code == 200, r.text
    opp_id = r.json()["opportunity_id"]
    o = client.get(f"/api/crm/opportunities/{opp_id}", headers=ananya).json()
    assert o["kind"] == "water" and o["capacity_kld"] == "150.00" and o["size_tier"] is None

    eng = client.get(f"{E}/opportunities/{opp_id}", headers=meera).json()
    assert eng["kind"] == "water" and any(t["name"].startswith("ETP") for t in eng["templates"])
    etp = next(t for t in eng["templates"] if t["name"].startswith("ETP"))
    ro = _templates(client, meera, "water")["RO plant, brackish water"]
    assert client.post(f"{E}/designs/from-template", headers=meera, json={"opportunity_id": opp_id, "template_id": _templates(
        client, meera, "panels")["Pump control panel, DOL, with PLC"]["id"]}).status_code == 422          # a panel template on a water deal
    d = client.post(f"{E}/designs/from-template", headers=meera, json={"opportunity_id": opp_id, "template_id": etp["id"]}).json()
    assert d["kind"] == "water" and d["results"]["capacity"] == "150" and d["results"]["flow_m3h"] == "7.5"
    assert client.post(f"{E}/designs/from-template", headers=meera, json={"opportunity_id": opp_id, "template_id": etp["id"]}).status_code == 409

    url = f"{E}/designs/{d['id']}"
    inputs = {**d["inputs"], "inlet": {"ph": "4.5", "bod": "3000", "cod": "12000", "tss": "800"},
              "outlet": {"ph": "7.5", "bod": "45", "cod": "250", "tss": "100"}}
    p = client.post(f"{E}/designs/preview", headers=meera, json={"kind": "water", "inputs": inputs}).json()
    checks = {c["key"]: c for c in p["results"]["checks"]}
    assert checks["target-bod"]["status"] == "fail" and checks["biodegradable"]["status"] == "warn"
    assert p["results"]["loads"]["bod"] == "450" and p["results"]["removal"]["bod"] == "98.5"
    client.put(url, headers=meera, json={"kind": "water", "inputs": inputs, "notes": ""})
    assert client.post(f"{url}/approve", headers=meera).status_code == 422          # failing check
    inputs["outlet"]["bod"] = "30"
    saved = client.put(url, headers=meera, json={"kind": "water", "inputs": inputs, "notes": "Distillery spent wash pre-treated"}).json()
    assert saved["results"]["ok"]
    # The bill of materials is editable as for solar.
    pump = next(b for b in saved["bom"] if b["code"] == "PMP-CF-5")
    saved = client.put(url, headers=meera, json={"kind": "water", "inputs": inputs, "bom_overrides": {"PMP-CF-5": "8"}, "notes": ""}).json()
    assert next(b for b in saved["bom"] if b["code"] == "PMP-CF-5")["qty"] == "8" and pump["qty"] == "6"
    a = client.post(f"{url}/approve", headers=meera).json()
    assert a["status"] == "approved"
    # A revision keeps the kind.
    rev = client.post(f"{url}/revise", headers=meera).json()
    assert rev["kind"] == "water" and rev["revision"] == 2
    client.put(f"{E}/designs/{rev['id']}", headers=meera, json={"kind": "water", "inputs": {**inputs, "capacity": "180"}, "notes": ""})
    client.post(f"{E}/designs/{rev['id']}/approve", headers=meera)
    assert client.get(f"/api/crm/opportunities/{opp_id}", headers=ananya).json()["capacity_kld"] == "180.00"
    del ro

    qt = client.post("/api/commercial/quotes", headers=ananya, json={"design_id": rev["id"]}).json()
    assert qt["design"]["kind"] == "water" and qt["savings"] is None and qt["design"]["capacity"] == "180"
    # Water plants are billed on equipment and erection, not modules and a net meter.
    assert [t["percent"] for t in qt["payment_terms"]] == ["30", "40", "20", "10"] and "net-meter" not in str(qt["payment_terms"])
    assert "Pollution Control Board" in qt["customer_note"]
    assert Decimal(qt["totals"]["price"]) > 0
    fin = client.post(f"/api/commercial/quotes/{qt['id']}/finalise", headers=ananya).json()
    if fin["status"] != "approved":
        for who in ("projects@iniksa.com", "finance@iniksa.com", "owner@iniksa.com"):
            cur = client.get(f"/api/commercial/quotes/{qt['id']}", headers=ananya).json()
            if cur["status"] == "approved":
                break
            client.post(f"/api/commercial/quotes/{qt['id']}/approve", headers=login(client, who), json={"note": "Water plant pricing checked"})
    assert client.get(f"/api/commercial/quotes/{qt['id']}", headers=ananya).json()["status"] == "approved"
    tpl = next(t for t in client.get("/api/execution/templates", headers=meera).json() if t["name"].startswith("Water"))
    prj = client.post(f"/api/commercial/quotes/{qt['id']}/project", headers=meera,
                      json={"template_id": tpl["id"], "start_date": (dt.date.today() + dt.timedelta(days=3)).isoformat()})
    assert prj.status_code == 201, prj.text
    code = prj.json()["code"]
    p = next(x for x in client.get("/api/projects", headers=meera).json() if x["code"] == code)
    assert p["kind"] == "water" and p["capacity_kld"] == "180.00" and p["capacity_kwp"] == "0.00"
    mats = client.get(f"/api/supply/projects/{code}", headers=login(client, "purchase@iniksa.com")).json()["materials"]
    assert any(m["item_code"] == "MDA-TUBE" for m in mats)


def test_materials_from_a_template_and_consents(client):
    rohan, meera, sales = login(client, "purchase@iniksa.com"), login(client, "projects@iniksa.com"), login(client, "sales@iniksa.com")
    p = client.get("/api/supply/projects/PRJ-007", headers=rohan).json()
    assert p["materials"] and any(m["item_code"] == "BLW-TL-10" for m in p["materials"])
    panel = _templates(client, meera, "panels")["Pump control panel, DOL, with PLC"]
    r = client.post("/api/supply/projects/PRJ-007/materials/from-template", headers=rohan, json={"template_id": panel["id"], "capacity": "2"})
    assert r.status_code == 409                                    # it already has a list

    c = client.get("/api/execution/projects/PRJ-007/consents", headers=meera).json()
    states = {x["consent_type"]: x["state"] for x in c["items"]}
    assert states == {"cte": "ok", "hazardous_waste": "renew", "cto": "to_apply", "groundwater_noc": "waiting"}
    all_ = client.get("/api/execution/consents", headers=meera).json()
    assert all_["due"] >= 1 and all_["items"][0]["state"] in ("expired", "renew")
    url = "/api/execution/projects/PRJ-007/consents"
    cto = next(x for x in c["items"] if x["consent_type"] == "cto")
    upd = lambda body: client.put(f"{url}/{cto['id']}", headers=meera, json={"consent_type": "cto", **body})  # noqa: E731
    today = dt.date.today()
    assert "date it was applied" in upd({"status": "applied"}).text
    assert "consent number" in upd({"status": "granted", "applied_on": str(today - dt.timedelta(days=30)), "granted_on": str(today)}).text
    assert "valid till" in upd({"status": "granted", "applied_on": str(today - dt.timedelta(days=30)), "granted_on": str(today),
                                "reference": "MPCB/CTO/RTN/2027/0101"}).text
    assert "in the future" in upd({"status": "applied", "applied_on": str(today + dt.timedelta(days=2))}).text
    r = upd({"status": "granted", "applied_on": str(today - dt.timedelta(days=30)), "granted_on": str(today),
             "reference": "MPCB/CTO/RTN/2027/0101", "valid_till": str(today + dt.timedelta(days=365 * 5)), "renew_days": 120})
    assert r.status_code == 200
    assert next(x for x in r.json()["items"] if x["consent_type"] == "cto")["state"] == "ok"
    add = client.post(url, headers=meera, json={"consent_type": "other", "authority": "Fire department", "status": "to_apply"})
    assert add.status_code == 201 and len(add.json()["items"]) == 5
    if client.get("/api/projects", headers=sales).status_code == 200:
        assert client.post(url, headers=sales, json={"consent_type": "other"}).status_code == 403


def test_enquiry_type_from_the_first_contact(client):
    sales = login(client, "sales@iniksa.com")
    base = {**LEAD, "company_name": "Kolhapur Foundry Cluster", "phone": "+91 98220 77310", "email": "ops@kfc-cluster.example"}
    # A water enquiry keeps its KLD and drops the solar energy profile.
    r = client.post("/api/crm/leads", headers=sales, json={**base, "kind": "water", "capacity_kld": "75", "panel_count": 4})
    assert r.status_code == 201, r.text
    w = r.json()
    assert (w["kind"], w["kind_label"], w["capacity_kld"], w["panel_count"]) == ("water", "Water treatment", "75.00", None)
    assert w["estimated_kwp"] is None and w["monthly_bill_inr"] is None and w["tariff_category"] is None
    # Changing it to control panels is logged and keeps only the panel count.
    upd = client.put(f"/api/crm/leads/{w['id']}", headers=sales, json={**base, "kind": "panels", "panel_count": 8, "capacity_kld": "75"}).json()
    assert (upd["kind"], upd["capacity_kld"], upd["panel_count"]) == ("panels", None, 8)
    assert client.post("/api/crm/leads", headers=sales, json={**base, "company_name": "X Panels", "kind": "panels", "panel_count": 0}).status_code == 422
    # A solar enquiry is as before.
    s = client.post("/api/crm/leads", headers=sales, json={**base, "company_name": "Kolhapur Solar Buyer", "phone": "+91 98220 77311",
                                                            "email": "buy@kolsolar.example"}).json()
    assert s["kind"] == "solar" and Decimal(s["estimated_kwp"]) > 0 and s["capacity_kld"] is None
    # The demo has a water and a panels enquiry waiting.
    kinds = {l["company_name"]: l["kind"] for l in client.get("/api/crm/leads", headers=sales).json()}
    assert kinds.get("Ratnagiri Seafood Exports") == "water" and kinds.get("Shirdi Agro Pumps") == "panels"
