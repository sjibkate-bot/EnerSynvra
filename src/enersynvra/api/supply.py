"""Procurement & supply: vendors, project materials, requests for more material, and purchase orders."""

from __future__ import annotations

from typing import Any, Callable, TypeVar
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..platform import access, approval_store
from ..platform.auth import Principal
from ..supply import procurement as proc
from ..supply import general
from ..supply import ratings
from ..supply import items as im
from ..supply import stores
from .deps import UserContext, require_access, require_admin, signed_in, tenant_db, user_context

router = APIRouter(prefix="/api/supply", tags=["supply"])
VIEW = require_access("supply", "view")
EDIT = require_access("supply", "edit")
T = TypeVar("T")


def _run(fn: Callable[[], T]) -> T:
    try:
        return fn()
    except proc.ProcError as e:
        raise HTTPException(e.status, e.message) from None


def _can_request(ctx: UserContext = Depends(user_context), _: Principal = Depends(signed_in)) -> Principal:
    """Requests for more material come from the project team or from Purchase."""
    if not (access.allows(ctx.levels, "supply", "edit") or access.allows(ctx.levels, "projects", "edit")):
        raise HTTPException(403, "Raising a request needs Edit access to Procurement & supply or to Project execution.")
    return ctx.principal


def _can_see_project(ctx: UserContext = Depends(user_context), _: Principal = Depends(signed_in)) -> Principal:
    if not (access.allows(ctx.levels, "supply", "view") or access.allows(ctx.levels, "projects", "view")):
        raise HTTPException(403, "You do not have access to see Procurement & supply. Ask your administrator.")
    return ctx.principal


