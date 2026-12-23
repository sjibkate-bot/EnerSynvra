"""Database setup: create the database, apply migrations, load demo data.

    python scripts/db.py migrate        # create database if missing, apply migrations/*.sql in order
    python scripts/db.py seed           # load the demo tenant (Iniksa Demo EPC)
    python scripts/db.py reset          # drop and recreate the database, then migrate and seed
    python scripts/db.py set-passwords  # give every user ENERSYNVRA_DEMO_PASSWORD (e.g. on a public copy)

Uses ENERSYNVRA_ADMIN_DATABASE_URL (owner) for schema changes and the app role,
with row-level security, for loading tenant data.
"""

from __future__ import annotations

import os
import json
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from enersynvra.platform import db  # noqa: E402
from enersynvra.platform.auth import hash_password  # noqa: E402
from enersynvra.platform.config import settings  # noqa: E402
from enersynvra.posting.engine import PostingEngine  # noqa: E402
from enersynvra.posting.pg_ledger import PostgresLedger  # noqa: E402
from enersynvra.posting.templates import india_epc as t  # noqa: E402

DEMO_EMAIL = "demo@iniksa.com"
# A public copy sets its own password; the default is for laptops only.
DEMO_PASSWORD = os.environ.get("ENERSYNVRA_DEMO_PASSWORD") or "EnerVelo@2027"


def _server_url(url: str) -> str:
    return make_url(url).set(database="postgres").render_as_string(hide_password=False)


def create_database(admin_url: str, drop: bool = False) -> None:
    name = make_url(admin_url).database
    eng = create_engine(_server_url(admin_url), isolation_level="AUTOCOMMIT")
    with eng.connect() as c:
        if drop:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        if not c.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}).first():
            c.execute(text(f'CREATE DATABASE "{name}"'))
    eng.dispose()


def migrate(admin_url: str) -> None:
    create_database(admin_url)
    eng = create_engine(admin_url)
    with eng.begin() as c:
        c.execute(text("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY, applied_at timestamptz DEFAULT now())"))
        done = {r[0] for r in c.execute(text("SELECT name FROM schema_migrations"))}
    for f in sorted((ROOT / "migrations").glob("*.sql")):
        if f.name in done:
            continue
        with eng.begin() as c:
            with c.connection.dbapi_connection.cursor() as cur:  # raw driver: no placeholder parsing
                cur.execute(f.read_text())
            c.execute(text("INSERT INTO schema_migrations (name) VALUES (:n)"), {"n": f.name})
        print(f"applied {f.name}")
    app_pw = os.environ.get("ENERSYNVRA_APP_DB_PASSWORD")
    if app_pw:  # the app's own login gets the server's password instead of the default
        with eng.begin() as c:
            c.execute(text("SELECT set_config('enervelo.pw', :p, true)"), {"p": app_pw})
            c.execute(text("DO $$ BEGIN EXECUTE format('ALTER ROLE enersynvra_app PASSWORD %L', "
                           "current_setting('enervelo.pw')); END $$"))
    eng.dispose()


# ---- demo data (fictional companies) --------------------------------------------------

