import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, api } from "../../lib/api";
import { Dialog } from "../../components/Dialog";
import { BomTemplateSummary, Design, DesignSummary, Kind, Survey, capacityText, designPill, surveyPill } from "../../lib/engineering";
import { date, inrCompact, kwp } from "../../lib/format";
import { ScheduleDialog } from "./EngineeringPages";

/** Survey and design status on the opportunity page, with the next step. */
export function OpportunityEngineering({ opportunityId, open }: { opportunityId: string; open: boolean }) {
  const q = useQuery({
    queryKey: ["eng", "opp", opportunityId],
    queryFn: () => api<{ surveys: Survey[]; designs: DesignSummary[]; can_edit: boolean; kind: Kind; templates: BomTemplateSummary[] }>(`/api/engineering/opportunities/${opportunityId}`),
  });
  const [scheduling, setScheduling] = useState(false);
  const [starting, setStarting] = useState(false);
  const navigate = useNavigate();
  if (!q.data) return null;
  const { surveys, designs, can_edit, kind, templates } = q.data;
  const none = surveys.length === 0 && designs.length === 0;
  if (kind !== "solar") {
    return (
      <section className="panel" aria-labelledby={`eng-${opportunityId}`}>
        <div className="panel-head">
          <h2 id={`eng-${opportunityId}`}>Design</h2>
          {can_edit && open && designs.length === 0 && <button className="btn btn-small btn-primary" onClick={() => setStarting(true)}>Start the design</button>}
        </div>
        <div className="panel-body">
          {designs.length === 0 ? <p className="muted">No design yet. {can_edit && open ? `Start from a ${kind === "water" ? "treatment" : "panel"} template: it sizes the plant and lists the equipment, and you adjust from there.` : ""}</p> : (
            <ul className="eng-panel-list">
              {designs.map((d) => (
                <li key={d.id}>
                  <Link to={`/app/engineering/designs/${d.id}`}>Design {d.number}, revision {d.revision}</Link>
                  <span className={`pill ${designPill(d.status)}`}>{d.status_label}</span>
                  <span className="meta">{capacityText(d)}{d.process_label ? ` ${d.process_label}` : ""} · {d.template}{d.bom_total != null && <> · materials and installation {inrCompact(d.bom_total)}</>}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
        {starting && <StartTemplateDesign opportunityId={opportunityId} kind={kind} templates={templates} onClose={() => setStarting(false)}
                                          onDone={(d) => navigate(`/app/engineering/designs/${d.id}`)} />}
      </section>
    );
  }

  return (
    <section className="panel" aria-labelledby={`eng-${opportunityId}`}>
      <div className="panel-head">
        <h2 id={`eng-${opportunityId}`}>Survey and design</h2>
        {can_edit && open && surveys.length === 0 && <button className="btn btn-small btn-primary" onClick={() => setScheduling(true)}>Schedule survey</button>}
      </div>
      <div className="panel-body">
        {none ? (
          <p className="muted">No site survey yet. {can_edit && open ? "Schedule one to check the roof and electrical connection before designing." : ""}</p>
        ) : (
          <ul className="eng-panel-list">
            {surveys.map((s) => (
              <li key={s.id}>
                <Link to={`/app/engineering/surveys/${s.id}`}>Site survey {s.number}</Link>
                <span className={`pill ${surveyPill(s.status)}`}>{s.status_label}</span>
                <span className="meta">{s.surveyor}, {date(s.scheduled_on)}{s.photos ? ` · ${s.photos} photo${s.photos === 1 ? "" : "s"}` : ""}</span>
              </li>
            ))}
            {designs.map((d) => (
              <li key={d.id}>
                <Link to={`/app/engineering/designs/${d.id}`}>Design {d.number}, revision {d.revision}</Link>
                <span className={`pill ${designPill(d.status)}`}>{d.status_label}</span>
                <span className="meta">
                  {kwp(d.dc_kwp)} DC, {Number(d.ac_kw).toLocaleString("en-IN")} kW AC · {Number(d.annual_kwh).toLocaleString("en-IN")} kWh a year{d.bom_total != null && <> · materials and installation {inrCompact(d.bom_total)}</>}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
      {scheduling && <ScheduleDialog opportunityId={opportunityId} onClose={() => setScheduling(false)} onDone={(s) => navigate(`/app/engineering/surveys/${s.id}`)} />}
    </section>
  );
}

function StartTemplateDesign({ opportunityId, kind, templates, onClose, onDone }: {
  opportunityId: string; kind: Kind; templates: BomTemplateSummary[]; onClose: () => void; onDone: (d: Design) => void;
}) {
  const qc = useQueryClient();
  const [tid, setTid] = useState(templates[0]?.id ?? "");
  const [capacity, setCapacity] = useState("");
  const [error, setError] = useState<string | null>(null);
  const t = templates.find((x) => x.id === tid);
  const m = useMutation({
    mutationFn: () => api<Design>("/api/engineering/designs/from-template", { method: "POST",
      body: JSON.stringify({ opportunity_id: opportunityId, template_id: tid, capacity: capacity || null }) }),
    onSuccess: (d) => { qc.invalidateQueries({ queryKey: ["eng"] }); onDone(d); },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The design could not be started."),
  });
  return (
    <Dialog title="Start the design" onClose={onClose}>
      {templates.length === 0 ? <p className="muted">No {kind === "water" ? "water treatment" : "control panel"} templates yet. An admin adds them under
        Survey and engineering, Templates.</p> : <>
        <label className="field"><span className="field-label">Template</span>
          <select value={tid} onChange={(e) => setTid(e.target.value)}>
            {templates.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </select>
          {t && <span className="field-hint">{t.description}{t.min_capacity && t.max_capacity ? ` For ${Number(t.min_capacity)} to ${Number(t.max_capacity)} ${kind === "water" ? "KLD" : "sets"}.` : ""}</span>}
        </label>
        <label className="field"><span className="field-label">{kind === "water" ? "Capacity (KLD)" : "Number of panels"}</span>
          <input inputMode="decimal" value={capacity} onChange={(e) => setCapacity(e.target.value)} placeholder={kind === "water" ? "Leave blank for the opportunity's" : ""} /></label>
        <p className="muted">{kind === "water" ? "The design starts with typical water quality for the process; enter the customer's analysis next." : ""}</p>
      </>}
      {error && <div className="form-error" role="alert">{error}</div>}
      <div className="form-actions">
        <button className="btn btn-primary" disabled={!tid || m.isPending || (kind !== "water" && !capacity)} onClick={() => { setError(null); m.mutate(); }}>Start design</button>
        <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
      </div>
    </Dialog>
  );
}
