import { FilterSelect, ListTools, NoMatches, matches, useListQuery } from "../../components/ListTools";
import { FormEvent, useMemo, useState } from "react";
import { Link, NavLink, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Dialog } from "../../components/Dialog";
import { ApiError, api } from "../../lib/api";
import { useCan } from "../../lib/access";
import { CATEGORY_LABEL, DesignSummary, Survey, SurveyStatus, capacityText, designPill, surveyPill, useEngMeta, useItems } from "../../lib/engineering";
import { date, inr, inrCompact, kwp, stageLabel, todayIso } from "../../lib/format";
import { LoadError, Loading } from "../Dashboard";

/** Header and tabs shared by the Survey & engineering screens. */
export function EngHeader({ title, summary, onSchedule }: { title: string; summary?: string; onSchedule?: () => void }) {
  const canEdit = useCan("engineering", "edit");
  return (
    <>
      <div className="page-head">
        <div>
          <h1>{title}</h1>
          {summary && <p>{summary}</p>}
        </div>
        {canEdit && onSchedule && <button className="btn btn-primary" onClick={onSchedule}>Schedule survey</button>}
      </div>
      <nav className="tabs" aria-label="Survey and engineering">
        <NavLink to="/app/engineering" end>Site surveys</NavLink>
        <NavLink to="/app/engineering/designs">Designs</NavLink>
        <NavLink to="/app/engineering/items">Item list</NavLink>
        <NavLink to="/app/engineering/templates">Templates</NavLink>
      </nav>
    </>
  );
}

const FILTERS: { key: SurveyStatus | "all"; label: string }[] = [
  { key: "all", label: "All" }, { key: "scheduled", label: "To survey" }, { key: "submitted", label: "Waiting for approval" }, { key: "approved", label: "Approved" },
];

