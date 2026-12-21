"""Finance documents: what an EPC bills, collects, owes and pays.

Each document posts exactly one journal through the posting engine; the event key is
the document id, so a retried request can never post twice. Payments and advances are
allocated to invoices and bills, and what is still owed is the document total less its
allocations. Nothing here writes ledger lines directly: the posting rules decide the
accounts, so the books follow the company's approved rules.

Amounts are Decimal rupees, rounded half-up to paise. GST is split into CGST and SGST within
the company's state and IGST across states; the rates and codes come from Finance setup and
must be confirmed by the company's CA. Nothing can be posted on or before the lock date.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..posting.engine import PostingEngine
from ..posting.errors import PostingError
from ..posting.money import fmt, to_money
from ..posting.models import PostingEvent

COMPANY = "IN01"
PREFIX = {"customer_invoice": "INV", "customer_receipt": "RCPT", "customer_advance": "RCPT",
          "vendor_bill": "BILL", "supplier_payment": "PAY", "advance_applied": "ADJ",
          "customer_credit_note": "CN", "supplier_debit_note": "DN"}
CREDIT_REASONS = {"price_revision": "Discount or price revision", "scope_reduced": "Scope reduced or goods returned",
                  "billing_error": "Billing error", "other": "Other"}
DEBIT_REASONS = {"price_revision": "Discount or price revision", "returned": "Goods returned or short supplied",
                 "deficiency": "Deficient or damaged goods or work", "billing_error": "Billing error", "other": "Other"}
ZERO = Decimal("0.00")
GST_TREATMENTS = {"itc": "Input credit claimed", "no_itc": "No input credit (ITC)",
                  "exempt": "Exempt", "nil": "Nil rated", "non_gst": "Non-GST"}
NO_GST = ("exempt", "nil", "non_gst")


class FinanceError(Exception):
    """A request the books cannot accept, with a message for the person who made it."""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.message, self.status = message, status


def money(v: Decimal | int | str | float) -> Decimal:
    return to_money(str(v) if isinstance(v, float) else v)


def gst_on(taxable: Decimal, rate: Decimal) -> Decimal:
    return money(taxable * rate / Decimal(100))


def next_number(s: Session, prefix: str) -> str:
    n: Any = s.execute(text(
        "INSERT INTO document_counters (tenant_id, prefix, last_no) VALUES (current_setting('app.tenant_id')::uuid, :p, 1) "
        "ON CONFLICT (tenant_id, prefix) DO UPDATE SET last_no = document_counters.last_no + 1 RETURNING last_no"),
        {"p": prefix}).scalar_one()
    return f"{prefix}-{int(n):04d}"


def bump_counter(s: Session, prefix: str, at_least: int) -> None:
    """Keep numbering above documents created outside this module (seed data, imports)."""
    s.execute(text(
        "INSERT INTO document_counters (tenant_id, prefix, last_no) VALUES (current_setting('app.tenant_id')::uuid, :p, :n) "
        "ON CONFLICT (tenant_id, prefix) DO UPDATE SET last_no = GREATEST(document_counters.last_no, EXCLUDED.last_no)"),
        {"p": prefix, "n": at_least})


@dataclass
class Poster:
    """Posts events through the engine as one user, turning engine errors into readable ones."""
    engine: PostingEngine
    by: str

    def post(self, key: str, event_type: str, on: date, doc: str, amounts: dict[str, Decimal],
             attributes: dict[str, str] | None = None, dimensions: dict[str, str] | None = None) -> str:
        event = PostingEvent.of(key, COMPANY, event_type, on, doc, amounts, attributes, dimensions)
        try:
            result = self.engine.post(event, by=self.by)
        except PostingError as err:
            raise FinanceError(f"The books could not accept this: {err.message}") from None
        if result.journal is None:
            raise FinanceError("The posting rules produced no journal for this document.")
        return result.journal.journal_id


def _insert(s: Session, doc_id: str, doc_type: str, number: str, on: date, *, total: Decimal, journal_id: str, by: str,
            due: date | None = None, party_id: Any = None, vendor_id: Any = None, project: str | None = None,
            bill_kind: str | None = None, description: str = "", reference: str = "",
            taxable: Decimal = ZERO, gst: Decimal = ZERO, tds: Decimal = ZERO, cgst: Decimal = ZERO, sgst: Decimal = ZERO,
            igst: Decimal = ZERO, lines: list[dict[str, str]] | None = None, milestone_id: Any = None,
            place: str | None = None, bill_to: dict[str, Any] | None = None, ship_to: dict[str, Any] | None = None,
            tds_nature: str | None = None, gst_treatment: str | None = None, against_id: Any = None,
            reason: str | None = None, retention: Decimal = ZERO, work_order_id: Any = None) -> None:
    s.execute(text(
        "INSERT INTO finance_documents (id, tenant_id, company, doc_type, number, doc_date, due_date, party_id, vendor_id, "
        "project_code, bill_kind, description, reference, taxable, gst, tds, total, journal_id, created_by, cgst, sgst, igst, "
        "tax_lines, milestone_id, place_of_supply, bill_to, ship_to, tds_nature, gst_treatment, against_id, reason, retention, work_order_id) VALUES "
        "(:id, current_setting('app.tenant_id')::uuid, :co, :t, :n, :d, :due, :p, :v, :prj, :bk, :desc, :ref, :tx, :g, :tds, :tot, :j, :by, "
        ":cg, :sg, :ig, CAST(:lines AS jsonb), :ms, :pos, CAST(:bt AS jsonb), CAST(:st AS jsonb), :tn, :gt, :ag, :rs, :ret, :wo)"),
        {"id": doc_id, "co": COMPANY, "t": doc_type, "n": number, "d": on, "due": due, "p": party_id, "v": vendor_id,
         "prj": project, "bk": bill_kind, "desc": description, "ref": reference, "tx": taxable, "g": gst, "tds": tds,
         "tot": total, "j": journal_id, "by": by, "cg": cgst, "sg": sgst, "ig": igst, "lines": json.dumps(lines or []),
         "ms": milestone_id, "pos": place, "bt": json.dumps(bill_to) if bill_to else None,
         "st": json.dumps(ship_to) if ship_to else None, "tn": tds_nature, "gt": gst_treatment, "ag": against_id, "rs": reason,
         "ret": retention, "wo": work_order_id})


def _allocate(s: Session, payment_id: str, target_id: str, amount: Decimal, journal_id: str | None = None) -> None:
    s.execute(text(
        "INSERT INTO finance_allocations (tenant_id, payment_id, target_id, amount, journal_id) "
        "VALUES (current_setting('app.tenant_id')::uuid, :p, :t, :a, :j)"),
        {"p": payment_id, "t": target_id, "a": amount, "j": journal_id})


def _lock(s: Session, *doc_ids: Any) -> None:
    """Serialise payments against the same documents. Documents are immutable, so the app has no
    UPDATE right to lock their rows; a transaction-scoped advisory lock does the same job."""
    for i in sorted(str(x) for x in doc_ids):
        s.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"finance-doc:{i}"})


def outstanding(s: Session, doc_id: Any) -> Decimal:
    row = s.execute(text(
        "SELECT d.total - COALESCE((SELECT SUM(amount) FROM finance_allocations a WHERE a.target_id = d.id), 0) "
        "FROM finance_documents d WHERE d.id = :i"), {"i": doc_id}).scalar_one_or_none()
    return money(row) if row is not None else ZERO


def unapplied(s: Session, payment_id: Any) -> Decimal:
    """What is left of an advance after it has been applied to invoices."""
    return outstanding_payment(s, payment_id)


def outstanding_payment(s: Session, payment_id: Any) -> Decimal:
    row = s.execute(text(
        "SELECT d.total - COALESCE((SELECT SUM(amount) FROM finance_allocations a WHERE a.payment_id = d.id), 0) "
        "FROM finance_documents d WHERE d.id = :i"), {"i": payment_id}).scalar_one_or_none()
    return money(row) if row is not None else ZERO


def _project(s: Session, code: str) -> tuple[Any, str]:
    row = s.execute(text("SELECT p.party_id, pa.name FROM projects p JOIN parties pa ON pa.id = p.party_id WHERE p.code = :c"),
                    {"c": code}).first()
    if not row:
        raise FinanceError("Choose a project from the list.")
    return row[0], row[1]


def _check_amount(amount: Decimal, what: str) -> Decimal:
    amount = money(amount)
    if amount <= 0:
        raise FinanceError(f"Enter {what} greater than zero.")
    return amount


def _check_date(on: date, s: Session | None = None) -> None:
    if on > date.today() + timedelta(days=1):
        raise FinanceError("The document date cannot be in the future.")
    if s is not None:
        from . import setup   # late: setup imports this module
        setup.check_open(s, on)


def bank(s: Session) -> dict[str, str]:
    """The bank account the company's approved mapping uses for receipts and payments."""
    from . import setup
    return {"bank_account": setup.mapping(s).accounts["bank"]}


