"""Survey and engineering: site surveys on opportunities, and sales-stage designs with a bill of materials.

Surveys go scheduled -> submitted -> approved; the approver must be someone other than the
person who submitted (maker-checker). Designs are drafts until approved; an approved
revision is locked by the database, and changes start a new revision.
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..crm import pipeline, setup
from ..commercial import visibility as vis
from ..engineering import checklist as cl
from ..engineering import design as eng
from ..engineering import water
from ..platform import roles
from ..platform.access import allows
from ..platform.auth import Principal
from ..platform.numbering import next_number
from .deps import UserContext, require_access, tenant_db, user_context
from .records import log_activity

router = APIRouter(prefix="/api/engineering", tags=["engineering"], dependencies=[Depends(require_access("engineering", "view"))])
EDIT = require_access("engineering", "edit")
VIEW = require_access("engineering", "view")

# The survey form. Kept here so the server checks exactly what the screen asks for.
SURVEY_SECTIONS: list[dict[str, Any]] = [
    {"key": "site", "label": "Site and access", "fields": [
        {"key": "address", "label": "Site address", "type": "text", "required": True, "wide": True},
        {"key": "gps", "label": "GPS location", "type": "gps", "required": False, "hint": "Tap Use my location when on site."},
        {"key": "contact_on_site", "label": "Contact on site", "type": "text", "required": False},
        {"key": "floors", "label": "Building height (floors)", "type": "number", "required": True},
        {"key": "roof_access", "label": "Roof access", "type": "select", "required": True,
         "options": [["staircase", "Staircase"], ["ladder", "Fixed ladder"], ["none", "None: scaffolding needed"]]},
    ]},
    {"key": "roof", "label": "Roof", "fields": [
        {"key": "roof_type", "label": "Roof type", "type": "select", "required": True, "options": [[k, v] for k, v in eng.ROOF_TYPES.items()]},
        {"key": "roof_condition", "label": "Roof condition", "type": "select", "required": True,
         "options": [["good", "Good"], ["repair", "Needs repair first"], ["poor", "Poor: not suitable"]]},
        {"key": "usable_area_m2", "label": "Usable area (m²)", "type": "number", "required": True,
         "hint": "Free of water tanks, skylights and walkways."},
        {"key": "azimuth", "label": "Roof faces (degrees from north)", "type": "number", "required": True,
         "hint": "180 is south, 90 east, 270 west."},
        {"key": "tilt", "label": "Roof or structure tilt (degrees)", "type": "number", "required": True},
        {"key": "shading", "label": "Shading", "type": "select", "required": True,
         "options": [["none", "None"], ["partial", "Partial (trees, parapets, nearby buildings)"], ["heavy", "Heavy"]]},
        {"key": "shading_notes", "label": "Shading notes", "type": "text", "required": False, "wide": True},
    ]},
    {"key": "electrical", "label": "Electrical", "fields": [
        {"key": "connection", "label": "Connection", "type": "select", "required": True, "options": [["LT", "LT"], ["HT", "HT"]]},
        {"key": "sanctioned_load_kva", "label": "Sanctioned load (kVA)", "type": "number", "required": True},
        {"key": "discom", "label": "DISCOM", "type": "text", "required": True},
        {"key": "meter_phase", "label": "Meter", "type": "select", "required": True,
         "options": [["three", "Three phase"], ["single", "Single phase"], ["ht", "HT metering"]]},
        {"key": "distance_to_panel_m", "label": "Cable run to LT panel (m)", "type": "number", "required": True},
        {"key": "dg_set_kva", "label": "DG set (kVA), if any", "type": "number", "required": False},
    ]},
]
FIELDS = {f["key"]: f for s in SURVEY_SECTIONS for f in s["fields"]}
STATUS_LABELS = {"scheduled": "To survey", "submitted": "Waiting for approval", "approved": "Approved"}
DESIGN_STATUS = {"draft": "Draft", "approved": "Approved", "superseded": "Replaced by a newer revision"}


def _people(s: Session) -> list[str]:
    """Users who can carry out surveys: Edit access to Survey & engineering."""
    overrides: dict[str, dict[str, str]] = {}
    for uid, module, level in s.execute(text("SELECT user_id, module, level FROM user_module_access")):
        overrides.setdefault(str(uid), {})[module] = level
    return [name for uid, name, role in s.execute(text("SELECT id, full_name, role FROM users WHERE active ORDER BY full_name"))
            if allows(roles.effective(roles.get(s, role), overrides.get(str(uid))), "engineering", "edit")]


def _items(s: Session) -> dict[str, eng.Item]:
    return {r.code: eng.Item(r.code, r.name, r.category, r.unit, Decimal(r.unit_cost), int(r.watt_peak), Decimal(r.ac_kw), Decimal(r.area_m2))
            for r in s.execute(text("SELECT code, name, category, unit, unit_cost, watt_peak, ac_kw, area_m2 FROM items WHERE active ORDER BY category, code"))}


@router.get("/meta")
def meta(s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return {"sections": SURVEY_SECTIONS, "checklist": cl.active(cl.load(s)),
            "surveyors": _people(s), "roof_types": [{"key": k, "label": v} for k, v in eng.ROOF_TYPES.items()],
            "shading": [{"key": k, "label": k.capitalize()} for k in eng.SHADING_FACTOR],
            "base_yield": str(eng.BASE_YIELD_KWH_PER_KWP)}


@router.get("/items")
def items(ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    full = vis.level(s, ctx.principal) == "full"
    return [{"code": r.code, "name": r.name, "category": r.category, "unit": r.unit, "unit_cost": str(r.unit_cost) if full else None,
             "watt_peak": r.watt_peak, "ac_kw": str(r.ac_kw), "make": r.make}
            for r in s.execute(text("SELECT code, name, category, unit, unit_cost, watt_peak, ac_kw, make FROM items WHERE active "
                                    "ORDER BY array_position(ARRAY['module','inverter','structure','cable','bos','battery','service'], category), code"))]


# ---- surveys -----------------------------------------------------------------------------------

SURVEY_SQL = """
SELECT sv.id, sv.number, sv.opportunity_id, sv.status, sv.scheduled_on, sv.surveyor, sv.data, sv.checklist, sv.notes,
       sv.checklist_spec, sv.checklist_notes,
       sv.submitted_by, sv.submitted_at, sv.approved_by, sv.approved_at, sv.created_by, sv.created_at, sv.updated_at,
       o.title, o.stage, o.capacity_kwp, pa.name AS customer, pa.city,
       (SELECT full_name FROM users u WHERE u.email = sv.submitted_by) AS submitted_name,
       (SELECT full_name FROM users u WHERE u.email = sv.approved_by) AS approved_name,
       (SELECT count(*) FROM record_attachments a WHERE a.entity_type = 'survey' AND a.entity_id = sv.id AND a.deleted_at IS NULL
          AND a.category IN ('site_photo', 'site_video')) AS photos
