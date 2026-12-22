// Business intelligence: chart data, drill-down lists and export. Charts and exports use the same rows, so an
// export holds exactly what the person sees: module access and cost masking already applied by the server.
import { useState } from "react";
import { date, inrCompact, kwp } from "./format";

export type ChartKind = "bar" | "line" | "donut" | "table";
export const KIND_LABEL: Record<ChartKind, string> = { bar: "Bar", line: "Line", donut: "Donut", table: "Table" };

export type ValueKind = "money" | "count" | "kwp" | "pct";
export type Series = { key: string; label: string; kind: ValueKind; color: string };
export type BiRow = { key: string; label: string; values: Record<string, number | null>; sub?: string };

export type DrillColumn<R> = {
  label: string;
  kind?: ValueKind | "text" | "date";
  value: (r: R) => string | number | null | undefined;
  link?: (r: R) => string | null;
};
export type Drill<R = any> = {
  title: string;
  summary?: string;
  columns: DrillColumn<R>[];
  load: () => Promise<R[]> | R[];
  empty?: string;
};

export type ChartDef = {
  id: string;
  title: string;
  note?: string;
  rows: BiRow[];
  series: Series[];
  kinds: ChartKind[];
  time?: boolean;               // rows are periods in order (months), so line charts make sense
  drill?: (row: BiRow) => Drill | null;
  link?: { to: string; label: string };
};

/** Categorical hues in a fixed order; a series keeps its colour wherever it appears. */
export const HUES = ["#2f6fb0", "#1f8a4c", "#c98a1e", "#8a4fa3", "#d2722a", "#2f9a9a", "#b9472b", "#6b7a88"];

export function fmt(kind: ValueKind | "text" | "date" | undefined, v: string | number | null | undefined): string {
  if (v === null || v === undefined || v === "") return "–";
  switch (kind) {
    case "money": return inrCompact(v);
    case "kwp": return kwp(v);
    case "pct": return `${Number(v).toFixed(1).replace(/\.0$/, "")}%`;
    case "count": return Number(v).toLocaleString("en-IN");
    case "date": return date(String(v));
    default: return String(v);
  }
}

/** Each person's chart type, per chart, kept in this browser. */
export function useChartKind(id: string, kinds: ChartKind[]): [ChartKind, (k: ChartKind) => void] {
  const key = `enersynvra.bi.kind.${id}`;
  const [k, setK] = useState<ChartKind>(() => {
    try {
      const v = localStorage.getItem(key) as ChartKind | null;
      return v && kinds.includes(v) ? v : kinds[0];
    } catch { return kinds[0]; }
  });
  return [kinds.includes(k) ? k : kinds[0], (n) => { setK(n); try { localStorage.setItem(key, n); } catch { /* this visit only */ } }];
}

// ---- Excel -------------------------------------------------------------------------------------

type Cell = { value: string | number | null; type?: StringConstructor | NumberConstructor; format?: string; fontWeight?: "bold"; wrap?: boolean };
const NUM_FORMAT: Record<ValueKind, string> = { money: "#,##0", count: "#,##0", kwp: "#,##0.0", pct: "0.0" };
const unit = (k: ValueKind | "text" | "date" | undefined) => (k === "money" ? " (₹)" : k === "kwp" ? " (kWp)" : k === "pct" ? " (%)" : "");
const sheetName = (s: string, used: Set<string>) => {
  let n = s.replace(/[\\/?*[\]:]/g, " ").slice(0, 31).trim() || "Sheet";
  for (let i = 2; used.has(n); i++) n = `${n.slice(0, 28)} ${i}`;
  used.add(n);
  return n;
};
const head = (v: string): Cell => ({ value: v, type: String, fontWeight: "bold" });
const num = (v: number | null | undefined, kind: ValueKind): Cell =>
  v === null || v === undefined || Number.isNaN(v) ? { value: null } : { value: Number(v), type: Number, format: NUM_FORMAT[kind] };

function chartSheet(c: ChartDef, stamp: string): Cell[][] {
  const rows: Cell[][] = [[{ value: c.title, type: String, fontWeight: "bold" }], [{ value: stamp, type: String }], []];
  rows.push([head(""), ...c.series.map((s) => head(s.label + unit(s.kind)))]);
  for (const r of c.rows) rows.push([{ value: r.label, type: String }, ...c.series.map((s) => num(r.values[s.key], s.kind))]);
  const summable = c.series.filter((s) => s.kind !== "pct");
  if (c.rows.length > 1 && summable.length) {
    rows.push([head("Total"), ...c.series.map((s) => s.kind === "pct" ? { value: null } :
      { ...num(c.rows.reduce((a, r) => a + (r.values[s.key] ?? 0), 0), s.kind), fontWeight: "bold" as const })]);
  }
  if (c.note) rows.push([], [{ value: c.note, type: String }]);
  return rows;
}

function drillSheet<R>(d: Drill<R>, items: R[], stamp: string): Cell[][] {
  const rows: Cell[][] = [[{ value: d.title, type: String, fontWeight: "bold" }], [{ value: stamp, type: String }], []];
  rows.push(d.columns.map((c) => head(c.label + unit(c.kind))));
  for (const it of items) {
    rows.push(d.columns.map((c) => {
      const v = c.value(it);
      if (c.kind === "money" || c.kind === "count" || c.kind === "kwp" || c.kind === "pct") return num(v === null || v === undefined || v === "" ? null : Number(v), c.kind);
      if (c.kind === "date" && v) return { value: date(String(v)), type: String };
      return { value: v === null || v === undefined ? "" : String(v), type: String };
    }));
  }
  const totals = d.columns.map((c) => (c.kind === "money" || c.kind === "kwp" || c.kind === "count")
    ? items.reduce((a, it) => a + Number(c.value(it) ?? 0), 0) : null);
  if (items.length > 1 && totals.some((x) => x !== null)) {
    rows.push(d.columns.map((c, i) => (i === 0 ? head("Total") : totals[i] === null ? { value: null }
      : { ...num(totals[i], c.kind as ValueKind), fontWeight: "bold" as const })));
  }
  return rows;
}

export function exportStamp(who: string, company: string): string {
  const now = new Date();
  return `${company} · exported by ${who} on ${now.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })} at ${now.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" })}`;
}

async function save(sheets: { name: string; data: Cell[][]; widths: number[] }[], fileName: string) {
  const { default: writeXlsxFile } = await import("write-excel-file/browser");
  await writeXlsxFile(sheets.map((s) => ({ sheet: s.name, data: s.data as never, columns: s.widths.map((w) => ({ width: w })), stickyRowsCount: 4 })))
    .toFile(fileName);
}

/** One workbook for a tab: a sheet per chart, numbers as numbers so totals and filters work in Excel. */
export async function exportCharts(charts: ChartDef[], title: string, stamp: string) {
  const used = new Set<string>();
  await save(charts.map((c) => ({ name: sheetName(c.title, used), data: chartSheet(c, stamp), widths: [34, ...c.series.map(() => 18)] })),
    `EnerVelo ${title} ${new Date().toISOString().slice(0, 10)}.xlsx`);
}

export async function exportDrill<R>(d: Drill<R>, items: R[], stamp: string) {
  await save([{ name: sheetName(d.title, new Set()), data: drillSheet(d, items, stamp), widths: d.columns.map((c) => (c.kind === "text" || !c.kind ? 30 : 16)) }],
    `EnerVelo ${d.title.replace(/[^\w\s-]/g, "")} ${new Date().toISOString().slice(0, 10)}.xlsx`);
}
