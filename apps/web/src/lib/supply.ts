// Procurement & supply: vendors and makes, project materials lists, requests for more, purchase orders.
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

export type Category = string;
export type Supply = { category: Category; makes: string[]; label?: string; lead_days?: number };
export type ChargeBasis = "amount" | "percent" | "included" | "paid_by_us";
export type Charge = { kind: string; label: string; basis: ChargeBasis; value: string; amount?: string; kind_label?: string; basis_label?: string };
export const CHARGE_KINDS: Record<string, string> = { freight: "Freight", packing: "Packing and forwarding", insurance: "Transit insurance", loading: "Loading and unloading", other: "Other charges" };
export const CHARGE_BASES: Record<ChargeBasis, string> = { amount: "Amount", percent: "% of goods value", included: "Included in rates", paid_by_us: "Paid by us separately" };
export type MsmeCategory = "micro" | "small" | "medium";
export type DocFile = { id: string; filename: string; uploaded_at: string };
export type VendorDoc = { category: string; label: string; required: boolean; files: DocFile[] };
export type Vendor = {
  id: string; name: string; gstin: string | null; city: string; category: string; payment_days: number; payment_terms: string;
  contact_name: string; phone: string; email: string; address: string; supplies: Supply[];
  pan: string | null; msme_category: MsmeCategory | null; msme_label: string | null; udyam_number: string | null; msme_trader: boolean;
  msme_protected: boolean;
  bank: { account_name: string; bank_name: string; account_number: string; ifsc: string; branch: string; masked: boolean };
  documents: VendorDoc[]; missing: string[]; charge_terms: Charge[];
  approved: boolean; approved_by: string | null; approved_as: string | null; approved_at: string | null;
  orders: number; ordered: string; approval_reset?: boolean; reset_because?: string[]; performance?: VendorPerformance;
};
export type VendorScore = { order: string; score: number; note: string; by: string; at: string };
export type VendorPerformance = {
  orders: number; score: string | null; scored: number; on_time_pct: string | null; deliveries: number; rejected_pct: string | null;
  price_vs_budget_pct: string | null; closed_orders: number; bills_held_pct: string | null; bills: number; recent_scores: VendorScore[];
};
export type VendorDetail = Vendor & { approver: string; can_approve: boolean; orders_list: OrderRow[]; performance: VendorPerformance };
export type Money = {
  budget: string; spent: string; committed: string; waiting: string; drafts: string; ordered_here: string;
  billed: string; left: string; over: boolean;
};
export type Material = {
  id: string; seq: number; item_code: string | null; name: string; category: Category; category_label: string; unit: string;
  qty: string; budget_rate: string; budget: string; source: "bom" | "request" | "order" | "change"; request_number: string | null;
  order_id?: string | null; order_number?: string | null; change_id?: string | null; change_number?: string | null; revised?: boolean;
  ordered: string; in_progress: string; left: string; ordered_value: string; received: string; ordered_at_budget: string; price_difference: string; in_progress_value: string;
  request_id?: string | null;
};
export type OrderStatus = "draft" | "pending_approval" | "approved" | "closed" | "cancelled";
export type OrderRow = {
  id: string; number: string; status: OrderStatus; status_label: string; waiting_for: string | null; project: string | null;
  project_name: string | null; charge_to: ChargeTo; charge_label: string | null; vendor: string; vendor_id: string; lines: number; summary: string; taxable: string; total: string;
  returned: boolean; delivery_date: string | null; created_by: string; created_at: string; approved_at: string | null;
  receipt?: "none" | "partial" | "full" | "closed" | null;
};
export type ChargeTo = "project" | "overhead" | "asset";
export type RequestLine = { item_code: string | null; name: string; category: Category; unit: string; qty: string; budget_rate: string;
  gst_rate?: string; hsn?: string };