# ---- customers --------------------------------------------------------------------------------

def raise_invoice(s: Session, poster: Poster, *, project: str, description: str, taxable: Decimal, on: date, due: date,
                  milestone_id: Any = None, treatment: str | None = None, gst_rate: Decimal | None = None,
                  proforma_id: Any = None) -> str:
    """A tax invoice to the project's customer: receivable, revenue and output GST (CGST and SGST, or IGST).

    Billed on a milestone, the amount is the milestone's and a milestone can be invoiced only once.
    The GST lines follow Finance setup: the 70:30 goods and services split, or one rate.
    """
    from . import proforma, setup

    _check_date(on, s)
    if due < on:
        raise FinanceError("The due date cannot be before the invoice date.")
    party_id, _ = _project(s, project)
    if proforma_id:
        # Raising the tax invoice for a proforma: the milestone, or the amount and description, come from it.
        pf = proforma.for_invoice(s, proforma_id, project)
        if pf["milestone_id"]:
            milestone_id = pf["milestone_id"]
        else:
            milestone_id, taxable, description = None, Decimal(pf["amount"]), description or pf["description"]
    if milestone_id:
        _lock(s, f"milestone:{milestone_id}")
        m = s.execute(text("SELECT id, project_code, name, amount FROM project_milestones WHERE id = :i"), {"i": milestone_id}).first()
        if not m or m.project_code != project:
            raise FinanceError("Choose a milestone of this project.")
        done = s.execute(text("SELECT number FROM finance_documents WHERE milestone_id = :i"), {"i": m.id}).scalar_one_or_none()
        if done:
            raise FinanceError(f"{m.name} has already been invoiced on {done}. A milestone is billed once.", 409)
        taxable = money(m.amount)
        description = description or m.name
    taxable = _check_amount(taxable, "the invoice amount")
    if len(description.strip()) < 3:
        raise FinanceError("Say what this invoice is for.")
    parties = setup.invoice_parties(s, project)
    cfg = setup.tax(s)
    if treatment == "single" and gst_rate is not None and setup.plain(gst_rate) not in cfg["gst_rates"]:
        raise FinanceError("Choose a GST rate from the list.")
    lines = setup.tax_lines(cfg, taxable, parties["supply_type"], treatment, gst_rate if treatment == "single" else None)
    cgst = sum((Decimal(x["cgst"]) for x in lines), ZERO)
    sgst = sum((Decimal(x["sgst"]) for x in lines), ZERO)
    igst = sum((Decimal(x["igst"]) for x in lines), ZERO)
    gst = cgst + sgst + igst
    total = taxable + gst
    doc_id, number = str(uuid.uuid4()), next_number(s, PREFIX["customer_invoice"])
    jid = poster.post(f"DOC-{doc_id}", "CUSTOMER_INVOICE_POSTED", on, number,
                      {"receivable": total, "revenue": taxable, "cgst": cgst, "sgst": sgst, "igst": igst}, {}, {"project": project})
    _insert(s, doc_id, "customer_invoice", number, on, due=due, party_id=party_id, project=project, description=description.strip(),
            taxable=taxable, gst=gst, total=total, journal_id=jid, by=poster.by, cgst=cgst, sgst=sgst, igst=igst, lines=lines,
            milestone_id=milestone_id, place=parties["place_of_supply"], bill_to=parties["bill_to"], ship_to=parties["ship_to"])
    proforma.mark_converted(s, doc_id, poster.by, proforma_id, milestone_id)
    return doc_id


