"""Delivery challans and e-way bill details for material leaving the store or a site.

Material moved under the company's own GSTIN (store to site, site back to the store, one site to another) goes with
a delivery challan, not a tax invoice. The challan is made from the movement itself, so what was moved and its value
always match the stock records; afterwards only the transport details and the e-way bill number are filled in.

E-way bill: needed when the consignment value is over ₹50,000 for movement between states, or over the company's own
state's limit within the state (some states set ₹1 lakh); goods sent for job work to another state always need one.
EnerVelo says whether one is needed, prepares the file the GST portal's bulk upload takes, and records the number the
portal gives. Validity is one day for each 200 km (20 km for over-dimensional cargo), each day running to midnight,
counted from the day after generation. The portal does not accept a document dated more than 180 days back.
"""

from __future__ import annotations

import datetime as dt
import math
import re
import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..platform import branding, tenant_config
from ..platform.india import CODE_OF, STATE_CODES, state_of_gstin
from ..platform.numbering import next_number
from .procurement import ProcError, _money, _names, _qty
from .stores import _date, _today

CENT = Decimal("0.01")
INTER_STATE_LIMIT = Decimal("50000")
SETTINGS_KEY = "dispatch.store"
REASONS = {"own_use": "For own use (to our project site)", "job_work": "Job work", "others": "Others"}
SUB_SUPPLY = {"own_use": "5", "job_work": "4", "others": "8"}
MODES = {"road": "1", "rail": "2", "air": "3", "ship": "4"}
MODE_LABELS = {"road": "Road", "rail": "Rail", "air": "Air", "ship": "Ship"}
PIN_RE = re.compile(r"^[1-9][0-9]{5}$")
GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
TRANSPORTER_RE = re.compile(r"^[0-9A-Z]{15}$")
VEHICLE_RE = re.compile(r"^([A-Z]{2}[0-9]{1,2}[A-Z]{0,3}[0-9]{4}|[0-9]{2}BH[0-9]{4}[A-Z]{1,2}|TM[0-9A-Z]{6,14})$")
# Units to the GST portal's unit codes (UQC); anything else goes as OTH.
UQC = {"nos": "NOS", "no": "NOS", "number": "NOS", "numbers": "NOS", "pcs": "PCS", "piece": "PCS", "pieces": "PCS", "m": "MTR",
       "mtr": "MTR", "metre": "MTR", "meter": "MTR", "km": "KME", "kg": "KGS", "kgs": "KGS", "g": "GMS", "set": "SET", "sets": "SET",
       "l": "LTR", "ltr": "LTR", "litre": "LTR", "box": "BOX", "roll": "ROL", "bag": "BAG", "drum": "DRM", "pair": "PRS", "sqm": "SQM",
       "m2": "SQM", "sq m": "SQM", "ton": "TON", "tonne": "TON", "mt": "MTS", "can": "CAN", "bottle": "BTL", "pack": "PAC", "bundle": "BDL",
       "coil": "ROL", "length": "MTR", "lot": "OTH"}


def _clean(v: Any, n: int = 200) -> str:
    return " ".join(str(v or "").split())[:n]


def uqc(unit: str) -> str:
    u = unit.strip().lower()
    return UQC.get(u) or UQC.get(u.split(" ")[0], "OTH")


# ---- where things are sent from and to -------------------------------------------------------------------------

def settings(s: Session) -> dict[str, Any]:
    lh = branding.letterhead(s)
    v = tenant_config.get(s, SETTINGS_KEY, {})
    state = state_of_gstin(lh["gstin"]) or lh["state"]
    return {"address": v.get("address") or lh["address"], "place": v.get("place", ""), "pin": v.get("pin", ""),
            "intra_state_limit": v.get("intra_state_limit", "50000"), "legal_name": lh["legal_name"] or lh["name"], "gstin": lh["gstin"],
            "state": state, "reasons": REASONS, "modes": MODE_LABELS}