export type MaterialRequest = {
  id: string; number: string; project: string | null; project_name: string | null; charge_to: ChargeTo; cost_centre: string | null;
  charge_label: string | null; ordered_on: string | null; lines: RequestLine[]; value: string; reason: string;
  status: "pending" | "approved" | "rejected" | "withdrawn"; status_label: string; requested_by: string; requested_email: string;
  requested_at: string; decided_by: string | null; decided_as: string | null; decided_at: string | null; decision_note: string | null;
};
export type RequestDetail = MaterialRequest & {
  materials: { id: string; name: string; qty: string; unit: string }[];
  orders: { id: string; number: string; status: string; status_label: string; vendor: string; lines: { name: string; qty: string; unit: string }[] }[];
  can_decide: boolean; can_withdraw: boolean;
};
export type OrderLine = {
  material_id: string; item_code: string | null; name: string; category: Category; category_label: string; unit: string;
  make: string; qty: string; rate: string; budget_rate: string; amount: string; hsn: string; gst_rate: string;
  promised_on?: string | null; lead_from?: "vendor" | "item" | "agreed" | null; extra?: boolean; reason?: string;
};
export type Step = {
  seq: number; duty: string; label: string; status: "pending" | "approved" | "returned" | "cancelled"; holder: string | null;
  acted_by: string | null; acted_as: string | null; note: string | null; acted_at: string | null;
};
export type Order = {
  id: string; number: string; status: OrderStatus; status_label: string; project: string | null; project_name: string | null;
  customer: string | null; city: string | null; site_state: string | null; charge_to: ChargeTo; cost_centre: string | null;
  charge_label: string | null; request_id: string | null; vendor: Vendor; lines: OrderLine[]; gst_rate: string; taxable: string; gst: string;
  total: string; delivery_date: string | null; deliver_to: "site" | "store" | "office"; terms: string; note: string; return_note: string | null;
  payment_terms: string; payment_days: number | null; gst_summary: { rate: string; taxable: string; gst: string }[];
  charges: Charge[]; goods_value: string; charges_total: string;
  closed: { by: string; at: string | null; reason: string; released: string; short: boolean } | null;
  rating?: { given: { score: number; note: string; by: string; at: string } | null; open: boolean };
  created_by: string; created_email: string; created_at: string; submitted_by: string | null; submitted_at: string | null;
  approved_at: string | null;
  budget: { none?: boolean;
    budget_for_lines: string; order_value: string; charges: string; difference: string;
    over_lines: { name: string; rate: string; budget_rate: string; over_by: string }[];
    unbudgeted?: { name: string; value: string; reason: string }[];
    project_budget: string; project_after: string; project_over_by: string;
  };
  approval: { policy: string; steps: Step[]; current: string | null; current_label: string | null; can_act: boolean; acting_as: string | null };
  materials?: Material[]; vendors?: Vendor[];
};
export type ProjectProcurement = {
  code: string; name: string; customer: string; city: string; stage: string; capacity_kwp: string; kind?: string; capacity_kld?: string | null; open: boolean; money: Money;
  templates?: { id: string; kind: string; name: string; min_capacity: string | null; max_capacity: string | null }[];
  materials: Material[]; materials_budget: string; plan: Plan; has_bom_source: boolean; orders: OrderRow[]; requests: MaterialRequest[];
  request_approver: string; can_decide_requests: boolean;
};
export type Overview = {
  projects: { code: string; name: string; customer: string; stage: string; materials: number; money: Money; plan: Plan | null }[];
  orders: OrderRow[]; requests: MaterialRequest[]; policy: { steps: string[]; gst_rate: string; terms: string; describe: string };
  categories: Record<Category, string>; vendor_approver: string; can_approve_vendors: boolean;
  general: { cost_centres: string[]; charge_to: Record<"overhead" | "asset", string>; asset_hint: string };
};
export type Item = { code: string; name: string; category: Category; unit: string; unit_cost: string; hsn: string; gst_rate: string; item_type: string };

export const CATEGORY_LABEL: Record<Category, string> = {
  module: "Modules", inverter: "Inverters", structure: "Mounting structures", cable: "Cables",
  bos: "Balance of system", battery: "Batteries", service: "Services and installation",
};
export const STATUS_PILL: Record<OrderStatus, string> = {
  draft: "pill", pending_approval: "pill pill-warning", approved: "pill pill-good", closed: "pill", cancelled: "pill",
};
export const REQUEST_PILL: Record<MaterialRequest["status"], string> = {
  pending: "pill pill-warning", approved: "pill pill-good", rejected: "pill pill-critical", withdrawn: "pill",
};

export const useOverview = () => useQuery({ queryKey: ["supply", "overview"], queryFn: () => api<Overview>("/api/supply/overview") });
export const useVendors = () =>
  useQuery({ queryKey: ["supply", "vendors"], queryFn: () => api<{ vendors: Vendor[]; categories: Record<Category, string>; approver: string; can_approve: boolean; msme_max_days: number }>("/api/supply/vendors") });
export const useVendor = (id: string) => useQuery({ queryKey: ["supply", "vendor", id], queryFn: () => api<VendorDetail>(`/api/supply/vendors/${id}`) });
export const useProjectProcurement = (code: string) =>
  useQuery({ queryKey: ["supply", "project", code], queryFn: () => api<ProjectProcurement>(`/api/supply/projects/${code}`) });
