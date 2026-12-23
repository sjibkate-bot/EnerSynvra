import { FilterSelect, ListTools, NoMatches, matches } from "../../components/ListTools";
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { CheckIcon } from "../../components/Brand";
import { Dialog } from "../../components/Dialog";
import { useCan } from "../../lib/access";
import { ApiError, api } from "../../lib/api";
import {
  DELAY_LABEL, LINK_LABEL, STATUS_LABEL, linkPhrase, usePlan, useTemplates, type DelayReason,
  type LinkType, type Plan, type PlanTask, type TaskLink, type TaskStatus,
} from "../../lib/execution";
import { date, inrCompact, todayIso } from "../../lib/format";
import { LoadError, Loading } from "../Dashboard";
import { Gantt } from "./Gantt";
import { PlanCalendar } from "./PlanCalendar";
import { ChangeHistory, PendingChange, ProposeChange, shift } from "./PlanChanges";
import { ChangeOrdersPanel } from "./ChangeOrders";
import { ConsentsPanel } from "./Consents";
import { oppCapacity } from "../../lib/crm";
import { ProjectDocuments } from "./ProjectDocuments";
import { ProjectWorkOrders } from "../supply/WorkOrders";

type PlanView = "list" | "gantt" | "calendar";
const VIEW_KEY = "enersynvra.view.plan";

function useRememberedView(): [PlanView, (v: PlanView) => void] {
  const [v, setV] = useState<PlanView>(() => {
    try {
      const s = localStorage.getItem(VIEW_KEY);
      return s === "list" || s === "gantt" || s === "calendar" ? s : "gantt";
    } catch { return "gantt"; }
  });
  return [v, (n) => { setV(n); try { localStorage.setItem(VIEW_KEY, n); } catch { /* remembered for this visit only */ } }];
}