def save_settings(s: Session, body: dict[str, Any], email: str) -> dict[str, Any]:
    address = "\n".join(line.strip() for line in str(body.get("address") or "").splitlines() if line.strip())[:300]
    if len(address) < 10:
        raise ProcError("Enter the store's full address, as it should appear on challans.")
    place = _clean(body.get("place"), 50)
    if not place:
        raise ProcError("Enter the store's town or city.")
    pin = _clean(body.get("pin"), 6)
    if not PIN_RE.match(pin):
        raise ProcError("Enter the store's 6-digit PIN code.")
    try:
        limit = Decimal(str(body.get("intra_state_limit") or "50000").replace(",", ""))
    except Exception:
        raise ProcError("E-way bill limit within the state: enter an amount.") from None
    if not limit.is_finite() or not Decimal(0) <= limit <= Decimal(10000000):
        raise ProcError("E-way bill limit within the state: enter an amount up to ₹1 crore.")
    tenant_config.put(s, SETTINGS_KEY, {"address": address, "place": place, "pin": pin, "intra_state_limit": f"{limit:f}"}, email)
    return settings(s)


def set_site(s: Session, code: str, body: dict[str, Any]) -> dict[str, Any]:
    p = s.execute(text("SELECT code, site_state FROM projects WHERE code = :c"), {"c": code}).first()
    if not p:
        raise ProcError("Project not found.", 404)
    address = "\n".join(line.strip() for line in str(body.get("site_address") or "").splitlines() if line.strip())[:300]
    pin = _clean(body.get("site_pin"), 6)
    if pin and not PIN_RE.match(pin):
        raise ProcError("Enter the site's 6-digit PIN code.")
    dist = body.get("site_distance_km")
    km = None
    if dist not in (None, ""):
        try:
            km = int(str(dist))
        except ValueError:
            raise ProcError("Distance from the store: enter whole kilometres.") from None
        if not 1 <= km <= 4000:
            raise ProcError("Distance from the store: 1 to 4,000 km.")
    state = _clean(body.get("site_state"), 60) or p.site_state
    if state and state not in CODE_OF:
        raise ProcError("Choose the site's state.")
    s.execute(text("UPDATE projects SET site_address = :a, site_pin = :p, site_distance_km = :d, site_state = :st WHERE code = :c"),
              {"a": address, "p": pin, "d": km, "st": state, "c": code})
    return site(s, code)


def site(s: Session, code: str) -> dict[str, Any]:
    r = s.execute(text("SELECT p.code, p.name, p.city, p.site_address, p.site_pin, p.site_distance_km, COALESCE(p.site_state, pa.state) AS state, "
                       "pa.name AS customer FROM projects p JOIN parties pa ON pa.id = p.party_id WHERE p.code = :c"), {"c": code}).first()
    if not r:
        raise ProcError("Project not found.", 404)
    return {"project": r.code, "name": r.name, "customer": r.customer, "city": r.city, "site_address": r.site_address, "site_pin": r.site_pin,
            "site_distance_km": r.site_distance_km, "site_state": r.state, "states": sorted(CODE_OF)}


def _store_party(s: Session) -> dict[str, Any]:
    st = settings(s)
    if not st["pin"] or not st["place"]:
        raise ProcError("Enter the store's address and PIN code under Challans first: they go on every challan.")
    if not st["gstin"]:
        raise ProcError("Enter the company's GSTIN in Settings first: it goes on every challan.")
    return {"name": st["legal_name"], "gstin": st["gstin"], "address": st["address"], "place": st["place"], "pin": st["pin"],
            "state": st["state"], "state_code": CODE_OF.get(st["state"], st["gstin"][:2]), "label": "Our store"}


def _site_party(s: Session, code: str) -> dict[str, Any]:
    st = settings(s)
    t = site(s, code)
    missing = [w for w, v in (("address", t["site_address"]), ("PIN code", t["site_pin"]), ("state", t["site_state"])) if not v]
    if missing:
        raise ProcError(f"Enter the site's {', '.join(missing)} for {code} first (on the project's site page): it goes on the challan.")
    return {"name": st["legal_name"], "gstin": st["gstin"], "address": f"Project site {t['project']}: {t['name']} for {t['customer']}\n{t['site_address']}",
            "place": t["city"], "pin": t["site_pin"], "state": t["site_state"], "state_code": CODE_OF.get(t["site_state"], ""),
            "label": f"{t['project']} site", "distance_km": t["site_distance_km"]}


# ---- making a challan from a movement ---------------------------------------------------------------------------