FROM site_surveys sv JOIN opportunities o ON o.id = sv.opportunity_id JOIN parties pa ON pa.id = o.party_id
"""


def _spec(r: Any) -> list[dict[str, Any]]:
    """The checklist this survey was scheduled with (older surveys: the original default)."""
    return list(r.checklist_spec) if r.checklist_spec else cl.active(cl.DEFAULT)


def _survey_json(r: Any) -> dict[str, Any]:
    data = r.data or {}
    filled = sum(1 for k, f in FIELDS.items() if f["required"] and str(data.get(k, "")).strip())
    required = sum(1 for f in FIELDS.values() if f["required"])
    spec = _spec(r)
    answered = sum(1 for p in spec if (r.checklist or {}).get(p["key"]) in cl.ANSWERS)
    return {
        "id": str(r.id), "number": r.number, "opportunity_id": str(r.opportunity_id), "opportunity": r.title,
        "customer": r.customer, "city": r.city, "stage": r.stage, "target_kwp": str(r.capacity_kwp),
        "status": r.status, "status_label": STATUS_LABELS[r.status], "scheduled_on": r.scheduled_on.isoformat(),
        "surveyor": r.surveyor, "data": data, "checklist": r.checklist or {}, "notes": r.notes, "photos": int(r.photos),
        "checklist_spec": spec, "checklist_notes": r.checklist_notes or {},
        "progress": {"filled": filled, "required": required, "checklist": answered, "checklist_total": len(spec)},
        "submitted_by": r.submitted_by, "submitted_at": r.submitted_at.isoformat() if r.submitted_at else None,
        "approved_by": r.approved_by, "approved_at": r.approved_at.isoformat() if r.approved_at else None,
        "submitted_name": r.submitted_name or r.submitted_by, "approved_name": r.approved_name or r.approved_by,
        "created_by": r.created_by, "updated_at": r.updated_at.isoformat(),
    }


def _get_survey(s: Session, survey_id: UUID) -> Any:
    r = s.execute(text(SURVEY_SQL + " WHERE sv.id = :i"), {"i": survey_id}).first()
    if not r:
        raise HTTPException(404, "Site survey not found.")
    return r


@router.get("/surveys")
def list_surveys(s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    rows = s.execute(text(SURVEY_SQL + " ORDER BY array_position(ARRAY['scheduled','submitted','approved'], sv.status), sv.scheduled_on"))
    return [_survey_json(r) for r in rows]


class SurveyIn(BaseModel):
    opportunity_id: UUID
    scheduled_on: dt.date
    surveyor: str = Field(min_length=2, max_length=120)


def _move_stage(s: Session, opp_id: Any, to: str, note: str, user: Principal) -> None:
    current: str = s.execute(text("SELECT stage FROM opportunities WHERE id = :i"), {"i": opp_id}).scalar_one()
    if current == to or current in pipeline.CLOSED_STAGES:
        return
    s.execute(text("UPDATE opportunities SET stage = :st, probability = :pr, stage_changed_at = now() WHERE id = :i"),
              {"i": opp_id, "st": to, "pr": setup.load(s).probability[to]})
    s.execute(text("INSERT INTO opportunity_stage_history (tenant_id, opportunity_id, from_stage, to_stage, note, changed_by) "
                   "VALUES (current_setting('app.tenant_id')::uuid, :o, :f, :t, :n, :by)"),
              {"o": opp_id, "f": current, "t": to, "n": note, "by": user.email})


@router.get("/survey-candidates")
def survey_candidates(s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    """Open opportunities with no survey in progress, for the Schedule survey dialog."""
    rows = s.execute(text(
        "SELECT o.id, o.title, o.stage, o.capacity_kwp, pa.name, pa.city FROM opportunities o JOIN parties pa ON pa.id = o.party_id "
        "WHERE o.stage NOT IN ('won', 'lost') AND NOT EXISTS (SELECT 1 FROM site_surveys sv WHERE sv.opportunity_id = o.id) "
        "ORDER BY array_position(ARRAY['lead','survey','design','proposal','negotiation'], o.stage), pa.name"))
    return [{"id": str(r.id), "title": r.title, "stage": r.stage, "capacity_kwp": str(r.capacity_kwp), "customer": r.name, "city": r.city}
            for r in rows]


@router.post("/surveys", status_code=201)
def schedule_survey(body: SurveyIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    opp = s.execute(text("SELECT id, stage, title FROM opportunities WHERE id = :i"), {"i": body.opportunity_id}).first()
    if not opp:
        raise HTTPException(422, "Choose an opportunity from the list.")
    if opp.stage in pipeline.CLOSED_STAGES:
        raise HTTPException(409, "This opportunity is closed; surveys are for open opportunities.")
    if body.surveyor not in _people(s):
        raise HTTPException(422, "Choose a surveyor from the list.")
    if s.execute(text("SELECT 1 FROM site_surveys WHERE opportunity_id = :o AND status <> 'approved'"), {"o": opp.id}).first():
        raise HTTPException(409, "This opportunity already has a survey in progress.")
    number = next_number(s, "SVY")
    sid: Any = s.execute(text(
        "INSERT INTO site_surveys (tenant_id, number, opportunity_id, scheduled_on, surveyor, checklist_spec, created_by) "
        "VALUES (current_setting('app.tenant_id')::uuid, :n, :o, :d, :sv, CAST(:spec AS jsonb), :by) RETURNING id"),
        {"n": number, "o": opp.id, "d": body.scheduled_on, "sv": body.surveyor, "spec": _json(cl.active(cl.load(s))),
         "by": user.email}).scalar_one()
    if opp.stage == "lead":
        _move_stage(s, opp.id, "survey", f"Site survey {number} scheduled", user)
    log_activity(s, "opportunity", opp.id, "change", f"Site survey {number} scheduled for {body.scheduled_on:%d %b %Y} with {body.surveyor}", user)
    return _survey_json(_get_survey(s, sid))


@router.get("/surveys/{survey_id}")
def get_survey(survey_id: UUID, ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _survey_out(s, survey_id, ctx.principal)


def _survey_out(s: Session, survey_id: Any, user: Principal) -> dict[str, Any]:
    out = _survey_json(_get_survey(s, survey_id))
    lvl = vis.level(s, user)
    out["designs"] = [vis.mask_design(_design_summary(r), lvl)
                      for r in s.execute(text(DESIGN_SQL + " WHERE d.survey_id = :i ORDER BY d.revision DESC"), {"i": survey_id})]
    return out


class SurveyData(BaseModel):
    data: dict[str, Any] = {}
    checklist: dict[str, bool | str | None] = {}
    checklist_notes: dict[str, str] = {}
    notes: str = Field(default="", max_length=4000)
    surveyor: str | None = None
    scheduled_on: dt.date | None = None


def _clean(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in data.items():
        f = FIELDS.get(k)
        if f is None or v is None or (isinstance(v, str) and not v.strip()):
            continue
        if f["type"] == "number":
            try:
                n = Decimal(str(v).replace(",", ""))
            except InvalidOperation:
                raise HTTPException(422, f"{f['label']}: enter a number.") from None
            if n < 0:
                raise HTTPException(422, f"{f['label']} cannot be negative.")
            out[k] = str(n)
        elif f["type"] == "select":
            if v not in [o[0] for o in f["options"]]:
                raise HTTPException(422, f"{f['label']}: choose from the list.")
            out[k] = v
        else:
            out[k] = str(v).strip()[:300]
    return out


@router.put("/surveys/{survey_id}")
def save_survey(survey_id: UUID, body: SurveyData, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    r = _get_survey(s, survey_id)
    if r.status == "approved":
        raise HTTPException(409, "This survey is approved and can no longer be changed.")
    data = _clean(body.data)
    if "azimuth" in data and not 0 <= Decimal(data["azimuth"]) < 360:
        raise HTTPException(422, "Roof faces: enter degrees from 0 to 359.")
    spec = {p["key"]: p for p in _spec(r)}
    checklist = {k: v for k, v in body.checklist.items() if k in spec and v in cl.ANSWERS and (v != "na" or spec[k]["allow_na"])}
    cnotes = {k: " ".join(str(v).split())[:500] for k, v in body.checklist_notes.items() if k in spec and str(v).strip()}
    if body.surveyor and body.surveyor not in _people(s):
        raise HTTPException(422, "Choose a surveyor from the list.")
    s.execute(text("UPDATE site_surveys SET data = CAST(:d AS jsonb), checklist = CAST(:c AS jsonb), checklist_notes = CAST(:cn AS jsonb), "
                   "notes = :n, surveyor = COALESCE(:sv, surveyor), scheduled_on = COALESCE(:on, scheduled_on), updated_at = now() WHERE id = :i"),
              {"i": survey_id, "d": _json(data), "c": _json(checklist), "cn": _json(cnotes), "n": body.notes.strip(), "sv": body.surveyor,
               "on": body.scheduled_on})
    return _survey_out(s, survey_id, user)


def _json(v: Any) -> str:
    import json
    return json.dumps(v)


def missing_for_submit(r: Any) -> list[str]:
    data, checklist = r.data or {}, r.checklist or {}
    missing = [f["label"] for f in FIELDS.values() if f["required"] and not str(data.get(f["key"], "")).strip()]
    missing += cl.missing(_spec(r), checklist, r.checklist_notes or {})
    if int(r.photos) < 1:
        missing.append("At least one site photo")
    return missing


@router.post("/surveys/{survey_id}/submit")
def submit_survey(survey_id: UUID, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    r = _get_survey(s, survey_id)
    if r.status != "scheduled":
        raise HTTPException(409, f"This survey is already {STATUS_LABELS[r.status].lower()}.")
    missing = missing_for_submit(r)
    if missing:
        raise HTTPException(422, {"code": "survey_incomplete", "message": "Complete the survey before submitting.", "missing": missing})
    s.execute(text("UPDATE site_surveys SET status = 'submitted', submitted_by = :u, submitted_at = now(), updated_at = now() WHERE id = :i"),
              {"i": survey_id, "u": user.email})
    log_activity(s, "survey", survey_id, "change", "Submitted for approval", user)
    return _survey_out(s, survey_id, user)


@router.post("/surveys/{survey_id}/approve")
def approve_survey(survey_id: UUID, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    r = _get_survey(s, survey_id)
    if r.status != "submitted":
        raise HTTPException(409, "Only a submitted survey can be approved.")
    if r.submitted_by == user.email:
        raise HTTPException(409, "Someone other than the person who submitted the survey must approve it.")
    s.execute(text("UPDATE site_surveys SET status = 'approved', approved_by = :u, approved_at = now(), updated_at = now() WHERE id = :i"),
              {"i": survey_id, "u": user.email})
    log_activity(s, "survey", survey_id, "change", "Survey approved", user)
    _move_stage(s, r.opportunity_id, "design", f"Site survey {r.number} approved", user)
    log_activity(s, "opportunity", r.opportunity_id, "change", f"Site survey {r.number} approved; ready for design", user)
    return _survey_out(s, survey_id, user)


@router.post("/surveys/{survey_id}/return")
def return_survey(survey_id: UUID, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """Send a submitted survey back to the surveyor for corrections."""
    r = _get_survey(s, survey_id)
    if r.status != "submitted":
        raise HTTPException(409, "Only a submitted survey can be sent back.")
    s.execute(text("UPDATE site_surveys SET status = 'scheduled', submitted_by = NULL, submitted_at = NULL, updated_at = now() WHERE id = :i"),
              {"i": survey_id})
    log_activity(s, "survey", survey_id, "change", "Sent back to the surveyor for corrections", user)
    return _survey_out(s, survey_id, user)


# ---- designs -----------------------------------------------------------------------------------

DESIGN_SQL = """
SELECT d.id, d.number, d.revision, d.opportunity_id, d.survey_id, d.status, d.inputs, d.results, d.bom, d.notes,
       d.created_by, d.created_at, d.updated_at, d.approved_by, d.approved_at, d.kind,
       o.title, o.stage, o.capacity_kwp, o.capacity_kld, pa.name AS customer, sv.number AS survey_number, sv.status AS survey_status,
       (SELECT full_name FROM users u WHERE u.email = d.approved_by) AS approved_name
