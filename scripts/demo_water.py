"""Demo data for the water treatment pack: bill of materials templates for RO, STP, ETP and a pump control panel; a water
treatment project template; a dairy's ETP opportunity with an approved design ready to quote; and a running ETP project
with its Pollution Control Board consents, one of them due for renewal. Fictional companies; quantities and rates are
indicative, not a standard."""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

ADMIN, PROJECTS, SALES = "demo@iniksa.com", "projects@iniksa.com", "sales@iniksa.com"


def T(code: str, basis: str, qty: str, note: str = "", round_up: bool = True) -> dict[str, Any]:
    return {"item_code": code, "basis": basis, "qty": qty, "note": note, "round_up": round_up}


TEMPLATES = [
    {"kind": "water", "process": "ro", "name": "RO plant, brackish water", "min": 10, "max": 200,
     "description": "Raw water tank, multigrade and carbon filters, antiscalant dosing, micron filter, high pressure pump, membranes "
                    "in FRP vessels, permeate tank, control panel.",
     "lines": [T("TNK-FRP-5K", "per_kld", "0.1", "half a day of raw water"), T("PMP-CF-5", "fixed", "2", "feed pump, one standby"),
               T("VSL-MGF", "fixed", "1"), T("VSL-ACF", "fixed", "1"), T("MDA-SAND", "per_m3h", "120", round_up=True),
               T("MDA-CARBON", "per_m3h", "60"), T("PMP-DOSE", "fixed", "2", "antiscalant and SMBS"), T("FLT-MICRON", "fixed", "1"),
               T("PMP-HP-RO", "fixed", "1"), T("MEM-RO-8040", "per_m3h", "1", "about 1 m³/h of permeate per element"),
               T("VSL-PV-8040", "per_m3h", "0.25", "4 elements a vessel"), T("PIPE-UPVC", "per_feed_m3h", "1"),
               T("INS-FLOW", "fixed", "2", "feed and permeate"), T("INS-PH", "fixed", "1"), T("PNL-WTP", "fixed", "1"),
               T("CHEM-ANTISC", "per_kld", "1.5", "first fill: 3 months"), T("SVC-WTP-EREC", "per_kld", "1")]},
    {"kind": "water", "process": "stp", "name": "STP, MBBR", "min": 20, "max": 500,
     "description": "Bar screen and equalisation, MBBR reactor with fine bubble aeration, tube settler, pressure sand and carbon "
                    "filters, chlorination, sludge drying beds.",
     "lines": [T("SVC-CIVIL", "per_kld", "1.6", "tanks at about 1.6 m³ per KLD"), T("PMP-CF-5", "fixed", "4", "raw and filter feed, with standbys"),
               T("BLW-TL-10", "fixed", "2", "one working, one standby"), T("MDA-MBBR", "per_kg_bod", "0.12", "about 8 kg BOD a day per m³ of media"),
               T("DIF-FINE", "per_kld", "0.6"), T("MDA-TUBE", "per_m3h", "0.8"), T("VSL-MGF", "fixed", "1"), T("VSL-ACF", "fixed", "1"),
               T("MDA-SAND", "per_m3h", "120"), T("MDA-CARBON", "per_m3h", "60"), T("PMP-DOSE", "fixed", "2", "hypochlorite and coagulant"),
               T("PIPE-UPVC", "per_m3h", "1.5"), T("INS-FLOW", "fixed", "1"), T("PNL-WTP", "fixed", "1"),
               T("CHEM-HYPO", "per_kld", "2"), T("SVC-WTP-EREC", "per_kld", "1")]},
    {"kind": "water", "process": "etp", "name": "ETP, physico-chemical and biological", "min": 20, "max": 300,
     "description": "Oil and grease trap, equalisation, flash mixer and flocculator, primary clarifier, extended aeration, "
                    "secondary clarifier, filters, sludge handling.",
     "lines": [T("SVC-CIVIL", "per_kld", "2.4", "tanks at about 2.4 m³ per KLD"), T("PMP-CF-5", "fixed", "6", "transfer and sludge pumps, with standbys"),
               T("BLW-TL-10", "per_kg_bod", "0.012", "one per about 80 kg BOD a day, at least one"), T("DIF-FINE", "per_kg_bod", "1.5"),
               T("MDA-TUBE", "per_m3h", "1"), T("PMP-DOSE", "fixed", "3", "coagulant, polymer, pH"), T("VSL-MGF", "fixed", "1"),
               T("VSL-ACF", "fixed", "1"), T("MDA-SAND", "per_m3h", "120"), T("MDA-CARBON", "per_m3h", "60"), T("PIPE-UPVC", "per_m3h", "2"),
               T("INS-FLOW", "fixed", "2"), T("INS-PH", "fixed", "1"), T("PNL-WTP", "fixed", "1"), T("CHEM-PAC", "per_kld", "6"),
               T("SVC-WTP-EREC", "per_kld", "1.3")]},
    {"kind": "panels", "process": None, "name": "Pump control panel, DOL, with PLC", "min": 1, "max": 20,
     "description": "Floor-standing MS enclosure, incomer MCCB, a DOL starter per pump, PLC for level control. Quantity is the number of panels.",
     "lines": [T("ENC-MS-800", "per_set", "1"), T("MCCB-250", "per_set", "1", "incomer"), T("SWG-MCB-3P", "per_set", "4"),
               T("CTR-CONT-32", "per_set", "4"), T("CTR-OLR", "per_set", "4"), T("PLC-CPU-14", "per_set", "1"), T("CTR-WIRE", "per_set", "1")]},
]