def receive_payment(s: Session, poster: Poster, *, invoice_id: Any, amount: Decimal, on: date, reference: str = "",
                    tds: Decimal = ZERO) -> str:
    """Money received against an invoice: bank up, receivable down. When the customer has deducted TDS,
    the TDS settles that part of the invoice and is held as recoverable until the certificate arrives."""
    amount = _check_amount(amount, "the amount received")
    tds = money(tds)
    if tds < 0:
        raise FinanceError("TDS cannot be negative.")
    _check_date(on, s)
    _lock(s, invoice_id)
    inv = s.execute(text("SELECT id, party_id, project_code, number, doc_date, taxable FROM finance_documents "
                         "WHERE id = :i AND doc_type = 'customer_invoice'"), {"i": invoice_id}).first()
    if not inv:
        raise FinanceError("Invoice not found.", 404)
    due = outstanding(s, inv.id)
    settled = amount + tds
    if due <= 0:
        raise FinanceError(f"{inv.number} is already fully paid.", 409)
    if settled > due:
        raise FinanceError(f"{inv.number} has only ₹{fmt(due)} outstanding. Record the rest as an advance.")
    if tds > money(inv.taxable) * Decimal("0.10"):
        raise FinanceError("TDS above 10% of the invoice before GST looks wrong. Check the amount on the customer's advice.")
    if on < inv.doc_date:
        raise FinanceError("The payment date cannot be before the invoice date.")
    doc_id, number = str(uuid.uuid4()), next_number(s, PREFIX["customer_receipt"])
    dims = {"project": inv.project_code} if inv.project_code else {}
    jid = poster.post(f"DOC-{doc_id}", "CUSTOMER_RECEIPT", on, number, {"amount": amount, "tds": tds, "settled": settled}, bank(s), dims)
    _insert(s, doc_id, "customer_receipt", number, on, party_id=inv.party_id, project=inv.project_code,
            description=f"Payment for {inv.number}" + (f" (TDS ₹{fmt(tds)} deducted by the customer)" if tds else ""),
            reference=reference, total=settled, tds=tds, journal_id=jid, by=poster.by)
    _allocate(s, doc_id, str(inv.id), settled)
    return doc_id