export default function ProjectPlan() {
  const { code = "" } = useParams();
  const q = usePlan(code);
  const canEdit = useCan("projects", "edit");
  const canSeeSupply = useCan("supply", "view");
  const [view, setView] = useRememberedView();
  const [open, setOpen] = useState<PlanTask | null>(null);
  const [approving, setApproving] = useState(false);
  const [proposing, setProposing] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const p = q.data;
  const back = <Link to="/app/projects" className="back-link">← Project execution</Link>;
  if (!p.plan) {
    return (
      <div className="page">
        {back}
        <div className="page-head"><div><h1>{code}: project plan</h1><p>This project has no plan yet.</p></div></div>
        {canEdit ? <NewPlan code={code} /> : <p className="empty">Someone in Projects draws up the plan from a template.</p>}
        <ChangeOrdersPanel code={code} />
        <ConsentsPanel code={code} />
        <ProjectDocuments code={code} />
      </div>
    );
  }
  const draft = p.plan.status === "draft";
  const current = open ? p.tasks.find((t) => t.id === open.id) ?? null : null;

  return (
    <div className="page plan-page">
      {back}
      <div className="page-head">
        <div>
          <h1>{p.project_name}</h1>
          <p>{code} · {p.customer} · {p.capacity_kwp && oppCapacity({ kind: p.kind, capacity_kwp: p.capacity_kwp, capacity_kld: p.capacity_kld })} · plan from the {p.plan.template_name} template
            {canSeeSupply && <> · <Link to={`/app/procurement/projects/${code}`}>Materials and orders</Link></>}</p>
        </div>
      </div>
      {notice && <div className="notice" role="status"><CheckIcon />{notice}<button className="link-btn" onClick={() => setNotice(null)}>Dismiss</button></div>}

      <dl className="plan-figures">
        <div><dt>Progress</dt><dd>{p.pct}%<meter min={0} max={100} value={p.pct} aria-label="Progress" /></dd></div>
        <div><dt>Planned finish</dt><dd>{date(p.finish)}<span className="sub">
          {p.baseline_finish && p.slip_days ? <span className={p.slip_days > 0 ? "warn-text" : "good-text"}>Baseline {date(p.baseline_finish)}: {shift(p.slip_days)}</span>
            : p.baseline_finish ? "On the baseline" : `starts ${date(p.start)}`}</span></dd></div>
        <div><dt>Next billing milestone</dt><dd>{p.next_milestone ? <>{inrCompact(p.next_milestone.amount)}<span className="sub">{p.next_milestone.milestone}, due {date(p.next_milestone.date)}</span></> : <span className="muted">None left</span>}</dd></div>
        <div><dt>Needs attention</dt><dd>
          {p.blocked_count + p.late_count === 0 ? <span className="good-text">Nothing</span> : (
            <>{p.blocked_count > 0 && <span className="pill pill-critical">{p.blocked_count} blocked</span>}
              {p.late_count > 0 && <span className="pill pill-warning">{p.late_count} late</span>}</>
          )}
        </dd></div>
      </dl>

      {draft ? (
        <DraftBar plan={p} canEdit={canEdit} onApprove={() => setApproving(true)} />
      ) : (
        <div className="plan-approved-row">
          <p className="plan-approved"><CheckIcon />Approved by {p.plan.approved_by}{p.plan.approved_as === "delegate" ? " (standing in)" : ""} on {date(p.plan.approved_at!.slice(0, 10))}
            {p.plan.approval_note ? <>: “{p.plan.approval_note}”.</> : "."}
            {p.plan.revision > 0 ? ` ${p.plan.revision} approved change${p.plan.revision === 1 ? "" : "s"} since.` : ""} Dates change only through an approved change.</p>
          {canEdit && !p.pending_revision && <button className="btn btn-ghost btn-small" onClick={() => setProposing(true)}>Propose a change</button>}
        </div>
      )}

      {!draft && p.pending_revision && <PendingChange plan={p} onDone={setNotice} />}

      <section className="panel">
        <div className="panel-head">
          <h2>Plan</h2>
          <div className="segmented" role="radiogroup" aria-label="View">
            {(["list", "gantt", "calendar"] as const).map((v) => (
              <label key={v} className={view === v ? "on" : ""}>
                <input type="radio" name="plan-view" value={v} checked={view === v} onChange={() => setView(v)} />
                {{ list: "List", gantt: "Gantt", calendar: "Calendar" }[v]}
              </label>
            ))}
          </div>
        </div>
        <div className="panel-body">
          {view === "list" && <TaskList plan={p} onOpen={setOpen} />}
          {view === "gantt" && <Gantt plan={p} onOpen={setOpen} />}
          {view === "calendar" && <PlanCalendar plan={p} onOpen={setOpen} />}
        </div>
      </section>

      <ChangeOrdersPanel code={code} />
      <ProjectWorkOrders code={code} open />
      <ConsentsPanel code={code} kind={p.kind} />
      <ProjectDocuments code={code} />

      {!draft && <ChangeHistory revisions={p.revisions ?? []} baselineFinish={p.baseline_finish} finish={p.finish} />}
      {proposing && <ProposeChange plan={p} onClose={() => setProposing(false)} onDone={(m) => { setProposing(false); setNotice(m); }} />}
      {current && <TaskDialog plan={p} task={current} canEdit={canEdit} onClose={() => setOpen(null)}
                              onSaved={(m) => { setNotice(m); setOpen(null); }} />}
      {approving && <ApproveDialog plan={p} onClose={() => setApproving(false)}
                                   onDone={() => { setApproving(false); setNotice("Plan approved. Target commissioning is now the plan's finish date."); }} />}
    </div>
  );
}

function NewPlan({ code }: { code: string }) {
  const qc = useQueryClient();
  const tpls = useTemplates();
  const [tid, setTid] = useState("");
  const [start, setStart] = useState(todayIso());
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<Plan>(`/api/execution/projects/${code}/plan`, { method: "POST", body: JSON.stringify({ template_id: tid, start_date: start }) }),
    onSuccess: (d) => qc.setQueryData(["exec", "plan", code], d),
    onError: (e) => setError(e instanceof ApiError ? e.message : "The plan could not be created. Try again."),
  });
  return (
    <section className="panel"><div className="panel-body">
      <div className="form-grid">
        <label className="field"><span className="field-label">Template</span>
          <select value={tid} onChange={(e) => setTid(e.target.value)}>
            <option value="">Choose a template</option>
            {tpls.data?.map((t) => <option key={t.id} value={t.id}>{t.name} ({t.working_days} working days)</option>)}
          </select></label>
        <label className="field"><span className="field-label">Start date</span>
          <input type="date" value={start} min={todayIso()} onChange={(e) => setStart(e.target.value)} /></label>
      </div>
      {error && <div className="form-error" role="alert">{error}</div>}
      <div className="form-actions"><button className="btn btn-primary" disabled={!tid || !start || m.isPending} onClick={() => m.mutate()}>Draw up the plan</button></div>
    </div></section>
  );
}

