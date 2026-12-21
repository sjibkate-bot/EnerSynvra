"""Commercial: quotations from approved designs, margin floor approval, locking and revisions."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from .conftest import ADMIN_URL, POSTGRES, login
from .test_engineering_api import FULL, PNG

pytestmark = pytest.mark.skipif(not POSTGRES, reason="PostgreSQL not reachable")


def body(q, **kw):
    b = {k: q[k] for k in ("lines", "gst_rate", "payment_terms", "tariff_per_kwh", "valid_until", "customer_note", "internal_note",
                           "bill_to", "ship_to", "freight")}
    b.update(kw)
    return b


def opp(client, h, oid):
    return client.get(f"/api/crm/opportunities/{oid}", headers=h).json()


def test_demo_chain_waits_for_the_ceo(client):
    sneha, ananya, suresh = login(client, "demo@iniksa.com"), login(client, "sales@iniksa.com"), login(client, "owner@iniksa.com")
    pending = next(q for q in client.get("/api/commercial/quotes", headers=sneha).json() if q["status"] == "pending_approval")
    assert pending["waiting_for"] == "CEO" and pending["revision"] == 2
    full = client.get(f"/api/commercial/quotes/{pending['id']}", headers=suresh).json()
    steps = full["approval"]["steps"]
    assert [(x["label"], x["status"]) for x in steps] == [("Purchase head", "approved"), ("Finance head", "approved"), ("CEO", "pending")]
    assert full["approval"]["can_act"] and not client.get(f"/api/commercial/quotes/{pending['id']}", headers=sneha).json()["approval"]["can_act"]
    # Admin rights alone no longer approve quotations; nor does the salesperson.
    assert client.post(f"/api/commercial/quotes/{pending['id']}/approve", headers=sneha, json={"note": "ok"}).status_code == 403
    assert client.post(f"/api/commercial/quotes/{pending['id']}/approve", headers=ananya, json={"note": "ok"}).status_code == 403
    inbox = client.get("/api/approvals", headers=suresh).json()
    assert [q["id"] for q in inbox["quotes"]] == [pending["id"]] and inbox["duties"][0]["label"] == "CEO"
    assert client.post(f"/api/commercial/quotes/{pending['id']}/approve", headers=suresh, json={"note": ""}).status_code == 422
    r = client.post(f"/api/commercial/quotes/{pending['id']}/approve", headers=suresh, json={"note": "Reference plant; second site next year."})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert r.json()["approved_by"] == "Suresh Joshi"
    assert Decimal(opp(client, sneha, pending["opportunity_id"])["value"]) == Decimal(r.json()["totals"]["price"])
    revs = {x["revision"]: x["status"] for x in r.json()["revisions"]}
    assert revs == {2: "approved", 1: "superseded"}
    assert client.get("/api/approvals", headers=suresh).json()["count"] == 0


def test_quote_from_design_through_to_approval(client):
    meera, sneha, ananya = login(client, "projects@iniksa.com"), login(client, "demo@iniksa.com"), login(client, "sales@iniksa.com")
    # Its own surveyed opportunity, so the demo records other tests rely on stay as they are.
    oid = next(o["id"] for o in client.get("/api/crm/opportunities", headers=sneha).json() if o["title"] == "Second campus, Wardha Road")
    sv = client.post("/api/engineering/surveys", headers=meera,
                     json={"opportunity_id": oid, "scheduled_on": date.today().isoformat(), "surveyor": "Meera Kulkarni"}).json()
    checklist = {k["key"]: True for k in client.get("/api/engineering/meta", headers=meera).json()["checklist"]}
    client.put(f"/api/engineering/surveys/{sv['id']}", headers=meera, json={"data": {**FULL, "usable_area_m2": "20000"}, "checklist": checklist})
    client.post(f"/api/records/survey/{sv['id']}/attachments", headers=meera, data={"category": "site_photo"},
                files={"file": ("roof.png", PNG, "image/png")})
    assert client.post(f"/api/engineering/surveys/{sv['id']}/submit", headers=meera).status_code == 200
    assert client.post(f"/api/engineering/surveys/{sv['id']}/approve", headers=sneha).status_code == 200
    d = client.post("/api/engineering/designs", headers=meera, json={"survey_id": sv["id"]}).json()
    ready = client.get("/api/commercial/ready-designs", headers=ananya).json()
    assert d["id"] not in [x["id"] for x in ready]           # draft designs cannot be quoted
    assert client.post("/api/commercial/quotes", headers=ananya, json={"design_id": d["id"]}).status_code == 409
    assert client.post(f"/api/engineering/designs/{d['id']}/approve", headers=sneha).status_code == 200

    q = client.post("/api/commercial/quotes", headers=ananya, json={"design_id": d["id"]}).json()
    # Lines start at the 18% margin; freight included as a cost brings the real margin a little lower.
    full = client.get(f"/api/commercial/quotes/{q['id']}", headers=sneha).json()
    assert q["status"] == "draft" and q["freight"]["mode"] == "included" and q["freight"]["amount"] is None
    assert Decimal(full["freight"]["amount"]) > 0 and Decimal("12") < Decimal(q["totals"]["margin_pct"]) < Decimal("18")
    assert client.post("/api/commercial/quotes", headers=ananya, json={"design_id": d["id"]}).status_code == 409

    # Design lines keep the design's quantity and cost whatever the screen sends; prices are the salesperson's.
    tampered = [dict(ln, qty="1", unit_cost="1") if ln["source"] == "design" else ln for ln in q["lines"]]
    p = client.post(f"/api/commercial/quotes/{q['id']}/preview", headers=ananya, json=body(q, lines=tampered)).json()
    assert p["totals"]["cost"] == q["totals"]["cost"]
    # Payment terms must add up to 100%.
    bad = client.put(f"/api/commercial/quotes/{q['id']}", headers=ananya,
                     json=body(q, payment_terms=[{"label": "Advance", "percent": "50"}]))
    assert bad.status_code == 422 and "100%" in bad.json()["detail"]

    # A deep discount: a reason is required, then Purchase head, Finance head and CEO in order.
    amit, suresh = login(client, "finance@iniksa.com"), login(client, "owner@iniksa.com")
    q = client.put(f"/api/commercial/quotes/{q['id']}", headers=ananya, json=body(q, apply_margin_pct="8")).json()
    assert [x["label"] for x in q["approval"]["needed"]] == ["Purchase head", "Finance head", "CEO"]
    r = client.post(f"/api/commercial/quotes/{q['id']}/finalise", headers=ananya)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "reason_needed"
    q = client.put(f"/api/commercial/quotes/{q['id']}", headers=ananya, json=body(q, internal_note="Price match")).json()
    q = client.post(f"/api/commercial/quotes/{q['id']}/finalise", headers=ananya).json()
    assert q["status"] == "pending_approval" and q["approval"]["current_label"] == "Purchase head"
    assert client.put(f"/api/commercial/quotes/{q['id']}", headers=ananya, json=body(q)).status_code == 409
    # Out of order: the CEO cannot jump ahead of the Purchase head.
    assert client.post(f"/api/commercial/quotes/{q['id']}/approve", headers=suresh, json={"note": "fine"}).status_code == 403
    q = client.post(f"/api/commercial/quotes/{q['id']}/approve", headers=meera, json={"note": "Costs confirmed"}).json()
    assert q["approval"]["current_label"] == "Finance head"
    # The Finance head sends it back; the chain ends and starts again on the next finalise.
    q = client.post(f"/api/commercial/quotes/{q['id']}/return", headers=amit, json={"note": "Hold 11% at least"}).json()
    assert q["status"] == "draft" and q["approval_note"] == "Finance head: Hold 11% at least"
    assert [x["status"] for x in q["approval"]["steps"]] == ["approved", "returned", "cancelled"]
    q = client.put(f"/api/commercial/quotes/{q['id']}", headers=ananya, json=body(q, apply_margin_pct="11")).json()
    assert [x["label"] for x in q["approval"]["needed"]] == ["Finance head"]
    q = client.post(f"/api/commercial/quotes/{q['id']}/finalise", headers=ananya).json()
    assert [x["label"] for x in q["approval"]["steps"]] == ["Finance head"]
    q = client.post(f"/api/commercial/quotes/{q['id']}/approve", headers=amit, json={"note": "11% with 10% advance is fine"}).json()
    assert q["status"] == "approved" and q["approval_note"].startswith("Finance head")
    o = opp(client, ananya, q["opportunity_id"])
    assert Decimal(o["value"]) == Decimal(q["totals"]["price"]) and o["stage"] == "proposal"
    assert client.put(f"/api/commercial/quotes/{q['id']}", headers=ananya, json=body(q)).status_code == 409

    # Revision 2 keeps prices; only one open revision at a time.
    r2 = client.post(f"/api/commercial/quotes/{q['id']}/revise", headers=ananya).json()
    assert r2["revision"] == 2 and r2["totals"]["price"] == q["totals"]["price"]
    assert client.post(f"/api/commercial/quotes/{q['id']}/revise", headers=ananya).status_code == 409


def test_rule_changes_wait_for_the_ceo(client):
    sneha, ananya, suresh = login(client, "demo@iniksa.com"), login(client, "sales@iniksa.com"), login(client, "owner@iniksa.com")
    assert client.get("/api/settings/quotations", headers=ananya).status_code == 403
    pol = client.get("/api/settings/quotations", headers=sneha).json()
    assert pol["margin_floor_pct"] == "12" and pol["ceo"] == "Suresh Joshi"
    keys = ("default_margin_pct", "gst_rate", "validity_days", "tariff_per_kwh", "payment_terms", "customer_note")
    base = {k: pol[k] for k in keys} | {"approval_rules": pol["approval_rules"]}
    rules = [dict(r, below_margin_pct="20") if r["name"] == "Under the floor" else r for r in pol["approval_rules"]]
    bad = client.put("/api/settings/quotations", headers=sneha, json={**base, "approval_rules": rules})
    assert bad.status_code == 422 and "starting margin" in bad.json()["detail"]
    r = client.put("/api/settings/quotations", headers=sneha, json={**base, "approval_rules": rules, "default_margin_pct": "22"}).json()
    assert r["result"]["status"] == "pending" and r["margin_floor_pct"] == "12"          # not in force yet
    again = client.put("/api/settings/quotations", headers=sneha, json={**base, "default_margin_pct": "21"})
    assert again.status_code == 409
    change = client.get("/api/approvals", headers=suresh).json()["changes"][0]
    assert "Under the floor" in change["summary"]
    assert client.post(f"/api/approvals/changes/{change['id']}/approve", headers=sneha, json={}).status_code == 403
    assert client.post(f"/api/approvals/changes/{change['id']}/approve", headers=suresh, json={}).status_code == 200
    assert client.get("/api/commercial/setup", headers=ananya).json()["margin_floor_pct"] == "20"
    hist = client.get("/api/settings/audit", headers=sneha).json()
    assert any(h["detail"].startswith("Approved by the CEO") for h in hist)
    # Put it back: propose, then the CEO rejects with a reason, then propose and withdraw.
    r = client.put("/api/settings/quotations", headers=sneha, json=base).json()
    cid = r["pending"][0]["id"]
    assert client.post(f"/api/approvals/changes/{cid}/reject", headers=suresh, json={"note": ""}).status_code == 422
    assert client.post(f"/api/approvals/changes/{cid}/reject", headers=suresh, json={"note": "Keep 15% this quarter"}).status_code == 200
    r = client.put("/api/settings/quotations", headers=sneha, json=base).json()
    assert client.post(f"/api/settings/changes/{r['pending'][0]['id']}/withdraw", headers=sneha).status_code == 200
    r = client.put("/api/settings/quotations", headers=sneha, json=base).json()
    client.post(f"/api/approvals/changes/{r['pending'][0]['id']}/approve", headers=suresh, json={})
    assert client.get("/api/commercial/setup", headers=ananya).json()["margin_floor_pct"] == "12"


def test_approvers_change_needs_the_ceo_and_delegates_can_act(client):
    sneha, suresh, rahul = login(client, "demo@iniksa.com"), login(client, "owner@iniksa.com"), login(client, "rahul@iniksa.com")
    a = client.get("/api/settings/approvers", headers=sneha).json()
    rahul_id = next(u["id"] for u in a["users"] if u["email"] == "rahul@iniksa.com")
    holders = [{k: h[k] for k in ("duty", "user_id", "delegate_user_id", "delegate_until")} for h in a["holders"]]
    ceo = next(h for h in holders if h["duty"] == "ceo")
    ceo.update(delegate_user_id=rahul_id, delegate_until=None)
    assert client.put("/api/settings/approvers", headers=sneha, json={"holders": holders}).status_code == 422
    ceo["delegate_until"] = date.today().isoformat()
    r = client.put("/api/settings/approvers", headers=sneha, json={"holders": holders}).json()
    assert r["result"]["status"] == "pending"
    assert client.get("/api/approvals", headers=rahul).json()["duties"] == []
    client.post(f"/api/approvals/changes/{r['pending'][0]['id']}/approve", headers=suresh, json={})
    assert client.get("/api/approvals", headers=rahul).json()["duties"] == [{"duty": "ceo", "label": "CEO", "acting_as": "delegate"}]


def test_commercial_access(client):
    finance, service = login(client, "finance@iniksa.com"), login(client, "service@iniksa.com")
    quotes = client.get("/api/commercial/quotes", headers=finance)
    assert quotes.status_code == 200
    q = quotes.json()[0]
    assert client.post(f"/api/commercial/quotes/{q['id']}/revise", headers=finance).status_code == 403
    assert client.post(f"/api/commercial/quotes/{q['id']}/finalise", headers=finance).status_code == 403
    assert client.get("/api/commercial/quotes", headers=service).status_code == 403


def test_approved_quote_is_locked_in_the_database():
    eng = create_engine(ADMIN_URL)
    for sql in ("UPDATE quotations SET totals = '{}' WHERE status = 'approved'", "DELETE FROM quotations"):
        with pytest.raises(DBAPIError):
            with eng.begin() as c:
                c.execute(text(sql))
    eng.dispose()


def test_costs_and_margins_are_masked_by_role(client):
    sneha, ananya, suresh = login(client, "demo@iniksa.com"), login(client, "sales@iniksa.com"), login(client, "owner@iniksa.com")
    q = next(x for x in client.get("/api/commercial/quotes", headers=sneha).json() if x["customer"] == "Aravali Polymers")
    full = client.get(f"/api/commercial/quotes/{q['id']}", headers=sneha).json()
    assert full["visibility"] == "full" and full["totals"]["cost"] and full["lines"][0]["unit_cost"]
    # Sales sees the margin % but not design or item costs, anywhere they could be read.
    sales = client.get(f"/api/commercial/quotes/{q['id']}", headers=ananya)
    raw = sales.text
    s = sales.json()
    assert s["visibility"] == "margin" and s["totals"]["margin_pct"] and s["totals"]["cost"] is None
    design_lines = [ln for ln in s["lines"] if ln["source"] == "design"]
    assert all(ln["unit_cost"] is None and ln["cost"] is None and ln["margin_pct"] is None for ln in design_lines)
    assert full["lines"][0]["unit_cost"] not in raw
    added = next(ln for ln in s["lines"] if ln["source"] == "added")
    assert Decimal(added["unit_cost"]) == Decimal("45000")                       # a line they added themselves
    d = client.get(f"/api/engineering/designs/{full['design']['id']}", headers=ananya).json()
    assert d["bom_total"] is None and all(b["unit_cost"] is None for b in d["bom"])
    assert all(i["unit_cost"] is None for i in client.get("/api/engineering/items", headers=ananya).json())
    # A CEO with only the Viewer role sees everything, because approvers must.
    assert client.get(f"/api/commercial/quotes/{q['id']}", headers=suresh).json()["visibility"] == "full"

    # The company switches Sales to prices only (approved by the CEO).
    pol = client.get("/api/settings/quotations", headers=sneha).json()
    keys = ("default_margin_pct", "gst_rate", "validity_days", "tariff_per_kwh", "payment_terms", "customer_note", "approval_rules")
    base = {k: pol[k] for k in keys}
    r = client.put("/api/settings/quotations", headers=sneha, json={**base, "cost_visibility": {"sales": "prices"}}).json()
    assert "Sales sees: Margin % only to Prices only" in r["pending"][0]["summary"]
    client.post(f"/api/approvals/changes/{r['pending'][0]['id']}/approve", headers=suresh, json={})
    p = client.get(f"/api/commercial/quotes/{q['id']}", headers=ananya).json()
    assert p["visibility"] == "prices" and p["totals"]["margin_pct"] is None and p["margin_pct"] is None
    assert all(ln["unit_cost"] is None for ln in p["lines"])
    listed = next(x for x in client.get("/api/commercial/quotes", headers=ananya).json() if x["id"] == q["id"])
    assert listed["margin_pct"] is None
    r = client.put("/api/settings/quotations", headers=sneha, json={**base, "cost_visibility": {"sales": "margin"}}).json()
    client.post(f"/api/approvals/changes/{r['pending'][0]['id']}/approve", headers=suresh, json={})


def test_prices_only_users_keep_stored_costs_and_cannot_add_lines(client):
    sneha, ananya, suresh = login(client, "demo@iniksa.com"), login(client, "sales@iniksa.com"), login(client, "owner@iniksa.com")
    pol = client.get("/api/settings/quotations", headers=sneha).json()
    keys = ("default_margin_pct", "gst_rate", "validity_days", "tariff_per_kwh", "payment_terms", "customer_note", "approval_rules")
    base = {k: pol[k] for k in keys}
    r = client.put("/api/settings/quotations", headers=sneha, json={**base, "cost_visibility": {"sales": "prices"}}).json()
    client.post(f"/api/approvals/changes/{r['pending'][0]['id']}/approve", headers=suresh, json={})
    aravali = next(x for x in client.get("/api/commercial/quotes", headers=sneha).json() if x["customer"] == "Aravali Polymers")
    q = client.post(f"/api/commercial/quotes/{aravali['id']}/revise", headers=ananya).json()
    before = client.get(f"/api/commercial/quotes/{q['id']}", headers=sneha).json()["totals"]["cost"]
    saved = client.put(f"/api/commercial/quotes/{q['id']}", headers=ananya, json=body(q))
    assert saved.status_code == 200
    assert client.get(f"/api/commercial/quotes/{q['id']}", headers=sneha).json()["totals"]["cost"] == before   # costs untouched
    extra = {"code": "", "name": "Extra cabling", "category": "bos", "unit": "lot", "qty": "1", "unit_cost": None, "unit_price": "1000", "source": "added"}
    bad = client.put(f"/api/commercial/quotes/{q['id']}", headers=ananya, json=body(q, lines=q["lines"] + [extra]))
    assert bad.status_code == 422 and "can see costs" in bad.json()["detail"]
    r = client.put("/api/settings/quotations", headers=sneha, json={**base, "cost_visibility": {"sales": "margin"}}).json()
    client.post(f"/api/approvals/changes/{r['pending'][0]['id']}/approve", headers=suresh, json={})


def test_bill_to_ship_to_place_of_supply_and_freight(client):
    sneha, ananya = login(client, "demo@iniksa.com"), login(client, "sales@iniksa.com")
    aravali = next(x for x in client.get("/api/commercial/quotes", headers=sneha).json() if x["customer"] == "Aravali Polymers")
    q = client.get(f"/api/commercial/quotes/{aravali['id']}", headers=sneha).json()
    if q["status"] != "draft":
        open_rev = next((r for r in q["revisions"] if r["status"] == "draft"), None)
        q = client.get(f"/api/commercial/quotes/{open_rev['id']}", headers=sneha).json() if open_rev else \
            client.post(f"/api/commercial/quotes/{q['id']}/revise", headers=sneha).json()
    assert q["bill_to"]["address"].startswith("4th Floor") and q["ship_to"]["address"].startswith("Plot E-112")
    # Company in Maharashtra, site in Rajasthan: IGST.
    assert q["place_of_supply"] == "Rajasthan" and q["supply_type"] == "inter" and "igst" in q["gst_split"]
    # Site moved within Maharashtra (with the customer's Maharashtra GSTIN): CGST + SGST, split evenly.
    ship = dict(q["ship_to"], same_as_bill_to=False, state="Maharashtra", gstin="27AAECA7731X1Z4", address="Chakan MIDC, Pune")
    r = client.put(f"/api/commercial/quotes/{q['id']}", headers=sneha, json=body(q, ship_to=ship)).json()
    assert r["supply_type"] == "intra" and Decimal(r["gst_split"]["cgst"]) + Decimal(r["gst_split"]["sgst"]) == Decimal(r["totals"]["gst"])
    bad = client.put(f"/api/commercial/quotes/{q['id']}", headers=sneha, json=body(q, ship_to=dict(ship, state="Gujarat")))
    assert bad.status_code == 422 and "registered in Maharashtra" in bad.json()["detail"]
    # Freight as a separate line: priced on the proposal; at actuals: out of the totals.
    cost_incl = Decimal(r["totals"]["cost"])
    line = client.put(f"/api/commercial/quotes/{q['id']}", headers=sneha,
                      json=body(r, freight=dict(r["freight"], mode="line", price="0")))
    assert line.status_code == 422
    line = client.put(f"/api/commercial/quotes/{q['id']}", headers=sneha, json=body(r, freight=dict(r["freight"], mode="line", price="210000"))).json()
    assert any(g["label"] == "Delivery and freight to site" and Decimal(g["amount"]) == 210000 for g in line["proposal_groups"])
    act = client.put(f"/api/commercial/quotes/{q['id']}", headers=sneha, json=body(line, freight=dict(line["freight"], mode="actuals"))).json()
    assert Decimal(act["totals"]["cost"]) == cost_incl - Decimal(r["freight"]["amount"])
    assert all(ln["source"] != "freight" for ln in act["lines"])
    # Sales cannot see the freight cost, and saving keeps it.
    s_view = client.get(f"/api/commercial/quotes/{q['id']}", headers=ananya).json()
    assert s_view["freight"]["amount"] is None
    client.put(f"/api/commercial/quotes/{q['id']}", headers=ananya, json=body(s_view, freight=dict(s_view["freight"], mode="included")))
    after = client.get(f"/api/commercial/quotes/{q['id']}", headers=sneha).json()
    assert after["freight"]["amount"] == r["freight"]["amount"] and after["freight"]["mode"] == "included"
    # Addresses are needed before finalising.
    blank = client.put(f"/api/commercial/quotes/{q['id']}", headers=sneha, json=body(after, bill_to=dict(after["bill_to"], address=""))).json()
    fin = client.post(f"/api/commercial/quotes/{blank['id']}/finalise", headers=sneha)
    assert fin.status_code == 422 and fin.json()["detail"]["missing"] == ["Bill to address"]


def test_approved_quotation_becomes_a_project_with_milestones(client):
    sneha = login(client, "demo@iniksa.com")
    quotes = client.get("/api/commercial/quotes", headers=sneha).json()
    q = next(x for x in quotes if x["status"] == "approved")
    if any(x["number"] == q["number"] and x["status"] in ("draft", "pending_approval") for x in quotes):
        r = client.post(f"/api/commercial/quotes/{q['id']}/project", headers=sneha,
                        json={"target_commissioning": (date.today() + timedelta(days=120)).isoformat()})
        assert r.status_code == 409 and "still open" in r.text
        # Another test left this revision open in the shared database; close it there, then quote the approved one.
        open_q = next(x for x in quotes if x["number"] == q["number"] and x["status"] in ("draft", "pending_approval"))
        eng = create_engine(ADMIN_URL)
        with eng.begin() as c:
            c.execute(text("UPDATE quotations SET status = 'superseded' WHERE id = :i"), {"i": open_q["id"]})
        eng.dispose()
    full = client.get(f"/api/commercial/quotes/{q['id']}", headers=sneha).json()
    assert client.get(f"/api/commercial/quotes/{q['id']}/project", headers=sneha).json() is None
    later = (date.today() + timedelta(days=120)).isoformat()
    # Sales can see the quotation but cannot open a project.
    assert client.post(f"/api/commercial/quotes/{q['id']}/project", headers=login(client, "sales@iniksa.com"),
                       json={"target_commissioning": later}).status_code == 403
    assert client.post(f"/api/commercial/quotes/{q['id']}/project", headers=sneha,
                       json={"target_commissioning": date.today().isoformat()}).status_code == 422
    tpl = next(x for x in client.get("/api/execution/templates", headers=sneha).json() if x["name"] == "C&I rooftop")
    start = (date.today() + timedelta(days=5)).isoformat()
    r = client.post(f"/api/commercial/quotes/{q['id']}/project", headers=sneha, json={"template_id": tpl["id"], "start_date": start})
    assert r.status_code == 201, r.text
    code = r.json()["code"]
    plan = client.get(f"/api/execution/projects/{code}/plan", headers=sneha).json()
    assert plan["plan"]["status"] == "draft" and plan["finish"] == r.json()["plan_finish"]
    assert sum(1 for t in plan["tasks"] if t["milestone_id"]) == 4          # all four payment terms tied to billing tasks
    proj = next(p for p in client.get("/api/projects", headers=sneha).json() if p["code"] == code)
    assert proj["contract_value"] == full["totals"]["price"] and proj["stage"] == "planning" and proj["receivable"] == "0.00"
    plan = client.get(f"/api/finance/projects/{code}/milestones", headers=login(client, "finance@iniksa.com")).json()
    assert plan["complete"] and [m["name"] for m in plan["items"]] == [t["label"] for t in full["payment_terms"]]
    assert client.get(f"/api/commercial/quotes/{q['id']}/project", headers=sneha).json()["code"] == code
    again = client.post(f"/api/commercial/quotes/{q['id']}/project", headers=sneha, json={"target_commissioning": later})
    assert again.status_code == 409 and code in again.text


def test_new_design_revision_becomes_a_materials_change(client):
    """After the project is won, engineering approves a new revision; the materials list follows only through a change order."""
    sneha, rohan, meera, amit = (login(client, e) for e in ("demo@iniksa.com", "purchase@iniksa.com", "projects@iniksa.com", "finance@iniksa.com"))
    q = next(x for x in client.get("/api/commercial/quotes", headers=sneha).json() if x["status"] == "approved")
    code = client.get(f"/api/commercial/quotes/{q['id']}/project", headers=sneha).json()["code"]
    mats = client.get(f"/api/supply/projects/{code}", headers=rohan).json()["materials"]
    assert mats
    X = "/api/execution"
    assert client.get(f"{X}/projects/{code}/change-orders", headers=meera).json()["new_design"] is None
    d = next(x for x in client.get("/api/engineering/designs", headers=meera).json() if x["number"] == q["design_number"] and x["status"] == "approved") \
        if "design_number" in q else next(x for x in client.get("/api/engineering/designs", headers=meera).json() if x["status"] == "approved")
    rev = client.post(f"/api/engineering/designs/{d['id']}/revise", headers=meera)
    assert rev.status_code == 201, rev.text
    nd = rev.json()
    la = next(b for b in nd["bom"] if b["code"] == "LA")
    r = client.put(f"/api/engineering/designs/{nd['id']}", headers=meera, json={
        "inputs": nd["inputs"], "bom_overrides": {"LA": str(Decimal(la["qty"]) + 2)}, "notes": nd["notes"],
        "bom_edits": {"added": [{"code": "MON-LOG", "qty": 1, "note": "Second logger"}] if not any(b["code"] == "MON-LOG" for b in nd["bom"]) else []}})
    assert r.status_code == 200, r.text
    assert client.post(f"/api/engineering/designs/{nd['id']}/approve", headers=meera).status_code == 200
    lst = client.get(f"{X}/projects/{code}/change-orders", headers=meera).json()
    assert lst["new_design"] and lst["new_design"]["id"] == nd["id"]
    prop = client.get(f"{X}/projects/{code}/change-orders/from-design", headers=rohan).json()
    la_line = next(x for x in prop["lines"] if x["item_code"] == "LA")
    assert la_line["action"] == "change" and Decimal(la_line["qty_to"]) == Decimal(la_line["qty_from"]) + 2
    lines = [{"material_id": x["material_id"], "qty": x["qty_to"]} if x["material_id"] else {"item_code": x["item_code"], "qty": x["qty_to"]}
             for x in prop["lines"]]
    co = client.post(f"{X}/projects/{code}/change-orders", headers=rohan,
                     json={"kind": "materials", "title": f"Materials from {prop['design']}", "lines": lines, "design_id": prop["design_id"]}).json()
    client.post(f"{X}/change-orders/{co['id']}/submit", headers=rohan)
    client.post(f"{X}/change-orders/{co['id']}/decision", headers=meera, json={"approve": True})
    if Decimal(co["cost_change"]) > 0:
        client.post(f"{X}/change-orders/{co['id']}/decision", headers=amit, json={"approve": True})
    assert client.get(f"{X}/change-orders/{co['id']}", headers=rohan).json()["status"] == "approved"
    assert client.get(f"{X}/projects/{code}/change-orders", headers=meera).json()["new_design"] is None
    assert client.get(f"{X}/projects/{code}/change-orders/from-design", headers=rohan).json()["lines"] == []
    after = {m["item_code"]: m for m in client.get(f"/api/supply/projects/{code}", headers=rohan).json()["materials"] if m["item_code"]}
    assert Decimal(after["LA"]["qty"]) == Decimal(la_line["qty_to"])
