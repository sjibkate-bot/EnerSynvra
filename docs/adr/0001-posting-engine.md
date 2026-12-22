# ADR 0001: Rule-driven posting engine as the accounting core

Date: 2026-12-13 · Status: accepted (proof of concept)

## Context

Enervelo must turn operational events (receipts, bills, issues, invoices,
receipts) into accounting entries without hard-coded account numbers, for
customers who keep Tally and, later, for customers on Enervelo's own ledger.

## Decision

1. **One posting engine, two destinations.** Events become balanced journals
   through configurable rules. Journals are later posted natively or exported
   to Tally; the engine does not change.
2. **Rules are data, versioned and effective-dated.** A rule selects events by
   type, company and attribute selectors. Resolution: highest priority, then most
   selectors; ties are errors.
3. **Maker-checker.** Rules enter as drafts; a different user approves. Drafts can
   be simulated but never affect live postings.
4. **Fail closed.** Any problem sends the event to an exception queue with a
   reason code. There is no suspense-account fallback.
5. **Exactly once.** The event key is the idempotency key. Retries return the
   original result; a reused key with different content is refused.
6. **Immutable journals.** Corrections are reversals that mirror the original
   journal's accounts and amounts, never re-derived from current rules.
7. **Decimal money only,** rounded half-up to two places at the boundary.

## Consequences

- Upstream modules (purchase, inventory, billing) must emit complete events,
  including the amounts each rule needs (for example `goods`, `input_gst`, `tds`,
  `payable` on a vendor bill). The engine checks the totals; it does not compute tax.
- The PostgreSQL store must write the journal, its lines and the processed-event
  marker in one transaction, with a unique constraint on `(company, event_key)`.
- Rule and template changes need finance sign-off and a simulator run on the
  golden dataset before approval.