def receive_advance(s: Session, poster: Poster, *, project: str, amount: Decimal, on: date, reference: str = "",
                    description: str = "Advance on order") -> str:
    amount = _check_amount(amount, "the advance")
    _check_date(on, s)
    party_id, _ = _project(s, project)
    doc_id, number = str(uuid.uuid4()), next_number(s, PREFIX["customer_advance"])
    jid = poster.post(f"DOC-{doc_id}", "CUSTOMER_ADVANCE_RECEIVED", on, number, {"amount": amount}, bank(s), {"project": project})
    _insert(s, doc_id, "customer_advance", number, on, party_id=party_id, project=project, description=description,
            reference=reference, total=amount, journal_id=jid, by=poster.by)
    return doc_id


def apply_advance(s: Session, poster: Poster, *, advance_id: Any, invoice_id: Any, amount: Decimal, on: date) -> None:
    amount = _check_amount(amount, "the amount to apply")
    _check_date(on, s)
    _lock(s, advance_id, invoice_id)
    adv = s.execute(text("SELECT id, party_id, number FROM finance_documents WHERE id = :i AND doc_type = 'customer_advance'"),
                    {"i": advance_id}).first()
    inv = s.execute(text("SELECT id, party_id, number, project_code FROM finance_documents WHERE id = :i AND doc_type = 'customer_invoice'"),
                    {"i": invoice_id}).first()
    if not adv or not inv:
        raise FinanceError("Advance or invoice not found.", 404)
    if adv.party_id != inv.party_id:
        raise FinanceError("An advance can only be applied to the same customer's invoice.")
    if amount > outstanding_payment(s, adv.id) or amount > outstanding(s, inv.id):
        raise FinanceError("That is more than the advance left or the invoice outstanding.")
    number = next_number(s, PREFIX["advance_applied"])
    dims = {"project": inv.project_code} if inv.project_code else {}
    jid = poster.post(f"ALLOC-{adv.id}-{inv.id}-{number}", "CUSTOMER_ADVANCE_APPLIED", on, number, {"amount": amount}, {}, dims)
    _allocate(s, str(adv.id), str(inv.id), amount, jid)