PARTIES = [
    # name, GSTIN, city, state, industry, tariff, sanctioned load kVA, monthly bill INR, contact, phone, email
    ("Shree Ganesh Textiles", "27AAACS4821K1Z2", "Bhiwandi", "Maharashtra", "Textiles", "HT", 450, 1150000, "Rakesh Agarwal", "98200 41122", "rakesh@shreeganeshtex.example"),
    ("Deccan Cold Chain", "27AAHFD7310L1Z9", "Pune", "Maharashtra", "Cold storage", "HT", 320, 780000, "Meera Kulkarni", "98220 55310", "meera@deccancold.example"),
    ("Kaveri Auto Components", "33AABCK5527M1Z4", "Hosur", "Tamil Nadu", "Auto components", "HT", 900, 2350000, "S. Raghavan", "94430 18820", "raghavan@kaveriauto.example"),
    ("Narmada Pharma Packaging", "24AADCN2904P1Z7", "Vadodara", "Gujarat", "Pharma packaging", "HT", 600, 1420000, "Hetal Shah", "98250 77104", "hetal@narmadapack.example"),
    ("Sahyadri Agro Processors", "27AAKFS3318Q1Z1", "Nashik", "Maharashtra", "Food processing", "HT", 650, 1680000, "Vijay Patil", "98230 66201", "vijay@sahyadriagro.example"),
    ("Malabar Rubber Works", "32AAACM6612R1Z5", "Kochi", "Kerala", "Rubber goods", "HT", 420, 960000, "Thomas Mathew", "94470 31556", "thomas@malabarrubber.example"),
    ("Indus Precision Castings", "24AAECI8105S1Z3", "Rajkot", "Gujarat", "Foundry", "HT", 2500, 6400000, "Jignesh Patel", "98240 90017", "jignesh@induscast.example"),
    ("Lotus Care Hospitals", "27AAATL4470T1Z8", "Nagpur", "Maharashtra", "Healthcare", "HT", 300, 690000, "Dr. Anjali Deshmukh", "98220 12093", "admin@lotuscare.example"),
    ("Vindhya Building Products", "23AACCV9023U1Z6", "Indore", "Madhya Pradesh", "Building materials", "HT", 1200, 3100000, "Amit Jain", "98260 44380", "amit@vindhyabp.example"),
    ("Godavari Dairy Cooperative", "37AAAAG1186V1Z2", "Rajahmundry", "Andhra Pradesh", "Dairy", "HT", 500, 1250000, "K. Srinivas", "94400 25871", "srinivas@godavaridairy.example"),
    ("Konkan Marine Foods", "27AAJCK2259W1Z0", "Ratnagiri", "Maharashtra", "Seafood", "LT", 150, 410000, "Nikhil Sawant", "98900 76234", "nikhil@konkanmarine.example"),
    ("Aravali Polymers", "08AAECA7731X1Z4", "Bhiwadi", "Rajasthan", "Plastics", "HT", 700, 1840000, "Rohit Sharma", "98290 51143", "rohit@aravalipoly.example"),
]

# party, title, stage, kWp, value (INR), probability, owner, days to close, days in current stage, lost reason
OPPORTUNITIES = [
    ("Sahyadri Agro Processors", "Rooftop + carport, cold store block", "negotiation", 420, 17640000, 70, "Ananya Kulkarni", 12, 9, None),
    ("Malabar Rubber Works", "Factory rooftop, phase 1", "negotiation", 260, 11180000, 70, "Rahul Menon", 20, 23, None),
    ("Vindhya Building Products", "Ground-mount captive plant", "proposal", 900, 35100000, 50, "Ananya Kulkarni", 35, 6, None),
    ("Godavari Dairy Cooperative", "Chilling centre rooftops (4 sites)", "proposal", 340, 14620000, 50, "Kiran Reddy", 40, 31, None),
    ("Konkan Marine Foods", "Processing hall rooftop", "proposal", 210, 9240000, 50, "Rahul Menon", 28, 12, None),
    ("Aravali Polymers", "Rooftop with net metering", "design", 480, 20160000, 35, "Vikram Shekhawat", 55, 4, None),
    ("Deccan Cold Chain", "Second warehouse, Chakan", "design", 150, 6600000, 35, "Ananya Kulkarni", 60, 17, None),
    ("Kaveri Auto Components", "Plant 2 rooftop expansion", "survey", 350, 14700000, 20, "Kiran Reddy", 75, 8, None),
    ("Narmada Pharma Packaging", "Battery storage add-on", "survey", 120, 7800000, 20, "Vikram Shekhawat", 90, 26, None),
    ("Lotus Care Hospitals", "Second campus, Wardha Road", "lead", 180, 7920000, 10, "Ananya Kulkarni", 120, 3, None),
    ("Indus Precision Castings", "Open-access solar feasibility", "lead", 2000, 76000000, 10, "Vikram Shekhawat", 150, 11, None),
    ("Malabar Rubber Works", "Warehouse rooftop, phase 2", "lead", 140, 6020000, 10, "Rahul Menon", 140, 2, None),
    ("Shree Ganesh Textiles", "Weaving unit 1 rooftop", "won", 250, 11250000, 100, "Ananya Kulkarni", -60, 64, None),
    ("Kaveri Auto Components", "Plant 1 rooftop", "won", 500, 21000000, 100, "Kiran Reddy", -150, 160, None),
    ("Narmada Pharma Packaging", "Packaging line rooftop", "won", 320, 14080000, 100, "Vikram Shekhawat", -90, 95, None),
    ("Konkan Marine Foods", "Diesel replacement study", "lost", 90, 4050000, 0, "Rahul Menon", -20, 25, "Financing not available"),
    ("Aravali Polymers", "Warehouse rooftop (2025)", "lost", 200, 8600000, 0, "Vikram Shekhawat", -200, 210, "Chose a competitor"),
]

