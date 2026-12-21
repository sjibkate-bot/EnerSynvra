import { FormEvent, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckIcon } from "../../components/Brand";
import { Dialog } from "../../components/Dialog";
import { RecordActivity } from "../../components/RecordActivity";
import { RecordFiles } from "../../components/RecordFiles";
import { ApiError, api } from "../../lib/api";
import { useCan } from "../../lib/access";
import { HistoryEntry, Lead, Opp, oppCapacity, useMeta } from "../../lib/crm";
import { ActivityEntry } from "../../lib/records";
import { date, inr, inrCompact } from "../../lib/format";
import { LoadError, Loading } from "../Dashboard";
import { Fact } from "./LeadDetail";
import { OpportunityEngineering } from "../engineering/OpportunityEngineering";
import { OpportunityQuote } from "../commercial/CommercialPages";

type OppDetail = Opp & { lead: Lead | null };
type Edit = { title: string; capacity_kwp: string; capacity_kld: string; value_inr: string; expected_close: string; owner: string };

export default function OpportunityDetail() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const meta = useMeta();
  const q = useQuery({ queryKey: ["opp", id], queryFn: () => api<OppDetail>(`/api/crm/opportunities/${id}`) });
  const hist = useQuery({ queryKey: ["history", id], queryFn: () => api<HistoryEntry[]>(`/api/crm/opportunities/${id}/history`) });
  const [editing, setEditing] = useState<Edit | null>(null);
  const [closing, setClosing] = useState<"won" | "lost" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const canEdit = useCan("acquisition", "edit");
  const canSeeEngineering = useCan("engineering", "view");
  const canSeeCommercial = useCan("commercial", "view");

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["opp", id] });
    qc.invalidateQueries({ queryKey: ["opps"] });
    qc.invalidateQueries({ queryKey: ["history", id] });
    qc.invalidateQueries({ queryKey: ["activity", "opportunity", id] });
    qc.invalidateQueries({ queryKey: ["dashboard"] });
  };

  const save = useMutation({
    mutationFn: (e: Edit) => api<OppDetail>(`/api/crm/opportunities/${id}`, {
      method: "PUT",
      body: JSON.stringify({ ...e, expected_close: e.expected_close || null, capacity_kld: e.capacity_kld || null, capacity_kwp: e.capacity_kwp || "0" }),
    }),
    onSuccess: () => { refresh(); setEditing(null); setNotice("Changes saved."); },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The changes could not be saved. Try again."),
  });

  const move = useMutation({
    mutationFn: (b: { to_stage: string; lost_reason?: string; note?: string }) =>
      api<Opp>(`/api/crm/opportunities/${id}/stage`, { method: "POST", body: JSON.stringify(b) }),
    onSuccess: (o) => { refresh(); setNotice(`Moved to ${o.stage_label}.`); },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The stage could not be changed. Try again."),
  });

  // Stage changes appear in the activity list alongside comments and edits.
  const stageEntries = useMemo<ActivityEntry[]>(() => (hist.data ?? []).map((h, i) => ({
    id: `stage-${i}`, kind: "stage", body: h.from_label ? `${h.from_label} → ${h.to_label}${h.note ? `. ${h.note}` : ""}` : `${h.to_label}${h.note ? `. ${h.note}` : ""}`,
    author: h.changed_by, author_name: h.changed_by, created_at: h.changed_at, from_lead: false,
  })), [hist.data]);

  if (q.isLoading || meta.isLoading) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? "Opportunity not found."} />;
  const o = q.data;
  const open = !["won", "lost"].includes(o.stage);

  function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (editing) save.mutate(editing);
  }
  const set = (k: keyof Edit) => (e: { target: { value: string } }) => setEditing((p) => (p ? { ...p, [k]: e.target.value } : p));

  return (
    <div className="page">
      <nav className="crumbs" aria-label="Breadcrumb"><Link to="/app/crm">Sales pipeline</Link> / {o.customer}</nav>
      <div className="page-head">
        <div>
          <h1>{o.customer} <span className={`pill ${o.stage === "won" ? "pill-good" : o.stage === "lost" ? "pill-critical" : "pill-info"}`}>{o.stage_label}</span></h1>
          <p>{o.title} · {o.city} · {o.segment}</p>
        </div>
        {canEdit && open && (
          <div className="head-actions">
            {!editing && (
              <button className="btn btn-ghost" onClick={() => {
                setNotice(null);
                setEditing({ title: o.title, capacity_kwp: String(Number(o.capacity_kwp)), capacity_kld: o.capacity_kld ? String(Number(o.capacity_kld)) : "",
                             value_inr: String(Number(o.value)),
                             expected_close: o.expected_close ?? "", owner: o.owner });
              }}>Edit details</button>
            )}
            <label className="inline-field">
              <span className="sr-only">Move to stage</span>
              <select value="" onChange={(e) => {
                const to = e.target.value;
                if (to === "won" || to === "lost") setClosing(to);
                else if (to) move.mutate({ to_stage: to });
              }}>
                <option value="">Move to…</option>
                {meta.data!.stages.filter((s) => s.key !== o.stage).map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
              </select>
            </label>
          </div>
        )}
      </div>

      {notice && <div className="notice" role="status"><CheckIcon />{notice}<button className="link-btn" onClick={() => setNotice(null)}>Dismiss</button></div>}
      {error && !editing && <div className="form-error" role="alert" style={{ marginBottom: 16 }}>{error}</div>}

      <div className="record">
        <div className="record-main">
          <section className="panel" aria-labelledby="opp-details">
            <div className="panel-head"><h2 id="opp-details">Opportunity</h2></div>
            <div className="panel-body">
              {editing ? (
                <form onSubmit={submit} noValidate>
                  <div className="form-grid">
                    <label className="field field-wide"><span className="field-label">Title</span><input value={editing.title} onChange={set("title")} required /></label>
                    {o.kind === "solar" && <label className="field"><span className="field-label">Capacity (kWp)</span><input inputMode="decimal" value={editing.capacity_kwp} onChange={set("capacity_kwp")} required /></label>}
                    {o.kind === "water" && <label className="field"><span className="field-label">Capacity (KLD)</span><input inputMode="decimal" value={editing.capacity_kld} onChange={set("capacity_kld")} required /></label>}
                    <label className="field"><span className="field-label">Deal value (₹)</span><input inputMode="numeric" value={editing.value_inr} onChange={set("value_inr")} required /></label>
                    <label className="field"><span className="field-label">Expected close</span><input type="date" value={editing.expected_close} onChange={set("expected_close")} /></label>
                    <label className="field"><span className="field-label">Owner</span>
                      <select value={editing.owner} onChange={set("owner")}>{meta.data!.owners.map((n) => <option key={n}>{n}</option>)}</select>
                    </label>
                  </div>
                  {error && <div className="form-error" role="alert">{error}</div>}
                  <div className="form-actions">
                    <button className="btn btn-primary" type="submit" disabled={save.isPending}>{save.isPending ? "Saving…" : "Save changes"}</button>
                    <button className="btn btn-ghost" type="button" onClick={() => { setEditing(null); setError(null); }}>Cancel</button>
                  </div>
                </form>
              ) : (
                <dl className="facts facts-3">
                  <Fact k="Value" v={inrCompact(o.value)} />
                  <Fact k={o.kind === "solar" ? "Capacity" : o.kind_label} v={oppCapacity(o)} />
                  <Fact k="Weighted" v={`${inrCompact(o.weighted_value)} (${o.probability}%)`} />
                  <Fact k="Owner" v={o.owner} />
                  <Fact k="Expected close" v={o.expected_close && date(o.expected_close)} />
                  <Fact k="In this stage" v={o.days_in_stage === 0 ? "Since today" : `${o.days_in_stage} days`} />
                  {o.lost_reason && <Fact k="Lost reason" v={o.lost_reason} />}
                </dl>
              )}
            </div>
          </section>

          {o.lead && (
            <section className="panel" aria-labelledby="opp-lead">
              <div className="panel-head">
                <h2 id="opp-lead">Customer requirement</h2>
                <Link className="aside" to={`/app/crm/leads/${o.lead.id}`}>Open the original lead</Link>
              </div>
              <div className="panel-body">
                <dl className="facts facts-3">
                  <Fact k="Contact" v={`${o.lead.contact_name}${o.lead.designation ? `, ${o.lead.designation}` : ""}`} />
                  <Fact k="Phone" v={o.lead.phone} />
                  <Fact k="Email" v={o.lead.email} />
                  <Fact k="Monthly bill" v={o.lead.monthly_bill_inr && inr(o.lead.monthly_bill_inr)} />
                  <Fact k="Sanctioned load" v={o.lead.sanctioned_load_kva && `${Number(o.lead.sanctioned_load_kva).toLocaleString("en-IN")} kVA`} />
                  <Fact k="Roof area" v={o.lead.roof_area_sqm && `${Number(o.lead.roof_area_sqm).toLocaleString("en-IN")} m²`} />
                </dl>
                {o.lead.notes && <p className="record-notes">{o.lead.notes}</p>}
              </div>
            </section>
          )}

          {canSeeEngineering && <OpportunityEngineering opportunityId={o.id} open={open} />}
          {canSeeCommercial && <OpportunityQuote opportunityId={o.id} open={open} />}

          <RecordFiles entity="opportunity" id={o.id} canEdit={canEdit} />
        </div>
        <aside className="record-side">
          <RecordActivity entity="opportunity" id={o.id} extra={stageEntries} />
        </aside>
      </div>

      {closing && (
        <CloseDialog kind={closing} opp={o} reasons={meta.data!.lost_reasons} onCancel={() => setClosing(null)}
                     onConfirm={(x) => { setClosing(null); move.mutate({ to_stage: closing, ...x }); }} />
      )}
    </div>
  );
}

