"""01 Customer acquisition API: lead capture, qualification, pipeline and segmentation."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..crm import pipeline, segments, setup, sizing
from ..platform.auth import Principal
from ..platform import roles
from ..platform.access import allows
from .deps import require_access, tenant_db
from .records import CONTACT_CHANNELS, log_activity

router = APIRouter(prefix="/api/crm", tags=["crm"], dependencies=[Depends(require_access("acquisition", "view"))])
EDIT = require_access("acquisition", "edit")

INDUSTRIES = (
    "Auto components", "Building materials", "Cold storage", "Dairy", "Education", "Food processing", "Foundry",
    "Healthcare", "Hospitality", "Pharma packaging", "Plastics", "Rubber goods", "Seafood", "Textiles", "Warehousing", "Other",
)
STATES = (
    "Andhra Pradesh", "Gujarat", "Karnataka", "Kerala", "Madhya Pradesh", "Maharashtra", "Rajasthan", "Tamil Nadu",
    "Telangana", "Uttar Pradesh",
)
RESIDENTIAL = "Residential"  # industry recorded for individual customers
PROPERTY_TYPES = {
    "independent_house": "Independent house", "villa": "Villa", "apartment": "Apartment or flat",
    "farmhouse": "Farmhouse", "other": "Other residence",
}
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
NAME_SUFFIXES = re.compile(r"\b(private|pvt|limited|ltd|llp|co|company|inc)\b\.?", re.I)


def _d(v: object) -> str | None:
    return None if v is None else str(Decimal(str(v)).quantize(Decimal("0.01")))


def norm_phone(p: str | None) -> str | None:
    digits = re.sub(r"\D", "", p or "")
    return digits[-10:] if len(digits) >= 10 else None


def norm_name(n: str) -> str:
    return re.sub(r"[^a-z0-9]", "", NAME_SUFFIXES.sub("", n.lower()))


# ---- reference data -------------------------------------------------------------------------

def owner_names(s: Session) -> list[str]:
    """People who can own leads and deals: active users with Edit access to Customer acquisition."""
    overrides: dict[str, dict[str, str]] = {}
    for uid, module, level in s.execute(text("SELECT user_id, module, level FROM user_module_access")):
        overrides.setdefault(str(uid), {})[module] = level
    return [name for uid, name, role in s.execute(text("SELECT id, full_name, role FROM users WHERE active ORDER BY full_name"))
            if allows(roles.effective(roles.get(s, role), overrides.get(str(uid))), "acquisition", "edit")]


def _check_source(s: Session, key: str, current: str | None = None) -> None:
    """New leads need an active source; an edited lead may keep a source that was switched off since."""
    if key == current:
        return
    if not any(x["key"] == key and x["active"] for x in setup.load(s).sources):
        raise HTTPException(422, "Choose a lead source from the list.")


@router.get("/meta")
def meta(s: Session = Depends(tenant_db)) -> dict[str, Any]:
    cfg = setup.load(s)
    return {
        "stages": [{"key": k, "label": pipeline.STAGE_LABELS[k], "probability": cfg.probability[k],
                    "open": k in pipeline.OPEN_STAGES} for k in pipeline.ALL_STAGES],
        "sources": cfg.sources,
        "industries": list(INDUSTRIES),
        "property_types": [{"key": k, "label": v} for k, v in PROPERTY_TYPES.items()],
        "states": list(STATES),
        "lost_reasons": cfg.lost_reasons,
        "size_tiers": [{"key": k, "label": label} for k, label, _lo, _hi in segments.SIZE_TIERS],
        "owners": owner_names(s),
        "contact_channels": [{"key": k, "label": v} for k, v in CONTACT_CHANNELS.items()],
    }


# ---- sizing estimate and duplicate check ----------------------------------------------------------

class EstimateIn(BaseModel):
    monthly_bill_inr: Decimal | None = Field(default=None, ge=0)
    sanctioned_load_kva: Decimal | None = Field(default=None, ge=0)
    roof_area_sqm: Decimal | None = Field(default=None, ge=0)
    tariff_category: Literal["HT", "LT"] | None = None


@router.post("/estimate")
def estimate(body: EstimateIn, _: Principal = Depends(require_access("acquisition", "view"))) -> dict[str, object]:
    return sizing.estimate(body.monthly_bill_inr, body.sanctioned_load_kva, body.roof_area_sqm, body.tariff_category).as_dict()


@router.get("/duplicates")
def duplicates(gstin: str | None = None, phone: str | None = None, email: str | None = None, company: str | None = None,
               customer_type: str = "business", s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    """Existing customers and open leads that look like the same business or person.

    Names are compared only for businesses: two people with the same name are common.
    """
    g = (gstin or "").strip().upper() or None
    ph = norm_phone(phone)
    em = (email or "").strip().lower() or None
    nm = norm_name(company) if company and len(company.strip()) >= 3 and customer_type != "individual" else None
    if not any((g, ph, em, nm)):
        return []
    found: list[dict[str, Any]] = []
    for r in s.execute(text(
        "SELECT id, name, city, gstin, phone, email FROM parties"
    )):
        why = []
        if g and r[3] and r[3].upper() == g:
            why.append("same GSTIN")
        if ph and norm_phone(r[4]) == ph:
            why.append("same phone")
        if em and r[5] and r[5].lower() == em:
            why.append("same email")
        if nm and norm_name(r[1]) == nm:
            why.append("same company name")
        if why:
            found.append({"kind": "customer", "id": str(r[0]), "name": r[1], "city": r[2], "reasons": why})
    for r in s.execute(text(
        "SELECT id, company_name, city, gstin, phone, email, status, owner FROM leads WHERE status IN ('new', 'contacted')"
    )):
        why = []
        if g and r[3] and r[3].upper() == g:
            why.append("same GSTIN")
        if ph and norm_phone(r[4]) == ph:
            why.append("same phone")
        if em and r[5] and r[5].lower() == em:
            why.append("same email")
        if nm and norm_name(r[1]) == nm:
            why.append("same company name")
        if why:
            found.append({"kind": "lead", "id": str(r[0]), "name": r[1], "city": r[2], "reasons": why,
                          "status": r[6], "owner": r[7]})
    return found


# ---- leads ----------------------------------------------------------------------------------------

class LeadIn(BaseModel):
    kind: Literal["solar", "water", "panels"] = "solar"
    capacity_kld: Decimal | None = Field(default=None, gt=0, le=100000)
    panel_count: int | None = Field(default=None, gt=0, le=10000)
    customer_type: Literal["business", "individual"] = "business"
    company_name: str = Field(min_length=2, max_length=200)  # the company, or the person's full name
    property_type: Literal["independent_house", "villa", "apartment", "farmhouse", "other"] | None = None
    contact_name: str | None = Field(default=None, max_length=120)
    designation: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=30)
    email: str | None = Field(default=None, max_length=254)
    gstin: str | None = Field(default=None, max_length=15)
    city: str = Field(min_length=2, max_length=80)
    state: str = Field(min_length=2)
    industry: str | None = None
    source: str = Field(min_length=1, max_length=40)
    tariff_category: Literal["HT", "LT"] | None = None
    monthly_bill_inr: Decimal | None = Field(default=None, ge=0)
    sanctioned_load_kva: Decimal | None = Field(default=None, ge=0)
    roof_area_sqm: Decimal | None = Field(default=None, ge=0)
    owner: str = Field(min_length=2, max_length=120)
    notes: str = Field(default="", max_length=2000)

    @field_validator("company_name", "city", "owner")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @model_validator(mode="after")
    def _by_customer_type(self) -> "LeadIn":
        contact = (self.contact_name or "").strip()
        if self.customer_type == "individual":
            if not self.property_type:
                raise ValueError("Choose the property type for an individual customer.")
            self.industry = RESIDENTIAL
            self.contact_name = contact or self.company_name
        else:
            if self.industry not in INDUSTRIES:
                raise ValueError("Choose an industry from the list.")
            if len(contact) < 2:
                raise ValueError("Enter the contact person at the company.")
            self.contact_name = contact
            self.property_type = None
        if not self.phone and not self.email:
            raise ValueError("Add a phone number or an email address so the lead can be contacted.")
        # The energy profile sizes a solar plant only; other enquiries carry their own size.
        if self.kind != "solar":
            self.tariff_category = self.monthly_bill_inr = self.sanctioned_load_kva = self.roof_area_sqm = None
        if self.kind != "water":
            self.capacity_kld = None
        if self.kind != "panels":
            self.panel_count = None
        return self

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        if not v or not v.strip():
            return None
        if not norm_phone(v):
            raise ValueError("Enter a 10-digit mobile or landline number.")
        return v.strip()

    @field_validator("email")
    @classmethod
    def _email(cls, v: str | None) -> str | None:
        if not v or not v.strip():
            return None
        v = v.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
            raise ValueError("Enter an email address like name@company.com.")
        return v

    @field_validator("gstin")
    @classmethod
    def _gstin(cls, v: str | None) -> str | None:
        if not v or not v.strip():
            return None
        v = v.strip().upper()
        if not GSTIN_RE.fullmatch(v):
            raise ValueError("A GSTIN has 15 characters, for example 27AAACS4821K1Z2.")
        return v


def _lead_json(s: Session, r: Any) -> dict[str, Any]:
    m = r._mapping
    return {
        "id": str(m["id"]), "kind": m["kind"], "kind_label": LEAD_KINDS[m["kind"]], "capacity_kld": _d(m["capacity_kld"]),
        "panel_count": m["panel_count"], "customer_type": m["customer_type"], "property_type": m["property_type"],
        "property_label": PROPERTY_TYPES.get(m["property_type"] or "", None),
        "company_name": m["company_name"], "contact_name": m["contact_name"],
        "designation": m["designation"], "phone": m["phone"], "email": m["email"], "gstin": m["gstin"],
        "city": m["city"], "state": m["state"], "industry": m["industry"], "source": m["source"],
        "source_label": setup.load(s).source_label(m["source"]), "tariff_category": m["tariff_category"],
        "monthly_bill_inr": _d(m["monthly_bill_inr"]), "sanctioned_load_kva": _d(m["sanctioned_load_kva"]),
        "roof_area_sqm": _d(m["roof_area_sqm"]), "estimated_kwp": _d(m["estimated_kwp"]), "notes": m["notes"],
        "owner": m["owner"], "status": m["status"], "disqualify_reason": m["disqualify_reason"],
        "opportunity_id": str(m["opportunity_id"]) if m["opportunity_id"] else None,
        "created_by": m["created_by"], "created_at": m["created_at"].isoformat(),
        "last_contacted_at": m["last_contacted_at"].isoformat() if m["last_contacted_at"] else None,
        "next_follow_up_on": m["next_follow_up_on"].isoformat() if m["next_follow_up_on"] else None,
    }


LEAD_KINDS = {"solar": "Solar", "water": "Water treatment", "panels": "Control panels"}
LEAD_COLS = ("id, kind, capacity_kld, panel_count, customer_type, property_type, company_name, contact_name, designation, phone, email, gstin, city, state, industry, source, "
             "tariff_category, monthly_bill_inr, sanctioned_load_kva, roof_area_sqm, estimated_kwp, notes, owner, "
             "status, disqualify_reason, opportunity_id, created_by, created_at, last_contacted_at, next_follow_up_on")


@router.get("/leads")
def list_leads(status: str | None = Query(default=None), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    sql = f"SELECT {LEAD_COLS} FROM leads"
    params: dict[str, Any] = {}
    if status:
        sql += " WHERE status = ANY(:st)"
        params["st"] = status.split(",")
    sql += " ORDER BY array_position(ARRAY['new','contacted','qualified','disqualified'], status), created_at DESC"
    return [_lead_json(s, r) for r in s.execute(text(sql), params)]


def _get_lead(s: Session, lead_id: UUID, lock: bool = False) -> Any:
    row = s.execute(text(f"SELECT {LEAD_COLS} FROM leads WHERE id = :i" + (" FOR UPDATE" if lock else "")), {"i": lead_id}).first()
    if not row:
        raise HTTPException(404, "Lead not found.")
    return row


@router.post("/leads", status_code=201)
def create_lead(body: LeadIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    _check_source(s, body.source)
    est = sizing.estimate(body.monthly_bill_inr, body.sanctioned_load_kva, body.roof_area_sqm, body.tariff_category)
    new_id: UUID = s.execute(text(
        "INSERT INTO leads (tenant_id, kind, capacity_kld, panel_count, customer_type, property_type, company_name, contact_name, designation, phone, email, gstin, "
        "city, state, industry, source, tariff_category, monthly_bill_inr, sanctioned_load_kva, roof_area_sqm, estimated_kwp, notes, "
        "owner, created_by) VALUES (current_setting('app.tenant_id')::uuid, :kind, :kld, :panels, :ctype, :ptype, :company, :contact, :desig, :phone, "
        ":email, :gstin, :city, :state, :industry, :source, :tariff, :bill, :load, :roof, :kwp, :notes, :owner, :by) RETURNING id"),
        {"kind": body.kind, "kld": body.capacity_kld, "panels": body.panel_count, "ctype": body.customer_type, "ptype": body.property_type, "company": body.company_name, "contact": body.contact_name, "desig": body.designation, "phone": body.phone,
         "email": body.email, "gstin": body.gstin, "city": body.city, "state": body.state, "industry": body.industry,
         "source": body.source, "tariff": body.tariff_category, "bill": body.monthly_bill_inr, "load": body.sanctioned_load_kva,
         "roof": body.roof_area_sqm, "kwp": est.kwp, "notes": body.notes, "owner": body.owner, "by": user.email}).scalar_one()
    return _lead_json(s, _get_lead(s, new_id))


LEAD_FIELD_LABELS = {
    "kind": "Enquiry for", "capacity_kld": "Capacity (KLD)", "panel_count": "Panels",
    "customer_type": "Customer type", "property_type": "Property", "company_name": "Name", "contact_name": "Contact", "designation": "Designation", "phone": "Phone", "email": "Email",
    "gstin": "GSTIN", "city": "City", "state": "State", "industry": "Industry", "source": "Source",
    "tariff_category": "Connection", "monthly_bill_inr": "Monthly bill", "sanctioned_load_kva": "Sanctioned load",
    "roof_area_sqm": "Roof area", "owner": "Owner", "notes": "Notes",
}


def _fmt(v: object) -> str:
    if v is None or v == "":
        return "blank"
    if isinstance(v, Decimal):
        return f"{v.normalize():f}"
    return str(v)


def _changes(old: dict[str, Any], new: dict[str, Any], labels: dict[str, str]) -> list[str]:
    out = []
    for k, label in labels.items():
        a, b = old.get(k), new.get(k)
        if isinstance(a, Decimal) or isinstance(b, Decimal):
            same = (a is None and b is None) or (a is not None and b is not None and Decimal(a) == Decimal(b))
        else:
            same = (a or None) == (b or None)
        if not same:
            out.append(f"{label}: {_fmt(a)} → {_fmt(b)}" if k != "notes" else "Notes updated")
    return out


@router.get("/leads/{lead_id}")
def get_lead(lead_id: UUID, s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _lead_json(s, _get_lead(s, lead_id))


@router.put("/leads/{lead_id}")
def update_lead(lead_id: UUID, body: LeadIn, user: Principal = Depends(EDIT),
                s: Session = Depends(tenant_db)) -> dict[str, Any]:
    lead = _get_lead(s, lead_id, lock=True)
    if lead.status not in ("new", "contacted"):
        raise HTTPException(409, f"This lead is {lead.status}; edit the opportunity or customer instead.")
    _check_source(s, body.source, current=lead.source)
    new = body.model_dump()
    changes = _changes(dict(lead._mapping), new, LEAD_FIELD_LABELS)
    if not changes:
        return _lead_json(s, lead)
    est = sizing.estimate(body.monthly_bill_inr, body.sanctioned_load_kva, body.roof_area_sqm, body.tariff_category)
    s.execute(text(
        "UPDATE leads SET kind = :kind, capacity_kld = :capacity_kld, panel_count = :panel_count, customer_type = :customer_type, property_type = :property_type, company_name = :company_name, contact_name = :contact_name, designation = :designation, phone = :phone, "
        "email = :email, gstin = :gstin, city = :city, state = :state, industry = :industry, source = :source, "
        "tariff_category = :tariff_category, monthly_bill_inr = :monthly_bill_inr, sanctioned_load_kva = :sanctioned_load_kva, "
        "roof_area_sqm = :roof_area_sqm, estimated_kwp = :kwp, owner = :owner, notes = :notes, updated_at = now() WHERE id = :id"),
        {**new, "kwp": est.kwp, "id": lead_id})
    log_activity(s, "lead", lead_id, "change", "; ".join(changes), user)
    return _lead_json(s, _get_lead(s, lead_id))


MIN_CONTACT_NOTES = 10


class ContactIn(BaseModel):
    channel: Literal["call", "visit", "meeting", "whatsapp", "email"]
    notes: str = Field(max_length=4000)
    follow_up_on: date | None = None

    @field_validator("notes")
    @classmethod
    def _notes(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Write what was discussed with the customer.")
        if len(v) < MIN_CONTACT_NOTES:
            raise ValueError(f"Add a little more about what was discussed (at least {MIN_CONTACT_NOTES} characters).")
        return v

    @field_validator("follow_up_on")
    @classmethod
    def _follow_up(cls, v: date | None) -> date | None:
        # The browser enforces "today or later" in the user's own time zone; here we only reject
        # dates that are in the past everywhere (UTC-12), so no time zone is wrongly refused.
        if v is not None and v < (datetime.now(timezone.utc) - timedelta(hours=12)).date():
            raise ValueError("The follow-up date cannot be in the past.")
        return v


@router.post("/leads/{lead_id}/contacted")
def log_contact(lead_id: UUID, body: ContactIn, user: Principal = Depends(EDIT),
                s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """Record a contact with the customer. The first contact moves a new lead to Contacted;
    every contact, first or later, is kept in the lead's history and can never be edited."""
    lead = _get_lead(s, lead_id, lock=True)
    if lead.status not in ("new", "contacted"):
        raise HTTPException(409, f"This lead is {lead.status}; record contacts on the opportunity instead.")
    log_activity(s, "lead", lead_id, "contact", body.notes, user, channel=body.channel, follow_up_on=body.follow_up_on)
    s.execute(text(
        "UPDATE leads SET status = 'contacted', last_contacted_at = now(), next_follow_up_on = :f, updated_at = now() "
        "WHERE id = :i"), {"i": lead_id, "f": body.follow_up_on})
    return _lead_json(s, _get_lead(s, lead_id))


class DisqualifyIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@router.post("/leads/{lead_id}/disqualify")
def disqualify(lead_id: UUID, body: DisqualifyIn, _: Principal = Depends(EDIT),
               s: Session = Depends(tenant_db)) -> dict[str, Any]:
    lead = _get_lead(s, lead_id, lock=True)
    if lead.status not in ("new", "contacted"):
        raise HTTPException(409, f"This lead is already {lead.status}.")
    s.execute(text("UPDATE leads SET status = 'disqualified', disqualify_reason = :r, updated_at = now() WHERE id = :i"),
              {"i": lead_id, "r": body.reason.strip()})
    return _lead_json(s, _get_lead(s, lead_id))


KINDS = {"solar": "Solar", "water": "Water treatment", "panels": "Control panels"}


def _check_capacity(kind: str, kwp: Decimal, kld: Decimal | None, value: Decimal | None) -> None:
    """Solar is sized in kWp, water treatment in KLD; control panels have no single capacity, so their value is needed."""
    if kind == "solar" and kwp <= 0:
        raise HTTPException(422, "Enter the capacity in kWp.")
    if kind == "water" and not kld:
        raise HTTPException(422, "Enter the capacity in KLD (kilolitres a day).")
    if kind != "solar" and not value:
        raise HTTPException(422, "Enter the expected value of the deal.")


class QualifyIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    kind: str = Field(default="solar", pattern="^(solar|water|panels)$")
    capacity_kwp: Decimal = Field(default=Decimal(0), ge=0, le=100000)
    capacity_kld: Decimal | None = Field(default=None, gt=0, le=1000000)
    value_inr: Decimal | None = Field(default=None, gt=0)
    expected_close: date | None = None
    owner: str | None = None
    existing_customer_id: UUID | None = None  # link to a customer the duplicate check found


@router.post("/leads/{lead_id}/qualify")
def qualify(lead_id: UUID, body: QualifyIn, user: Principal = Depends(EDIT),
            s: Session = Depends(tenant_db)) -> dict[str, Any]:
    lead = _get_lead(s, lead_id, lock=True)
    if lead.status not in ("new", "contacted"):
        raise HTTPException(409, f"This lead is already {lead.status}.")
    if body.existing_customer_id:
        party_id: UUID | None = s.execute(text("SELECT id FROM parties WHERE id = :p"), {"p": body.existing_customer_id}).scalar_one_or_none()
        if not party_id:
            raise HTTPException(404, "That customer no longer exists.")
    else:
        party_id = s.execute(text(
            "INSERT INTO parties (tenant_id, name, gstin, city, state, segment, tariff_category, sanctioned_load_kva, "
            "monthly_bill_inr, phone, email, contact_name, customer_type, property_type) VALUES "
            "(current_setting('app.tenant_id')::uuid, :n, :g, :c, :st, :seg, :t, :l, :b, :ph, :em, :cn, :ct, :pt) RETURNING id"),
            {"n": lead.company_name, "g": lead.gstin, "c": lead.city, "st": lead.state, "seg": lead.industry,
             "t": lead.tariff_category, "l": lead.sanctioned_load_kva, "b": lead.monthly_bill_inr, "ph": lead.phone,
             "em": lead.email, "cn": lead.contact_name, "ct": lead.customer_type, "pt": lead.property_type}).scalar_one()
    _check_capacity(body.kind, body.capacity_kwp, body.capacity_kld, body.value_inr)
    value = body.value_inr or (body.capacity_kwp * sizing.INDICATIVE_COST_INR_PER_KWP)
    owner = body.owner or lead.owner
    opp_id: UUID = s.execute(text(
        "INSERT INTO opportunities (tenant_id, party_id, title, stage, capacity_kwp, value_inr, probability, owner, expected_close, "
        "kind, capacity_kld) VALUES (current_setting('app.tenant_id')::uuid, :p, :t, 'lead', :k, :v, :pr, :o, :ec, :kind, :kld) RETURNING id"),
        {"p": party_id, "t": body.title.strip(), "k": body.capacity_kwp if body.kind == "solar" else 0, "v": value,
         "kind": body.kind, "kld": body.capacity_kld if body.kind == "water" else None,
         "pr": setup.load(s).probability["lead"], "o": owner, "ec": body.expected_close}).scalar_one()
    s.execute(text(
        "INSERT INTO opportunity_stage_history (tenant_id, opportunity_id, from_stage, to_stage, note, changed_by) "
        "VALUES (current_setting('app.tenant_id')::uuid, :o, NULL, 'lead', :n, :by)"),
        {"o": opp_id, "n": f"Qualified from lead ({setup.load(s).source_label(lead.source).lower()})", "by": user.email})
    s.execute(text("UPDATE leads SET status = 'qualified', party_id = :p, opportunity_id = :o, updated_at = now() WHERE id = :i"),
              {"i": lead_id, "p": party_id, "o": opp_id})
    return {"lead": _lead_json(s, _get_lead(s, lead_id)), "opportunity_id": str(opp_id)}