@router.get("/overview")
def overview(user: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    acting, who = proc._approver(s, user.email)
    return {"projects": proc.projects(s), "orders": proc.orders(s), "requests": proc.requests(s),
            "policy": {**proc.policy(s), "describe": proc.describe_policy(proc.policy(s))},
            "categories": proc.cat_labels(s), "vendor_approver": who, "can_approve_vendors": bool(acting),
            "general": general.overview(s)}


# ---- vendors ------------------------------------------------------------------------------------------

def _full_bank(ctx: UserContext) -> bool:
    """Vendor bank account numbers in full for Purchase (who enter them) and Finance (who pay); masked for everyone else."""
    return access.allows(ctx.levels, "supply", "edit") or access.allows(ctx.levels, "finance", "view")


@router.get("/vendors")
def list_vendors(user: Principal = Depends(VIEW), ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    acting, who = proc._approver(s, user.email)
    perf = ratings.performance(s)
    vendors = [{**v, "performance": perf.get(v["id"], ratings.empty())} for v in proc.vendors(s, _full_bank(ctx))]
    return {"vendors": vendors, "categories": proc.cat_labels(s), "approver": who, "can_approve": bool(acting),
            "msme_max_days": proc.MSME_MAX_DAYS}


@router.get("/vendors/{vid}")
def get_vendor(vid: UUID, user: Principal = Depends(VIEW), ctx: UserContext = Depends(user_context), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    acting, who = proc._approver(s, user.email)
    out = _run(lambda: proc.vendor(s, vid, _full_bank(ctx)))
    return {**out, "approver": who, "can_approve": bool(acting), "orders_list": [o for o in proc.orders(s) if o["vendor_id"] == str(vid)],
            "performance": ratings.performance(s, vid).get(str(vid), ratings.empty())}


@router.post("/vendors", status_code=201)
def add_vendor(body: dict[str, Any], user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: proc.save_vendor(s, None, body, user.email))


@router.put("/vendors/{vid}")
def edit_vendor(vid: UUID, body: dict[str, Any], user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: proc.save_vendor(s, vid, body, user.email))


@router.post("/vendors/{vid}/approve")
def approve_vendor(vid: UUID, user: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: proc.approve_vendor(s, vid, user.email))


@router.get("/items")
def items(_: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    return [{"code": r.code, "name": r.name, "category": r.category, "unit": r.unit, "unit_cost": str(r.unit_cost),
             "hsn": r.hsn or "", "gst_rate": f"{r.gst_rate.normalize():f}", "item_type": r.item_type}
            for r in s.execute(text("SELECT code, name, category, unit, unit_cost, hsn, gst_rate, item_type FROM items WHERE active "
                                    "ORDER BY category, code"))]


# ---- item master ------------------------------------------------------------------------------------------------

@router.get("/item-master")
def item_master(retired: bool = False, _: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return {"items": im.items(s, include_retired=retired), "categories": list(im.categories(s).values()),
            "industries": im.INDUSTRIES, "types": im.TYPES, "type_help": im.TYPE_HELP,
            "gst_rates": [f"{r.normalize():f}" for r in im.GST_RATES]}


@router.get("/item-master/{code}")
def get_item(code: str, _: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: im.item(s, code))


@router.post("/item-master", status_code=201)
def create_item(body: dict[str, Any], user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: im.create(s, body, user.email))


@router.put("/item-master/{code}")
def update_item(code: str, body: dict[str, Any], user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: im.update(s, code, body, user.email))


@router.post("/item-master/{code}/retire")
def retire_item(code: str, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: im.set_active(s, code, False, user.email))


@router.post("/item-master/{code}/restore")
def restore_item(code: str, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: im.set_active(s, code, True, user.email))


@router.post("/item-categories", status_code=201)
def add_category(body: dict[str, Any], user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: im.add_category(s, body, user.email))


@router.post("/item-master-import")
async def import_items(file: UploadFile, apply: bool = False, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    data = await file.read(5 * 1024 * 1024 + 1)
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(413, "The file is larger than 5 MB.")
    return _run(lambda: im.import_rows(s, data, file.filename or "", user.email, apply))


def _xlsx(rows: list[list[Any]], name: str) -> Response:
    import io

    from openpyxl import Workbook  # type: ignore[import-untyped]
    from openpyxl.styles import Font  # type: ignore[import-untyped]
    wb = Workbook()
    ws = wb.active
    ws.title = "Items"
    for r in rows:
        ws.append(r)
    for c in ws[1]:
        c.font = Font(bold=True)
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = max(12, min(40, max(len(str(c.value or "")) for c in col) + 2))
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/item-master-export")
def export_items(_: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> Response:
    return _xlsx(im.export_rows(s), "Items.xlsx")


@router.get("/item-master-template")
def item_template(_: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> Response:
    head = [label for _, label in im.COLUMNS]
    example = ["PMP-CF-5", "Centrifugal pump, 5 HP, cast iron", "Pumps", "Stocked", "nos", "", "1", "841370", "18", "42000", "Yes", "2",
               "21", "Kirloskar, CRI", "Example row: replace it with your items"]
    return _xlsx([head, example], "Item import template.xlsx")


# ---- projects and requests ------------------------------------------------------------------------------

@router.get("/projects/{code}")
def project(code: str, user: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: proc.project(s, code, user.email))


class RequestIn(BaseModel):
    reason: str = Field(default="", max_length=1000)
    lines: list[dict[str, Any]] = Field(default_factory=list, max_length=50)


@router.post("/projects/{code}/requests", status_code=201)
def raise_request(code: str, body: RequestIn, user: Principal = Depends(_can_request), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: proc.raise_request(s, code, body.model_dump(), user.email))


class DecisionIn(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=1000)


@router.get("/requests/{rid}")
def request_detail(rid: UUID, user: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: proc.request_detail(s, rid, user.email))


@router.post("/requests/{rid}/decision")
def decide_request(rid: UUID, body: DecisionIn, user: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: proc.decide_request(s, rid, user.email, body.approve, body.note))


@router.post("/requests/{rid}/withdraw")
def withdraw_request(rid: UUID, user: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: proc.withdraw_request(s, rid, user.email))


# ---- purchase orders ------------------------------------------------------------------------------------

class GeneralRequestIn(BaseModel):
    charge_to: str = ""
    cost_centre: str = Field(default="", max_length=60)
    reason: str = Field(default="", max_length=1000)
    lines: list[dict[str, Any]] = Field(default_factory=list, max_length=50)


@router.get("/general")
def general_info(_: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return general.overview(s)


@router.post("/general/requests", status_code=201)
def raise_general_request(body: GeneralRequestIn, user: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """Anyone who can see Procurement can ask for office items or an asset; the Purchase head decides."""
    return _run(lambda: general.raise_request(s, body.model_dump(), user.email))


@router.post("/general/orders", status_code=201)
def create_general_order(body: dict[str, Any], user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: general.create_order(s, body, user.email))


@router.post("/projects/{code}/orders", status_code=201)
def create_order(code: str, body: dict[str, Any], user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: proc.create_order(s, code, body, user.email))


@router.get("/orders/{oid}")
def get_order(oid: UUID, user: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    out = _run(lambda: proc.order(s, oid, user.email))
    if out["status"] in ("approved", "closed"):
        out["rating"] = ratings.order_rating(s, oid, proc._receipt_state(s, proc._get_order(s, oid)))
    if out["status"] == "draft":
        out["materials"] = proc.materials(s, out["project"], exclude_order=oid) if out["project"] else []
        out["vendors"] = [v for v in proc.vendors(s) if v["approved"]]
    return out


@router.put("/orders/{oid}")
def update_order(oid: UUID, body: dict[str, Any], user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: proc.update_order(s, oid, body, user.email))


@router.post("/orders/{oid}/submit")
def submit_order(oid: UUID, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: proc.submit_order(s, oid, user.email))


@router.post("/orders/{oid}/decision")
def decide_order(oid: UUID, body: DecisionIn, user: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: proc.decide_order(s, oid, user.email, body.approve, body.note))


class RatingIn(BaseModel):
    score: int = Field(ge=1, le=5)
    note: str = Field(default="", max_length=500)


@router.post("/orders/{oid}/rating", status_code=201)
def rate_order(oid: UUID, body: RatingIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    _run(lambda: ratings.rate_order(s, oid, user.email, body.score, body.note))
    out = proc.order(s, oid, user.email)
    out["rating"] = ratings.order_rating(s, oid, proc._receipt_state(s, proc._get_order(s, oid)))
    return out


class CloseIn(BaseModel):
    reason: str = Field(default="", max_length=500)


@router.post("/orders/{oid}/close")
def close_order(oid: UUID, body: CloseIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: proc.close_order(s, oid, user.email, body.reason))


@router.post("/orders/{oid}/cancel")
def cancel_order(oid: UUID, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: proc.cancel_order(s, oid, user.email))


@router.get("/orders/{oid}/print")
def print_order(oid: UUID, user: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    out = _run(lambda: proc.order(s, oid, user.email))
    if out["status"] != "approved":
        raise HTTPException(409, "A purchase order is printed once it is approved.")
    return out


# ---- settings: who approves purchase orders (a business rule: the CEO approves changes) ------------------

@router.get("/policy")
def get_policy(_: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    p = proc.policy(s)
    return {**p, "describe": proc.describe_policy(p), "pending": approval_store.pending(s, "procurement"),
            "default_terms": proc.DEFAULT_TERMS}


@router.put("/policy")
def put_policy(body: dict[str, Any], admin: Principal = Depends(require_admin), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    value = _run(lambda: proc.clean_policy(body))
    summary = proc.describe_policy(value) + f"; GST {value['gst_rate']}% by default"
    return approval_store.apply_or_propose(s, admin, "procurement", value, summary, proc.save_policy)


# ---- goods received, stock and issues, three-way match ----------------------------------------------------

def _poster(s: Session, user: Principal) -> Any:
    from .finance import _poster as finance_poster
    return finance_poster(s, user)


def _can_receive(ctx: UserContext = Depends(user_context), _: Principal = Depends(signed_in)) -> Principal:
    """Goods are received by Purchase or the site team."""
    if not (access.allows(ctx.levels, "supply", "edit") or access.allows(ctx.levels, "projects", "edit")):
        raise HTTPException(403, "Recording goods received needs Edit access to Procurement & supply or to Project execution.")
    return ctx.principal


FIN_EDIT = require_access("finance", "edit")


@router.get("/orders/{oid}/receiving")
def receiving(oid: UUID, user: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: stores.order_detail(s, oid, user.email))


@router.post("/orders/{oid}/receipts", status_code=201)
def receive(oid: UUID, body: dict[str, Any], user: Principal = Depends(_can_receive), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: stores.record_receipt(s, _poster(s, user), oid, body, user.email))


@router.get("/receipts")
def list_receipts(project: str | None = None, _: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    return stores.receipts(s, project=project)


@router.get("/receipts/{gid}")
def get_receipt(gid: UUID, _: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: stores.receipt(s, gid))


@router.get("/stock")
def stock(_: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import challans as _ch
    return {"challan_of": _ch.by_ref(s), "store": stores.store_stock(s), "issues": stores.issues(s), "receipts": stores.receipts(s),
            "projects": [{"code": r.code, "name": r.name} for r in s.execute(text("SELECT code, name FROM projects WHERE stage <> 'handed_over' ORDER BY code"))]}


@router.get("/projects/{code}/site")
def site(code: str, _: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return {"at_site": stores.at_site(s, code), "receipts": stores.receipts(s, project=code), "issues": stores.issues(s, project=code)}


@router.post("/issues", status_code=201)
def issue(body: dict[str, Any], user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: stores.issue(s, _poster(s, user), body, user.email))


@router.post("/orders/{oid}/bills/check")
def check_bill(oid: UUID, body: dict[str, Any], _: Principal = Depends(FIN_EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: stores.check_bill(s, oid, body))


@router.post("/orders/{oid}/bills", status_code=201)
def match_bill(oid: UUID, body: dict[str, Any], user: Principal = Depends(FIN_EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: stores.match_bill(s, _poster(s, user), oid, body, user.email))


@router.get("/bills")
def list_bills(status: str | None = None, user: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    acting, who = stores._releaser(s, user.email)
    return {"bills": stores.matches(s, user.email, status=status), "releaser": who, "can_release": bool(acting)}


class NoteIn(BaseModel):
    note: str = Field(default="", max_length=500)


@router.post("/bills/{mid}/release")
def release_bill(mid: UUID, body: NoteIn, user: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: stores.release(s, _poster(s, user), mid, user.email, body.note))


@router.post("/bills/{mid}/cancel")
def cancel_bill(mid: UUID, body: NoteIn, user: Principal = Depends(signed_in), ctx: UserContext = Depends(user_context),
                s: Session = Depends(tenant_db)) -> dict[str, Any]:
    if not (access.allows(ctx.levels, "supply", "edit") or access.allows(ctx.levels, "finance", "edit")):
        raise HTTPException(403, "Cancelling a held bill needs Edit access to Procurement & supply or Finance.")
    return _run(lambda: stores.cancel(s, mid, user.email, body.note))


# ---- registers, ledgers and monthly checks ----------------------------------------------------------------------

FIN_VIEW = require_access("finance", "view")


@router.get("/receipt-register")
def receipt_register(date_from: str | None = None, date_to: str | None = None, vendor: str | None = None, project: str | None = None,
                     location: str | None = None, rejected: bool = False, unbilled: bool = False,
                     _: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    rows = stores.receipt_register(s, {"from": date_from, "to": date_to, "vendor": vendor, "project": project, "location": location,
                                       "rejected": rejected, "unbilled": unbilled})
    return {"receipts": rows, "vendors": [{"id": str(r.id), "name": r.name} for r in s.execute(text("SELECT id, name FROM vendors ORDER BY name"))],
            "projects": [{"code": r.code, "name": r.name} for r in s.execute(text("SELECT code, name FROM projects ORDER BY code"))]}


@router.get("/receipts/{gid}/detail")
def receipt_detail(gid: UUID, _: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: stores.receipt_detail(s, gid))


@router.get("/serials")
def serials(q: str, _: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    return _run(lambda: stores.serial_lookup(s, q))


@router.get("/stock-card")
def stock_card(item: str, location: str = "STORE", date_from: str | None = None, date_to: str | None = None,
               _: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return _run(lambda: stores.stock_card(s, item, location, date_from, date_to))


@router.get("/stock-summary")
def stock_summary(date_from: str | None = None, date_to: str | None = None, location: str | None = None,
                  _: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return {"rows": stores.stock_summary(s, date_from, date_to, location),
            "locations": ["STORE"] + [r.location for r in s.execute(text("SELECT DISTINCT location FROM stock_moves WHERE location <> 'STORE' ORDER BY 1"))]}


@router.get("/checks")
def checks(as_of: str | None = None, _: Principal = Depends(FIN_VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    return {"stock": stores.stock_check(s), "grni": stores.grni_ageing(s, as_of)}


# ---- stock control: material requests, consumption at site, counts, reorder, reconciliation, valuation --------------

def _site_or_store(ctx: UserContext = Depends(user_context), _: Principal = Depends(signed_in)) -> Principal:
    """The site team (Project execution) or Purchase and the store (Procurement & supply)."""
    if not (access.allows(ctx.levels, "supply", "edit") or access.allows(ctx.levels, "projects", "edit")):
        raise HTTPException(403, "This needs Edit access to Procurement & supply or to Project execution.")
    return ctx.principal


class IssueRequestIn(BaseModel):
    project: str = Field(max_length=40)
    needed_by: str | None = Field(default=None, max_length=10)
    reason: str = Field(default="", max_length=500)
    lines: list[dict[str, Any]] = Field(default_factory=list, max_length=100)


class IssueDecisionIn(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=500)


@router.get("/issue-requests")
def issue_requests(project: str | None = None, user: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import stockctl
    out = stockctl.requests(s, user.email, project)
    out["projects"] = [{"code": r.code, "name": r.name} for r in s.execute(text("SELECT code, name FROM projects WHERE stage <> 'handed_over' ORDER BY code"))]
    return out


@router.post("/issue-requests", status_code=201)
def raise_issue_request(body: IssueRequestIn, user: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import stockctl
    return _run(lambda: stockctl.raise_request(s, body.model_dump(), user.email))


@router.get("/issue-requests/{rid}")
def issue_request(rid: UUID, user: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import stockctl
    return _run(lambda: stockctl.request_detail(s, rid, user.email))


@router.post("/issue-requests/{rid}/decision")
def decide_issue_request(rid: UUID, body: IssueDecisionIn, user: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import stockctl
    return _run(lambda: stockctl.decide(s, rid, body.approve, body.note, user.email))


@router.post("/issue-requests/{rid}/withdraw")
def withdraw_issue_request(rid: UUID, user: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import stockctl
    return _run(lambda: stockctl.withdraw(s, rid, user.email))


@router.post("/issue-requests/{rid}/close")
def close_issue_request(rid: UUID, body: NoteIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import stockctl
    return _run(lambda: stockctl.close(s, rid, body.note, user.email))


@router.get("/sites")
def sites(_: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    from ..supply import stockctl
    return stockctl.sites(s)


@router.get("/projects/{code}/site-stock")
def site_stock(code: str, date_from: str | None = None, date_to: str | None = None, _: Principal = Depends(_can_see_project),
               s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import challans, stockctl
    def run() -> dict[str, Any]:
        rec = stockctl.reconciliation(s, code, date_from, date_to)
        return {**rec, "consumptions": stockctl.consumptions(s, code), "sheet": stockctl.count_sheet(s, code),
                "moves": stockctl.site_moves(s, code), "serials": stockctl._serials_here(s, code),
                "challan_of": challans.by_ref(s),
                "requests": stockctl.requests(s, "", code)["requests"]}
    return _run(run)


@router.post("/projects/{code}/consumption", status_code=201)
def record_consumption(code: str, body: dict[str, Any], user: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import stockctl
    return _run(lambda: stockctl.record_consumption(s, code, body, user.email))


@router.post("/projects/{code}/returns", status_code=201)
def return_to_store(code: str, body: dict[str, Any], user: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import stockctl
    return _run(lambda: stockctl.move_from_site(s, _poster(s, user), code, body, user.email, None))


@router.post("/projects/{code}/transfers", status_code=201)
def transfer_to_site(code: str, body: dict[str, Any], user: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import stockctl
    return _run(lambda: stockctl.move_from_site(s, _poster(s, user), code, body, user.email, str(body.get("to_project") or "")))


@router.get("/counts/sheet")
def count_sheet(location: str = "STORE", _: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    from ..supply import stockctl
    return _run(lambda: stockctl.count_sheet(s, location))


@router.get("/counts")
def list_counts(location: str | None = None, _: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    from ..supply import stockctl
    return stockctl.counts(s, location)


@router.post("/counts", status_code=201)
def record_count(body: dict[str, Any], user: Principal = Depends(_site_or_store), ctx: UserContext = Depends(user_context),
                 s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import stockctl
    loc = str(body.get("location") or "STORE")
    if loc == "STORE" and not access.allows(ctx.levels, "supply", "edit"):
        raise HTTPException(403, "Counting the store needs Edit access to Procurement & supply.")
    return _run(lambda: stockctl.record_count(s, _poster(s, user), loc, body, user.email))


@router.get("/stock-control")
def stock_control(date_from: str | None = None, date_to: str | None = None, as_of: str | None = None,
                  _: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import stockctl
    return _run(lambda: {"reorder": stockctl.below_reorder(s), "valuation": stockctl.valuation(s, as_of),
                         "store": stockctl.reconciliation(s, "STORE", date_from, date_to), "sites": stockctl.sites(s)})


# ---- work orders: services and subcontracted work, paid on measured work -----------------------------------------

def _site_team(ctx: UserContext = Depends(user_context), _: Principal = Depends(signed_in)) -> Principal:
    """Work is measured and certified by the project team or by Purchase."""
    if not (access.allows(ctx.levels, "supply", "edit") or access.allows(ctx.levels, "projects", "edit")):
        raise HTTPException(403, "Measuring and certifying work needs Edit access to Procurement & supply or to Project execution.")
    return ctx.principal


class WorkOrderIn(BaseModel):
    title: str = Field(default="", max_length=160)
    scope: str = Field(default="", max_length=4000)
    vendor_id: str = Field(default="", max_length=40)
    lines: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    gst_rate: str | None = Field(default=None, max_length=6)
    retention_pct: str | None = Field(default=None, max_length=6)
    tds_nature: str | None = Field(default=None, max_length=40)
    start_on: str | None = Field(default=None, max_length=10)
    finish_on: str | None = Field(default=None, max_length=10)
    terms: str = Field(default="", max_length=2000)


@router.get("/work-orders")
def work_orders(project: str | None = None, _: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    from ..supply import workorders
    return _run(lambda: workorders.listing(s, project))


@router.post("/projects/{code}/work-orders", status_code=201)
def create_work_order(code: str, body: WorkOrderIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import workorders
    return _run(lambda: workorders.create(s, code, body.model_dump(), user.email))


@router.get("/work-orders/{wid}")
def work_order(wid: str, user: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import workorders
    return _run(lambda: workorders.detail(s, wid, user.email))


@router.put("/work-orders/{wid}")
def update_work_order(wid: str, body: WorkOrderIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import workorders
    return _run(lambda: workorders.update(s, wid, body.model_dump(), user.email))


@router.post("/work-orders/{wid}/submit")
def submit_work_order(wid: str, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import workorders
    return _run(lambda: workorders.submit(s, wid, user.email))


@router.post("/work-orders/{wid}/cancel")
def cancel_work_order(wid: str, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import workorders
    return _run(lambda: workorders.cancel(s, wid, user.email))


class WODecisionIn(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=1000)


@router.post("/work-orders/{wid}/decision")
def decide_work_order(wid: str, body: WODecisionIn, user: Principal = Depends(signed_in), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import workorders
    return _run(lambda: workorders.decide(s, wid, user.email, body.approve, body.note))


class WOCloseIn(BaseModel):
    reason: str = Field(default="", max_length=500)


@router.post("/work-orders/{wid}/close")
def close_work_order(wid: str, body: WOCloseIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import workorders
    return _run(lambda: workorders.close(s, wid, user.email, body.reason))


class MeasureIn(BaseModel):
    measured_on: str | None = Field(default=None, max_length=10)
    lines: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    note: str = Field(default="", max_length=500)


@router.post("/work-orders/{wid}/measurements", status_code=201)
def measure_work(wid: str, body: MeasureIn, user: Principal = Depends(_site_team), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import workorders
    return _run(lambda: workorders.measure(s, wid, body.model_dump(), user.email))


@router.post("/measurements/{mid}/decision")
def certify_work(mid: str, body: WODecisionIn, user: Principal = Depends(_site_team), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import workorders
    return _run(lambda: workorders.certify(s, mid, user.email, body.approve, body.note))


class WOBillIn(BaseModel):
    measurement_ids: list[str] = Field(default_factory=list, max_length=50)
    reference: str = Field(default="", max_length=60)
    bill_date: str | None = Field(default=None, max_length=10)
    taxable: str | None = Field(default=None, max_length=20)


@router.post("/work-orders/{wid}/bills", status_code=201)
def bill_work(wid: str, body: WOBillIn, user: Principal = Depends(FIN_EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import workorders
    return _run(lambda: workorders.bill(s, _poster(s, user), wid, body.model_dump(), user.email))


class RetentionIn(BaseModel):
    note: str = Field(default="", max_length=300)


@router.post("/work-orders/{wid}/release-retention")
def release_retention(wid: str, body: RetentionIn, user: Principal = Depends(FIN_EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import workorders
    return _run(lambda: workorders.release_retention(s, _poster(s, user), wid, user.email, body.note))


class FromTemplateIn(BaseModel):
    template_id: str = Field(max_length=40)
    capacity: str = Field(max_length=20)


@router.post("/projects/{code}/materials/from-template")
def materials_from_template(code: str, body: FromTemplateIn, user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    """Start the materials list of a project with no design from a bill of materials template."""
    def go() -> dict[str, Any]:
        proc.start_from_template(s, code, body.template_id, body.capacity, user.email)
        return project(code, user, s)
    return _run(go)



# ---- file formats learned from samples -------------------------------------------------------------------------

async def _upload(file: UploadFile) -> bytes:
    data = await file.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "The file is larger than 10 MB.")
    return data


def _xlsx_bytes(data: bytes, name: str) -> Response:
    safe = "".join(c if c.isalnum() or c in " -_." else "_" for c in name)[:80]
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{safe}.xlsx"'})


@router.get("/formats")
def list_formats(purpose: str | None = None, _: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import formats
    return {"catalog": formats.catalog(), "formats": formats.templates(s, purpose)}


@router.post("/formats/learn")
async def learn_format(purpose: str, file: UploadFile, _: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import formats
    data = await _upload(file)
    return _run(lambda: formats.learn(s, purpose, data, file.filename or ""))


@router.post("/formats", status_code=201)
def save_format(body: dict[str, Any], user: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import formats
    return _run(lambda: formats.save(s, body, user.email))


@router.put("/formats/{tid}")
def update_format(tid: UUID, body: dict[str, Any], user: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import formats
    return _run(lambda: formats.save(s, body, user.email, tid))


@router.delete("/formats/{tid}", status_code=204)
def delete_format(tid: UUID, _: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> Response:
    from ..supply import formats
    _run(lambda: formats.delete(s, tid))
    return Response(status_code=204)


# ---- solar records: DCR, flash data, as-built, warranty -------------------------------------------------------

@router.get("/solar/projects/{code}")
def solar_project(code: str, _: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    return _run(lambda: solar.project_summary(s, code))


@router.put("/solar/projects/{code}")
def set_solar_project(code: str, body: dict[str, Any], _: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    return _run(lambda: solar.set_project(s, code, body))


@router.get("/solar/projects/{code}/dcr")
def dcr_report(code: str, _: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    return _run(lambda: solar.dcr_report(s, code))


@router.get("/solar/projects/{code}/dcr.xlsx")
def dcr_report_file(code: str, format: str | None = None, _: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> Response:
    from ..supply import formats, solar
    def go() -> Response:
        rep = solar.dcr_report(s, code)
        return _xlsx_bytes(formats.to_xlsx(s, "dcr_report", rep["rows"], format), f"{code} DCR serials")
    return _run(go)


@router.get("/solar/dcr-declarations")
def dcr_declarations(_: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    from ..supply import solar
    return solar.declarations(s)


@router.post("/solar/dcr-declarations", status_code=201)
def add_dcr_declaration(body: dict[str, Any], user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    return _run(lambda: solar.record_declaration(s, body, user.email))


@router.post("/solar/dcr-import")
async def import_dcr(file: UploadFile, apply: bool = False, format: str | None = None, cert_no: str = Form(""), cert_date: str = Form(""),
                     module_maker: str = Form(""), cell_maker: str = Form(""), invoice_no: str = Form(""),
                     user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    data = await _upload(file)
    defaults = {"cert_no": cert_no.strip(), "cert_date": cert_date or None, "module_maker": module_maker, "cell_maker": cell_maker,
                "invoice_no": invoice_no}
    return _run(lambda: solar.import_declarations(s, data, file.filename or "", format, defaults, apply, user.email))


@router.post("/solar/flash-import")
async def import_flash(file: UploadFile, apply: bool = False, format: str | None = None, user: Principal = Depends(EDIT),
                       s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    data = await _upload(file)
    return _run(lambda: solar.import_flash(s, data, file.filename or "", format, apply, user.email))


@router.get("/solar/projects/{code}/asbuilt")
def asbuilt(code: str, _: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    return _run(lambda: solar.layout(s, code))


@router.post("/solar/projects/{code}/asbuilt/layout")
def asbuilt_layout(code: str, body: dict[str, Any], _: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    return _run(lambda: solar.generate(s, code, body))


@router.put("/solar/projects/{code}/asbuilt/strings/{sid}")
def asbuilt_string(code: str, sid: str, body: dict[str, Any], _: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    return _run(lambda: solar.set_string(s, code, sid, body))


@router.post("/solar/projects/{code}/asbuilt/modules", status_code=201)
def asbuilt_place(code: str, body: dict[str, Any], user: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    return _run(lambda: solar.place_modules(s, code, body, user.email))


@router.delete("/solar/projects/{code}/asbuilt/strings/{sid}/positions/{position}")
def asbuilt_remove(code: str, sid: str, position: int, _: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    return _run(lambda: solar.remove_module(s, code, sid, position))


@router.post("/solar/projects/{code}/asbuilt/inverters", status_code=201)
def asbuilt_inverter(code: str, body: dict[str, Any], user: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    return _run(lambda: solar.place_inverter(s, code, body, user.email))


@router.get("/solar/projects/{code}/asbuilt.xlsx")
def asbuilt_file(code: str, format: str | None = None, _: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> Response:
    from ..supply import formats, solar
    return _run(lambda: _xlsx_bytes(formats.to_xlsx(s, "asbuilt", solar.asbuilt_rows(s, code), format), f"{code} as-built"))


@router.get("/solar/warranty")
def warranty(project: str | None = None, status: str | None = None, _: Principal = Depends(_can_see_project),
             s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    return {**solar.register(s, project, status), "claims": solar.claims(s), "statuses": solar.CLAIM_STATUS}


@router.get("/solar/warranty.xlsx")
def warranty_file(project: str | None = None, status: str | None = None, format: str | None = None,
                  _: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> Response:
    from ..supply import formats, solar
    return _run(lambda: _xlsx_bytes(formats.to_xlsx(s, "warranty_register", solar.register(s, project, status)["rows"], format),
                                    f"Warranty register{' ' + project if project else ''}"))


@router.get("/solar/serials/{serial}")
def serial_card(serial: str, _: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    return _run(lambda: solar.serial_card(s, serial))


@router.post("/solar/claims", status_code=201)
def raise_claim(body: dict[str, Any], user: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    return _run(lambda: solar.raise_claim(s, body, user.email))


@router.post("/solar/claims/{cid}")
def update_claim(cid: str, body: dict[str, Any], user: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import solar
    return _run(lambda: solar.update_claim(s, cid, body, user.email))



# ---- delivery challans and e-way bills -------------------------------------------------------------------------

@router.get("/challans")
def list_challans(project: str | None = None, _: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import challans
    return {"challans": challans.challans(s, project), "settings": challans.settings(s)}


@router.put("/challans/settings")
def save_challan_settings(body: dict[str, Any], user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import challans
    return _run(lambda: challans.save_settings(s, body, user.email))


@router.get("/projects/{code}/site-address")
def site_address(code: str, _: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import challans
    return _run(lambda: challans.site(s, code))


@router.put("/projects/{code}/site-address")
def save_site_address(code: str, body: dict[str, Any], _: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import challans
    return _run(lambda: challans.set_site(s, code, body))


@router.post("/challans", status_code=201)
def make_challan(body: dict[str, Any], user: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import challans
    return _run(lambda: challans.create(s, body, user.email))


@router.post("/challans/ewb-file")
def ewb_file(body: dict[str, Any], _: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> Response:
    import json

    from ..supply import challans
    ids = [str(x) for x in body.get("ids") or []][:100]
    data = _run(lambda: challans.ewb_file(s, ids))
    return Response(json.dumps(data, indent=1), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="e-way bills.json"'})


@router.get("/challans/{cid}")
def challan(cid: UUID, _: Principal = Depends(_can_see_project), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import challans
    return _run(lambda: challans.detail(s, str(cid)))


@router.put("/challans/{cid}")
def update_challan(cid: UUID, body: dict[str, Any], user: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import challans
    return _run(lambda: challans.update(s, str(cid), body, user.email))


@router.post("/challans/{cid}/ewb")
def record_ewb(cid: UUID, body: dict[str, Any], user: Principal = Depends(_site_or_store), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    from ..supply import challans
    return _run(lambda: challans.record_ewb(s, str(cid), body, user.email))
