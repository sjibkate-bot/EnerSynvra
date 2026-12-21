"""Comments, change log, attachments and record editing for leads and opportunities."""

from __future__ import annotations

import pytest

from enersynvra.platform import files

from .conftest import POSTGRES, login

pytestmark = pytest.mark.skipif(not POSTGRES, reason="PostgreSQL not reachable")

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
EXE = b"MZ\x90\x00" + b"\x00" * 64


def first_lead(client, h, status="new"):
    return next(l for l in client.get(f"/api/crm/leads?status={status}", headers=h).json())


def upload(client, h, entity, eid, category, name, data):
    return client.post(f"/api/records/{entity}/{eid}/attachments", headers=h, data={"category": category},
                       files={"file": (name, data, "application/octet-stream")})


def test_comment_and_activity(client):
    h = login(client, "sales@iniksa.com")
    lead = first_lead(client, h)
    r = client.post(f"/api/records/lead/{lead['id']}/comments", json={"body": "Customer asked for a call on Monday."}, headers=h)
    assert r.status_code == 201
    act = client.get(f"/api/records/lead/{lead['id']}/activity", headers=h).json()
    assert act[0]["kind"] == "comment" and act[0]["author_name"] == "Ananya Kulkarni"
    assert client.post(f"/api/records/lead/{lead['id']}/comments", json={"body": "   "}, headers=h).status_code == 422


@pytest.mark.parametrize("category,name,data,ctype", [
    ("electricity_bill", "bill.pdf", PDF, "application/pdf"),
    ("electricity_bill", "bill.png", PNG, "image/png"),
    ("electricity_bill", "bill.jpg", JPEG, "image/jpeg"),
    ("site_photo", "roof.jpg", JPEG, "image/jpeg"),
    ("site_video", "walkthrough.mp4", MP4, "video/mp4"),
])
def test_upload_accepted_types(client, category, name, data, ctype):
    h = login(client, "sales@iniksa.com")
    lead = first_lead(client, h)
    r = upload(client, h, "lead", lead["id"], category, name, data)
    assert r.status_code == 201, r.text
    assert r.json()["content_type"] == ctype and r.json()["size_bytes"] == len(data)


@pytest.mark.parametrize("category,name,data,message", [
    ("electricity_bill", "bill.pdf", EXE, "must be one of"),          # content checked, not the name
    ("electricity_bill", "bill.mp4", MP4, "must be one of"),          # a video is not a bill
    ("site_video", "clip.mp4", JPEG, "must be one of"),
    ("unknown", "x.pdf", PDF, "Choose what kind"),
    ("site_photo", "empty.jpg", b"", "empty"),
])
def test_upload_rejected(client, category, name, data, message):
    h = login(client, "sales@iniksa.com")
    lead = first_lead(client, h)
    r = upload(client, h, "lead", lead["id"], category, name, data)
    assert r.status_code == 422 and message in r.text


def test_size_limit(client, monkeypatch):
    monkeypatch.setitem(files.CATEGORIES["site_photo"], "max_bytes", 1000)
    h = login(client, "sales@iniksa.com")
    lead = first_lead(client, h)
    r = upload(client, h, "lead", lead["id"], "site_photo", "big.jpg", JPEG + b"\x00" * 5000)
    assert r.status_code == 422 and "up to" in r.text


def test_download_through_short_lived_link(client):
    h = login(client, "sales@iniksa.com")
    lead = first_lead(client, h)
    att = upload(client, h, "lead", lead["id"], "electricity_bill", "march-bill.pdf", PDF).json()
    url = client.get(f"/api/attachments/{att['id']}/link", headers=h).json()["url"]
    r = client.get(url)  # no login header: the signed link is enough
    assert r.status_code == 200 and r.content == PDF and r.headers["content-type"] == "application/pdf"
    assert client.get(url.replace("token=", "token=x")).status_code == 403
    other = client.get(f"/api/files/{att['id']}?token=forged").status_code
    assert other == 403


def test_finance_can_comment_but_not_upload(client):
    h = login(client, "finance@iniksa.com")
    lead = first_lead(client, login(client))
    assert client.post(f"/api/records/lead/{lead['id']}/comments", json={"body": "Check credit terms."}, headers=h).status_code == 201
    assert upload(client, h, "lead", lead["id"], "site_photo", "a.jpg", JPEG).status_code == 403


