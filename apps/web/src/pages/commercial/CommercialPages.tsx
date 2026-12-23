import { ListTools, NoMatches, matches, useListQuery } from "../../components/ListTools";
import { Kind, capacityText } from "../../lib/engineering";
import { FormEvent, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Dialog } from "../../components/Dialog";
import { ApiError, api } from "../../lib/api";
import { Quote, QuoteStatus, QuoteSummary, quotePill, useCommercialSetup } from "../../lib/commercial";
import { date, inrCompact } from "../../lib/format";
import { useInbox } from "../../lib/approvals";
import { LoadError, Loading } from "../Dashboard";

const FILTERS: { key: QuoteStatus | "all"; label: string }[] = [
  { key: "all", label: "All" }, { key: "pending_approval", label: "Waiting for approval" }, { key: "draft", label: "Drafts" }, { key: "approved", label: "Approved" },
];

export function QuoteList() {
  const q = useQuery({ queryKey: ["com", "quotes"], queryFn: () => api<QuoteSummary[]>("/api/commercial/quotes") });
  const setup = useCommercialSetup();
  const [filter, setFilter] = useState<QuoteStatus | "all">("all");
  const [starting, setStarting] = useState(false);
  const navigate = useNavigate();
  const [search, setSearch] = useListQuery();
  const found = useMemo(() => (q.data ?? []).filter((x) => matches(search, x.number, x.customer, x.opportunity, x.city)), [q.data, search]);
  const counts = useMemo(() => {
    const c: Record<string, number> = { all: found.length };
    found.forEach((x) => { c[x.status] = (c[x.status] ?? 0) + 1; });
    return c;
  }, [found]);
  const rows = found.filter((x) => filter === "all" || x.status === filter);
  const inbox = useInbox();
  const mine = inbox.data?.quotes.length ?? 0;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Commercial</h1>
          <p>Quotations priced from the approved design. {setup.data && <>Margins under {setup.data.margin_floor_pct}% go through the approval chain.</>}</p>
        </div>
        {setup.data?.can_edit && <button className="btn btn-primary" onClick={() => setStarting(true)}>New quotation</button>}
      </div>
      {mine > 0 && (
        <div className="callout" role="note">
          {mine === 1 ? "One quotation is" : `${mine} quotations are`} waiting for your approval.{" "}
          <Link to="/app/approvals">Open your approvals</Link>
        </div>
      )}
      {q.isLoading ? <Loading /> : q.error ? <LoadError message={(q.error as Error).message} /> : (
        <>
          <ListTools q={search} setQ={setSearch} placeholder="Search quotation number, customer or city"
                     shown={found.length} total={q.data?.length ?? 0} noun="quotations" />
          <div className="chips" role="tablist" aria-label="Quotation status">
            {FILTERS.map((f) => (
              <button key={f.key} role="tab" aria-selected={filter === f.key} className={`chip${filter === f.key ? " on" : ""}`} onClick={() => setFilter(f.key)}>
                {f.label} <span className="chip-count">{counts[f.key] ?? 0}</span>
              </button>
            ))}
          </div>
          <section className="panel">
            <div className="panel-body table-wrap">
              {rows.length === 0 ? (search ? <NoMatches onClear={() => setSearch("")} /> : <p className="empty">No quotations here. Start one from an approved design.</p>) : (
                <table className="data">
                  <thead><tr><th>Quotation</th><th>Customer</th><th className="r">System</th><th className="r">Price before GST</th>{setup.data?.visibility !== "prices" && <th className="r">Margin</th>}<th>Valid until</th><th>Status</th></tr></thead>
                  <tbody>
                    {rows.map((x) => (
                      <tr key={x.id} className="clickable" onClick={() => navigate(`/app/commercial/quotes/${x.id}`)}>
                        <td className="nowrap"><Link to={`/app/commercial/quotes/${x.id}`} onClick={(e) => e.stopPropagation()}>{x.number}</Link><span className="sub">Revision {x.revision}</span></td>
                        <td>{x.customer}<span className="sub">{x.opportunity} · {x.city}</span></td>
                        <td className="r nowrap">{capacityText(x)}{x.process_label && <span className="sub">{x.process_label}</span>}</td>
                        <td className="r nowrap">{inrCompact(x.price)}<span className="sub">{inrCompact(x.total)} with GST</span></td>
                        {setup.data?.visibility !== "prices" &&
                          <td className={`r nowrap${x.below_floor ? " bad-text" : ""}`}>{x.margin_pct}%{x.below_floor && <span className="sub bad-text">Under the floor</span>}</td>}
                        <td className="nowrap">{date(x.valid_until)}</td>
                        <td><span className={`pill ${quotePill(x.status)}`}>{x.status_label}</span>{x.waiting_for && <span className="sub">Waiting for: {x.waiting_for}</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </section>
        </>
      )}
      {starting && <StartQuoteDialog onClose={() => setStarting(false)} onDone={(x) => navigate(`/app/commercial/quotes/${x.id}`)} />}
    </div>
  );
}

type Ready = { id: string; label: string; design: string; dc_kwp: string; kind?: Kind; capacity?: string | null; bom_total: string | null };

export function StartQuoteDialog({ onClose, onDone, designId }: { onClose: () => void; onDone: (q: Quote) => void; designId?: string }) {
  const qc = useQueryClient();
  const ready = useQuery({ queryKey: ["com", "ready"], queryFn: () => api<Ready[]>("/api/commercial/ready-designs") });
  const [pick, setPick] = useState(designId ?? "");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<Quote>("/api/commercial/quotes", { method: "POST", body: JSON.stringify({ design_id: pick }) }),
    onSuccess: (x) => { qc.invalidateQueries({ queryKey: ["com"] }); qc.invalidateQueries({ queryKey: ["activity", "opportunity", x.opportunity_id] }); onDone(x); },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The quotation could not be started. Try again."),
  });
  function submit(e: FormEvent) {
    e.preventDefault();
    if (!pick) { setError("Choose the design to quote."); return; }
    m.mutate();
  }
  const chosen = ready.data?.find((r) => r.id === pick);
  return (
    <Dialog title="New quotation" onClose={onClose}>
      <form onSubmit={submit} noValidate>
        <label className="field"><span className="field-label">Approved design<span className="req" aria-label="required"> *</span></span>
          <select value={pick} onChange={(e) => setPick(e.target.value)} disabled={!!designId}>
            <option value="">Choose…</option>
            {ready.data?.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
          </select>
          {chosen && <span className="field-hint">{chosen.design}: {capacityText(chosen)}{chosen.bom_total && <>, material and installation {inrCompact(chosen.bom_total)}</>}</span>}
          {ready.data?.length === 0 && <span className="field-hint">No approved design is waiting for a quotation. Approve a design in Survey & engineering first.</span>}
        </label>
        <p className="fine">Lines and costs come from the design. Prices start at the company's standard margin; you can change them before finalising.</p>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending}>{m.isPending ? "Starting…" : "Start quotation"}</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

/** Quotation status on the opportunity page. */
export function OpportunityQuote({ opportunityId, open }: { opportunityId: string; open: boolean }) {
  const q = useQuery({
    queryKey: ["com", "opp", opportunityId],
    queryFn: () => api<{ quotes: QuoteSummary[]; approved_design_id: string | null; can_edit: boolean }>(`/api/commercial/opportunities/${opportunityId}`),
  });
  const [starting, setStarting] = useState(false);
  const navigate = useNavigate();
  if (!q.data) return null;
  const { quotes, approved_design_id, can_edit } = q.data;
  return (
    <section className="panel" aria-labelledby={`qt-${opportunityId}`}>
      <div className="panel-head">
        <h2 id={`qt-${opportunityId}`}>Quotation</h2>
        {can_edit && open && quotes.length === 0 && approved_design_id &&
          <button className="btn btn-small btn-primary" onClick={() => setStarting(true)}>Start quotation</button>}
      </div>
      <div className="panel-body">
        {quotes.length === 0 ? (
          <p className="muted">{approved_design_id ? "The design is approved; the quotation can be priced now." : "A quotation can be priced once the design is approved."}</p>
        ) : (
          <ul className="eng-panel-list">
            {quotes.map((x) => (
              <li key={x.id}>
                <Link to={`/app/commercial/quotes/${x.id}`}>Quotation {x.number}, revision {x.revision}</Link>
                <span className={`pill ${quotePill(x.status)}`}>{x.status_label}</span>
                <span className="meta">{inrCompact(x.price)} before GST{x.margin_pct != null && <> · margin {x.margin_pct}%</>} · valid until {date(x.valid_until)}{x.waiting_for && <> · waiting for: {x.waiting_for}</>}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
      {starting && approved_design_id &&
        <StartQuoteDialog designId={approved_design_id} onClose={() => setStarting(false)} onDone={(x) => navigate(`/app/commercial/quotes/${x.id}`)} />}
    </section>
  );
}
