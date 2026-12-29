"""Trying to break stock control the way a site, a store and an auditor would: bad numbers, double clicks, two people
at once, serial-numbered panels and inverters, backdated and future dates, surplus found on a count, unwanted
material going back to the store."""

from __future__ import annotations

import datetime as dt
import threading
from decimal import Decimal

import pytest

from .conftest import POSTGRES, login

pytestmark = pytest.mark.skipif(not POSTGRES, reason="PostgreSQL not reachable")

S = "/api/supply"
TOMORROW = (dt.date.today() + dt.timedelta(days=1)).isoformat()
YESTERDAY = (dt.date.today() - dt.timedelta(days=1)).isoformat()


def _h(client, who):
    return login(client, f"{who}@iniksa.com")


def _approved_request(client, project, lines, reason="Robustness"):
    r = client.post(f"{S}/issue-requests", headers=_h(client, "purchase"), json={"project": project, "reason": reason, "lines": lines})
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    assert client.post(f"{S}/issue-requests/{rid}/decision", headers=_h(client, "projects"), json={"approve": True}).status_code == 200
    return rid


def _store_has(client, code):
    st = {x["item_code"]: x for x in client.get(f"{S}/stock", headers=_h(client, "purchase")).json()["store"]}
    return st.get(code)


def _site(client, project, code):
    d = client.get(f"{S}/projects/{project}/site-stock", headers=_h(client, "projects")).json()
    return next((r for r in d["rows"] if r["item_code"] == code), None)


def _inverter_order(client, qty):
    """An approved order for serial-numbered inverters to the store, on a fresh line of PRJ-002's list."""
    rohan, meera = _h(client, "purchase"), _h(client, "projects")
    r = client.post(f"{S}/projects/PRJ-002/requests", headers=rohan, json={"reason": "Inverters for robustness tests.",
                                                                          "lines": [{"item_code": "INV-10", "qty": qty}]})
    req = next(x for x in r.json()["requests"] if x["status"] == "pending")
    client.post(f"{S}/requests/{req['id']}/decision", headers=meera, json={"approve": True})
    mats = client.get(f"{S}/projects/PRJ-002", headers=rohan).json()["materials"]
    mid = next(m["id"] for m in mats if m["item_code"] == "INV-10" and Decimal(m["left"]) >= qty)
    v = next(x for x in client.get(f"{S}/vendors", headers=rohan).json()["vendors"] if x["name"] == "Deccan Power Electronics")
    oid = client.post(f"{S}/projects/PRJ-002/orders", headers=rohan,
                      json={"vendor_id": v["id"], "lines": [{"material_id": mid, "qty": qty, "rate": "62000", "make": "Volta Grid"}]}).json()["id"]
    client.post(f"{S}/orders/{oid}/submit", headers=rohan)
    for who in ("projects", "finance", "owner"):
        client.post(f"{S}/orders/{oid}/decision", headers=_h(client, who), json={"approve": True})
    return oid, mid


@pytest.fixture(scope="module")
def inverters(client):
    """Four serial-numbered inverters in the store, two of them issued to PRJ-002."""
    rohan = _h(client, "purchase")
    oid, mid = _inverter_order(client, 4)
    r = client.post(f"{S}/orders/{oid}/receipts", headers=rohan, json={"location": "store", "challan_no": "RB/1",
                    "lines": [{"material_id": mid, "received": 4, "serials": "RB-1 RB-2 RB-3 RB-4"}]})
    assert r.status_code == 201, r.text
    r = client.post(f"{S}/issues", headers=rohan, json={"project": "PRJ-004", "lines": [{"item_code": "INV-10", "qty": 2, "serials": ["RB-1", "RB-2"]}]})
    assert r.status_code == 201, r.text
    return True


def _rb(serials):
    return [x for x in serials if x.startswith("RB-")]


