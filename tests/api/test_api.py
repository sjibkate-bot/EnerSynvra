"""API tests: auth, dashboard, tenant isolation, ledger posting."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from .conftest import ADMIN_URL, APP_URL, POSTGRES, login

pytestmark = pytest.mark.skipif(not POSTGRES, reason="PostgreSQL not reachable")


# ---- auth ----------------------------------------------------------------------------------

def test_login_and_me(client):
    h = login(client)
    me = client.get("/api/me", headers=h).json()
    assert me["email"] == "demo@iniksa.com" and me["tenant"] == "Iniksa Demo EPC" and me["role"] == "admin"


@pytest.mark.parametrize("email,password", [("demo@iniksa.com", "wrong"), ("nobody@iniksa.com", "EnerSynvra@2026")])
def test_bad_credentials_get_the_same_answer(client, email, password):
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 401 and r.json()["detail"] == "Email or password is incorrect."


def test_endpoints_need_a_token(client):
    assert client.get("/api/dashboard").status_code == 401
    assert client.get("/api/dashboard", headers={"Authorization": "Bearer nonsense"}).status_code == 401


# ---- data -----------------------------------------------------------------------------------

def test_dashboard_figures(client):
    d = client.get("/api/dashboard", headers=login(client)).json()
    k = d["kpis"]
    assert k["active_projects"] == 6 and k["projects_at_risk"] == 1
    assert k["pipeline_count"] == 13
    assert d["ledger_balanced"] is True
    assert [p["code"] for p in d["projects"] if p["at_risk"]] == ["PRJ-004"]


def test_trial_balance_balances(client):
    tb = client.get("/api/finance/trial-balance", headers=login(client)).json()
    assert tb["total"] == "0.00"
    # Golden scenario and extra events (34,85,980) plus the demo finance story's receipts and payments, with project
    # invoices at 18% GST and 2% TDS (2,52,000) deducted by Kaveri on its first milestone.
    assert {r["account"]: r["balance"] for r in tb["rows"]}["110100"] == "6784480.00"


# ---- tenant isolation (row-level security) ------------------------------------------------

def test_other_tenant_sees_nothing(client):
    h = login(client, "other@example.com")
    assert client.get("/api/projects", headers=h).json() == []
    assert client.get("/api/crm/opportunities", headers=h).json() == []
    assert client.get("/api/finance/journals", headers=h).json() == []
    assert client.get("/api/me", headers=h).json()["tenant"] == "Other EPC"


def test_app_role_without_tenant_sees_no_rows():
    eng = create_engine(APP_URL)
    with eng.connect() as c:
        for table in ("projects", "journals", "users", "tenants"):
            assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0, table
    eng.dispose()


def test_posted_journals_cannot_be_changed():
    eng = create_engine(ADMIN_URL)  # even the owner hits the immutability trigger
    with pytest.raises(DBAPIError, match="immutable"):
        with eng.begin() as c:
            c.execute(text("UPDATE journal_lines SET amount = amount + 1"))
    eng.dispose()


# ---- posting through the API --------------------------------------------------------------

EVENT = {"event_key": "API-GRN-1", "event_type": "GRN_POSTED", "event_date": date.today().isoformat(), "source_document": "GRN-API-1",
         "amounts": {"value": "125000"}, "attributes": {"document_type": "PO", "item_class": "SOLAR_PANEL"},
         "dimensions": {"project": "PRJ-002", "warehouse": "WH-01"}}


def test_post_is_exactly_once(client):
    h = login(client)
    first = client.post("/api/finance/events", json=EVENT, headers=h)
    assert first.status_code == 200 and first.json()["outcome"] == "posted"
    again = client.post("/api/finance/events", json=EVENT, headers=h)
    assert again.json()["outcome"] == "duplicate"
    assert again.json()["journal"]["journal_id"] == first.json()["journal"]["journal_id"]
    changed = client.post("/api/finance/events", json={**EVENT, "amounts": {"value": "1"}}, headers=h)
    assert changed.status_code == 422 and changed.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_rule_gap_is_refused(client):
    bad = {**EVENT, "event_key": "API-GAP", "attributes": {"document_type": "STOCK_TRANSFER"}}
    r = client.post("/api/finance/events", json=bad, headers=login(client))
    assert r.status_code == 422 and r.json()["detail"]["code"] == "RULE_GAP"


def test_simulate_writes_nothing(client):
    h = login(client)
    before = len(client.get("/api/finance/journals?limit=500", headers=h).json())
    sim = client.post("/api/finance/simulate", json={**EVENT, "event_key": "API-SIM"}, headers=h).json()
    assert sim["ok"] and sim["total_debit"] == sim["total_credit"] == "125000.00"
    assert len(client.get("/api/finance/journals?limit=500", headers=h).json()) == before


def test_sales_role_cannot_post(client):
    r = client.post("/api/finance/events", json={**EVENT, "event_key": "API-SALES"}, headers=login(client, "sales@iniksa.com"))
    assert r.status_code == 403
