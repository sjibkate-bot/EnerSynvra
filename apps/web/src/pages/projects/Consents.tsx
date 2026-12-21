import { FormEvent, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Dialog } from "../../components/Dialog";
import { useCan } from "../../lib/access";
import { ApiError, api } from "../../lib/api";
import { date } from "../../lib/format";

export type Consent = {
  id: string; project: string; project_name?: string; consent_type: string; type_label: string; authority: string; reference: string;
  status: string; status_label: string; applied_on: string | null; granted_on: string | null; valid_till: string | null; renew_days: number;
  conditions: string; note: string; state: "expired" | "renew" | "ok" | "waiting" | "to_apply" | "closed"; says: string; days_left: number | null;
  updated_by: string; updated_at: string;
};
type ProjectConsents = { project: string; kind: string; items: Consent[]; types: Record<string, string>; statuses: Record<string, string> };

const PILL: Record<Consent["state"], string> = {
  expired: "pill-critical", renew: "pill-warning", to_apply: "pill-warning", waiting: "", ok: "pill-good", closed: "pill-muted",
};

/** Pollution Control Board consents and other permissions, with the renewal dates that must not be missed. */
export function ConsentsPanel({ code, kind }: { code: string; kind?: string }) {
  const q = useQuery({ queryKey: ["consents", code], queryFn: () => api<ProjectConsents>(`/api/execution/projects/${code}/consents`) });
  const canEdit = useCan("projects", "edit");
  const [editing, setEditing] = useState<Consent | "new" | null>(null);
  if (!q.data) return null;
  const d = q.data;
  if ((kind ?? d.kind) !== "water" && d.items.length === 0) return null;
  return (
    <section className="panel" aria-labelledby="cons-h">
      <div className="panel-head">
        <h2 id="cons-h">Consents and permissions</h2>
        {canEdit && <button className="btn btn-ghost btn-small" onClick={() => setEditing("new")}>Add a consent</button>}
      </div>
      <div className="panel-body">
        {d.items.length === 0 ? <p className="empty">No consents tracked yet. A treatment plant usually needs Consent to Establish before building and
          Consent to Operate before it runs; add them here so the renewal is not missed.</p> : (
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>Consent</th><th>Authority and number</th><th>Granted</th><th>Valid till</th><th>Where it stands</th>{canEdit && <th />}</tr></thead>
              <tbody>{d.items.map((c) => (
                <tr key={c.id}>
                  <td><strong>{c.type_label}</strong>{c.note && <span className="sub">{c.note}</span>}</td>
                  <td>{c.authority || <span className="muted">–</span>}{c.reference && <span className="sub">{c.reference}</span>}</td>
                  <td className="nowrap">{c.granted_on ? date(c.granted_on) : c.applied_on ? <span className="muted">Applied {date(c.applied_on)}</span> : "–"}</td>
                  <td className="nowrap">{c.valid_till ? date(c.valid_till) : "–"}</td>
                  <td><span className={`pill ${PILL[c.state]}`}>{c.status_label}</span><span className="sub">{c.says}</span></td>
                  {canEdit && <td><button type="button" className="link-btn" onClick={() => setEditing(c)}>Update</button></td>}
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
        <p className="fine">Keep the signed consent in Documents as a statutory approval. The renewal is flagged the number of days before expiry you set for each.</p>
      </div>
      {editing && <ConsentDialog code={code} types={d.types} statuses={d.statuses} consent={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </section>
  );
}

function ConsentDialog({ code, types, statuses, consent, onClose }: {
  code: string; types: Record<string, string>; statuses: Record<string, string>; consent: Consent | null; onClose: () => void;
}) {
  const qc = useQueryClient();
  const [f, setF] = useState({
    consent_type: consent?.consent_type ?? "cte", status: consent?.status ?? "to_apply", authority: consent?.authority ?? "",
    reference: consent?.reference ?? "", applied_on: consent?.applied_on ?? "", granted_on: consent?.granted_on ?? "",
    valid_till: consent?.valid_till ?? "", renew_days: String(consent?.renew_days ?? 90), conditions: consent?.conditions ?? "", note: consent?.note ?? "",
  });
  const [error, setError] = useState<string | null>(null);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const m = useMutation({
    mutationFn: () => api(consent ? `/api/execution/projects/${code}/consents/${consent.id}` : `/api/execution/projects/${code}/consents`, {
      method: consent ? "PUT" : "POST",
      body: JSON.stringify({ ...f, applied_on: f.applied_on || null, granted_on: f.granted_on || null, valid_till: f.valid_till || null,
                             renew_days: f.renew_days === "" ? null : Number(f.renew_days) }) }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["consents"] }); onClose(); },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The consent could not be saved."),
  });
  const submit = (e: FormEvent) => { e.preventDefault(); setError(null); m.mutate(); };
  const applied = f.status !== "to_apply";
  const granted = f.status === "granted";
  return (
    <Dialog title={consent ? `Update: ${consent.type_label}` : "Add a consent"} onClose={onClose}>
      <form onSubmit={submit}>
        <div className="form-grid">
          <label className="field"><span className="field-label">Consent</span>
            <select value={f.consent_type} onChange={set("consent_type")}>{Object.entries(types).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label className="field"><span className="field-label">Where it stands</span>
            <select value={f.status} onChange={set("status")}>{Object.entries(statuses).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label className="field"><span className="field-label">Authority</span><input value={f.authority} onChange={set("authority")} placeholder="State Pollution Control Board" /></label>
          <label className="field"><span className="field-label">Consent or application number</span><input value={f.reference} onChange={set("reference")} required={granted} /></label>
          {applied && <label className="field"><span className="field-label">Applied on</span><input type="date" value={f.applied_on} onChange={set("applied_on")} required /></label>}
          {granted && <label className="field"><span className="field-label">Granted on</span><input type="date" value={f.granted_on} onChange={set("granted_on")} required /></label>}
          {granted && <label className="field"><span className="field-label">Valid till</span><input type="date" value={f.valid_till} onChange={set("valid_till")} /></label>}
          {granted && <label className="field"><span className="field-label">Start the renewal (days before)</span><input inputMode="numeric" value={f.renew_days} onChange={set("renew_days")} /></label>}
          <label className="field field-wide"><span className="field-label">Conditions</span><textarea rows={2} value={f.conditions} onChange={set("conditions")} placeholder="For example: online monitoring, quarterly lab reports" /></label>
          <label className="field field-wide"><span className="field-label">Note</span><input value={f.note} onChange={set("note")} /></label>
        </div>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" disabled={m.isPending}>{consent ? "Save" : "Add consent"}</button>
          <button type="button" className="btn btn-ghost" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

/** Consents across projects that need doing: expired, in the renewal window, or not applied for. */
export function ConsentsDue() {
  const q = useQuery({ queryKey: ["consents", "all"], queryFn: () => api<{ items: Consent[]; due: number }>("/api/execution/consents") });
  if (!q.data) return null;
  const items = q.data.items.filter((c) => c.state === "expired" || c.state === "renew" || c.state === "to_apply");
  if (items.length === 0) return null;
  return (
    <section className="panel" aria-labelledby="cons-due-h">
      <div className="panel-head"><h2 id="cons-due-h">Consents that need action</h2>
        <span className="aside">{q.data.due ? `${q.data.due} to renew` : "None expiring"}</span></div>
      <div className="panel-body table-wrap">
        <table className="data">
          <thead><tr><th>Project</th><th>Consent</th><th>Valid till</th><th>Where it stands</th></tr></thead>
          <tbody>{items.map((c) => (
            <tr key={c.id}>
              <td><Link to={`/app/projects/${c.project}`}><strong>{c.project}</strong></Link><span className="sub">{c.project_name}</span></td>
              <td>{c.type_label}{c.reference && <span className="sub">{c.reference}</span>}</td>
              <td className="nowrap">{c.valid_till ? date(c.valid_till) : "–"}</td>
              <td><span className={`pill ${PILL[c.state]}`}>{c.status_label}</span><span className="sub">{c.says}</span></td>
            </tr>
          ))}</tbody>
        </table>
      </div>
    </section>
  );
}