LEADS = [
    # company, contact, designation, phone, email, gstin, city, state, industry, source, tariff, bill, load, roof, owner, status, days ago, notes, disqualify reason
    ("Pune Precision Gears", "Sanjay Bhosale", "Plant head", "98220 30419", "sanjay@punegears.example", None, "Chakan", "Maharashtra",
     "Auto components", "website", "HT", 1450000, 500, 5200, "Ananya Kulkarni", "new", 0, "Asked for a call back after 4 pm.", None),
    ("Saurashtra Salt Works", "Dilip Joshi", "Owner", "98251 66702", None, None, "Bhavnagar", "Gujarat",
     "Food processing", "channel_partner", "LT", 320000, 140, 2100, "Vikram Shekhawat", "new", 1, "Referred by SunEdge Installers.", None),
    ("Hotel Sea Breeze", "Fiona D'Souza", "General manager", None, "gm@seabreeze.example", None, "Alibag", "Maharashtra",
     "Hospitality", "exhibition", "LT", 540000, 200, 1300, "Ananya Kulkarni", "new", 2, "Met at Intersolar India, Gandhinagar.", None),
    ("Coimbatore Spinning Mills", "R. Senthil", "Director", "94431 22785", "senthil@cbespin.example", "33AAACC7720H1Z8", "Coimbatore",
     "Tamil Nadu", "Textiles", "referral", "HT", 3800000, 1500, 14000, "Kiran Reddy", "contacted", 4, "Two units; wants open-access option too.", None),
    ("Bharat Cold Logistics", "Prakash Yadav", "Operations manager", "98990 41380", "prakash@bharatcold.example", None, "Nagpur",
     "Maharashtra", "Cold storage", "cold_call", "HT", 890000, 350, 4400, "Ananya Kulkarni", "contacted", 6, "", None),
    ("Shree Ganesh Textiles", "Rakesh Agarwal", "Managing director", "98200 41122", "rakesh@shreeganeshtex.example",
     "27AAACS4821K1Z2", "Bhiwandi", "Maharashtra", "Textiles", "existing_customer", "HT", 1150000, 450, 3800, "Ananya Kulkarni",
     "new", 0, "Weaving unit 2 rooftop.", None),
    ("Green Valley School", "Sr. Mary Joseph", "Principal", "94471 90233", None, None, "Thrissur", "Kerala",
     "Education", "whatsapp", "LT", 60000, 40, 900, "Rahul Menon", "disqualified", 9, "", "Load too small for a C&I project; referred to residential partner."),
    ("Indore Agro Foods", "Pankaj Verma", "CFO", "98270 11208", "pankaj@indoreagro.example", None, "Indore", "Madhya Pradesh",
     "Food processing", "website", "HT", 1900000, 800, 2600, "Vikram Shekhawat", "contacted", 3, "Roof area limited; ask about ground space.", None),
]

