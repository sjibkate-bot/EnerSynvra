"""Global search: finds records across modules, and only in modules the person may see."""

from __future__ import annotations

import pytest

from .conftest import POSTGRES, login

pytestmark = pytest.mark.skipif(not POSTGRES, reason="PostgreSQL not reachable")


def _groups(client, q: str, email: str = "demo@iniksa.com") -> dict[str, list[dict]]:
    r = client.get("/api/search", params={"q": q}, headers=login(client, email))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["q"] == q.strip()
    return {g["key"]: g["items"] for g in body["groups"]}


def test_short_queries_return_nothing(client):
    assert _groups(client, "a") == {}
    assert _groups(client, " ") == {}


def test_finds_projects_orders_and_documents(client):
    g = _groups(client, "PRJ-00")
    assert g["projects"] and all(i["url"].startswith("/app/projects/PRJ-00") for i in g["projects"])
    g = _groups(client, "PO-")
    assert g["purchase_orders"] and all(i["url"].startswith("/app/procurement/orders/") for i in g["purchase_orders"])
    g = _groups(client, "INV")
    assert g.get("finance"), g.keys()


def test_results_carry_no_amounts(client):
    for items in _groups(client, "PRJ").values():
        for i in items:
            assert set(i) == {"title", "sub", "url"}
            assert "₹" not in i["title"] + i["sub"]


def test_like_wildcards_are_taken_literally(client):
    # "%" and "_" would match everything if passed to ILIKE unescaped.
    assert _groups(client, "%%") == {}
    assert _groups(client, "__") == {}


def test_each_person_sees_only_their_modules(client):
    admin = _groups(client, "Pa")
    sales = _groups(client, "Pa", "sales@iniksa.com")
    assert "users" in admin
    for hidden in ("users", "purchase_orders", "vendors", "work_orders", "finance"):
        assert hidden not in sales, hidden
    # Rahul's role has finance switched off; Vikram's override gives him finance at view level.
    assert "finance" not in _groups(client, "INV", "rahul@iniksa.com")
    assert "finance" in _groups(client, "INV", "vikram@iniksa.com")


def test_search_needs_a_sign_in(client):
    assert client.get("/api/search", params={"q": "PRJ"}).status_code == 401
