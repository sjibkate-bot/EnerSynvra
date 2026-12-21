"""Project execution: working calendar, work breakdown templates, project plans and progress."""

from __future__ import annotations

import datetime as dt
from typing import Any, Callable, TypeVar

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..execution import changes, consents, plans
from ..execution.schedule import ScheduleError
from ..platform.auth import Principal
from .deps import UserContext, require_access, require_admin, signed_in, tenant_db, user_context

router = APIRouter(prefix="/api/execution", tags=["execution"])
VIEW = require_access("projects", "view")
EDIT = require_access("projects", "edit")
T = TypeVar("T")


def _run(fn: Callable[[], T]) -> T:
    try:
        return fn()
    except plans.PlanError as e:
        raise HTTPException(e.status, e.message) from None
    except ScheduleError as e:
        raise HTTPException(422, str(e)) from None
    except changes.ChangeError as e:
        raise HTTPException(e.status, e.message) from None
    except consents.ConsentError as e:
        raise HTTPException(e.status, e.message) from None


# ---- working calendar (Settings, Admin) ---------------------------------------------------------

@router.get("/calendar")
def get_calendar(_: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return plans.calendar_raw(s)


@router.put("/calendar")
def put_calendar(body: dict[str, Any], admin: Principal = Depends(require_admin), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: plans.save_calendar(s, body, admin.email, admin.full_name))


# ---- templates (Settings, Admin; anyone in Projects can read them) -------------------------------

@router.get("/templates")
def list_templates(_: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    return plans.templates(s)


@router.get("/templates/{tid}")
def get_template(tid: str, _: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: plans.template(s, tid))


@router.post("/templates", status_code=201)
def save_template(body: dict[str, Any], admin: Principal = Depends(require_admin), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """Save a template. With a key, this is a new version of that template; plans keep the version they were made from."""
    return _run(lambda: plans.save_template(s, body, admin.email, admin.full_name))


# ---- plans --------------------------------------------------------------------------------------

@router.get("/projects/{code}/plan")
def get_plan(code: str, user: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _with_flags(s, _run(lambda: plans.plan(s, code)), user.email)


def _with_flags(s: Session, out: dict[str, Any], email: str) -> dict[str, Any]:
    """What this person may do on the plan: approve the draft, decide on or withdraw a proposed change."""
    if out.get("plan"):
        out["can_approve"] = plans.can_approve(s, out["plan"], email)
        plans.revision_flags(s, out, email)
    return out


class PlanIn(BaseModel):
    template_id: str
    start_date: dt.date


@router.post("/projects/{code}/plan", status_code=201)
def create_plan(code: str, body: PlanIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: plans.create_plan(s, code, body.template_id, body.start_date, user.email))


class DraftIn(BaseModel):
    template_id: str | None = None
    start_date: dt.date | None = None


@router.put("/projects/{code}/plan")
def update_plan(code: str, body: DraftIn, _: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: plans.update_draft(s, code, body.start_date, body.template_id))


class TaskDraftIn(BaseModel):
    duration: int | None = Field(default=None, ge=0, le=365)
    links: list[dict[str, Any]] | None = None
    milestone_id: str | None = None
    set_milestone: bool = False


@router.put("/projects/{code}/tasks/{task_id}")
def update_task(code: str, task_id: str, body: TaskDraftIn, _: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: plans.update_task_draft(s, code, task_id, body.duration, body.links, body.milestone_id, body.set_milestone))


class ApproveIn(BaseModel):
    note: str = Field(default="", max_length=300)


@router.post("/projects/{code}/plan/approve")
def approve_plan(code: str, body: ApproveIn, user: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """The Purchase head (or the CEO when nobody holds that duty) approves; access is by the duty, not the module."""
    return _with_flags(s, _run(lambda: plans.approve(s, code, user.email, body.note)), user.email)


class ProgressIn(BaseModel):
    status: str
    pct: int = Field(default=0, ge=0, le=100)
    actual_start: dt.date | None = None
    actual_finish: dt.date | None = None
    note: str = Field(default="", max_length=300)
    delay_reason: str | None = None


@router.post("/projects/{code}/tasks/{task_id}/progress")
def progress(code: str, task_id: str, body: ProgressIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _with_flags(s, _run(lambda: plans.update_progress(s, code, task_id, body.status, body.pct, body.actual_start,
                                                            body.actual_finish, body.note, user.email, body.delay_reason)), user.email)


# ---- changes to an approved plan: proposed by Projects, approved by the Purchase head ---------------

class RevisionIn(BaseModel):
    start_date: dt.date | None = None
    tasks: dict[str, dict[str, Any]] = Field(default_factory=dict)
    reason_code: str | None = None
    reason: str = Field(default="", max_length=500)

    def body(self) -> dict[str, Any]:
        return {"start_date": self.start_date.isoformat() if self.start_date else None, "tasks": self.tasks,
                "reason_code": self.reason_code, "reason": self.reason}


@router.post("/projects/{code}/revisions/preview")
def preview_revision(code: str, body: RevisionIn, _: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """What the plan would look like with these changes. Nothing is saved."""
    return _run(lambda: plans.preview_revision(s, code, body.body()))


@router.post("/projects/{code}/revisions", status_code=201)
def propose_revision(code: str, body: RevisionIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _with_flags(s, _run(lambda: plans.propose_revision(s, code, body.body(), user.email)), user.email)


class DecisionIn(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=500)


@router.post("/projects/{code}/revisions/{rev_id}/decision")
def decide_revision(code: str, rev_id: str, body: DecisionIn, user: Principal = Depends(signed_in),
                    s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """Approved or returned by the Purchase head (by the duty, not the module)."""
    return _with_flags(s, _run(lambda: plans.decide_revision(s, code, rev_id, user.email, body.approve, body.note)), user.email)


@router.post("/projects/{code}/revisions/{rev_id}/withdraw")
def withdraw_revision(code: str, rev_id: str, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _with_flags(s, _run(lambda: plans.withdraw_revision(s, code, rev_id, user.email)), user.email)


# ---- change orders --------------------------------------------------------------------------------------------

def _level(s: Session, user: Principal) -> str:
    from ..commercial import visibility as vis
    return vis.level(s, user)


class ChangeIn(BaseModel):
    kind: str = Field(default="customer", pattern="^(customer|materials)$")
    title: str = Field(default="", max_length=160)
    reason: str = Field(default="", max_length=2000)
    lines: list[dict[str, Any]] = Field(default_factory=list, max_length=200)
    other_cost: str | None = Field(default=None, max_length=20)
    other_cost_note: str = Field(default="", max_length=300)
    contract_change: str | None = Field(default=None, max_length=20)
    billing: str | None = Field(default=None, pattern="^(own|spread)$")
    new_target: str | None = Field(default=None, max_length=10)
    customer_ref: str = Field(default="", max_length=120)
    design_id: str | None = Field(default=None, max_length=40)


@router.get("/projects/{code}/change-orders")
def list_changes(code: str, user: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    out: dict[str, Any] = _run(lambda: changes.mask(changes.project_list(s, code), _level(s, user)))
    return out


@router.get("/projects/{code}/change-orders/from-design")
def change_from_design(code: str, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    out: dict[str, Any] = _run(lambda: changes.from_design(s, code))
    return out


@router.post("/projects/{code}/change-orders", status_code=201)
def create_change(code: str, body: ChangeIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    out: dict[str, Any] = _run(lambda: changes.create(s, code, body.kind, body.model_dump(), user.email))
    return out


@router.get("/change-orders/{cid}")
def get_change(cid: str, user: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    out: dict[str, Any] = _run(lambda: changes.mask(changes.detail(s, cid, user.email), _level(s, user)))
    return out


@router.put("/change-orders/{cid}")
def update_change(cid: str, body: ChangeIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    out: dict[str, Any] = _run(lambda: changes.update(s, cid, body.model_dump(), user.email))
    return out


@router.post("/change-orders/{cid}/submit")
def submit_change(cid: str, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    out: dict[str, Any] = _run(lambda: changes.submit(s, cid, user.email))
    return out


@router.post("/change-orders/{cid}/cancel")
def cancel_change(cid: str, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    out: dict[str, Any] = _run(lambda: changes.cancel(s, cid, user.email))
    return out


class ChangeDecisionIn(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=1000)


@router.post("/change-orders/{cid}/decision")
def decide_change(cid: str, body: ChangeDecisionIn, user: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    out: dict[str, Any] = _run(lambda: changes.mask(changes.detail(s, changes.decide(s, cid, user.email, body.approve, body.note)["id"], user.email),
                                                    _level(s, user)))
    return out


# ---- project documents ------------------------------------------------------------------------------------------

@router.get("/projects/{code}/documents")
def project_documents(code: str, _: Principal = Depends(VIEW), ctx: UserContext = Depends(user_context),
                      s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..execution import documents
    try:
        return documents.project_documents(s, code, ctx.levels)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None


# ---- consents: Pollution Control Board and other permissions ----------------------------------------------------

class ConsentIn(BaseModel):
    consent_type: str = Field(max_length=30)
    status: str = Field(default="to_apply", max_length=20)
    authority: str = Field(default="", max_length=120)
    reference: str = Field(default="", max_length=120)
    applied_on: str | None = Field(default=None, max_length=10)
    granted_on: str | None = Field(default=None, max_length=10)
    valid_till: str | None = Field(default=None, max_length=10)
    renew_days: int | None = Field(default=None, ge=0, le=365)
    conditions: str = Field(default="", max_length=2000)
    note: str = Field(default="", max_length=500)


@router.get("/consents")
def all_consents(_: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    out: dict[str, Any] = _run(lambda: consents.overview(s))
    return out


@router.get("/projects/{code}/consents")
def project_consents(code: str, _: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    out: dict[str, Any] = _run(lambda: consents.for_project(s, code))
    return out


@router.post("/projects/{code}/consents", status_code=201)
def add_consent(code: str, body: ConsentIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    out: dict[str, Any] = _run(lambda: consents.save(s, code, None, body.model_dump(), user.email))
    return out


@router.put("/projects/{code}/consents/{cid}")
def update_consent(code: str, cid: str, body: ConsentIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    out: dict[str, Any] = _run(lambda: consents.save(s, code, cid, body.model_dump(), user.email))
    return out