# ---- vendors ----------------------------------------------------------------------------------

def grni_balance(s: Session) -> Decimal:
    """Goods received and not yet billed (credit balance of the GRNI account)."""
    v: Any = s.execute(text("SELECT COALESCE(SUM(CASE WHEN side = 'credit' THEN amount ELSE -amount END), 0) FROM journal_lines "
                       "WHERE company = :c AND account = '210200'"), {"c": COMPANY}).scalar_one()
    return money(v)


def record_bill(s: Session, poster: Poster, *, vendor_id: Any, kind: str, project: str | None, description: str,
                taxable: Decimal, gst_rate: Decimal, tds: Decimal | None, on: date, due: date | None, reference: str,
                tds_nature: str | None = None, gst_treatment: str = "itc") -> str:
    """A supplier's bill. Goods bills clear goods received; service bills are charged to the project.
    Input GST is CGST and SGST from a supplier in the company's state, IGST from another state. TDS is
    worked out from the TDS type chosen, or taken as entered.

    GST treatment: "itc" claims the input credit; "no_itc" means the GST is paid but cannot be claimed, so it
    becomes cost (charged to the project when the bill has one); "exempt", "nil" and "non_gst" carry no GST."""
    from . import setup
    from ..platform import india

    taxable = _check_amount(taxable, "the bill amount before GST")
    _check_date(on, s)
    v = s.execute(text("SELECT id, name, payment_days, gstin FROM vendors WHERE id = :i"), {"i": vendor_id}).first()
    if not v:
        raise FinanceError("Choose a supplier from the list.")
    if not reference.strip():
        raise FinanceError("Enter the supplier's invoice number, so the bill can be matched later.")
    if kind not in ("goods", "service"):
        raise FinanceError("Choose whether the bill is for goods received or for a service.")
    if kind == "service" and not project:
        raise FinanceError("A service bill must be charged to a project.")
    if project:
        _project(s, project)
    if kind == "goods":
        open_grni = grni_balance(s)
        if taxable > open_grni:
            raise FinanceError(f"The goods value is more than what has been received and not yet billed (₹{fmt(open_grni)}). "
                               "Record the goods receipt first, or check the amount.")
    nature = setup.tds_nature(s, tds_nature)
    if nature is not None and tds is None:
        tds = money(taxable * Decimal(nature["rate"]) / 100)
    tds = money(tds or 0)
    if tds < 0 or tds > taxable:
        raise FinanceError("TDS must be between zero and the amount before GST.")
    if gst_treatment not in GST_TREATMENTS:
        raise FinanceError("Choose how GST on this bill is treated.")
    if gst_treatment in NO_GST and gst_rate != 0:
        raise FinanceError(f"A {GST_TREATMENTS[gst_treatment].lower()} supply carries no GST; set the rate to 0%.")
    if gst_treatment in ("itc", "no_itc") and gst_rate == 0:
        raise FinanceError("Choose the GST rate, or mark the supply as exempt, nil rated or non-GST.")
    gst = gst_on(taxable, gst_rate)
    kind_of_supply = india.supply_type(setup.company_state(s), india.state_of_gstin(v.gstin) or setup.company_state(s))
    cgst, sgst, igst = setup.split_gst(gst, kind_of_supply)
    # GST that cannot be claimed is a cost: it goes to the project, or to "GST not claimable", not to input GST.
    claim = (cgst, sgst, igst) if gst_treatment == "itc" else (ZERO, ZERO, ZERO)
    cost_project = gst if gst_treatment == "no_itc" and project else ZERO
    cost_other = gst if gst_treatment == "no_itc" and not project else ZERO
    payable = taxable + gst - tds
    due = due or on + timedelta(days=int(v.payment_days))
    doc_id, number = str(uuid.uuid4()), next_number(s, PREFIX["vendor_bill"])
    attrs = {"bill_type": "SERVICE"} if kind == "service" else {}
    dims = {"project": project} if project else {}
    jid = poster.post(f"DOC-{doc_id}", "VENDOR_BILL_POSTED", on, number,
                      {"goods": taxable, "cgst": claim[0], "sgst": claim[1], "igst": claim[2], "gst_cost_project": cost_project,
                       "gst_cost_other": cost_other, "tds": tds, "payable": payable}, attrs, dims)
    _insert(s, doc_id, "vendor_bill", number, on, due=due, vendor_id=v.id, project=project, bill_kind=kind,
            description=description, reference=reference.strip(), taxable=taxable, gst=gst, tds=tds, total=payable,
            journal_id=jid, by=poster.by, cgst=cgst, sgst=sgst, igst=igst, tds_nature=nature["key"] if nature else None,
            gst_treatment=gst_treatment)
    return doc_id