# ---- bad numbers ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("qty", ["0.0001", "NaN", "Infinity", "-1", "abc", "1e400", ""])
def test_request_rejects_quantities_that_are_not_real(client, qty):
    r = client.post(f"{S}/issue-requests", headers=_h(client, "purchase"),
                    json={"project": "PRJ-002", "reason": "x", "lines": [{"item_code": "STR-RCC", "qty": qty}]})
    assert r.status_code == 422, (qty, r.status_code, r.text)


@pytest.mark.parametrize("counted", ["NaN", "Infinity", "-1", "abc", "0.0001x"])
def test_count_rejects_quantities_that_are_not_real(client, counted):
    r = client.post(f"{S}/counts", headers=_h(client, "purchase"),
                    json={"location": "STORE", "lines": [{"item_code": "STR-RCC", "counted": counted, "reason": "x"}]})
    assert r.status_code == 422, (counted, r.status_code, r.text)


def test_consumption_rejects_quantities_that_round_to_nothing(client):
    r = client.post(f"{S}/projects/PRJ-002/consumption", headers=_h(client, "projects"),
                    json={"lines": [{"item_code": "STR-RCC", "qty": "0.0001"}]})
    assert r.status_code == 422, r.text


def test_request_rejects_services_and_garbage_lines(client):
    h = _h(client, "purchase")
    svc = client.get(f"{S}/items", headers=h).json()
    service = next((i["code"] for i in svc if i["item_type"] == "service"), None)
    if service:
        r = client.post(f"{S}/issue-requests", headers=h, json={"project": "PRJ-002", "reason": "x", "lines": [{"item_code": service, "qty": 1}]})
        assert r.status_code == 422 and "store" in r.text.lower(), r.text
    r = client.post(f"{S}/issue-requests", headers=h, json={"project": "PRJ-002", "reason": "x", "lines": ["junk"]})
    assert r.status_code == 422, r.text
    r = client.post(f"{S}/issue-requests", headers=h, json={"project": "NOPE", "reason": "x", "lines": [{"item_code": "STR-RCC", "qty": 1}]})
    assert r.status_code == 404


# ---- dates ------------------------------------------------------------------------------------------------------

def test_future_dates_are_refused(client):
    assert client.post(f"{S}/projects/PRJ-002/consumption", headers=_h(client, "projects"),
                       json={"used_on": TOMORROW, "lines": [{"item_code": "STR-RCC", "qty": "1"}]}).status_code == 422
    assert client.post(f"{S}/counts", headers=_h(client, "purchase"),
                       json={"location": "STORE", "counted_on": TOMORROW, "lines": [{"item_code": "STR-RCC", "counted": "1", "reason": "x"}]}).status_code == 422
    r = client.post(f"{S}/issue-requests", headers=_h(client, "purchase"),
                    json={"project": "PRJ-002", "reason": "x", "needed_by": YESTERDAY, "lines": [{"item_code": "STR-RCC", "qty": 1}]})
    assert r.status_code == 422, r.text


def test_count_cannot_be_dated_before_later_movements(client):
    # Something moved today at the store; a count dated last month would compare against today's books.
    last_month = (dt.date.today() - dt.timedelta(days=30)).isoformat()
    book = _store_has(client, "STR-RCC")["qty"]
    r = client.post(f"{S}/counts", headers=_h(client, "purchase"),
                    json={"location": "STORE", "counted_on": last_month, "lines": [{"item_code": "STR-RCC", "counted": book}]})
    assert r.status_code == 422 and "moved" in r.text, r.text


# ---- two people at once -----------------------------------------------------------------------------------------