export const useOrder = (id: string) => useQuery({ queryKey: ["supply", "order", id], queryFn: () => api<Order>(`/api/supply/orders/${id}`) });
export const useItems = () => useQuery({ queryKey: ["supply", "items"], queryFn: () => api<Item[]>("/api/supply/items"), staleTime: 5 * 60_000 });

// ---- goods received, stock and issues, three-way match ----
export type ReceiptLine = {
  material_id: string; item_code: string | null; name: string; category: Category; category_label: string; unit: string; rate: string;
  landed_rate?: string; received: string; accepted: string; rejected: string; reject_reason: string; serials: string[];
};
export type Receipt = {
  id: string; number: string; order_id: string; order_number: string | null; project: string | null; charge_label?: string | null; vendor: string | null;
  location: "site" | "store" | "office"; received_on: string; challan_no: string; vehicle_no: string; lines: ReceiptLine[]; value: string;
  note: string; posted: boolean; rejected: boolean; created_by: string; created_at: string;
};
export type MatchLine = { material_id: string; name: string; unit: string; qty: string; rate: string; order_rate: string; receivable: string; amount: string; problems: string[] };
export type BillMatch = {
  id: string; order_id: string; order_number: string | null; project: string | null; charge_label?: string | null; vendor: string | null; reference: string;
  bill_date: string; lines: MatchLine[]; gst_rate: string; taxable: string; gst: string; total: string; problems: string[];
  status: "matched" | "held" | "released" | "cancelled"; status_label: string; bill_number: string | null; created_by: string;
  order_value: string | null; price_difference: string | null; charges: { kind: string; label: string; amount: string }[];
  created_email: string; created_at: string; decided_by: string | null; decided_as: string | null; decision_note: string | null;
  can_release: boolean;
};
export type ReceivingLine = {
  material_id: string; name: string; unit: string; category: Category; serials_required: boolean; serials_allowed: boolean; rate: string;
  ordered: string; accepted: string; rejected: string; to_receive: string; billed: string; to_bill: string;
};
export type Receiving = { status: "none" | "partial" | "full" | "closed"; lines: ReceivingLine[]; receipts: Receipt[]; bills: BillMatch[]; releaser: string; can_release: boolean };
export type StockLine = { item_code: string; name: string; category: Category; category_label: string; unit: string; qty: string; value: string; rate: string; bought_for: string;
  serials: string[]; serial_tracked: boolean };
export type Issue = { id: string; number: string; project: string; issued_on: string; lines: { item_code: string; name: string; unit: string; qty: string; value: string; serials?: string[] }[]; value: string; note: string; created_by: string };
export type SiteLine = { item_code: string | null; name: string; category_label: string; unit: string; qty: string; value: string; delivered: string; issued: string; serials: string[]; used?: string; adjusted?: string };

export const MATCH_PILL: Record<BillMatch["status"], string> = { matched: "pill pill-good", held: "pill pill-critical", released: "pill pill-warning", cancelled: "pill" };
export const RECEIPT_LABEL = { none: "Nothing received yet", partial: "Partly received", full: "Fully received", closed: "Closed" } as const;

export const useReceiving = (id: string, enabled = true) =>
  useQuery({ queryKey: ["supply", "receiving", id], queryFn: () => api<Receiving>(`/api/supply/orders/${id}/receiving`), enabled });
export const useStock = () =>
  useQuery({ queryKey: ["supply", "stock"], queryFn: () => api<{ store: StockLine[]; issues: Issue[]; receipts: Receipt[]; projects: { code: string; name: string }[];
    challan_of: Record<string, { id: string; number: string }> }>("/api/supply/stock") });
export const useBills = () =>
  useQuery({ queryKey: ["supply", "bills"], queryFn: () => api<{ bills: BillMatch[]; releaser: string; can_release: boolean }>("/api/supply/bills") });
export const useSite = (code: string) =>
  useQuery({ queryKey: ["supply", "site", code], queryFn: () => api<{ at_site: SiteLine[]; receipts: Receipt[]; issues: Issue[] }>(`/api/supply/projects/${code}/site`) });