def pay_supplier(s: Session, poster: Poster, *, bill_id: Any, amount: Decimal, on: date, reference: str = "") -> str:
    amount = _check_amount(amount, "the amount paid")
    _check_date(on, s)
    _lock(s, bill_id)
    bill = s.execute(text("SELECT id, vendor_id, number, project_code, doc_date FROM finance_documents "
                          "WHERE id = :i AND doc_type = 'vendor_bill'"), {"i": bill_id}).first()
    if not bill:
        raise FinanceError("Bill not found.", 404)
    due = outstanding(s, bill.id)
    if due <= 0:
        raise FinanceError(f"{bill.number} is already fully paid.", 409)
    if amount > due:
        raise FinanceError(f"{bill.number} has only ₹{fmt(due)} left to pay.")
    if on < bill.doc_date:
        raise FinanceError("The payment date cannot be before the bill date.")
    doc_id, number = str(uuid.uuid4()), next_number(s, PREFIX["supplier_payment"])
    jid = poster.post(f"DOC-{doc_id}", "SUPPLIER_PAYMENT", on, number, {"amount": amount}, bank(s), {})
    _insert(s, doc_id, "supplier_payment", number, on, vendor_id=bill.vendor_id, project=bill.project_code,
            description=f"Payment for {bill.number}", reference=reference, total=amount, journal_id=jid, by=poster.by)
    _allocate(s, doc_id, str(bill.id), amount)
    return doc_id


# ---- registering documents for journals posted before this module existed ---------------------

def register_existing(s: Session, *, doc_type: str, number: str, on: date, journal_id: str, total: Decimal, by: str,
                      due: date | None = None, party_id: Any = None, vendor_id: Any = None, project: str | None = None,
                      bill_kind: str | None = None, description: str = "", taxable: Decimal = ZERO, gst: Decimal = ZERO,
                      tds: Decimal = ZERO, cgst: Decimal = ZERO, sgst: Decimal = ZERO, igst: Decimal = ZERO,
                      lines: list[dict[str, str]] | None = None, milestone_id: Any = None, place: str | None = None,
                      bill_to: dict[str, Any] | None = None, ship_to: dict[str, Any] | None = None) -> str:
    doc_id = str(uuid.uuid4())
    _insert(s, doc_id, doc_type, number, on, due=due, party_id=party_id, vendor_id=vendor_id, project=project,
            bill_kind=bill_kind, description=description, taxable=taxable, gst=gst, tds=tds, total=money(total),
            journal_id=journal_id, by=by, cgst=cgst, sgst=sgst, igst=igst, lines=lines, milestone_id=milestone_id,
            place=place, bill_to=bill_to, ship_to=ship_to)
    prefix, _, n = number.partition("-")
    if n.isdigit():
        bump_counter(s, prefix, int(n))
    return doc_id


def register_allocation(s: Session, payment_id: str, target_id: str, amount: Decimal, journal_id: str | None = None) -> None:
    _allocate(s, payment_id, target_id, money(amount), journal_id)


# ---- credit notes to customers, debit notes to suppliers ------------------------------------------

def _note_reason(reason: str, note: str, reasons: dict[str, str]) -> str:
    if reason not in reasons:
        raise FinanceError("Choose the reason for the note.")
    note = " ".join(note.split())
    if reason == "other" and len(note) < 5:
        raise FinanceError("Say what the note is for.")
    return reasons[reason] + (f": {note}" if note else "")


# ---- GST time limit for credit notes (CGST Act, section 34(2)) ------------------------------------
# A credit note that reduces GST must be declared by 30 November after the end of the financial year of the supply,
# or by the date that year's annual return is filed, if that is earlier. The annual-return dates are recorded in
# Finance setup. GST financial years run April to March whatever the company's own books use.