export function SurveyList() {
  const q = useQuery({ queryKey: ["eng", "surveys"], queryFn: () => api<Survey[]>("/api/engineering/surveys") });
  const [filter, setFilter] = useState<SurveyStatus | "all">("all");
  const [scheduling, setScheduling] = useState(false);
  const [search, setSearch] = useListQuery();
  const navigate = useNavigate();
  const found = useMemo(() => (q.data ?? []).filter((s) => matches(search, s.number, s.customer, s.city, s.surveyor, s.opportunity)), [q.data, search]);
  const counts = useMemo(() => {
    const c: Record<string, number> = { all: found.length };
    found.forEach((s) => { c[s.status] = (c[s.status] ?? 0) + 1; });
    return c;
  }, [found]);

  const rows = found.filter((s) => filter === "all" || s.status === filter);
  return (
    <div className="page">
      <EngHeader title="Survey & engineering" summary="Site surveys checked by a second person, then a design and bill of materials for the proposal."
                 onSchedule={() => setScheduling(true)} />
      {q.isLoading ? <Loading /> : q.error ? <LoadError message={(q.error as Error).message} /> : (
        <>
          <ListTools q={search} setQ={setSearch} placeholder="Search survey number, customer, city or surveyor"
                     shown={found.length} total={q.data?.length ?? 0} noun="surveys" />
          <div className="chips" role="tablist" aria-label="Survey status">
            {FILTERS.map((f) => (
              <button key={f.key} role="tab" aria-selected={filter === f.key} className={`chip${filter === f.key ? " on" : ""}`} onClick={() => setFilter(f.key)}>
                {f.label} <span className="chip-count">{counts[f.key] ?? 0}</span>
              </button>
            ))}
          </div>
          <section className="panel">
            <div className="panel-body table-wrap">
              {rows.length === 0 ? (search ? <NoMatches onClear={() => setSearch("")} /> : <p className="empty">No surveys here. Schedule one from an open opportunity.</p>) : (
                <table className="data">
                  <thead><tr><th>Survey</th><th>Customer</th><th>Date</th><th>Surveyor</th><th>Progress</th><th>Status</th></tr></thead>
                  <tbody>
                    {rows.map((s) => (
                      <tr key={s.id} className="clickable" onClick={() => navigate(`/app/engineering/surveys/${s.id}`)}>
                        <td className="nowrap"><Link to={`/app/engineering/surveys/${s.id}`} onClick={(e) => e.stopPropagation()}>{s.number}</Link></td>
                        <td>{s.customer}<span className="sub">{s.opportunity} · {s.city} · {kwp(s.target_kwp)}</span></td>
                        <td className="nowrap">{date(s.scheduled_on)}</td>
                        <td>{s.surveyor}</td>
                        <td className="nowrap"><Progress s={s} /></td>
                        <td><span className={`pill ${surveyPill(s.status)}`}>{s.status_label}</span></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </section>
        </>
      )}
      {scheduling && <ScheduleDialog onClose={() => setScheduling(false)} onDone={(s) => navigate(`/app/engineering/surveys/${s.id}`)} />}
    </div>
  );
}

function Progress({ s }: { s: Survey }) {
  const { filled, required, checklist, checklist_total } = s.progress;
  const total = required + checklist_total + 1;
  const done = filled + checklist + (s.photos > 0 ? 1 : 0);
  return (
    <span className="progress-cell" title={`${filled} of ${required} required fields, ${checklist} of ${checklist_total} checks, ${s.photos} photos`}>
      <span className="bar"><i style={{ width: `${Math.round((done / total) * 100)}%` }} /></span>
      <span className="muted">{done === total ? "Complete" : `${done} of ${total}`}</span>
    </span>
  );
}

type Candidate = { id: string; title: string; stage: string; capacity_kwp: string; customer: string; city: string };

export function ScheduleDialog({ onClose, onDone, opportunityId }: { onClose: () => void; onDone: (s: Survey) => void; opportunityId?: string }) {
  const qc = useQueryClient();
  const meta = useEngMeta();
  const cands = useQuery({ queryKey: ["eng", "candidates"], queryFn: () => api<Candidate[]>("/api/engineering/survey-candidates") });
  const [opp, setOpp] = useState(opportunityId ?? "");
  const [on, setOn] = useState(todayIso());
  const [who, setWho] = useState("");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<Survey>("/api/engineering/surveys", { method: "POST", body: JSON.stringify({ opportunity_id: opp, scheduled_on: on, surveyor: who }) }),
    onSuccess: (s) => { qc.invalidateQueries({ queryKey: ["eng"] }); qc.invalidateQueries({ queryKey: ["opps"] }); qc.invalidateQueries({ queryKey: ["opp", s.opportunity_id] }); onDone(s); },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The survey could not be scheduled. Try again."),
  });
  function submit(e: FormEvent) {
    e.preventDefault();
    setError(!opp ? "Choose the opportunity to survey." : !who ? "Choose who will do the survey." : null);
    if (opp && who) m.mutate();
  }
  const chosen = cands.data?.find((c) => c.id === opp);
  return (
    <Dialog title="Schedule a site survey" onClose={onClose}>
      <form onSubmit={submit} noValidate>
        <label className="field"><span className="field-label">Opportunity<span className="req" aria-label="required"> *</span></span>
          <select value={opp} onChange={(e) => setOpp(e.target.value)} disabled={!!opportunityId}>
            <option value="">Choose…</option>
            {cands.data?.map((c) => <option key={c.id} value={c.id}>{c.customer}: {c.title} ({kwp(c.capacity_kwp)})</option>)}
          </select>
          {chosen && <span className="field-hint">{chosen.city} · now in {stageLabel[chosen.stage] ?? chosen.stage}{chosen.stage === "lead" ? "; scheduling moves it to Site survey" : ""}</span>}
          {cands.data?.length === 0 && <span className="field-hint">Every open opportunity already has a survey.</span>}
        </label>
        <div className="form-grid">
          <label className="field"><span className="field-label">Date<span className="req" aria-label="required"> *</span></span>
            <input type="date" value={on} onChange={(e) => setOn(e.target.value)} required />
          </label>
          <label className="field"><span className="field-label">Surveyor<span className="req" aria-label="required"> *</span></span>
            <select value={who} onChange={(e) => setWho(e.target.value)}>
              <option value="">Choose…</option>
              {meta.data?.surveyors.map((n) => <option key={n}>{n}</option>)}
            </select>
          </label>
        </div>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending}>{m.isPending ? "Scheduling…" : "Schedule survey"}</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

export function DesignList() {
  const q = useQuery({ queryKey: ["eng", "designs"], queryFn: () => api<DesignSummary[]>("/api/engineering/designs") });
  const navigate = useNavigate();
  const [search, setSearch] = useListQuery();
  const [status, setStatus] = useState("");
  const [kind, setKind] = useState("");
  const rows = (q.data ?? []).filter((d) => (!status || d.status === status) && (!kind || d.kind === kind)
    && matches(search, d.number, d.customer, d.opportunity, d.process_label, d.template,
      d.kind === "solar" ? "solar" : d.kind === "water" ? "water treatment" : "control panels"));
  const statuses = [...new Map((q.data ?? []).map((d) => [d.status, d.status_label])).entries()];
  const clear = () => { setSearch(""); setStatus(""); setKind(""); };
  return (
    <div className="page">
      <EngHeader title="Survey & engineering" summary="The latest revision of each design. Approved designs set the opportunity's capacity." />
      {q.isLoading ? <Loading /> : q.error ? <LoadError message={(q.error as Error).message} /> : (
        <>
        <ListTools q={search} setQ={setSearch} placeholder="Search design number, customer or opportunity"
                   shown={rows.length} total={q.data!.length} noun="designs" filtered={!!(status || kind)} onClear={clear}>
          <FilterSelect label="Statuses" value={status} onChange={setStatus} options={statuses} />
          <FilterSelect label="Kinds" all="Solar, water and panels" value={kind} onChange={setKind}
                        options={[["solar", "Solar"], ["water", "Water treatment"], ["panels", "Control panels"]]} />
        </ListTools>
        <section className="panel">
          <div className="panel-body table-wrap">
            {q.data!.length > 0 && rows.length === 0 ? <NoMatches onClear={clear} /> : q.data!.length === 0 ? <p className="empty">No designs yet. For solar, approve a site survey and start the design from it; for water treatment
              and control panels, start it from the opportunity.</p> : (
              <table className="data">
                <thead><tr><th>Design</th><th>Customer</th><th className="r">Size</th><th>What</th><th className="r">Energy a year</th>{q.data!.some((d) => d.bom_total != null) && <th className="r">Material and installation</th>}<th>Status</th></tr></thead>
                <tbody>
                  {rows.map((d) => (
                    <tr key={d.id} className="clickable" onClick={() => navigate(`/app/engineering/designs/${d.id}`)}>
                      <td className="nowrap"><Link to={`/app/engineering/designs/${d.id}`} onClick={(e) => e.stopPropagation()}>{d.number}</Link><span className="sub">Revision {d.revision}</span></td>
                      <td>{d.customer}<span className="sub">{d.opportunity}</span></td>
                      <td className="r nowrap">{capacityText(d)}</td>
                      <td>{d.kind === "solar" ? `Solar, ${Number(d.ac_kw).toLocaleString("en-IN")} kW AC` : d.process_label ?? d.template ?? "Control panels"}</td>
                      <td className="r nowrap">{d.kind === "solar" ? `${Number(d.annual_kwh).toLocaleString("en-IN")} kWh` : "–"}</td>
                      {d.bom_total != null && <td className="r nowrap">{inrCompact(d.bom_total)}<span className="sub">{d.kind === "solar" ? `₹${d.cost_per_wp} per Wp` : `${inr(d.cost_per_unit ?? 0)} per ${d.kind === "water" ? "KLD" : "set"}`}</span></td>}
                      <td>
                        <span className={`pill ${designPill(d.status)}`}>{d.status_label}</span>
                        {!d.ok && <span className="sub bad-text">Has failing checks</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </section>
        </>
      )}
    </div>
  );
}

export function ItemList() {
  const q = useItems();
  const [search, setSearch] = useListQuery();
  const seesCost = !!q.data?.some((i) => i.unit_cost != null);
  const shown = useMemo(() => (q.data ?? []).filter((i) => matches(search, i.code, i.name, i.make, CATEGORY_LABEL[i.category] ?? i.category)), [q.data, search]);
  const groups = useMemo(() => {
    const g: { cat: string; items: NonNullable<typeof q.data> }[] = [];
    shown.forEach((i) => {
      const last = g[g.length - 1];
      if (last && last.cat === i.category) last.items.push(i);
      else g.push({ cat: i.category, items: [i] });
    });
    return g;
  }, [shown]);
  return (
    <div className="page">
      <EngHeader title="Survey & engineering" summary={seesCost ? "Standard items and costs used to build each bill of materials. Costs are before GST." : "Standard items used to build each bill of materials. Costs are hidden for your role."} />
      {q.isLoading ? <Loading /> : q.error ? <LoadError message={(q.error as Error).message} /> : (
        <>
        <ListTools q={search} setQ={setSearch} placeholder="Search item code, name, make or category"
                   shown={shown.length} total={q.data?.length ?? 0} noun="items" />
        <section className="panel">
          <div className="panel-body table-wrap">
            {shown.length === 0 ? <NoMatches onClear={() => setSearch("")} /> : <table className="data">
              <thead><tr><th>Code</th><th>Item</th><th>Rating</th><th>Unit</th>{seesCost && <th className="r">Standard cost</th>}</tr></thead>
              {groups.map((g) => (
                <tbody key={g.cat}>
                  <tr className="group-row"><td colSpan={seesCost ? 5 : 4}>{CATEGORY_LABEL[g.cat] ?? g.cat}</td></tr>
                  {g.items.map((i) => (
                    <tr key={i.code}>
                      <td className="nowrap">{i.code}</td>
                      <td>{i.name}{i.make && <span className="sub">{i.make}</span>}</td>
                      <td className="nowrap">{i.watt_peak ? `${i.watt_peak} Wp` : Number(i.ac_kw) ? `${Number(i.ac_kw)} kW` : ""}</td>
                      <td>{i.unit}</td>
                      {seesCost && <td className="r">{inr(i.unit_cost!)}</td>}
                    </tr>
                  ))}
                </tbody>
              ))}
            </table>}
          </div>
        </section>
        </>
      )}
    </div>
  );
}
