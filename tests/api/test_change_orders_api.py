"""Change orders: internal materials revisions and customer changes, with the customer's signed copy and approvals."""

from decimal import Decimal

from .conftest import login

X = "/api/execution"
P = "/api/supply"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def _people(client):
    return (login(client, e) for e in ("purchase@iniksa.com", "projects@iniksa.com", "finance@iniksa.com", "owner@iniksa.com"))


def _mats(client, h, code="PRJ-002"):
    return {m["id"]: m for m in client.get(f"{P}/projects/{code}", headers=h).json()["materials"]}


def _project(client, h, code):
    return next(p for p in client.get("/api/projects", headers=h).json() if p["code"] == code)


def test_materials_revision(client):
    rohan, meera, amit, suresh = _people(client)
    mats = _mats(client, rohan)
    module = next(m for m in mats.values() if m["category"] == "module")
    la = next(m for m in mats.values() if m["item_code"] == "LA")
    before = _project(client, amit, "PRJ-002")
    body = {"kind": "materials", "title": "Revised array after the structural check", "reason": "Engineering revision 2.",
            "lines": [{"material_id": module["id"], "qty": str(Decimal(module["qty"]) + 9)},
                      {"material_id": la["id"], "qty": 0},
                      {"name": "Bird net, UV stabilised", "unit": "m", "qty": 50, "rate": 80}]}
    assert client.post(f"{X}/projects/PRJ-002/change-orders", headers=rohan, json={**body, "title": "x"}).status_code == 422
    assert "enter the unit" in client.post(f"{X}/projects/PRJ-002/change-orders", headers=rohan,
                                          json={**body, "lines": [{"name": "Bird net", "qty": 1}]}).text
    assert "cannot be negative" in client.post(f"{X}/projects/PRJ-002/change-orders", headers=rohan,
                                               json={**body, "lines": [{"material_id": la["id"], "qty": -1}]}).text
    # A materials revision does not touch the contract.
    r = client.post(f"{X}/projects/PRJ-002/change-orders", headers=rohan, json={**body, "contract_change": "5000"})
    assert r.status_code == 201 and r.json()["contract_change"] == "0.00"
    co = r.json()
    want = 9 * Decimal(module["budget_rate"]) - 2 * Decimal(la["budget_rate"]) + 4000
    assert Decimal(co["cost_change"]) == want and co["chain"] == ["Purchase head", "Finance head"]
    assert [x["action"] for x in co["line_items"]] == ["change", "remove", "add"]
    # Nothing changes until approved.
    assert _mats(client, rohan)[la["id"]]["qty"] == la["qty"]
    r = client.post(f"{X}/change-orders/{co['id']}/submit", headers=rohan)
    assert r.status_code == 200 and r.json()["waiting_for"] == "Purchase head"
    assert client.put(f"{X}/change-orders/{co['id']}", headers=rohan, json=body).status_code == 409
    assert client.post(f"{X}/change-orders/{co['id']}/decision", headers=rohan, json={"approve": True}).status_code == 409
    assert client.post(f"{X}/change-orders/{co['id']}/decision", headers=amit, json={"approve": True}).status_code == 403
    # Sent back, corrected, sent again.
    assert "Say what should change" in client.post(f"{X}/change-orders/{co['id']}/decision", headers=meera, json={"approve": False}).text
    r = client.post(f"{X}/change-orders/{co['id']}/decision", headers=meera, json={"approve": False, "note": "Keep one arrester."})
    assert r.json()["status"] == "draft" and "Keep one arrester" in r.json()["return_note"]
    body["lines"][1]["qty"] = 1
    client.put(f"{X}/change-orders/{co['id']}", headers=rohan, json=body)
    client.post(f"{X}/change-orders/{co['id']}/submit", headers=rohan)
    inbox = client.get("/api/approvals", headers=meera).json()
    assert any(x["id"] == co["id"] for x in inbox["change_orders"])
    client.post(f"{X}/change-orders/{co['id']}/decision", headers=meera, json={"approve": True})
    r = client.post(f"{X}/change-orders/{co['id']}/decision", headers=amit, json={"approve": True})
    assert r.json()["status"] == "approved"
    after = _mats(client, rohan)
    assert Decimal(after[module["id"]]["qty"]) == Decimal(module["qty"]) + 9 and after[module["id"]]["change_number"] == co["number"]
    assert after[la["id"]]["qty"] == "1"
    net = next(m for m in after.values() if m["name"] == "Bird net, UV stabilised")
    assert net["source"] == "change" and net["qty"] == "50" and net["budget_rate"] == "80.00"
    cost = Decimal(r.json()["cost_change"])
    now = _project(client, amit, "PRJ-002")
    assert Decimal(now["budget_cost"]) == Decimal(before["budget_cost"]) + cost
    assert now["contract_value"] == before["contract_value"]
    assert client.put(f"{X}/change-orders/{co['id']}", headers=rohan, json=body).status_code == 409
    # Undone by a second revision, so the list is as other tests expect it. Lowering the budget needs only the Purchase head.
    undo = client.post(f"{X}/projects/PRJ-002/change-orders", headers=rohan, json={
        "kind": "materials", "title": "Back to the original array",
        "lines": [{"material_id": module["id"], "qty": module["qty"]}, {"material_id": la["id"], "qty": la["qty"]},
                  {"material_id": net["id"], "qty": 0}]}).json()
    assert undo["chain"] == ["Purchase head"] and Decimal(undo["cost_change"]) == -cost
    client.post(f"{X}/change-orders/{undo['id']}/submit", headers=rohan)
    assert client.post(f"{X}/change-orders/{undo['id']}/decision", headers=meera, json={"approve": True}).json()["status"] == "approved"
    assert _project(client, amit, "PRJ-002")["budget_cost"] == before["budget_cost"]
    assert _mats(client, rohan)[net["id"]]["qty"] == "0"


