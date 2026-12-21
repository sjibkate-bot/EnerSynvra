import { FormEvent, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckIcon } from "../../components/Brand";
import { Dialog } from "../../components/Dialog";
import { ApiError, api } from "../../lib/api";
import { useCan } from "../../lib/access";
import { CATEGORY_LABEL } from "../../lib/engineering";
import { Address, CommercialSetup, Freight, FreightMode, Quote, QuoteLine, QuoteTotals, Term, quoteBody, quotePill, useCommercialSetup } from "../../lib/commercial";
import { ago, date, inr, inrCompact, kwp } from "../../lib/format";
import { useTemplates } from "../../lib/execution";
import { LoadError, Loading } from "../Dashboard";

type Draft = Pick<Quote, "lines" | "gst_rate" | "payment_terms" | "tariff_per_kwh" | "valid_until" | "customer_note" | "internal_note" | "bill_to" | "ship_to" | "freight">;
type Live = { lines: QuoteLine[]; totals: QuoteTotals; savings: Quote["savings"]; needed: string[]; freight: Freight };

export default function QuoteDetail() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const setup = useCommercialSetup();
  const q = useQuery({ queryKey: ["com", "quote", id], queryFn: () => api<Quote>(`/api/commercial/quotes/${id}`) });
  const canSeeSales = useCan("acquisition", "view");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [dirty, setDirty] = useState(false);
  const [live, setLive] = useState<Live | null>(null);
  const [margin, setMargin] = useState("");
  const [error, setError] = useState<{ message: string; missing: string[] } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [deciding, setDeciding] = useState<"approve" | "return" | null>(null);
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => {
    if (q.data && !dirty) {
      const { lines, gst_rate, payment_terms, tariff_per_kwh, valid_until, customer_note, internal_note, bill_to, ship_to, freight } = q.data;
      setDraft(structuredClone({ lines, gst_rate, payment_terms, tariff_per_kwh, valid_until, customer_note, internal_note, bill_to, ship_to, freight }));
      setLive(null);
    }
  }, [q.data, dirty]);

  // Recalculate on the server as prices change, so the screen and the saved quotation always agree.
  useEffect(() => {
    if (!dirty || !draft) return;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      api<Live>(`/api/commercial/quotes/${id}/preview`, { method: "POST", body: JSON.stringify(quoteBody(draft)) })
        .then((r) => { setLive(r); setError(null); })
        .catch((e) => setError({ message: e instanceof ApiError ? e.message : "Could not recalculate.", missing: [] }));
    }, 300);
    return () => window.clearTimeout(timer.current);
  }, [draft, dirty, id]);

  const refresh = (x: Quote, msg: string | null) => {
    qc.setQueryData(["com", "quote", x.id], x);
    qc.invalidateQueries({ queryKey: ["com"] });
    qc.invalidateQueries({ queryKey: ["opps"] });
    qc.invalidateQueries({ queryKey: ["opp", x.opportunity_id] });
    qc.invalidateQueries({ queryKey: ["activity", "opportunity", x.opportunity_id] });
    qc.invalidateQueries({ queryKey: ["dashboard"] });
    setDirty(false); setLive(null); setError(null); setNotice(msg);
  };
  const fail = (e: unknown) => { setNotice(null); setError(e instanceof ApiError ? { message: e.message, missing: e.missing } : { message: "That did not work. Try again.", missing: [] }); };
  const put = (extra: Record<string, unknown> = {}) => api<Quote>(`/api/commercial/quotes/${id}`, { method: "PUT", body: JSON.stringify(quoteBody(draft!, extra)) });

  const save = useMutation({ mutationFn: () => put(), onSuccess: (x) => refresh(x, "Draft saved."), onError: fail });
  const applyMargin = useMutation({ mutationFn: () => put({ apply_margin_pct: margin }), onSuccess: (x) => refresh(x, `Every line repriced to a ${margin}% margin.`), onError: fail });
  const finalise = useMutation({
    mutationFn: async () => {
      if (dirty) await put();
      return api<Quote>(`/api/commercial/quotes/${id}/finalise`, { method: "POST" });
    },
    onSuccess: (x) => refresh(x, x.status === "approved"
      ? `Approved. The opportunity's value is now ${inrCompact(x.totals.price)} and it has moved to Proposal.`
      : "Sent for approval. A manager will approve it or send it back."),
    onError: (e) => { q.refetch(); fail(e); },
  });
  const revise = useMutation({
    mutationFn: () => api<Quote>(`/api/commercial/quotes/${id}/revise`, { method: "POST" }),
    onSuccess: (x) => { qc.invalidateQueries({ queryKey: ["com"] }); navigate(`/app/commercial/quotes/${x.id}`); },
    onError: fail,
  });

  if (q.isLoading || setup.isLoading || !draft) return q.error ? <LoadError message={(q.error as Error).message} /> : <Loading />;
  if (!q.data || !setup.data) return <LoadError message="Quotation not found." />;
  const x = q.data;
  const st = setup.data;
  const editable = st.can_edit && x.status === "draft";
  const totals = live?.totals ?? x.totals;
  const lines = live?.lines ?? x.lines;
  const sav = live?.savings ?? x.savings;
  const solar = (x.design.kind ?? "solar") === "solar";
  const latest = x.revisions[0]?.id === x.id;
  const hasOpen = x.revisions.some((r) => r.status === "draft" || r.status === "pending_approval");
  const ap = x.approval;
  const vis = x.visibility;
  const seesCost = vis === "full";
  const seesMargin = vis !== "prices";
  const neededNow = live?.needed ?? ap.needed.map((n) => n.label);
  const freightLine = lines.find((l) => l.source === "freight");
  const termsTotal = draft.payment_terms.reduce((a, t) => a + (Number(t.percent) || 0), 0);
  const marginPct = Number(totals.margin_pct ?? 0);
  const floor = Number(totals.floor_pct);

  const edit = (fn: (d: Draft) => void) => { setDirty(true); setNotice(null); setDraft((d) => { const c = structuredClone(d!); fn(c); return c; }); };
  const setLine = (i: number, k: keyof QuoteLine, v: string) => edit((d) => { (d.lines[i] as Record<string, unknown>)[k] = v; });
  const addLine = () => edit((d) => d.lines.push({ code: "", name: "", category: "service", unit: "lot", qty: "1", unit_cost: "0", unit_price: "0", source: "added" }));
  const removeLine = (i: number) => edit((d) => { d.lines.splice(i, 1); });
  const setTerm = (i: number, k: keyof Term, v: string) => edit((d) => { d.payment_terms[i][k] = v; });

  return (
    <div className="page">
      <nav className="crumbs" aria-label="Breadcrumb"><Link to="/app/commercial">Quotations</Link> / {x.number}</nav>
      <div className="page-head">
        <div>
          <h1>{x.customer} <span className={`pill ${quotePill(x.status)}`}>{x.status_label}</span></h1>
          <p>
            {x.number} revision {x.revision} · {x.opportunity} · priced from design{" "}
            <Link to={`/app/engineering/designs/${x.design.id}`}>{x.design.number} revision {x.design.revision}</Link>
          </p>
        </div>
        <div className="head-actions">
          <Link className="btn btn-ghost" to={`/proposal/${x.id}`} onClick={(e) => { if (dirty && !window.confirm("You have unsaved changes. Leave without saving?")) e.preventDefault(); }}>
            {x.status === "approved" ? "Proposal: preview and PDF" : "Preview proposal"}
          </Link>
          {editable && <button className="btn btn-ghost" onClick={() => save.mutate()} disabled={!dirty || save.isPending}>{save.isPending ? "Saving…" : "Save draft"}</button>}
          {editable && (
            <button className="btn btn-primary" onClick={() => finalise.mutate()} disabled={finalise.isPending || termsTotal !== 100}>
              {finalise.isPending ? "Finalising…" : neededNow.length ? "Send for approval" : "Finalise and approve"}
            </button>
          )}
          {x.status === "pending_approval" && ap.can_act && (
            <>
              <button className="btn btn-ghost" onClick={() => setDeciding("return")}>Send back</button>
              <button className="btn btn-primary" onClick={() => setDeciding("approve")}>Approve as {ap.current_label}</button>
            </>
          )}
          {st.can_edit && (x.status === "approved" || x.status === "superseded") && latest && !hasOpen &&
            <button className="btn btn-primary" onClick={() => revise.mutate()} disabled={revise.isPending}>Start revision {x.revision + 1}</button>}
        </div>
      </div>

      {notice && <div className="notice" role="status"><CheckIcon />{notice}<button className="link-btn" onClick={() => setNotice(null)}>Dismiss</button></div>}
      {error && (
        <div className="form-error" role="alert" style={{ marginBottom: 16 }}>
          {error.message}
          {error.missing.length > 0 && <> Still needed: {error.missing.join(", ")}.</>}
        </div>
      )}
      {x.status === "pending_approval" && (
        <div className="callout" role="note">
          <strong>{x.submitted_by}</strong> sent this for approval {x.submitted_at && ago(x.submitted_at)}
          {ap.required.length > 0 && <> because of {ap.required.map((r) => r.describe).join("; ")}</>}.
          {x.internal_note && <> Reason given: “{x.internal_note}”</>}
          {" "}{ap.can_act ? `It is your step as ${ap.current_label}.` : `Now waiting for the ${ap.current_label}.`}
        </div>
      )}
      {x.status === "draft" && x.approval_note && <div className="callout" role="note">Sent back by the {x.approval_note.split(": ")[0]}: “{x.approval_note.split(": ").slice(1).join(": ")}”</div>}
      {editable && ap.needed.length > 0 && (
        <div className="callout" role="note">
          As priced, this needs approval from {ap.needed.map((n) => n.label + (n.holder ? ` (${n.holder})` : " (nobody assigned: the CEO takes it)")).join(", then ")}
          {" "}because of {ap.required.map((r) => r.describe).join("; ")}. Add a note for the approvers before sending.
        </div>
      )}
      {x.status === "approved" && (
        <div className="callout callout-good" role="note">
          Approved by {x.approved_by}{x.approved_at && ` on ${date(x.approved_at)}`}{x.approval_note && `: ${x.approval_note.replace(/[.\s]+$/, "")}`}. Approved quotations are locked; start a new revision to change prices.
        </div>
      )}
      {x.newer_design && <div className="callout" role="note">Engineering has approved a newer design. Start a new revision to quote it; prices are kept item by item.</div>}

      <section className="panel kpis" aria-label="Quotation totals" aria-live="polite">
        <div className="kpi"><div className="kpi-label">Price before GST</div><div className="kpi-value">{inrCompact(totals.price)}</div>
          <div className="kpi-sub">{solar ? <>₹{(Number(totals.price) / (Number(x.design.dc_kwp) * 1000)).toFixed(2)} per Wp · {kwp(x.design.dc_kwp)}</>
            : x.design.kind === "water" ? <>{inr(String(Number(totals.price) / Math.max(Number(x.design.capacity ?? 1), 1)))} per KLD · {Number(x.design.capacity ?? 0).toLocaleString("en-IN")} KLD</>
            : <>{Number(x.design.capacity ?? 0).toLocaleString("en-IN")} panels</>}</div></div>
        {seesCost && <div className="kpi"><div className="kpi-label">Cost</div><div className="kpi-value">{inrCompact(totals.cost ?? "0")}</div><div className="kpi-sub">From the design and added lines</div></div>}
        {seesMargin ? (
          <div className={`kpi${totals.below_floor ? " kpi-bad" : ""}`}>
            <div className="kpi-label">Margin</div>
            <div className="kpi-value">{totals.margin_pct}%</div>
            <MarginBar pct={marginPct} floor={floor} />
            <div className="kpi-sub">{seesCost && <>{inrCompact(totals.margin ?? "0")} · </>}floor {totals.floor_pct}%{totals.below_floor ? (x.status === "approved" || x.status === "superseded" ? ": approved under the floor" : ": needs approval") : ""}</div>
          </div>
        ) : (
          <div className={`kpi${neededNow.length ? " kpi-warn" : ""}`}>
            <div className="kpi-label">Approval</div>
            <div className="kpi-value kpi-value-s">{neededNow.length ? "Needed" : "Not needed"}</div>
            <div className="kpi-sub">{neededNow.length ? neededNow.join(", then ") : "Within the company's pricing rules"}</div>
          </div>
        )}
        <div className="kpi"><div className="kpi-label">Total with GST</div><div className="kpi-value">{inrCompact(totals.total)}</div><div className="kpi-sub">GST {totals.gst_rate}%: {inrCompact(totals.gst)}</div></div>
      </section>

      <div className="record">
        <div className="record-main">
          <section className="panel" aria-labelledby="qt-lines">
            <div className="panel-head">
              <h2 id="qt-lines">Prices</h2>
              {editable && seesMargin && (
                <form className="inline-form" onSubmit={(e: FormEvent) => { e.preventDefault(); if (margin) applyMargin.mutate(); }}>
                  <label htmlFor="apply-m" className="muted">Set every line to</label>
                  <input id="apply-m" inputMode="decimal" value={margin} onChange={(e) => setMargin(e.target.value)} placeholder={st.default_margin_pct} />
                  <span className="muted">% margin</span>
                  <button className="btn btn-small btn-ghost" type="submit" disabled={!margin || applyMargin.isPending}>Apply</button>
                </form>
              )}
            </div>
            <div className="panel-body table-wrap">
              <table className="data quote-lines">
                <thead><tr><th>Item</th><th className="r">Quantity</th>{seesMargin && <th className="r">Unit cost</th>}<th className="r">Unit price</th><th className="r">Amount</th>{seesCost && <th className="r">Margin</th>}{editable && <th aria-label="Remove" />}</tr></thead>
                <tbody>
                  {draft.lines.map((ln, i) => {
                    if (ln.source === "freight") return null;
                    const calc = lines.find((c) => c.source === ln.source && c.code === ln.code && c.name === ln.name);
                    const loss = seesCost && calc && calc.cost != null && Number(calc.price) < Number(calc.cost);
                    const added = ln.source === "added";
                    return (
                      <tr key={i} className={loss ? "row-bad" : undefined}>
                        <td>
                          {editable && added ? (
                            <span className="added-line">
                              <input aria-label="Description" value={ln.name} placeholder="Description, for example Civil work for inverter room" onChange={(e) => setLine(i, "name", e.target.value)} />
                              <select aria-label="Type" value={ln.category} onChange={(e) => setLine(i, "category", e.target.value)}>
                                {st.added_categories.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
                              </select>
                            </span>
                          ) : <>{ln.name}<span className="sub">{added ? "Added to the quotation" : CATEGORY_LABEL[ln.category] ?? ln.category}</span></>}
                        </td>
                        <td className="r nowrap">
                          {editable && added
                            ? <input className="num-in" aria-label={`Quantity of ${ln.name}`} inputMode="decimal" value={ln.qty} onChange={(e) => setLine(i, "qty", e.target.value)} />
                            : Number(ln.qty).toLocaleString("en-IN")} <span className="muted">{ln.unit}</span>
                        </td>
                        {seesMargin && (
                          <td className="r nowrap">
                            {editable && added
                              ? <input className="num-in" aria-label={`Unit cost of ${ln.name}`} inputMode="decimal" value={ln.unit_cost ?? ""} onChange={(e) => setLine(i, "unit_cost", e.target.value)} />
                              : ln.unit_cost != null ? inr(ln.unit_cost) : <span className="muted" title="Hidden for your role">–</span>}
                          </td>
                        )}
                        <td className="r nowrap">
                          {editable
                            ? <input className="num-in price-in" aria-label={`Unit price of ${ln.name}`} inputMode="decimal" value={ln.unit_price} onChange={(e) => setLine(i, "unit_price", e.target.value)} />
                            : inr(ln.unit_price)}
                        </td>
                        <td className="r nowrap">{calc?.price ? inr(calc.price) : "–"}</td>
                        {seesCost && <td className={`r nowrap${loss ? " bad-text" : ""}`}>{calc?.margin_pct != null ? `${calc.margin_pct}%` : "–"}</td>}
                        {editable && <td>{added && <button className="link-btn" onClick={() => removeLine(i)} aria-label={`Remove ${ln.name || "line"}`}>Remove</button>}</td>}
                      </tr>
                    );
                  })}
                  {freightLine && (
                    <tr>
                      <td>{freightLine.name}<span className="sub">{draft.freight.mode === "included" ? "A cost only: included in the prices above" : "Set under Delivery and freight"}</span></td>
                      <td className="r nowrap">1 <span className="muted">lot</span></td>
                      {seesMargin && <td className="r nowrap">{freightLine.unit_cost != null ? inr(freightLine.unit_cost) : <span className="muted">–</span>}</td>}
                      <td className="r nowrap">{draft.freight.mode === "included" ? <span className="muted">Included</span> : inr(freightLine.unit_price)}</td>
                      <td className="r nowrap">{draft.freight.mode === "included" ? "–" : inr(freightLine.price ?? "0")}</td>
                      {seesCost && <td className="r nowrap">{freightLine.margin_pct != null && draft.freight.mode !== "included" ? `${freightLine.margin_pct}%` : "–"}</td>}
                      {editable && <td />}
                    </tr>
                  )}
                </tbody>
                <tfoot>
                  <tr><td colSpan={seesMargin ? 4 : 3}>Price before GST</td><td className="r nowrap">{inr(totals.price)}</td>{seesCost && <td className="r">{totals.margin_pct}%</td>}{editable && <td />}</tr>
                </tfoot>
              </table>
              {editable && vis !== "prices" && <button className="btn btn-small btn-ghost" style={{ margin: "12px 16px" }} onClick={addLine}>Add a line</button>}
              {totals.loss_lines.length > 0 && <p className="fine bad-text" style={{ margin: "0 16px 12px" }}>Priced below cost: {totals.loss_lines.join(", ")}.</p>}
              <p className="fine" style={{ margin: "0 16px 14px" }}>
                Design lines keep engineering's quantities and costs; only their price can change. Costs never appear on the customer's proposal.
                {vis === "margin" && " Item costs are hidden for your role; you see the overall margin."}
                {vis === "prices" && " Costs and margins are hidden for your role; the approval box above tells you if a price needs approval."}
              </p>
            </div>
          </section>

          <AddressPanel draft={draft} quote={x} setup={st} editable={editable} onChange={(fn) => edit(fn)} />
          <FreightPanel freight={draft.freight} saved={live?.freight ?? x.freight} setup={st} editable={editable} seesCost={seesCost} solar={solar}
                        onChange={(f) => edit((d) => { d.freight = f; })} />

          <section className="panel" aria-labelledby="qt-terms">
            <div className="panel-head"><h2 id="qt-terms">Payment milestones</h2><span className={`aside${termsTotal !== 100 ? " bad-text" : ""}`}>{termsTotal}% of 100%</span></div>
            <div className="panel-body">
              <table className="data terms">
                <tbody>
                  {draft.payment_terms.map((t, i) => (
                    <tr key={i}>
                      <td>{editable ? <input aria-label="Milestone" value={t.label} onChange={(e) => setTerm(i, "label", e.target.value)} /> : t.label}</td>
                      <td className="r nowrap">{editable ? <><input className="num-in" aria-label={`Percent for ${t.label}`} inputMode="decimal" value={t.percent} onChange={(e) => setTerm(i, "percent", e.target.value)} /> %</> : `${t.percent}%`}</td>
                      <td className="r nowrap">{inr(String((Number(totals.total) * (Number(t.percent) || 0)) / 100))}</td>
                      {editable && <td><button className="link-btn" onClick={() => edit((d) => { d.payment_terms.splice(i, 1); })} aria-label={`Remove ${t.label}`}>Remove</button></td>}
                    </tr>
                  ))}
                </tbody>
              </table>
              {editable && <button className="btn btn-small btn-ghost" style={{ marginTop: 10 }} onClick={() => edit((d) => d.payment_terms.push({ label: "", percent: "0" }))}>Add a milestone</button>}
              {termsTotal !== 100 && <p className="field-error" style={{ marginTop: 8 }}>The milestones must add up to 100% before finalising.</p>}
              <p className="fine" style={{ marginTop: 8 }}>Amounts include GST. These milestones become the invoice schedule once the order is won.</p>
            </div>
          </section>

          <section className="panel" aria-labelledby="qt-note">
            <div className="panel-head"><h2 id="qt-note">Terms on the proposal</h2></div>
            <div className="panel-body">
              {editable ? <textarea className="full" rows={4} aria-labelledby="qt-note" value={draft.customer_note} onChange={(e) => edit((d) => { d.customer_note = e.target.value; })} />
                : <p className="record-notes">{x.customer_note || "No terms."}</p>}
            </div>
          </section>
        </div>

        <aside className="record-side">
          {x.status === "approved" && <WonPanel quoteId={x.id} stage={x.stage} />}
          {ap.steps.length > 0 && (
            <section className="panel" aria-labelledby="qt-chain">
              <div className="panel-head"><h2 id="qt-chain">Approval chain</h2><span className="aside">In order</span></div>
              <div className="panel-body">
                <ol className="chain">
                  {ap.steps.map((s) => (
                    <li key={s.seq} className={`chain-${s.status}${s.duty === ap.current ? " chain-now" : ""}`}>
                      <span className="chain-dot" aria-hidden="true">{s.status === "approved" ? "✓" : s.status === "returned" ? "↩" : s.seq}</span>
                      <div>
                        <strong>{s.label}</strong>
                        <span className="muted"> {s.acted_by ?? s.holder ?? "the CEO"}{s.acted_as === "delegate" ? " (standing in)" : ""}</span>
                        <div className="chain-state">
                          {s.status === "approved" && <>Approved{s.acted_at && ` ${ago(s.acted_at)}`}</>}
                          {s.status === "returned" && <>Sent back{s.acted_at && ` ${ago(s.acted_at)}`}</>}
                          {s.status === "cancelled" && "Not reached"}
                          {s.status === "pending" && (s.duty === ap.current ? (ap.can_act ? "Your step now" : "Waiting now") + (s.delegate ? `; ${s.delegate} can stand in` : "") : "Waits for the step before")}
                        </div>
                        {s.note && <p className="chain-note">“{s.note}”</p>}
                      </div>
                    </li>
                  ))}
                </ol>
                <p className="fine">Asked for by: {Array.from(new Set(ap.steps.flatMap((s) => s.reasons.split("; ")))).join("; ")}.</p>
              </div>
            </section>
          )}
          <section className="panel" aria-labelledby="qt-basis">
            <div className="panel-head"><h2 id="qt-basis">Quotation details</h2></div>
            <div className="panel-body">
              <div className="form-grid form-grid-1">
                <label className="field"><span className="field-label">GST rate</span>
                  <select value={draft.gst_rate} disabled={!editable} onChange={(e) => edit((d) => { d.gst_rate = e.target.value; })}>
                    {st.gst_rates.map((r) => <option key={r} value={r}>{r}%</option>)}
                  </select>
                  <span className="field-hint">Use the rate your CA has confirmed for this supply.</span>
                </label>
                <label className="field"><span className="field-label">Valid until</span>
                  <input type="date" value={draft.valid_until} disabled={!editable} onChange={(e) => edit((d) => { d.valid_until = e.target.value; })} />
                </label>
                {solar && <label className="field"><span className="field-label">Customer's tariff (₹ per kWh)</span>
                  <input inputMode="decimal" value={draft.tariff_per_kwh} disabled={!editable} onChange={(e) => edit((d) => { d.tariff_per_kwh = e.target.value; })} />
                  <span className="field-hint">From their electricity bill; used for the savings on the proposal.</span>
                </label>}
              </div>
            </div>
          </section>

          {!sav && (
          <section className="panel" aria-labelledby="qt-sav">
            <div className="panel-head"><h2 id="qt-sav">The plant</h2></div>
            <div className="panel-body">
              <dl className="statement statement-wrap">
                <div><dt>{x.design.kind === "water" ? "Capacity" : "Panels"}</dt><dd>{Number(x.design.capacity ?? 0).toLocaleString("en-IN")}{x.design.kind === "water" ? " KLD" : ""}</dd></div>
                {x.design.process_label && <div><dt>Process</dt><dd>{x.design.process_label}</dd></div>}
                {x.design.flow_m3h && <div><dt>Design flow</dt><dd>{x.design.flow_m3h} m³/h</dd></div>}
                {x.design.standard && <div><dt>Treated to</dt><dd>{x.design.standard}</dd></div>}
                {x.design.template && <div><dt>Template</dt><dd>{x.design.template}</dd></div>}
              </dl>
            </div>
          </section>
          )}
          {sav && (
          <section className="panel" aria-labelledby="qt-sav">
            <div className="panel-head"><h2 id="qt-sav">What the customer saves</h2></div>
            <div className="panel-body">
              <dl className="statement">
                <div><dt>Energy a year</dt><dd>{Number(x.design.annual_kwh).toLocaleString("en-IN")} kWh</dd></div>
                <div><dt>Saving in the first year</dt><dd>{inr(sav.first_year)}</dd></div>
                <div className="grand"><dt>Simple payback</dt><dd>{sav.payback_years} years</dd></div>
              </dl>
              <p className="fine" style={{ marginTop: 8 }}>On the total with GST, before any tax benefit or tariff rise.</p>
            </div>
          </section>
          )}

          <section className="panel" aria-labelledby="qt-int">
            <div className="panel-head"><h2 id="qt-int">Note for the approver</h2></div>
            <div className="panel-body">
              {editable ? (
                <textarea className={`full${error?.missing.includes("Note for the approver") && !draft.internal_note.trim() ? " has-error-input" : ""}`} rows={3} aria-labelledby="qt-int" value={draft.internal_note}
                          placeholder={totals.below_floor ? "Needed: why this margin is worth accepting." : "Only needed if the margin goes under the floor."}
                          onChange={(e) => edit((d) => { d.internal_note = e.target.value; })} />
              ) : <p className="record-notes">{x.internal_note || <span className="muted">None.</span>}</p>}
              <p className="fine" style={{ marginTop: 6 }}>Never printed on the proposal.</p>
            </div>
          </section>

          <section className="panel" aria-labelledby="qt-revs">
            <div className="panel-head"><h2 id="qt-revs">Revisions</h2></div>
            <div className="panel-body">
              <ul className="mini-list">
                {x.revisions.map((r) => (
                  <li key={r.id}>
                    {r.id === x.id ? <strong>Revision {r.revision}</strong> : <Link to={`/app/commercial/quotes/${r.id}`}>Revision {r.revision}</Link>}
                    <span className="muted">{inrCompact(r.price)}</span>
                    <span className={`pill ${quotePill(r.status)}`}>{r.status_label}</span>
                  </li>
                ))}
              </ul>
              {canSeeSales && <Link className="aside" to={`/app/crm/opportunities/${x.opportunity_id}`}>Open the opportunity</Link>}
              <p className="fine" style={{ marginTop: 8 }}>Prepared by {x.created_by}. {dirty ? "Unsaved changes." : `Last saved ${ago(x.updated_at)}.`}</p>
            </div>
          </section>
        </aside>
      </div>
      {deciding && <DecisionDialog kind={deciding} quote={x} step={ap.current_label ?? ""} onClose={() => setDeciding(null)}
                                   onDone={(r) => { setDeciding(null); refresh(r, deciding === "return" ? "Sent back to the salesperson."
                                     : r.status === "approved" ? `Approved. That was the last step; the opportunity's value is now ${inrCompact(r.totals.price)}.`
                                     : `Approved. It now goes to the ${r.approval.current_label}.`); qc.invalidateQueries({ queryKey: ["approvals"] }); }} />}
    </div>
  );
}