def _movement(s: Session, kind: str, ref_id: str) -> dict[str, Any]:
    if kind == "issue":
        r = s.execute(text("SELECT id, number, project_code, issued_on AS on_date, lines FROM material_issues WHERE id = CAST(:i AS uuid)"),
                      {"i": ref_id}).first()
        if not r:
            raise ProcError("Issue not found.", 404)
        return {"id": r.id, "number": r.number, "project": r.project_code, "on": r.on_date, "lines": r.lines,
                "from": _store_party(s), "to": _site_party(s, r.project_code)}
    r = s.execute(text("SELECT id, number, kind, from_project, to_project, moved_on AS on_date, lines FROM site_moves WHERE id = CAST(:i AS uuid)"),
                  {"i": ref_id}).first()
    if not r or r.kind != kind:
        raise ProcError("Movement not found.", 404)
    return {"id": r.id, "number": r.number, "project": r.from_project, "on": r.on_date, "lines": r.lines, "from": _site_party(s, r.from_project),
            "to": _store_party(s) if kind == "return" else _site_party(s, r.to_project)}


def create(s: Session, body: dict[str, Any], email: str) -> dict[str, Any]:
    kind = str(body.get("kind") or "")
    if kind not in ("issue", "return", "transfer"):
        raise ProcError("Choose the movement the challan is for.")
    ref = str(body.get("ref_id") or "")
    try:
        ref = str(uuid.UUID(ref))
    except ValueError:
        raise ProcError("Movement not found.", 404) from None
    have = s.execute(text("SELECT id, number FROM delivery_challans WHERE ref_id = CAST(:r AS uuid)"), {"r": ref}).first()
    if have:
        raise ProcError(f"{have.number} is already the challan for this movement.", 409)
    reason = str(body.get("reason") or "own_use")
    if reason not in REASONS:
        raise ProcError("Choose the reason for the movement.")
    mv = _movement(s, kind, ref)
    items = {r.code: r for r in s.execute(text("SELECT code, hsn, gst_rate FROM items"))}
    lines, missing_hsn = [], []
    for x in mv["lines"]:
        it = items.get(x.get("item_code") or "")
        hsn = (it.hsn if it else "") or ""
        if not hsn:
            missing_hsn.append(x["name"])
        lines.append({"item_code": x.get("item_code"), "name": x["name"], "hsn": hsn, "unit": x["unit"], "uqc": uqc(x["unit"]), "qty": x["qty"],
                      "value": x["value"], "gst_rate": f"{it.gst_rate.normalize():f}" if it else "0", "serials": x.get("serials") or []})
    taxable = sum((Decimal(x["value"]) for x in lines), Decimal(0)).quantize(CENT, ROUND_HALF_UP)
    tax = Decimal(0)  # moving our own goods under our own GSTIN is not a supply: no GST on the challan
    consignment = taxable + tax
    inter = mv["from"]["state_code"] != mv["to"]["state_code"]
    limit = INTER_STATE_LIMIT if inter else Decimal(settings(s)["intra_state_limit"])
    required = consignment > limit or (reason == "job_work" and inter)
    distance = mv["to"].get("distance_km") if kind == "issue" else mv["from"].get("distance_km") if kind == "return" else None
    number = next_number(s, "DC")
    cid: Any = s.execute(text(
        "INSERT INTO delivery_challans (tenant_id, number, kind, ref_id, ref_number, project_code, challan_date, reason, from_party, to_party, lines, "
        "taxable_value, tax_value, consignment_value, inter_state, ewb_required, ewb_limit, distance_km, created_by) VALUES "
        "(current_setting('app.tenant_id')::uuid, :n, :k, CAST(:r AS uuid), :rn, :p, :d, :rs, CAST(:f AS jsonb), CAST(:t AS jsonb), CAST(:l AS jsonb), "
        ":tv, :tx, :cv, :inter, :req, :lim, :km, :e) RETURNING id"),
        {"n": number, "k": kind, "r": ref, "rn": mv["number"], "p": mv["project"], "d": mv["on"], "rs": reason,
         "f": _json(mv["from"]), "t": _json(mv["to"]), "l": _json(lines), "tv": taxable, "tx": tax, "cv": consignment, "inter": inter,
         "req": required, "lim": limit, "km": distance, "e": email}).scalar_one()
    out = detail(s, str(cid))
    if missing_hsn:
        out["warning"] = f"No HSN code on {', '.join(missing_hsn[:3])}. Add it in the item master before the e-way bill."
    return out


