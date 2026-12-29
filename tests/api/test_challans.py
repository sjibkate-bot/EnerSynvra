"""Delivery challans and e-way bill details for material leaving the store or a site."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from .conftest import POSTGRES, login

pytestmark = pytest.mark.skipif(not POSTGRES, reason="PostgreSQL not reachable")

S = "/api/supply"


def _h(client, who):
    return login(client, f"{who}@iniksa.com")


@pytest.fixture(scope="module", autouse=True)
def give_the_stock_back(client):
    """These tests issue most of the demo store; put it back afterwards so later tests have stock to work with."""
    yield
    meera = login(client, "projects@iniksa.com")
    for code in ("PRJ-002", "PRJ-004"):
        rows = client.get(f"{S}/projects/{code}/site-stock", headers=meera).json()["rows"]
        have = next((r["closing"] for r in rows if r["item_code"] == "STR-RCC"), "0")
        if Decimal(have) > 0:
            r = client.post(f"{S}/projects/{code}/returns", headers=meera, json={"reason": "Test clean-up", "lines": [{"item_code": "STR-RCC", "qty": have}]})
            assert r.status_code == 201, r.text


def _issue(client, project, qty):
    r = client.post(f"{S}/issues", headers=_h(client, "purchase"), json={"project": project, "lines": [{"item_code": "STR-RCC", "qty": str(qty)}]})
    assert r.status_code == 201, r.text
    iss = next(x for x in client.get(f"{S}/stock", headers=_h(client, "purchase")).json()["issues"] if x["number"] == r.json()["number"])
    return iss["id"]


def _challan(client, kind, ref, **kw):
    return client.post(f"{S}/challans", headers=_h(client, "purchase"), json={"kind": kind, "ref_id": ref, **kw})


def test_challan_needs_the_store_and_site_addresses_first(client):
    ref = _issue(client, "PRJ-002", 1)
    r = _challan(client, "issue", ref)
    assert r.status_code == 422 and "store's address" in r.text, r.text
    h = _h(client, "purchase")
    assert client.put(f"{S}/challans/settings", headers=h, json={"address": "Plot 14, MIDC Bhosari", "place": "Pune", "pin": "41102"}).status_code == 422
    r = client.put(f"{S}/challans/settings", headers=h, json={"address": "Plot 14, MIDC Bhosari\nPune", "place": "Pune", "pin": "411026"})
    assert r.status_code == 200 and r.json()["state"] == "Maharashtra", r.text
    r = _challan(client, "issue", ref)
    assert r.status_code == 422 and "site's address, PIN code" in r.text, r.text
    assert client.put(f"{S}/projects/PRJ-002/site-address", headers=h, json={"site_address": "x", "site_pin": "4110"}).status_code == 422
    assert client.put(f"{S}/projects/PRJ-002/site-address", headers=h, json={"site_address": "Bhosari cold store, Gat 22", "site_pin": "411039",
                                                                            "site_distance_km": "9000"}).status_code == 422
    r = client.put(f"{S}/projects/PRJ-002/site-address", headers=h,
                   json={"site_address": "Bhosari cold store, Gat 22, Pune", "site_pin": "411039", "site_distance_km": 180})
    assert r.status_code == 200 and r.json()["site_state"] == "Maharashtra"
    r = _challan(client, "issue", ref)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["number"].startswith("DC-") and c["from"]["label"] == "Our store" and c["to"]["label"] == "PRJ-002 site"
    assert c["from"]["gstin"] == c["to"]["gstin"] == "27AAGCI5501N1Z3" and c["reason"] == "own_use"
    assert c["distance_km"] == 180 and not c["inter_state"] and not c["ewb_required"] and c["ewb_status"] == "not_needed"
    assert c["lines"][0]["hsn"] == "730890" and c["lines"][0]["uqc"] == "SET" and c["tax_value"] == "0.00"
    # One challan per movement.
    assert _challan(client, "issue", ref).status_code == 409
    issues = client.get(f"{S}/stock", headers=h).json()
    assert issues["challan_of"][ref]["number"] == c["number"]


def test_e_way_bill_needed_above_the_limit_and_between_states(client):
    h = _h(client, "purchase")
    c = _challan(client, "issue", _issue(client, "PRJ-002", 13)).json()  # 13 x 4,100 = 53,300 within Maharashtra
    assert c["ewb_required"] and c["ewb_limit"] == "50000.00" and c["consignment_value"] == "53300.00"
    # A state with a higher limit within the state (for example ₹1 lakh).
    client.put(f"{S}/challans/settings", headers=h, json={"address": "Plot 14, MIDC Bhosari\nPune", "place": "Pune", "pin": "411026",
                                                          "intra_state_limit": "100000"})
    c = _challan(client, "issue", _issue(client, "PRJ-002", 13)).json()
    assert not c["ewb_required"] and c["ewb_limit"] == "100000.00"
    # Between states the limit is always ₹50,000.
    client.put(f"{S}/projects/PRJ-004/site-address", headers=h, json={"site_address": "Makarpura GIDC, Vadodara", "site_pin": "390010"})
    c = _challan(client, "issue", _issue(client, "PRJ-004", 13)).json()
    assert c["inter_state"] and c["ewb_required"] and c["ewb_limit"] == "50000.00" and c["to"]["state_code"] == "24"
    assert c["distance_km"] is None and "distance" in c["missing"] and not c["ready_for_portal"]


def test_transport_details_are_checked(client):
    h = _h(client, "purchase")
    cid = next(c["id"] for c in client.get(f"{S}/challans", headers=h).json()["challans"] if c["inter_state"])
    assert "does not look like a vehicle number" in client.put(f"{S}/challans/{cid}", headers=h, json={"vehicle_no": "HELLO"}).text
    assert "15-character" in client.put(f"{S}/challans/{cid}", headers=h, json={"transporter_id": "ABC"}).text
    assert client.put(f"{S}/challans/{cid}", headers=h, json={"distance_km": 0}).status_code == 422
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    assert client.put(f"{S}/challans/{cid}", headers=h, json={"trans_doc_date": tomorrow}).status_code == 422
    r = client.put(f"{S}/challans/{cid}", headers=h, json={"vehicle_no": "gj 06 ab-4521", "distance_km": 430, "transporter_name": "Shree Logistics",
                                                          "trans_doc_no": "LR-7781", "driver": "Ramesh Patil"})
    assert r.status_code == 200 and r.json()["vehicle_no"] == "GJ06AB4521" and r.json()["ready_for_portal"], r.text


def test_the_portal_file_and_recording_the_e_way_bill(client):
    h = _h(client, "purchase")
    rows = client.get(f"{S}/challans", headers=h).json()["challans"]
    inter = next(c for c in rows if c["inter_state"])
    f = client.post(f"{S}/challans/ewb-file", headers=h, json={"ids": [inter["id"]]})
    assert f.status_code == 200 and "attachment" in f.headers["content-disposition"]
    b = f.json()["billLists"][0]
    assert b["docType"] == "CHL" and b["docNo"] == inter["number"] and b["subSupplyType"] == "5" and b["supplyType"] == "O"
    assert b["fromGstin"] == b["toGstin"] == "27AAGCI5501N1Z3" and b["fromStateCode"] == 27 and b["toStateCode"] == 24
    assert b["fromPincode"] == 411026 and b["toPincode"] == 390010 and b["transDistance"] == "430" and b["vehicleNo"] == "GJ06AB4521"
    assert b["itemList"][0] == {"itemNo": 1, "productName": "Elevated GI structure, RCC roof", "productDesc": "Elevated GI structure, RCC roof",
                                "hsnCode": 730890, "quantity": 13.0, "qtyUnit": "SET", "taxableAmount": 53300.0, "sgstRate": 0, "cgstRate": 0,
                                "igstRate": 0, "cessRate": 0, "cessNonadvol": 0}
    assert b["totInvValue"] == 53300.0 and b["docDate"] == dt.date.today().strftime("%d/%m/%Y")
    cid = inter["id"]
    assert client.post(f"{S}/challans/{cid}/ewb", headers=h, json={"ewb_no": "12345"}).status_code == 422
    r = client.post(f"{S}/challans/{cid}/ewb", headers=h, json={"ewb_no": "3410 1234 5678"})
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["ewb_no"] == "341012345678" and c["ewb_status"] == "generated"
    assert c["ewb_valid_until"] == (dt.date.today() + dt.timedelta(days=3)).isoformat()  # 430 km: three days
    assert client.post(f"{S}/challans/{cid}/ewb", headers=h, json={"ewb_no": "341012345679"}).status_code == 409
    other = next(x for x in rows if x["id"] != cid)
    client.put(f"{S}/challans/{other['id']}", headers=h, json={"distance_km": 20})
    assert client.post(f"{S}/challans/{other['id']}/ewb", headers=h, json={"ewb_no": "341012345678"}).status_code == 409
    # No file for a challan that already has its e-way bill.
    assert client.post(f"{S}/challans/ewb-file", headers=h, json={"ids": [cid]}).status_code == 422
    # Over-dimensional cargo: a day per 20 km.
    r = client.put(f"{S}/challans/{cid}", headers=h, json={"odc": True})
    assert r.json()["ewb_valid_until"] == (dt.date.today() + dt.timedelta(days=22)).isoformat()


def test_returns_and_transfers_get_challans_too(client):
    h, meera = _h(client, "purchase"), _h(client, "projects")
    r = client.post(f"{S}/projects/PRJ-002/returns", headers=meera, json={"reason": "Spare", "lines": [{"item_code": "STR-RCC", "qty": "2"}]})
    assert r.status_code == 201, r.text
    ret = r.json()["id"]
    c = _challan(client, "return", ret).json()
    assert c["kind"] == "return" and c["from"]["label"] == "PRJ-002 site" and c["to"]["label"] == "Our store" and c["distance_km"] == 180
    r = client.post(f"{S}/projects/PRJ-002/transfers", headers=meera, json={"to_project": "PRJ-004", "reason": "Short", "lines": [{"item_code": "STR-RCC", "qty": "1"}]})
    trf = r.json()["id"]
    assert _challan(client, "return", trf).status_code == 404  # wrong kind
    c = _challan(client, "transfer", trf).json()
    assert c["from"]["label"] == "PRJ-002 site" and c["to"]["label"] == "PRJ-004 site" and c["inter_state"]
    d = client.get(f"{S}/projects/PRJ-002/site-stock", headers=meera).json()
    assert d["challan_of"][trf]["number"] == c["number"]


def test_only_the_site_team_and_purchase_make_challans(client):
    sales = _h(client, "sales")
    assert client.post(f"{S}/challans", headers=sales, json={"kind": "issue", "ref_id": "x"}).status_code == 403
    assert client.put(f"{S}/challans/settings", headers=_h(client, "projects"), json={}).status_code in (403, 422)