function DraftBar({ plan, canEdit, onApprove }: { plan: Plan; canEdit: boolean; onApprove: () => void }) {
  const qc = useQueryClient();
  const tpls = useTemplates();
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: (body: { start_date?: string; template_id?: string }) =>
      api<Plan>(`/api/execution/projects/${plan.project}/plan`, { method: "PUT", body: JSON.stringify(body) }),
    onSuccess: (d) => { qc.setQueryData(["exec", "plan", plan.project], (old: Plan | undefined) => ({ ...old, ...d })); setError(null); },
    onError: (e) => setError(e instanceof ApiError ? e.message : "That change could not be made. Try again."),
  });
  const pl = plan.plan!;
  return (
    <section className="draft-bar" aria-label="Draft plan">
      <div className="draft-text">
        <span className="pill pill-warning">Draft</span>
        <span>Until the {pl.approver} approves it, the start date, template, durations and links can change. Once approved, the template cannot be swapped.</span>
      </div>
      <div className="draft-controls">
        {canEdit && (
          <>
            <label className="field"><span className="field-label">Start date</span>
              <input type="date" value={pl.start_date} min={todayIso()} disabled={m.isPending}
                     onChange={(e) => e.target.value && m.mutate({ start_date: e.target.value })} /></label>
            <label className="field"><span className="field-label">Template</span>
              <select value={pl.template_id} disabled={m.isPending} onChange={(e) => m.mutate({ template_id: e.target.value })}>
                {tpls.data?.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
                {!tpls.data?.some((t) => t.id === pl.template_id) && <option value={pl.template_id}>{pl.template_name} (earlier version)</option>}
              </select></label>
          </>
        )}
        {plan.can_approve ? <button className="btn btn-primary" onClick={onApprove}>Approve plan</button>
          : <span className="muted">Waiting for the {pl.approver} to approve.</span>}
      </div>
      {error && <div className="form-error" role="alert">{error}</div>}
    </section>
  );
}