FROM designs d JOIN opportunities o ON o.id = d.opportunity_id JOIN parties pa ON pa.id = o.party_id
LEFT JOIN site_surveys sv ON sv.id = d.survey_id
"""


def _design_summary(r: Any) -> dict[str, Any]:
    res = r.results
    return {"id": str(r.id), "number": r.number, "revision": r.revision, "status": r.status, "status_label": DESIGN_STATUS[r.status],
            "opportunity_id": str(r.opportunity_id), "opportunity": r.title, "customer": r.customer,
            "dc_kwp": res["dc_kwp"], "ac_kw": res["ac_kw"], "annual_kwh": res["annual_kwh"], "bom_total": res["bom_total"],
            "cost_per_wp": res["cost_per_wp"], "ok": res["ok"], "updated_at": r.updated_at.isoformat(),
            "approved_by": r.approved_name or r.approved_by, "kind": r.kind, "capacity": res.get("capacity"),
            "process_label": res.get("process_label"), "template": (res.get("template") or {}).get("name"),
            "cost_per_unit": res.get("cost_per_unit")}


def _design_json(s: Session, r: Any) -> dict[str, Any]:
    out = _design_summary(r)
    out.update({"inputs": r.inputs, "results": r.results, "bom": r.bom, "notes": r.notes, "survey_id": str(r.survey_id) if r.survey_id else None,
                "survey_number": r.survey_number, "survey_status": r.survey_status, "target_kwp": str(r.capacity_kwp),
                "target_kld": str(r.capacity_kld) if r.capacity_kld is not None else None,
                "created_by": r.created_by, "approved_at": r.approved_at.isoformat() if r.approved_at else None,
                "revisions": [{"id": str(x[0]), "revision": x[1], "status": x[2], "status_label": DESIGN_STATUS[x[2]], "dc_kwp": x[3]["dc_kwp"],
                               "capacity": x[3].get("capacity")}
                              for x in s.execute(text("SELECT id, revision, status, results FROM designs WHERE number = :n ORDER BY revision DESC"),
                                                 {"n": r.number})]})
    return out


def _get_design(s: Session, design_id: UUID) -> Any:
    r = s.execute(text(DESIGN_SQL + " WHERE d.id = :i"), {"i": design_id}).first()
    if not r:
        raise HTTPException(404, "Design not found.")
    return r


def _inputs_from(raw: dict[str, Any]) -> eng.DesignInput:
    try:
        return eng.DesignInput(
            module_code=str(raw["module_code"]), module_count=int(raw["module_count"]), inverter_code=str(raw["inverter_code"]),
            inverter_count=int(raw["inverter_count"]), modules_per_string=int(raw["modules_per_string"]), strings=int(raw["strings"]),
            tilt=int(raw.get("tilt", 15)), azimuth=int(raw.get("azimuth", 180)), roof_type=str(raw.get("roof_type", "rcc_flat")),
            shading=str(raw.get("shading", "none")),
            usable_area_m2=Decimal(str(raw["usable_area_m2"])) if raw.get("usable_area_m2") not in (None, "") else None,
            ac_cable_m=int(Decimal(str(raw.get("ac_cable_m", 40)))))
    except (KeyError, ValueError, TypeError, InvalidOperation):
        raise HTTPException(422, "Fill in modules, inverters and strings with whole numbers.") from None


def _inputs_dict(i: eng.DesignInput) -> dict[str, Any]:
    return {"module_code": i.module_code, "module_count": i.module_count, "inverter_code": i.inverter_code,
            "inverter_count": i.inverter_count, "modules_per_string": i.modules_per_string, "strings": i.strings,
            "tilt": i.tilt, "azimuth": i.azimuth, "roof_type": i.roof_type, "shading": i.shading,
            "usable_area_m2": str(i.usable_area_m2) if i.usable_area_m2 is not None else None, "ac_cable_m": i.ac_cable_m}


def _template(s: Session, tid: str, kind: str | None = None) -> water.Template:
    r = s.execute(text("SELECT * FROM bom_templates WHERE id::text = :i"), {"i": str(tid)}).first()
    if not r or (kind and r.kind != kind):
        raise HTTPException(422, "Choose a bill of materials template from the list.")
    return water.template_from_row(r)


def evaluate_kind(s: Session, kind: str, raw: dict[str, Any], overrides: dict[str, Any],
                  edits: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Inputs (cleaned), results and bill of materials for a design of any kind."""
    if kind == "solar":
        inp = _inputs_from(raw)
        results, bom = _evaluate(s, inp, overrides, edits)
        return _inputs_dict(inp), results, bom
    try:
        w = water.input_from(raw)
        t = _template(s, w.template_id, kind)
        res = water.compute(w, t, _items(s))
    except eng.DesignError as err:
        raise HTTPException(422, str(err)) from None
    lines, overrides, e = _apply_edits(res.bom, _items(s), overrides, edits)
    res.bom = lines
    out = water.result_json(res)
    out["overrides"] = {k: str(v) for k, v in overrides.items()}
    out["bom_edits"] = _edits_json(e)
    return water.input_dict(w), out, eng.bom_json(lines)


