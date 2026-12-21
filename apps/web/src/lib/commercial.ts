// Commercial (quotations) API types and helpers.
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

export type QuoteStatus = "draft" | "pending_approval" | "approved" | "superseded";
export type QuoteLine = {
  code: string; name: string; category: string; unit: string; qty: string; unit_cost: string | null; unit_price: string;
  source: "design" | "added" | "freight"; cost?: string | null; price?: string; margin_pct?: string | null;
};
export type Term = { label: string; percent: string };
export type QuoteTotals = {
  cost: string | null; price: string; margin: string | null; margin_pct: string | null; gst_rate: string; gst: string; total: string;
  floor_pct: string; below_floor: boolean | null; loss_lines: string[];
};
export type QuoteSummary = {
  id: string; number: string; revision: number; status: QuoteStatus; status_label: string; opportunity_id: string;
  opportunity: string; customer: string; city: string; dc_kwp: string; kind?: "solar" | "water" | "panels"; capacity?: string | null; process_label?: string | null; price: string; total: string; margin_pct: string | null;
  below_floor: boolean | null; visibility?: Visibility; valid_until: string; updated_at: string; created_by: string; submitted_by: string | null; approved_by: string | null;
  waiting_for: string | null;
};
export type Quote = QuoteSummary & {
  lines: QuoteLine[]; totals: QuoteTotals; gst_rate: string; payment_terms: Term[]; tariff_per_kwh: string;
  customer_note: string; internal_note: string; submitted_at: string | null; submitted_email: string | null;
  approved_at: string | null; approval_note: string | null; created_at: string; gstin: string | null; segment: string; stage: string;
  design: { id: string; number: string; revision: number; status: string; dc_kwp: string; ac_kw: string; annual_kwh: string; yield_kwh_per_kwp: string;
            kind?: "solar" | "water" | "panels"; capacity?: string | null; process_label?: string | null; template?: string | null;
            flow_m3h?: string | null; standard?: string | null };
  proposal_groups: { label: string; amount: string }[];
  savings: { first_year: string; payback_years: string } | null;
  revisions: { id: string; revision: number; status: QuoteStatus; status_label: string; price: string }[];
  company: { name: string; legal_name: string; gstin: string; state: string };
  newer_design: boolean;
  approval: Approval;
  visibility: Visibility;
  bill_to: Address; ship_to: Address & { same_as_bill_to: boolean };
  place_of_supply: string; place_code: string; supply_type: "intra" | "inter";
  gst_split: { igst?: string; cgst?: string; sgst?: string };
  freight: Freight;
};
export type Address = { name: string; address: string; gstin: string; state: string; contact?: string };
export type FreightMode = "included" | "line" | "actuals";
export type Freight = { mode: FreightMode; amount: string | null; price: string; note: string };
export type Visibility = "full" | "margin" | "prices";
export type ApprovalStep = {
  seq: number; duty: string; label: string; status: "pending" | "approved" | "returned" | "cancelled"; reasons: string;
  holder: string | null; delegate: string | null; acted_by: string | null; acted_as: "holder" | "delegate" | null; note: string | null; acted_at: string | null;
};
export type Approval = {
  required: { name: string; describe: string; steps: string[] }[];
  needed: { duty: string; label: string; holder: string | null }[];
  steps: ApprovalStep[]; current: string | null; current_label: string | null; can_act: boolean; acting_as: string | null;
};
export type CommercialSetup = {
  margin_floor_pct: string; default_margin_pct: string; gst_rates: string[];
  added_categories: { key: string; label: string }[]; can_edit: boolean; visibility: Visibility;
  states: string[]; freight_modes: Record<FreightMode, string>;
};

export const useCommercialSetup = () =>
  useQuery({ queryKey: ["com", "setup"], queryFn: () => api<CommercialSetup>("/api/commercial/setup"), staleTime: 30_000 });

export const quotePill = (s: QuoteStatus) =>
  s === "approved" ? "pill-good" : s === "pending_approval" ? "pill-warning" : s === "draft" ? "pill-info" : "pill-muted";

/** The body the API takes for save and preview. */
export const quoteBody = (q: Pick<Quote, "lines" | "gst_rate" | "payment_terms" | "tariff_per_kwh" | "valid_until" | "customer_note" | "internal_note" | "bill_to" | "ship_to" | "freight">,
  extra: Record<string, unknown> = {}) => ({
  lines: q.lines.filter((l) => l.source !== "freight").map(({ code, name, category, unit, qty, unit_cost, unit_price, source }) => ({ code, name, category, unit, qty, unit_cost, unit_price, source })),
  gst_rate: q.gst_rate, payment_terms: q.payment_terms, tariff_per_kwh: q.tariff_per_kwh, valid_until: q.valid_until,
  customer_note: q.customer_note, internal_note: q.internal_note, bill_to: q.bill_to, ship_to: q.ship_to, freight: q.freight, ...extra,
});