# code, party, name, kWp, stage, contract, budget, actual, committed, to-complete, billed, collected, target (days)
PROJECTS = [
    ("PRJ-001", "Shree Ganesh Textiles", "Weaving unit 1 rooftop", 250, "installation",
     11250000, 9200000, 5840000, 1860000, 1910000, 5625000, 4500000, 38),
    ("PRJ-002", "Deccan Cold Chain", "Bhosari cold store rooftop", 180, "procurement",
     7920000, 6410000, 1230000, 4150000, 1340000, 1584000, 1584000, 64),
    ("PRJ-003", "Kaveri Auto Components", "Plant 1 rooftop", 500, "commissioning",
     21000000, 17150000, 16280000, 640000, 990000, 16800000, 12600000, 9),
    ("PRJ-004", "Narmada Pharma Packaging", "Packaging line rooftop", 320, "installation",
     14080000, 11520000, 7160000, 2890000, 2640000, 5632000, 4224000, 30),
    ("PRJ-005", "Indus Precision Castings", "Foundry shed rooftop", 400, "planning",
     17200000, 13930000, 320000, 0, 13610000, 1720000, 1720000, 120),
    ("PRJ-006", "Lotus Care Hospitals", "Main campus rooftop", 150, "handed_over",
     6750000, 5540000, 5790000, 0, 0, 6750000, 6075000, -45),
]

ALERTS = [
    ("critical", "Lotus Care Hospitals · 150 kWp", "INV-02 (Sungrow SG50CX)", "No data for 3 h 20 min; communication lost", 96),
    ("warning", "Sahyadri Agro (legacy) · 200 kWp", "String 3B", "Output 31% below weather-adjusted expectation since 10:40", 42),
    ("warning", "Kaveri Auto Components · 500 kWp", "INV-05 (Huawei SUN2000-100KTL)", "Insulation resistance trending low", 0),
    ("info", "Lotus Care Hospitals · 150 kWp", "Module cleaning", "Soiling loss estimated at 4.8%; cleaning visit due", 18),
]

USERS = [
    (DEMO_EMAIL, "Sneha Joshi", "admin"),
    ("finance@iniksa.com", "Amit Deshpande", "finance"),
    ("sales@iniksa.com", "Ananya Kulkarni", "sales"),
    ("rahul@iniksa.com", "Rahul Menon", "sales"),
    ("kiran@iniksa.com", "Kiran Reddy", "sales"),
    ("vikram@iniksa.com", "Vikram Shekhawat", "sales"),
    ("projects@iniksa.com", "Meera Kulkarni", "projects"),
    ("purchase@iniksa.com", "Rohan Desai", "projects"),
    ("service@iniksa.com", "Arjun Patil", "service"),
    ("owner@iniksa.com", "Suresh Joshi", "viewer"),
]
# Per-user exceptions to the role defaults: Vikram, a sales manager, also sees Finance.
ACCESS_OVERRIDES = [("vikram@iniksa.com", "finance", "view")]
# A custom role the company defined itself, given to Rahul (who runs the Kochi branch).
CUSTOM_ROLES = [
    ("c_branch_manager", "Branch manager", "Runs a branch: wins the work and delivers the projects.",
     {"acquisition": "edit", "engineering": "edit", "commercial": "edit", "supply": "view", "projects": "edit",
      "energy": "view", "assets": "view", "finance": "none"}, ["rahul@iniksa.com"]),
]