def _edits_json(e: dict[str, Any]) -> dict[str, Any]:
    return {"source": e["source"], "file": e["file"], "removed": e["removed"],
            "added": [{"code": a["code"], "qty": f"{a['qty'].normalize():f}", "note": a["note"]} for a in e["added"]]}


def _apply_edits(bom: list[eng.BomLine], items_: dict[str, eng.Item], overrides: dict[str, Any],
                 edits: dict[str, Any] | None) -> tuple[list[eng.BomLine], dict[str, Any], dict[str, Any]]:
    """The engineer's changes on top of the suggested lines: quantities, removals with a reason, added items, or an
    imported list in place of the suggestion."""
    e = clean_edits(edits)
    if e["source"] == "import":
        bom, overrides = [], {}
    for code, why in e["removed"].items():
        if not any(b.code == code for b in bom):
            continue
        if len(why) < 3:
            name = next(b.name for b in bom if b.code == code)
            raise HTTPException(422, f"{name}: say why it is removed from the bill of materials.")
    bom = [b for b in bom if b.code not in e["removed"]]
    for line in bom:
        if line.code in overrides:
            try:
                q = Decimal(str(overrides[line.code]))
            except InvalidOperation:
                raise HTTPException(422, f"{line.name}: enter a quantity.") from None
            if q < 0:
                raise HTTPException(422, f"{line.name}: quantity cannot be negative.")
            if q != line.qty:
                line.qty, line.basis = q, f"Changed by the engineer (suggested {line.qty})"
    bom = [b for b in bom if b.qty > 0]
    on_bom = {b.code for b in bom}
    for a in e["added"]:
        it = items_.get(a["code"])
        if it is None:
            raise HTTPException(422, f"{a['code']}: not an active item in the item master.")
        if a["code"] in on_bom:
            raise HTTPException(422, f"{it.name} is already on the bill of materials: change its quantity there.")
        on_bom.add(a["code"])
        basis = (f"Imported from {e['file']}" if e["source"] == "import" and e["file"] else "Added by the engineer") + \
            (f": {a['note']}" if a["note"] else "")
        bom.append(eng.BomLine(it.code, it.name, it.category, it.unit, a["qty"], it.unit_cost, basis))
    return bom, overrides, e


