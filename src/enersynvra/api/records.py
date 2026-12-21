"""Comments, change log and file attachments on leads and opportunities.

An opportunity also shows the comments and files of the lead it was qualified
from, so the electricity bill and site photos captured at enquiry stay with the deal.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal
from uuid import UUID

import jwt
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..platform import db, files
from ..platform.auth import Principal
from ..platform.config import settings
from ..platform.access import MODULE_LABELS, allows
from .deps import UserContext, require_access, signed_in, tenant_db, user_context

router = APIRouter(prefix="/api", tags=["records"])
Entity = Literal["lead", "opportunity", "survey", "vendor", "goods_receipt", "change_order", "project"]
# Which module's access governs a record's comments and files.
ENTITY_MODULE = {"lead": "acquisition", "opportunity": "acquisition", "survey": "engineering", "vendor": "supply", "goods_receipt": "supply",
                 "change_order": "projects", "project": "projects"}
ENTITY_TABLE = {"lead": "leads", "opportunity": "opportunities", "survey": "site_surveys", "vendor": "vendors",
                "goods_receipt": "goods_receipts", "change_order": "change_orders",
                "project": "projects"}


def _check(ctx: UserContext, entity: str, minimum: str) -> Principal:
    module = ENTITY_MODULE[entity]
    if not allows(ctx.levels, module, minimum):
        raise HTTPException(403, f"You do not have access to {'see' if minimum == 'view' else 'change'} "
                                 f"{MODULE_LABELS[module]}. Ask your administrator.")
    return ctx.principal


def entity_access(minimum: str):  # type: ignore[no-untyped-def]
    """Access to a record's comments and files follows the module the record belongs to."""
    def dep(entity: Entity, ctx: UserContext = Depends(user_context), _: Principal = Depends(signed_in)) -> Principal:
        return _check(ctx, entity, minimum)
    return dep


VIEW = entity_access("view")
EDIT = entity_access("edit")
LINK_TTL = timedelta(minutes=10)
# How a salesperson reached the customer; recorded on every contact entry.
CONTACT_CHANNELS = {"call": "Phone call", "visit": "Site visit", "meeting": "Meeting", "whatsapp": "WhatsApp", "email": "Email"}


def _require_entity(s: Session, entity: str, entity_id: UUID) -> None:
    table = ENTITY_TABLE[entity]
    if not s.execute(text(f"SELECT 1 FROM {table} WHERE id = :i"), {"i": entity_id}).first():  # RLS hides other tenants
        raise HTTPException(404, {"lead": "Lead", "opportunity": "Opportunity", "survey": "Site survey", "vendor": "Vendor", "goods_receipt": "Goods receipt",
                                 "change_order": "Change order", "project": "Project"}[entity] + " not found.")


def _sources(s: Session, entity: str, entity_id: UUID) -> list[tuple[str, UUID]]:
    """The record itself, plus the lead an opportunity came from."""
    out: list[tuple[str, UUID]] = [(entity, entity_id)]
    if entity == "opportunity":
        lead = s.execute(text("SELECT id FROM leads WHERE opportunity_id = :o"), {"o": entity_id}).scalar_one_or_none()
        if lead:
            out.append(("lead", lead))
    return out


def log_activity(s: Session, entity: str, entity_id: UUID, kind: str, body: str, user: Principal,
                 channel: str | None = None, follow_up_on: date | None = None) -> None:
    s.execute(text(
        "INSERT INTO record_comments (tenant_id, entity_type, entity_id, kind, body, author, author_name, contact_channel, follow_up_on) "
        "VALUES (current_setting('app.tenant_id')::uuid, :e, :i, :k, :b, :a, :n, :c, :f)"),
        {"e": entity, "i": entity_id, "k": kind, "b": body, "a": user.email, "n": user.full_name, "c": channel, "f": follow_up_on})


# ---- comments and activity -------------------------------------------------------------------

class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


