// Survey & engineering API types and hooks.
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

export type FieldSpec = {
  key: string; label: string; type: "text" | "number" | "select" | "gps"; required: boolean;
  options?: [string, string][]; hint?: string; wide?: boolean;
};
export type ChecklistPoint = { key: string; label: string; required: boolean; allow_na: boolean; note_on_no: boolean };
export type EngMeta = {
  sections: { key: string; label: string; fields: FieldSpec[] }[];
  checklist: ChecklistPoint[];
  surveyors: string[];
  roof_types: { key: string; label: string }[];
  shading: { key: string; label: string }[];
  base_yield: string;
};

export type SurveyStatus = "scheduled" | "submitted" | "approved";
export type Survey = {
  id: string; number: string; opportunity_id: string; opportunity: string; customer: string; city: string; stage: string;
  target_kwp: string; status: SurveyStatus; status_label: string; scheduled_on: string; surveyor: string;
  data: Record<string, string>; checklist: Record<string, boolean | "na">; notes: string; photos: number;
  checklist_spec: ChecklistPoint[]; checklist_notes: Record<string, string>;
  progress: { filled: number; required: number; checklist: number; checklist_total: number };
  submitted_by: string | null; submitted_name: string | null; approved_name: string | null; submitted_at: string | null; approved_by: string | null; approved_at: string | null;
  created_by: string; updated_at: string; designs?: DesignSummary[];
};

export type DesignStatus = "draft" | "approved" | "superseded";
export type DesignSummary = {
  id: string; number: string; revision: number; status: DesignStatus; status_label: string;
  opportunity_id: string; opportunity: string; customer: string;
  dc_kwp: string; ac_kw: string; annual_kwh: string; bom_total: string | null; cost_per_wp: string | null; ok: boolean;
  updated_at: string; approved_by: string | null;
  kind: Kind; capacity: string | null; process_label: string | null; template: string | null; cost_per_unit: string | null;
};
export type Kind = "solar" | "water" | "panels";
export type WaterInputs = { template_id: string; capacity: string; hours: string; peak_factor: string; recovery_pct: string;
  inlet: Record<string, string>; outlet: Record<string, string> };
export type DesignInputs = {
  module_code: string; module_count: number; inverter_code: string; inverter_count: number;
  modules_per_string: number; strings: number; tilt: number; azimuth: number; roof_type: string; shading: string;
  usable_area_m2: string | null; ac_cable_m: number;
};
export type Check = { key: string; status: "pass" | "warn" | "fail"; message: string };
export type DesignResults = {
  dc_kwp: string; ac_kw: string; dc_ac_ratio: string; module_area_m2: string; area_needed_m2: string;
  yield_kwh_per_kwp: string; annual_kwh: string; factors: Record<string, string>; ok: boolean; checks: Check[];
  bom_total: string | null; cost_per_wp: string | null; overrides?: Record<string, string>; bom_edits?: BomEdits;
  kind?: Kind; process?: string | null; process_label?: string | null; template?: { id: string; name: string }; capacity?: string;
  flow_m3h?: string; peak_m3h?: string; loads?: Record<string, string>; removal?: Record<string, string>;
  ro?: Record<string, string> | null; standard?: string | null; limits?: Record<string, string>; cost_per_unit?: string | null;
};
export type BomEdits = { source?: "rules" | "import"; file?: string | null; removed: Record<string, string>; added: { code: string; qty: string; note: string }[] };
export type BomImportRow = { row: number; code: string; name: string; unit: string; qty: string; note: string; problem: string | null };
export type BomLine = { code: string; name: string; category: string; unit: string; qty: string; unit_cost: string | null; amount: string | null; basis: string };
export type Design = DesignSummary & {
  inputs: DesignInputs & Partial<WaterInputs>; results: DesignResults; bom: BomLine[]; notes: string; survey_id: string | null;
  survey_number: string | null; survey_status: SurveyStatus | null; target_kwp: string; target_kld: string | null; created_by: string; approved_at: string | null;
  revisions: { id: string; revision: number; status: DesignStatus; status_label: string; dc_kwp: string; capacity: string | null }[];
};
export type Item = { code: string; name: string; category: string; unit: string; unit_cost: string | null; watt_peak: number; ac_kw: string; make: string };

export const useEngMeta = () => useQuery({ queryKey: ["eng", "meta"], queryFn: () => api<EngMeta>("/api/engineering/meta"), staleTime: 60_000 });
export const useItems = () => useQuery({ queryKey: ["eng", "items"], queryFn: () => api<Item[]>("/api/engineering/items"), staleTime: 60_000 });

export const surveyPill = (s: SurveyStatus) => (s === "approved" ? "pill-good" : s === "submitted" ? "pill-warning" : "pill-info");
export const designPill = (s: DesignStatus) => (s === "approved" ? "pill-good" : s === "draft" ? "pill-info" : "pill-muted");
export const CATEGORY_LABEL: Record<string, string> = {
  module: "Modules", inverter: "Inverters", structure: "Mounting structure", cable: "Cables", bos: "Balance of system", battery: "Batteries", service: "Services",
  pump: "Pumps", blower: "Blowers", membrane: "Membranes", tank: "Tanks and vessels", filter_media: "Filter media", dosing: "Dosing systems",
  chemical: "Treatment chemicals", piping: "Pipes, valves and fittings", instrument: "Instruments and meters", enclosure: "Panel enclosures",
  switchgear: "Breakers and switchgear", control: "Contactors, relays and controls", plc_drive: "PLCs and drives", consumable: "Consumables",
};

export const PARAMS: [string, string, string][] = [
  ["ph", "pH", ""], ["tds", "TDS", "mg/l"], ["tss", "TSS", "mg/l"], ["bod", "BOD", "mg/l"], ["cod", "COD", "mg/l"],
  ["oil_grease", "Oil and grease", "mg/l"], ["hardness", "Hardness", "mg/l as CaCO₃"],
];
export const capacityText = (d: { kind?: Kind; capacity?: string | null; dc_kwp: string }) =>
  d.kind === "water" ? `${Number(d.capacity ?? 0).toLocaleString("en-IN")} KLD` : d.kind === "panels" ? `${Number(d.capacity ?? 0).toLocaleString("en-IN")} sets`
    : `${Number(d.dc_kwp).toLocaleString("en-IN")} kWp`;

export type BomTemplateSummary = { id: string; kind: Kind; name: string; description: string; process: string | null; process_label: string | null;
  min_capacity: string | null; max_capacity: string | null; lines: number; active: boolean; updated_at: string };
export type BomTemplateLine = { item_code: string; basis: string; qty: string; round_up: boolean; note: string; name?: string; unit?: string; retired?: boolean };
export type BomTemplate = Omit<BomTemplateSummary, "lines"> & { lines: BomTemplateLine[]; line_count: number };
export type BomTemplates = { templates: BomTemplateSummary[]; processes: Record<string, string>; bases: Record<string, string>; kinds: Record<string, string> };
export const useBomTemplates = (kind?: Kind) =>
  useQuery({ queryKey: ["eng", "bom-templates", kind ?? "all"], queryFn: () => api<BomTemplates>(`/api/engineering/bom-templates${kind ? `?kind=${kind}` : ""}`) });