function MarginBar({ pct, floor }: { pct: number; floor: number }) {
  const max = Math.max(30, Math.ceil((Math.max(pct, floor) + 5) / 5) * 5);
  const w = Math.max(0, Math.min(100, (pct / max) * 100));
  return (
    <div className="margin-bar" role="img" aria-label={`Margin ${pct}% against a floor of ${floor}%`}>
      <i className={pct < floor ? "below" : ""} style={{ width: `${w}%` }} />
      <b style={{ left: `${(floor / max) * 100}%` }} />
    </div>
  );
}

function DecisionDialog({ kind, quote, step, onClose, onDone }: { kind: "approve" | "return"; quote: Quote; step: string; onClose: () => void; onDone: (q: Quote) => void }) {
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<Quote>(`/api/commercial/quotes/${quote.id}/${kind}`, { method: "POST", body: JSON.stringify({ note }) }),
    onSuccess: onDone,
    onError: (e) => setError(e instanceof ApiError ? e.message : "That did not work. Try again."),
  });
  return (
    <Dialog title={kind === "approve" ? `Approve as ${step}: ${quote.totals.margin_pct}% margin` : "Send back to the salesperson"} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); if (!note.trim()) { setError(kind === "approve" ? "Say why this margin is acceptable." : "Say what should change."); return; } m.mutate(); }} noValidate>
        <p className="fine">
          {quote.customer}: {inrCompact(quote.totals.price)} before GST, {quote.totals.margin_pct}% margin against the {quote.totals.floor_pct}% floor
          ({inrCompact(String(Number(quote.totals.price) * (Number(quote.totals.floor_pct) - Number(quote.totals.margin_pct)) / 100))} less margin than the floor allows).
        </p>
        <label className="field"><span className="field-label">{kind === "approve" ? "Why this is acceptable" : "What should change"}<span className="req" aria-label="required"> *</span></span>
          <textarea rows={3} value={note} onChange={(e) => setNote(e.target.value)}
                    placeholder={kind === "approve" ? "For example: reference plant, second site expected next year." : "For example: hold at least 12%; offer a longer warranty instead."} />
        </label>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending}>{kind === "approve" ? "Approve" : "Send back"}</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}