def test_remove_file_keeps_audit(client):
    h = login(client, "sales@iniksa.com")
    lead = first_lead(client, h)
    att = upload(client, h, "lead", lead["id"], "other", "notes.pdf", PDF).json()
    assert client.delete(f"/api/attachments/{att['id']}", headers=login(client, "rahul@iniksa.com")).status_code == 403
    assert client.delete(f"/api/attachments/{att['id']}", headers=h).status_code == 200
    ids = [a["id"] for a in client.get(f"/api/records/lead/{lead['id']}/attachments", headers=h).json()]
    assert att["id"] not in ids
    act = client.get(f"/api/records/lead/{lead['id']}/activity", headers=h).json()
    assert any(a["body"] == "Removed file: notes.pdf" for a in act)


def test_edit_lead_logs_changes_and_reestimates(client):
    h = login(client, "sales@iniksa.com")
    lead = first_lead(client, h, "contacted")
    body = {k: lead[k] for k in ("company_name", "contact_name", "designation", "phone", "email", "gstin", "city", "state",
                                 "industry", "source", "tariff_category", "monthly_bill_inr", "sanctioned_load_kva",
                                 "roof_area_sqm", "owner", "notes")}
    r = client.put(f"/api/crm/leads/{lead['id']}", json={**body, "roof_area_sqm": "1000", "designation": "Managing director"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["estimated_kwp"] == "100.00"
    change = client.get(f"/api/records/lead/{lead['id']}/activity", headers=h).json()[0]
    assert change["kind"] == "change" and "Roof area:" in change["body"] and "Designation:" in change["body"]


def test_qualified_lead_files_follow_the_opportunity(client):
    h = login(client, "sales@iniksa.com")
    lead = first_lead(client, h)
    upload(client, h, "lead", lead["id"], "electricity_bill", "bill-for-opp.pdf", PDF)
    client.post(f"/api/records/lead/{lead['id']}/comments", json={"body": "Bill received."}, headers=h)
    opp_id = client.post(f"/api/crm/leads/{lead['id']}/qualify", json={"title": "Rooftop", "capacity_kwp": "200"}, headers=h).json()["opportunity_id"]
    atts = client.get(f"/api/records/opportunity/{opp_id}/attachments", headers=h).json()
    assert any(a["filename"] == "bill-for-opp.pdf" and a["from_lead"] for a in atts)
    act = client.get(f"/api/records/opportunity/{opp_id}/activity", headers=h).json()
    assert any(a["body"] == "Bill received." and a["from_lead"] for a in act)
    detail = client.get(f"/api/crm/opportunities/{opp_id}", headers=h).json()
    assert detail["lead"]["id"] == lead["id"]


def test_edit_opportunity(client):
    h = login(client, "sales@iniksa.com")
    opp = next(o for o in client.get("/api/crm/opportunities", headers=h).json() if o["stage"] == "design" and o["kind"] == "solar")
    r = client.put(f"/api/crm/opportunities/{opp['id']}", headers=h, json={
        "title": opp["title"], "capacity_kwp": "500", "value_inr": opp["value"], "expected_close": opp["expected_close"], "owner": opp["owner"]})
    assert r.status_code == 200 and r.json()["capacity_kwp"] == "500.00"
    act = client.get(f"/api/records/opportunity/{opp['id']}/activity", headers=h).json()
    assert act[0]["body"].startswith("Capacity (kWp):")
    won = next(o for o in client.get("/api/crm/opportunities", headers=h).json() if o["stage"] == "won")
    r = client.put(f"/api/crm/opportunities/{won['id']}", headers=h, json={
        "title": "x" * 5, "capacity_kwp": "1", "value_inr": "1", "owner": won["owner"]})
    assert r.status_code == 409


def test_other_tenant_cannot_see_records(client):
    h = login(client, "sales@iniksa.com")
    lead = first_lead(client, h)
    att = upload(client, h, "lead", lead["id"], "site_photo", "x.jpg", JPEG).json()
    o = login(client, "other@example.com")
    assert client.get(f"/api/records/lead/{lead['id']}/activity", headers=o).status_code == 404
    assert client.get(f"/api/crm/leads/{lead['id']}", headers=o).status_code == 404
    assert client.get(f"/api/attachments/{att['id']}/link", headers=o).status_code == 404