def _json(v: Any) -> str:
    import json
    return json.dumps(v, default=str)


# ---- transport details and the e-way bill ----------------------------------------------------------------------

def _row(s: Session, cid: str) -> Any:
    r = s.execute(text("SELECT * FROM delivery_challans WHERE id = CAST(:i AS uuid)"), {"i": cid}).first()
    if not r:
        raise ProcError("Challan not found.", 404)
    return r


def valid_until(generated: dt.datetime, km: int, odc: bool) -> dt.date:
    """One day per 200 km (20 km for over-dimensional cargo); each day runs to midnight, from the day after generation."""
    days = max(1, math.ceil(km / (20 if odc else 200)))
    return generated.date() + dt.timedelta(days=days)


def update(s: Session, cid: str, body: dict[str, Any], email: str) -> dict[str, Any]:
    r = _row(s, cid)
    mode = str(body.get("trans_mode", r.trans_mode))
    if mode not in MODES:
        raise ProcError("Choose how the goods travel.")
    vehicle = re.sub(r"[\s\-]", "", str(body.get("vehicle_no", r.vehicle_no) or "")).upper()[:20]
    if vehicle and mode == "road" and not VEHICLE_RE.match(vehicle):
        raise ProcError(f"{vehicle} does not look like a vehicle number. Enter it as on the number plate, for example MH12AB1234.")
    tid = re.sub(r"\s", "", str(body.get("transporter_id", r.transporter_id) or "")).upper()
    if tid and not TRANSPORTER_RE.match(tid):
        raise ProcError("The transporter ID is the transporter's 15-character GSTIN or TRANSIN.")
    km = body.get("distance_km", r.distance_km)
    if km not in (None, ""):
        try:
            km = int(str(km))
        except ValueError:
            raise ProcError("Distance: enter whole kilometres.") from None
        if not 1 <= km <= 4000:
            raise ProcError("Distance: 1 to 4,000 km.")
    else:
        km = None
    doc_date = r.trans_doc_date
    if "trans_doc_date" in body:
        doc_date = _date(body["trans_doc_date"], "Transport document date") if body.get("trans_doc_date") else None
    odc = bool(body.get("odc", r.odc))
    valid = r.ewb_valid_until
    if r.ewb_no and km and r.ewb_generated_at:
        valid = valid_until(r.ewb_generated_at, km, odc)
    s.execute(text("UPDATE delivery_challans SET trans_mode = :m, vehicle_no = :v, odc = :o, transporter_name = :tn, transporter_id = :ti, "
                   "trans_doc_no = :dn, trans_doc_date = :dd, distance_km = :km, driver = :dr, note = :nt, ewb_valid_until = :vu, "
                   "updated_by = :e, updated_at = now() WHERE id = :i"),
              {"m": mode, "v": vehicle, "o": odc, "tn": _clean(body.get("transporter_name", r.transporter_name), 100), "ti": tid,
               "dn": _clean(body.get("trans_doc_no", r.trans_doc_no), 30), "dd": doc_date, "km": km,
               "dr": _clean(body.get("driver", r.driver), 100), "nt": _clean(body.get("note", r.note), 300), "vu": valid, "e": email, "i": r.id})
    return detail(s, cid)