def test_quantity_cannot_go_below_what_is_ordered(client):
    rohan, meera, amit, suresh = _people(client)
    ordered = next((m for m in _mats(client, rohan, "PRJ-005").values() if Decimal(m["ordered"]) + Decimal(m["in_progress"]) > 0), None)
    assert ordered, "the demo has orders on PRJ-005"
    r = client.post(f"{X}/projects/PRJ-005/change-orders", headers=rohan,
                    json={"kind": "materials", "title": "Fewer of something", "lines": [{"material_id": ordered["id"], "qty": 0}]})
    assert r.status_code == 422 and "already on purchase orders" in r.text


def test_customer_change_order(client):
    rohan, meera, amit, suresh = _people(client)
    before = _project(client, amit, "PRJ-001")
    ms_before = client.get(f"/api/finance/projects/PRJ-001/milestones", headers=amit).json()
    body = {"kind": "customer", "title": "Add a 20 kWp carport", "reason": "Customer's email of 18 December.",
            "contract_change": "1200000", "billing": "own", "other_cost": "150000", "other_cost_note": "Carport structure and labour",
            "lines": [{"item_code": "MOD-545", "qty": 37}], "new_target": "2027-04-30", "customer_ref": "DCC/PO/118-A"}
    co = client.post(f"{X}/projects/PRJ-001/change-orders", headers=rohan, json=body).json()
    assert co["chain"] == ["Purchase head", "Finance head", "CEO"]
    assert Decimal(co["margin_change"]) == Decimal("1200000") - Decimal(co["cost_change"])
    r = client.post(f"{X}/change-orders/{co['id']}/submit", headers=rohan)
    assert r.status_code == 422 and "signed approval" in r.text
    up = client.post(f"/api/records/change_order/{co['id']}/attachments", headers=rohan,
                     files={"file": ("signed.pdf", PDF, "application/pdf")}, data={"category": "customer_approval"})
    assert up.status_code == 201, up.text
    assert client.post(f"{X}/change-orders/{co['id']}/submit", headers=rohan).json()["status"] == "pending_approval"
    for h in (meera, amit):
        client.post(f"{X}/change-orders/{co['id']}/decision", headers=h, json={"approve": True})
    assert _project(client, amit, "PRJ-001")["contract_value"] == before["contract_value"]     # still waiting for the CEO
    r = client.post(f"{X}/change-orders/{co['id']}/decision", headers=suresh, json={"approve": True}).json()
    assert r["status"] == "approved" and r["applied"]["contract_to"] == f"{Decimal(before['contract_value']) + 1200000:.2f}"
    now = _project(client, amit, "PRJ-001")
    assert Decimal(now["contract_value"]) == Decimal(before["contract_value"]) + 1200000
    assert now["target_commissioning"] == "2027-04-30"
    ms = client.get(f"/api/finance/projects/PRJ-001/milestones", headers=amit).json()
    assert ms["complete"] and Decimal(ms["planned"]) == Decimal(now["contract_value"])
    assert sum(Decimal(i["percent"]) for i in ms["items"]) == 100
    own = next(i for i in ms["items"] if i["name"].startswith(co["number"]))
    assert own["amount"] == "1200000.00" and own["status"] == "to_bill"
    invoiced = [i for i in ms_before["items"] if i["status"] != "to_bill"]
    for i in invoiced:
        assert next(x for x in ms["items"] if x["id"] == i["id"])["amount"] == i["amount"]
    # Finance can still edit the milestones afterwards: the shares add up.
    plan = [{"id": i["id"], "name": i["name"], "percent": i["percent"]} for i in ms["items"]]
    assert client.put(f"/api/finance/projects/PRJ-001/milestones", headers=amit, json={"items": plan}).status_code == 200

    # A reduction spread over the milestones not yet billed.
    red = client.post(f"{X}/projects/PRJ-001/change-orders", headers=rohan,
                      json={"kind": "customer", "title": "Customer drops the monitoring app", "contract_change": "-50000",
                            "billing": "own"})
    assert "spread it" in red.text
    red = client.post(f"{X}/projects/PRJ-001/change-orders", headers=rohan,
                      json={"kind": "customer", "title": "Customer drops the monitoring app", "contract_change": "-50000"}).json()
    assert red["billing"] == "spread" and red["chain"] == ["Finance head", "CEO"]
    client.post(f"/api/records/change_order/{red['id']}/attachments", headers=rohan,
                files={"file": ("email.pdf", PDF, "application/pdf")}, data={"category": "customer_approval"})
    client.post(f"{X}/change-orders/{red['id']}/submit", headers=rohan)
    client.post(f"{X}/change-orders/{red['id']}/decision", headers=amit, json={"approve": True})
    client.post(f"{X}/change-orders/{red['id']}/decision", headers=suresh, json={"approve": True})
    ms2 = client.get(f"/api/finance/projects/PRJ-001/milestones", headers=amit).json()
    now2 = _project(client, amit, "PRJ-001")
    assert Decimal(now2["contract_value"]) == Decimal(now["contract_value"]) - 50000
    assert Decimal(ms2["planned"]) == Decimal(now2["contract_value"]) and sum(Decimal(i["percent"]) for i in ms2["items"]) == 100
    for i in invoiced:
        assert next(x for x in ms2["items"] if x["id"] == i["id"])["amount"] == i["amount"]
    lst = client.get(f"{X}/projects/PRJ-001/change-orders", headers=rohan).json()
    assert Decimal(lst["approved_contract_change"]) == Decimal(1150000)


