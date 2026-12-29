import type { IssueReq } from "./supply";
// Approvals inbox and pending business-rule changes.
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import type { BillMatch, MaterialRequest, OrderRow } from "./supply";

export type InboxOrder = OrderRow & { kind: "purchase_order"; duty: string; acting_as: "holder" | "delegate"; submitted_at: string | null; over_budget: boolean };
export type InboxRequest = MaterialRequest & { kind: "material_request"; acting_as: "holder" | "delegate" };

export type InboxQuote = {
  id: string; kind: "quotation"; title: string; duty: string; acting_as: "holder" | "delegate"; price: string; margin_pct: string;
  submitted_by: string; submitted_at: string | null; reason: string;
};
export type PendingChange = { id: string; area: string; area_label: string; summary: string; proposed_by: string; proposed_at: string };
export type InboxPlan = { project: string; title: string; submitted_by: string; submitted_at: string; finish: string | null; acting_as: string; kind?: "plan" | "revision" };
export type InboxChange = { id: string; number: string; project: string; kind: "customer" | "materials"; kind_label: string; title: string;
  contract_change: string; cost_change: string | null; duty: string; acting_as: "holder" | "delegate"; submitted_by: string; submitted_at: string | null };
export type InboxWork = { id: string; number: string; project: string; vendor: string; title: string; taxable: string; duty: string;
  acting_as: "holder" | "delegate"; submitted_by: string; submitted_at: string | null };
export type Inbox = {
  duties: { duty: string; label: string; acting_as: "holder" | "delegate" }[];
  quotes: InboxQuote[]; changes: PendingChange[]; plans?: InboxPlan[]; orders?: InboxOrder[]; requests?: InboxRequest[]; held_bills?: BillMatch[]; change_orders?: InboxChange[]; work_orders?: InboxWork[]; material_requests?: IssueReq[]; count: number;
};

export const useInbox = (enabled = true) =>
  useQuery({ queryKey: ["approvals"], queryFn: () => api<Inbox>("/api/approvals"), refetchInterval: 60_000, staleTime: 15_000, enabled });