# ---- pipeline -------------------------------------------------------------------------------------

OPP_SQL = (
    "SELECT o.id, o.title, pa.id AS party_id, pa.name AS customer, pa.city, pa.segment, o.stage, o.capacity_kwp, o.value_inr, "
    "o.probability, o.owner, o.expected_close, o.stage_changed_at, o.lost_reason, o.created_at, o.kind, o.capacity_kld "
    "FROM opportunities o JOIN parties pa ON pa.id = o.party_id"
)


def _opp_json(r: Any, now: datetime) -> dict[str, Any]:
    m = r._mapping
    value = Decimal(m["value_inr"])
    return {
        "id": str(m["id"]), "title": m["title"], "customer_id": str(m["party_id"]), "customer": m["customer"],
        "city": m["city"], "segment": m["segment"], "stage": m["stage"], "stage_label": pipeline.STAGE_LABELS[m["stage"]],
        "capacity_kwp": _d(m["capacity_kwp"]), "value": _d(value), "probability": m["probability"],
        "weighted_value": _d(pipeline.weighted(value, m["probability"])), "owner": m["owner"],
        "size_tier": segments.size_tier(Decimal(m["capacity_kwp"])) if m["kind"] == "solar" else None,
        "kind": m["kind"], "kind_label": KINDS[m["kind"]], "capacity_kld": _d(m["capacity_kld"]) if m["capacity_kld"] is not None else None,
        "expected_close": m["expected_close"].isoformat() if m["expected_close"] else None,
        "days_in_stage": max((now - m["stage_changed_at"]).days, 0), "lost_reason": m["lost_reason"],
    }