def _extra_events() -> list:
    """More ledger activity on other projects, beyond the blueprint golden scenario."""
    d = date(2026, 9, 1)
    site2 = {"project": "PRJ-002", "warehouse": "WH-01"}
    site4 = {"project": "PRJ-004", "warehouse": "WH-02"}
    return [
        t.ev("X01", "CUSTOMER_ADVANCE_RECEIVED", d, "RCPT-0014", {"amount": "1584000"}, t.BANK_ATTR, {"project": "PRJ-002"}),
        t.ev("X02", "GRN_POSTED", d + timedelta(days=6), "GRN-0031", {"value": "2860000"},
             {"document_type": "PO", "item_class": "SOLAR_PANEL"}, site2),
        t.ev("X03", "GRN_POSTED", d + timedelta(days=7), "GRN-0032", {"value": "415000"},
             {"document_type": "PO", "item_class": "CABLE"}, site2),
        t.ev("X04", "VENDOR_BILL_POSTED", d + timedelta(days=9), "BILL-0088",
             {"goods": "2860000", "cgst": "0", "sgst": "0", "igst": "343200", "gst_cost_project": "0", "gst_cost_other": "0", "tds": "2860", "payable": "3200340"}),
        t.ev("X05", "GRN_POSTED", d + timedelta(days=12), "GRN-0035", {"value": "3640000"},
             {"document_type": "PO", "item_class": "SOLAR_PANEL"}, site4),
        t.ev("X06", "MATERIAL_ISSUED", d + timedelta(days=15), "ISS-0042", {"cost": "3120000"}, {"item_class": "SOLAR_PANEL"}, site4),
        t.ev("X07", "PROJECT_COST_ACCRUED", d + timedelta(days=20), "SUBCON-0019", {"amount": "485000"}, {}, {"project": "PRJ-004"}),
        t.ev("X08", "SUPPLIER_PAYMENT", d + timedelta(days=24), "PAY-0077", {"amount": "3200340"}, t.BANK_ATTR),
        t.ev("X09", "CUSTOMER_INVOICE_POSTED", d + timedelta(days=28), "INV-0052",
             {"receivable": "6645760", "revenue": "5632000", "cgst": "0", "sgst": "0", "igst": "1013760"}, {}, {"project": "PRJ-004"}),
        t.ev("X10", "CUSTOMER_RECEIPT", d + timedelta(days=40), "RCPT-0021", {"amount": "4984320", "tds": "0", "settled": "4984320"}, t.BANK_ATTR, {"project": "PRJ-004"}),
    ]


