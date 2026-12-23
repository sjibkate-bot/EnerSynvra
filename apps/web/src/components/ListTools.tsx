import { ReactNode, useCallback } from "react";
import { useSearchParams } from "react-router-dom";

/** Lower case, accents and extra spaces removed, so "Patil  Electricals" finds "patil electricals". */
export function norm(v: unknown): string {
  return String(v ?? "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/\s+/g, " ").trim();
}

/**
 * True when every word typed appears somewhere in the fields. Digits also match phone numbers
 * written with spaces or dashes ("98220 61734" is found by "9822061734").
 */
export function matches(q: string, ...fields: unknown[]): boolean {
  const words = norm(q).split(" ").filter(Boolean);
  if (!words.length) return true;
  const hay = fields.map(norm).join(" | ");
  const digits = hay.replace(/[^0-9|]/g, "");
  return words.every((w) => hay.includes(w) || (/^\d{4,}$/.test(w) && digits.includes(w)));
}

/** The search text, kept in the address as ?q= so a link (or global search) can open a list already filtered. */
export function useListQuery(param = "q"): [string, (v: string) => void] {
  const [params, setParams] = useSearchParams();
  const q = params.get(param) ?? "";
  const setQ = useCallback((v: string) => {
    setParams((p) => {
      const next = new URLSearchParams(p);
      if (v) next.set(param, v); else next.delete(param);
      return next;
    }, { replace: true });
  }, [param, setParams]);
  return [q, setQ];
}

/** A search box, optional filter controls, and how many rows are showing. */
export function ListTools({ q, setQ, placeholder, shown, total, noun, filtered, onClear, children }: {
  q: string; setQ: (v: string) => void; placeholder: string;
  shown?: number; total?: number; noun?: string;
  filtered?: boolean; onClear?: () => void; children?: ReactNode;
}) {
  const active = !!q || !!filtered;
  return (
    <div className="list-tools" role="search">
      <label className="list-search">
        <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
          <circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" strokeWidth="1.6" />
          <path d="M11 11l3.5 3.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
        <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={placeholder} aria-label={placeholder} />
      </label>
      {children}
      {active && (
        <button type="button" className="link-btn" onClick={() => { setQ(""); onClear?.(); }}>Clear</button>
      )}
      {shown !== undefined && total !== undefined && active && (
        <span className="list-count" aria-live="polite">{shown} of {total} {noun ?? "shown"}</span>
      )}
    </div>
  );
}

/** A filter dropdown for ListTools: "" means all. */
export function FilterSelect({ label, value, onChange, options, all }: {
  label: string; value: string; onChange: (v: string) => void; options: [string, string][]; all?: string;
}) {
  return (
    <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{all ?? `All ${label.toLowerCase()}`}</option>
      {options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
    </select>
  );
}

/** Shown in place of the rows when the search or filters hide them all. */
export function NoMatches({ onClear }: { onClear: () => void }) {
  return <p className="empty">Nothing matches the search or filters. <button type="button" className="link-btn" onClick={onClear}>Clear them</button></p>;
}