def record_ewb(s: Session, cid: str, body: dict[str, Any], email: str) -> dict[str, Any]:
    r = _row(s, cid)
    if r.ewb_no:
        raise ProcError(f"E-way bill {r.ewb_no} is already recorded on {r.number}.", 409)
    no = re.sub(r"\s", "", str(body.get("ewb_no") or ""))
    if not re.fullmatch(r"[0-9]{12}", no):
        raise ProcError("The e-way bill number is 12 digits.")
    clash = s.execute(text("SELECT number FROM delivery_challans WHERE ewb_no = :n"), {"n": no}).scalar()
    if clash:
        raise ProcError(f"E-way bill {no} is already recorded on {clash}.", 409)
    if not r.distance_km:
        raise ProcError("Enter the distance first: the e-way bill's validity depends on it.")
    raw = str(body.get("generated_at") or "")
    try:
        gen = dt.datetime.fromisoformat(raw) if raw else dt.datetime.now()
    except ValueError:
        raise ProcError("When it was generated: choose a date and time.") from None
    if gen.date() > _today():
        raise ProcError("When it was generated cannot be in the future.")
    if gen.date() < r.challan_date:
        raise ProcError("The e-way bill cannot be generated before the challan's date.")
    valid = valid_until(gen, r.distance_km, r.odc)
    s.execute(text("UPDATE delivery_challans SET ewb_no = :n, ewb_generated_at = :g, ewb_valid_until = :v, updated_by = :e, updated_at = now() "
                   "WHERE id = :i"), {"n": no, "g": gen, "v": valid, "e": email, "i": r.id})
    return detail(s, cid)


def _issues(r: Any, force: bool = False) -> list[str]:
    """What still stops the e-way bill being prepared."""
    out = []
    if (r.ewb_required or force) and not r.ewb_no:
        if not r.distance_km:
            out.append("distance")
        if r.trans_mode == "road" and not r.vehicle_no and not r.transporter_id:
            out.append("vehicle number or transporter ID")
        if any(not x.get("hsn") for x in r.lines):
            out.append("HSN code on every item")
        if (_today() - r.challan_date).days > 180:
            out.append("a challan dated within 180 days (the portal refuses older documents)")
    return out


def _out(r: Any, names: dict[str, str]) -> dict[str, Any]:
    today = _today()
    status = ("not_needed" if not r.ewb_required and not r.ewb_no else "to_generate" if not r.ewb_no else
              "expired" if r.ewb_valid_until and r.ewb_valid_until < today else "generated")
    return {"id": str(r.id), "number": r.number, "kind": r.kind, "kind_label": {"issue": "Store to site", "return": "Site back to the store",
            "transfer": "Site to site"}[r.kind], "ref_id": str(r.ref_id), "ref_number": r.ref_number, "project": r.project_code,
            "challan_date": r.challan_date.isoformat(), "reason": r.reason, "reason_label": REASONS[r.reason], "from": r.from_party, "to": r.to_party,
            "lines": r.lines, "taxable_value": _money(r.taxable_value), "tax_value": _money(r.tax_value), "consignment_value": _money(r.consignment_value),
            "inter_state": r.inter_state, "ewb_required": r.ewb_required, "ewb_limit": _money(r.ewb_limit), "trans_mode": r.trans_mode,
            "trans_mode_label": MODE_LABELS[r.trans_mode], "vehicle_no": r.vehicle_no, "odc": r.odc, "transporter_name": r.transporter_name,
            "transporter_id": r.transporter_id, "trans_doc_no": r.trans_doc_no,
            "trans_doc_date": r.trans_doc_date.isoformat() if r.trans_doc_date else None, "distance_km": r.distance_km, "driver": r.driver,
            "ewb_no": r.ewb_no, "ewb_generated_at": r.ewb_generated_at.isoformat() if r.ewb_generated_at else None,
            "ewb_valid_until": r.ewb_valid_until.isoformat() if r.ewb_valid_until else None, "ewb_status": status,
            "ewb_status_label": {"not_needed": "No e-way bill needed", "to_generate": "E-way bill needed", "generated": "E-way bill generated",
                                 "expired": "E-way bill validity over"}[status],
            "ready_for_portal": not _issues(r), "missing": _issues(r), "note": r.note,
            "total_qty": _qty(sum((Decimal(x["qty"]) for x in r.lines), Decimal(0))),
            "created_by": names.get(r.created_by, r.created_by), "created_at": r.created_at.isoformat()}


def detail(s: Session, cid: str) -> dict[str, Any]:
    return _out(_row(s, cid), _names(s))


def challans(s: Session, project: str | None = None) -> list[dict[str, Any]]:
    names = _names(s)
    return [_out(r, names) for r in s.execute(text(
        "SELECT * FROM delivery_challans WHERE (CAST(:p AS text) IS NULL OR project_code = :p "
        "OR to_party->>'label' = :p || ' site' OR from_party->>'label' = :p || ' site') ORDER BY challan_date DESC, number DESC"), {"p": project})]