def seed(admin_url: str, app_url: str, tenant_name: str = "Iniksa Demo EPC", users=USERS, with_data: bool = True) -> UUID:
    admin = create_engine(admin_url)
    with admin.begin() as c:
        existing = c.execute(text("SELECT id FROM tenants WHERE name = :n"), {"n": tenant_name}).scalar_one_or_none()
        if existing:
            print(f"tenant '{tenant_name}' already exists; skipping")
            return UUID(str(existing))
        tid = UUID(str(c.execute(text("INSERT INTO tenants (name) VALUES (:n) RETURNING id"), {"n": tenant_name}).scalar_one()))
    admin.dispose()

    db.configure(app_url)
    today = date.today()
    with db.tenant_session(tid) as s:  # from here on, row-level security applies
        p = {"t": str(tid)}
        for email, name, role in users:
            s.execute(text("INSERT INTO users (tenant_id, email, full_name, role, password_hash) VALUES (:t, :e, :n, :r, :h)"),
                      {**p, "e": email, "n": name, "r": role, "h": hash_password(DEMO_PASSWORD)})
        if users is USERS:
            for key, label, desc, levels, holders in CUSTOM_ROLES:
                s.execute(text("INSERT INTO tenant_roles (tenant_id, key, label, description, defaults, created_by) "
                               "VALUES (:t, :k, :l, :d, CAST(:df AS jsonb), :by)"),
                          {**p, "k": key, "l": label, "d": desc, "df": json.dumps(levels), "by": DEMO_EMAIL})
                for email in holders:
                    s.execute(text("UPDATE users SET role = :k WHERE email = :e"), {"k": key, "e": email})
            for email, module, level in ACCESS_OVERRIDES:
                s.execute(text("INSERT INTO user_module_access (tenant_id, user_id, module, level) "
                               "SELECT :t, id, :m, :l FROM users WHERE email = :e"), {**p, "e": email, "m": module, "l": level})
        s.execute(text("INSERT INTO companies (tenant_id, code, name, gstin) VALUES (:t, :c, :n, :g)"),
                  {**p, "c": t.COMPANY, "n": f"{tenant_name} Pvt Ltd", "g": "27AAGCI5501N1Z3"})
        for a in t.ACCOUNTS:
            s.execute(text("INSERT INTO accounts (tenant_id, company, code, name, type, account_group) VALUES (:t, :c, :code, :n, :ty, :g)"),
                      {**p, "c": t.COMPANY, "code": a.code, "n": a.name, "ty": a.type.value, "g": t.GROUPS[a.code]})
        if not with_data:
            return tid
        party_ids = {}
        for name, gstin, city, state, seg, tariff, load, bill, contact, phone, email in PARTIES:
            party_ids[name] = s.execute(text(
                "INSERT INTO parties (tenant_id, name, gstin, city, state, segment, tariff_category, sanctioned_load_kva, "
                "monthly_bill_inr, contact_name, phone, email) VALUES (:t, :n, :g, :c, :s, :seg, :tc, :l, :b, :cn, :ph, :em) RETURNING id"),
                {**p, "n": name, "g": gstin, "c": city, "s": state, "seg": seg, "tc": tariff, "l": load, "b": bill,
                 "cn": contact, "ph": phone, "em": email}).scalar_one()
        now = datetime.now(timezone.utc)
        path = ["lead", "survey", "design", "proposal", "negotiation"]
        for party, title, stage, kwp, value, prob, owner, days, in_stage, lost_reason in OPPORTUNITIES:
            changed = now - timedelta(days=in_stage, hours=3)
            oid = s.execute(text(
                "INSERT INTO opportunities (tenant_id, party_id, title, stage, capacity_kwp, value_inr, probability, owner, "
                "expected_close, stage_changed_at, lost_reason, created_at) VALUES (:t, :pid, :ti, :st, :k, :v, :pr, :o, :ec, :ch, :lr, :cr) "
                "RETURNING id"),
                {**p, "pid": party_ids[party], "ti": title, "st": stage, "k": kwp, "v": value, "pr": prob, "o": owner,
                 "ec": today + timedelta(days=days), "ch": changed, "lr": lost_reason,
                 "cr": changed - timedelta(days=12 * (path.index(stage) if stage in path else 3))}).scalar_one()
            # Stage history from qualification to the current stage, 12 days per earlier stage.
            steps = path[: path.index(stage) + 1] if stage in path else path[:4] + [stage]
            prev = None
            for i, st in enumerate(steps):
                at = changed - timedelta(days=12 * (len(steps) - 1 - i))
                note = "Qualified from lead" if prev is None else (f"Lost: {lost_reason}" if st == "lost" else "")
                s.execute(text(
                    "INSERT INTO opportunity_stage_history (tenant_id, opportunity_id, from_stage, to_stage, note, changed_by, changed_at) "
                    "VALUES (:t, :o, :f, :to, :n, :by, :at)"),
                    {**p, "o": oid, "f": prev, "to": st, "n": note, "by": "sales@iniksa.com", "at": at})
                prev = st
        from enersynvra.crm.sizing import estimate as size_estimate
        for (company, contact, desig, phone, email, gstin, city, state, industry, source, tariff, bill, load, roof, owner,
             status, days_ago, notes, dq) in LEADS:
            est = size_estimate(Decimal(bill), Decimal(load), Decimal(roof), tariff)
            s.execute(text(
                "INSERT INTO leads (tenant_id, company_name, contact_name, designation, phone, email, gstin, city, state, industry, "
                "source, tariff_category, monthly_bill_inr, sanctioned_load_kva, roof_area_sqm, estimated_kwp, notes, owner, status, "
                "disqualify_reason, created_by, created_at) VALUES (:t, :co, :cn, :d, :ph, :em, :g, :c, :st, :i, :src, :tc, :b, :l, :r, "
                ":k, :n, :o, :stat, :dq, :by, :at)"),
                {**p, "co": company, "cn": contact, "d": desig, "ph": phone, "em": email, "g": gstin, "c": city, "st": state,
                 "i": industry, "src": source, "tc": tariff, "b": bill, "l": load, "r": roof, "k": est.kwp, "n": notes, "o": owner,
                 "stat": status, "dq": dq, "by": "sales@iniksa.com", "at": now - timedelta(days=days_ago, hours=2)})
        for code, party, name, kwp, stage, contract, budget, actual, committed, etc, billed, collected, days in PROJECTS:
            s.execute(text(
                "INSERT INTO projects (tenant_id, code, party_id, name, city, capacity_kwp, stage, contract_value, budget_cost, "
                "actual_cost, committed_cost, estimate_to_complete, billed, collected, target_commissioning, site_state) VALUES "
                "(:t, :code, :pid, :n, (SELECT city FROM parties WHERE id = :pid), :k, :st, :cv, :bc, :ac, :cc, :etc, :b, :col, :tc, "
                "(SELECT state FROM parties WHERE id = :pid))"),
                {**p, "code": code, "pid": party_ids[party], "n": name, "k": kwp, "st": stage, "cv": contract, "bc": budget,
                 "ac": actual, "cc": committed, "etc": etc, "b": billed, "col": collected, "tc": today + timedelta(days=days)})
        # Individual (residential) leads: the person's name is the customer name.
        for name, ptype, phone, email, city, bill, load, roof, owner, days, note in [
            ("Rajesh Iyer", "villa", "98810 22417", "rajesh.iyer@example.com", "Pune", 9500, 10, 120, "Ananya Kulkarni", 1,
             "Villa in Baner; wants net metering and a battery for evening load."),
            ("Kavita Deshpande", "independent_house", "98230 55190", None, "Nagpur", 4200, 5, 60, "Ananya Kulkarni", 2,
             "Asked about the PM Surya Ghar subsidy."),
        ]:
            est = size_estimate(Decimal(bill), Decimal(load), Decimal(roof), "LT")
            s.execute(text(
                "INSERT INTO leads (tenant_id, customer_type, property_type, company_name, contact_name, phone, email, city, state, "
                "industry, source, tariff_category, monthly_bill_inr, sanctioned_load_kva, roof_area_sqm, estimated_kwp, notes, owner, "
                "created_by, created_at) VALUES (:t, 'individual', :pt, :n, :n, :ph, :em, :c, 'Maharashtra', 'Residential', 'website', "
                "'LT', :b, :l, :r, :k, :note, :o, 'sales@iniksa.com', :at)"),
                {**p, "pt": ptype, "n": name, "ph": phone, "em": email, "c": city, "b": bill, "l": load, "r": roof, "k": est.kwp,
                 "note": note, "o": owner, "at": now - timedelta(days=days, hours=5)})
        # A few comments so lead and opportunity pages show an activity trail.
        sample_comments = [
            ("Pune Precision Gears", "Sanjay prefers WhatsApp for documents; keep calls for decisions.", "Ananya Kulkarni", "sales@iniksa.com", 1),
        ]
        for company, body, name, email, days in sample_comments:
            lid = s.execute(text("SELECT id FROM leads WHERE company_name = :c"), {"c": company}).scalar_one()
            s.execute(text("INSERT INTO record_comments (tenant_id, entity_type, entity_id, kind, body, author, author_name, created_at) "
                           "VALUES (:t, 'lead', :i, 'comment', :b, :a, :n, :at)"),
                      {**p, "i": lid, "b": body, "a": email, "n": name, "at": now - timedelta(days=days, hours=1)})
        # Contact history for every contacted lead: how the customer was reached and what was discussed.
        sample_contacts = [
            ("Coimbatore Spinning Mills", "call", "Spoke to Mr Senthil. Two units, 1.5 MW combined; wants an open-access comparison as well as rooftop.",
             "Kiran Reddy", "kiran@iniksa.com", 3, None),
            ("Coimbatore Spinning Mills", "meeting", "Met Mr Senthil and their electrical in-charge at the Peelamedu unit. Agreed on a site survey of both roofs; they will send 12 months of HT bills.",
             "Kiran Reddy", "kiran@iniksa.com", 1, 4),
            ("Bharat Cold Logistics", "call", "Prakash confirmed the 350 kVA sanctioned load and a 4,400 m² roof. Interested in reducing evening peak charges; asked for a budgetary price.",
             "Ananya Kulkarni", "sales@iniksa.com", 2, 3),
            ("Indore Agro Foods", "call", "Pankaj (CFO) wants payback under four years. Roof area is limited; asked whether ground space next to the warehouse can be used.",
             "Vikram Shekhawat", "vikram@iniksa.com", 2, 2),
        ]
        for company, channel, body, name, email, days, follow in sample_contacts:
            lid = s.execute(text("SELECT id FROM leads WHERE company_name = :c"), {"c": company}).scalar_one()
            at = now - timedelta(days=days, hours=2)
            fu = (now + timedelta(days=follow)).date() if follow else None
            s.execute(text("INSERT INTO record_comments (tenant_id, entity_type, entity_id, kind, body, author, author_name, "
                           "contact_channel, follow_up_on, created_at) VALUES (:t, 'lead', :i, 'contact', :b, :a, :n, :c, :f, :at)"),
                      {**p, "i": lid, "b": body, "a": email, "n": name, "c": channel, "f": fu, "at": at})
            s.execute(text("UPDATE leads SET last_contacted_at = :at, next_follow_up_on = :f WHERE id = :i"),
                      {"i": lid, "at": at, "f": fu})
        for i, (sev, plant, device, msg, lost) in enumerate(ALERTS):
            s.execute(text("INSERT INTO energy_alerts (tenant_id, severity, plant, device, message, lost_kwh, raised_at) "
                           "VALUES (:t, :s, :p, :d, :m, :l, :r)"),
                      {**p, "s": sev, "p": plant, "d": device, "m": msg, "l": lost, "r": now - timedelta(minutes=35 + 50 * i)})

        engine = PostingEngine(t.chart(), t.rule_book(), ledger=PostgresLedger(s, tid, t.COMPANY))
        for event in t.golden_scenario() + _extra_events():
            engine.post(event, by="finance@iniksa.com")
        if users is USERS:
            from demo_finance import seed_finance, seed_finance_setup  # noqa: E402  (same folder as this script)
            from demo_engineering import seed_engineering  # noqa: E402
            from demo_commercial import seed_branding, seed_commercial  # noqa: E402
            seed_finance(s, engine)
            seed_engineering(s, tid)
            seed_commercial(s, tid)
            seed_branding(s)
            seed_finance_setup(s)
            from demo_execution import seed_execution  # noqa: E402
            seed_execution(s)
            from demo_procurement import seed_general, seed_procurement, seed_receiving, seed_work_orders  # noqa: E402
            seed_procurement(s)
            seed_receiving(s)
            seed_general(s)
            seed_work_orders(s)
            from demo_water import seed_water  # noqa: E402
            seed_water(s)
        tb = engine.ledger.trial_balance(t.COMPANY)
        assert sum(tb.values(), Decimal(0)) == 0, "seeded ledger does not balance"
    shown = "the password set for this server" if settings.production else DEMO_PASSWORD
    print(f"seeded tenant '{tenant_name}' ({tid}); sign in as {DEMO_EMAIL} / {shown}")
    return tid


def set_passwords(admin_url: str) -> None:
    """Give every user the current demo password (ENERSYNVRA_DEMO_PASSWORD), e.g. after changing it."""
    eng = create_engine(admin_url)
    with eng.begin() as c:
        n = c.execute(text("UPDATE users SET password_hash = :h"), {"h": hash_password(DEMO_PASSWORD)}).rowcount
        c.execute(text("DELETE FROM sign_in_failures"))
    eng.dispose()
    print(f"password updated for {n} users")


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "migrate"
    if cmd == "reset":
        create_database(settings.admin_database_url, drop=True)
        migrate(settings.admin_database_url)
        seed(settings.admin_database_url, settings.database_url)
    elif cmd == "migrate":
        migrate(settings.admin_database_url)
    elif cmd == "seed":
        seed(settings.admin_database_url, settings.database_url)
    elif cmd == "set-passwords":
        set_passwords(settings.admin_database_url)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
