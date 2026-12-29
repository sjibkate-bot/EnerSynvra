"""Stock control: material issue requests, issue against a request, consumption at site, physical counts,
reconciliation, valuation and reorder levels."""

from __future__ import annotations

from decimal import Decimal

import pytest

from .conftest import POSTGRES, login

pytestmark = pytest.mark.skipif(not POSTGRES, reason="PostgreSQL not reachable")

S = "/api/supply"


def _h(client, who):
    return login(client, f"{who}@iniksa.com")


def _store_qty(client, code):
    stock = client.get(f"{S}/stock", headers=_h(client, "purchase")).json()["store"]
    return Decimal(next((x["qty"] for x in stock if x["item_code"] == code), "0"))


def _site_row(client, project, code):
    d = client.get(f"{S}/projects/{project}/site-stock", headers=_h(client, "projects")).json()
    return next((r for r in d["rows"] if r["item_code"] == code), None), d


def test_issue_request_flow_from_site_to_store(client):
    start = _store_qty(client, "STR-RCC")
    assert start >= 10
    # Sales cannot ask the store for material.
    r = client.post(f"{S}/issue-requests", headers=_h(client, "sales"),
                    json={"project": "PRJ-002", "reason": "x", "lines": [{"item_code": "STR-RCC", "qty": "1"}]})
    assert r.status_code == 403
    # Purchase asks for material for PRJ-002; a reason is needed.
    bad = client.post(f"{S}/issue-requests", headers=_h(client, "purchase"),
                      json={"project": "PRJ-002", "lines": [{"item_code": "STR-RCC", "qty": "6"}]})
    assert bad.status_code == 422
    r = client.post(f"{S}/issue-requests", headers=_h(client, "purchase"),
                    json={"project": "PRJ-002", "reason": "Second row of structures", "needed_by": "2027-01-10",
                          "lines": [{"item_code": "STR-RCC", "qty": "6"}]})
    assert r.status_code == 201, r.text
    rid, number = r.json()["id"], r.json()["number"]
    assert number.startswith("MIR-")
    # It cannot be issued before approval.
    early = client.post(f"{S}/issues", headers=_h(client, "purchase"),
                        json={"project": "PRJ-002", "request_id": rid, "lines": [{"item_code": "STR-RCC", "qty": "2"}]})
    assert early.status_code == 422 and "not approved" in early.text
    # The person who asked cannot approve; the Purchase head can, and it shows in their approvals.
    assert client.post(f"{S}/issue-requests/{rid}/decision", headers=_h(client, "purchase"), json={"approve": True}).status_code == 403
    inbox = client.get("/api/approvals", headers=_h(client, "projects")).json()
    assert any(x["number"] == number for x in inbox["material_requests"])
    r = client.post(f"{S}/issue-requests/{rid}/decision", headers=_h(client, "projects"), json={"approve": True, "note": "OK"})
    assert r.status_code == 200, r.text
    # Issued in two parts; never beyond what was approved.
    r = client.post(f"{S}/issues", headers=_h(client, "purchase"),
                    json={"project": "PRJ-002", "request_id": rid, "lines": [{"item_code": "STR-RCC", "qty": "4"}]})
    assert r.status_code == 201, r.text
    d = client.get(f"{S}/issue-requests/{rid}", headers=_h(client, "purchase")).json()
    assert d["status"] == "part_issued" and d["lines"][0]["left"] == "2"
    over = client.post(f"{S}/issues", headers=_h(client, "purchase"),
                       json={"project": "PRJ-002", "request_id": rid, "lines": [{"item_code": "STR-RCC", "qty": "3"}]})
    assert over.status_code == 422 and "still to issue" in over.text
    wrong = client.post(f"{S}/issues", headers=_h(client, "purchase"),
                        json={"project": "PRJ-003", "request_id": rid, "lines": [{"item_code": "STR-RCC", "qty": "1"}]})
    assert wrong.status_code == 422
    r = client.post(f"{S}/issues", headers=_h(client, "purchase"),
                    json={"project": "PRJ-002", "request_id": rid, "lines": [{"item_code": "STR-RCC", "qty": "2"}]})
    assert r.status_code == 201, r.text
    d = client.get(f"{S}/issue-requests/{rid}", headers=_h(client, "purchase")).json()
    assert d["status"] == "issued" and len(d["issues"]) == 2
    assert _store_qty(client, "STR-RCC") == start - 6


def test_returned_request_needs_a_reason_and_can_be_withdrawn(client):
    r = client.post(f"{S}/issue-requests", headers=_h(client, "purchase"),
                    json={"project": "PRJ-003", "reason": "Spare", "lines": [{"item_code": "STR-RCC", "qty": "1"}]})
    rid = r.json()["id"]
    assert client.post(f"{S}/issue-requests/{rid}/decision", headers=_h(client, "projects"), json={"approve": False}).status_code == 422
    assert client.post(f"{S}/issue-requests/{rid}/withdraw", headers=_h(client, "projects")).status_code == 403
    assert client.post(f"{S}/issue-requests/{rid}/withdraw", headers=_h(client, "purchase")).json()["status"] == "withdrawn"