def by_ref(s: Session) -> dict[str, dict[str, str]]:
    return {str(r.ref_id): {"id": str(r.id), "number": r.number} for r in s.execute(text("SELECT id, ref_id, number FROM delivery_challans"))}


# ---- the GST portal's bulk upload file --------------------------------------------------------------------------

def _addr(a: str) -> tuple[str, str]:
    parts = [p.strip() for p in a.replace("\n", ", ").split(",") if p.strip()]
    one, two = "", ""
    for p in parts:
        if len(one) + len(p) + 2 <= 100 and not two:
            one = f"{one}, {p}" if one else p
        else:
            two = f"{two}, {p}" if two else p
    return one[:100], two[:100]


def ewb_file(s: Session, ids: list[str]) -> dict[str, Any]:
    """The JSON the e-way bill portal's bulk generation takes, for challans that need an e-way bill and have none yet."""
    if not ids:
        raise ProcError("Choose at least one challan.")
    bills = []
    for cid in ids:
        r = _row(s, cid)
        if r.ewb_no:
            raise ProcError(f"{r.number} already has e-way bill {r.ewb_no}.")
        missing = _issues(r, force=True)
        if missing:
            raise ProcError(f"{r.number} needs {', '.join(missing)} before the e-way bill.")
        f, t = r.from_party, r.to_party
        if not GSTIN_RE.match(f["gstin"] or ""):
            raise ProcError("The company's GSTIN in Settings is not valid.")
        f1, f2 = _addr(f["address"])
        t1, t2 = _addr(t["address"])
        main_hsn = max(r.lines, key=lambda x: Decimal(x["value"]))["hsn"] if r.lines else ""
        bills.append({
            "userGstin": f["gstin"], "supplyType": "O", "subSupplyType": SUB_SUPPLY[r.reason],
            "subSupplyDesc": "Material moved between our store and project sites" if r.reason == "others" else "",
            "docType": "CHL", "docNo": r.number, "docDate": r.challan_date.strftime("%d/%m/%Y"),
            "fromGstin": f["gstin"], "fromTrdName": f["name"][:100], "fromAddr1": f1, "fromAddr2": f2, "fromPlace": (f["place"] or "")[:50],
            "fromPincode": int(f["pin"]), "fromStateCode": int(f["state_code"]), "actFromStateCode": int(f["state_code"]),
            "toGstin": t["gstin"], "toTrdName": t["name"][:100], "toAddr1": t1, "toAddr2": t2, "toPlace": (t["place"] or "")[:50],
            "toPincode": int(t["pin"]), "toStateCode": int(t["state_code"]), "actToStateCode": int(t["state_code"]),
            "transactionType": 1, "totalValue": float(r.taxable_value), "cgstValue": 0, "sgstValue": 0, "igstValue": 0, "cessValue": 0,
            "cessNonAdvolValue": 0, "otherValue": 0, "totInvValue": float(r.consignment_value),
            "transMode": MODES[r.trans_mode], "transDistance": str(r.distance_km or 0), "transporterId": r.transporter_id,
            "transporterName": r.transporter_name, "transDocNo": r.trans_doc_no,
            "transDocDate": r.trans_doc_date.strftime("%d/%m/%Y") if r.trans_doc_date else "",
            "vehicleNo": r.vehicle_no, "vehicleType": "O" if r.odc else "R", "mainHsnCode": int(main_hsn) if main_hsn.isdigit() else 0,
            "itemList": [{"itemNo": i, "productName": x["name"][:100], "productDesc": x["name"][:100],
                          "hsnCode": int(x["hsn"]) if str(x["hsn"]).isdigit() else 0, "quantity": float(Decimal(x["qty"])), "qtyUnit": x["uqc"],
                          "taxableAmount": float(Decimal(x["value"])), "sgstRate": 0, "cgstRate": 0, "igstRate": 0, "cessRate": 0,
                          "cessNonadvol": 0} for i, x in enumerate(r.lines, 1)],
        })
    return {"version": "1.0.0621", "billLists": bills}


def state_name(code: str) -> str:
    return STATE_CODES.get(code, "")