def test_change_orders_hide_costs_by_role(client):
    sales = login(client, "sales@iniksa.com")
    rohan = login(client, "purchase@iniksa.com")
    co = client.post(f"{X}/projects/PRJ-004/change-orders", headers=rohan,
                     json={"kind": "customer", "title": "Extra earthing pits", "contract_change": "40000", "other_cost": "25000",
                           "other_cost_note": "Pits and labour"}).json()
    r = client.get(f"{X}/change-orders/{co['id']}", headers=sales)
    if r.status_code == 200:
        assert r.json()["cost_change"] is None and r.json()["contract_change"] == "40000.00"
    else:
        assert r.status_code == 403
    client.post(f"{X}/change-orders/{co['id']}/cancel", headers=rohan)
    assert client.get(f"{X}/change-orders/{co['id']}", headers=rohan).json()["status"] == "cancelled"


def _project_id(client, h, code):
    return client.get(f"{X}/projects/{code}/documents", headers=h).json()["project_id"]


def test_project_documents_with_versions(client):
    meera, rohan, sales = login(client, "projects@iniksa.com"), login(client, "purchase@iniksa.com"), login(client, "sales@iniksa.com")
    pid = _project_id(client, meera, "PRJ-003")
    url = f"/api/records/project/{pid}/attachments"
    up = lambda h, **data: client.post(url, headers=h, files={"file": ("sld.pdf", PDF, "application/pdf")}, data=data)  # noqa: E731
    assert up(meera, category="site_photo").status_code == 422                    # not a project document type
    v1 = up(meera, category="drawing", title="Single line diagram")
    assert v1.status_code == 201, v1.text
    v2 = up(meera, category="other", replaces=v1.json()["id"], note="Revised after DISCOM comments")
    assert v2.status_code == 201
    assert up(meera, category="drawing", replaces=v1.json()["id"]).status_code == 409   # only the latest can be replaced
    docs = client.get(f"{X}/projects/PRJ-003/documents", headers=meera).json()
    sld = next(d for d in docs["documents"] if d["title"] == "Single line diagram")
    assert sld["version"] == 2 and sld["category"] == "drawing" and [e["version"] for e in sld["earlier"]] == [1]
    assert sld["note"] == "Revised after DISCOM comments"
    assert {c["key"] for c in docs["categories"]} >= {"drawing", "agreement", "statutory_approval", "handover"}
    # Removing the latest brings the earlier one back.
    assert client.delete(f"/api/attachments/{v2.json()['id']}", headers=meera).status_code == 200
    docs = client.get(f"{X}/projects/PRJ-003/documents", headers=meera).json()
    assert next(d for d in docs["documents"] if d["title"] == "Single line diagram")["version"] == 1
    # Attached elsewhere: a change order's signed copy shows under the project.
    co = client.post(f"{X}/projects/PRJ-003/change-orders", headers=rohan, json={"kind": "customer", "title": "Extra string monitoring",
                                                                                 "contract_change": "30000"}).json()
    client.post(f"/api/records/change_order/{co['id']}/attachments", headers=rohan,
                files={"file": ("ok.pdf", PDF, "application/pdf")}, data={"category": "customer_approval"})
    docs = client.get(f"{X}/projects/PRJ-003/documents", headers=meera).json()
    assert any(r["source"] == f"Change order {co['number']}" for r in docs["related"])
    client.post(f"{X}/change-orders/{co['id']}/cancel", headers=rohan)
    # Who may not see Project execution may not see its documents.
    if client.get("/api/projects", headers=sales).status_code == 403:
        assert client.get(f"{X}/projects/PRJ-003/documents", headers=sales).status_code == 403