// ---- item master ----
export type ItemType = "stock" | "consumable" | "service";
export type ItemCategory = { key: string; label: string; industry: string; default_type: ItemType; serial_default: boolean; standard: boolean };
export type MasterItem = {
  code: string; name: string; description: string; spec: string; category: string; category_label: string; industry: string;
  industry_label: string; item_type: ItemType; type_label: string; unit: string; purchase_unit: string; purchase_factor: string;
  hsn: string; gst_rate: string; unit_cost: string; serial_tracked: boolean; reorder_level: string; lead_time_days: number;
  makes: string[]; make: string; watt_peak: number; ac_kw: string; area_m2: string; active: boolean; in_store: string;
  almm_model: string; almm_manufacturer: string; dcr: boolean; warranty_product_years: number; warranty_performance_years: number;
  below_reorder: boolean; last_rates: { rate: string; order: string; vendor: string; on: string | null }[]; updated_at: string;
  changes?: { action: string; changes: Record<string, [unknown, unknown]>; by: string; at: string }[]; in_use?: boolean;
};
export type ItemMaster = {
  items: MasterItem[]; categories: ItemCategory[]; industries: Record<string, string>; types: Record<ItemType, string>;
  type_help: Record<ItemType, string>; gst_rates: string[];
};
export const useItemMaster = (retired: boolean) =>
  useQuery({ queryKey: ["supply", "item-master", retired], queryFn: () => api<ItemMaster>(`/api/supply/item-master${retired ? "?retired=true" : ""}`) });
export const useMasterItem = (code: string | null) =>
  useQuery({ queryKey: ["supply", "item", code], queryFn: () => api<MasterItem>(`/api/supply/item-master/${encodeURIComponent(code ?? "")}`), enabled: !!code });

/** The bill of materials as planned against what has been bought, for one project. */
export type Plan = { planned: string; added_by_requests: string; unbudgeted: string; ordered: string; in_progress: string; price_difference: string; not_ordered: string;
  expected: string; lines: number; lines_ordered: number; lines_received: number };

// ---- stock control: issue requests from site, use at site, counts, reorder, reconciliation, valuation ----
export type IssueReqStatus = "pending" | "approved" | "rejected" | "withdrawn" | "part_issued" | "issued" | "closed";
export type IssueReqLine = { item_code: string; name: string; category: string; unit: string; qty: string; issued?: string; left: string; in_store: string };
export type IssueReq = {
  id: string; number: string; project: string; project_name: string; needed_by: string | null; lines: IssueReqLine[]; reason: string;
  status: IssueReqStatus; status_label: string; requested_by: string; requested_by_email: string; created_at: string;
  decided_by: string | null; decided_at: string | null; decision_note: string | null;
};
export type IssueReqDetail = IssueReq & { approver: string; can_decide: boolean; issues: { id: string; number: string; issued_on: string; value: string }[] };
export const ISSUE_REQ_PILL: Record<IssueReqStatus, string> = {
  pending: "pill pill-warning", approved: "pill pill-good", part_issued: "pill pill-warning", issued: "pill pill-good",
  rejected: "pill pill-critical", withdrawn: "pill", closed: "pill",
};
export type CountLine = { item_code: string; name: string; category_label?: string; unit: string; book: string; counted: string; difference: string; rate: string; value_difference: string; reason?: string };
export type StockCount = { id: string; number: string; location: string; location_label: string; counted_on: string; lines: CountLine[]; items: number; differences: number;
  value_difference: string; note: string; posted: boolean; created_by: string };
export type SheetLine = { item_code: string; name: string; category_label: string; unit: string; book: string; rate: string; serials: string[]; serial_tracked: boolean };
export type SiteMove = { id: string; number: string; kind: "return" | "transfer"; from_project: string; to_project: string | null; direction: "in" | "out";
  moved_on: string; lines: { item_code: string; name: string; unit: string; qty: string; value: string; serials: string[] }[]; value: string; reason: string; created_by: string };
export type ReconRow = { item_code: string; name: string; category_label: string; unit: string; opening: string; received: string; issued_in: string; issued_out: string;
  consumed: string; adjusted: string; returned: string; transferred_in: string; transferred_out: string;
  closing: string; closing_value: string; consumed_value: string; adjusted_value: string; returned_value: string;
  last_count: { number: string; on: string; counted: string; difference: string; value_difference: string } | null;
  planned?: string | null; used_vs_plan?: string | null };
export type Recon = { location: string; location_label: string; from: string | null; to: string | null; rows: ReconRow[]; totals: Record<string, string>;
  counts: StockCount[]; last_counted: string | null };
export type Consumption = { id: string; number: string; used_on: string; task: string; lines: { item_code: string; name: string; unit: string; qty: string; value: string }[];
  value: string; note: string; created_by: string };
export type SiteSummary = { project: string; name: string; stage: string; value: string; used: string; adjusted: string; last_counted: string | null };
export type ReorderRow = { item_code: string; name: string; category_label: string; unit: string; in_store: string; reorder_level: string; on_order: string; suggest: string };
export type Valuation = { as_of: string; method: string; total: string; by_category: { category: string; value: string }[];
  rows: { item_code: string; name: string; category_label: string; unit: string; qty: string; rate: string; value: string; last_received: string | null; age_days: number | null; reorder_level: string | null }[] };

