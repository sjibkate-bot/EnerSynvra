"""Starting chart of accounts and posting rules for an Indian C&I solar EPC.

Account codes are examples, not a prescribed chart: a company changes them in Finance setup.
The rules never name an account directly; they name a purpose ("receivable", "output_cgst"),
and the company's approved account mapping decides which account each purpose posts to.
GST is posted as CGST and SGST within the company's state and as IGST across states.
Tax treatment must be confirmed by a CA before any customer use.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from ..chart import ChartOfAccounts
from ..engine import PostingEngine
from ..models import Account, AccountRef, AccountType, PostingEvent, PostingRule, RuleLine, Side
from ..rules import RuleBook

COMPANY = "IN01"
FY_START = date(2026, 4, 1)
AUTHOR = "finance.controller"
APPROVER = "cfo"

# code, name, type, group (the group places the account in the chart-of-accounts tree)
CHART: list[tuple[str, str, AccountType, str]] = [
    ("110100", "Bank - current account", AccountType.ASSET, "Bank and cash"),
    ("120100", "Trade receivables", AccountType.ASSET, "Receivables"),
    ("130100", "Inventory - solar panels", AccountType.ASSET, "Inventory"),
    ("130900", "Inventory - other materials", AccountType.ASSET, "Inventory"),
    ("131000", "Project work in progress", AccountType.ASSET, "Inventory"),
    ("140100", "Input IGST", AccountType.ASSET, "Taxes recoverable"),
    ("140110", "Input CGST", AccountType.ASSET, "Taxes recoverable"),
    ("140120", "Input SGST", AccountType.ASSET, "Taxes recoverable"),
    ("140300", "TDS deducted by customers", AccountType.ASSET, "Taxes recoverable"),
    ("210100", "Trade payables", AccountType.LIABILITY, "Payables"),
    ("210200", "Goods received not invoiced", AccountType.LIABILITY, "Payables"),
    ("220100", "Output IGST", AccountType.LIABILITY, "Duties and taxes"),
    ("220110", "Output CGST", AccountType.LIABILITY, "Duties and taxes"),
    ("220120", "Output SGST", AccountType.LIABILITY, "Duties and taxes"),
    ("230100", "Customer advances", AccountType.LIABILITY, "Advances"),
    ("240100", "Accrued expenses", AccountType.LIABILITY, "Provisions"),
    ("240200", "TDS payable", AccountType.LIABILITY, "Duties and taxes"),
    ("310100", "Share capital", AccountType.EQUITY, "Capital"),
    ("320100", "Retained earnings", AccountType.EQUITY, "Reserves"),
    ("410100", "Project revenue", AccountType.INCOME, "Revenue from projects"),
    ("510100", "Project cost of sales", AccountType.EXPENSE, "Direct costs"),
    ("520100", "GST not claimable", AccountType.EXPENSE, "Taxes not recoverable"),
    ("530100", "Office and administration expenses", AccountType.EXPENSE, "Indirect expenses"),
    ("150100", "Tools, equipment and other assets", AccountType.ASSET, "Fixed assets"),
    ("210300", "Retention payable to subcontractors", AccountType.LIABILITY, "Payables"),
]
ACCOUNTS = [Account(code, name, typ) for code, name, typ, _ in CHART]
GROUPS = {code: group for code, _, _, group in CHART}

# What each posting purpose means, the type of account it must use, and the starting account.
PURPOSES: list[tuple[str, str, AccountType, str]] = [
    ("bank", "Bank account for receipts and payments", AccountType.ASSET, "110100"),
    ("receivable", "What customers owe", AccountType.ASSET, "120100"),
    ("customer_advances", "Advances received from customers", AccountType.LIABILITY, "230100"),
    ("revenue", "Project revenue", AccountType.INCOME, "410100"),
    ("output_cgst", "GST charged: CGST", AccountType.LIABILITY, "220110"),
    ("output_sgst", "GST charged: SGST", AccountType.LIABILITY, "220120"),
    ("output_igst", "GST charged: IGST", AccountType.LIABILITY, "220100"),
    ("tds_receivable", "TDS deducted by customers", AccountType.ASSET, "140300"),
    ("payables", "What we owe suppliers", AccountType.LIABILITY, "210100"),
    ("grni", "Goods received, not yet billed", AccountType.LIABILITY, "210200"),
    ("input_cgst", "GST paid: CGST", AccountType.ASSET, "140110"),
    ("input_sgst", "GST paid: SGST", AccountType.ASSET, "140120"),
    ("input_igst", "GST paid: IGST", AccountType.ASSET, "140100"),
    ("tds_payable", "TDS deducted from suppliers", AccountType.LIABILITY, "240200"),
    ("gst_no_itc", "GST paid with no input credit, not charged to a project", AccountType.EXPENSE, "520100"),
    ("inventory_panels", "Stock of solar panels", AccountType.ASSET, "130100"),
    ("inventory_other", "Stock of other materials", AccountType.ASSET, "130900"),
    ("wip", "Project work in progress", AccountType.ASSET, "131000"),
    ("accrued", "Costs accrued, not yet billed", AccountType.LIABILITY, "240100"),
    ("cost_of_sales", "Project cost of sales", AccountType.EXPENSE, "510100"),
    ("overheads", "Office and overhead purchases", AccountType.EXPENSE, "530100"),
    ("fixed_assets", "Company assets bought", AccountType.ASSET, "150100"),
    ("retention_payable", "Retention held from subcontractors", AccountType.LIABILITY, "210300"),
]
DEFAULT_MAPPING: dict[str, str] = {k: code for k, _, _, code in PURPOSES}


def chart() -> ChartOfAccounts:
    return ChartOfAccounts(COMPANY, list(ACCOUNTS))


def account_names() -> dict[str, str]:
    return {a.code: a.name for a in ACCOUNTS}


BANK = AccountRef(from_attribute="bank_account")
DR, CR = Side.DEBIT, Side.CREDIT


def rules(mapping: dict[str, str] | None = None, version: int = 1) -> list[PostingRule]:
    """The posting rules, with each purpose posted to the account the mapping names."""
    m = {**DEFAULT_MAPPING, **(mapping or {})}

    def acc(purpose: str) -> AccountRef:
        return AccountRef(code=m[purpose])

    def rule(rule_id: str, event_type: str, lines: list[RuleLine], **kw: object) -> PostingRule:
        return PostingRule(rule_id=rule_id, version=version, company=COMPANY, event_type=event_type,
                           effective_from=FY_START, lines=tuple(lines), author=AUTHOR, **kw)  # type: ignore[arg-type]

    return [
        rule("AR-ADVANCE", "CUSTOMER_ADVANCE_RECEIVED", [
            RuleLine(DR, BANK, "amount", "Advance received"),
            RuleLine(CR, acc("customer_advances"), "amount", "Customer advance"),
        ], description="Customer advance: liability until earned"),
        rule("PO-APPROVED", "PO_APPROVED", [], non_posting=True,
             description="Purchase order approval is a commitment, not a GL entry"),
        rule("GRN-GENERAL", "GRN_POSTED", [
            RuleLine(DR, acc("inventory_other"), "value", "Stock received"),
            RuleLine(CR, acc("grni"), "value", "GRNI"),
        ], selectors={"document_type": "PO"}, required_dimensions=frozenset({"warehouse"}),
            description="Goods receipt against PO, any item class"),
        rule("GRN-SOLAR-PANEL", "GRN_POSTED", [
            RuleLine(DR, acc("inventory_panels"), "value", "Panels received"),
            RuleLine(CR, acc("grni"), "value", "GRNI"),
        ], selectors={"document_type": "PO", "item_class": "SOLAR_PANEL"},
            required_dimensions=frozenset({"warehouse"}),
            description="Blueprint example: GRN + PO + SOLAR_PANEL -> inventory / GRNI"),
        rule("GRN-OVERHEAD", "GRN_POSTED", [
            RuleLine(DR, acc("overheads"), "value", "Office and overhead purchase"),
            RuleLine(CR, acc("grni"), "value", "GRNI"),
        ], selectors={"document_type": "PO_OVERHEAD"}, required_dimensions=frozenset({"cost_centre"}),
            description="Goods or services for the office and overheads, charged to a cost centre when received"),
        rule("GRN-ASSET", "GRN_POSTED", [
            RuleLine(DR, acc("fixed_assets"), "value", "Company asset received"),
            RuleLine(CR, acc("grni"), "value", "GRNI"),
        ], selectors={"document_type": "PO_ASSET"},
            description="A company asset (tool, equipment, vehicle) received against a purchase order"),
        rule("AP-BILL", "VENDOR_BILL_POSTED", [
            RuleLine(DR, acc("grni"), "goods", "Clear GRNI"),
            RuleLine(DR, acc("input_cgst"), "cgst", "Input CGST"),
            RuleLine(DR, acc("input_sgst"), "sgst", "Input SGST"),
            RuleLine(DR, acc("input_igst"), "igst", "Input IGST"),
            RuleLine(DR, acc("wip"), "gst_cost_project", "GST with no input credit, to the project"),
            RuleLine(DR, acc("gst_no_itc"), "gst_cost_other", "GST with no input credit"),
            RuleLine(CR, acc("tds_payable"), "tds", "TDS deducted"),
            RuleLine(CR, acc("payables"), "payable", "Vendor payable"),
        ], description="Vendor bill matched to receipt; tax lines drop out when zero"),
        rule("AP-BILL-SERVICE", "VENDOR_BILL_POSTED", [
            RuleLine(DR, acc("wip"), "goods", "Subcontract work to project"),
            RuleLine(DR, acc("input_cgst"), "cgst", "Input CGST"),
            RuleLine(DR, acc("input_sgst"), "sgst", "Input SGST"),
            RuleLine(DR, acc("input_igst"), "igst", "Input IGST"),
            RuleLine(DR, acc("wip"), "gst_cost_project", "GST with no input credit, to the project"),
            RuleLine(DR, acc("gst_no_itc"), "gst_cost_other", "GST with no input credit"),
            RuleLine(CR, acc("tds_payable"), "tds", "TDS deducted"),
            RuleLine(CR, acc("payables"), "payable", "Vendor payable"),
        ], selectors={"bill_type": "SERVICE"}, required_dimensions=frozenset({"project"}),
            description="Subcontractor or service bill charged straight to the project"),
        rule("AP-BILL-SUBCONTRACT", "VENDOR_BILL_POSTED", [
            RuleLine(DR, acc("wip"), "goods", "Measured work to project"),
            RuleLine(DR, acc("input_cgst"), "cgst", "Input CGST"),
            RuleLine(DR, acc("input_sgst"), "sgst", "Input SGST"),
            RuleLine(DR, acc("input_igst"), "igst", "Input IGST"),
            RuleLine(DR, acc("wip"), "gst_cost_project", "GST with no input credit, to the project"),
            RuleLine(CR, acc("tds_payable"), "tds", "TDS deducted"),
            RuleLine(CR, acc("retention_payable"), "retention", "Retention held"),
            RuleLine(CR, acc("payables"), "payable", "Subcontractor payable"),
        ], selectors={"bill_type": "SUBCONTRACT"}, required_dimensions=frozenset({"project"}),
            description="A subcontractor's bill for certified measured work: charged to the project, with retention held back"),
        rule("AP-RETENTION-RELEASE", "RETENTION_RELEASED", [
            RuleLine(DR, acc("retention_payable"), "amount", "Retention released"),
            RuleLine(CR, acc("payables"), "amount", "Now payable to the subcontractor"),
        ], required_dimensions=frozenset({"project"}),
            description="Retention held on a work order becomes payable, usually after handover"),
        rule("AP-PAYMENT", "SUPPLIER_PAYMENT", [
            RuleLine(DR, acc("payables"), "amount", "Settle payable"),
            RuleLine(CR, BANK, "amount", "Paid"),
        ]),
        rule("INV-ISSUE-GENERAL", "MATERIAL_ISSUED", [
            RuleLine(DR, acc("wip"), "cost", "Material to project"),
            RuleLine(CR, acc("inventory_other"), "cost", "Stock issued"),
        ], required_dimensions=frozenset({"project", "warehouse"})),
        rule("INV-ISSUE-SOLAR-PANEL", "MATERIAL_ISSUED", [
            RuleLine(DR, acc("wip"), "cost", "Panels to project"),
            RuleLine(CR, acc("inventory_panels"), "cost", "Panels issued"),
        ], selectors={"item_class": "SOLAR_PANEL"}, required_dimensions=frozenset({"project", "warehouse"})),
        rule("INV-RETURN-GENERAL", "MATERIAL_RETURNED", [
            RuleLine(DR, acc("inventory_other"), "cost", "Surplus back in the store"),
            RuleLine(CR, acc("wip"), "cost", "Material off the project"),
        ], required_dimensions=frozenset({"project", "warehouse"}),
            description="Surplus material comes back from site to the store: the project's cost goes down by its value"),
        rule("INV-RETURN-SOLAR-PANEL", "MATERIAL_RETURNED", [
            RuleLine(DR, acc("inventory_panels"), "cost", "Panels back in the store"),
            RuleLine(CR, acc("wip"), "cost", "Panels off the project"),
        ], selectors={"item_class": "SOLAR_PANEL"}, required_dimensions=frozenset({"project", "warehouse"})),
        rule("INV-COUNT-SHORT", "STOCK_COUNT_SHORT", [
            RuleLine(DR, acc("overheads"), "value", "Stock short on physical count"),
            RuleLine(CR, acc("inventory_other"), "value", "Stock written down to the count"),
        ], required_dimensions=frozenset({"warehouse"}),
            description="A store count finds less than the books: the shortage is written off as a loss"),
        rule("INV-COUNT-SHORT-PANEL", "STOCK_COUNT_SHORT", [
            RuleLine(DR, acc("overheads"), "value", "Panels short on physical count"),
            RuleLine(CR, acc("inventory_panels"), "value", "Panels written down to the count"),
        ], selectors={"item_class": "SOLAR_PANEL"}, required_dimensions=frozenset({"warehouse"})),
        rule("INV-COUNT-EXCESS", "STOCK_COUNT_EXCESS", [
            RuleLine(DR, acc("inventory_other"), "value", "Stock found on physical count"),
            RuleLine(CR, acc("overheads"), "value", "Count gain"),
        ], required_dimensions=frozenset({"warehouse"}),
            description="A store count finds more than the books: the excess is brought into stock"),
        rule("INV-COUNT-EXCESS-PANEL", "STOCK_COUNT_EXCESS", [
            RuleLine(DR, acc("inventory_panels"), "value", "Panels found on physical count"),
            RuleLine(CR, acc("overheads"), "value", "Count gain"),
        ], selectors={"item_class": "SOLAR_PANEL"}, required_dimensions=frozenset({"warehouse"})),
        rule("AP-PRICE-DIFF", "PURCHASE_PRICE_DIFFERENCE", [
            RuleLine(DR, acc("wip"), "difference", "Bill above (below) order value, to project"),
            RuleLine(CR, acc("grni"), "difference", "GRNI back to order value"),
        ], required_dimensions=frozenset({"project"}),
            description="A supplier bill that differs from the order value of the goods received: the difference is the "
                        "project's cost, and goods received not billed clears at exactly what the receipt put there"),
        rule("AP-PRICE-DIFF-OVERHEAD", "PURCHASE_PRICE_DIFFERENCE", [
            RuleLine(DR, acc("overheads"), "difference", "Bill above (below) order value, to the cost centre"),
            RuleLine(CR, acc("grni"), "difference", "GRNI back to order value"),
        ], selectors={"charge_to": "overhead"}, required_dimensions=frozenset({"cost_centre"})),
        rule("AP-PRICE-DIFF-ASSET", "PURCHASE_PRICE_DIFFERENCE", [
            RuleLine(DR, acc("fixed_assets"), "difference", "Bill above (below) order value, to the asset"),
            RuleLine(CR, acc("grni"), "difference", "GRNI back to order value"),
        ], selectors={"charge_to": "asset"}),
        rule("PRJ-ACCRUAL", "PROJECT_COST_ACCRUED", [
            RuleLine(DR, acc("wip"), "amount", "Labour / subcontract"),
            RuleLine(CR, acc("accrued"), "amount", "Accrued"),
        ], required_dimensions=frozenset({"project"})),
        rule("PRJ-RECOGNISE", "PROJECT_COST_RECOGNISED", [
            RuleLine(DR, acc("cost_of_sales"), "amount", "Cost of sales"),
            RuleLine(CR, acc("wip"), "amount", "Release WIP"),
        ], required_dimensions=frozenset({"project"})),
        rule("AR-INVOICE", "CUSTOMER_INVOICE_POSTED", [
            RuleLine(DR, acc("receivable"), "receivable", "Invoice"),
            RuleLine(CR, acc("revenue"), "revenue", "Revenue"),
            RuleLine(CR, acc("output_cgst"), "cgst", "Output CGST"),
            RuleLine(CR, acc("output_sgst"), "sgst", "Output SGST"),
            RuleLine(CR, acc("output_igst"), "igst", "Output IGST"),
        ], required_dimensions=frozenset({"project"})),
        rule("AR-ADVANCE-APPLY", "CUSTOMER_ADVANCE_APPLIED", [
            RuleLine(DR, acc("customer_advances"), "amount", "Apply advance"),
            RuleLine(CR, acc("receivable"), "amount", "Settle invoice"),
        ]),
        rule("AR-CREDIT-NOTE", "CUSTOMER_CREDIT_NOTE", [
            RuleLine(DR, acc("revenue"), "revenue", "Revenue reduced"),
            RuleLine(DR, acc("output_cgst"), "cgst", "Output CGST reversed"),
            RuleLine(DR, acc("output_sgst"), "sgst", "Output SGST reversed"),
            RuleLine(DR, acc("output_igst"), "igst", "Output IGST reversed"),
            RuleLine(CR, acc("receivable"), "total", "Credit to the customer"),
        ], required_dimensions=frozenset({"project"}), description="Credit note against a customer invoice"),
        rule("AP-DEBIT-NOTE", "SUPPLIER_DEBIT_NOTE", [
            RuleLine(DR, acc("payables"), "payable", "Owed to the supplier reduced"),
            RuleLine(DR, acc("tds_payable"), "tds", "TDS on the reduced amount reversed"),
            RuleLine(CR, acc("wip"), "cost_project", "Project cost reduced"),
            RuleLine(CR, acc("inventory_other"), "cost_stock", "Stock cost reduced"),
            RuleLine(CR, acc("input_cgst"), "cgst", "Input CGST reversed"),
            RuleLine(CR, acc("input_sgst"), "sgst", "Input SGST reversed"),
            RuleLine(CR, acc("input_igst"), "igst", "Input IGST reversed"),
            RuleLine(CR, acc("gst_no_itc"), "gst_cost_other", "GST not claimable reduced"),
        ], description="Debit note against a supplier bill"),
        rule("AR-RECEIPT", "CUSTOMER_RECEIPT", [
            RuleLine(DR, BANK, "amount", "Received"),
            RuleLine(DR, acc("tds_receivable"), "tds", "TDS deducted by customer"),
            RuleLine(CR, acc("receivable"), "settled", "Settle invoice"),
        ]),
    ]


def rule_book(mapping: dict[str, str] | None = None, version: int = 1, approver: str = APPROVER) -> RuleBook:
    """The rule book for a mapping. Rule versions follow the mapping's version, so a journal shows
    which approved mapping posted it; earlier versions are kept as drafts only to number the current one."""
    book = RuleBook()
    for v in range(1, version + 1):
        for r in rules(mapping, v):
            book.propose(r)
    for r in rules(mapping, version):
        book.approve(r.rule_id, version, approver if approver != AUTHOR else APPROVER)
    return book


def fixed_clock() -> datetime:
    return datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc)


def engine() -> PostingEngine:
    return PostingEngine(chart(), rule_book(), clock=fixed_clock)


PROJECT = {"project": "PRJ-001"}
SITE = {"project": "PRJ-001", "warehouse": "WH-01"}
BANK_ATTR = {"bank_account": "110100"}


def ev(key: str, event_type: str, day: date, doc: str, amounts: dict[str, str],
       attributes: dict[str, str] | None = None, dimensions: dict[str, str] | None = None) -> PostingEvent:
    return PostingEvent.of(key, COMPANY, event_type, day, doc, amounts, attributes, dimensions)


def golden_scenario() -> list[PostingEvent]:
    """The blueprint's section 12 scenario: one project from advance to final receipt (INR, ex GST unless stated)."""
    return [
        ev("E01", "CUSTOMER_ADVANCE_RECEIVED", date(2026, 7, 1), "RCPT-0001", {"amount": "100000"}, BANK_ATTR, PROJECT),
        ev("E02", "PO_APPROVED", date(2026, 7, 2), "PO-0001", {"commitment": "200000"}, {"document_type": "PO"}, PROJECT),
        ev("E03", "GRN_POSTED", date(2026, 7, 10), "GRN-0001", {"value": "200000"},
           {"document_type": "PO", "item_class": "SOLAR_PANEL"}, SITE),
        ev("E04", "VENDOR_BILL_POSTED", date(2026, 7, 12), "BILL-0001",
           {"goods": "200000", "cgst": "0", "sgst": "0", "igst": "36000", "gst_cost_project": "0", "gst_cost_other": "0",
            "tds": "0", "payable": "236000"}),
        ev("E05", "SUPPLIER_PAYMENT", date(2026, 7, 20), "PAY-0001", {"amount": "236000"}, BANK_ATTR),
        ev("E06", "MATERIAL_ISSUED", date(2026, 7, 22), "ISS-0001", {"cost": "150000"}, {"item_class": "SOLAR_PANEL"}, SITE),
        ev("E07", "PROJECT_COST_ACCRUED", date(2026, 7, 31), "SUBCON-0001", {"amount": "50000"}, {}, PROJECT),
        ev("E08", "PROJECT_COST_RECOGNISED", date(2026, 8, 5), "REC-0001", {"amount": "200000"}, {}, PROJECT),
        ev("E09", "CUSTOMER_INVOICE_POSTED", date(2026, 8, 5), "INV-0001",
           {"receivable": "354000", "revenue": "300000", "cgst": "27000", "sgst": "27000", "igst": "0"}, {}, PROJECT),
        ev("E10", "CUSTOMER_ADVANCE_APPLIED", date(2026, 8, 5), "ADJ-0001", {"amount": "100000"}, {}, PROJECT),
        ev("E11", "CUSTOMER_RECEIPT", date(2026, 8, 20), "RCPT-0002", {"amount": "254000", "tds": "0", "settled": "254000"},
           BANK_ATTR, PROJECT),
    ]


# Expected balances after the scenario, debit positive (blueprint "control totals").
GOLDEN_CONTROL_TOTALS = {
    "110100": "118000.00",   # bank: +1,00,000 - 2,36,000 + 2,54,000
    "120100": "0.00",        # AR settled
    "130100": "50000.00",    # inventory remaining
    "131000": "0.00",        # WIP released
    "140100": "36000.00",    # input IGST (supplier in another state)
    "210100": "0.00",        # AP settled
    "210200": "0.00",        # GRNI cleared
    "220110": "-27000.00",   # output CGST (credit)
    "220120": "-27000.00",   # output SGST (credit)
    "230100": "0.00",        # advance applied
    "240100": "-50000.00",   # accrued expense still outstanding
    "410100": "-300000.00",  # revenue (credit)
    "510100": "200000.00",   # cost of sales
}
