"""A project's documents in one place.

The project's own documents (drawings, agreements, approvals, test reports, warranties, manuals, KYC, handover) are kept
with versions: a new version is shown in place of the one before it, and earlier versions stay readable. Files attached
elsewhere that belong to the project - the electricity bill and site photos from the lead, opportunity and survey, goods
receipt challans and photos, the customer's signed change orders - are listed beside them, for whoever may see them.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..platform import files
from ..platform.access import allows


def _label(category: str) -> str:
    return str(files.CATEGORIES.get(category, {}).get("label", category))


def _file(r: Any, names: dict[str, str]) -> dict[str, Any]:
    return {"id": str(r.id), "category": r.category, "category_label": _label(r.category), "filename": r.filename,
            "title": r.title or r.filename, "note": r.note, "version": r.version, "content_type": r.content_type,
            "size_bytes": r.size_bytes, "uploaded_by": names.get(r.uploaded_by, r.uploaded_by), "uploaded_by_email": r.uploaded_by,
            "uploaded_at": r.uploaded_at.isoformat()}


def project_documents(s: Session, code: str, levels: dict[str, str]) -> dict[str, Any]:
    p = s.execute(text("SELECT p.id, p.code, p.quotation_id, q.opportunity_id FROM projects p LEFT JOIN quotations q ON q.id = p.quotation_id "
                       "WHERE p.code = :c"), {"c": code}).first()
    if not p:
        raise LookupError("Project not found.")
    names = {r.email: r.full_name for r in s.execute(text("SELECT email, full_name FROM users"))}
    rows = s.execute(text(
        "SELECT a.* FROM record_attachments a WHERE a.entity_type = 'project' AND a.entity_id = :i AND a.deleted_at IS NULL "
        "ORDER BY a.uploaded_at"), {"i": p.id}).all()
    by_id = {r.id: r for r in rows}
    successor = {r.replaces: r.id for r in rows if r.replaces}
    docs = []
    for r in rows:
        if r.id in successor:
            continue                                   # an earlier version: listed under its latest
        chain, cur = [], r
        while cur.replaces and cur.replaces in by_id:
            cur = by_id[cur.replaces]
            chain.append(_file(cur, names))
        docs.append({**_file(r, names), "earlier": chain})
    docs.sort(key=lambda d: (list(files.CATEGORIES).index(d["category"]) if d["category"] in files.CATEGORIES else 99, d["title"].lower()))

    # Files attached elsewhere that belong to this project, each shown only to people who may open it.
    sources: list[tuple[str, str, str, list[tuple[Any, str, str]]]] = []
    if p.opportunity_id and allows(levels, "acquisition", "view"):
        opp = s.execute(text("SELECT id, title FROM opportunities WHERE id = :o"), {"o": p.opportunity_id}).first()
        lead = s.execute(text("SELECT id FROM leads WHERE opportunity_id = :o"), {"o": p.opportunity_id}).first()
        refs = [(opp.id, f"Opportunity: {opp.title}", f"/app/crm/opportunities/{opp.id}")] if opp else []
        if lead:
            refs.append((lead.id, "Lead", f"/app/crm/leads/{lead.id}"))
        sources.append(("lead_opp", "acquisition", "", refs))
    if p.opportunity_id and allows(levels, "engineering", "view"):
        refs = [(v.id, f"Survey {v.number}", f"/app/engineering/surveys/{v.id}")
                for v in s.execute(text("SELECT id, number FROM site_surveys WHERE opportunity_id = :o"), {"o": p.opportunity_id})]
        sources.append(("survey", "engineering", "", refs))
    if allows(levels, "supply", "view"):
        refs = [(g.id, f"Goods receipt {g.number}", f"/app/procurement/receipts/{g.id}")
                for g in s.execute(text("SELECT id, number FROM goods_receipts WHERE project_code = :c"), {"c": code})]
        sources.append(("goods_receipt", "supply", "", refs))
    refs = [(c.id, f"Change order {c.number}", f"/app/projects/{code}/changes/{c.id}")
            for c in s.execute(text("SELECT id, number FROM change_orders WHERE project_code = :c"), {"c": code})]
    sources.append(("change_order", "projects", "", refs))
    related = []
    for _, _, _, refs in sources:
        if not refs:
            continue
        where = {str(i): (label, link) for i, label, link in refs}
        for r in s.execute(text("SELECT * FROM record_attachments WHERE entity_id = ANY(CAST(:ids AS uuid[])) AND deleted_at IS NULL "
                                "ORDER BY uploaded_at"), {"ids": [str(i) for i, _, _ in refs]}):
            label, link = where[str(r.entity_id)]
            related.append({**_file(r, names), "source": label, "source_link": link})
    return {"project": code, "project_id": str(p.id), "documents": docs, "related": related,
            "categories": [{"key": k, "label": str(v["label"]), "types": list(v["types"]), "max_mb": int(v["max_bytes"]) // files.MB}  # type: ignore[call-overload]
                           for k, v in files.CATEGORIES.items() if "project" in v.get("for", ())]}  # type: ignore[operator]