function AddressBlock({ title, a, states, editable, onChange }: { title: string; a: Address; states: string[]; editable: boolean; onChange: (a: Address) => void }) {
  if (!editable) {
    return (
      <div className="addr">
        <div className="addr-title">{title}</div>
        <strong>{a.name}</strong>
        {a.address.split("\n").map((l) => <span key={l}>{l}</span>)}
        <span className="muted">{a.state}{a.gstin && ` · GSTIN ${a.gstin}`}</span>
        {a.contact && <span className="muted">Contact: {a.contact}</span>}
      </div>
    );
  }
  const set = (k: keyof Address, v: string) => onChange({ ...a, [k]: v });
  return (
    <div className="addr">
      <div className="addr-title">{title}</div>
      <label className="field"><span className="field-label">Name</span><input value={a.name} onChange={(e) => set("name", e.target.value)} /></label>
      <label className="field"><span className="field-label">Address<span className="req" aria-label="required"> *</span></span>
        <textarea className="full" rows={3} value={a.address} onChange={(e) => set("address", e.target.value)} /></label>
      <div className="form-grid">
        <label className="field"><span className="field-label">State</span>
          <select value={a.state} onChange={(e) => set("state", e.target.value)}>{states.map((s) => <option key={s}>{s}</option>)}</select></label>
        <label className="field"><span className="field-label">GSTIN</span><input value={a.gstin} placeholder="Optional" onChange={(e) => set("gstin", e.target.value.toUpperCase())} /></label>
      </div>
    </div>
  );
}