def _together(fns):
    out = [None] * len(fns)
    barrier = threading.Barrier(len(fns))

    def run(i, f):
        barrier.wait()
        out[i] = f()
    ts = [threading.Thread(target=run, args=(i, f)) for i, f in enumerate(fns)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return out


def test_two_storekeepers_issuing_the_same_request_cannot_over_issue(client):
    rid = _approved_request(client, "PRJ-003", [{"item_code": "STR-RCC", "qty": "2"}])
    h = _h(client, "purchase")
    go = lambda: client.post(f"{S}/issues", headers=h, json={"project": "PRJ-003", "request_id": rid,  # noqa: E731
                                                              "lines": [{"item_code": "STR-RCC", "qty": "2"}]}).status_code
    codes = _together([go, go, go])
    assert sorted(codes).count(201) == 1, codes
    d = client.get(f"{S}/issue-requests/{rid}", headers=h).json()
    assert d["lines"][0]["issued"] == "2" and len(d["issues"]) == 1


def test_two_people_using_the_last_units_at_site_cannot_go_negative(client):
    row = _site(client, "PRJ-003", "STR-RCC")
    have = row["closing"]
    h = _h(client, "projects")
    go = lambda: client.post(f"{S}/projects/PRJ-003/consumption", headers=h, json={"lines": [{"item_code": "STR-RCC", "qty": have}]}).status_code  # noqa: E731
    codes = _together([go, go])
    assert sorted(codes).count(201) == 1, codes
    assert Decimal(_site(client, "PRJ-003", "STR-RCC")["closing"]) == 0


def test_store_cannot_go_negative_when_two_issues_race(client):
    book = Decimal(_store_has(client, "STR-RCC")["qty"])
    half = str(book // 2 + 1)
    h = _h(client, "purchase")
    go = lambda p: (lambda: client.post(f"{S}/issues", headers=h, json={"project": p, "lines": [{"item_code": "STR-RCC", "qty": half}]}).status_code)  # noqa: E731
    codes = _together([go("PRJ-004"), go("PRJ-005")])
    assert sorted(codes).count(201) == 1, codes
    assert Decimal(_store_has(client, "STR-RCC")["qty"]) >= 0


def test_approving_twice_at_once_records_one_decision(client):
    r = client.post(f"{S}/issue-requests", headers=_h(client, "purchase"),
                    json={"project": "PRJ-002", "reason": "double click", "lines": [{"item_code": "STR-RCC", "qty": "1"}]})
    rid = r.json()["id"]
    h = _h(client, "projects")
    go = lambda: client.post(f"{S}/issue-requests/{rid}/decision", headers=h, json={"approve": True}).status_code  # noqa: E731
    codes = _together([go, go])
    assert sorted(codes).count(200) == 1, codes


# ---- serial numbers ---------------------------------------------------------------------------------------------

def test_using_serialised_items_at_site_names_the_serials(client, inverters):
    h = _h(client, "projects")
    r = client.post(f"{S}/projects/PRJ-004/consumption", headers=h, json={"lines": [{"item_code": "INV-10", "qty": "1"}]})
    assert r.status_code == 422 and "serial" in r.text, r.text
    r = client.post(f"{S}/projects/PRJ-004/consumption", headers=h, json={"lines": [{"item_code": "INV-10", "qty": "1", "serials": ["RB-3"]}]})
    assert r.status_code == 422 and "not at the site" in r.text, r.text
    r = client.post(f"{S}/projects/PRJ-004/consumption", headers=h, json={"task": "Inverter erection", "lines": [{"item_code": "INV-10", "qty": "1", "serials": ["RB-1"]}]})
    assert r.status_code == 201, r.text
    site = client.get(f"{S}/projects/PRJ-004/site", headers=h).json()["at_site"]
    assert _rb(next(x for x in site if x["item_code"] == "INV-10")["serials"]) == ["RB-2"]
    hit = {x["serial"]: x for x in client.get(f"{S}/serials?q=RB-1", headers=h).json()}["RB-1"]
    assert hit["now_at"] == "PRJ-004" and hit.get("installed") is True


def test_counting_serialised_items_short_names_the_missing_serials(client, inverters):
    h = _h(client, "purchase")
    st = _store_has(client, "INV-10")
    assert _rb(st["serials"]) == ["RB-3", "RB-4"]
    book = Decimal(st["qty"])
    short = str(book - 1)
    r = client.post(f"{S}/counts", headers=h, json={"location": "STORE", "lines": [{"item_code": "INV-10", "counted": short, "reason": "Stolen"}]})
    assert r.status_code == 422 and "serial" in r.text, r.text
    r = client.post(f"{S}/counts", headers=h, json={"location": "STORE", "lines": [{"item_code": "INV-10", "counted": short, "reason": "Stolen",
                                                                                     "missing": ["RB-4"]}]})
    assert r.status_code == 201, r.text
    st = _store_has(client, "INV-10")
    assert _rb(st["serials"]) == ["RB-3"] and Decimal(st["qty"]) == book - 1
    # The missing one can no longer be issued.
    r = client.post(f"{S}/issues", headers=h, json={"project": "PRJ-002", "lines": [{"item_code": "INV-10", "qty": 1, "serials": ["RB-4"]}]})
    assert r.status_code == 422


# ---- surplus found ----------------------------------------------------------------------------------------------

def test_surplus_found_of_an_item_with_nothing_in_the_books_is_valued(client):
    h = _h(client, "purchase")
    items = {i["code"]: i for i in client.get(f"{S}/items", headers=h).json()}
    code = next(c for c, i in items.items() if i["item_type"] == "stock" and Decimal(i["unit_cost"]) > 0 and not _store_has(client, c)
                and not client.get(f"{S}/item-master/{c}", headers=_h(client, "demo")).json().get("serial_tracked"))
    r = client.post(f"{S}/counts", headers=h, json={"location": "STORE", "lines": [{"item_code": code, "counted": "2", "reason": "Found in the yard"}]})
    assert r.status_code == 201, r.text
    assert Decimal(r.json()["value_difference"]) == (2 * Decimal(items[code]["unit_cost"])).quantize(Decimal("0.01"))
    assert client.get(f"{S}/checks", headers=_h(client, "finance")).json()["stock"]["difference"] == "0.00"


# ---- unwanted material back to the store ----------------------------------------------------------------------

def test_surplus_at_site_goes_back_to_the_store_and_off_the_project(client, inverters):
    h = _h(client, "purchase")
    store_before = Decimal(_store_has(client, "INV-10")["qty"])
    site = _site(client, "PRJ-004", "INV-10")
    at_site = Decimal(site["closing"])
    assert at_site >= 1
    r = client.post(f"{S}/projects/PRJ-004/returns", headers=_h(client, "projects"),
                    json={"reason": "Spare after commissioning", "lines": [{"item_code": "INV-10", "qty": "1", "serials": ["RB-2"]}]})
    assert r.status_code == 201, r.text
    assert r.json()["number"].startswith("RET-") and r.json()["posted"] is True
    assert Decimal(_store_has(client, "INV-10")["qty"]) == store_before + 1
    assert "RB-2" in _store_has(client, "INV-10")["serials"]
    assert Decimal(_site(client, "PRJ-004", "INV-10")["closing"]) == at_site - 1
    assert Decimal(_site(client, "PRJ-004", "INV-10")["returned"]) == 1
    assert client.get(f"{S}/checks", headers=_h(client, "finance")).json()["stock"]["difference"] == "0.00"
    # Cannot return what is not at the site.
    r = client.post(f"{S}/projects/PRJ-004/returns", headers=_h(client, "projects"),
                    json={"reason": "again", "lines": [{"item_code": "INV-10", "qty": "1", "serials": ["RB-2"]}]})
    assert r.status_code == 422


def test_site_to_site_transfer_moves_cost_between_projects(client):
    h = _h(client, "projects")
    r = client.post(f"{S}/issues", headers=_h(client, "purchase"), json={"project": "PRJ-002", "lines": [{"item_code": "STR-RCC", "qty": "2"}]})
    assert r.status_code == 201, r.text
    have = Decimal(_site(client, "PRJ-002", "STR-RCC")["closing"])
    r = client.post(f"{S}/projects/PRJ-002/transfers", headers=h,
                    json={"to_project": "PRJ-002", "reason": "x", "lines": [{"item_code": "STR-RCC", "qty": "1"}]})
    assert r.status_code == 422
    r = client.post(f"{S}/projects/PRJ-002/transfers", headers=h,
                    json={"to_project": "PRJ-003", "reason": "Short at PRJ-003", "lines": [{"item_code": "STR-RCC", "qty": "1"}]})
    assert r.status_code == 201, r.text
    assert r.json()["number"].startswith("TRF-")
    assert Decimal(_site(client, "PRJ-002", "STR-RCC")["closing"]) == have - 1
    assert Decimal(_site(client, "PRJ-003", "STR-RCC")["transferred_in"]) >= 1
    assert client.get(f"{S}/checks", headers=_h(client, "finance")).json()["stock"]["difference"] == "0.00"


# ---- second round ----------------------------------------------------------------------------------------------

def test_a_serial_number_cannot_be_received_twice(client, inverters):
    rohan = _h(client, "purchase")
    oid, mid = _inverter_order(client, 1)
    r = client.post(f"{S}/orders/{oid}/receipts", headers=rohan, json={"location": "store", "challan_no": "RB/2",
                    "lines": [{"material_id": mid, "received": 1, "serials": "RB-3"}]})
    assert r.status_code == 422 and "RB-3" in r.text, r.text


def test_found_serialised_units_need_their_serial_numbers(client, inverters):
    h = _h(client, "purchase")
    book = _store_has(client, "INV-10")["qty"]
    more = str(Decimal(book) + 1)
    r = client.post(f"{S}/counts", headers=h, json={"location": "STORE", "lines": [{"item_code": "INV-10", "counted": more, "reason": "Found"}]})
    assert r.status_code == 422 and "serial" in r.text, r.text
    r = client.post(f"{S}/counts", headers=h, json={"location": "STORE", "lines": [{"item_code": "INV-10", "counted": more, "reason": "Found",
                                                                                    "found": ["RB-1"]}]})
    assert r.status_code == 422 and "already recorded" in r.text, r.text


def test_people_outside_supply_and_projects_cannot_move_site_stock(client):
    sales, fin = _h(client, "sales"), _h(client, "finance")
    for h in (sales, fin):
        assert client.post(f"{S}/projects/PRJ-002/returns", headers=h, json={"reason": "x", "lines": []}).status_code == 403
        assert client.post(f"{S}/projects/PRJ-002/transfers", headers=h, json={"to_project": "PRJ-003", "reason": "x", "lines": []}).status_code == 403
        assert client.post(f"{S}/projects/PRJ-002/consumption", headers=h, json={"lines": []}).status_code == 403


def test_every_reconciliation_still_agrees_with_the_books(client):
    """After everything above: each location's reconciliation closes at its balance, and the store agrees with Finance."""
    h = _h(client, "purchase")
    ctl = client.get(f"{S}/stock-control", headers=h).json()
    store = {x["item_code"]: x for x in client.get(f"{S}/stock", headers=h).json()["store"]}
    for row in ctl["store"]["rows"]:
        want = store.get(row["item_code"], {"qty": "0"})["qty"]
        assert Decimal(row["closing"]) == Decimal(want), row
        assert Decimal(row["closing"]) >= 0
    assert Decimal(ctl["valuation"]["total"]) == sum((Decimal(x["value"]) for x in store.values()), Decimal(0))
    for site in client.get(f"{S}/sites", headers=h).json():
        d = client.get(f"{S}/projects/{site['project']}/site-stock", headers=h).json()
        at = {x["item_code"]: x for x in client.get(f"{S}/projects/{site['project']}/site", headers=h).json()["at_site"]}
        for row in d["rows"]:
            assert Decimal(row["closing"]) >= 0, (site["project"], row)
            if row["item_code"] in at:
                assert Decimal(row["closing"]) == Decimal(at[row["item_code"]]["qty"]), (site["project"], row)
        assert Decimal(d["totals"]["closing_value"]) == Decimal(site["value"])
    assert client.get(f"{S}/checks", headers=_h(client, "finance")).json()["stock"]["difference"] == "0.00"
