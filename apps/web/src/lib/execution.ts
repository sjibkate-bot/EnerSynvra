// Project execution: working calendar, plan templates, project plans.
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

export type LinkType = "FS" | "SS" | "FF" | "SF";
export type TaskLink = { task: string; type: LinkType; lag: number };
export type TaskStatus = "not_started" | "in_progress" | "blocked" | "done";

export const LINK_LABEL: Record<LinkType, string> = {
  FS: "Finish to start", SS: "Start to start", FF: "Finish to finish", SF: "Start to finish",
};
export const STATUS_LABEL: Record<TaskStatus, string> = {
  not_started: "Not started", in_progress: "In progress", blocked: "Blocked", done: "Done",
};
export const OWNER_ROLES = ["Projects", "Site engineer", "Purchase", "Design", "Liaison", "Finance", "Customer"];
export const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

export type Holiday = { date: string; name: string; state: string | null };
export type WorkCalendar = { weekly_offs: number[]; second_fourth_saturday: boolean; holidays: Holiday[] };

export type TemplateTask = {
  key?: string; phase: string; name: string; duration: number; links: TaskLink[]; owner_role: string; billing: boolean;
};
export type TemplateSummary = {
  id: string; key: string; version: number; name: string; description: string; task_count: number; phases: string[];
  billing_points: number; working_days: number; updated_by: string; updated_at: string;
};
export type Template = { id: string; key: string; version: number; name: string; description: string; tasks: TemplateTask[] };

export type PlanTask = {
  id: string; seq: number; key: string; phase: string; name: string; duration: number; links: TaskLink[]; owner_role: string;
  billing: boolean; milestone_id: string | null; milestone_name: string | null; milestone_amount: string | null;
  invoice_number: string | null; ready_to_invoice: boolean; start: string; finish: string; status: TaskStatus; status_label: string;
  pct: number; actual_start: string | null; actual_finish: string | null; note: string | null; late: boolean;
  updated_by: string | null; updated_at: string | null;
  baseline_start: string | null; baseline_finish: string | null; slip_days: number;
  delay_reason: DelayReason | null; delay_label: string | null;
};
export type DelayReason = "customer" | "approvals" | "material" | "manpower" | "weather" | "design" | "payment" | "other";
export const DELAY_LABEL: Record<DelayReason, string> = {
  customer: "Customer or site access", approvals: "DISCOM or government approval", material: "Material delivery",
  manpower: "Manpower or subcontractor", weather: "Weather", design: "Design change", payment: "Payment held", other: "Other",
};
export type Moved = { task: string; start_before: string; finish_before: string; start_after: string; finish_after: string; duration_before: number; duration_after: number };
export type RevisionPreview = { finish_before: string; finish_after: string; days: number; start_before: string; start_after: string; moved: Moved[] };
export type Revision = {
  id: string; number: number; status: "pending" | "approved" | "rejected" | "withdrawn"; status_label: string;
  reason_code: DelayReason; reason_label: string; reason: string; preview: RevisionPreview;
  requested_by: string; requested_email: string; requested_at: string; decided_by: string | null; decided_as: string | null;
  decided_at: string | null; decision_note: string | null;
};
export type OffDay = { date: string; reason: string; holiday: boolean };
export type Plan = {
  project: string; project_name?: string; customer?: string; state?: string; stage?: string; capacity_kwp?: string; kind?: string; capacity_kld?: string | null;
  contract_value?: string;
  plan: null | {
    id: string; status: "draft" | "approved"; template_id: string; template_name: string; template_version: number | null;
    start_date: string; created_by: string; approved_by: string | null; approved_as: string | null; approved_at: string | null;
    approval_note: string | null; approver: string; revision: number;
  };
  can_approve?: boolean;
  revision?: number; baseline_finish?: string | null; slip_days?: number; revisions?: Revision[];
  pending_revision?: Revision | null; can_decide_revision?: boolean; can_withdraw_revision?: boolean;
  tasks: PlanTask[]; start: string; finish: string; pct: number; late_count: number; blocked_count: number;
  next_milestone: { task: string; milestone: string; amount: string; date: string } | null; off_days: OffDay[];
};

export const useTemplates = () =>
  useQuery({ queryKey: ["exec", "templates"], queryFn: () => api<TemplateSummary[]>("/api/execution/templates") });

export const usePlan = (code: string) =>
  useQuery({ queryKey: ["exec", "plan", code], queryFn: () => api<Plan>(`/api/execution/projects/${code}/plan`) });

/** Calendar maths on ISO dates, without time-zone drift. */
export function parseIso(iso: string): Date {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}
export function toIso(d: Date): string { return d.toISOString().slice(0, 10); }
export function addDays(iso: string, n: number): string { const d = parseIso(iso); d.setUTCDate(d.getUTCDate() + n); return toIso(d); }
export function daysBetween(a: string, b: string): number { return Math.round((parseIso(b).getTime() - parseIso(a).getTime()) / 86_400_000); }

/** How a link reads in plain words: "After Detailed engineering finishes, 2 days later". */
export function linkPhrase(l: TaskLink, name: string): string {
  const when = { FS: `after ${name} finishes`, SS: `with ${name} starting`, FF: `finishes with ${name}`, SF: `finishes when ${name} starts` }[l.type];
  const lag = l.lag === 0 ? "" : l.lag > 0 ? `, +${l.lag} day${l.lag === 1 ? "" : "s"}` : `, ${l.lag} day${l.lag === -1 ? "" : "s"}`;
  return when + lag;
}