function AddressPanel({ draft, quote, setup, editable, onChange }: {
  draft: Draft; quote: Quote; setup: CommercialSetup; editable: boolean; onChange: (fn: (d: Draft) => void) => void;
}) {
  const same = draft.ship_to.same_as_bill_to;
  const place = same ? draft.bill_to.state : draft.ship_to.state;
  return (
    <section className="panel" aria-labelledby="qt-addr">
      <div className="panel-head"><h2 id="qt-addr">Customer addresses</h2>
        <span className="aside">Place of supply: {place}{quote.place_code && place === quote.place_of_supply ? ` (${quote.place_code})` : ""}</span></div>
      <div className="panel-body">
        <div className="addr-grid">
          <AddressBlock title="Bill to" a={draft.bill_to} states={setup.states} editable={editable} onChange={(a) => onChange((d) => { d.bill_to = a; })} />
          <div>
            {editable && (
              <label className="check-inline">
                <input type="checkbox" checked={same} onChange={(e) => onChange((d) => { d.ship_to.same_as_bill_to = e.target.checked; })} />
                Ship to the same address
              </label>
            )}
            {same ? <div className="addr"><div className="addr-title">Ship to</div><span className="muted">Same as bill to</span></div>
              : <AddressBlock title="Ship to (the installation site)" a={draft.ship_to} states={setup.states} editable={editable}
                              onChange={(a) => onChange((d) => { d.ship_to = { ...d.ship_to, ...a }; })} />}
          </div>
        </div>
        <p className="fine" style={{ marginTop: 10 }}>
          GST follows the site: {quote.supply_type === "intra" ? "CGST and SGST" : "IGST"} on this quotation
          {editable ? " (recalculated when you save)" : ""}. Have your CA confirm place of supply for unusual cases.
          The billing address is remembered for this customer's next quotation and invoices.
        </p>
      </div>
    </section>
  );
}