function TaskList({ plan, onOpen }: { plan: Plan; onOpen: (t: PlanTask) => void }) {
  const [q, setQ] = useState("");
  const [phase, setPhase] = useState("");
  const [show, setShow] = useState("");
  const allPhases = [...new Set(plan.tasks.map((t) => t.phase))];
  const tasks = plan.tasks.filter((t) => (!phase || t.phase === phase)
    && (!show || (show === "late" ? t.late : show === "open" ? t.status !== "done" : show === "billing" ? !!t.milestone_name : t.status === show))
    && matches(q, t.name, t.owner_role, t.milestone_name, t.note, t.delay_label));
  const phases = allPhases.filter((ph) => tasks.some((t) => t.phase === ph));
  const clear = () => { setQ(""); setPhase(""); setShow(""); };
  return (
    <>
    <ListTools q={q} setQ={setQ} placeholder="Search task, owner or note" shown={tasks.length} total={plan.tasks.length} noun="tasks"
               filtered={!!(phase || show)} onClear={() => { setPhase(""); setShow(""); }}>
      <FilterSelect label="Phases" value={phase} onChange={setPhase} options={allPhases.map((x) => [x, x])} />
      <FilterSelect label="Tasks" all="All tasks" value={show} onChange={setShow}
                    options={[["open", "Not done"], ["late", "Late"], ["blocked", "Blocked"], ["in_progress", "In progress"], ["done", "Done"], ["billing", "Billing milestones"]]} />
    </ListTools>
    {tasks.length === 0 ? <NoMatches onClear={clear} /> :
    <div className="table-wrap">
      <table className="data plan-list">
        <thead><tr><th>Task</th><th>Owner</th><th>Start</th><th>Finish</th><th className="r">Days</th><th>Status</th><th className="r">Done</th></tr></thead>
        {phases.map((ph) => (
          <tbody key={ph}>
            <tr className="group-row"><th colSpan={7} scope="rowgroup">{ph}</th></tr>
            {tasks.filter((t) => t.phase === ph).map((t) => (
              <tr key={t.id}>
                <td>
                  <button className="link-like row-link" onClick={() => onOpen(t)}>{t.duration === 0 ? "◆ " : ""}{t.name}</button>
                  {t.milestone_name && <span className="sub">Bills {t.milestone_name}{t.milestone_amount ? `, ${inrCompact(t.milestone_amount)}` : ""}
                    {t.invoice_number ? ` · invoiced ${t.invoice_number}` : t.ready_to_invoice ? " · ready to invoice" : ""}</span>}
                  {(t.status === "blocked" || t.late) && (t.note || t.delay_label) && <span className="sub bad-text">{[t.delay_label, t.note].filter(Boolean).join(": ")}</span>}
                </td>
                <td>{t.owner_role}</td>
                <td className="nowrap">{date(t.start)}</td>
                <td className="nowrap">{date(t.finish)}{t.late && <span className="sub warn-text">Late</span>}
                  {!!t.slip_days && <span className={`sub ${t.slip_days > 0 ? "warn-text" : "good-text"}`}>{t.slip_days > 0 ? "+" : ""}{t.slip_days} d vs baseline</span>}</td>
                <td className="r">{t.duration}</td>
                <td><StatusPill t={t} /></td>
                <td className="r">{t.pct}%</td>
              </tr>
            ))}
          </tbody>
        ))}
      </table>
    </div>}
    </>
  );
}

function StatusPill({ t }: { t: PlanTask }) {
  const cls = { done: "pill-good", blocked: "pill-critical", in_progress: "pill-info", not_started: "" }[t.status];
  return <span className={`pill ${cls}`}>{t.status_label}</span>;
}

function TaskDialog({ plan, task, canEdit, onClose, onSaved }: {
  plan: Plan; task: PlanTask; canEdit: boolean; onClose: () => void; onSaved: (m: string) => void;
}) {
  const draft = plan.plan!.status === "draft";
  const names = new Map(plan.tasks.map((t) => [t.key, t.name]));
  return (
    <Dialog title={task.name} onClose={onClose} wide={draft && canEdit}>
      <p className="muted">{task.phase} · {task.owner_role} · {date(task.start)} to {date(task.finish)}, {task.duration} working day{task.duration === 1 ? "" : "s"}</p>
      {task.milestone_name && <p>Bills <strong>{task.milestone_name}</strong>{task.milestone_amount && <> ({inrCompact(task.milestone_amount)})</>}
        {task.invoice_number ? `, invoiced as ${task.invoice_number}.` : task.ready_to_invoice ? ". Finance sees it as ready to invoice." : " when this task is done."}</p>}
      {draft && canEdit ? <DraftTaskForm plan={plan} task={task} onSaved={onSaved} onClose={onClose} />
        : !draft && canEdit ? <ProgressForm plan={plan} task={task} onSaved={onSaved} onClose={onClose} />
        : (
          <>
            {task.links.length > 0 && <p>Depends on: {task.links.map((l) => linkPhrase(l, names.get(l.task) ?? l.task)).join("; ")}.</p>}
            <p><StatusPill t={task} /> {task.pct}%{task.note && <> · {task.note}</>}</p>
          </>
        )}
    </Dialog>
  );
}

