// Solar records: file formats learned from samples, DCR proof, flash data, as-built and warranty.
import { useQuery } from "@tanstack/react-query";
import { ApiError, api, session } from "./api";

export type FormatField = { field: string; label: string; required: boolean };
export type FormatPurpose = { purpose: string; direction: "import" | "export"; label: string; fields: FormatField[] };
export type FormatColumn = { heading: string; field: string };
export type FileFormat = { id: string; purpose: string; purpose_label: string; direction: "import" | "export"; name: string; columns: FormatColumn[];
  sheet_title: string; is_default: boolean; created_by: string; updated_at: string };
export type Learned = { purpose: string; direction: "import" | "export"; label: string; headings: string[]; header_row: number; sample_rows: string[][];
  suggested: FormatColumn[]; matches: { id: string; name: string } | null; fields: FormatField[]; sheet_title: string };
export type NeedsFormat = Learned & { needs_format: true };

export const useFormats = () =>
  useQuery({ queryKey: ["supply", "formats"], queryFn: () => api<{ catalog: FormatPurpose[]; formats: FileFormat[] }>("/api/supply/formats") });

/** Post a file (and form fields) with the signed-in user's token; JSON back. */
export async function postFile<T>(path: string, file: File, fields: Record<string, string> = {}): Promise<T> {
  const body = new FormData();
  body.append("file", file);
  Object.entries(fields).forEach(([k, v]) => body.append(k, v));
  const res = await fetch(path, { method: "POST", body, headers: { Authorization: `Bearer ${session.token() ?? ""}` } });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, typeof json.detail === "string" ? json.detail : "The upload failed. Try again.");
  return json as T;
}

export type Scheme = "none" | "net_metering" | "open_access" | "pm_surya_ghar" | "captive" | "utility";
export type SolarProject = { project: string; name: string; kind: string; customer: string; scheme: Scheme; scheme_label: string;
  schemes: Record<Scheme, string>; dcr_required: boolean; commissioned_on: string | null; panels: number; panels_with_problems: number;
  dcr_ready: boolean; positions: number; placed: number };
export type DcrRow = { serial: string; item: string; make: string; almm_model: string; rated_wp: number | null; measured_pmax: string | null;
  dcr_cert_no: string | null; cell_maker: string | null; receipt: string | null; string: string | null; installed: boolean; problems: string[] };
export type DcrReport = { scheme_label: string; dcr_required: boolean; rows: DcrRow[]; panels: number; with_problems: number; ready: boolean };
export type Slot = { position: number; serial: string | null; item?: string; rated_wp?: number | null; pmax?: string | null; dcr?: boolean };
export type AsString = { id: string; mppt: number; string_no: number; modules: number; slots: Slot[]; placed: number; pmax_spread_pct: string | null; mismatch: boolean };
export type AsInverter = { inverter: string; serial: string | null; item: string | null; strings: AsString[] };
export type AsBuilt = { project: string; dcr_required: boolean; inverters: AsInverter[]; positions: number; placed: number; inverters_placed: number;
  rated_kwp: string; measured_kwp: string | null; capacity_kwp: string; available: { module: string[]; inverter: string[] } };
export type WarrantyRow = { project: string; project_name: string; customer: string; serial: string; item: string; make: string; installed_on: string | null;
  commissioned_on: string | null; starts_from: "commissioning" | "installation"; product_until: string | null; performance_until: string | null;
  status: "active" | "expiring" | "expired" | "no_terms"; status_label: string; open_claims: number };
export type Claim = { id: string; number: string; serial: string; project: string; raised_on: string; fault: string; status: string; status_label: string;
  maker_ref: string; replacement: string | null; history: { status: string; note: string; by: string; at: string; replacement?: string | null }[]; created_by: string };
export type Declaration = { id: string; number: string; cert_no: string; cert_date: string | null; module_maker: string; cell_maker: string; invoice_no: string;
  serials: number; received: number; created_by: string; created_at: string };
export type SerialCard = { serial: string; item: string; make: string | null; receipt: string | null; received_on: string | null; vendor: string | null;
  now_at: string; project: string | null; installed_on: string | null; position: string | null; replaced_by_claim: string | null;
  flash: Record<string, string | null> | null; dcr: { number: string; cert_no: string; cell_maker: string } | null; warranty: WarrantyRow | null; claims: Claim[] };

export const useSolarProject = (code: string) =>
  useQuery({ queryKey: ["supply", "solar", code], queryFn: () => api<SolarProject>(`/api/supply/solar/projects/${code}`) });
export const useDcr = (code: string) =>
  useQuery({ queryKey: ["supply", "solar", code, "dcr"], queryFn: () => api<DcrReport>(`/api/supply/solar/projects/${code}/dcr`) });
export const useAsBuilt = (code: string) =>
  useQuery({ queryKey: ["supply", "solar", code, "asbuilt"], queryFn: () => api<AsBuilt>(`/api/supply/solar/projects/${code}/asbuilt`) });
export const useWarranty = (project = "", status = "") =>
  useQuery({ queryKey: ["supply", "warranty", project, status], queryFn: () => api<{ rows: WarrantyRow[]; counts: Record<string, number>; claims: Claim[];
    statuses: Record<string, string> }>(`/api/supply/solar/warranty?${new URLSearchParams({ ...(project && { project }), ...(status && { status }) })}`) });
export const useDeclarations = () =>
  useQuery({ queryKey: ["supply", "dcr-declarations"], queryFn: () => api<Declaration[]>("/api/supply/solar/dcr-declarations") });