function FreightPanel({ freight, saved, setup, editable, seesCost, solar, onChange }: {
  freight: Freight; saved: Freight; setup: CommercialSetup; editable: boolean; seesCost: boolean; solar: boolean; onChange: (f: Freight) => void;
}) {
  const modes = Object.entries(setup.freight_modes) as [FreightMode, string][];
  const help: Record<FreightMode, string> = {
    included: "The customer sees one all-in price. The freight estimate counts as a cost, so the margin is real.",
    line: "Shown on the proposal as its own line, at the price you set.",
    actuals: "Not in the price. The proposal says freight is billed at actuals with the delivery milestone; the estimate stays internal.",
  };
  return (
    <section className="panel" aria-labelledby="qt-fr">
      <div className="panel-head"><h2 id="qt-fr">Delivery and freight</h2></div>
      <div className="panel-body">
        <div className="freight-modes" role="radiogroup" aria-label="How freight is charged">
          {modes.map(([k, label]) => (
            <label key={k} className={`freight-mode${freight.mode === k ? " on" : ""}`}>
              <input type="radio" name="freight-mode" checked={freight.mode === k} disabled={!editable} onChange={() => onChange({ ...freight, mode: k })} />
              <span><strong>{label}</strong><span className="sub">{help[k]}</span></span>
            </label>
          ))}
        </div>
        <div className="form-grid" style={{ marginTop: 12 }}>
          {seesCost && (
            <label className="field"><span className="field-label">Estimated freight cost (₹)</span>
              <input inputMode="decimal" value={freight.amount ?? ""} disabled={!editable} onChange={(e) => onChange({ ...freight, amount: e.target.value })} />
              <span className="field-hint">{solar ? "Started from the company's rate per kWp; change it" : "Enter the delivery cost"} if you have a transporter's quote.</span>
            </label>
          )}
          {freight.mode === "line" && (
            <label className="field"><span className="field-label">Price on the proposal (₹)<span className="req" aria-label="required"> *</span></span>
              <input inputMode="decimal" value={freight.price} disabled={!editable} onChange={(e) => onChange({ ...freight, price: e.target.value })} />
            </label>
          )}
          {freight.mode === "actuals" && saved.amount != null && Number(saved.amount) > 0 && (
            <p className="fine">Estimate for the approver: {inr(saved.amount)}. It is not in the quoted price or the margin.</p>
          )}
        </div>
      </div>
    </section>
  );
}