ANNUAL_RETURNS_KEY = "finance.annual_returns"


def gst_year(d: date) -> str:
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{str(start + 1)[2:]}"


def credit_note_deadline(s: Session, invoice_date: date) -> tuple[date, str]:
    from ..platform import tenant_config

    fy = gst_year(invoice_date)
    nov = date(int(fy[:4]) + 1, 11, 30)
    filed = tenant_config.get(s, ANNUAL_RETURNS_KEY, {}).get(fy)
    if filed and date.fromisoformat(filed) < nov:
        return date.fromisoformat(filed), f"the date the annual return for {fy} was filed"
    return nov, f"30 November after financial year {fy}"


def credit_note(s: Session, poster: Poster, *, invoice_id: Any, amount: Decimal, reason: str, note: str, on: date) -> str:
    """Reduce a customer invoice: revenue and its GST are reversed in the invoice's own proportions (same HSN/SAC,
    rates and CGST/SGST or IGST), and the credit settles that much of the invoice. Up to what is still unpaid."""
    from . import setup

    amount = _check_amount(amount, "the amount before GST")
    _check_date(on, s)
    _lock(s, invoice_id)
    inv = s.execute(text("SELECT id, number, doc_date, party_id, project_code, taxable, gst, cgst, sgst, igst, tax_lines, "
                         "place_of_supply, bill_to, ship_to FROM finance_documents WHERE id = :i AND doc_type = 'customer_invoice'"),
                    {"i": invoice_id}).first()
    if not inv:
        raise FinanceError("Invoice not found.", 404)
    if on < inv.doc_date:
        raise FinanceError("The credit note cannot be dated before the invoice.")
    deadline, why = credit_note_deadline(s, inv.doc_date)
    if on > deadline:
        raise FinanceError(f"{inv.number} is from financial year {gst_year(inv.doc_date)}. A GST credit note against it had to be "
                           f"issued by {deadline:%d %b %Y} ({why}, section 34 of the CGST Act), so its GST can no longer be "
                           "reduced. Agree any settlement with your CA.")
    label = _note_reason(reason, note, CREDIT_REASONS)
    credited = money(s.execute(text("SELECT COALESCE(SUM(taxable), 0) FROM finance_documents WHERE against_id = :i"),
                               {"i": inv.id}).scalar_one())
    room = money(inv.taxable) - credited
    if amount > room:
        raise FinanceError(f"Only ₹{fmt(room)} of {inv.number} before GST is left to credit.")
    ratio = amount / Decimal(inv.taxable)
    kind = "intra" if Decimal(inv.cgst) + Decimal(inv.sgst) > 0 else "inter"
    src = inv.tax_lines or [{"description": "", "hsn_sac": setup.tax(s)["single"]["code"], "taxable": str(inv.taxable),
                             "rate": setup.plain((Decimal(inv.gst) / Decimal(inv.taxable) * 100).quantize(Decimal("0.01")))}]
    lines, left = [], amount
    for i, ln in enumerate(src):
        part = left if i == len(src) - 1 else money(Decimal(ln["taxable"]) * ratio)
        left -= part
        g = money(part * Decimal(ln["rate"]) / 100)
        c, sg, ig = setup.split_gst(g, kind)
        lines.append({"description": ln.get("description") or "", "hsn_sac": ln["hsn_sac"], "taxable": str(part), "rate": ln["rate"],
                      "gst": str(g), "cgst": str(c), "sgst": str(sg), "igst": str(ig)})
    cgst = sum((Decimal(x["cgst"]) for x in lines), ZERO)
    sgst = sum((Decimal(x["sgst"]) for x in lines), ZERO)
    igst = sum((Decimal(x["igst"]) for x in lines), ZERO)
    gst = cgst + sgst + igst
    total = amount + gst
    due = outstanding(s, inv.id)
    if total > due:
        raise FinanceError(f"{inv.number} has ₹{fmt(due)} unpaid; this note comes to ₹{fmt(total)} with GST. "
                           "A credit note can reduce only what is still unpaid.")
    doc_id, number = str(uuid.uuid4()), next_number(s, PREFIX["customer_credit_note"])
    jid = poster.post(f"DOC-{doc_id}", "CUSTOMER_CREDIT_NOTE", on, number,
                      {"revenue": amount, "cgst": cgst, "sgst": sgst, "igst": igst, "total": total}, {}, {"project": inv.project_code})
    _insert(s, doc_id, "customer_credit_note", number, on, party_id=inv.party_id, project=inv.project_code,
            description=f"Credit note against {inv.number}: {label}", taxable=amount, gst=gst, total=total, journal_id=jid,
            by=poster.by, cgst=cgst, sgst=sgst, igst=igst, lines=lines, place=inv.place_of_supply, bill_to=inv.bill_to,
            ship_to=inv.ship_to, against_id=inv.id, reason=label)
    _allocate(s, doc_id, str(inv.id), total)
    return doc_id