@router.get("/opportunities")
def opportunities(s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    rows = s.execute(text(
        OPP_SQL + " ORDER BY array_position(ARRAY['negotiation','proposal','design','survey','lead','won','lost'], o.stage), "
        "o.value_inr DESC"))
    return [_opp_json(r, now) for r in rows]


@router.get("/opportunities/{opp_id}")
def get_opportunity(opp_id: UUID, s: Session = Depends(tenant_db)) -> dict[str, Any]:
    row = s.execute(text(OPP_SQL + " WHERE o.id = :i"), {"i": opp_id}).first()
    if not row:
        raise HTTPException(404, "Opportunity not found.")
    out = _opp_json(row, datetime.now(timezone.utc))
    lead = s.execute(text(f"SELECT {LEAD_COLS} FROM leads WHERE opportunity_id = :o"), {"o": opp_id}).first()
    out["lead"] = _lead_json(s, lead) if lead else None
    return out


class OppEdit(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    capacity_kwp: Decimal = Field(default=Decimal(0), ge=0, le=100000)
    capacity_kld: Decimal | None = Field(default=None, gt=0, le=1000000)
    value_inr: Decimal = Field(gt=0)
    expected_close: date | None = None
    owner: str = Field(min_length=2, max_length=120)


OPP_FIELD_LABELS = {"title": "Title", "capacity_kwp": "Capacity (kWp)", "capacity_kld": "Capacity (KLD)", "value_inr": "Value (₹)",
                    "expected_close": "Expected close", "owner": "Owner"}


@router.put("/opportunities/{opp_id}")
def update_opportunity(opp_id: UUID, body: OppEdit, user: Principal = Depends(EDIT),
                       s: Session = Depends(tenant_db)) -> dict[str, Any]:
    cur = s.execute(text("SELECT title, capacity_kwp, capacity_kld, value_inr, expected_close, owner, stage, kind FROM opportunities "
                         "WHERE id = :i FOR UPDATE"), {"i": opp_id}).first()
    if not cur:
        raise HTTPException(404, "Opportunity not found.")
    if cur.stage not in pipeline.OPEN_STAGES:
        raise HTTPException(409, f"This opportunity is {pipeline.STAGE_LABELS[cur.stage].lower()} and can no longer be edited.")
    _check_capacity(cur.kind, body.capacity_kwp, body.capacity_kld, body.value_inr)
    new = body.model_dump()
    if cur.kind != "solar":
        new["capacity_kwp"] = Decimal(0)
    if cur.kind != "water":
        new["capacity_kld"] = None
    before = {k: v for k, v in dict(cur._mapping).items() if k not in ("stage", "kind")}
    changes = _changes(before, new, OPP_FIELD_LABELS)
    if changes:
        s.execute(text("UPDATE opportunities SET title = :title, capacity_kwp = :capacity_kwp, capacity_kld = :capacity_kld, "
                       "value_inr = :value_inr, expected_close = :expected_close, owner = :owner WHERE id = :i"), {**new, "i": opp_id})
        log_activity(s, "opportunity", opp_id, "change", "; ".join(changes), user)
    return get_opportunity(opp_id, s)


class StageMoveIn(BaseModel):
    to_stage: str
    note: str = Field(default="", max_length=1000)
    lost_reason: str | None = Field(default=None, max_length=300)


@router.post("/opportunities/{opp_id}/stage")
def move_stage(opp_id: UUID, body: StageMoveIn, user: Principal = Depends(EDIT),
               s: Session = Depends(tenant_db)) -> dict[str, Any]:
    current = s.execute(text("SELECT stage FROM opportunities WHERE id = :i FOR UPDATE"), {"i": opp_id}).scalar_one_or_none()
    if current is None:
        raise HTTPException(404, "Opportunity not found.")
    try:
        pipeline.check_move(current, body.to_stage, body.lost_reason)
    except pipeline.StageError as err:
        raise HTTPException(409, str(err)) from None
    s.execute(text(
        "UPDATE opportunities SET stage = :st, probability = :pr, stage_changed_at = now(), lost_reason = :lr WHERE id = :i"),
        {"i": opp_id, "st": body.to_stage, "pr": setup.load(s).probability[body.to_stage],
         "lr": body.lost_reason.strip() if body.to_stage == "lost" and body.lost_reason else None})
    note = body.note.strip()
    if body.to_stage == "lost" and body.lost_reason:
        note = f"Lost: {body.lost_reason.strip()}" + (f". {note}" if note else "")
    s.execute(text(
        "INSERT INTO opportunity_stage_history (tenant_id, opportunity_id, from_stage, to_stage, note, changed_by) "
        "VALUES (current_setting('app.tenant_id')::uuid, :o, :f, :t, :n, :by)"),
        {"o": opp_id, "f": current, "t": body.to_stage, "n": note, "by": user.email})
    row = s.execute(text(OPP_SQL + " WHERE o.id = :i"), {"i": opp_id}).one()
    return _opp_json(row, datetime.now(timezone.utc))


@router.get("/opportunities/{opp_id}/history")
def history(opp_id: UUID, s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    rows = s.execute(text(
        "SELECT from_stage, to_stage, note, changed_by, changed_at FROM opportunity_stage_history "
        "WHERE opportunity_id = :o ORDER BY changed_at DESC, id"), {"o": opp_id}).all()
    return [{"from_stage": r[0], "from_label": pipeline.STAGE_LABELS.get(r[0] or "", None), "to_stage": r[1],
             "to_label": pipeline.STAGE_LABELS[r[1]], "note": r[2], "changed_by": r[3], "changed_at": r[4].isoformat()}
            for r in rows]


# ---- segmentation ---------------------------------------------------------------------------------

@router.get("/segments")
def segment_view(s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """Customers by industry and size tier, with pipeline and conversion per segment."""
    customers: dict[str, dict[str, Any]] = {}
    for r in s.execute(text(
        "SELECT pa.id, pa.name, pa.city, pa.state, pa.segment, pa.tariff_category, pa.monthly_bill_inr, "
        "pa.sanctioned_load_kva, o.stage, o.capacity_kwp, o.value_inr FROM parties pa "
        "LEFT JOIN opportunities o ON o.party_id = pa.id ORDER BY pa.name")):
        c = customers.setdefault(str(r[0]), {
            "id": str(r[0]), "name": r[1], "city": r[2], "state": r[3], "industry": r[4], "tariff_category": r[5],
            "max_kwp": Decimal(0), "open_value": Decimal(0), "won_value": Decimal(0), "won": 0, "lost": 0, "open": 0,
            "est_kwp": sizing.estimate(r[6], r[7], None, r[5]).kwp,
        })
        if r[8] is None:
            continue
        c["max_kwp"] = max(c["max_kwp"], Decimal(r[9]))
        if r[8] in pipeline.OPEN_STAGES:
            c["open_value"] += Decimal(r[10])
            c["open"] += 1
        elif r[8] == "won":
            c["won_value"] += Decimal(r[10])
            c["won"] += 1
        else:
            c["lost"] += 1

    cells: dict[tuple[str, str], dict[str, Any]] = {}
    out_customers = []
    for c in customers.values():
        basis = c["max_kwp"] or c["est_kwp"]
        tier = segments.size_tier(basis) or "small"
        key = (c["industry"], tier)
        cell = cells.setdefault(key, {"industry": c["industry"], "tier": tier, "customers": 0, "open_value": Decimal(0),
                                      "won_value": Decimal(0), "won": 0, "lost": 0, "open": 0})
        cell["customers"] += 1
        for k in ("open_value", "won_value", "won", "lost", "open"):
            cell[k] += c[k]
        out_customers.append({
            "id": c["id"], "name": c["name"], "city": c["city"], "state": c["state"], "industry": c["industry"],
            "tier": tier, "tariff_category": c["tariff_category"], "size_kwp": _d(basis) if basis else None,
            "open_opportunities": c["open"], "open_value": _d(c["open_value"]), "won_value": _d(c["won_value"]),
        })

    def finish(cell: dict[str, Any]) -> dict[str, Any]:
        closed = cell["won"] + cell["lost"]
        return {**cell, "open_value": _d(cell["open_value"]), "won_value": _d(cell["won_value"]),
                "win_rate_pct": _d(Decimal(cell["won"]) / closed * 100) if closed else None}

    return {
        "tiers": [{"key": k, "label": label} for k, label, _lo, _hi in segments.SIZE_TIERS],
        "cells": [finish(c) for c in sorted(cells.values(), key=lambda c: (c["industry"], c["tier"]))],
        "customers": sorted(out_customers, key=lambda c: (-Decimal(c["open_value"] or 0), c["name"])),
    }
