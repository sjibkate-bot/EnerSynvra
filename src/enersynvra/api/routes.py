"""Auth, dashboard, CRM, projects and energy endpoints."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..platform import db
from ..platform import branding, roles, tenant_config
from ..platform.access import LEVEL_LABELS, MODULES, allows
from ..platform import signin_guard
from ..platform.auth import Principal, hash_password, issue_token, verify_password
from .deps import UserContext, current_user, load_context, require_access, signed_in, tenant_db, user_context
from ..posting.pg_ledger import PostgresLedger
from .finance import COMPANY, engine_for, journal_json

router = APIRouter(prefix="/api")

OPEN_STAGES = ("lead", "survey", "design", "proposal", "negotiation")
ACTIVE_PROJECT_STAGES = ("planning", "procurement", "installation", "commissioning")
MARGIN_RISK_PCT = Decimal("12.0")  # forecast margin below this is flagged


def _d(v: object) -> str:
    return str(Decimal(str(v)).quantize(Decimal("0.01")))


# ---- auth ---------------------------------------------------------------------------

class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


def user_payload(s: Session, ctx: UserContext) -> dict[str, Any]:
    """Who the user is and what they may open; the web app shapes its menu and buttons from this."""
    p = ctx.principal
    tenant: str = s.execute(text("SELECT name FROM tenants WHERE id = :t"), {"t": str(p.tenant_id)}).scalar_one()
    company = tenant_config.get(s, "company.profile", {})
    return {"email": p.email, "name": p.full_name, "role": p.role, "role_label": roles.get(s, p.role).label,
            "tenant": tenant, "company_line": " · ".join(x for x in ("IN01", company.get("state", "Maharashtra")) if x),
            "is_admin": ctx.is_admin, "must_change_password": ctx.must_change_password,
            "can_export": ctx.is_admin or p.role in tenant_config.get(s, "bi.export_roles", []),
            "access": ctx.levels,
            "modules": [{"key": k, "label": label, "level": ctx.levels[k], "level_label": LEVEL_LABELS[ctx.levels[k]]}
                        for k, label in MODULES]}


def _client_address(request: Request) -> str:
    """The visitor's address. Behind the proxies, the first X-Forwarded-For entry is the one Caddy saw."""
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "unknown")


@router.post("/auth/login")
def login(body: LoginIn, request: Request) -> dict[str, Any]:
    address = _client_address(request)
    if signin_guard.address_blocked(address):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            "Too many wrong passwords from this connection. Try again in a few minutes.")
    with db.session() as s:
        minutes = signin_guard.locked_minutes(s, body.email)
        if minutes is not None:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                                f"Too many wrong passwords for this email. Try again in {minutes} minute"
                                f"{'' if minutes == 1 else 's'}, or ask your administrator.")
        row = s.execute(text("SELECT user_id, tenant_id, password_hash, active FROM auth_lookup(:e)"), {"e": body.email}).first()
    ok = verify_password(row[2] if row else None, body.password)
    if not row or not ok:
        with db.session() as s:
            signin_guard.record_failure(s, body.email)
        signin_guard.address_failed(address)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Email or password is incorrect.")
    with db.session() as s:
        signin_guard.clear(s, body.email)
    if not row[3]:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "This account has been deactivated. Ask your administrator.")
    with db.tenant_session(row[1]) as s:
        u = s.execute(text("SELECT id, email, full_name, role FROM users WHERE id = :i"), {"i": row[0]}).one()
        p = Principal(u[0], row[1], u[1], u[2], u[3])
        ctx = load_context(s, p)
        assert ctx is not None
        s.execute(text("UPDATE users SET last_sign_in_at = now() WHERE id = :i"), {"i": row[0]})
        user = user_payload(s, ctx)
    return {"access_token": issue_token(p), "token_type": "bearer", "user": user}


