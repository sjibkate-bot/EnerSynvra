import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

export type ChangeKind = "customer" | "materials";
export type ChangeStatus = "draft" | "pending_approval" | "approved" | "cancelled";
export type ChangeLine = {
  action: "add" | "change" | "remove"; material_id: string | null; item_code: string | null; name: string; category: string; unit: string;
  qty_from: string; qty_to: string; budget_rate: string | null; value: string | null;
};
export type ChangeRow = {
  id: string; number: string; project: string; kind: ChangeKind; kind_label: string; title: string; status: ChangeStatus; status_label: string;
  contract_change: string; cost_change: string | null; lines: number; created_by: string; created_at: string; approved_at: string | null; returned: boolean;
};
export type ChangeOrder = ChangeRow & {
  reason: string; line_items: ChangeLine[]; materials_change: string | null; other_cost: string | null; other_cost_note: string;
  billing: "own" | "spread" | null; billing_label: string; new_target: string | null; customer_ref: string; design_id: string | null;
  return_note: string | null; project_name: string; customer: string; contract_value: string; budget_cost: string | null; target: string;
  submitted_by: string | null; margin_change: string | null; signed_copy: boolean; chain: string[];
  steps: { duty: string; status: string; by: string | null; as: string | null; note: string | null; at: string | null }[];
  can_decide: boolean; acting_as: string | null; waiting_for: string | null;
  applied: null | { budget_from?: string; budget_to?: string; contract_from?: string; contract_to?: string; target_from?: string; target_to?: string;
    milestones?: { name: string; from: string; to: string }[] };
};
export type ProjectChanges = {
  project: string; name: string; customer: string; open: boolean; contract_value: string; budget_cost: string | null;
  approved_contract_change: string; approved_cost_change: string | null; new_design: { id: string; label: string } | null; items: ChangeRow[];
};
export type DesignProposal = { design_id: string; design: string; won_revision: number; approved_at: string | null; already: string | null; lines: ChangeLine[] };

export const STATUS_PILL: Record<ChangeStatus, string> = {
  draft: "pill", pending_approval: "pill pill-warning", approved: "pill pill-good", cancelled: "pill",
};

export const useProjectChanges = (code: string) =>
  useQuery({ queryKey: ["changes", code], queryFn: () => api<ProjectChanges>(`/api/execution/projects/${code}/change-orders`) });
export const useChange = (id: string) =>
  useQuery({ queryKey: ["change", id], queryFn: () => api<ChangeDraftData>(`/api/execution/change-orders/${id}`) });
export type EditMaterial = { id: string; item_code: string | null; name: string; category_label: string; unit: string; qty: string; floor: string; budget_rate: string | null };
export type EditItem = { code: string; name: string; unit: string; category_label: string; unit_cost: string | null };
export type ChangeDraftData = ChangeOrder & { materials?: EditMaterial[]; items?: EditItem[] };
