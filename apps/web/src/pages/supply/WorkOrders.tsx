import { FilterSelect, ListTools, NoMatches, matches, useListQuery } from "../../components/ListTools";
import { useEffect, useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Dialog } from "../../components/Dialog";
import { DocFooter, DocHeader, DocumentPage, useLetterhead } from "../../components/Letterhead";
import { useCan } from "../../lib/access";
import { api } from "../../lib/api";
import { ago, date, inr, inr2, inrCompact } from "../../lib/format";
import { session } from "../../lib/api";
import { useVendors } from "../../lib/supply";
import { LoadError, Loading } from "../Dashboard";
import { Notice, ProcurementShell, errorText } from "./ProcurementPages";

type WOStatus = "draft" | "pending_approval" | "approved" | "closed" | "cancelled";
type WORow = {
  id: string; number: string; project: string; vendor: string; vendor_id: string; title: string; status: WOStatus; status_label: string;
  taxable: string; retention_pct: string; created_by: string; created_at: string; returned: boolean; certified?: string; to_certify?: number;
};
type WOLine = { id: string; description: string; unit: string; qty: string; rate: string; sac: string; amount: string; done: string; waiting: string; left: string; done_value: string };
type Measurement = {
  id: string; number: string; measured_on: string; lines: { line_id: string; description: string; unit: string; qty: string; rate: string; value: string }[];
  value: string; note: string; status: "recorded" | "certified" | "billed" | "rejected"; status_label: string; recorded_by: string; recorded_by_email: string;
  certified_by: string | null; reject_note: string | null; can_certify: boolean;
};
type WOBill = { id: string; number: string; date: string; reference: string; kind: "subcontract" | "retention"; taxable: string; gst: string; tds: string; retention: string; total: string; open: string };
type WorkOrder = WORow & {
  project_name: string; customer: string; project_stage: string; scope: string; terms: string; lines: WOLine[]; gst_rate: string; gst: string;
  tds_nature: string; vendor_gstin: string | null; start_on: string | null; finish_on: string | null; return_note: string | null; closed_reason: string | null;
  released_value: string; certified: string; billed: string; retention_held: string; retention_released: boolean; left_value: string;
  measurements: Measurement[]; bills: WOBill[]; steps: { duty: string; status: string; by: string | null; as: string | null; note: string | null; at: string | null }[];
  can_decide: boolean; acting_as: string | null; waiting_for: string | null; units: string[]; tds_options: { key: string; label: string; rate: string }[];
};

const PILL: Record<WOStatus, string> = { draft: "pill", pending_approval: "pill pill-warning", approved: "pill pill-good", closed: "pill", cancelled: "pill" };
const MPILL: Record<Measurement["status"], string> = { recorded: "pill pill-warning", certified: "pill pill-info", billed: "pill pill-good", rejected: "pill" };

const useWorkOrders = (project?: string) =>
  useQuery({ queryKey: ["supply", "work-orders", project ?? "all"], queryFn: () => api<WORow[]>(`/api/supply/work-orders${project ? `?project=${project}` : ""}`) });
const useWorkOrder = (id: string) => useQuery({ queryKey: ["supply", "work-order", id], queryFn: () => api<WorkOrder>(`/api/supply/work-orders/${id}`) });

// ---- lists -------------------------------------------------------------------------------------------------------