function CloseDialog({ kind, opp, reasons, onCancel, onConfirm }: {
  kind: "won" | "lost"; opp: Opp; reasons: string[]; onCancel: () => void; onConfirm: (x: { lost_reason?: string; note?: string }) => void;
}) {
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const lost = kind === "lost";
  return (
    <Dialog title={lost ? `Mark ${opp.customer} as lost` : `Mark ${opp.customer} as won`} onClose={onCancel}>
      <form onSubmit={(e) => { e.preventDefault(); onConfirm(lost ? { lost_reason: reason, note } : { note }); }}>
        <p className="muted">{opp.title}, {inrCompact(opp.value)}. Closed opportunities cannot be moved again.</p>
        {lost && (
          <label className="field"><span className="field-label">Reason</span>
            <select value={reason} onChange={(e) => setReason(e.target.value)} required>
              <option value="">Choose…</option>
              {reasons.map((r) => <option key={r}>{r}</option>)}
            </select>
          </label>
        )}
        <label className="field"><span className="field-label">Note</span>
          <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} />
        </label>
        <div className="form-actions">
          <button className={`btn ${lost ? "btn-danger" : "btn-primary"}`} type="submit" disabled={lost && !reason}>{lost ? "Mark as lost" : "Mark as won"}</button>
          <button className="btn btn-ghost" type="button" onClick={onCancel}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}