@router.get("/me")
def me(ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return user_payload(s, ctx)


MIN_PASSWORD = 10


class PasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(max_length=256)


@router.post("/auth/change-password")
def change_password(body: PasswordIn, ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """Any signed-in user, including one who must replace a temporary password."""
    current: str = s.execute(text("SELECT password_hash FROM users WHERE id = :i"), {"i": ctx.principal.user_id}).scalar_one()
    if not verify_password(current, body.current_password):
        raise HTTPException(422, "Your current password is incorrect.")
    new = body.new_password
    if len(new) < MIN_PASSWORD:
        raise HTTPException(422, f"Use at least {MIN_PASSWORD} characters for the new password.")
    if new == body.current_password:
        raise HTTPException(422, "Choose a password different from the current one.")
    if new.lower() in (ctx.principal.email.lower(), ctx.principal.email.split("@")[0].lower()):
        raise HTTPException(422, "The password cannot be your email address.")
    s.execute(text("UPDATE users SET password_hash = :h, must_change_password = false WHERE id = :i"),
              {"h": hash_password(new), "i": ctx.principal.user_id})
    fresh = load_context(s, ctx.principal)
    assert fresh is not None
    return user_payload(s, fresh)


# ---- projects -------------------------------------------------------------------------

def _projects(s: Session) -> list[dict[str, Any]]:
    rows = s.execute(text(
        "SELECT p.code, p.name, pa.name, p.city, p.capacity_kwp, p.stage, p.contract_value, p.budget_cost, "
        "p.actual_cost, p.committed_cost, p.estimate_to_complete, p.billed, p.collected, p.target_commissioning, p.kind, p.capacity_kld "
        "FROM projects p JOIN parties pa ON pa.id = p.party_id ORDER BY p.code"
    )).all()
    # What each customer still owes comes from the finance documents, so Projects, Home and Finance agree.
    owed = {code: Decimal(v) for code, v in s.execute(text(
        "SELECT d.project_code, SUM(d.total - COALESCE((SELECT SUM(a.amount) FROM finance_allocations a WHERE a.target_id = d.id), 0)) "
        "FROM finance_documents d WHERE d.doc_type = 'customer_invoice' GROUP BY d.project_code"))}
    out = []
    for r in rows:
        contract, budget = Decimal(r[6]), Decimal(r[7])
        eac = Decimal(r[8]) + Decimal(r[9]) + Decimal(r[10])  # estimate at completion
        budget_margin = (contract - budget) / contract * 100
        forecast_margin = (contract - eac) / contract * 100
        out.append({
            "code": r[0], "name": r[1], "customer": r[2], "city": r[3], "capacity_kwp": _d(r[4]), "stage": r[5],
            "contract_value": _d(contract), "budget_cost": _d(budget), "actual_cost": _d(r[8]),
            "committed_cost": _d(r[9]), "estimate_to_complete": _d(r[10]), "eac": _d(eac),
            "budget_margin_pct": _d(budget_margin), "forecast_margin_pct": _d(forecast_margin),
            "forecast_margin": _d(contract - eac), "billed": _d(r[11]), "collected": _d(r[12]),
            "receivable": _d(owed.get(r[0], Decimal(0))), "target_commissioning": r[13].isoformat(),
            "kind": r[14], "capacity_kld": _d(r[15]) if r[15] is not None else None,
            "at_risk": forecast_margin < MARGIN_RISK_PCT,
        })
    return out


COST_FIELDS = ("budget_cost", "actual_cost", "committed_cost", "estimate_to_complete", "eac", "forecast_margin")
MARGIN_FIELDS = ("budget_margin_pct", "forecast_margin_pct", "at_risk")


def mask_projects(projs: list[dict[str, Any]], lvl: str) -> list[dict[str, Any]]:
    """Project costs follow the same cost visibility as quotations: margin-level roles see margin % but no
    costs; prices-level roles see neither. Masked here, so hidden figures never reach the browser."""
    if lvl == "full":
        return projs
    hide = COST_FIELDS + (MARGIN_FIELDS if lvl == "prices" else ())
    return [{**p, **{k: None for k in hide}, "visibility": lvl} for p in projs]


@router.get("/projects")
def projects(user: Principal = Depends(require_access("projects", "view")), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    from ..commercial import visibility as vis
    plans = {r.project_code: r for r in s.execute(text(
        "SELECT p.project_code, p.status, "
        "ROUND(SUM(GREATEST(t.duration, 1) * t.pct)::numeric / NULLIF(SUM(GREATEST(t.duration, 1)), 0)) AS pct, "
        "COUNT(*) FILTER (WHERE t.status = 'blocked') AS blocked, "
        "COUNT(*) FILTER (WHERE t.status <> 'done' AND t.finish_date < CURRENT_DATE) AS late "
        "FROM project_plans p JOIN project_tasks t ON t.plan_id = p.id GROUP BY p.project_code, p.status"))}
    out = mask_projects(_projects(s), vis.level(s, user))
    for pr in out:
        pl = plans.get(pr["code"])
        pr["plan"] = ({"status": pl.status, "pct": int(pl.pct or 0), "blocked": pl.blocked, "late": pl.late} if pl else None)
    return out


# ---- energy ----------------------------------------------------------------------------

def _alerts(s: Session) -> list[dict[str, Any]]:
    rows = s.execute(text(
        "SELECT severity, plant, device, message, lost_kwh, raised_at FROM energy_alerts "
        "ORDER BY array_position(ARRAY['critical','warning','info'], severity), raised_at DESC"
    )).all()
    return [{"severity": r[0], "plant": r[1], "device": r[2], "message": r[3], "lost_kwh": _d(r[4]),
             "raised_at": r[5].isoformat()} for r in rows]


@router.get("/energy/alerts")
def alerts(_: Principal = Depends(require_access("energy", "view")), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    return _alerts(s)


# ---- dashboard ---------------------------------------------------------------------------

@router.get("/dashboard")
def dashboard(user: Principal = Depends(signed_in), ctx: UserContext = Depends(user_context),
              s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """The home page. Each section is included only if the user may see its module."""
    stage_rows = s.execute(text(
        "SELECT stage, COUNT(*), COALESCE(SUM(value_inr), 0), COALESCE(SUM(value_inr * probability / 100.0), 0), "
        "COALESCE(SUM(capacity_kwp), 0) FROM opportunities WHERE stage = ANY(:st) GROUP BY stage"
    ), {"st": list(OPEN_STAGES)}).all()
    by_stage = {r[0]: r for r in stage_rows}
    pipeline = [{"stage": st, "count": int(by_stage[st][1]) if st in by_stage else 0,
                 "value": _d(by_stage[st][2]) if st in by_stage else "0.00",
                 "capacity_kwp": _d(by_stage[st][4]) if st in by_stage else "0.00"} for st in OPEN_STAGES]
    pipeline_value = sum((Decimal(str(p["value"])) for p in pipeline), Decimal(0))
    weighted = sum((Decimal(by_stage[st][3]) for st in by_stage), Decimal(0))

    projs = _projects(s)
    active = [p for p in projs if p["stage"] in ACTIVE_PROJECT_STAGES]
    contract = sum((Decimal(p["contract_value"]) for p in active), Decimal(0))
    fm = sum((Decimal(p["forecast_margin"]) for p in active), Decimal(0))
    bm = sum((Decimal(p["contract_value"]) - Decimal(p["budget_cost"]) for p in active), Decimal(0))
    receivable = sum((Decimal(p["receivable"]) for p in projs), Decimal(0))

    eng = engine_for(s, user)
    names = {a.code: a.name for a in eng.chart}
    tb = eng.ledger.trial_balance(COMPANY)
    assert isinstance(eng.ledger, PostgresLedger)
    recent = [journal_json(j, names) for j in reversed(eng.ledger.journals(limit=6))]
    alerts = _alerts(s)

    see = {"pipeline": allows(ctx.levels, "acquisition", "view"), "projects": allows(ctx.levels, "projects", "view"),
           "finance": allows(ctx.levels, "finance", "view"), "energy": allows(ctx.levels, "energy", "view")}
    kpis: dict[str, Any] = {}
    if see["pipeline"]:
        kpis.update(pipeline_value=_d(pipeline_value), pipeline_weighted=_d(weighted),
                    pipeline_count=sum(int(str(p["count"])) for p in pipeline))
    from ..commercial import visibility as vis
    lvl = vis.level(s, user)
    if see["projects"]:
        kpis.update(active_projects=len(active),
                    active_capacity_kwp=_d(sum((Decimal(p["capacity_kwp"]) for p in active), Decimal(0))),
                    forecast_margin_pct=(_d(fm / contract * 100) if contract else "0.00") if lvl != "prices" else None,
                    budget_margin_pct=(_d(bm / contract * 100) if contract else "0.00") if lvl != "prices" else None,
                    projects_at_risk=sum(1 for p in active if p["at_risk"]) if lvl != "prices" else None)
    if see["finance"]:
        from ..finance import reports as fin_reports
        kpis.update(receivables=_d(receivable), bank_balance=_d(fin_reports.bank_balance(s)))
    if see["energy"]:
        kpis.update(open_alerts=len(alerts), lost_kwh_today=_d(sum((Decimal(a["lost_kwh"]) for a in alerts), Decimal(0))))
    return {
        "user": {"name": user.full_name},
        "sections": see,
        "kpis": kpis,
        "pipeline": pipeline if see["pipeline"] else [],
        "projects": mask_projects(projs, lvl) if see["projects"] else [],
        "visibility": lvl,
        "alerts": alerts[:4] if see["energy"] else [],
        "recent_journals": recent if see["finance"] else [],
        "ledger_balanced": sum(tb.values(), Decimal(0)) == 0 if see["finance"] else None,
    }


@router.get("/branding")
def letterhead(user: Principal = Depends(signed_in), ctx: UserContext = Depends(user_context),
               s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """The letterhead for printed documents. Bank details come in full only to the finance and purchase teams."""
    return branding.for_viewer(branding.letterhead(s), branding.may_see_bank(s, user.role, ctx.levels, user.email))


# ---- feedback from people trying the product -----------------------------------------------------

class FeedbackIn(BaseModel):
    kind: str = Field(pattern="^(problem|idea|question)$")
    message: str = Field(min_length=5, max_length=2000)
    page: str = Field(default="", max_length=300)
    screen: str = Field(default="", max_length=40)


@router.post("/feedback", status_code=201)
def send_feedback(body: FeedbackIn, user: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """Anyone signed in can send feedback from any page; the page address comes with it."""
    if len(body.message.strip()) < 5:
        raise HTTPException(422, "Write a few words, so we know what to look at.")
    fid: Any = s.execute(text(
        "INSERT INTO feedback (tenant_id, user_email, user_name, kind, message, page, screen) "
        "VALUES (current_setting('app.tenant_id')::uuid, :e, :n, :k, :m, :p, :sc) RETURNING id"),
        {"e": user.email, "n": user.full_name, "k": body.kind, "m": body.message.strip(), "p": body.page, "sc": body.screen}).scalar_one()
    return {"id": str(fid)}