export const useIssueRequests = (project?: string) =>
  useQuery({ queryKey: ["supply", "issue-requests", project ?? ""], queryFn: () => api<{ requests: IssueReq[]; approver: string; can_decide: boolean; projects: { code: string; name: string }[] }>(
    `/api/supply/issue-requests${project ? `?project=${encodeURIComponent(project)}` : ""}`) });
export const useIssueRequest = (id: string) =>
  useQuery({ queryKey: ["supply", "issue-request", id], queryFn: () => api<IssueReqDetail>(`/api/supply/issue-requests/${id}`) });
export const useSites = () => useQuery({ queryKey: ["supply", "sites"], queryFn: () => api<SiteSummary[]>("/api/supply/sites") });
export const useSiteStock = (code: string, from: string, to: string) =>
  useQuery({ queryKey: ["supply", "site-stock", code, from, to], queryFn: () => api<Recon & { consumptions: Consumption[]; sheet: SheetLine[]; requests: IssueReq[]; moves: SiteMove[]; challan_of: Record<string, { id: string; number: string }> }>(
    `/api/supply/projects/${code}/site-stock?${new URLSearchParams({ ...(from && { date_from: from }), ...(to && { date_to: to }) })}`) });
export const useStockControl = (from: string, to: string) =>
  useQuery({ queryKey: ["supply", "stock-control", from, to], queryFn: () => api<{ reorder: ReorderRow[]; valuation: Valuation; store: Recon; sites: SiteSummary[] }>(
    `/api/supply/stock-control?${new URLSearchParams({ ...(from && { date_from: from }), ...(to && { date_to: to }) })}`) });
export const useCountSheet = (location: string, enabled: boolean) =>
  useQuery({ queryKey: ["supply", "count-sheet", location], queryFn: () => api<SheetLine[]>(`/api/supply/counts/sheet?location=${encodeURIComponent(location)}`), enabled });

// ---- delivery challans and e-way bills ----
export type ChallanParty = { name: string; gstin: string; address: string; place: string; pin: string; state: string; state_code: string; label: string; distance_km?: number | null };
export type Challan = {
  id: string; number: string; kind: "issue" | "return" | "transfer"; kind_label: string; ref_id: string; ref_number: string; project: string;
  challan_date: string; reason: string; reason_label: string; from: ChallanParty; to: ChallanParty;
  lines: { item_code: string | null; name: string; hsn: string; unit: string; uqc: string; qty: string; value: string; gst_rate: string; serials: string[] }[];
  taxable_value: string; tax_value: string; consignment_value: string; inter_state: boolean; ewb_required: boolean; ewb_limit: string;
  trans_mode: "road" | "rail" | "air" | "ship"; trans_mode_label: string; vehicle_no: string; odc: boolean; transporter_name: string; transporter_id: string;
  trans_doc_no: string; trans_doc_date: string | null; distance_km: number | null; driver: string; ewb_no: string | null; ewb_generated_at: string | null;
  ewb_valid_until: string | null; ewb_status: "not_needed" | "to_generate" | "generated" | "expired"; ewb_status_label: string; ready_for_portal: boolean;
  missing: string[]; note: string; total_qty: string; created_by: string; created_at: string; warning?: string;
};
export type ChallanSettings = { address: string; place: string; pin: string; intra_state_limit: string; legal_name: string; gstin: string; state: string;
  reasons: Record<string, string>; modes: Record<string, string> };
export type SiteAddress = { project: string; name: string; customer: string; city: string; site_address: string; site_pin: string;
  site_distance_km: number | null; site_state: string | null; states: string[] };
export const EWB_PILL: Record<Challan["ewb_status"], string> = { not_needed: "pill", to_generate: "pill pill-warning", generated: "pill pill-good", expired: "pill pill-critical" };
export const useChallans = (project = "") =>
  useQuery({ queryKey: ["supply", "challans", project], queryFn: () => api<{ challans: Challan[]; settings: ChallanSettings }>(`/api/supply/challans${project ? `?project=${project}` : ""}`) });
export const useChallan = (id: string) => useQuery({ queryKey: ["supply", "challan", id], queryFn: () => api<Challan>(`/api/supply/challans/${id}`) });
export const useSiteAddress = (code: string) =>
  useQuery({ queryKey: ["supply", "site-address", code], queryFn: () => api<SiteAddress>(`/api/supply/projects/${code}/site-address`) });