@router.get("/records/{entity}/{entity_id}/activity")
def activity(entity: Entity, entity_id: UUID, _: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    _require_entity(s, entity, entity_id)
    out = []
    for src_type, src_id in _sources(s, entity, entity_id):
        for r in s.execute(text(
            "SELECT id, kind, body, author, author_name, created_at, contact_channel, follow_up_on FROM record_comments "
            "WHERE entity_type = :e AND entity_id = :i"), {"e": src_type, "i": src_id}):
            out.append({"id": str(r[0]), "kind": r[1], "body": r[2], "author": r[3], "author_name": r[4],
                        "created_at": r[5].isoformat(), "from_lead": src_type != entity,
                        "channel": r[6], "channel_label": CONTACT_CHANNELS.get(r[6] or ""),
                        "follow_up_on": r[7].isoformat() if r[7] else None})
    return sorted(out, key=lambda x: x["created_at"], reverse=True)


@router.post("/records/{entity}/{entity_id}/comments", status_code=201)
def add_comment(entity: Entity, entity_id: UUID, body: CommentIn, user: Principal = Depends(VIEW),
                s: Session = Depends(tenant_db)) -> dict[str, str]:
    _require_entity(s, entity, entity_id)
    if not body.body.strip():
        raise HTTPException(422, "Write a comment first.")
    log_activity(s, entity, entity_id, "comment", body.body.strip(), user)
    return {"status": "added"}


# ---- attachments ----------------------------------------------------------------------------

def _attachment_json(r: Any, from_lead: bool) -> dict[str, Any]:
    return {"id": str(r[0]), "category": r[1], "category_label": files.CATEGORIES[r[1]]["label"], "filename": r[2],
            "content_type": r[3], "size_bytes": r[4], "uploaded_by": r[5], "uploaded_at": r[6].isoformat(),
            "from_lead": from_lead}


@router.get("/files/categories")
def categories(_: Principal = Depends(signed_in)) -> list[dict[str, Any]]:
    return [{"key": k, "label": v["label"], "types": list(v["types"]), "max_mb": int(v["max_bytes"]) // files.MB,  # type: ignore[call-overload]
             "for": list(v.get("for", files.RECORD_ENTITIES)) if k != "other" else [*files.RECORD_ENTITIES, "vendor", "goods_receipt", "change_order", "project"]}  # type: ignore[call-overload]
            for k, v in files.CATEGORIES.items()]


@router.get("/records/{entity}/{entity_id}/attachments")
def list_attachments(entity: Entity, entity_id: UUID, _: Principal = Depends(VIEW), s: Session = Depends(tenant_db)) -> list[dict[str, Any]]:
    _require_entity(s, entity, entity_id)
    out = []
    for src_type, src_id in _sources(s, entity, entity_id):
        for r in s.execute(text(
            "SELECT id, category, filename, content_type, size_bytes, uploaded_by, uploaded_at FROM record_attachments "
            "WHERE entity_type = :e AND entity_id = :i AND deleted_at IS NULL ORDER BY uploaded_at DESC"),
                {"e": src_type, "i": src_id}):
            out.append(_attachment_json(r, src_type != entity))
    return out


@router.post("/records/{entity}/{entity_id}/attachments", status_code=201)
def upload(entity: Entity, entity_id: UUID, category: str = Form(...), file: UploadFile = File(...),
           title: str = Form(""), note: str = Form(""), replaces: UUID | None = Form(None),
           user: Principal = Depends(EDIT), s: Session = Depends(tenant_db)) -> dict[str, Any]:
    _require_entity(s, entity, entity_id)
    if not files.allowed_for(category, entity):
        raise HTTPException(422, "Choose what kind of file this is from the list.")
    name = (file.filename or "file").replace("/", "_").replace("\\", "_")[:200]
    version = 1
    doc_title: str | None = " ".join(title.split())[:160] or None
    if replaces is not None:
        # A new version of a document: same record and kind, and it must be the latest version.
        old = s.execute(text("SELECT id, category, title, filename, version FROM record_attachments WHERE id = :i AND entity_type = :e "
                             "AND entity_id = :r AND deleted_at IS NULL"), {"i": replaces, "e": entity, "r": entity_id}).first()
        if not old:
            raise HTTPException(404, "The document to replace was not found on this record.")
        if s.execute(text("SELECT 1 FROM record_attachments WHERE replaces = :i AND deleted_at IS NULL"), {"i": replaces}).first():
            raise HTTPException(409, "A newer version of this document already exists. Upload against the latest one.")
        category, version, doc_title = old.category, old.version + 1, old.title or old.filename
    try:
        stored = files.save(file.file, user.tenant_id, category)
    except files.FileRejected as err:
        raise HTTPException(422, str(err)) from None
    row = s.execute(text(
        "INSERT INTO record_attachments (tenant_id, entity_type, entity_id, category, filename, content_type, size_bytes, "
        "sha256, storage_key, uploaded_by, title, note, version, replaces) VALUES (current_setting('app.tenant_id')::uuid, :e, :i, :c, :f, "
        ":ct, :sz, :h, :k, :by, :t, :n, :v, :rp) "
        "RETURNING id, category, filename, content_type, size_bytes, uploaded_by, uploaded_at"),
        {"e": entity, "i": entity_id, "c": category, "f": name, "ct": stored.content_type, "sz": stored.size_bytes,
         "h": stored.sha256, "k": stored.storage_key, "by": user.email, "t": doc_title, "n": " ".join(note.split())[:500], "v": version,
         "rp": replaces}).one()
    label = str(files.CATEGORIES[category]["label"])
    label = label if label[:3].isupper() else label[0].lower() + label[1:]       # "GST certificate" keeps its capitals
    log_activity(s, entity, entity_id, "file", f"Attached {label}: {name}" + (f" (version {version} of {doc_title})" if version > 1 else ""), user)
    return _attachment_json(row, False)


@router.delete("/attachments/{attachment_id}")
def remove(attachment_id: UUID, ctx: UserContext = Depends(user_context), _: Principal = Depends(signed_in),
           s: Session = Depends(tenant_db)) -> dict[str, str]:
    r = s.execute(text("SELECT entity_type, entity_id, filename, uploaded_by FROM record_attachments "
                       "WHERE id = :i AND deleted_at IS NULL"), {"i": attachment_id}).first()
    if not r:
        raise HTTPException(404, "File not found.")
    user = _check(ctx, r[0], "edit")
    if r[3] != user.email and not allows(ctx.levels, ENTITY_MODULE[r[0]], "manage"):
        raise HTTPException(403, "Only the person who uploaded a file, or someone with Manage access, can remove it.")
    s.execute(text("UPDATE record_attachments SET deleted_at = now(), deleted_by = :u WHERE id = :i"),
              {"i": attachment_id, "u": user.email})
    log_activity(s, r[0], r[1], "file", f"Removed file: {r[2]}", user)
    return {"status": "removed"}


@router.get("/attachments/{attachment_id}/link")
def link(attachment_id: UUID, ctx: UserContext = Depends(user_context), _: Principal = Depends(signed_in),
         s: Session = Depends(tenant_db)) -> dict[str, str]:
    """A short-lived URL for viewing a file in the browser (image, video or PDF) without sending the login token."""
    kind = s.execute(text("SELECT entity_type FROM record_attachments WHERE id = :i AND deleted_at IS NULL"),
                     {"i": attachment_id}).scalar_one_or_none()
    if kind is None:
        raise HTTPException(404, "File not found.")
    user = _check(ctx, kind, "view")
    token = jwt.encode({"aid": str(attachment_id), "tid": str(user.tenant_id), "purpose": "file",
                        "exp": datetime.now(timezone.utc) + LINK_TTL}, settings.jwt_secret, algorithm="HS256")
    return {"url": f"/api/files/{attachment_id}?token={token}"}


@router.get("/files/{attachment_id}")
def download(attachment_id: UUID, token: str = Query(...), download: bool = False) -> FileResponse:
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"], options={"require": ["exp", "aid", "tid"]})
    except jwt.PyJWTError:
        raise HTTPException(403, "This file link has expired. Open the file again from EnerSynvra.") from None
    if claims.get("purpose") != "file" or claims["aid"] != str(attachment_id):
        raise HTTPException(403, "This link is not valid for this file.")
    with db.tenant_session(UUID(claims["tid"])) as s:
        r = s.execute(text("SELECT storage_key, filename, content_type FROM record_attachments "
                           "WHERE id = :i AND deleted_at IS NULL"), {"i": attachment_id}).first()
    if not r:
        raise HTTPException(404, "File not found.")
    try:
        path = files.open_file(r[0])
    except FileNotFoundError:
        raise HTTPException(404, "File not found.") from None
    return FileResponse(path, media_type=r[2], filename=r[1], content_disposition_type="attachment" if download else "inline",
                        headers={"Cache-Control": "private, max-age=600", "X-Content-Type-Options": "nosniff"})