function DraftTaskForm({ plan, task, onSaved, onClose }: { plan: Plan; task: PlanTask; onSaved: (m: string) => void; onClose: () => void }) {
  const qc = useQueryClient();
  const [duration, setDuration] = useState(String(task.duration));
  const [links, setLinks] = useState<TaskLink[]>(task.links.map((l) => ({ ...l })));
  const [error, setError] = useState<string | null>(null);
  const others = plan.tasks.filter((t) => t.key !== task.key);
  const m = useMutation({
    mutationFn: () => api<Plan>(`/api/execution/projects/${plan.project}/tasks/${task.id}`, {
      method: "PUT", body: JSON.stringify({ duration: Number(duration), links }),
    }),
    onSuccess: (d) => {
      qc.setQueryData(["exec", "plan", plan.project], (old: Plan | undefined) => ({ ...old, ...d }));
      onSaved(`${task.name} updated. Dates after it moved with it; the plan now finishes on ${date(d.finish)}.`);
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The task could not be saved. Try again."),
  });
  const set = (i: number, patch: Partial<TaskLink>) => setLinks((ls) => ls.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  return (
    <form onSubmit={(e) => { e.preventDefault(); m.mutate(); }} noValidate>
      <label className="field"><span className="field-label">Working days</span>
        <input inputMode="numeric" value={duration} onChange={(e) => setDuration(e.target.value.replace(/\D/g, ""))} style={{ maxWidth: 120 }} />
        <span className="hint">0 makes it a milestone: a point in time, not a stretch of work.</span></label>
      <fieldset className="links-edit">
        <legend>Depends on</legend>
        {links.length === 0 && <p className="muted">Nothing: it starts on the plan's start date.</p>}
        {links.map((l, i) => (
          <div className="link-row" key={i}>
            <select aria-label="Task" value={l.task} onChange={(e) => set(i, { task: e.target.value })}>
              {others.map((t) => <option key={t.key} value={t.key}>{t.name}</option>)}
            </select>
            <select aria-label="Link type" value={l.type} onChange={(e) => set(i, { type: e.target.value as LinkType })}>
              {(Object.keys(LINK_LABEL) as LinkType[]).map((k) => <option key={k} value={k}>{LINK_LABEL[k]}</option>)}
            </select>
            <label className="lag">Lag <input inputMode="numeric" aria-label="Lag in working days" value={String(l.lag)}
                                               onChange={(e) => { const v = e.target.value.replace(/[^\d-]/g, ""); set(i, { lag: v === "" || v === "-" ? 0 : Number(v) }); }} /> days</label>
            <button type="button" className="icon-btn" aria-label={`Remove link to ${plan.tasks.find((t) => t.key === l.task)?.name}`}
                    onClick={() => setLinks((ls) => ls.filter((_, j) => j !== i))}>×</button>
          </div>
        ))}
        <button type="button" className="btn btn-ghost btn-small" onClick={() => setLinks((ls) => [...ls, { task: others[0].key, type: "FS", lag: 0 }])}>Add a link</button>
      </fieldset>
      {error && <div className="form-error" role="alert">{error}</div>}
      <div className="form-actions">
        <button className="btn btn-primary" type="submit" disabled={m.isPending || duration === ""}>Save and reschedule</button>
        <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
      </div>
    </form>
  );
}

function ProgressForm({ plan, task, onSaved, onClose }: { plan: Plan; task: PlanTask; onSaved: (m: string) => void; onClose: () => void }) {
  const qc = useQueryClient();
  const today = todayIso();
  const [status, setStatus] = useState<TaskStatus>(task.status);
  const [pct, setPct] = useState(task.pct);
  const [start, setStart] = useState(task.actual_start ?? (task.start <= today ? task.start : today));
  const [finish, setFinish] = useState(task.actual_finish ?? today);
  const [note, setNote] = useState(task.note ?? "");
  const [delay, setDelay] = useState<DelayReason | "">(task.delay_reason ?? "");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<Plan>(`/api/execution/projects/${plan.project}/tasks/${task.id}/progress`, {
      method: "POST",
      body: JSON.stringify({
        status, pct: status === "done" ? 100 : status === "not_started" ? 0 : pct, note, delay_reason: delay || null,
        actual_start: status === "not_started" ? null : start, actual_finish: status === "done" ? finish : null,
      }),
    }),
    onSuccess: (d) => {
      qc.setQueryData(["exec", "plan", plan.project], (old: Plan | undefined) => ({ ...old, ...d }));
      for (const k of [["projects"], ["fin"]]) qc.invalidateQueries({ queryKey: k });
      const t = d.tasks.find((x) => x.id === task.id);
      onSaved(t?.ready_to_invoice ? `${task.name} is done. ${t.milestone_name} is now ready to invoice in Billing.` : `${task.name}: ${STATUS_LABEL[status].toLowerCase()}${status === "in_progress" ? `, ${pct}%` : ""}.`);
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "Progress could not be saved. Try again."),
  });
  return (
    <form onSubmit={(e) => {
      e.preventDefault();
      if (status === "blocked" && !note.trim()) { setError("Say what is blocking it, so the team can act."); return; }
      const needsReason = status === "blocked" || (status !== "done" && task.finish < today) || (status === "done" && finish > task.finish);
      if (needsReason && !delay) { setError("Choose the reason for the delay."); return; }
      m.mutate();
    }} noValidate>
      <div className="segmented status-pick" role="radiogroup" aria-label="Status">
        {(Object.keys(STATUS_LABEL) as TaskStatus[]).map((s) => (
          <label key={s} className={status === s ? "on" : ""}>
            <input type="radio" name="task-status" checked={status === s} onChange={() => { setStatus(s); setError(null); }} />{STATUS_LABEL[s]}
          </label>
        ))}
      </div>
      {(status === "in_progress" || status === "blocked") && task.duration > 0 && (
        <label className="field"><span className="field-label">Done so far: {pct}%</span>
          <input type="range" min={0} max={95} step={5} value={Math.min(pct, 95)} onChange={(e) => setPct(Number(e.target.value))} /></label>
      )}
      <div className="form-grid">
        {status !== "not_started" && (
          <label className="field"><span className="field-label">Actually started</span>
            <input type="date" value={start} max={today} onChange={(e) => setStart(e.target.value)} /></label>
        )}
        {status === "done" && (
          <label className="field"><span className="field-label">Actually finished</span>
            <input type="date" value={finish} min={start} max={today} onChange={(e) => setFinish(e.target.value)} /></label>
        )}
      </div>
      {(status === "blocked" || (status !== "done" && task.finish < today) || (status === "done" && finish > task.finish)) && (
        <label className="field"><span className="field-label">Reason for the delay <span className="req" aria-label="required">*</span></span>
          <select value={delay} onChange={(e) => setDelay(e.target.value as DelayReason)}>
            <option value="">Choose the reason</option>
            {(Object.keys(DELAY_LABEL) as DelayReason[]).map((k) => <option key={k} value={k}>{DELAY_LABEL[k]}</option>)}
          </select>
          <span className="hint">{status === "blocked" ? "Shown to the team and in reports." : status === "done" ? "It finished after its planned date." : "It is past its planned finish."}</span></label>
      )}
      <label className="field"><span className="field-label">{status === "blocked" ? "What is blocking it" : "Note (optional)"}{status === "blocked" && <span className="req" aria-label="required"> *</span>}</span>
        <textarea className="full" rows={2} value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} /></label>
      {task.updated_by && <p className="fine">Last updated by {task.updated_by}{task.updated_at && ` on ${date(task.updated_at.slice(0, 10))}`}.</p>}
      {error && <div className="form-error" role="alert">{error}</div>}
      <div className="form-actions">
        <button className="btn btn-primary" type="submit" disabled={m.isPending}>Save progress</button>
        <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
      </div>
    </form>
  );
}

function ApproveDialog({ plan, onClose, onDone }: { plan: Plan; onClose: () => void; onDone: () => void }) {
  const qc = useQueryClient();
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<Plan>(`/api/execution/projects/${plan.project}/plan/approve`, { method: "POST", body: JSON.stringify({ note }) }),
    onSuccess: (d) => {
      qc.setQueryData(["exec", "plan", plan.project], (old: Plan | undefined) => ({ ...old, ...d, can_approve: false }));
      for (const k of [["approvals"], ["projects"]]) qc.invalidateQueries({ queryKey: k });
      onDone();
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The plan could not be approved. Try again."),
  });
  return (
    <Dialog title={`Approve the plan for ${plan.project}`} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); m.mutate(); }} noValidate>
        <p>{plan.tasks.length} tasks from {date(plan.start)} to {date(plan.finish)}. After approval the dates and links are fixed and the team records progress against them.</p>
        <label className="field"><span className="field-label">Note (optional)</span>
          <textarea className="full" rows={2} value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} /></label>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending}>Approve plan</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}