WATER_PLAN = [
    {"key": "kickoff", "phase": "Start and approvals", "name": "Order confirmed and advance", "duration": 0, "owner_role": "Projects", "billing": True},
    {"key": "analysis", "phase": "Start and approvals", "name": "Water analysis and process design", "duration": 7, "owner_role": "Design", "links": [{"task": "kickoff", "type": "FS", "lag": 0}]},
    {"key": "cte", "phase": "Start and approvals", "name": "Consent to Establish (CTE) from the Pollution Control Board", "duration": 30, "owner_role": "Liaison", "links": [{"task": "analysis", "type": "FS", "lag": 0}]},
    {"key": "drawings", "phase": "Start and approvals", "name": "Civil and GA drawings approved by the customer", "duration": 10, "owner_role": "Design", "links": [{"task": "analysis", "type": "FS", "lag": 0}]},
    {"key": "civil", "phase": "Civil works", "name": "Excavation, tanks and foundations", "duration": 35, "owner_role": "Site engineer", "links": [{"task": "drawings", "type": "FS", "lag": 0}, {"task": "cte", "type": "FS", "lag": 0}]},
    {"key": "curing", "phase": "Civil works", "name": "Curing and leak test of tanks", "duration": 14, "owner_role": "Site engineer", "billing": True, "links": [{"task": "civil", "type": "FS", "lag": 0}]},
    {"key": "order", "phase": "Supply", "name": "Order pumps, blowers, media and skids", "duration": 3, "owner_role": "Purchase", "links": [{"task": "drawings", "type": "FS", "lag": 0}]},
    {"key": "delivered", "phase": "Supply", "name": "Equipment delivered at site", "duration": 30, "owner_role": "Purchase", "billing": True, "links": [{"task": "order", "type": "FS", "lag": 0}]},
    {"key": "erection", "phase": "Erection", "name": "Mechanical erection of equipment and piping", "duration": 20, "owner_role": "Site engineer", "links": [{"task": "curing", "type": "FS", "lag": 0}, {"task": "delivered", "type": "FS", "lag": 0}]},
    {"key": "electrical", "phase": "Erection", "name": "Panel, cabling and instruments", "duration": 10, "owner_role": "Site engineer", "links": [{"task": "erection", "type": "SS", "lag": 7}]},
    {"key": "trial", "phase": "Commissioning", "name": "Hydraulic trial and seeding of the biology", "duration": 21, "owner_role": "Site engineer", "links": [{"task": "erection", "type": "FS", "lag": 0}, {"task": "electrical", "type": "FS", "lag": 0}]},
    {"key": "results", "phase": "Commissioning", "name": "Outlet tested by an NABL laboratory", "duration": 7, "owner_role": "Projects", "links": [{"task": "trial", "type": "FS", "lag": 0}]},
    {"key": "cto", "phase": "Commissioning", "name": "Consent to Operate (CTO) applied", "duration": 2, "owner_role": "Liaison", "links": [{"task": "results", "type": "FS", "lag": 0}]},
    {"key": "handover", "phase": "Commissioning", "name": "Handover with O&M training", "duration": 2, "owner_role": "Projects", "billing": True, "links": [{"task": "results", "type": "FS", "lag": 0}]},
]


