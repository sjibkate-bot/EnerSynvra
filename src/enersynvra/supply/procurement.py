"""Procurement: approved vendors and makes, each project's materials list, requests and purchase orders.

How it fits together:
- A project's materials list starts as the bill of materials of the design it was won on. Lines are never
  changed or removed. Material beyond the list is asked for in a request, which the Purchase head approves;
  an approved request adds its lines to the list.
- Purchase raises orders from the list: a vendor approved by the Purchase head, lines from the list with the
  make, quantity and rate edited as agreed. An order can never buy more of a line than is still left.
- Every order is approved in a chain set in Settings (Purchase head, Finance head and CEO by default), each step
  by a different person, none of them the person who raised it. Stand-ins work as they do for quotations.
- An approved order is final and counts as committed cost on the project. It is taken out of the project's
  estimate to complete, so the forecast cost does not count it twice.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..platform import approval_store, tenant_config
from ..platform import approvals as ap
from ..platform.numbering import next_number

def cat_labels(s: Session) -> dict[str, str]:
    """Item categories: the standard set plus the company's own (see items.py)."""
    from .items import labels
    return labels(s)


def _standard_labels() -> dict[str, str]:
    from .items import STANDARD
    return {k: v[0] for k, v in STANDARD.items()}
POLICY_KEY = "procurement.policy"
DEFAULT_TERMS = ("Prices are firm until delivery. Deliver with a tax invoice, delivery challan and test certificates. "
                 "Serial numbers of modules and inverters to be listed on the challan. Payment as per agreed terms after "
                 "receipt and inspection.")
DEFAULT_POLICY: dict[str, Any] = {"steps": list(ap.ORDER), "gst_rate": "18", "terms": DEFAULT_TERMS}
STATUS_LABELS = {"draft": "Draft", "pending_approval": "Waiting for approval", "approved": "Approved", "closed": "Closed",
                 "cancelled": "Cancelled"}
REQUEST_LABELS = {"pending": "Waiting for the Purchase head", "approved": "Approved", "rejected": "Returned", "withdrawn": "Withdrawn"}
CENT = Decimal("0.01")
MILLI = Decimal("0.001")


CHARGE_KINDS = {"freight": "Freight", "packing": "Packing and forwarding", "insurance": "Transit insurance",
                "loading": "Loading and unloading", "other": "Other charges"}
CHARGE_BASES = {"amount": "Amount", "percent": "% of goods value", "included": "Included in rates", "paid_by_us": "Paid by us separately"}


def clean_charges(raw: Any) -> list[dict[str, Any]]:
    """Charges on an order or a vendor's usual terms. 'Included' and 'paid by us' carry no amount on the order: the first
    means the supplier may not bill it; the second means a transporter bills us separately."""
    out: list[dict[str, Any]] = []
    for x in raw or []:
        kind = str(x.get("kind") or "")
        if kind not in CHARGE_KINDS:
            raise ProcError("Choose the kind of charge: freight, packing, insurance, loading or other.")
        basis = str(x.get("basis") or "amount")
        if basis not in CHARGE_BASES:
            raise ProcError("Choose how the charge applies: an amount, a percentage, included in rates, or paid by us.")
        label = " ".join(str(x.get("label") or "").split())[:60] or CHARGE_KINDS[kind]
        if kind == "other" and label == CHARGE_KINDS["other"] and basis in ("amount", "percent"):
            raise ProcError("Name the other charge, for example crane hire.")
        value = Decimal(0)
        if basis in ("amount", "percent"):
            value = _num(x.get("value"), f"{label}: {'amount' if basis == 'amount' else 'percentage'}", allow_zero=True)
            if basis == "percent" and value > 25:
                raise ProcError(f"{label}: {value}% of the goods value looks too high; 25% at most.")
        if any(c["kind"] == kind and c["label"].lower() == label.lower() for c in out):
            raise ProcError(f"{label} is listed twice.")
        out.append({"kind": kind, "label": label, "basis": basis, "value": f"{value.normalize():f}"})
    return out


def priced_charges(charges: list[dict[str, Any]], goods: Decimal) -> list[dict[str, Any]]:
    out = []
    for c in charges:
        v = Decimal(c["value"])
        amt = v if c["basis"] == "amount" else (goods * v / 100) if c["basis"] == "percent" else Decimal(0)
        out.append({**c, "amount": _money(amt.quantize(CENT, ROUND_HALF_UP)), "basis_label": CHARGE_BASES[c["basis"]]})
    return out


class ProcError(Exception):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.message, self.status = message, status


def _money(v: Decimal) -> str:
    return str(v.quantize(CENT, ROUND_HALF_UP))


def _qty(v: Decimal) -> str:
    q = v.quantize(MILLI, ROUND_HALF_UP).normalize()
    return f"{q:f}"