def _evaluate(s: Session, inp: eng.DesignInput, overrides: dict[str, Any],
              edits: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The design's results and bill of materials. The rules suggest the lines; the engineer can change any quantity,
    remove a line (with a reason), add any item from the item master, or replace the whole list with one imported from Excel."""
    e = clean_edits(edits)
    items_ = _items(s)
    try:
        res = eng.compute(inp, items_)
    except eng.DesignError as err:
        raise HTTPException(422, str(err)) from None
    if e["source"] == "import":
        res.bom, overrides = [], {}
    for code, why in e["removed"].items():
        if not any(b.code == code for b in res.bom):
            continue
        if len(why) < 3:
            name = next(b.name for b in res.bom if b.code == code)
            raise HTTPException(422, f"{name}: say why it is removed from the bill of materials.")
    res.bom = [b for b in res.bom if b.code not in e["removed"]]
    for line in res.bom:
        if line.code in overrides:
            try:
                q = Decimal(str(overrides[line.code]))
            except InvalidOperation:
                raise HTTPException(422, f"{line.name}: enter a quantity.") from None
            if q < 0:
                raise HTTPException(422, f"{line.name}: quantity cannot be negative.")
            if q != line.qty:
                line.qty, line.basis = q, f"Changed by the engineer (suggested {line.qty})"
    res.bom = [b for b in res.bom if b.qty > 0]
    on_bom = {b.code for b in res.bom}
    for a in e["added"]:
        it = items_.get(a["code"])
        if it is None:
            raise HTTPException(422, f"{a['code']}: not an active item in the item master.")
        if a["code"] in on_bom:
            raise HTTPException(422, f"{it.name} is already on the bill of materials: change its quantity there.")
        on_bom.add(a["code"])
        basis = (f"Imported from {e['file']}" if e["source"] == "import" and e["file"] else "Added by the engineer") + \
            (f": {a['note']}" if a["note"] else "")
        res.bom.append(eng.BomLine(it.code, it.name, it.category, it.unit, a["qty"], it.unit_cost, basis))
    order = ["module", "inverter", "structure", "cable", "bos", "battery"]
    res.bom.sort(key=lambda b: (order.index(b.category) if b.category in order else (98 if b.category == "service" else 50), b.category))
    # The list should carry what the design is built from.
    for cat, want, what in (("module", inp.module_count, "modules"), ("inverter", inp.inverter_count, "inverters")):
        have = sum((b.qty for b in res.bom if b.category == cat), Decimal(0))
        if have != Decimal(want):
            res.checks.append(eng.Check(f"bom-{cat}", "warn", f"The bill of materials has {have.normalize():f} {what}; the design has {want}."))
    out = eng.result_json(res)
    out["overrides"] = {k: str(v) for k, v in overrides.items()}
    out["bom_edits"] = {"source": e["source"], "file": e["file"], "removed": e["removed"],
                        "added": [{"code": a["code"], "qty": f"{a['qty'].normalize():f}", "note": a["note"]} for a in e["added"]]}
    return out, eng.bom_json(res.bom)


def clean_edits(raw: dict[str, Any] | None) -> dict[str, Any]:
    raw = raw or {}
    source = raw.get("source") if raw.get("source") in ("rules", "import") else "rules"
    removed = {str(k).strip().upper(): " ".join(str(v or "").split())[:200] for k, v in (raw.get("removed") or {}).items()}
    added, seen = [], set()
    for x in raw.get("added") or []:
        code = re.sub(r"\s", "", str(x.get("code") or "")).upper()
        if not code:
            continue
        if code in seen:
            raise HTTPException(422, f"{code} is listed twice. Use one line.")
        seen.add(code)
        try:
            q = Decimal(str(x.get("qty")))
        except InvalidOperation:
            raise HTTPException(422, f"{code}: enter a quantity.") from None
        if not q.is_finite() or q <= 0:
            raise HTTPException(422, f"{code}: the quantity must be more than zero.")
        added.append({"code": code, "qty": q, "note": " ".join(str(x.get("note") or "").split())[:200]})
    return {"source": source, "removed": removed, "added": added, "file": str(raw.get("file") or "")[:120] or None}


def _survey_inputs(r: Any) -> dict[str, Any]:
    d = r.data or {}
    return {"roof_type": d.get("roof_type", "rcc_flat"), "usable_area_m2": Decimal(d["usable_area_m2"]) if d.get("usable_area_m2") else None,
            "azimuth": int(Decimal(d.get("azimuth", "180"))), "tilt": int(Decimal(d.get("tilt", "15"))),
            "shading": d.get("shading", "none"), "ac_cable_m": int(Decimal(d.get("distance_to_panel_m", "40")))}


class DesignStart(BaseModel):
    survey_id: UUID


@router.post("/designs", status_code=201)
def start_design(body: DesignStart, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    sv = _get_survey(s, body.survey_id)
    if sv.status != "approved":
        raise HTTPException(409, "Approve the site survey before starting the design, so it is based on checked site data.")
    if s.execute(text("SELECT 1 FROM designs WHERE opportunity_id = :o"), {"o": sv.opportunity_id}).first():
        raise HTTPException(409, "This opportunity already has a design. Open it, or start a new revision from it.")
    try:
        inp = eng.suggest(Decimal(sv.capacity_kwp), _items(s), **_survey_inputs(sv))
    except eng.DesignError as err:
        raise HTTPException(422, str(err)) from None
    results, bom = _evaluate(s, inp, {})
    number = next_number(s, "DSN")
    did: Any = s.execute(text(
        "INSERT INTO designs (tenant_id, number, revision, opportunity_id, survey_id, inputs, results, bom, created_by) "
        "VALUES (current_setting('app.tenant_id')::uuid, :n, 1, :o, :sv, CAST(:i AS jsonb), CAST(:r AS jsonb), CAST(:b AS jsonb), :by) RETURNING id"),
        {"n": number, "o": sv.opportunity_id, "sv": sv.id, "i": _json(_inputs_dict(inp)), "r": _json(results), "b": _json(bom), "by": user.email}).scalar_one()
    log_activity(s, "opportunity", sv.opportunity_id, "change", f"Design {number} started from survey {sv.number}", user)
    return vis.mask_design(_design_json(s, _get_design(s, did)), vis.level(s, user))


@router.get("/designs")
def list_designs(ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    lvl = vis.level(s, ctx.principal)
    return [vis.mask_design(_design_summary(r), lvl) for r in s.execute(text(
        DESIGN_SQL + " WHERE d.status <> 'superseded' ORDER BY array_position(ARRAY['draft','approved'], d.status), d.updated_at DESC"))]


@router.get("/designs/{design_id}")
def get_design(design_id: UUID, ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return vis.mask_design(_design_json(s, _get_design(s, design_id)), vis.level(s, ctx.principal))


class DesignIn(BaseModel):
    kind: str = Field(default="solar", pattern="^(solar|water|panels)$")
    inputs: dict[str, Any]
    bom_overrides: dict[str, Any] = {}
    bom_edits: dict[str, Any] | None = None
    notes: str = Field(default="", max_length=4000)


@router.post("/designs/preview")
def preview(body: DesignIn, ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """Results for inputs being edited, without saving: the screen calls this as the engineer types."""
    _, results, bom = evaluate_kind(s, body.kind, body.inputs, body.bom_overrides, body.bom_edits)
    return vis.mask_design({"results": results, "bom": bom}, vis.level(s, ctx.principal))


@router.put("/designs/{design_id}")
def save_design(design_id: UUID, body: DesignIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    r = _get_design(s, design_id)
    if r.status != "draft":
        raise HTTPException(409, "This revision is approved and locked. Start a new revision to change it.")
    edits = body.bom_edits if body.bom_edits is not None else r.results.get("bom_edits")
    inputs, results, bom = evaluate_kind(s, r.kind, body.inputs, body.bom_overrides, edits)
    s.execute(text("UPDATE designs SET inputs = CAST(:i AS jsonb), results = CAST(:r AS jsonb), bom = CAST(:b AS jsonb), notes = :n, "
                   "updated_at = now() WHERE id = :id"),
              {"id": design_id, "i": _json(inputs), "r": _json(results), "b": _json(bom), "n": body.notes.strip()})
    return vis.mask_design(_design_json(s, _get_design(s, design_id)), vis.level(s, user))


BOM_COLUMNS = [("code", "Item code"), ("name", "Name"), ("unit", "Unit"), ("qty", "Quantity"), ("note", "Note")]


def _xlsx(rows: list[list[Any]], name: str, sheet: str) -> Response:
    import io

    from openpyxl import Workbook  # type: ignore[import-untyped]
    from openpyxl.styles import Font  # type: ignore[import-untyped]
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    for r in rows:
        ws.append(r)
    for c in ws[1]:
        c.font = Font(bold=True)
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = max(12, min(48, max(len(str(c.value or "")) for c in col) + 2))
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/bom-template")
def bom_template(_: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> Response:
    """A bill of materials to fill in: Item code and Quantity are read; Name and Unit are there to help, Note is kept."""
    sample = list(_items(s).values())[:2]
    rows: list[list[Any]] = [[label for _, label in BOM_COLUMNS]]
    rows += [[i.code, i.name, i.unit, 1, "Example row: replace or delete"] for i in sample]
    return _xlsx(rows, "Bill of materials template.xlsx", "Bill of materials")


@router.get("/designs/{design_id}/bom-export")
def bom_export(design_id: UUID, _: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> Response:
    """This revision's bill of materials, in the same layout the import reads, to edit in Excel and bring back."""
    r = _get_design(s, design_id)
    rows: list[list[Any]] = [[label for _, label in BOM_COLUMNS]]
    rows += [[b["code"], b["name"], b["unit"], float(Decimal(b["qty"])), b.get("basis", "")] for b in r.bom]
    return _xlsx(rows, f"{r.number} revision {r.revision} bill of materials.xlsx", "Bill of materials")


@router.post("/designs/{design_id}/bom-import")
async def bom_import(design_id: UUID, file: UploadFile, apply: bool = Form(False), mode: str = Form("replace"),
                     user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """Check an Excel or CSV bill of materials against the item master; with apply, put it on the draft.
    Replace takes the place of the suggested lines; Add puts the rows next to them. Nothing is saved if any row has a problem."""
    from ..supply.items import read_table
    from ..supply.procurement import ProcError
    r = _get_design(s, design_id)
    if r.status != "draft":
        raise HTTPException(409, "This revision is approved and locked. Start a new revision to change it.")
    if mode not in ("replace", "add"):
        raise HTTPException(422, "Choose whether the file replaces the bill of materials or adds to it.")
    data = await file.read(2 * 1024 * 1024 + 1)
    if len(data) > 2 * 1024 * 1024:
        raise HTTPException(413, "The file is larger than 2 MB.")
    try:
        raw = read_table(data, file.filename or "", BOM_COLUMNS, ("code", "qty"), "Item code and Quantity")
    except ProcError as err:
        raise HTTPException(422, err.message) from None
    if not raw:
        raise HTTPException(422, "The file has no rows under the header row.")
    items_ = _items(s)
    retired = {x.code for x in s.execute(text("SELECT code FROM items WHERE NOT active"))}
    current = {b["code"] for b in r.bom} if mode == "add" else set()
    report, seen, good = [], set(), []
    for n, row in enumerate(raw, 2):
        code = re.sub(r"\s", "", str(row.get("code") or "")).upper()
        note = " ".join(str(row.get("note") or "").split())[:200]
        problem = None
        it = items_.get(code)
        try:
            q = Decimal(str(row.get("qty") or "").replace(",", ""))
            if not q.is_finite():
                raise InvalidOperation
        except InvalidOperation:
            q = None
        if not code:
            problem = "No item code."
        elif code in retired:
            problem = f"{code} is retired in the item master."
        elif it is None:
            problem = f"{code} is not in the item master. Add it there first (Procurement, Items), or check the code."
        elif q is None or q <= 0:
            problem = "The quantity must be a number more than zero."
        elif code in seen:
            problem = f"{code} is in the file twice. Use one row."
        elif code in current:
            problem = f"{it.name} is already on the bill of materials. Change its quantity there, or import with Replace."
        seen.add(code)
        report.append({"row": n, "code": code, "name": it.name if it else str(row.get("name") or ""), "unit": it.unit if it else "",
                       "qty": f"{q.normalize():f}" if q is not None else str(row.get("qty") or ""), "note": note, "problem": problem})
        if not problem and q is not None:
            good.append({"code": code, "qty": str(q), "note": note})
    problems = sum(1 for x in report if x["problem"])
    out: dict[str, Any] = {"rows": report, "problems": problems, "applied": False, "mode": mode}
    if apply and not problems:
        prev = r.results.get("bom_edits") or {}
        if mode == "replace":
            edits: dict[str, Any] = {"source": "import", "file": file.filename, "removed": {}, "added": good}
            overrides: dict[str, Any] = {}
        else:
            edits = {**prev, "added": list(prev.get("added") or []) + good}
            overrides = dict(r.results.get("overrides", {}))
        _, results, bom = evaluate_kind(s, r.kind, r.inputs, overrides, edits)
        s.execute(text("UPDATE designs SET results = CAST(:r AS jsonb), bom = CAST(:b AS jsonb), updated_at = now() WHERE id = :id"),
                  {"id": design_id, "r": _json(results), "b": _json(bom)})
        log_activity(s, "opportunity", r.opportunity_id, "change",
                     f"Design {r.number} revision {r.revision}: bill of materials {'replaced by' if mode == 'replace' else 'added to from'} "
                     f"{file.filename} ({len(good)} lines)", user)
        out["applied"] = True
        out["design"] = vis.mask_design(_design_json(s, _get_design(s, design_id)), vis.level(s, user))
    return out


@router.post("/designs/{design_id}/approve")
def approve_design(design_id: UUID, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    r = _get_design(s, design_id)
    if r.status != "draft":
        raise HTTPException(409, "Only a draft can be approved.")
    if not r.results["ok"]:
        fails = [c["message"] for c in r.results["checks"] if c["status"] == "fail"]
        raise HTTPException(422, {"code": "design_failing", "message": "Fix the failing checks before approving.", "missing": fails})
    try:
        with s.begin_nested():
            s.execute(text("UPDATE designs SET status = 'superseded' WHERE opportunity_id = :o AND status = 'approved'"), {"o": r.opportunity_id})
            s.execute(text("UPDATE designs SET status = 'approved', approved_by = :u, approved_at = now() WHERE id = :i"),
                      {"i": design_id, "u": user.email})
    except IntegrityError:
        raise HTTPException(409, "Another revision was approved at the same moment. Reload and try again.") from None
    if r.kind != "solar":
        cap = Decimal(r.results["capacity"])
        what = f"{cap.normalize():f} KLD {r.results.get('process_label') or ''}".strip() if r.kind == "water" else f"{cap.normalize():f} sets"
        if r.kind == "water":
            s.execute(text("UPDATE opportunities SET capacity_kld = :k WHERE id = :o"), {"k": cap, "o": r.opportunity_id})
        log_activity(s, "opportunity", r.opportunity_id, "change", f"Design {r.number} revision {r.revision} approved: {what}", user)
        return vis.mask_design(_design_json(s, _get_design(s, design_id)), vis.level(s, user))
    dc = Decimal(r.results["dc_kwp"])
    before = Decimal(r.capacity_kwp)
    s.execute(text("UPDATE opportunities SET capacity_kwp = :k WHERE id = :o"), {"k": dc, "o": r.opportunity_id})
    note = f"Design {r.number} revision {r.revision} approved: {dc} kWp DC, {r.results['ac_kw']} kW AC, about " \
           f"{int(Decimal(r.results['annual_kwh'])):,} kWh a year"
    if dc != before:
        note += f". Capacity changed from {before} to {dc} kWp"
    log_activity(s, "opportunity", r.opportunity_id, "change", note, user)
    return vis.mask_design(_design_json(s, _get_design(s, design_id)), vis.level(s, user))


@router.post("/designs/{design_id}/revise", status_code=201)
def revise_design(design_id: UUID, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    r = _get_design(s, design_id)
    if r.status == "draft":
        raise HTTPException(409, "This revision is still a draft; change it directly.")
    if s.execute(text("SELECT 1 FROM designs WHERE number = :n AND status = 'draft'"), {"n": r.number}).first():
        raise HTTPException(409, "A newer draft revision is already open.")
    rev = int(s.execute(text("SELECT max(revision) FROM designs WHERE number = :n"), {"n": r.number}).scalar_one()) + 1
    _, results, bom = evaluate_kind(s, r.kind, r.inputs, dict(r.results.get("overrides", {})), r.results.get("bom_edits"))
    did: Any = s.execute(text(
        "INSERT INTO designs (tenant_id, number, revision, opportunity_id, survey_id, inputs, results, bom, notes, created_by, kind) "
        "VALUES (current_setting('app.tenant_id')::uuid, :n, :rev, :o, :sv, CAST(:i AS jsonb), CAST(:r AS jsonb), CAST(:b AS jsonb), :nt, :by, :k) "
        "RETURNING id"),
        {"n": r.number, "rev": rev, "o": r.opportunity_id, "sv": r.survey_id, "i": _json(r.inputs), "r": _json(results),
         "b": _json(bom), "nt": r.notes, "by": user.email, "k": r.kind}).scalar_one()
    log_activity(s, "opportunity", r.opportunity_id, "change", f"Design {r.number} revision {rev} started", user)
    return vis.mask_design(_design_json(s, _get_design(s, did)), vis.level(s, user))


@router.get("/opportunities/{opp_id}")
def for_opportunity(opp_id: UUID, ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """Survey and design summary shown on the opportunity page."""
    surveys = [_survey_json(r) for r in s.execute(text(SURVEY_SQL + " WHERE sv.opportunity_id = :o ORDER BY sv.created_at DESC"), {"o": opp_id})]
    lvl = vis.level(s, ctx.principal)
    designs = [vis.mask_design(_design_summary(r), lvl) for r in s.execute(text(DESIGN_SQL + " WHERE d.opportunity_id = :o AND d.status <> 'superseded' "
                                                          "ORDER BY d.revision DESC"), {"o": opp_id})]
    kind = s.execute(text("SELECT kind FROM opportunities WHERE id = :o"), {"o": opp_id}).scalar_one_or_none() or "solar"
    templates = [] if kind == "solar" else [_template_summary(t) for t in s.execute(text(
        "SELECT * FROM bom_templates WHERE kind = :k AND active ORDER BY name"), {"k": kind})]
    return {"surveys": surveys, "designs": designs, "can_edit": allows(ctx.levels, "engineering", "edit"), "kind": kind,
            "templates": templates}


# ---- water treatment and control panel designs, from a template ----------------------------------------------

class TemplateDesignStart(BaseModel):
    opportunity_id: UUID
    template_id: UUID
    capacity: Decimal | None = Field(default=None, gt=0, le=1000000)


@router.post("/designs/from-template", status_code=201)
def start_template_design(body: TemplateDesignStart, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """A water treatment or control panel design: sized from the capacity, its bill of materials from a template."""
    o = s.execute(text("SELECT id, kind, capacity_kld, title, stage FROM opportunities WHERE id = :o"), {"o": body.opportunity_id}).first()
    if not o:
        raise HTTPException(404, "Opportunity not found.")
    if o.kind == "solar":
        raise HTTPException(409, "A solar design starts from the approved site survey.")
    if s.execute(text("SELECT 1 FROM designs WHERE opportunity_id = :o"), {"o": o.id}).first():
        raise HTTPException(409, "This opportunity already has a design. Open it, or start a new revision from it.")
    t = _template(s, str(body.template_id), o.kind)
    cap = body.capacity or (Decimal(o.capacity_kld) if o.capacity_kld else None)
    if cap is None:
        raise HTTPException(422, "Enter the capacity." if o.kind == "water" else "Enter the number of sets.")
    raw: dict[str, Any] = {"template_id": t.id, "capacity": str(cap)}
    if o.kind == "water":
        raw.update(water.DEFAULT_QUALITY.get(t.process or "", {}))
    inputs, results, bom = evaluate_kind(s, o.kind, raw, {})
    survey = s.execute(text("SELECT id FROM site_surveys WHERE opportunity_id = :o AND status = 'approved' ORDER BY created_at DESC LIMIT 1"),
                       {"o": o.id}).scalar_one_or_none()
    number = next_number(s, "DSN")
    did: Any = s.execute(text(
        "INSERT INTO designs (tenant_id, number, revision, opportunity_id, survey_id, inputs, results, bom, created_by, kind) "
        "VALUES (current_setting('app.tenant_id')::uuid, :n, 1, :o, :sv, CAST(:i AS jsonb), CAST(:r AS jsonb), CAST(:b AS jsonb), :by, :k) RETURNING id"),
        {"n": number, "o": o.id, "sv": survey, "i": _json(inputs), "r": _json(results), "b": _json(bom), "by": user.email, "k": o.kind}).scalar_one()
    log_activity(s, "opportunity", o.id, "change", f"Design {number} started from the template {t.name}", user)
    return vis.mask_design(_design_json(s, _get_design(s, did)), vis.level(s, user))


# ---- bill of materials templates ------------------------------------------------------------------------------

MANAGE = require_access("engineering", "manage")


def _template_summary(r: Any) -> dict[str, Any]:
    return {"id": str(r.id), "kind": r.kind, "name": r.name, "description": r.description, "process": r.process,
            "process_label": water.PROCESSES.get(r.process or "", None),
            "min_capacity": str(r.min_capacity) if r.min_capacity is not None else None,
            "max_capacity": str(r.max_capacity) if r.max_capacity is not None else None, "lines": len(r.lines), "active": r.active,
            "updated_at": r.updated_at.isoformat()}


@router.get("/bom-templates")
def bom_templates(kind: str | None = None, s: Session = Depends(tenant_db)) -> dict[str, Any]:
    rows = s.execute(text("SELECT * FROM bom_templates WHERE (CAST(:k AS text) IS NULL OR kind = :k) ORDER BY kind, active DESC, name"),
                     {"k": kind}).all()
    return {"templates": [_template_summary(r) for r in rows], "processes": water.PROCESSES, "bases": water.BASES,
            "kinds": {"water": "Water treatment", "panels": "Control panels", "solar": "Solar"}}


@router.get("/bom-templates/{tid}")
def bom_template_detail(tid: UUID, s: Session = Depends(tenant_db)) -> dict[str, Any]:
    r = s.execute(text("SELECT * FROM bom_templates WHERE id = :i"), {"i": tid}).first()
    if not r:
        raise HTTPException(404, "Template not found.")
    items_ = {i.code: i for i in s.execute(text("SELECT code, name, unit, category, unit_cost, active FROM items"))}
    lines = [{**x, "name": items_[x["item_code"]].name if x["item_code"] in items_ else x["item_code"],
              "unit": items_[x["item_code"]].unit if x["item_code"] in items_ else "",
              "retired": x["item_code"] not in items_ or not items_[x["item_code"]].active} for x in r.lines]
    return {**_template_summary(r), "lines": lines, "line_count": len(lines)}


class TemplateIn(BaseModel):
    kind: str = Field(pattern="^(water|panels|solar)$")
    name: str = Field(min_length=3, max_length=120)
    description: str = Field(default="", max_length=1000)
    process: str | None = Field(default=None, max_length=20)
    min_capacity: Decimal | None = Field(default=None, ge=0)
    max_capacity: Decimal | None = Field(default=None, ge=0)
    lines: list[dict[str, Any]] = Field(default_factory=list, max_length=200)
    active: bool = True


def _clean_template(s: Session, body: TemplateIn) -> dict[str, Any]:
    if body.kind == "water" and body.process not in water.PROCESSES:
        raise HTTPException(422, "Choose the treatment process.")
    if body.min_capacity is not None and body.max_capacity is not None and body.max_capacity < body.min_capacity:
        raise HTTPException(422, "The largest capacity is smaller than the smallest.")
    allowed = set(water.BASES) if body.kind == "water" else {"fixed", "per_set"}
    active = {r.code for r in s.execute(text("SELECT code FROM items WHERE active"))}
    lines, seen = [], set()
    for i, x in enumerate(body.lines, 1):
        code = re.sub(r"\s", "", str(x.get("item_code") or "")).upper()
        if not code:
            continue
        if code not in active:
            raise HTTPException(422, f"Line {i}: {code} is not an active item in the item master.")
        if code in seen:
            raise HTTPException(422, f"{code} is in the template twice. Use one line.")
        seen.add(code)
        basis = str(x.get("basis") or "fixed")
        if basis not in allowed:
            raise HTTPException(422, f"Line {i}: choose how the quantity is worked out.")
        try:
            q = Decimal(str(x.get("qty")))
        except InvalidOperation:
            raise HTTPException(422, f"Line {i}: enter a quantity.") from None
        if not q.is_finite() or q <= 0:
            raise HTTPException(422, f"Line {i}: the quantity must be more than zero.")
        lines.append({"item_code": code, "basis": basis, "qty": f"{q.normalize():f}", "round_up": bool(x.get("round_up", True)),
                      "note": " ".join(str(x.get("note") or "").split())[:200]})
    if not lines:
        raise HTTPException(422, "Add at least one line.")
    return {"kind": body.kind, "name": " ".join(body.name.split()), "description": body.description.strip(),
            "process": body.process if body.kind == "water" else None, "min": body.min_capacity, "max": body.max_capacity,
            "lines": lines, "active": body.active}


@router.post("/bom-templates", status_code=201)
def create_template(body: TemplateIn, user: Principal = Depends(MANAGE), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    f = _clean_template(s, body)
    if s.execute(text("SELECT 1 FROM bom_templates WHERE lower(name) = lower(:n)"), {"n": f["name"]}).first():
        raise HTTPException(409, "A template with this name already exists.")
    tid: Any = s.execute(text(
        "INSERT INTO bom_templates (tenant_id, kind, name, description, process, min_capacity, max_capacity, lines, active, created_by) "
        "VALUES (current_setting('app.tenant_id')::uuid, :k, :n, :d, :p, :mn, :mx, CAST(:l AS jsonb), :a, :by) RETURNING id"),
        {"k": f["kind"], "n": f["name"], "d": f["description"], "p": f["process"], "mn": f["min"], "mx": f["max"],
         "l": _json(f["lines"]), "a": f["active"], "by": user.email}).scalar_one()
    return bom_template_detail(tid, s)


@router.put("/bom-templates/{tid}")
def update_template(tid: UUID, body: TemplateIn, user: Principal = Depends(MANAGE), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    r = s.execute(text("SELECT kind FROM bom_templates WHERE id = :i"), {"i": tid}).first()
    if not r:
        raise HTTPException(404, "Template not found.")
    if r.kind != body.kind:
        raise HTTPException(409, "A template keeps its kind. Make a new one instead.")
    f = _clean_template(s, body)
    if s.execute(text("SELECT 1 FROM bom_templates WHERE lower(name) = lower(:n) AND id <> :i"), {"n": f["name"], "i": tid}).first():
        raise HTTPException(409, "A template with this name already exists.")
    # Designs keep the lines they were made with: a changed template affects designs saved after the change.
    s.execute(text("UPDATE bom_templates SET name = :n, description = :d, process = :p, min_capacity = :mn, max_capacity = :mx, "
                   "lines = CAST(:l AS jsonb), active = :a, updated_by = :by, updated_at = now() WHERE id = :i"),
              {"i": tid, "n": f["name"], "d": f["description"], "p": f["process"], "mn": f["min"], "mx": f["max"],
               "l": _json(f["lines"]), "a": f["active"], "by": user.email})
    return bom_template_detail(tid, s)