def test_consumption_and_site_count_reconcile(client):
    row, d = _site_row(client, "PRJ-002", "STR-RCC")
    assert row is not None
    have = Decimal(row["closing"])
    assert have > 0
    # Cannot use more than is at the site.
    too = client.post(f"{S}/projects/PRJ-002/consumption", headers=_h(client, "projects"),
                      json={"used_on": "2026-12-20", "lines": [{"item_code": "STR-RCC", "qty": str(have + 1)}]})
    assert too.status_code == 422
    r = client.post(f"{S}/projects/PRJ-002/consumption", headers=_h(client, "projects"),
                    json={"used_on": "2026-12-20", "task": "Structure erection", "lines": [{"item_code": "STR-RCC", "qty": "3"}]})
    assert r.status_code == 201, r.text
    assert r.json()["number"].startswith("CON-")
    row, _ = _site_row(client, "PRJ-002", "STR-RCC")
    assert Decimal(row["consumed"]) >= 3 and Decimal(row["closing"]) == have - 3
    # A site count that differs needs a reason, then the books follow the count.
    book = Decimal(row["closing"])
    bad = client.post(f"{S}/counts", headers=_h(client, "projects"),
                      json={"location": "PRJ-002", "lines": [{"item_code": "STR-RCC", "counted": str(book - 1)}]})
    assert bad.status_code == 422 and "say why" in bad.text
    r = client.post(f"{S}/counts", headers=_h(client, "projects"),
                    json={"location": "PRJ-002", "counted_on": "2026-12-21",
                          "lines": [{"item_code": "STR-RCC", "counted": str(book - 1), "reason": "One set damaged in handling"}]})
    assert r.status_code == 201, r.text
    assert r.json()["posted"] is False  # site material is already project cost: no journal
    row, d = _site_row(client, "PRJ-002", "STR-RCC")
    assert Decimal(row["closing"]) == book - 1 and Decimal(row["adjusted"]) == -1
    assert row["last_count"]["difference"] == "-1"
    # The project's materials list is shown beside what was used, to read use against plan.
    assert "planned" in row and any(r["planned"] is not None for r in d["rows"])


def test_store_count_posts_the_difference_and_books_still_agree(client):
    start = _store_qty(client, "STR-RCC")
    # Someone without Procurement edit access cannot count the store.
    assert client.post(f"{S}/counts", headers=_h(client, "sales"),
                       json={"location": "STORE", "lines": [{"item_code": "STR-RCC", "counted": "1"}]}).status_code == 403
    r = client.post(f"{S}/counts", headers=_h(client, "purchase"),
                    json={"location": "STORE", "lines": [{"item_code": "STR-RCC", "counted": str(start - 2), "reason": "Two sets missing"}]})
    assert r.status_code == 201, r.text
    assert r.json()["posted"] is True and Decimal(r.json()["value_difference"]) < 0
    assert _store_qty(client, "STR-RCC") == start - 2
    checks = client.get(f"{S}/checks", headers=_h(client, "finance")).json()
    assert checks["stock"]["difference"] == "0.00"
    ctl = client.get(f"{S}/stock-control", headers=_h(client, "purchase")).json()
    rec = next(r for r in ctl["store"]["rows"] if r["item_code"] == "STR-RCC")
    assert Decimal(rec["adjusted"]) <= -2 and Decimal(rec["closing"]) == start - 2
    val = ctl["valuation"]
    assert val["method"] == "Weighted average cost"
    item = next(r for r in val["rows"] if r["item_code"] == "STR-RCC")
    assert Decimal(item["value"]) == (Decimal(item["qty"]) * Decimal(item["rate"])).quantize(Decimal("0.01")) or abs(
        Decimal(item["value"]) - Decimal(item["qty"]) * Decimal(item["rate"])) < 1
    # Ledger shows the count difference on the stock card.
    card = client.get(f"{S}/stock-card", params={"item": "STR-RCC"}, headers=_h(client, "purchase")).json()
    assert any(x["kind"] == "count_adjust" for x in card["rows"])


def test_reorder_list_shows_items_at_or_below_their_level(client):
    h = _h(client, "demo")
    it = client.get(f"{S}/item-master/STR-RCC", headers=h).json()
    r = client.put(f"{S}/item-master/STR-RCC", headers=h, json={**it, "reorder_level": "500"})
    assert r.status_code == 200, r.text
    ctl = client.get(f"{S}/stock-control", headers=h).json()
    low = next(x for x in ctl["reorder"] if x["item_code"] == "STR-RCC")
    assert Decimal(low["reorder_level"]) == 500 and Decimal(low["suggest"]) > 0