def _num(v: Any, what: str, allow_zero: bool = False) -> Decimal:
    try:
        n = Decimal(str(v).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        raise ProcError(f"{what}: enter a number.") from None
    if not n.is_finite() or n < 0 or (n == 0 and not allow_zero):
        raise ProcError(f"{what}: enter a number above zero." if not allow_zero else f"{what} cannot be negative.")
    return n


def _today() -> dt.date:
    return dt.date.today()


def _names(s: Session) -> dict[str, str]:
    return {r.email: r.full_name for r in s.execute(text("SELECT email, full_name FROM users"))}


# ---- policy (Settings): who approves orders ------------------------------------------------------

def policy(s: Session) -> dict[str, Any]:
    stored = tenant_config.get(s, POLICY_KEY, {})
    out = {**DEFAULT_POLICY, **{k: v for k, v in stored.items() if k in DEFAULT_POLICY}}
    out["steps"] = [d for d in ap.ORDER if d in set(out["steps"])]
    return out


def clean_policy(raw: dict[str, Any]) -> dict[str, Any]:
    steps = raw.get("steps") or []
    if any(d not in ap.DUTIES for d in steps):
        raise ProcError("Unknown approver.")
    steps = [d for d in ap.ORDER if d in set(steps)]
    if not steps:
        raise ProcError("Choose at least one approver for purchase orders.")
    rate = _num(raw.get("gst_rate", "18"), "GST rate", allow_zero=True)
    if rate > 28:
        raise ProcError("GST rate: 28% at most.")
    terms = " ".join(str(raw.get("terms", "")).split())[:2000]
    return {"steps": steps, "gst_rate": f"{rate.normalize():f}", "terms": terms}


def describe_policy(p: dict[str, Any]) -> str:
    return "Every purchase order is approved by " + " then ".join(ap.DUTIES[d] for d in p["steps"])


def save_policy(s: Session, value: dict[str, Any], by: str) -> None:
    tenant_config.put(s, POLICY_KEY, value, by)


# ---- vendors --------------------------------------------------------------------------------------

def _clean_supplies(raw: Any, cats: dict[str, str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen = set()
    for x in raw or []:
        cat = str(x.get("category", ""))
        if cat not in cats:
            raise ProcError("Choose what the vendor supplies from the list.")
        if cat in seen:
            raise ProcError(f"{cats[cat]} is listed twice for this vendor.")
        seen.add(cat)
        makes: list[str] = []
        for m in x.get("makes") or []:
            m = " ".join(str(m).split())[:60]
            if m and m.lower() not in {y.lower() for y in makes}:
                makes.append(m)
        try:
            lead = int(x.get("lead_days") or 0)
        except (TypeError, ValueError):
            raise ProcError(f"{cats[cat]}: lead time in whole days.") from None
        if not 0 <= lead <= 365:
            raise ProcError(f"{cats[cat]}: lead time 0 to 365 days.")
        out.append({"category": cat, "makes": makes, "lead_days": lead})
    return out


def _approver(s: Session, email: str) -> tuple[str | None, str]:
    """Vendors and requests are approved by the Purchase head, or the CEO when no one holds that duty."""
    holders = approval_store.holders(s)
    duty = "purchase_head" if "purchase_head" in holders else "ceo"
    return ap.acting_as(duty, holders, email, _today()), ap.DUTIES[duty]


MSME_LABELS = {"micro": "Micro", "small": "Small", "medium": "Medium"}
DOC_LABELS = {"gst_certificate": "GST certificate", "pan_card": "PAN card", "cancelled_cheque": "Cancelled cheque or bank letter",
              "msme_certificate": "Udyam (MSME) certificate"}
MSME_MAX_DAYS = 45


def msme_protected(category: str | None, trader: bool) -> bool:
    """Micro and small enterprises (not traders) must be paid within 45 days: MSMED Act section 15, Income Tax Act 43B(h)."""
    return category in ("micro", "small") and not trader


def _docs(s: Session, vid: Any) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for r in s.execute(text("SELECT id, category, filename, uploaded_at FROM record_attachments WHERE entity_type = 'vendor' "
                            "AND entity_id = :i AND deleted_at IS NULL ORDER BY uploaded_at DESC"), {"i": vid}):
        out.setdefault(r.category, []).append({"id": str(r.id), "filename": r.filename, "uploaded_at": r.uploaded_at.isoformat()})
    return out


def _required(r: Any) -> list[str]:
    need = ["pan_card", "cancelled_cheque"]
    if r.gstin:
        need.insert(0, "gst_certificate")
    if r.msme_category:
        need.append("msme_certificate")
    return need


def _missing(r: Any, docs: dict[str, list[dict[str, Any]]]) -> list[str]:
    """What still stops the Purchase head approving this vendor, in plain words."""
    gaps = []
    if not r.supplies:
        gaps.append("What they supply")
    if not r.pan:
        gaps.append("PAN")
    if not (r.bank_account_number and r.bank_ifsc and r.bank_account_name):
        gaps.append("Bank account name, number and IFSC")
    gaps += [DOC_LABELS[d] for d in _required(r) if d not in docs]
    return gaps


def _mask(v: str) -> str:
    return f"•••• {v[-4:]}" if len(v) > 4 else ("••••" if v else "")


def vendors(s: Session, full_bank: bool = False) -> list[dict[str, Any]]:
    names = _names(s)
    rows = s.execute(text(
        "SELECT v.*, (SELECT count(*) FROM purchase_orders o WHERE o.vendor_id = v.id AND o.status IN ('approved', 'closed')) AS orders, "
        "(SELECT coalesce(sum(o.taxable - coalesce(o.released_value, 0)), 0) FROM purchase_orders o "
        "WHERE o.vendor_id = v.id AND o.status IN ('approved', 'closed')) AS ordered "
        "FROM vendors v ORDER BY lower(v.name)")).all()
    docs: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for d in s.execute(text("SELECT id, entity_id, category, filename, uploaded_at FROM record_attachments "
                            "WHERE entity_type = 'vendor' AND deleted_at IS NULL")):
        docs.setdefault(str(d.entity_id), {}).setdefault(d.category, []).append(
            {"id": str(d.id), "filename": d.filename, "uploaded_at": d.uploaded_at.isoformat()})
    labels = cat_labels(s)
    return [_vendor(r, names, docs.get(str(r.id), {}), full_bank, labels) for r in rows]


def _vendor(r: Any, names: dict[str, str], docs: dict[str, list[dict[str, Any]]], full_bank: bool,
            labels: dict[str, str] | None = None) -> dict[str, Any]:
    labels = labels or _standard_labels()
    supplies = r.supplies or []
    required = _required(r)
    return {"id": str(r.id), "name": r.name, "gstin": r.gstin, "city": r.city, "category": r.category,
            "payment_days": r.payment_days, "payment_terms": r.payment_terms or default_terms(r.payment_days),
            "charge_terms": [{**c, "kind_label": CHARGE_KINDS[c["kind"]], "basis_label": CHARGE_BASES[c["basis"]]} for c in (r.charge_terms or [])],
            "contact_name": r.contact_name, "phone": r.phone, "email": r.email, "address": r.address,
            "pan": r.pan, "msme_category": r.msme_category, "msme_label": MSME_LABELS.get(r.msme_category or ""),
            "udyam_number": r.udyam_number, "msme_trader": r.msme_trader,
            "msme_protected": msme_protected(r.msme_category, r.msme_trader),
            "bank": {"account_name": r.bank_account_name, "bank_name": r.bank_name, "ifsc": r.bank_ifsc, "branch": r.bank_branch,
                     "account_number": r.bank_account_number if full_bank else _mask(r.bank_account_number), "masked": not full_bank},
            "supplies": [{**x, "label": labels.get(x["category"], x["category"])} for x in supplies],
            "documents": [{"category": c, "label": DOC_LABELS[c], "required": c in required, "files": docs.get(c, [])}
                          for c in DOC_LABELS] + [{"category": "other", "label": "Other documents", "required": False,
                                                   "files": docs.get("other", [])}],
            "missing": _missing(r, docs),
            "approved": r.approved_at is not None, "approved_by": names.get(r.approved_by or "", r.approved_by),
            "approved_as": r.approved_as, "approved_at": r.approved_at.isoformat() if r.approved_at else None,
            "orders": int(getattr(r, "orders", 0) or 0), "ordered": _money(Decimal(getattr(r, "ordered", 0) or 0))}


def default_terms(days: int) -> str:
    return "Advance as agreed on the order; balance within " + (f"{days} days of a correct invoice" if days else "on delivery") + \
        ", after receipt and inspection."


def vendor(s: Session, vid: Any, full_bank: bool = False) -> dict[str, Any]:
    r = s.execute(text("SELECT * FROM vendors WHERE id = :i"), {"i": vid}).first()
    if not r:
        raise ProcError("Vendor not found.", 404)
    return _vendor(r, _names(s), _docs(s, vid), full_bank, cat_labels(s))


PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
UDYAM_RE = re.compile(r"^UDYAM-[A-Z]{2}-[0-9]{2}-[0-9]{7}$")


def _text(body: dict[str, Any], key: str, limit: int) -> str:
    return " ".join(str(body.get(key) or "").split())[:limit]


def save_vendor(s: Session, vid: Any | None, body: dict[str, Any], email: str, full_bank: bool = True) -> dict[str, Any]:
    name = _text(body, "name", 120)
    if len(name) < 2:
        raise ProcError("Enter the vendor's name.")
    gstin = _text(body, "gstin", 20).upper().replace(" ", "") or None
    if gstin and not GSTIN_RE.match(gstin):
        raise ProcError("The GSTIN does not look right: 15 characters, like 27AAKFN7741L1Z9.")
    pan = _text(body, "pan", 12).upper().replace(" ", "") or None
    if pan and not PAN_RE.match(pan):
        raise ProcError("The PAN does not look right: 10 characters, like AAKFN7741L.")
    if gstin and pan and gstin[2:12] != pan:
        raise ProcError(f"The PAN in the GSTIN is {gstin[2:12]}, which does not match the PAN entered ({pan}). Check both.")
    if gstin and not pan:
        pan = gstin[2:12]
    email_v = str(body.get("email") or "").strip()
    if email_v and "@" not in email_v:
        raise ProcError("Enter a valid email address, or leave it empty.")
    try:
        days = int(body.get("payment_days", 30))
    except (TypeError, ValueError):
        raise ProcError("Payment days: enter a whole number.") from None
    if not 0 <= days <= 365:
        raise ProcError("Payment days: 0 to 365.")
    msme = body.get("msme_category") or None
    if msme not in (None, "micro", "small", "medium"):
        raise ProcError("Choose micro, small or medium, or leave the MSME category empty.")
    udyam = _text(body, "udyam_number", 30).upper().replace(" ", "") or None
    if msme and not udyam:
        raise ProcError("Enter the Udyam registration number, like UDYAM-MH-26-0012345.")
    if udyam and not msme:
        raise ProcError("Choose the MSME category shown on the Udyam certificate.")
    if udyam and not UDYAM_RE.match(udyam):
        raise ProcError("The Udyam number does not look right: like UDYAM-MH-26-0012345.")
    trader = bool(body.get("msme_trader")) and bool(msme)
    if msme_protected(msme, trader) and days > MSME_MAX_DAYS:
        raise ProcError(f"{name} is a {MSME_LABELS[msme or '']} enterprise, so payment is due within {MSME_MAX_DAYS} days "
                        "(MSMED Act section 15; later payment is not deductible under Income Tax Act 43B(h)). "
                        f"Set payment days to {MSME_MAX_DAYS} or less.")
    acc = re.sub(r"\s", "", str(body.get("bank_account_number") or ""))[:20]
    ifsc = _text(body, "bank_ifsc", 11).upper().replace(" ", "")
    old = s.execute(text("SELECT * FROM vendors WHERE id = :i"), {"i": vid}).first() if vid else None
    if vid and not old:
        raise ProcError("Vendor not found.", 404)
    if old is not None and acc.startswith("••••"):
        acc = old.bank_account_number            # a masked number sent back unchanged keeps the stored one
    if acc and not acc.isdigit():
        raise ProcError("The bank account number should be digits only.")
    if acc and not 6 <= len(acc) <= 18:
        raise ProcError("The bank account number should be 6 to 18 digits.")
    if ifsc and not IFSC_RE.match(ifsc):
        raise ProcError("The IFSC does not look right: 11 characters, like HDFC0001234.")
    cats = cat_labels(s)
    supplies = _clean_supplies(body.get("supplies"), cats)
    if not supplies:
        raise ProcError("Choose at least one thing this vendor supplies.")
    vals = {"n": name, "g": gstin, "c": _text(body, "city", 80), "cat": cats[supplies[0]["category"]], "d": days,
            "cn": _text(body, "contact_name", 80), "ph": _text(body, "phone", 30), "em": email_v[:120],
            "ad": _text(body, "address", 300), "su": json.dumps(supplies), "pan": pan, "mc": msme, "ud": udyam, "tr": trader,
            "pt": str(body.get("payment_terms") or "").strip()[:500], "ban": _text(body, "bank_account_name", 120),
            "bn": _text(body, "bank_name", 80), "acc": acc, "ifsc": ifsc, "br": _text(body, "bank_branch", 80),
            "cht": json.dumps(clean_charges(body.get("charge_terms") if body.get("charge_terms") is not None
                                            else (old.charge_terms if old is not None else [])))}
    dup = s.execute(text("SELECT id FROM vendors WHERE lower(name) = lower(:n) AND (CAST(:i AS uuid) IS NULL OR id <> CAST(:i AS uuid))"),
                    {"n": name, "i": str(vid) if vid else None}).first()
    if dup:
        raise ProcError("A vendor with this name already exists.", 409)
    cols = ("name = :n, gstin = :g, city = :c, category = :cat, payment_days = :d, contact_name = :cn, phone = :ph, email = :em, "
            "address = :ad, supplies = CAST(:su AS jsonb), pan = :pan, msme_category = :mc, udyam_number = :ud, msme_trader = :tr, "
            "payment_terms = :pt, bank_account_name = :ban, bank_name = :bn, bank_account_number = :acc, bank_ifsc = :ifsc, "
            "bank_branch = :br, charge_terms = CAST(:cht AS jsonb), updated_at = now()")
    if old is None:
        new_id: Any = s.execute(text(
            "INSERT INTO vendors (tenant_id, name, gstin, city, category, payment_days, contact_name, phone, email, address, supplies, "
            "pan, msme_category, udyam_number, msme_trader, payment_terms, bank_account_name, bank_name, bank_account_number, bank_ifsc, "
            "bank_branch, charge_terms) VALUES (current_setting('app.tenant_id')::uuid, :n, :g, :c, :cat, :d, :cn, :ph, :em, :ad, "
            "CAST(:su AS jsonb), :pan, :mc, :ud, :tr, :pt, :ban, :bn, :acc, :ifsc, :br, CAST(:cht AS jsonb)) RETURNING id"), vals).scalar_one()
        return vendor(s, new_id, full_bank)
    # What the Purchase head approved: what they supply, tax identity and where we pay them. Changing any of it needs approval
    # again; a changed bank account is how payment-diversion fraud works.
    changed = []
    if _supply_key(old.supplies) != _supply_key(supplies):
        changed.append("what they supply")
    if (old.gstin, old.pan) != (gstin, pan):
        changed.append("GSTIN or PAN")
    if (old.bank_account_number, old.bank_ifsc) != (acc, ifsc):
        changed.append("bank account")
    reset = old.approved_at is not None and bool(changed)
    s.execute(text("UPDATE vendors SET " + cols + (", approved_by = NULL, approved_as = NULL, approved_at = NULL" if reset else "")
                   + " WHERE id = :i"), {**vals, "i": vid})
    out = vendor(s, vid, full_bank)
    out["approval_reset"] = reset
    out["reset_because"] = changed if reset else []
    return out


def _supply_key(supplies: Any) -> set[tuple[str, str]]:
    return {(x["category"], m.lower()) for x in supplies for m in (x.get("makes") or ["*"])}


def attach_document(s: Session, vid: Any, category: str, filename: str, data: bytes, by: str, by_name: str) -> None:
    """Store a vendor document (used by demo data and imports; people upload through the records API)."""
    import io
    from uuid import UUID

    from ..platform import files
    tid = UUID(str(s.execute(text("SELECT current_setting('app.tenant_id')")).scalar_one()))
    stored = files.save(io.BytesIO(data), tid, category)
    s.execute(text(
        "INSERT INTO record_attachments (tenant_id, entity_type, entity_id, category, filename, content_type, size_bytes, sha256, "
        "storage_key, uploaded_by) VALUES (current_setting('app.tenant_id')::uuid, 'vendor', :i, :c, :f, :ct, :sz, :h, :k, :by)"),
        {"i": vid, "c": category, "f": filename, "ct": stored.content_type, "sz": stored.size_bytes, "h": stored.sha256,
         "k": stored.storage_key, "by": by})
    s.execute(text("INSERT INTO record_comments (tenant_id, entity_type, entity_id, kind, body, author, author_name) VALUES "
                   "(current_setting('app.tenant_id')::uuid, 'vendor', :i, 'file', :b, :a, :n)"),
              {"i": vid, "b": f"Attached {DOC_LABELS.get(category, 'document')}: {filename}", "a": by, "n": by_name})


def approve_vendor(s: Session, vid: Any, email: str) -> dict[str, Any]:
    acting, who = _approver(s, email)
    if not acting:
        raise ProcError(f"Vendors are approved by the {who}.", 403)
    r = s.execute(text("SELECT * FROM vendors WHERE id = :i"), {"i": vid}).first()
    if not r:
        raise ProcError("Vendor not found.", 404)
    if r.approved_at:
        raise ProcError("This vendor is already approved.", 409)
    gaps = _missing(r, _docs(s, vid))
    if gaps:
        raise ProcError("Before approving, add: " + ", ".join(gaps) + ".")
    s.execute(text("UPDATE vendors SET approved_by = :e, approved_as = :a, approved_at = now() WHERE id = :i"),
              {"e": email, "a": acting, "i": vid})
    return vendor(s, vid, True)


# ---- materials --------------------------------------------------------------------------------------

def _project(s: Session, code: str) -> Any:
    r = s.execute(text(
        "SELECT p.*, pa.name AS customer FROM projects p JOIN parties pa ON pa.id = p.party_id WHERE p.code = :c"), {"c": code}).first()
    if not r:
        raise ProcError("Project not found.", 404)
    return r


def add_materials(s: Session, code: str, lines: list[dict[str, Any]], source: str, by: str, request_id: Any = None) -> None:
    seq = int(s.execute(text("SELECT coalesce(max(seq), 0) FROM project_materials WHERE project_code = :c"), {"c": code}).scalar_one())
    for ln in lines:
        seq += 1
        s.execute(text(
            "INSERT INTO project_materials (tenant_id, project_code, seq, item_code, name, category, unit, qty, budget_rate, source, "
            "request_id, created_by) VALUES (current_setting('app.tenant_id')::uuid, :c, :q, :ic, :n, :cat, :u, :qty, :r, :src, :rq, :by)"),
            {"c": code, "q": seq, "ic": ln.get("item_code"), "n": ln["name"], "cat": ln["category"], "u": ln["unit"],
             "qty": Decimal(str(ln["qty"])), "r": Decimal(str(ln["budget_rate"])), "src": source, "rq": request_id, "by": by})


def _add_extra_lines(s: Session, order: Any, by: str) -> None:
    """Lines bought on an approved order that were not on the materials list join it, so the list shows everything bought."""
    extra = [x for x in order.lines if x.get("extra")]
    if not extra:
        return
    seq = int(s.execute(text("SELECT coalesce(max(seq), 0) FROM project_materials WHERE project_code = :c"), {"c": order.project_code}).scalar_one())
    for ln in extra:
        seq += 1
        s.execute(text(
            "INSERT INTO project_materials (id, tenant_id, project_code, seq, item_code, name, category, unit, qty, budget_rate, source, "
            "order_id, created_by) VALUES (:id, current_setting('app.tenant_id')::uuid, :c, :q, :ic, :n, :cat, :u, :qty, 0, 'order', :o, :by)"),
            {"id": ln["material_id"], "c": order.project_code, "q": seq, "ic": ln.get("item_code"), "n": ln["name"], "cat": ln["category"],
             "u": ln["unit"], "qty": Decimal(str(ln["qty"])), "o": order.id, "by": by})


def ensure_materials(s: Session, code: str, by: str) -> None:
    """The first time a project won on a quotation is opened here, its design's bill of materials becomes its list."""
    if s.execute(text("SELECT 1 FROM project_materials WHERE project_code = :c LIMIT 1"), {"c": code}).first():
        return
    bom = s.execute(text(
        "SELECT d.bom FROM projects p JOIN quotations q ON q.id = p.quotation_id JOIN designs d ON d.id = q.design_id WHERE p.code = :c"),
        {"c": code}).scalar()
    if not bom:
        return
    lines = [{"item_code": b.get("code"), "name": b["name"], "category": b["category"], "unit": b["unit"], "qty": b["qty"],
              "budget_rate": b["unit_cost"]} for b in bom if b.get("category") in cat_labels(s) and Decimal(str(b["qty"])) > 0]
    add_materials(s, code, lines, "bom", by)


def start_from_template(s: Session, code: str, template_id: str, capacity: Any, by: str) -> None:
    """A project with no materials list and no design behind it (entered directly, or a panel or water job won outside a
    quotation) starts its list from a bill of materials template."""
    from ..engineering import design as eng
    from ..engineering import water
    p = s.execute(text("SELECT code, quotation_id, kind FROM projects WHERE code = :c"), {"c": code}).first()
    if not p:
        raise ProcError("Project not found.", 404)
    ensure_materials(s, code, by)
    if s.execute(text("SELECT 1 FROM project_materials WHERE project_code = :c LIMIT 1"), {"c": code}).first():
        raise ProcError("This project already has a materials list. Change it with a request or a change order.", 409)
    t = s.execute(text("SELECT * FROM bom_templates WHERE id::text = :i AND active"), {"i": str(template_id)}).first()
    if not t:
        raise ProcError("Choose a template from the list.")
    try:
        cap = Decimal(str(capacity))
    except InvalidOperation:
        raise ProcError("Enter the capacity.") from None
    if not cap.is_finite() or cap <= 0:
        raise ProcError("Enter the capacity." if t.kind == "water" else "Enter the number of sets.")
    items = {r.code: eng.Item(r.code, r.name, r.category, r.unit, Decimal(r.unit_cost))
             for r in s.execute(text("SELECT code, name, category, unit, unit_cost FROM items WHERE active"))}
    tpl = water.template_from_row(t)
    try:
        res = water.compute(water.input_from({"template_id": tpl.id, "capacity": str(cap), **water.DEFAULT_QUALITY.get(tpl.process or "", {})}),
                            tpl, items)
    except eng.DesignError as err:
        raise ProcError(str(err)) from None
    labels = cat_labels(s)
    lines = [{"item_code": b.code, "name": b.name, "category": b.category, "unit": b.unit, "qty": str(b.qty), "budget_rate": str(b.unit_cost)}
             for b in res.bom if b.category in labels]
    if not lines:
        raise ProcError("The template gives no lines that are bought for projects.")
    add_materials(s, code, lines, "bom", by)


def _used(s: Session, code: str, exclude_order: Any = None) -> dict[str, dict[str, Decimal]]:
    """Per material line: quantity on approved orders, and on drafts or orders waiting for approval."""
    rows = s.execute(text(
        "SELECT o.status, l->>'material_id' AS mid, (l->>'rate')::numeric AS rate, "
        "CASE WHEN o.status = 'closed' THEN coalesce((SELECT (c->>'received')::numeric FROM jsonb_array_elements(o.closed_lines) c "
        "  WHERE c->>'material_id' = l->>'material_id'), 0) ELSE (l->>'qty')::numeric END AS qty "
        "FROM purchase_orders o, jsonb_array_elements(o.lines) l WHERE o.project_code = :c AND o.status <> 'cancelled' "
        "AND (CAST(:x AS uuid) IS NULL OR o.id <> CAST(:x AS uuid))"), {"c": code, "x": str(exclude_order) if exclude_order else None})
    out: dict[str, dict[str, Decimal]] = {}
    for r in rows:
        d = out.setdefault(r.mid, {"ordered": Decimal(0), "in_progress": Decimal(0), "ordered_value": Decimal(0), "in_progress_value": Decimal(0)})
        if r.status in ("approved", "closed"):
            d["ordered"] += r.qty
            d["ordered_value"] += r.qty * r.rate
        else:
            d["in_progress"] += r.qty
            d["in_progress_value"] += r.qty * r.rate
    return out


def materials(s: Session, code: str, exclude_order: Any = None) -> list[dict[str, Any]]:
    used = _used(s, code, exclude_order)
    rows = s.execute(text(
        "SELECT m.*, r.number AS request_number, po.number AS order_number, co.number AS change_number, rv.number AS revised_number "
        "FROM project_materials m LEFT JOIN material_requests r ON r.id = m.request_id LEFT JOIN purchase_orders po ON po.id = m.order_id "
        "LEFT JOIN change_orders co ON co.id = m.change_order_id LEFT JOIN change_orders rv ON rv.id = m.revised_by "
        "WHERE m.project_code = :c ORDER BY m.seq"), {"c": code}).all()
    received: dict[str, Decimal] = {}
    for g in s.execute(text("SELECT l->>'material_id' AS mid, (l->>'accepted')::numeric AS q FROM goods_receipts g, "
                            "jsonb_array_elements(g.lines) l WHERE g.project_code = :c"), {"c": code}):
        received[g.mid] = received.get(g.mid, Decimal(0)) + g.q
    out = []
    labels = cat_labels(s)
    for r in rows:
        u = used.get(str(r.id), {"ordered": Decimal(0), "in_progress": Decimal(0), "ordered_value": Decimal(0), "in_progress_value": Decimal(0)})
        left = r.qty - u["ordered"] - u["in_progress"]
        out.append({"id": str(r.id), "seq": r.seq, "item_code": r.item_code, "name": r.name, "category": r.category,
                    "category_label": labels.get(r.category, r.category), "unit": r.unit, "qty": _qty(r.qty), "budget_rate": _money(r.budget_rate),
                    "budget": _money(r.qty * r.budget_rate), "source": r.source, "request_number": r.request_number,
                    "request_id": str(r.request_id) if r.request_id else None,
                    "order_id": str(r.order_id) if r.order_id else None, "order_number": r.order_number,
                    "change_id": str(r.change_order_id or r.revised_by) if (r.change_order_id or r.revised_by) else None,
                    "change_number": r.change_number or r.revised_number, "revised": r.revised_by is not None,
                    "ordered": _qty(u["ordered"]), "in_progress": _qty(u["in_progress"]), "left": _qty(max(left, Decimal(0))),
                    "ordered_value": _money(u["ordered_value"]), "received": _qty(received.get(str(r.id), Decimal(0))),
                    "ordered_at_budget": _money(u["ordered"] * r.budget_rate), "in_progress_value": _money(u["in_progress_value"]),
                    "price_difference": _money(u["ordered_value"] - u["ordered"] * r.budget_rate) if r.source != "order" else "0.00"})
    return out


def planned_vs_bought(mats: list[dict[str, Any]]) -> dict[str, Any]:
    """The bill of materials as planned against what has been bought: what was added after it, what was paid against
    the budget rates, and what is still to order or to receive."""
    def d(k: str, f: Any = None) -> Decimal:
        return sum((Decimal(m[k]) for m in mats if f is None or f(m)), Decimal(0))
    planned = d("budget", lambda m: m["source"] == "bom")
    added_requests = d("budget", lambda m: m["source"] == "request")
    unbudgeted = d("ordered_value", lambda m: m["source"] == "order")
    ordered = d("ordered_value")
    in_progress = d("in_progress_value")
    price = d("price_difference")
    not_ordered = sum((Decimal(m["left"]) * Decimal(m["budget_rate"]) for m in mats), Decimal(0))
    done = sum(1 for m in mats if Decimal(m["received"]) >= Decimal(m["qty"]))
    ordered_lines = sum(1 for m in mats if Decimal(m["ordered"]) >= Decimal(m["qty"]))
    return {"planned": _money(planned), "added_by_requests": _money(added_requests), "unbudgeted": _money(unbudgeted),
            "ordered": _money(ordered), "in_progress": _money(in_progress), "price_difference": _money(price), "not_ordered": _money(not_ordered),
            "lines": len(mats), "lines_ordered": ordered_lines, "lines_received": done,
            "expected": _money(ordered + in_progress + not_ordered)}


# ---- requests for material beyond the list ----------------------------------------------------------

def _clean_request_lines(s: Session, raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items = {r.code: r for r in s.execute(text("SELECT code, name, category, unit, unit_cost FROM items WHERE active"))}
    out = []
    for i, x in enumerate(raw or [], 1):
        code = str(x.get("item_code") or "")
        it = items.get(code)
        if not it and not code and str(x.get("name") or "").strip():
            # An item not in the item master yet: typed, with an estimated rate as its budget.
            name = " ".join(str(x["name"]).split())[:200]
            unit = " ".join(str(x.get("unit") or "").split())[:20]
            if not unit:
                raise ProcError(f"Line {i} ({name}): enter the unit.")
            qty = _num(x.get("qty"), f"Line {i} ({name}): quantity")
            est = _num(x.get("rate") or 0, f"Line {i} ({name}): estimated rate", allow_zero=True)
            out.append({"item_code": None, "name": name, "category": "general", "unit": unit, "qty": _qty(qty), "budget_rate": _money(est)})
            continue
        if not it:
            raise ProcError(f"Line {i}: choose an item from the list, or type the name of one that is not in the item master.")
        qty = _num(x.get("qty"), f"Line {i} ({it.name}): quantity")
        out.append({"item_code": code, "name": it.name, "category": it.category, "unit": it.unit, "qty": _qty(qty),
                    "budget_rate": _money(Decimal(it.unit_cost))})
    if not out:
        raise ProcError("Add at least one line to the request.")
    return out


def raise_request(s: Session, code: str, body: dict[str, Any], email: str) -> dict[str, Any]:
    p = _project(s, code)
    if p.stage == "handed_over":
        raise ProcError("This project is handed over: material for it is no longer bought here.")
    reason = " ".join(str(body.get("reason", "")).split())
    if len(reason) < 5:
        raise ProcError("Say why this material is needed beyond the bill of materials.")
    lines = _clean_request_lines(s, body.get("lines") or [])
    number = next_number(s, "MR")
    s.execute(text("INSERT INTO material_requests (tenant_id, number, project_code, lines, reason, requested_by) "
                   "VALUES (current_setting('app.tenant_id')::uuid, :n, :c, CAST(:l AS jsonb), :r, :e)"),
              {"n": number, "c": code, "l": json.dumps(lines), "r": reason[:1000], "e": email})
    return project(s, code, email)


def _request(s: Session, rid: Any) -> Any:
    r = s.execute(text("SELECT * FROM material_requests WHERE id = :i"), {"i": rid}).first()
    if not r:
        raise ProcError("Request not found.", 404)
    if r.status != "pending":
        raise ProcError("This request has already been decided.", 409)
    return r


def decide_request(s: Session, rid: Any, email: str, approve_it: bool, note: str) -> dict[str, Any]:
    r = _request(s, rid)
    acting, who = _approver(s, email)
    if not acting:
        raise ProcError(f"Requests for more material are approved by the {who}.", 403)
    if r.requested_by == email:
        raise ProcError("You raised this request, so someone else must decide on it.", 403)
    if not approve_it and len(note.strip()) < 5:
        raise ProcError("Say why the request is returned, so the team knows what to do next.")
    s.execute(text("UPDATE material_requests SET status = :st, decided_by = :e, decided_as = :a, decided_at = now(), decision_note = :n "
                   "WHERE id = :i"),
              {"st": "approved" if approve_it else "rejected", "e": email, "a": acting, "n": note.strip()[:500] or None, "i": r.id})
    if approve_it and r.project_code:
        add_materials(s, r.project_code, r.lines, "request", email, r.id)
    return project(s, r.project_code, email) if r.project_code else request_detail(s, r.id, email)


def withdraw_request(s: Session, rid: Any, email: str) -> dict[str, Any]:
    r = _request(s, rid)
    if r.requested_by != email:
        raise ProcError("Only the person who raised the request can withdraw it.", 403)
    s.execute(text("UPDATE material_requests SET status = 'withdrawn', decided_at = now() WHERE id = :i"), {"i": r.id})
    return project(s, r.project_code, email) if r.project_code else request_detail(s, r.id, email)


def requests(s: Session, code: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
    names = _names(s)
    rows = s.execute(text(
        "SELECT r.*, p.name AS project_name, (SELECT o.number FROM purchase_orders o WHERE o.request_id = r.id AND o.status <> 'cancelled' "
        "LIMIT 1) AS ordered_on FROM material_requests r LEFT JOIN projects p ON p.code = r.project_code "
        "WHERE (CAST(:c AS text) IS NULL OR r.project_code = :c) AND (CAST(:st AS text) IS NULL OR r.status = :st) "
        "ORDER BY r.requested_at DESC"), {"c": code, "st": status}).all()
    from .general import charge_label
    return [{"id": str(r.id), "number": r.number, "project": r.project_code, "project_name": r.project_name, "lines": r.lines,
             "charge_to": r.charge_to, "cost_centre": r.cost_centre,
             "charge_label": None if r.charge_to == "project" else charge_label(r.charge_to, r.cost_centre),
             "ordered_on": r.ordered_on,
             "value": _money(sum((Decimal(x["qty"]) * Decimal(x.get("budget_rate") or 0) for x in r.lines), Decimal(0))),
             "reason": r.reason, "status": r.status, "status_label": REQUEST_LABELS[r.status],
             "requested_by": names.get(r.requested_by, r.requested_by), "requested_email": r.requested_by,
             "requested_at": r.requested_at.isoformat(), "decided_by": names.get(r.decided_by or "", r.decided_by),
             "decided_as": r.decided_as, "decided_at": r.decided_at.isoformat() if r.decided_at else None,
             "decision_note": r.decision_note} for r in rows]


def request_detail(s: Session, rid: Any, viewer: str) -> dict[str, Any]:
    """One request, what it added to the materials list, and the orders that have used those lines since."""
    row = s.execute(text("SELECT project_code, charge_to FROM material_requests WHERE id = :i"), {"i": rid}).first()
    if not row:
        raise ProcError("Request not found.", 404)
    r = next(x for x in requests(s, row.project_code) if x["id"] == str(rid))
    if row.charge_to != "project":
        acting, _ = _approver(s, viewer)
        used = [{"id": str(o.id), "number": o.number, "status": o.status, "status_label": STATUS_LABELS[o.status],
                 "vendor": vendor(s, o.vendor_id)["name"], "lines": [{"name": x["name"], "qty": x["qty"], "unit": x["unit"]} for x in o.lines]}
                for o in s.execute(text("SELECT * FROM purchase_orders WHERE request_id = :i AND status <> 'cancelled'"), {"i": rid})]
        return {**r, "materials": [], "orders": used,
                "can_decide": r["status"] == "pending" and bool(acting) and r["requested_email"] != viewer,
                "can_withdraw": r["status"] == "pending" and r["requested_email"] == viewer}
    mats = s.execute(text("SELECT id, name, qty, unit FROM project_materials WHERE request_id = :i ORDER BY created_at"),
                     {"i": rid}).all()
    ids = [str(m.id) for m in mats]
    orders_using = []
    if ids:
        for o in s.execute(text(
                "SELECT id, number, status, vendor_id, lines FROM purchase_orders WHERE project_code = :c AND status <> 'cancelled' "
                "ORDER BY created_at"), {"c": row.project_code}).all():
            used = [x for x in o.lines if str(x.get("material_id")) in ids]
            if used:
                orders_using.append({"id": str(o.id), "number": o.number, "status": o.status, "status_label": STATUS_LABELS[o.status],
                                     "vendor": vendor(s, o.vendor_id)["name"],
                                     "lines": [{"name": x["name"], "qty": x["qty"], "unit": x["unit"]} for x in used]})
    acting, _ = _approver(s, viewer)
    return {**r, "materials": [{"id": str(m.id), "name": m.name, "qty": str(m.qty), "unit": m.unit} for m in mats],
            "orders": orders_using,
            "can_decide": r["status"] == "pending" and bool(acting) and r["requested_email"] != viewer,
            "can_withdraw": r["status"] == "pending" and r["requested_email"] == viewer}


# ---- purchase orders --------------------------------------------------------------------------------

def _get_order(s: Session, oid: Any) -> Any:
    r = s.execute(text("SELECT * FROM purchase_orders WHERE id = :i"), {"i": oid}).first()
    if not r:
        raise ProcError("Purchase order not found.", 404)
    return r


def _check_lines(s: Session, code: str, vendor_id: Any, raw: list[dict[str, Any]], exclude_order: Any = None,
                 default_gst: Decimal = Decimal(18)) -> tuple[Any, list[dict[str, Any]]]:
    """Lines as they will be saved. Refuses an unapproved vendor, a make the vendor is not approved for, and more than is left."""
    v = s.execute(text("SELECT * FROM vendors WHERE id = :i"), {"i": vendor_id}).first()
    if not v:
        raise ProcError("Choose a vendor.")
    if v.approved_at is None:
        raise ProcError(f"{v.name} is not an approved vendor yet. The Purchase head approves vendors in Procurement, Vendors.")
    supplies = {x["category"]: x.get("makes") or [] for x in (v.supplies or [])}
    mats = {m["id"]: m for m in materials(s, code, exclude_order)}
    from .items import lookup
    master = lookup(s, [m["item_code"] for m in mats.values() if m["item_code"]])
    out, seen = [], set()
    extras = [x for x in raw or [] if x.get("extra")]
    if extras:
        from .general import _lines as typed
        clean = typed(s, extras, "order", True, default_gst)
        for i, (x, ln) in enumerate(zip(extras, clean), 1):
            name = ln["name"]
            why = " ".join(str(x.get("reason") or "").split())[:300]
            if len(why) < 5:
                raise ProcError(f"{name}: it is not on the materials list, so say why it is needed.")
            if ln.get("item_code"):
                if ln["category"] not in supplies:
                    raise ProcError(f"{v.name} is not approved to supply {ln['category'].lower()} ({name}).")
                allowed = supplies[ln["category"]]
                if allowed and not any(a.lower() == (ln.get("make") or "").lower() for a in allowed):
                    raise ProcError(f"{name}: {v.name} is approved for {', '.join(allowed)}. Choose one as the make.")
            mid = str(x.get("material_id") or "")
            if mid in mats or mid in seen or not _is_uuid(mid):
                mid = str(uuid.uuid4())
            seen.add(mid)
            out.append({**ln, "material_id": mid, "budget_rate": "0.00", "extra": True, "reason": why})
    for i, x in enumerate([x for x in raw or [] if not x.get("extra")], 1):
        m = mats.get(str(x.get("material_id") or ""))
        if not m:
            raise ProcError(f"Line {i}: choose a line from the project's materials list, or add it as a line not on the list.")
        if m["id"] in seen:
            raise ProcError(f"{m['name']} is on this order twice. Use one line.")
        seen.add(m["id"])
        if m["category"] not in supplies:
            raise ProcError(f"{v.name} is not approved to supply {m['category_label'].lower()} ({m['name']}).")
        make = " ".join(str(x.get("make") or "").split())[:60]
        allowed = supplies[m["category"]]
        if allowed:
            if not make:
                raise ProcError(f"{m['name']}: choose the make. {v.name} is approved for {', '.join(allowed)}.")
            hit = next((a for a in allowed if a.lower() == make.lower()), None)
            if not hit:
                raise ProcError(f"{m['name']}: {v.name} is approved for {', '.join(allowed)}, not {make}.")
            make = hit
        qty = _num(x.get("qty"), f"{m['name']}: quantity")
        if qty > Decimal(m["left"]):
            raise ProcError(f"{m['name']}: only {m['left']} {m['unit']} is left to order on this project. "
                            "Raise a request for anything beyond the materials list.")
        rate = _num(x.get("rate"), f"{m['name']}: rate", allow_zero=True)
        it = master.get(m["item_code"] or "")
        if it is not None and it.makes:
            ok = next((a for a in it.makes if a.lower() == make.lower()), None) if make else None
            if not ok:
                raise ProcError(f"{m['name']}: the approved makes for this item are {', '.join(it.makes)}"
                                + (f", not {make}." if make else ". Choose one."))
        out.append({"material_id": m["id"], "item_code": m["item_code"], "name": m["name"], "category": m["category"],
                    "unit": m["unit"], "make": make, "qty": _qty(qty), "rate": _money(rate), "budget_rate": m["budget_rate"],
                    "hsn": it.hsn if it is not None else "", "gst_rate": f"{(it.gst_rate if it is not None else default_gst).normalize():f}"})
    if not out:
        raise ProcError("Add at least one line to the order.")
    return v, out


def _is_uuid(x: str) -> bool:
    try:
        uuid.UUID(x)
        return True
    except ValueError:
        return False


def line_rate(x: dict[str, Any], default: Decimal) -> Decimal:
    return Decimal(x["gst_rate"]) if x.get("gst_rate") not in (None, "") else default


def gst_groups(lines: list[dict[str, Any]], default: Decimal) -> dict[Decimal, Decimal]:
    """Value before GST by GST rate, as the lines' items set it."""
    out: dict[Decimal, Decimal] = {}
    for x in lines:
        r = line_rate(x, default)
        out[r] = out.get(r, Decimal(0)) + Decimal(x["qty"]) * Decimal(x["rate"])
    return {r: v.quantize(CENT, ROUND_HALF_UP) for r, v in out.items()}


def main_rate(lines: list[dict[str, Any]], default: Decimal) -> Decimal:
    """The GST rate of the largest part of the order by value (also the rate for freight and other charges)."""
    g = gst_groups(lines, default)
    return max(g, key=lambda r: g[r]) if g else default


def _totals(lines: list[dict[str, Any]], gst_rate: Decimal, charges_total: Decimal = Decimal(0)) -> tuple[Decimal, Decimal, Decimal]:
    """Charges billed by the supplier are part of the supply of the goods, so they take the GST rate of the main goods."""
    groups = gst_groups(lines, gst_rate)
    if charges_total:
        main = main_rate(lines, gst_rate)
        groups[main] = groups.get(main, Decimal(0)) + charges_total
    taxable = sum(groups.values(), Decimal(0))
    gst = sum(((v * r / 100).quantize(CENT, ROUND_HALF_UP) for r, v in groups.items()), Decimal(0))
    return taxable, gst, taxable + gst


def _with_charges(r: Any) -> dict[Decimal, Decimal]:
    g = gst_groups(r.lines, r.gst_rate)
    if r.charges_total:
        main = main_rate(r.lines, r.gst_rate)
        g[main] = g.get(main, Decimal(0)) + r.charges_total
    return g


def goods_value(lines: list[dict[str, Any]]) -> Decimal:
    return sum((Decimal(x["qty"]) * Decimal(x["rate"]) for x in lines), Decimal(0)).quantize(CENT, ROUND_HALF_UP)


def landed_factor(r: Any) -> Decimal:
    """How much each rupee of goods carries once the order's charges are spread across the lines by value."""
    goods = r.goods_value if getattr(r, "goods_value", None) else goods_value(r.lines)
    return (Decimal(1) + Decimal(r.charges_total or 0) / goods) if goods else Decimal(1)


def _order_fields(s: Session, body: dict[str, Any]) -> dict[str, Any]:
    pol = policy(s)
    rate = _num(body.get("gst_rate", pol["gst_rate"]), "GST rate", allow_zero=True)
    if rate > 40:
        raise ProcError("GST rate: 40% at most.")
    when = body.get("delivery_date")
    try:
        delivery = dt.date.fromisoformat(when) if when else None
    except ValueError:
        raise ProcError("Delivery date: choose a date.") from None
    days = body.get("payment_days")
    try:
        pdays = int(days) if days not in (None, "") else None
    except (TypeError, ValueError):
        raise ProcError("Payment days: enter a whole number.") from None
    if pdays is not None and not 0 <= pdays <= 365:
        raise ProcError("Payment days: 0 to 365.")
    to = body.get("deliver_to") or "site"
    if to not in ("site", "store"):
        raise ProcError("Deliver to the site or the store.")
    terms = str(body.get("terms") if body.get("terms") is not None else pol["terms"]).strip()[:2000]
    return {"gr": rate, "dd": delivery, "to": to, "tm": terms, "nt": " ".join(str(body.get("note", "")).split())[:1000],
            "pt": str(body.get("payment_terms") or "").strip()[:500], "pd": pdays,
            "ch": clean_charges(body.get("charges")) if body.get("charges") is not None else None}


def _charges(v: Any, f: dict[str, Any], lines: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], Decimal, Decimal]:
    """The order's charges (the vendor's usual terms unless the order sets them), priced on the goods value."""
    if f["ch"] is None:
        f["ch"] = v.charge_terms or []
    goods = goods_value(lines)
    priced = priced_charges(f["ch"], goods)
    return priced, goods, sum((Decimal(c["amount"]) for c in priced), Decimal(0))


def _payment(v: Any, f: dict[str, Any]) -> None:
    """The vendor's payment terms unless the order says otherwise; never beyond 45 days for a micro or small enterprise."""
    if not f["pt"]:
        f["pt"] = v.payment_terms or default_terms(v.payment_days)
    if f["pd"] is None:
        f["pd"] = v.payment_days
    if msme_protected(v.msme_category, v.msme_trader) and f["pd"] > MSME_MAX_DAYS:
        raise ProcError(f"{v.name} is a {MSME_LABELS[v.msme_category]} enterprise: payment is due within {MSME_MAX_DAYS} days "
                        "(MSMED Act section 15). Set payment days to 45 or less.")


def _lead_dates(s: Session, v: Any, lines: list[dict[str, Any]], raw: list[dict[str, Any]]) -> None:
    """Each line's promised date: as entered, else today plus the vendor's lead time for the category, else the item's."""
    from .items import lookup
    master = lookup(s, [x["item_code"] for x in lines if x.get("item_code")])
    lead_by_cat = {x["category"]: int(x.get("lead_days") or 0) for x in (v.supplies or [])}
    given = {str(x.get("material_id")): x.get("promised_on") for x in raw}
    for x in lines:
        when = given.get(x["material_id"])
        if when:
            try:
                d = dt.date.fromisoformat(str(when))
            except ValueError:
                raise ProcError(f"{x['name']}: choose the promised date.") from None
            if d < _today():
                raise ProcError(f"{x['name']}: the promised date cannot be in the past.")
            x["promised_on"] = d.isoformat()
            x["lead_from"] = "agreed"
            continue
        it = master.get(x.get("item_code") or "")
        days = lead_by_cat.get(x["category"]) or (it.lead_time_days if it is not None else 0)
        x["promised_on"] = (_today() + dt.timedelta(days=days)).isoformat() if days else None
        x["lead_from"] = "vendor" if lead_by_cat.get(x["category"]) else ("item" if days else None)


def create_order(s: Session, code: str, body: dict[str, Any], email: str) -> dict[str, Any]:
    p = _project(s, code)
    if p.stage == "handed_over":
        raise ProcError("This project is handed over: material for it is no longer bought here.")
    f = _order_fields(s, body)
    v, lines = _check_lines(s, code, body.get("vendor_id"), body.get("lines") or [], default_gst=f["gr"])
    f["gr"] = main_rate(lines, f["gr"])
    _payment(v, f)
    _lead_dates(s, v, lines, body.get("lines") or [])
    priced, goods, ch_total = _charges(v, f, lines)
    taxable, gst, total = _totals(lines, f["gr"], ch_total)
    number = next_number(s, "PO")
    oid: Any = s.execute(text(
        "INSERT INTO purchase_orders (tenant_id, number, project_code, vendor_id, lines, gst_rate, taxable, gst, total, delivery_date, "
        "deliver_to, terms, note, payment_terms, payment_days, charges, goods_value, charges_total, created_by) VALUES "
        "(current_setting('app.tenant_id')::uuid, :n, :c, :v, CAST(:l AS jsonb), :gr, :t, :g, :tot, :dd, :to, :tm, :nt, :pt, :pd, "
        "CAST(:chj AS jsonb), :gv, :ct, :e) RETURNING id"),
        {"n": number, "c": code, "v": v.id, "l": json.dumps(lines), "t": taxable, "g": gst, "tot": total, "e": email,
         "chj": json.dumps(priced), "gv": goods, "ct": ch_total, **{k: val for k, val in f.items() if k != "ch"}}).scalar_one()
    return order(s, oid, email)


def update_order(s: Session, oid: Any, body: dict[str, Any], email: str) -> dict[str, Any]:
    r = _get_order(s, oid)
    if r.status != "draft":
        raise ProcError("Only a draft can be edited. Ask an approver to send it back if it needs to change.", 409)
    if r.project_code:
        v, lines = _check_lines(s, r.project_code, body.get("vendor_id", str(r.vendor_id)), body.get("lines") or r.lines,
                                exclude_order=r.id, default_gst=Decimal(str(body.get("gst_rate") or r.gst_rate)))
    else:
        from .general import check_lines as general_lines
        v, lines = general_lines(s, body.get("vendor_id", str(r.vendor_id)), body.get("lines") or r.lines,
                                 Decimal(str(body.get("gst_rate") or r.gst_rate)))
    same_vendor = str(v.id) == str(r.vendor_id)
    # A different vendor brings its own payment terms unless the edit sets them.
    keep = {"payment_terms": r.payment_terms, "payment_days": r.payment_days,
            "charges": [{k: c[k] for k in ("kind", "label", "basis", "value")} for c in r.charges]} if same_vendor else {}
    f = _order_fields(s, {"gst_rate": r.gst_rate, "delivery_date": r.delivery_date.isoformat() if r.delivery_date else None,
                          "deliver_to": r.deliver_to if r.project_code else "site", "terms": r.terms, "note": r.note, **keep,
                          **{k: val for k, val in body.items() if r.project_code or k != "deliver_to"}})
    if not r.project_code:
        f["to"] = "office"
    _payment(v, f)
    f["gr"] = main_rate(lines, f["gr"])
    _lead_dates(s, v, lines, body.get("lines") or r.lines)
    priced, goods, ch_total = _charges(v, f, lines)
    taxable, gst, total = _totals(lines, f["gr"], ch_total)
    f.pop("ch")
    s.execute(text(
        "UPDATE purchase_orders SET vendor_id = :v, lines = CAST(:l AS jsonb), gst_rate = :gr, taxable = :t, gst = :g, total = :tot, "
        "delivery_date = :dd, deliver_to = :to, terms = :tm, note = :nt, payment_terms = :pt, payment_days = :pd, "
        "charges = CAST(:chj AS jsonb), goods_value = :gv, charges_total = :ct, updated_at = now() WHERE id = :i"),
        {"i": r.id, "v": v.id, "l": json.dumps(lines), "t": taxable, "g": gst, "tot": total, "chj": json.dumps(priced), "gv": goods,
         "ct": ch_total, **f})
    return order(s, oid, email)


def _steps(s: Session, oid: Any) -> list[Any]:
    return list(s.execute(text(
        "SELECT a.*, u.full_name AS acted_name FROM approval_steps a LEFT JOIN users u ON u.email = a.acted_by "
        "WHERE a.doc_type = 'purchase_order' AND a.doc_id = :i AND a.round = (SELECT max(round) FROM approval_steps "
        "WHERE doc_type = 'purchase_order' AND doc_id = :i) ORDER BY a.seq"), {"i": oid}))


def submit_order(s: Session, oid: Any, email: str) -> dict[str, Any]:
    r = _get_order(s, oid)
    if r.status != "draft":
        raise ProcError("This order has already been sent for approval.", 409)
    # Checked again now: the vendor's approval or what is left may have changed since the draft was saved.
    if r.project_code:
        _check_lines(s, r.project_code, r.vendor_id, r.lines, exclude_order=r.id)
    else:
        from .general import check_lines as general_lines
        general_lines(s, r.vendor_id, r.lines, r.gst_rate)
    pol = policy(s)
    try:
        chain = ap.plan(pol["steps"], approval_store.holders(s), email, _today())
    except ap.ApprovalError as err:
        raise ProcError(str(err)) from None
    rnd = int(s.execute(text("SELECT coalesce(max(round), 0) FROM approval_steps WHERE doc_type = 'purchase_order' AND doc_id = :i"),
                        {"i": oid}).scalar_one()) + 1
    for seq, duty in enumerate(chain, 1):
        why = "Purchase approvals" if duty in pol["steps"] else "No one holds the duty; the CEO approves instead"
        s.execute(text("INSERT INTO approval_steps (tenant_id, doc_type, doc_id, round, seq, duty, reasons) "
                       "VALUES (current_setting('app.tenant_id')::uuid, 'purchase_order', :i, :r, :q, :d, :why)"),
                  {"i": oid, "r": rnd, "q": seq, "d": duty, "why": why})
    s.execute(text("UPDATE purchase_orders SET status = 'pending_approval', submitted_by = :e, submitted_at = now(), return_note = NULL, "
                   "updated_at = now() WHERE id = :i"), {"i": oid, "e": email})
    return order(s, oid, email)


def _current(s: Session, r: Any, email: str) -> tuple[Any, str]:
    if r.status != "pending_approval":
        raise ProcError("This order is not waiting for approval.", 409)
    steps = _steps(s, r.id)
    cur = next((x for x in steps if x.status == "pending"), None)
    if cur is None:
        raise ProcError("This order has no open approval step.", 409)
    as_ = ap.acting_as(cur.duty, approval_store.holders(s), email, _today())
    if not as_:
        raise ProcError(f"This step is for the {ap.DUTIES[cur.duty]}. You do not hold that duty or stand in for it today.", 403)
    if email == r.submitted_by:
        raise ProcError("You sent this order for approval, so someone else must approve it.", 409)
    if any(x.acted_by == email for x in steps if x.status == "approved"):
        raise ProcError("You have already approved an earlier step; each step needs a different person.", 409)
    return cur, as_


def decide_order(s: Session, oid: Any, email: str, approve_it: bool, note: str) -> dict[str, Any]:
    r = _get_order(s, oid)
    step, as_ = _current(s, r, email)
    note = note.strip()[:1000]
    if not approve_it and len(note) < 5:
        raise ProcError("Say what should change, so Purchase knows what to do.")
    if approve_it:
        s.execute(text("UPDATE approval_steps SET status = 'approved', acted_by = :e, acted_as = :a, note = :n, acted_at = now() WHERE id = :i"),
                  {"i": step.id, "e": email, "a": as_, "n": note or None})
        if not any(x.status == "pending" for x in _steps(s, oid)):
            s.execute(text("UPDATE purchase_orders SET status = 'approved', approved_at = now(), updated_at = now() WHERE id = :i"), {"i": oid})
            # Ordered cost is now committed; it leaves the estimate to complete so the forecast does not count it twice.
            if r.project_code:
                s.execute(text("UPDATE projects SET committed_cost = committed_cost + :t, "
                               "estimate_to_complete = greatest(estimate_to_complete - :t, 0) WHERE code = :c"),
                          {"t": r.taxable, "c": r.project_code})
                _add_extra_lines(s, r, email)
    else:
        s.execute(text("UPDATE approval_steps SET status = 'returned', acted_by = :e, acted_as = :a, note = :n, acted_at = now() WHERE id = :i"),
                  {"i": step.id, "e": email, "a": as_, "n": note})
        s.execute(text("UPDATE approval_steps SET status = 'cancelled' WHERE doc_type = 'purchase_order' AND doc_id = :i AND status = 'pending'"),
                  {"i": oid})
        s.execute(text("UPDATE purchase_orders SET status = 'draft', return_note = :n, updated_at = now() WHERE id = :i"),
                  {"i": oid, "n": f"{ap.DUTIES[step.duty]}: {note}"})
    return order(s, oid, email)


def cancel_order(s: Session, oid: Any, email: str) -> dict[str, Any]:
    r = _get_order(s, oid)
    if r.status != "draft":
        raise ProcError("Only a draft can be cancelled. An order waiting for approval can be sent back by an approver first.", 409)
    s.execute(text("UPDATE purchase_orders SET status = 'cancelled', updated_at = now() WHERE id = :i"), {"i": oid})
    return order(s, oid, email)


def close_order(s: Session, oid: Any, email: str, reason: str) -> dict[str, Any]:
    """The vendor cannot deliver the rest: keep what was received, release the rest back to the materials list and the budget."""
    from .stores import order_progress
    r = _get_order(s, oid)
    if r.status != "approved":
        raise ProcError("Only an approved order can be closed. A draft can be cancelled instead.", 409)
    why = " ".join(reason.split())
    if len(why) < 5:
        raise ProcError("Say why the order is closed, for example that the vendor cannot deliver.")
    prog = order_progress(s, oid)
    open_goods = Decimal(0)
    kept = []
    for x in r.lines:
        got = min(prog[x["material_id"]]["accepted"], Decimal(x["qty"]))
        open_goods += (Decimal(x["qty"]) - got) * Decimal(x["rate"])
        kept.append({"material_id": x["material_id"], "received": f"{got.normalize():f}"})
    if open_goods <= 0:
        raise ProcError("Everything on this order has been received, so there is nothing left to close.", 409)
    goods = r.goods_value if r.goods_value is not None else goods_value(r.lines)
    released = (r.taxable * open_goods / goods).quantize(CENT, ROUND_HALF_UP) if goods > 0 else r.taxable
    s.execute(text("UPDATE purchase_orders SET status = 'closed', closed_lines = CAST(:l AS jsonb), closed_by = :e, closed_at = now(), "
                   "close_reason = :w, released_value = :v, updated_at = now() WHERE id = :i"),
              {"l": json.dumps(kept), "e": email, "w": why[:500], "v": released, "i": oid})
    if r.project_code:
        s.execute(text("UPDATE projects SET committed_cost = greatest(committed_cost - :t, 0), "
                       "estimate_to_complete = estimate_to_complete + :t WHERE code = :c"), {"t": released, "c": r.project_code})
    return order(s, oid, email)


def _budget_check(s: Session, r: Any) -> dict[str, Any]:
    """What approvers need to see: rates above budget, and whether the project would go over its budget."""
    over_lines = []
    unbudgeted = []
    for x in r.lines:
        diff = (Decimal(x["rate"]) - Decimal(x["budget_rate"])) * Decimal(x["qty"])
        if x.get("extra"):
            unbudgeted.append({"name": x["name"], "value": _money(Decimal(x["rate"]) * Decimal(x["qty"])), "reason": x.get("reason", "")})
            continue
        if diff > 0:
            over_lines.append({"name": x["name"], "rate": x["rate"], "budget_rate": x["budget_rate"], "over_by": _money(diff)})
    budget_lines = sum((Decimal(x["qty"]) * Decimal(x["budget_rate"]) for x in r.lines), Decimal(0))
    if not r.project_code:
        goods = r.goods_value if r.goods_value is not None else goods_value(r.lines)
        return {"none": True, "budget_for_lines": _money(goods), "order_value": _money(goods), "charges": _money(r.charges_total),
                "difference": "0.00", "over_lines": [], "project_budget": "0.00", "project_after": "0.00", "project_over_by": "0.00"}
    p = _project(s, r.project_code)
    waiting = Decimal(s.execute(text(
        "SELECT coalesce(sum(taxable), 0) FROM purchase_orders WHERE project_code = :c AND status = 'pending_approval' AND id <> :i"),
        {"c": r.project_code, "i": r.id}).scalar_one())
    counted = Decimal(0) if r.status in ("approved", "closed") else r.taxable
    after = p.actual_cost + p.committed_cost + waiting + counted
    goods = r.goods_value if r.goods_value is not None else goods_value(r.lines)
    return {"budget_for_lines": _money(budget_lines), "order_value": _money(goods), "charges": _money(r.charges_total),
            "difference": _money(goods - budget_lines), "over_lines": over_lines, "unbudgeted": unbudgeted,
            "project_budget": _money(p.budget_cost), "project_after": _money(after),
            "project_over_by": _money(max(after - p.budget_cost, Decimal(0)))}


def order(s: Session, oid: Any, viewer: str) -> dict[str, Any]:
    r = _get_order(s, oid)
    names = _names(s)
    v = vendor(s, r.vendor_id)
    p = _project(s, r.project_code) if r.project_code else None
    from .general import charge_label
    holders = approval_store.holders(s)
    steps = _steps(s, r.id) if r.submitted_at else []
    cur = next((x for x in steps if x.status == "pending"), None) if r.status == "pending_approval" else None
    can_act, as_ = False, None
    if cur:
        as_ = ap.acting_as(cur.duty, holders, viewer, _today())
        can_act = bool(as_) and viewer != r.submitted_by and not any(x.acted_by == viewer for x in steps if x.status == "approved")
    pol = policy(s)
    return {
        "id": str(r.id), "number": r.number, "status": r.status, "status_label": STATUS_LABELS[r.status],
        "project": r.project_code, "project_name": p.name if p else None, "customer": p.customer if p else None,
        "city": p.city if p else None, "site_state": getattr(p, "site_state", None) if p else None,
        "charge_to": r.charge_to, "cost_centre": r.cost_centre,
        "charge_label": None if p else charge_label(r.charge_to, r.cost_centre),
        "request_id": str(r.request_id) if r.request_id else None,
        "vendor": v, "lines": [{**x, "category_label": "Typed line" if x["category"] == "general" else cat_labels(s).get(x["category"], x["category"]),
                                "gst_rate": f"{line_rate(x, r.gst_rate).normalize():f}", "hsn": x.get("hsn", ""),
                                "amount": _money(Decimal(x["qty"]) * Decimal(x["rate"]))} for x in r.lines],
        "gst_summary": [{"rate": f"{rate.normalize():f}", "taxable": _money(v_), "gst": _money((v_ * rate / 100).quantize(CENT, ROUND_HALF_UP))}
                        for rate, v_ in sorted(_with_charges(r).items())],
        "charges": [{**c, "kind_label": CHARGE_KINDS[c["kind"]], "basis_label": CHARGE_BASES[c["basis"]]} for c in r.charges],
        "goods_value": _money(r.goods_value if r.goods_value is not None else goods_value(r.lines)), "charges_total": _money(r.charges_total),
        "gst_rate": f"{r.gst_rate.normalize():f}", "taxable": _money(r.taxable), "gst": _money(r.gst), "total": _money(r.total),
        "delivery_date": r.delivery_date.isoformat() if r.delivery_date else None, "deliver_to": r.deliver_to,
        "terms": r.terms, "note": r.note, "return_note": r.return_note,
        "payment_terms": r.payment_terms, "payment_days": r.payment_days,
        "created_by": names.get(r.created_by, r.created_by), "created_email": r.created_by, "created_at": r.created_at.isoformat(),
        "submitted_by": names.get(r.submitted_by or "", r.submitted_by), "submitted_at": r.submitted_at.isoformat() if r.submitted_at else None,
        "approved_at": r.approved_at.isoformat() if r.approved_at else None,
        "budget": _budget_check(s, r),
        "closed": None if r.status != "closed" else {
            "by": names.get(r.closed_by or "", r.closed_by), "at": r.closed_at.isoformat() if r.closed_at else None,
            "reason": r.close_reason, "released": _money(r.released_value or Decimal(0)),
            "short": any(Decimal(str(c["received"])) > 0 for c in (r.closed_lines or []))},
        "approval": {
            "policy": describe_policy(pol),
            "steps": [{"seq": x.seq, "duty": x.duty, "label": ap.DUTIES[x.duty], "status": x.status,
                       "holder": holders[x.duty].name if x.duty in holders else None,
                       "acted_by": x.acted_name or x.acted_by, "acted_as": x.acted_as, "note": x.note,
                       "acted_at": x.acted_at.isoformat() if x.acted_at else None} for x in steps],
            "current": cur.duty if cur else None, "current_label": ap.DUTIES[cur.duty] if cur else None,
            "can_act": can_act, "acting_as": as_ if can_act else None,
        },
    }


def orders(s: Session, code: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
    from .general import charge_label
    names = _names(s)
    rows = s.execute(text(
        "SELECT o.*, v.name AS vendor_name, p.name AS project_name, "
        "(SELECT a.duty FROM approval_steps a WHERE a.doc_type = 'purchase_order' AND a.doc_id = o.id AND a.status = 'pending' "
        " ORDER BY a.round DESC, a.seq LIMIT 1) AS waiting_duty "
        "FROM purchase_orders o JOIN vendors v ON v.id = o.vendor_id LEFT JOIN projects p ON p.code = o.project_code "
        "WHERE (CAST(:c AS text) IS NULL OR o.project_code = :c) AND (CAST(:st AS text) IS NULL OR o.status = :st) "
        "ORDER BY o.created_at DESC"), {"c": code, "st": status}).all()
    return [{"id": str(r.id), "number": r.number, "status": r.status, "status_label": STATUS_LABELS[r.status],
             "waiting_for": ap.DUTIES[r.waiting_duty] if r.waiting_duty and r.status == "pending_approval" else None,
             "project": r.project_code, "project_name": r.project_name, "vendor": r.vendor_name, "vendor_id": str(r.vendor_id),
             "charge_to": r.charge_to, "charge_label": None if r.project_code else charge_label(r.charge_to, r.cost_centre),
             "lines": len(r.lines), "summary": ", ".join(x["name"] for x in r.lines[:2]) + (f" and {len(r.lines) - 2} more" if len(r.lines) > 2 else ""),
             "taxable": _money(r.taxable), "total": _money(r.total), "returned": bool(r.return_note) and r.status == "draft",
             "delivery_date": r.delivery_date.isoformat() if r.delivery_date else None,
             "created_by": names.get(r.created_by, r.created_by), "created_at": r.created_at.isoformat(),
             "approved_at": r.approved_at.isoformat() if r.approved_at else None,
             "receipt": _receipt_state(s, r) if r.status in ("approved", "closed") else None} for r in rows]


def _receipt_state(s: Session, r: Any) -> str:
    if r.status == "closed":
        return "closed"
    acc: dict[str, Decimal] = {}
    for g in s.execute(text("SELECT l->>'material_id' AS mid, (l->>'accepted')::numeric AS q FROM goods_receipts g, "
                            "jsonb_array_elements(g.lines) l WHERE g.order_id = :i"), {"i": r.id}):
        acc[g.mid] = acc.get(g.mid, Decimal(0)) + g.q
    if not acc:
        return "none"
    return "full" if all(acc.get(x["material_id"], Decimal(0)) >= Decimal(x["qty"]) for x in r.lines) else "partial"


# ---- per project ------------------------------------------------------------------------------------

def _money_summary(s: Session, p: Any) -> dict[str, Any]:
    agg = s.execute(text(
        "SELECT coalesce(sum(taxable) FILTER (WHERE status = 'pending_approval'), 0) AS waiting, "
        "coalesce(sum(taxable - coalesce(released_value, 0)) FILTER (WHERE status IN ('approved', 'closed')), 0) AS ordered, "
        "coalesce(sum(taxable) FILTER (WHERE status = 'draft'), 0) AS drafts FROM purchase_orders WHERE project_code = :c"),
        {"c": p.code}).first()
    assert agg is not None
    billed = Decimal(s.execute(text(
        "SELECT coalesce(sum(taxable), 0) FROM finance_documents WHERE doc_type = 'vendor_bill' AND project_code = :c"),
        {"c": p.code}).scalar_one())
    left = p.budget_cost - p.actual_cost - p.committed_cost - agg.waiting
    return {"budget": _money(p.budget_cost), "spent": _money(p.actual_cost), "committed": _money(p.committed_cost),
            "waiting": _money(agg.waiting), "drafts": _money(agg.drafts), "ordered_here": _money(agg.ordered),
            "billed": _money(billed), "left": _money(left), "over": left < 0}


def project(s: Session, code: str, viewer: str) -> dict[str, Any]:
    p = _project(s, code)
    ensure_materials(s, code, viewer)
    mats = materials(s, code)
    acting, who = _approver(s, viewer)
    return {"code": p.code, "name": p.name, "customer": p.customer, "city": p.city, "stage": p.stage,
            "capacity_kwp": str(p.capacity_kwp), "kind": p.kind,
            "capacity_kld": str(p.capacity_kld) if p.capacity_kld is not None else None, "open": p.stage != "handed_over",
            "money": _money_summary(s, p), "materials": mats,
            "materials_budget": _money(sum((Decimal(m["budget"]) for m in mats), Decimal(0))),
            "plan": planned_vs_bought(mats),
            "has_bom_source": p.quotation_id is not None,
            "templates": [] if mats or p.quotation_id is not None else [
                {"id": str(t.id), "kind": t.kind, "name": t.name, "min_capacity": str(t.min_capacity) if t.min_capacity is not None else None,
                 "max_capacity": str(t.max_capacity) if t.max_capacity is not None else None}
                for t in s.execute(text("SELECT id, kind, name, min_capacity, max_capacity FROM bom_templates "
                                        "WHERE active AND kind <> 'solar' ORDER BY (kind = :k) DESC, name"), {"k": p.kind})],
            "orders": orders(s, code), "requests": requests(s, code),
            "request_approver": who, "can_decide_requests": bool(acting)}


def projects(s: Session) -> list[dict[str, Any]]:
    rows = s.execute(text(
        "SELECT p.*, pa.name AS customer, (SELECT count(*) FROM project_materials m WHERE m.project_code = p.code) AS lines "
        "FROM projects p JOIN parties pa ON pa.id = p.party_id ORDER BY p.code")).all()
    return [{"code": r.code, "name": r.name, "customer": r.customer, "stage": r.stage, "materials": int(r.lines),
             "money": _money_summary(s, r), "plan": planned_vs_bought(materials(s, r.code)) if r.lines else None} for r in rows]


def waiting_for(s: Session, email: str) -> dict[str, list[dict[str, Any]]]:
    """Orders and requests this person can decide today, for the Approvals inbox."""
    holders = approval_store.holders(s)
    today = _today()
    out_orders = []
    for o in orders(s, status="pending_approval"):
        r = _get_order(s, o["id"])
        steps = _steps(s, r.id)
        cur = next((x for x in steps if x.status == "pending"), None)
        if not cur or r.submitted_by == email or any(x.acted_by == email for x in steps if x.status == "approved"):
            continue
        as_ = ap.acting_as(cur.duty, holders, email, today)
        if as_:
            over = _budget_check(s, r)
            out_orders.append({**o, "kind": "purchase_order", "duty": ap.DUTIES[cur.duty], "acting_as": as_,
                               "submitted_at": r.submitted_at.isoformat() if r.submitted_at else None,
                               "over_budget": bool(over["over_lines"]) or Decimal(over["project_over_by"]) > 0})
    acting, _ = _approver(s, email)
    reqs = [dict(x, kind="material_request", acting_as=acting) for x in requests(s, status="pending")
            if acting and x["requested_email"] != email]
    return {"orders": out_orders, "requests": reqs}
