// CRM types and API hooks.
import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

export type Stage = { key: string; label: string; probability: number; open: boolean };
export type CrmMeta = {
  stages: Stage[];
  sources: { key: string; label: string; active: boolean }[];
  industries: string[];
  property_types: { key: string; label: string }[];
  states: string[];
  lost_reasons: string[];
  size_tiers: { key: string; label: string }[];
  owners: string[];
  contact_channels: { key: ContactChannel; label: string }[];
};

export type ContactChannel = "call" | "visit" | "meeting" | "whatsapp" | "email";

export type Lead = {
  id: string;
  kind: "solar" | "water" | "panels";
  kind_label: string;
  capacity_kld: string | null;
  panel_count: number | null;
  customer_type: "business" | "individual";
  property_type: string | null;
  property_label: string | null;
  company_name: string;
  contact_name: string;
  designation: string | null;
  phone: string | null;
  email: string | null;
  gstin: string | null;
  city: string;
  state: string;
  industry: string;
  source: string;
  source_label: string;
  tariff_category: "HT" | "LT" | null;
  monthly_bill_inr: string | null;
  sanctioned_load_kva: string | null;
  roof_area_sqm: string | null;
  estimated_kwp: string | null;
  notes: string;
  owner: string;
  status: "new" | "contacted" | "qualified" | "disqualified";
  disqualify_reason: string | null;
  opportunity_id: string | null;
  created_by: string;
  created_at: string;
  last_contacted_at: string | null;
  next_follow_up_on: string | null;
};

export type Opp = {
  id: string;
  title: string;
  customer_id: string;
  customer: string;
  city: string;
  segment: string;
  stage: string;
  stage_label: string;
  capacity_kwp: string;
  kind: "solar" | "water" | "panels";
  kind_label: string;
  capacity_kld: string | null;
  value: string;
  probability: number;
  weighted_value: string;
  owner: string;
  size_tier: string | null;
  expected_close: string | null;
  days_in_stage: number;
  lost_reason: string | null;
};

export type HistoryEntry = {
  from_stage: string | null;
  from_label: string | null;
  to_stage: string;
  to_label: string;
  note: string;
  changed_by: string;
  changed_at: string;
};

export type Estimate = {
  kwp: string | null;
  limited_by: "consumption" | "sanctioned_load" | "roof_area" | null;
  by_consumption: string | null;
  by_sanctioned_load: string | null;
  by_roof_area: string | null;
  indicative_value_inr: string | null;
  annual_units_kwh: string | null;
  assumptions: Record<string, string>;
};

export type Duplicate = {
  kind: "customer" | "lead";
  id: string;
  name: string;
  city: string;
  reasons: string[];
  status?: string;
  owner?: string;
};

export type SegmentCell = {
  industry: string;
  tier: string;
  customers: number;
  open_value: string;
  won_value: string;
  won: number;
  lost: number;
  open: number;
  win_rate_pct: string | null;
};

export type SegmentCustomer = {
  id: string;
  name: string;
  city: string;
  state: string;
  industry: string;
  tier: string;
  tariff_category: string | null;
  size_kwp: string | null;
  open_opportunities: number;
  open_value: string;
  won_value: string;
};

export type Segments = { tiers: { key: string; label: string }[]; cells: SegmentCell[]; customers: SegmentCustomer[] };

export function useMeta() {
  return useQuery({ queryKey: ["crm-meta"], queryFn: () => api<CrmMeta>("/api/crm/meta"), staleTime: 10 * 60_000 });
}

/**
 * A value that settles `ms` after it stops changing (for live checks while typing).
 * Compared by content, so a new object with the same fields does not restart the timer.
 */
export function useDebounced<T>(value: T, ms = 400): T {
  const key = JSON.stringify(value);
  const [settled, setSettled] = useState(key);
  useEffect(() => {
    const t = setTimeout(() => setSettled(key), ms);
    return () => clearTimeout(t);
  }, [key, ms]);
  return useMemo(() => JSON.parse(settled) as T, [settled]);
}

export const limitLabel: Record<string, string> = {
  consumption: "electricity use",
  sanctioned_load: "sanctioned load",
  roof_area: "roof area",
};

export const statusLabel: Record<Lead["status"], string> = {
  new: "New",
  contacted: "Contacted",
  qualified: "Qualified",
  disqualified: "Disqualified",
};

/** What a lead asks for, as people say it: estimated kWp, KLD, or a number of panels. */
export const leadSize = (l: { kind?: string; estimated_kwp: string | null; capacity_kld?: string | null; panel_count?: number | null }) =>
  l.kind === "water" ? (l.capacity_kld ? `${Number(l.capacity_kld).toLocaleString("en-IN")} KLD` : null)
    : l.kind === "panels" ? (l.panel_count ? `${l.panel_count} panel${l.panel_count === 1 ? "" : "s"}` : null)
    : l.estimated_kwp ? `${Number(l.estimated_kwp).toLocaleString("en-IN", { maximumFractionDigits: 2 })} kWp` : null;

/** An opportunity's size as people talk about it: kWp for solar, KLD for water treatment. */
export const oppCapacity = (o: { kind?: string; capacity_kwp: string; capacity_kld?: string | null }) =>
  o.kind === "water" ? `${Number(o.capacity_kld ?? 0).toLocaleString("en-IN")} KLD` : o.kind === "panels" ? "Control panels"
    : `${Number(o.capacity_kwp).toLocaleString("en-IN", { maximumFractionDigits: 2 })} kWp`;
export const KIND_OPTIONS: [string, string][] = [["solar", "Solar"], ["water", "Water treatment"], ["panels", "Control panels"]];