function WOTable({ rows, showProject = true }: { rows: WORow[]; showProject?: boolean }) {
  if (rows.length === 0) return <p className="empty">No work orders yet.</p>;
  return (
    <div className="table-wrap">
      <table className="data">
        <thead><tr><th>Work order</th>{showProject && <th>Project</th>}<th>Subcontractor</th><th>Status</th><th className="r">Value</th><th className="r">Certified</th></tr></thead>
        <tbody>{rows.map((w) => (
          <tr key={w.id}>
            <td><Link to={`/app/procurement/work-orders/${w.id}`}><strong>{w.number}</strong></Link><span className="sub">{w.title}</span></td>
            {showProject && <td><Link to={`/app/procurement/projects/${w.project}`}>{w.project}</Link></td>}
            <td>{w.vendor}</td>
            <td><span className={PILL[w.status]}>{w.status_label}</span>{w.returned && <span className="sub bad-text">Sent back</span>}
              {!!w.to_certify && <span className="sub warn-text">{w.to_certify} measurement{w.to_certify === 1 ? "" : "s"} to certify</span>}</td>
            <td className="r num">{inrCompact(w.taxable)}</td>
            <td className="r num">{Number(w.certified ?? 0) ? inrCompact(w.certified!) : "–"}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

export function ProcurementWorkOrders() {
  const q = useWorkOrders();
  const [search, setSearch] = useListQuery();
  const [status, setStatus] = useState("");
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const statuses = [...new Map(q.data.map((w) => [w.status, w.status_label])).entries()];
  const rows = q.data.filter((w) => (!status || w.status === status) && matches(search, w.number, w.title, w.vendor, w.project));
  const clear = () => { setSearch(""); setStatus(""); };
  return (
    <ProcurementShell title="Procurement" summary="Services and subcontracted work on projects: ordered at unit rates, measured and certified at site, billed with retention held until handover. Raise one from the project's page.">
      <section className="panel" aria-labelledby="wo-h">
        <div className="panel-head"><h2 id="wo-h">Work orders</h2><span className="aside">{q.data.length}</span></div>
        <div className="panel-body">
          <ListTools q={search} setQ={setSearch} placeholder="Search work order, subcontractor, project or work"
                     shown={rows.length} total={q.data.length} noun="work orders" filtered={!!status} onClear={clear}>
            <FilterSelect label="Statuses" value={status} onChange={setStatus} options={statuses} />
          </ListTools>
          {rows.length === 0 && q.data.length > 0 ? <NoMatches onClear={clear} /> : <WOTable rows={rows} />}
        </div>
      </section>
    </ProcurementShell>
  );
}

/** On a project's procurement page. */
export function ProjectWorkOrders({ code, open }: { code: string; open: boolean }) {
  const q = useWorkOrders(code);
  const canEdit = useCan("supply", "edit");
  const [raising, setRaising] = useState(false);
  return (
    <section className="panel" aria-labelledby="pwo-h">
      <div className="panel-head"><h2 id="pwo-h">Work orders</h2>
        {canEdit && open && <button className="btn btn-ghost btn-small" onClick={() => setRaising(true)}>New work order</button>}</div>
      <div className="panel-body">{q.data ? <WOTable rows={q.data} showProject={false} /> : null}
        <p className="fine">For installation, civil, electrical and other work by a subcontractor, paid on work measured at site.</p></div>
      {raising && <NewWorkOrder code={code} onClose={() => setRaising(false)} />}
    </section>
  );
}

function NewWorkOrder({ code, onClose }: { code: string; onClose: () => void }) {
  const navigate = useNavigate();
  const v = useVendors();
  const [title, setTitle] = useState("");
  const [vendor, setVendor] = useState("");
  const [error, setError] = useState<string | null>(null);
  const subs = (v.data?.vendors ?? []).filter((x) => x.approved && x.supplies.some((s) => s.category === "service"));
  const m = useMutation({
    mutationFn: () => api<WorkOrder>(`/api/supply/projects/${code}/work-orders`, { method: "POST", body: JSON.stringify({
      title, vendor_id: vendor, lines: [{ description: title, unit: "lump sum", qty: 1, rate: 0 }] }) }),
    onSuccess: (w) => navigate(`/app/procurement/work-orders/${w.id}`),
    onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={`New work order for ${code}`} onClose={onClose}>
      <label className="field"><span className="field-label">What the work is</span>
        <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="For example: Installation and commissioning of the rooftop plant" /></label>
      <label className="field"><span className="field-label">Subcontractor</span>
        <select value={vendor} onChange={(e) => setVendor(e.target.value)}>
          <option value="">Choose…</option>{subs.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
        </select>
        <span className="field-hint">Vendors approved for services and installation. <Link to="/app/procurement/vendors">Vendors</Link></span></label>
      <p className="muted">The draft opens next: add the lines of work with their units and rates, retention and dates.</p>
      {error && <div className="form-error" role="alert">{error}</div>}
      <div className="form-actions">
        <button className="btn btn-primary" disabled={!vendor || title.trim().length < 5 || m.isPending} onClick={() => { setError(null); m.mutate(); }}>Create draft</button>
        <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
      </div>
    </Dialog>
  );
}

// ---- the work order ------------------------------------------------------------------------------------------

type Draft = { title: string; scope: string; vendor_id: string; gst_rate: string; retention_pct: string; tds_nature: string; start_on: string; finish_on: string; terms: string;
  lines: { id?: string; description: string; unit: string; qty: string; rate: string; sac: string }[] };

const toDraft = (w: WorkOrder): Draft => ({
  title: w.title, scope: w.scope, vendor_id: w.vendor_id, gst_rate: w.gst_rate, retention_pct: w.retention_pct, tds_nature: w.tds_nature ?? "contractor_firm",
  start_on: w.start_on ?? "", finish_on: w.finish_on ?? "", terms: w.terms,
  lines: w.lines.map((l) => ({ id: l.id, description: l.description, unit: l.unit, qty: l.qty, rate: l.rate, sac: l.sac })),
});

export function WorkOrderPage() {
  const { id = "" } = useParams();
  const q = useWorkOrder(id);
  const qc = useQueryClient();
  const canEdit = useCan("supply", "edit");
  const canProjects = useCan("projects", "edit");
  const canSite = canEdit || canProjects;
  const canFinance = useCan("finance", "edit");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [dirty, setDirty] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [modal, setModal] = useState<null | "measure" | "bill" | "close" | "retention" | { decide: boolean } | { certify: Measurement; ok: boolean }>(null);
  useEffect(() => { if (q.data && !dirty) setDraft(toDraft(q.data)); }, [q.data, dirty]);
  const done = (w: WorkOrder, msg: string) => {
    qc.setQueryData(["supply", "work-order", id], w); qc.invalidateQueries({ queryKey: ["supply", "work-orders"] });
    qc.invalidateQueries({ queryKey: ["approvals"] }); setDirty(false); setModal(null); setNotice(msg); setError(null);
  };
  const save = useMutation({
    mutationFn: () => api<WorkOrder>(`/api/supply/work-orders/${id}`, { method: "PUT", body: JSON.stringify(draft) }),
    onSuccess: (w) => done(w, "Draft saved."), onError: (e) => setError(errorText(e)),
  });
  const submit = useMutation({
    mutationFn: async () => {
      if (dirty) await api(`/api/supply/work-orders/${id}`, { method: "PUT", body: JSON.stringify(draft) });
      return api<WorkOrder>(`/api/supply/work-orders/${id}/submit`, { method: "POST" });
    },
    onSuccess: (w) => done(w, `Sent for approval: ${w.waiting_for} first.`), onError: (e) => setError(errorText(e)),
  });
  const cancel = useMutation({
    mutationFn: () => api<WorkOrder>(`/api/supply/work-orders/${id}/cancel`, { method: "POST" }),
    onSuccess: (w) => done(w, "Work order cancelled."), onError: (e) => setError(errorText(e)),
  });
  if (q.isLoading || !draft) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const w = q.data;
  const editable = w.status === "draft" && canEdit;
  const set = (p: Partial<Draft>) => { setDirty(true); setNotice(null); setDraft({ ...draft, ...p }); };
  const total = draft.lines.reduce((t, l) => t + (Number(l.qty) || 0) * (Number(l.rate) || 0), 0);
  const certifiedOpen = w.measurements.filter((m) => m.status === "certified");

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="crumbs"><Link to="/app/procurement/work-orders">Work orders</Link> / {w.number}</p>
          <h1>{w.number}: {w.title}</h1>
          <p>{w.vendor} · for <Link to={`/app/procurement/projects/${w.project}`}>{w.project}</Link> {w.project_name}, {w.customer} · raised by {w.created_by} {ago(w.created_at)}</p>
        </div>
        <div className="head-actions">
          <span className={PILL[w.status]}>{w.status === "pending_approval" && w.waiting_for ? `Waiting for ${w.waiting_for}` : w.status_label}</span>
          {(w.status === "approved" || w.status === "closed") && <Link className="btn btn-ghost" to={`/work-order/${w.id}`}>Print</Link>}
          {editable && <><button className="btn btn-ghost" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>Save draft</button>
            <button className="btn btn-primary" disabled={submit.isPending} onClick={() => submit.mutate()}>Send for approval</button></>}
          {w.can_decide && <><button className="btn btn-ghost" onClick={() => setModal({ decide: false })}>Send back</button>
            <button className="btn btn-primary" onClick={() => setModal({ decide: true })}>Approve</button></>}
          {w.status === "approved" && canSite && <button className="btn btn-primary" onClick={() => setModal("measure")}>Record work done</button>}
        </div>
      </div>
      <Notice text={notice} onClose={() => setNotice(null)} />
      {error && <div className="form-error" role="alert">{error}</div>}
      {w.return_note && w.status === "draft" && <p className="callout bad" role="note">Sent back by {w.return_note}</p>}
      {w.status === "closed" && <p className="callout" role="note">Closed: {w.closed_reason}. {inr(w.released_value)} not measured went back to the project's budget.</p>}

      <section className="panel kpis" aria-label="Work order figures">
        <Kpi label="Order value" value={inrCompact(editable ? total : Number(w.taxable))} sub={`Plus GST at ${w.gst_rate}%`} />
        <Kpi label="Certified" value={inrCompact(w.certified)} sub={w.status === "draft" || w.status === "pending_approval" || w.status === "cancelled" ? "Measured once approved"
          : w.status === "closed" ? "Closed" : Number(w.left_value) ? `${inrCompact(w.left_value)} still to do` : "All work certified"} />
        <Kpi label="Billed" value={inrCompact(w.billed)} sub={`${w.bills.filter((b) => b.kind === "subcontract").length} bill${w.bills.filter((b) => b.kind === "subcontract").length === 1 ? "" : "s"}`} />
        <Kpi label="Retention" value={inrCompact(w.retention_held)} sub={w.retention_released ? "Released" : `${w.retention_pct}% held until handover`} />
      </section>

      {editable ? (
        <section className="panel" aria-labelledby="we-h">
          <div className="panel-head"><h2 id="we-h">The work</h2><span className="aside">Edit freely until it is sent for approval</span></div>
          <div className="panel-body">
            <div className="form-grid">
              <label className="field field-wide"><span className="field-label">Title</span><input value={draft.title} onChange={(e) => set({ title: e.target.value })} /></label>
              <label className="field field-wide"><span className="field-label">Scope</span>
                <textarea rows={3} value={draft.scope} onChange={(e) => set({ scope: e.target.value })} placeholder="What is included: whose material, labour, tools, safety equipment" /></label>
            </div>
            <div className="table-wrap">
              <table className="data order-lines">
                <thead><tr><th>Work</th><th>Unit</th><th className="r">Quantity</th><th className="r">Rate</th><th>SAC</th><th className="r">Amount</th><th /></tr></thead>
                <tbody>{draft.lines.map((l, i) => {
                  const put = (p: Partial<Draft["lines"][number]>) => set({ lines: draft.lines.map((x, j) => (j === i ? { ...x, ...p } : x)) });
                  return (
                    <tr key={i}>
                      <td><input className="full" aria-label={`Line ${i + 1}: work`} value={l.description} onChange={(e) => put({ description: e.target.value })} /></td>
                      <td><select aria-label={`Line ${i + 1}: unit`} value={l.unit} onChange={(e) => put({ unit: e.target.value })}>
                        {[...new Set([...w.units, l.unit])].map((u) => <option key={u} value={u}>{u}</option>)}</select></td>
                      <td className="r"><input className="num-in" inputMode="decimal" aria-label={`Line ${i + 1}: quantity`} value={l.qty} onChange={(e) => put({ qty: e.target.value })} /></td>
                      <td className="r"><input className="num-in" inputMode="decimal" aria-label={`Line ${i + 1}: rate`} value={l.rate} onChange={(e) => put({ rate: e.target.value })} /></td>
                      <td><input className="unit-in" aria-label={`Line ${i + 1}: SAC`} value={l.sac} onChange={(e) => put({ sac: e.target.value })} /></td>
                      <td className="r num">{inr((Number(l.qty) || 0) * (Number(l.rate) || 0))}</td>
                      <td>{draft.lines.length > 1 && <button type="button" className="link-btn" onClick={() => set({ lines: draft.lines.filter((_, j) => j !== i) })}>Remove</button>}</td>
                    </tr>
                  );
                })}</tbody>
              </table>
            </div>
            <div className="lines-foot">
              <button type="button" className="btn btn-small btn-ghost" onClick={() => set({ lines: [...draft.lines, { description: "", unit: "nos", qty: "", rate: "", sac: "" }] })}>Add a line</button>
              <span className="num">{inr(total)} before GST</span>
            </div>
            <div className="form-grid">
              <label className="field"><span className="field-label">GST</span>
                <select value={draft.gst_rate} onChange={(e) => set({ gst_rate: e.target.value })}>{["0", "5", "12", "18", "28"].map((g) => <option key={g} value={g}>{g}%</option>)}</select></label>
              <label className="field"><span className="field-label">Retention held until handover</span>
                <input inputMode="decimal" value={draft.retention_pct} onChange={(e) => set({ retention_pct: e.target.value })} />
                <span className="field-hint">Percent of each bill, at most 20%.</span></label>
              <label className="field"><span className="field-label">TDS</span>
                <select value={draft.tds_nature} onChange={(e) => set({ tds_nature: e.target.value })}>{w.tds_options.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}</select></label>
              <label className="field"><span className="field-label">Start</span><input type="date" value={draft.start_on} onChange={(e) => set({ start_on: e.target.value })} /></label>
              <label className="field"><span className="field-label">Finish</span><input type="date" value={draft.finish_on} onChange={(e) => set({ finish_on: e.target.value })} /></label>
              <label className="field field-wide"><span className="field-label">Terms printed on the work order</span>
                <textarea rows={2} value={draft.terms} onChange={(e) => set({ terms: e.target.value })} /></label>
            </div>
            <div className="form-actions"><button className="btn btn-ghost" onClick={() => cancel.mutate()}>Cancel this work order</button></div>
          </div>
        </section>
      ) : (
        <section className="panel" aria-labelledby="wl-h">
          <div className="panel-head"><h2 id="wl-h">The work</h2><span className="aside">{w.start_on && `From ${date(w.start_on)}`}{w.finish_on && ` to ${date(w.finish_on)}`}</span></div>
          <div className="panel-body">
            {w.scope && <p className="pre-wrap">{w.scope}</p>}
            <div className="table-wrap">
              <table className="data">
                <thead><tr><th>Work</th><th className="r">Ordered</th><th className="r">Rate</th><th className="r">Certified</th><th className="r">To certify</th><th className="r">Left</th><th className="r">Certified value</th></tr></thead>
                <tbody>{w.lines.map((l) => (
                  <tr key={l.id}><td>{l.description}{l.sac && <span className="sub">SAC {l.sac}</span>}</td><td className="r num nowrap">{l.qty} {l.unit}</td>
                    <td className="r num">{inr2(l.rate)}</td><td className="r num">{Number(l.done) ? l.done : "–"}</td><td className="r num">{Number(l.waiting) ? l.waiting : "–"}</td>
                    <td className="r num"><strong>{w.status === "closed" ? "–" : l.left}</strong></td><td className="r num">{inr(l.done_value)}</td></tr>
                ))}</tbody>
              </table>
            </div>
            <p className="fine">GST {w.gst_rate}% · retention {w.retention_pct}% · TDS {w.tds_options.find((t) => t.key === w.tds_nature)?.label ?? "none"}</p>
          </div>
        </section>
      )}

      {(w.status === "approved" || w.status === "closed") && (
        <section className="panel" aria-labelledby="wm-h">
          <div className="panel-head"><h2 id="wm-h">Measurements</h2><span className="aside">Recorded at site, certified by someone else</span></div>
          <div className="panel-body">
            {w.measurements.length === 0 ? <p className="empty">No work measured yet.</p> : (
              <ul className="inbox">{w.measurements.map((m) => (
                <li key={m.id}>
                  <div><strong>{m.number}</strong> · {date(m.measured_on)} · {inr(m.value)}
                    <div className="muted">{m.lines.map((l) => `${l.description}: ${l.qty} ${l.unit}`).join("; ")} · recorded by {m.recorded_by}
                      {m.certified_by && `, ${m.status === "rejected" ? "rejected" : "certified"} by ${m.certified_by}`}</div>
                    {m.note && <p className="inbox-reason">“{m.note}”</p>}{m.reject_note && <p className="bad-text">{m.reject_note}</p>}</div>
                  <div className="inbox-act"><span className={MPILL[m.status]}>{m.status_label}</span>
                    {m.can_certify && canSite && <><button className="btn btn-small btn-ghost" onClick={() => setModal({ certify: m, ok: false })}>Reject</button>
                      <button className="btn btn-small btn-primary" onClick={() => setModal({ certify: m, ok: true })}>Certify</button></>}</div>
                </li>
              ))}</ul>
            )}
          </div>
        </section>
      )}

      {(w.bills.length > 0 || (canFinance && certifiedOpen.length > 0)) && (
        <section className="panel" aria-labelledby="wb-h">
          <div className="panel-head"><h2 id="wb-h">Bills</h2>
            <div className="head-actions">
              {canFinance && certifiedOpen.length > 0 && <button className="btn btn-small btn-primary" onClick={() => setModal("bill")}>Book a bill</button>}
              {canFinance && Number(w.retention_held) > 0 && !w.retention_released && <button className="btn btn-small btn-ghost" onClick={() => setModal("retention")}>Release retention</button>}
            </div></div>
          <div className="panel-body table-wrap">
            {w.bills.length === 0 ? <p className="empty">{certifiedOpen.length} certified measurement{certifiedOpen.length === 1 ? "" : "s"} waiting to be billed.</p> : (
              <table className="data">
                <thead><tr><th>Bill</th><th className="r">Work</th><th className="r">GST</th><th className="r">TDS</th><th className="r">Retention</th><th className="r">Payable</th><th className="r">Unpaid</th></tr></thead>
                <tbody>{w.bills.map((b) => (
                  <tr key={b.id}><td><strong>{b.number}</strong><span className="sub">{b.kind === "retention" ? "Retention released" : `Invoice ${b.reference}`} · {date(b.date)}</span></td>
                    <td className="r num">{b.kind === "retention" ? "–" : inr(b.taxable)}</td><td className="r num">{b.kind === "retention" ? "–" : inr(b.gst)}</td>
                    <td className="r num">{Number(b.tds) ? `−${inr(b.tds)}` : "–"}</td><td className="r num">{Number(b.retention) ? `−${inr(b.retention)}` : "–"}</td>
                    <td className="r num">{inr(b.total)}</td><td className="r num">{Number(b.open) ? inr(b.open) : "Paid"}</td></tr>
                ))}</tbody>
              </table>
            )}
          </div>
        </section>
      )}

      <section className="panel" aria-labelledby="wa-h">
        <div className="panel-head"><h2 id="wa-h">Approval</h2>
          {w.status === "approved" && canEdit && <button className="btn btn-small btn-ghost" onClick={() => setModal("close")}>Close work order</button>}</div>
        <div className="panel-body">
          {w.steps.length === 0 ? <p className="muted">Approved like a purchase order: Purchase head, Finance head, CEO, each a different person.</p> : (
            <ul className="change-list">{w.steps.map((s, i) => (
              <li key={i}><strong>{s.duty}</strong>: {s.status === "approved" ? `approved by ${s.by}${s.as === "delegate" ? " (standing in)" : ""}` : s.status === "returned" ? `sent back by ${s.by}` : s.status === "pending" ? "waiting" : "not needed"}
                {s.at && `, ${date(s.at.slice(0, 10))}`}{s.note && <>: “{s.note}”</>}</li>))}</ul>
          )}
        </div>
      </section>

      {modal === "measure" && <MeasureDialog w={w} onClose={() => setModal(null)} onDone={done} />}
      {modal === "bill" && <BillDialog w={w} onClose={() => setModal(null)} onDone={done} />}
      {modal === "close" && <ReasonDialog w={w} title={`Close ${w.number}`} path="close" field="reason" label="Why it is closed" button="Close work order"
        intro={`What was certified stays. The rest (${inrCompact(w.left_value)}) goes back to the project's budget and no more work can be measured.`} onClose={() => setModal(null)} onDone={(n) => done(n, `${n.number} closed.`)} />}
      {modal === "retention" && <ReasonDialog w={w} title="Release retention" path="release-retention" field="note" label={w.project_stage === "handed_over" || w.status === "closed" ? "Note (optional)" : "Why it is released before handover"} button="Release"
        intro={`${inr(w.retention_held)} held on this work order becomes payable to ${w.vendor}.`} onClose={() => setModal(null)} onDone={(n) => done(n, "Retention released: it is now a payable.")} />}
      {modal && typeof modal === "object" && "decide" in modal && <DecideDialog w={w} approve={modal.decide} onClose={() => setModal(null)} onDone={done} />}
      {modal && typeof modal === "object" && "certify" in modal && <CertifyDialog m={modal.certify} ok={modal.ok} onClose={() => setModal(null)} onDone={done} />}
    </div>
  );
}

function Kpi({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return <div className="kpi"><div className="kpi-label">{label}</div><div className="kpi-value">{value}</div>{sub && <div className="kpi-sub">{sub}</div>}</div>;
}

function MeasureDialog({ w, onClose, onDone }: { w: WorkOrder; onClose: () => void; onDone: (w: WorkOrder, m: string) => void }) {
  const [qty, setQty] = useState<Record<string, string>>({});
  const [on, setOn] = useState(new Date().toISOString().slice(0, 10));
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const value = w.lines.reduce((t, l) => t + (Number(qty[l.id]) || 0) * Number(l.rate), 0);
  const m = useMutation({
    mutationFn: () => api<WorkOrder>(`/api/supply/work-orders/${w.id}/measurements`, { method: "POST", body: JSON.stringify({
      measured_on: on, note, lines: Object.entries(qty).filter(([, v]) => Number(v) > 0).map(([line_id, v]) => ({ line_id, qty: v })) }) }),
    onSuccess: (n) => onDone(n, `Recorded: ${inr(value)} of work. Someone else certifies it next.`), onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title="Record work done" onClose={onClose} wide>
      <div className="table-wrap">
        <table className="data order-lines">
          <thead><tr><th>Work</th><th className="r">Left</th><th className="r">Done this time</th><th className="r">Value</th></tr></thead>
          <tbody>{w.lines.map((l) => (
            <tr key={l.id}><td>{l.description}<span className="sub">{inr2(l.rate)} per {l.unit}</span></td><td className="r num nowrap">{l.left} {l.unit}</td>
              <td className="r"><input className="num-in" inputMode="decimal" aria-label={`Done: ${l.description}`} value={qty[l.id] ?? ""} disabled={Number(l.left) === 0}
                                       onChange={(e) => setQty({ ...qty, [l.id]: e.target.value })} /></td>
              <td className="r num">{Number(qty[l.id]) ? inr(Number(qty[l.id]) * Number(l.rate)) : "–"}</td></tr>
          ))}</tbody>
        </table>
      </div>
      <div className="form-grid">
        <label className="field"><span className="field-label">Measured on</span><input type="date" value={on} onChange={(e) => setOn(e.target.value)} /></label>
        <label className="field"><span className="field-label">Note</span><input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Which area or block" /></label>
      </div>
      {error && <div className="form-error" role="alert">{error}</div>}
      <div className="form-actions">
        <button className="btn btn-primary" disabled={value <= 0 || m.isPending} onClick={() => { setError(null); m.mutate(); }}>Record {value > 0 ? inr(value) : ""}</button>
        <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
      </div>
    </Dialog>
  );
}

function CertifyDialog({ m, ok, onClose, onDone }: { m: Measurement; ok: boolean; onClose: () => void; onDone: (w: WorkOrder, msg: string) => void }) {
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const x = useMutation({
    mutationFn: () => api<WorkOrder>(`/api/supply/measurements/${m.id}/decision`, { method: "POST", body: JSON.stringify({ approve: ok, note }) }),
    onSuccess: (n) => onDone(n, ok ? `${m.number} certified: Finance can bill it.` : `${m.number} rejected; it can be measured again.`), onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={`${ok ? "Certify" : "Reject"} ${m.number}`} onClose={onClose}>
      <p>{m.lines.map((l) => `${l.description}: ${l.qty} ${l.unit}`).join("; ")} · {inr(m.value)}, recorded by {m.recorded_by} for {date(m.measured_on)}.</p>
      <p className="muted">{ok ? "Certify only work you have checked at site. Finance bills certified work." : "The quantity is freed and can be measured again."}</p>
      {!ok && <label className="field"><span className="field-label">What is wrong</span><textarea rows={2} className="full" value={note} onChange={(e) => setNote(e.target.value)} /></label>}
      {error && <div className="form-error" role="alert">{error}</div>}
      <div className="form-actions">
        <button className="btn btn-primary" disabled={x.isPending || (!ok && note.trim().length < 5)} onClick={() => x.mutate()}>{ok ? "Certify" : "Reject"}</button>
        <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
      </div>
    </Dialog>
  );
}

function BillDialog({ w, onClose, onDone }: { w: WorkOrder; onClose: () => void; onDone: (w: WorkOrder, m: string) => void }) {
  const open = w.measurements.filter((m) => m.status === "certified");
  const [picked, setPicked] = useState<string[]>(open.map((m) => m.id));
  const [reference, setReference] = useState("");
  const [on, setOn] = useState(new Date().toISOString().slice(0, 10));
  const [stated, setStated] = useState("");
  const [error, setError] = useState<string | null>(null);
  const taxable = open.filter((m) => picked.includes(m.id)).reduce((t, m) => t + Number(m.value), 0);
  const gst = Math.round(taxable * Number(w.gst_rate)) / 100;
  const tdsRate = Number(w.tds_options.find((t) => t.key === w.tds_nature)?.rate ?? 0);
  const tds = Math.round(taxable * tdsRate) / 100;
  const ret = Math.round(taxable * Number(w.retention_pct)) / 100;
  const m = useMutation({
    mutationFn: () => api<WorkOrder>(`/api/supply/work-orders/${w.id}/bills`, { method: "POST", body: JSON.stringify({ measurement_ids: picked, reference, bill_date: on, taxable: stated || null }) }),
    onSuccess: (n) => onDone(n, `Bill booked: ${inr(n.bills[n.bills.length - 1].total)} payable, ${inr(ret)} retention held.`), onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={`Book ${w.vendor}'s bill`} onClose={onClose}>
      <fieldset className="choice-list"><legend className="field-label">Certified work on the bill</legend>
        {open.map((x) => <label key={x.id}><input type="checkbox" checked={picked.includes(x.id)} onChange={() => setPicked(picked.includes(x.id) ? picked.filter((p) => p !== x.id) : [...picked, x.id])} /> {x.number}, {date(x.measured_on)}: {inr(x.value)}</label>)}
      </fieldset>
      <div className="form-grid">
        <label className="field"><span className="field-label">Their invoice number</span><input value={reference} onChange={(e) => setReference(e.target.value)} /></label>
        <label className="field"><span className="field-label">Bill date</span><input type="date" value={on} onChange={(e) => setOn(e.target.value)} /></label>
        <label className="field"><span className="field-label">Amount on their bill before GST</span><input inputMode="decimal" value={stated} onChange={(e) => setStated(e.target.value)} placeholder={String(taxable)} />
          <span className="field-hint">Checked against the certified work.</span></label>
      </div>
      <table className="data compact"><tbody>
        <tr><td>Certified work</td><td className="r num">{inr(taxable)}</td></tr>
        <tr><td>GST {w.gst_rate}%</td><td className="r num">{inr(gst)}</td></tr>
        <tr><td>TDS {tdsRate}%</td><td className="r num">−{inr(tds)}</td></tr>
        <tr><td>Retention {w.retention_pct}%</td><td className="r num">−{inr(ret)}</td></tr>
        <tr><td><strong>Payable now</strong></td><td className="r num"><strong>{inr(taxable + gst - tds - ret)}</strong></td></tr>
      </tbody></table>
      {error && <div className="form-error" role="alert">{error}</div>}
      <div className="form-actions">
        <button className="btn btn-primary" disabled={!picked.length || !reference.trim() || m.isPending} onClick={() => { setError(null); m.mutate(); }}>Book bill</button>
        <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
      </div>
    </Dialog>
  );
}

function ReasonDialog({ w, title, path, field, label, button, intro, onClose, onDone }: {
  w: WorkOrder; title: string; path: string; field: string; label: string; button: string; intro: string; onClose: () => void; onDone: (w: WorkOrder) => void;
}) {
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<WorkOrder>(`/api/supply/work-orders/${w.id}/${path}`, { method: "POST", body: JSON.stringify({ [field]: text }) }),
    onSuccess: onDone, onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={title} onClose={onClose}>
      <p className="muted">{intro}</p>
      <label className="field"><span className="field-label">{label}</span><textarea rows={2} className="full" value={text} onChange={(e) => setText(e.target.value)} /></label>
      {error && <div className="form-error" role="alert">{error}</div>}
      <div className="form-actions">
        <button className="btn btn-primary" disabled={m.isPending} onClick={() => { setError(null); m.mutate(); }}>{button}</button>
        <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
      </div>
    </Dialog>
  );
}

function DecideDialog({ w, approve, onClose, onDone }: { w: WorkOrder; approve: boolean; onClose: () => void; onDone: (w: WorkOrder, m: string) => void }) {
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<WorkOrder>(`/api/supply/work-orders/${w.id}/decision`, { method: "POST", body: JSON.stringify({ approve, note }) }),
    onSuccess: (n) => onDone(n, approve ? (n.status === "approved" ? `${n.number} approved: its value is committed against ${n.project}.` : `Approved. Next: ${n.waiting_for}.`) : `${n.number} sent back.`),
    onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={approve ? `Approve ${w.number}` : `Send ${w.number} back`} onClose={onClose}>
      <p className="muted">{inr(w.taxable)} before GST with {w.vendor}, retention {w.retention_pct}%.</p>
      <label className="field"><span className="field-label">{approve ? "Note (optional)" : "What should change"}</span>
        <textarea rows={2} className="full" value={note} onChange={(e) => setNote(e.target.value)} /></label>
      {error && <div className="form-error" role="alert">{error}</div>}
      <div className="form-actions">
        <button className="btn btn-primary" disabled={m.isPending || (!approve && note.trim().length < 5)} onClick={() => m.mutate()}>{approve ? "Approve" : "Send back"}</button>
        <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
      </div>
    </Dialog>
  );
}

// ---- the subcontractor's copy ---------------------------------------------------------------------------------

export function WorkOrderPrint() {
  const { id = "" } = useParams();
  const signedIn = !!session.user();
  const q = useQuery({ queryKey: ["supply", "work-order", id], queryFn: () => api<WorkOrder>(`/api/supply/work-orders/${id}`), enabled: signedIn });
  const brand = useLetterhead();
  useEffect(() => { if (q.data) document.title = `${q.data.number} ${q.data.vendor} work order`; }, [q.data]);
  if (!signedIn) return <Navigate to="/login" replace />;
  if (q.isLoading || brand.isLoading) return <p className="proposal-loading">Preparing the work order…</p>;
  if (!brand.data) return <p className="proposal-loading">The company letterhead could not be loaded. Reload the page.</p>;
  if (q.error || !q.data) return <p className="proposal-loading">{(q.error as Error)?.message ?? "Work order not found."}</p>;
  const w = q.data;
  const approvedBy = w.steps.filter((s) => s.status === "approved").map((s) => `${s.duty} ${s.by ?? ""}`.trim());
  return (
    <DocumentPage brand={brand.data} back={`/app/procurement/work-orders/${w.id}`} backLabel="Back to the work order"
                  hint="The subcontractor's copy. To send it, choose Print, then Save as PDF as the printer.">
      <DocHeader brand={brand.data} refs={[["Work order", w.number], ["Project", w.project], ...(w.start_on ? [["Start", date(w.start_on)] as [string, string]] : []),
        ...(w.finish_on ? [["Finish by", date(w.finish_on)] as [string, string]] : [])]} />
      <section className="pp-parties">
        <div><div className="pp-small">To</div><div className="pp-customer">{w.vendor}</div>{w.vendor_gstin && <div className="pp-small">GSTIN {w.vendor_gstin}</div>}</div>
        <div><div className="pp-small">Site</div><div className="pp-customer pp-customer-s">{w.project_name}, {w.customer}</div></div>
      </section>
      <section className="pp-title"><div className="pp-doc">Work order {w.number}</div><div className="pp-sub">{w.title}</div></section>
      {w.scope && <p className="pp-small pre-wrap">{w.scope}</p>}
      <table className="pp-table">
        <thead><tr><th>#</th><th>Work</th><th>SAC</th><th className="r">Quantity</th><th className="r">Rate</th><th className="r">Amount</th></tr></thead>
        <tbody>{w.lines.map((l, i) => <tr key={l.id}><td>{i + 1}</td><td>{l.description}</td><td>{l.sac}</td><td className="r">{l.qty} {l.unit}</td><td className="r">{inr2(l.rate)}</td><td className="r">{inr2(l.amount)}</td></tr>)}</tbody>
        <tfoot>
          <tr><td colSpan={5}>Total before GST</td><td className="r">{inr2(w.taxable)}</td></tr>
          <tr><td colSpan={5}>GST {w.gst_rate}%</td><td className="r">{inr2(w.gst)}</td></tr>
          <tr className="pp-grand"><td colSpan={5}>Work order value</td><td className="r">{inr2(Number(w.taxable) + Number(w.gst))}</td></tr>
        </tfoot>
      </table>
      <p className="pp-small" style={{ marginTop: 10 }}><strong>Billing.</strong> Running bills against work measured at site and certified by our engineer, at the rates above.
        {Number(w.retention_pct) > 0 && <> {w.retention_pct}% of each bill is held as retention and released after handover.</>} TDS is deducted as the law requires.</p>
      {w.terms && <p className="pp-small"><strong>Terms.</strong> {w.terms}</p>}
      {approvedBy.length > 0 && <p className="pp-small">Approved by {approvedBy.join(", ")}.</p>}
      <DocFooter brand={brand.data} counterparty={w.vendor} />
    </DocumentPage>
  );
}