def debit_note(s: Session, poster: Poster, *, bill_id: Any, amount: Decimal, reason: str, note: str, on: date) -> str:
    """Reduce a supplier bill: its cost, input GST (or GST not claimed) and TDS are reversed in the bill's own
    proportions, and the note settles that much of the bill. Up to what is still unpaid."""
    amount = _check_amount(amount, "the amount before GST")
    _check_date(on, s)
    _lock(s, bill_id)
    b = s.execute(text("SELECT id, number, doc_date, vendor_id, project_code, bill_kind, taxable, gst, tds, cgst, sgst, igst, "
                       "COALESCE(gst_treatment, 'itc') AS treatment FROM finance_documents WHERE id = :i AND doc_type = 'vendor_bill'"),
                  {"i": bill_id}).first()
    if not b:
        raise FinanceError("Bill not found.", 404)
    if on < b.doc_date:
        raise FinanceError("The debit note cannot be dated before the bill.")
    label = _note_reason(reason, note, DEBIT_REASONS)
    debited = money(s.execute(text("SELECT COALESCE(SUM(taxable), 0) FROM finance_documents WHERE against_id = :i"),
                              {"i": b.id}).scalar_one())
    room = money(b.taxable) - debited
    if amount > room:
        raise FinanceError(f"Only ₹{fmt(room)} of {b.number} before GST is left to reduce.")
    ratio = amount / Decimal(b.taxable)
    gst = money(Decimal(b.gst) * ratio)
    tds = money(Decimal(b.tds) * ratio)
    if Decimal(b.cgst) + Decimal(b.sgst) > 0:
        cgst = money(gst / 2)
        sgst, igst = gst - cgst, ZERO
    else:
        cgst, sgst, igst = ZERO, ZERO, gst
    total = amount + gst - tds
    due = outstanding(s, b.id)
    if total > due:
        raise FinanceError(f"{b.number} has ₹{fmt(due)} unpaid; this note comes to ₹{fmt(total)}. "
                           "A debit note can reduce only what is still unpaid.")
    claim = b.treatment == "itc"
    gst_to_project = gst if b.treatment == "no_itc" and b.project_code else ZERO
    amounts = {"payable": total, "tds": tds,
               "cost_project": (amount + gst_to_project) if b.project_code else ZERO,
               "cost_stock": ZERO if b.project_code else amount,
               "cgst": cgst if claim else ZERO, "sgst": sgst if claim else ZERO, "igst": igst if claim else ZERO,
               "gst_cost_other": gst if b.treatment == "no_itc" and not b.project_code else ZERO}
    doc_id, number = str(uuid.uuid4()), next_number(s, PREFIX["supplier_debit_note"])
    jid = poster.post(f"DOC-{doc_id}", "SUPPLIER_DEBIT_NOTE", on, number, amounts, {},
                      {"project": b.project_code} if b.project_code else {})
    _insert(s, doc_id, "supplier_debit_note", number, on, vendor_id=b.vendor_id, project=b.project_code, bill_kind=b.bill_kind,
            description=f"Debit note against {b.number}: {label}", taxable=amount, gst=gst, tds=tds, total=total, journal_id=jid,
            by=poster.by, cgst=cgst, sgst=sgst, igst=igst, gst_treatment=b.treatment, against_id=b.id, reason=label)
    _allocate(s, doc_id, str(b.id), total)
    return doc_id