def seed_water(s: Session, today: dt.date | None = None) -> None:
    from enersynvra.execution import consents, plans
    from enersynvra.supply import procurement as proc
    T0 = today or dt.date.today()
    tid = s.execute(text("SELECT current_setting('app.tenant_id')")).scalar_one()
    ids = {}
    for t in TEMPLATES:
        ids[t["name"]] = s.execute(text(
            "INSERT INTO bom_templates (tenant_id, kind, name, description, process, min_capacity, max_capacity, lines, created_by) "
            "VALUES (:t, :k, :n, :d, :p, :mn, :mx, CAST(:l AS jsonb), :by) RETURNING id"),
            {"t": tid, "k": t["kind"], "n": t["name"], "d": t["description"], "p": t["process"], "mn": t["min"], "mx": t["max"],
             "l": json.dumps(t["lines"]), "by": ADMIN}).scalar_one()
    plan_template = plans.save_template(s, {"name": "Water treatment plant (STP or ETP)",
                                            "description": "Civil tanks, equipment erection, commissioning and the Pollution Control Board consents",
                                            "tasks": WATER_PLAN}, ADMIN, "Sneha Joshi")

    # Godavari Dairy: an ETP opportunity with an approved design, ready for a quotation.
    party = s.execute(text("SELECT id FROM parties WHERE name = 'Godavari Dairy Cooperative'")).scalar_one()
    opp = s.execute(text(
        "INSERT INTO opportunities (tenant_id, party_id, title, stage, capacity_kwp, value_inr, probability, owner, expected_close, kind, capacity_kld) "
        "VALUES (:t, :p, 'ETP for the milk processing plant', 'design', 0, 6800000, 40, 'Ananya Kulkarni', :ec, 'water', 120) RETURNING id"),
        {"t": tid, "p": party, "ec": T0 + dt.timedelta(days=45)}).scalar_one()
    s.execute(text("INSERT INTO opportunity_stage_history (tenant_id, opportunity_id, from_stage, to_stage, note, changed_by) "
                   "VALUES (:t, :o, NULL, 'design', 'Water analysis received from the dairy', :by)"), {"t": tid, "o": opp, "by": SALES})
    from enersynvra.api import engineering as eapi
    inputs, results, bom = eapi.evaluate_kind(s, "water", {
        "template_id": str(ids["ETP, physico-chemical and biological"]), "capacity": "120", "hours": "20", "peak_factor": "1.5",
        "inlet": {"ph": "6.2", "bod": "1100", "cod": "2200", "tss": "450", "oil_grease": "120"},
        "outlet": {"ph": "7.5", "bod": "30", "cod": "250", "tss": "100", "oil_grease": "10"}}, {})
    s.execute(text(
        "INSERT INTO designs (tenant_id, number, revision, opportunity_id, status, inputs, results, bom, notes, created_by, approved_by, "
        "approved_at, kind) VALUES (:t, :n, 1, :o, 'approved', CAST(:i AS jsonb), CAST(:r AS jsonb), CAST(:b AS jsonb), :nt, :by, :by, now(), 'water')"),
        {"t": tid, "n": _next(s, "DSN"), "o": opp, "i": json.dumps(inputs), "r": json.dumps(results), "b": json.dumps(bom),
         "nt": "Dairy effluent with high fat: the oil and grease trap is sized generously.", "by": PROJECTS})

    # Konkan Marine Foods: an 80 KLD ETP under construction, with its consents.
    party = s.execute(text("SELECT id FROM parties WHERE name = 'Konkan Marine Foods'")).scalar_one()
    s.execute(text(
        "INSERT INTO projects (tenant_id, code, party_id, name, city, capacity_kwp, stage, contract_value, budget_cost, actual_cost, "
        "committed_cost, estimate_to_complete, billed, collected, target_commissioning, site_state, kind, capacity_kld) VALUES "
        "(:t, 'PRJ-007', :p, 'ETP for the seafood processing unit', 'Ratnagiri', 0, 'installation', 5400000, 4250000, 1180000, 0, 3070000, "
        "0, 0, :tc, 'Maharashtra', 'water', 80)"), {"t": tid, "p": party, "tc": T0 + dt.timedelta(days=75)})
    proc.start_from_template(s, "PRJ-007", str(ids["ETP, physico-chemical and biological"]), "80", PROJECTS)
    for c in [
        {"consent_type": "cte", "status": "granted", "authority": "Maharashtra Pollution Control Board", "reference": "MPCB/CTE/RTN/2026/0418",
         "applied_on": (T0 - dt.timedelta(days=140)).isoformat(), "granted_on": (T0 - dt.timedelta(days=95)).isoformat(),
         "conditions": "Treated effluent to meet the general standards; online flow meter at the outlet."},
        {"consent_type": "hazardous_waste", "status": "granted", "authority": "Maharashtra Pollution Control Board", "reference": "MPCB/HW/RTN/2024/1127",
         "applied_on": (T0 - dt.timedelta(days=760)).isoformat(), "granted_on": (T0 - dt.timedelta(days=700)).isoformat(),
         "valid_till": (T0 + dt.timedelta(days=40)).isoformat(), "renew_days": 90, "note": "For the ETP sludge; held by the customer, renewal by us under the contract."},
        {"consent_type": "cto", "status": "to_apply", "authority": "Maharashtra Pollution Control Board", "note": "After the NABL test of the outlet."},
        {"consent_type": "groundwater_noc", "status": "applied", "authority": "Central Ground Water Authority", "reference": "CGWA/NOC/MH/2026/55210",
         "applied_on": (T0 - dt.timedelta(days=20)).isoformat()},
    ]:
        consents.save(s, "PRJ-007", None, c, PROJECTS)

    # Enquiries that are not for solar, captured as such from the first call.
    for kind, kld, panels, name, contact, phone, city, industry, note, days in [
        ("water", "60", None, "Ratnagiri Seafood Exports", "Prakash Sawant", "98220 61734", "Ratnagiri", "Seafood",
         "MPCB notice on effluent; needs an ETP before the CTO renewal.", 2),
        ("panels", None, 12, "Shirdi Agro Pumps", "Nilesh Gaikwad", "98507 22418", "Ahilyanagar", "Other",
         "Twelve DOL pump starter panels with PLC for a lift irrigation scheme.", 4),
    ]:
        s.execute(text(
            "INSERT INTO leads (tenant_id, kind, capacity_kld, panel_count, customer_type, company_name, contact_name, phone, city, state, "
            "industry, source, notes, owner, created_by, created_at) VALUES (:t, :k, :kld, :pc, 'business', :n, :c, :ph, :city, "
            "'Maharashtra', :ind, 'website', :note, 'Ananya Kulkarni', 'sales@iniksa.com', now() - make_interval(days => :d))"),
            {"t": tid, "k": kind, "kld": kld, "pc": panels, "n": name, "c": contact, "ph": phone, "city": city, "ind": industry,
             "note": note, "d": days})
    del plan_template


def _next(s: Session, prefix: str) -> str:
    from enersynvra.platform.numbering import next_number
    return next_number(s, prefix)
