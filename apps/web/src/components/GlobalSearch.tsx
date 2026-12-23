import { createPortal } from "react-dom";
import { KeyboardEvent, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import { Dialog } from "./Dialog";

type Hit = { title: string; sub: string; url: string };
type Result = { q: string; groups: { key: string; label: string; items: Hit[] }[] };

const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

/** The search button in the sidebar, and Ctrl+K (⌘K on a Mac) or "/" from any page. */
export function GlobalSearch() {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      const typing = e.target instanceof HTMLElement && e.target.closest("input, textarea, select, [contenteditable]");
      if ((e.key === "k" || e.key === "K") && (e.ctrlKey || e.metaKey)) { e.preventDefault(); setOpen(true); }
      else if (e.key === "/" && !typing && !e.ctrlKey && !e.metaKey) { e.preventDefault(); setOpen(true); }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  return (
    <>
      <button type="button" className="global-search-btn" onClick={() => setOpen(true)} aria-keyshortcuts="Control+K">
        <SearchIcon />
        <span>Search</span>
        <kbd>{isMac ? "⌘K" : "Ctrl K"}</kbd>
      </button>
      {/* Rendered at the page root so the sidebar's stacking does not put page content above the dialog. */}
      {open && createPortal(<SearchDialog onClose={() => setOpen(false)} />, document.body)}
    </>
  );
}

function SearchDialog({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const input = useRef<HTMLInputElement>(null);
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  useEffect(() => { input.current?.focus(); }, []);
  useEffect(() => {
    const t = setTimeout(() => setQ(text.trim()), 200);
    return () => clearTimeout(t);
  }, [text]);
  const res = useQuery({
    queryKey: ["global-search", q],
    enabled: q.length >= 2,
    queryFn: () => api<Result>(`/api/search?q=${encodeURIComponent(q)}`),
    staleTime: 15_000,
  });
  const flat = useMemo(() => (res.data?.groups ?? []).flatMap((g) => g.items), [res.data]);
  useEffect(() => setActive(0), [res.data]);
  const go = (h: Hit) => {
    onClose();
    if (h.url.startsWith("/app")) navigate(h.url);
    else window.open(h.url, "_blank", "noopener");
  };
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, flat.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
    else if (e.key === "Enter" && flat[active]) { e.preventDefault(); go(flat[active]); }
  };
  useEffect(() => {
    document.getElementById(`gs-${active}`)?.scrollIntoView({ block: "nearest" });
  }, [active]);
  let n = -1;
  const waiting = text.trim().length >= 2 && (q !== text.trim() || res.isFetching);
  return (
    <Dialog title="Search EnerVelo" onClose={onClose}>
      <div className="gs">
        <div className="gs-input">
          <SearchIcon />
          <input ref={input} type="search" value={text} onChange={(e) => setText(e.target.value)} onKeyDown={onKey}
                 placeholder="Customer, project code, PO or invoice number, phone, GSTIN, serial number"
                 aria-label="Search everything" role="combobox" aria-expanded={flat.length > 0}
                 aria-controls="gs-results" aria-activedescendant={flat.length ? `gs-${active}` : undefined} autoComplete="off" />
        </div>
        <div id="gs-results" className="gs-results" role="listbox" aria-label="Results">
          {text.trim().length < 2 ? (
            <p className="gs-hint">Type at least two letters or digits. Use ↑ ↓ to move and Enter to open.</p>
          ) : res.isError ? (
            <p className="gs-hint">Search could not be reached. Try again.</p>
          ) : !res.data || waiting && !flat.length ? (
            <p className="gs-hint">Searching…</p>
          ) : res.data.groups.length === 0 ? (
            <p className="gs-hint">Nothing matches “{res.data.q}”. Try part of a name or a number.</p>
          ) : (
            res.data.groups.map((g) => (
              <div key={g.key} className="gs-group" role="group" aria-label={g.label}>
                <div className="gs-label">{g.label}</div>
                {g.items.map((h) => {
                  n += 1;
                  const i = n;
                  return (
                    <div key={h.url + i} id={`gs-${i}`} role="option" aria-selected={i === active}
                         className={`gs-item${i === active ? " on" : ""}`} onMouseEnter={() => setActive(i)}
                         onMouseDown={(e) => { e.preventDefault(); go(h); }}>
                      <strong>{h.title}</strong>
                      <span>{h.sub}</span>
                    </div>
                  );
                })}
              </div>
            ))
          )}
        </div>
      </div>
    </Dialog>
  );
}

function SearchIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" strokeWidth="1.6" />
      <path d="M11 11l3.5 3.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}