/** Won: the approved quotation becomes a project, with its billing milestones from the payment terms. */
function WonPanel({ quoteId, stage }: { quoteId: string; stage: string }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const canOpen = useCan("projects", "edit");
  const proj = useQuery({ queryKey: ["com", "project", quoteId], queryFn: () => api<{ code: string; name: string; stage: string } | null>(`/api/commercial/quotes/${quoteId}/project`) });
  const tpls = useTemplates();
  const inWeek = (() => { const d = new Date(); d.setDate(d.getDate() + 7); return d.toISOString().slice(0, 10); })();
  const [tid, setTid] = useState("");
  const [start, setStart] = useState(inWeek);
  const [error, setError] = useState<string | null>(null);
  const create = useMutation({
    mutationFn: () => api<{ code: string }>(`/api/commercial/quotes/${quoteId}/project`, { method: "POST", body: JSON.stringify({ template_id: tid, start_date: start }) }),
    onSuccess: () => { qc.invalidateQueries(); },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The project could not be opened. Try again."),
  });
  if (proj.isLoading) return null;
  return (
    <section className="panel" aria-labelledby="qt-won">
      <div className="panel-head"><h2 id="qt-won">{proj.data ? "Won" : "Customer accepted?"}</h2></div>
      <div className="panel-body">
        {proj.data ? (
          <>
            <p>Project <strong>{proj.data.code}</strong> is open, with billing milestones from this quotation's payment terms.</p>
            <div className="form-actions">
              <button className="btn btn-primary btn-small" onClick={() => navigate(`/app/projects/${proj.data!.code}`)}>Open the project plan</button>
              <button className="btn btn-ghost btn-small" onClick={() => navigate(`/app/finance/billing?project=${proj.data!.code}`)}>Billing milestones</button>
            </div>
          </>
        ) : stage === "lost" ? <p className="muted">This opportunity is marked lost.</p> : canOpen ? (
          <>
            <p className="muted">Marks the deal won and opens its project: contract value and budget from this quotation, its payment terms as the billing milestones, and a draft plan from the template you choose. Target commissioning is the plan's finish.</p>
            <label className="field"><span className="field-label">Plan template</span>
              <select value={tid} onChange={(e) => setTid(e.target.value)}>
                <option value="">Choose a template</option>
                {tpls.data?.map((x) => <option key={x.id} value={x.id}>{x.name} ({x.working_days} working days)</option>)}
              </select></label>
            <label className="field"><span className="field-label">Work starts on</span>
              <input type="date" value={start} min={new Date().toISOString().slice(0, 10)} onChange={(e) => setStart(e.target.value)} /></label>
            {error && <div className="form-error" role="alert">{error}</div>}
            <div className="form-actions"><button className="btn btn-primary btn-small" disabled={create.isPending || !tid || !start} onClick={() => create.mutate()}>{create.isPending ? "Opening…" : "Mark won and open the project"}</button></div>
          </>
        ) : <p className="muted">When the customer accepts, someone in Projects opens the project from here.</p>}
      </div>
    </section>
  );
}
