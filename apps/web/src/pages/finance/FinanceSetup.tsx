// Billing milestones per project, and Finance setup for the finance manager: chart of accounts, account
// mapping (maker-checker), GST and TDS, and the lock date.
import { ListTools, matches } from "../../components/ListTools";
import { FormEvent, useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckIcon } from "../../components/Brand";
import { Field } from "../../components/LeadFields";
import { ApiError, api } from "../../lib/api";
import { useCan } from "../../lib/access";
import { ChartAccount, FinanceConfig, MilestonePlan, Proforma, TaxSetup, useFinanceConfig, useFinanceSetup, useMilestones, useProformas } from "../../lib/finance";
import { ago, date, inr2, inrCompact, todayIso } from "../../lib/format";
import { LoadError, Loading } from "../Dashboard";
import { FinanceShell, Modal } from "./FinancePages";

const errText = (e: unknown) => (e instanceof ApiError ? e.message : "This could not be saved. Try again.");

// ---- Billing: milestones per project ------------------------------------------------------------

const msPill = { to_bill: "pill-info", invoiced: "pill-warning", paid: "pill-good" } as const;

export function FinanceBilling() {
  const setup = useFinanceSetup();
  const [params] = useSearchParams();
  const [project, setProject] = useState(params.get("project") ?? "");
  useEffect(() => { if (!project && setup.data?.projects.length) setProject(setup.data.projects[0].code); }, [project, setup.data]);
  const plan = useMilestones(project);
  const canEdit = useCan("finance", "edit");
  const [editing, setEditing] = useState(false);
  const [find, setFind] = useState("");
  if (setup.isLoading) return <Loading />;
  if (setup.error || !setup.data) return <LoadError message={(setup.error as Error)?.message ?? ""} />;
  const p = setup.data.projects.find((x) => x.code === project);
  const chips = setup.data.projects.filter((x) => x.code === project || matches(find, x.code, x.name, x.customer));
  return (
    <FinanceShell title="Finance" summary="What each project is billed on. Each milestone is invoiced once, so nothing is billed twice or missed.">
      {(open) => (
        <>
          {setup.data!.projects.length > 6 && (
            <ListTools q={find} setQ={setFind} placeholder="Find a project by code, name or customer"
                       shown={chips.length} total={setup.data!.projects.length} noun="projects" />
          )}
          <div className="chips" role="tablist" aria-label="Project">
            {chips.map((x) => (
              <button key={x.code} role="tab" aria-selected={x.code === project} className={`chip${x.code === project ? " on" : ""}`}
                      onClick={() => { setProject(x.code); setEditing(false); }}>{x.code} · {x.customer}</button>
            ))}
          </div>
          {plan.isLoading && <Loading />}
          {plan.data && p && (editing
            ? <MilestoneEditor plan={plan.data} onDone={() => setEditing(false)} />
            : <MilestoneTable plan={plan.data} name={`${p.name}, ${p.customer}`} canEdit={canEdit} open={open} onEdit={() => setEditing(true)} />)}
          {p && !editing && <ProformaList project={p.code} canEdit={canEdit} open={open} />}
        </>
      )}
    </FinanceShell>
  );
}

function MilestoneTable({ plan, name, canEdit, open, onEdit }: {
  plan: MilestonePlan; name: string; canEdit: boolean; open: (m: Modal) => void; onEdit: () => void;
}) {
  const navigate = useNavigate();
  const billedPct = Number(plan.contract_value) ? (Number(plan.billed_on_milestones) / Number(plan.contract_value)) * 100 : 0;
  return (
    <section className="panel" aria-labelledby="ms-h">
      <div className="panel-head">
        <h2 id="ms-h">Billing milestones: {name}</h2>
        {canEdit && <button className="btn btn-ghost btn-small" onClick={onEdit}>{plan.items.length ? "Edit milestones" : "Set up milestones"}</button>}
      </div>
      <div className="panel-body">
        <p className="muted">
          Contract {inr2(plan.contract_value)} before GST · {inrCompact(plan.billed_on_milestones)} invoiced on milestones ({billedPct.toFixed(0)}%) ·{" "}
          {inrCompact(plan.left_to_bill)} still to bill
          {plan.other_invoice_count > 0 && ` · ${plan.other_invoice_count} other ${plan.other_invoice_count === 1 ? "invoice" : "invoices"} for ${inrCompact(plan.other_invoices)}`}
        </p>
        {!plan.items.length ? <p>No milestones yet. {canEdit ? "Set them up so invoices can be raised against them." : "Ask the finance team to set them up."}</p> : (
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>Milestone</th><th className="r">Share</th><th className="r">Amount before GST</th><th>Status</th><th /></tr></thead>
              <tbody>
                {plan.items.map((m) => (
                  <tr key={m.id}>
                    <td>{m.name}</td>
                    <td className="r">{Number(m.percent)}%</td>
                    <td className="r">{inr2(m.amount)}</td>
                    <td>{m.status === "to_bill" && m.ready
                          ? <span className="pill pill-good">Ready to invoice</span>
                          : <span className={`pill ${msPill[m.status]}`}>{m.status === "to_bill" ? (m.proforma_id ? "Proforma sent" : "Not yet invoiced") : m.status === "paid" ? "Paid" : "Invoiced"}</span>}
                      {m.invoice_number && <span className="sub">{m.invoice_number} · {date(m.invoice_date!)}</span>}
                      {m.status === "to_bill" && m.ready && m.done_task && <span className="sub">{m.done_task} is done{m.proforma_id ? "; proforma sent" : ""}</span>}</td>
                    <td className="r">
                      {m.proforma_id && <button className="link-btn" onClick={() => navigate(`/proforma/${m.proforma_id}`)}>{m.proforma_number}</button>}
                      {m.status === "to_bill" && canEdit && !m.proforma_id && <button className="btn btn-ghost btn-small" onClick={() => open({ kind: "proforma", project: plan.project, milestone: m.id })}>Proforma</button>}{" "}
                      {m.status === "to_bill" && canEdit && <button className="btn btn-primary btn-small" onClick={() => open({ kind: "invoice", project: plan.project, milestone: m.id })}>Invoice</button>}
                      {m.invoice_id && <button className="link-btn" onClick={() => open({ kind: "doc", id: m.invoice_id! })}>Open {m.invoice_number}</button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {plan.items.length > 0 && !plan.complete && <p className="form-error">The milestones do not add up to the contract value. Edit them so the whole contract is billed.</p>}
      </div>
    </section>
  );
}

const pfPill = { issued: "pill-info", converted: "pill-good", cancelled: "" } as const;

/** Proforma invoices for one project: sent without GST, then converted into the tax invoice or cancelled. */
function ProformaList({ project, canEdit, open }: { project: string; canEdit: boolean; open: (m: Modal) => void }) {
  const q = useProformas(project);
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [cancelling, setCancelling] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const cancel = useMutation({
    mutationFn: (id: string) => api<Proforma>(`/api/finance/proformas/${id}/cancel`, { method: "POST", body: JSON.stringify({ reason }) }),
    onSuccess: () => { setCancelling(null); setReason(""); qc.invalidateQueries({ queryKey: ["fin"] }); },
  });
  return (
    <section className="panel" aria-labelledby="pf-h">
      <div className="panel-head"><h2 id="pf-h">Proforma invoices</h2>
        {canEdit && <button className="btn btn-ghost btn-small" onClick={() => open({ kind: "proforma", project })}>New proforma</button>}</div>
      <div className="panel-body">
        <p className="muted">A request for payment before the tax invoice, without GST. It posts nothing to the books until the tax invoice is raised.</p>
        {q.data && !q.data.length && <p>None yet.</p>}
        {q.data && q.data.length > 0 && (
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>Proforma</th><th>For</th><th className="r">Amount (no GST)</th><th>Status</th><th /></tr></thead>
              <tbody>{q.data.map((pf) => (
                <tr key={pf.id}>
                  <td><button className="link-btn" onClick={() => navigate(`/proforma/${pf.id}`)}>{pf.number}</button><span className="sub">{date(pf.date)}</span></td>
                  <td>{pf.milestone_name ?? pf.description}{pf.cancel_reason && <span className="sub">Cancelled: {pf.cancel_reason}</span>}</td>
                  <td className="r">{inr2(pf.amount)}</td>
                  <td><span className={`pill ${pf.expired ? "pill-warning" : pfPill[pf.status]}`}>{pf.status_label}</span></td>
                  <td className="r">
                    {pf.status === "issued" && canEdit && (cancelling === pf.id ? (
                      <span className="inline-cancel">
                        <input aria-label="Why cancel" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason" autoFocus />
                        <button className="btn btn-ghost btn-small" disabled={reason.trim().length < 3 || cancel.isPending} onClick={() => cancel.mutate(pf.id)}>Cancel it</button>
                        <button className="link-btn" onClick={() => setCancelling(null)}>Keep</button>
                      </span>
                    ) : (
                      <>
                        <button className="btn btn-primary btn-small" onClick={() => open({ kind: "invoice", proforma: pf })}>Raise tax invoice</button>{" "}
                        <button className="link-btn" onClick={() => { setCancelling(pf.id); setReason(""); }}>Cancel</button>
                      </>
                    ))}
                  </td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}

type Row = { id?: string; name: string; percent: string; locked: boolean; label?: string };

function MilestoneEditor({ plan, onDone }: { plan: MilestonePlan; onDone: () => void }) {
  const qc = useQueryClient();
  const [rows, setRows] = useState<Row[]>(() => plan.items.length
    ? plan.items.map((m) => ({ id: m.id, name: m.name, percent: String(Number(m.percent)), locked: m.status !== "to_bill", label: m.invoice_number ?? undefined }))
    : []);
  const [error, setError] = useState<string | null>(null);
  const total = rows.reduce((a, r) => a + (Number(r.percent) || 0), 0);
  const save = useMutation({
    mutationFn: () => api<MilestonePlan>(`/api/finance/projects/${plan.project}/milestones`, { method: "PUT",
      body: JSON.stringify({ items: rows.map((r) => ({ id: r.id ?? null, name: r.name, percent: r.percent })) }) }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["fin"] }); onDone(); },
    onError: (e) => setError(errText(e)),
  });
  const set = (i: number, k: "name" | "percent", v: string) => setRows(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  function submit(e: FormEvent) {
    e.preventDefault(); setError(null);
    if (rows.some((r) => r.name.trim().length < 3)) return setError("Name every milestone.");
    if (Math.abs(total - 100) > 0.0005) return setError(`The milestones add up to ${+total.toFixed(3)}%. They must add up to 100%.`);
    save.mutate();
  }
  return (
    <section className="panel">
      <div className="panel-head"><h2>Edit billing milestones</h2>
        {!rows.length && <button className="btn btn-ghost btn-small" type="button" onClick={() => setRows(plan.template.map((t) => ({ name: t.name, percent: String(Number(t.percent)), locked: false })))}>
          Start from the standard payment terms</button>}
      </div>
      <form className="panel-body" onSubmit={submit} noValidate>
        <p className="muted">Shares are of the contract value before GST ({inr2(plan.contract_value)}). Invoiced milestones are locked.</p>
        <div className="table-wrap">
          <table className="data ms-edit">
            <thead><tr><th>Milestone</th><th className="r">Share (%)</th><th className="r">Amount</th><th /></tr></thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={r.id ?? `new-${i}`}>
                  <td>{r.locked ? <>{r.name}<span className="sub">Invoiced on {r.label}; cannot change</span></> :
                    <input aria-label={`Milestone ${i + 1} name`} value={r.name} onChange={(e) => set(i, "name", e.target.value)} placeholder="Modules delivered at site" />}</td>
                  <td className="r">{r.locked ? `${r.percent}%` :
                    <input aria-label={`Milestone ${i + 1} share`} className="num-input" inputMode="decimal" value={r.percent} onChange={(e) => set(i, "percent", e.target.value)} />}</td>
                  <td className="r">{inrCompact((Number(plan.contract_value) * (Number(r.percent) || 0)) / 100)}</td>
                  <td className="r">{!r.locked && <button type="button" className="link-btn" onClick={() => setRows(rows.filter((_, j) => j !== i))}>Remove</button>}</td>
                </tr>
              ))}
            </tbody>
            <tfoot><tr><td><button type="button" className="link-btn" onClick={() => setRows([...rows, { name: "", percent: "", locked: false }])}>Add a milestone</button></td>
              <td className={`r${Math.abs(total - 100) > 0.0005 ? " delta-down" : ""}`}><strong>{+total.toFixed(3)}%</strong></td><td /><td /></tr></tfoot>
          </table>
        </div>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={save.isPending}>{save.isPending ? "Saving…" : "Save milestones"}</button>
          <button className="btn btn-ghost" type="button" onClick={onDone}>Cancel</button>
        </div>
      </form>
    </section>
  );
}

// ---- Finance setup ------------------------------------------------------------------------------

const SECTIONS = [["chart", "Chart of accounts"], ["mapping", "Account mapping"], ["tax", "GST and TDS"], ["lock", "Lock date"], ["history", "History"]] as const;
type Section = (typeof SECTIONS)[number][0];

export function FinanceSetupPage() {
  const cfg = useFinanceConfig();
  const canManage = useCan("finance", "manage");
  const [section, setSection] = useState<Section>("chart");
  const [notice, setNotice] = useState<string | null>(null);
  if (cfg.isLoading) return <Loading />;
  if (cfg.error || !cfg.data) return <LoadError message={(cfg.error as Error)?.message ?? ""} />;
  const c = cfg.data;
  const done = (msg: string) => { setNotice(msg); window.scrollTo({ top: 0 }); };
  return (
    <FinanceShell title="Finance" summary={canManage ? "How the books are set up. Every change is recorded in the history."
      : "How the books are set up. Only a finance manager can change them."}>
      {() => (
        <>
          <div className="chips" role="tablist" aria-label="Setup">
            {SECTIONS.map(([k, label]) => (
              <button key={k} role="tab" aria-selected={section === k} className={`chip${section === k ? " on" : ""}`} onClick={() => { setSection(k); setNotice(null); }}>
                {label}{k === "mapping" && c.pending && <span className="chip-count">· 1 waiting</span>}
              </button>
            ))}
          </div>
          {notice && <div className="notice" role="status"><CheckIcon />{notice}<button className="link-btn" onClick={() => setNotice(null)}>Dismiss</button></div>}
          {section === "chart" && <ChartSection c={c} canManage={canManage} done={done} />}
          {section === "mapping" && <MappingSection c={c} canManage={canManage} done={done} />}
          {section === "tax" && <><TaxSection tax={c.tax} canManage={canManage} done={done} /><AnnualReturns canManage={canManage} done={done} /></>}
          {section === "lock" && <LockSection c={c} canManage={canManage} done={done} />}
          {section === "history" && <HistorySection />}
        </>
      )}
    </FinanceShell>
  );
}

function useConfigSave<T>(url: string, method: string, onDone: (data: T) => void) {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: (body: unknown) => api<T>(url, { method, body: body === undefined ? undefined : JSON.stringify(body) }),
    onSuccess: (data) => { setError(null); qc.invalidateQueries({ queryKey: ["fin"] }); onDone(data); },
    onError: (e) => setError(errText(e)),
  });
  return { m, error, setError };
}

const TYPES = [["asset", "Asset"], ["liability", "Liability"], ["equity", "Equity"], ["income", "Income"], ["expense", "Expense"]] as const;

function ChartSection({ c, canManage, done }: { c: FinanceConfig; canManage: boolean; done: (m: string) => void }) {
  const [adding, setAdding] = useState(false);
  const [edit, setEdit] = useState<string | null>(null);
  return (
    <section className="panel">
      <div className="panel-head"><h2>Chart of accounts</h2>
        {canManage && !adding && <button className="btn btn-ghost btn-small" onClick={() => setAdding(true)}>Add an account</button>}</div>
      <div className="panel-body">
        <p className="muted">Accounts are switched off, never deleted, so old entries always name them. An account used by the mapping, or with a balance, cannot be switched off.</p>
        {adding && <AddAccount groups={c.chart.groups} onClose={() => setAdding(false)} done={(m) => { setAdding(false); done(m); }} />}
        <datalist id="account-groups">{c.chart.groups.map((g) => <option key={g} value={g} />)}</datalist>
        {c.chart.tree.map((t) => (
          <div key={t.type} className="coa-type">
            <h3 className="coa-h">{t.label}</h3>
            {t.groups.length === 0 && <p className="muted">No accounts yet.</p>}
            {t.groups.map((g) => (
              <div key={g.name} className="coa-group">
                <h4 className="coa-g">{g.name}</h4>
                <div className="table-wrap">
                  <table className="data coa-table">
                    <tbody>{g.accounts.map((a) => edit === a.code
                      ? <EditAccount key={a.code} a={a} onClose={() => setEdit(null)} done={(m) => { setEdit(null); done(m); }} />
                      : (
                        <tr key={a.code} className={a.active ? undefined : "row-off"}>
                          <td className="coa-code">{a.code}</td>
                          <td>{a.name}{!a.active && <span className="pill">Switched off</span>}
                            {a.used_for.length > 0 && <span className="sub">Used for: {a.used_for.join("; ")}</span>}
                            {a.pending_use && <span className="sub">In the mapping change waiting for approval</span>}</td>
                          <td className="r nowrap">{Number(a.balance) ? inr2(Math.abs(Number(a.balance))) : "–"}
                            {Number(a.balance) !== 0 && <span className="sub">{Number(a.balance) > 0 ? "Debit" : "Credit"}</span>}</td>
                          <td className="r">{canManage && <button className="link-btn" onClick={() => setEdit(a.code)}>Edit</button>}</td>
                        </tr>
                      ))}</tbody>
                  </table>
                </div>
              </div>
            ))}
          </div>
        ))}
      </div>
    </section>
  );
}

function AddAccount({ groups, onClose, done }: { groups: string[]; onClose: () => void; done: (m: string) => void }) {
  const [f, setF] = useState({ code: "", name: "", type: "expense", group: "" });
  const { m, error } = useConfigSave("/api/finance/accounts", "POST", () => done(`Account ${f.code} ${f.name} added.`));
  return (
    <form className="add-account" onSubmit={(e) => { e.preventDefault(); m.mutate(f); }} noValidate>
      <div className="form-grid form-grid-4">
        <Field label="Code" hint="Six digits"><input value={f.code} inputMode="numeric" maxLength={6} onChange={(e) => setF({ ...f, code: e.target.value })} autoFocus /></Field>
        <Field label="Name"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="Site electricity charges" /></Field>
        <Field label="Type"><select value={f.type} onChange={(e) => setF({ ...f, type: e.target.value })}>{TYPES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
        <Field label="Group"><input list="account-groups" value={f.group} onChange={(e) => setF({ ...f, group: e.target.value })} placeholder={groups[0]} /></Field>
      </div>
      {error && <div className="form-error" role="alert">{error}</div>}
      <div className="form-actions">
        <button className="btn btn-primary" disabled={m.isPending}>{m.isPending ? "Saving…" : "Add account"}</button>
        <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
      </div>
    </form>
  );
}

function EditAccount({ a, onClose, done }: { a: ChartAccount; onClose: () => void; done: (m: string) => void }) {
  const [f, setF] = useState({ name: a.name, group: a.group, active: a.active });
  const { m, error } = useConfigSave(`/api/finance/accounts/${a.code}`, "PUT", () => done(`Account ${a.code} saved.`));
  return (
    <tr className="row-edit"><td colSpan={4}>
      <form onSubmit={(e) => { e.preventDefault(); m.mutate(f); }} noValidate>
        <div className="form-grid form-grid-4">
          <Field label={`Name of ${a.code}`}><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} autoFocus /></Field>
          <Field label="Group"><input list="account-groups" value={f.group} onChange={(e) => setF({ ...f, group: e.target.value })} /></Field>
          <Field label="In use" group>
            <label className="check-inline"><input type="checkbox" checked={f.active} onChange={(e) => setF({ ...f, active: e.target.checked })} /> Switched on</label>
          </Field>
        </div>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary btn-small" disabled={m.isPending}>{m.isPending ? "Saving…" : "Save"}</button>
          <button className="btn btn-ghost btn-small" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </td></tr>
  );
}

function MappingSection({ c, canManage, done }: { c: FinanceConfig; canManage: boolean; done: (m: string) => void }) {
  const p = c.pending;
  const [draft, setDraft] = useState<Record<string, string>>(c.mapping.accounts);
  const [note, setNote] = useState("");
  const [reason, setReason] = useState("");
  const name = useMemo(() => Object.fromEntries(c.accounts.map((a) => [a.code, a.name])), [c.accounts]);
  const propose = useConfigSave("/api/finance/mapping", "POST", () => { setNote(""); done("Mapping change sent. Another finance manager must approve it before it takes effect."); });
  const approve = useConfigSave<{ version: number }>("/api/finance/mapping/approve", "POST", (d) => done(`Mapping version ${d.version} approved. New postings use it from now on.`));
  const reject = useConfigSave("/api/finance/mapping/reject", "POST", () => done(p?.proposed_by === c.me ? "Mapping change withdrawn." : "Mapping change rejected."));
  const changed = c.mapping.purposes.filter((x) => draft[x.key] !== c.mapping.accounts[x.key]).length;
  const mine = p?.proposed_by === c.me;
  return (
    <>
      {p && (
        <section className="panel panel-attn">
          <div className="panel-head"><h2>Change waiting for approval</h2><span className="aside">Proposed by {p.proposed_name} · {ago(p.proposed_at)}</span></div>
          <div className="panel-body">
            <p><strong>Why:</strong> {p.note}</p>
            <ul className="change-list">{p.changes.map((x) => (
              <li key={x.purpose}><strong>{x.label}</strong>: {x.from} {name[x.from]} → {x.to} {name[x.to]}</li>
            ))}</ul>
            {canManage && (mine ? (
              <div className="form-actions">
                <p className="muted">You proposed this change, so another finance manager must approve it.</p>
                <button className="btn btn-ghost" onClick={() => reject.m.mutate({ reason: "" })} disabled={reject.m.isPending}>Withdraw</button>
              </div>
            ) : (
              <>
                <Field label="Reason, if you reject it"><input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
                <div className="form-actions">
                  <button className="btn btn-primary" onClick={() => approve.m.mutate(undefined)} disabled={approve.m.isPending}>Approve</button>
                  <button className="btn btn-ghost" onClick={() => reject.m.mutate({ reason })} disabled={reject.m.isPending}>Reject</button>
                </div>
              </>
            ))}
            {(approve.error || reject.error) && <div className="form-error" role="alert">{approve.error || reject.error}</div>}
          </div>
        </section>
      )}
      <section className="panel">
        <div className="panel-head"><h2>Account mapping</h2>
          <span className="aside">Version {c.mapping.version}{c.mapping.approved_at ? `, approved ${date(c.mapping.approved_at)}` : ", the starting mapping"}</span></div>
        <form className="panel-body" onSubmit={(e) => { e.preventDefault(); propose.m.mutate({ accounts: draft, note }); }} noValidate>
          <p className="muted">Which account each kind of entry posts to. Invoices, bills and payments follow this mapping; journals show the version that posted them.</p>
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>What is posted</th><th>Account</th></tr></thead>
              <tbody>{c.mapping.purposes.map((x) => (
                <tr key={x.key} className={draft[x.key] !== c.mapping.accounts[x.key] ? "row-changed" : undefined}>
                  <td>{x.label}</td>
                  <td>{canManage && !p ? (
                    <select aria-label={x.label} value={draft[x.key]} onChange={(e) => setDraft({ ...draft, [x.key]: e.target.value })}>
                      {c.accounts.filter((a) => a.type === x.type && (a.active || a.code === draft[x.key])).map((a) => <option key={a.code} value={a.code}>{a.code} · {a.name}</option>)}
                    </select>
                  ) : <>{c.mapping.accounts[x.key]} · {name[c.mapping.accounts[x.key]]}</>}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          {canManage && !p && changed > 0 && (
            <>
              <Field label="Why is the mapping changing?" required><input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Book O&M revenue separately from EPC revenue" /></Field>
              {propose.error && <div className="form-error" role="alert">{propose.error}</div>}
              <div className="form-actions">
                <button className="btn btn-primary" disabled={propose.m.isPending}>{propose.m.isPending ? "Sending…" : `Send ${changed} ${changed === 1 ? "change" : "changes"} for approval`}</button>
                <button className="btn btn-ghost" type="button" onClick={() => setDraft(c.mapping.accounts)}>Undo</button>
              </div>
            </>
          )}
        </form>
      </section>
    </>
  );
}

function TaxSection({ tax, canManage, done }: { tax: TaxSetup; canManage: boolean; done: (m: string) => void }) {
  const [f, setF] = useState<TaxSetup>(() => structuredClone(tax));
  const [newRate, setNewRate] = useState("");
  const { m, error } = useConfigSave("/api/finance/tax", "PUT", () => done("GST and TDS saved."));
  const ro = !canManage;
  const sp = f.split;
  const effective = (Number(sp.goods_pct) * Number(sp.goods_rate) + (100 - Number(sp.goods_pct)) * Number(sp.service_rate)) / 100;
  const setSplit = (k: keyof TaxSetup["split"], v: string) => setF({ ...f, split: { ...f.split, [k]: v } });
  const setSingle = (k: keyof TaxSetup["single"], v: string) => setF({ ...f, single: { ...f.single, [k]: v } });
  return (
    <form className="panel" onSubmit={(e) => { e.preventDefault(); m.mutate(f); }} noValidate>
      <div className="panel-head"><h2>GST and TDS</h2></div>
      <fieldset className="panel-body" disabled={ro}>
        <p className="muted">Starting points for your CA to confirm. This setup decides what invoices and bills offer; it does not decide tax treatment.</p>
        <h3 className="coa-h">Project invoices</h3>
        <div className="segmented" role="radiogroup" aria-label="How project invoices are taxed">
          {([["split", "Split into goods and services"], ["single", "One rate"]] as const).map(([k, l]) => (
            <label key={k} className={f.invoice_treatment === k ? "on" : ""}><input type="radio" name="treat" checked={f.invoice_treatment === k} onChange={() => setF({ ...f, invoice_treatment: k })} />{l}</label>
          ))}
        </div>
        <div className="form-grid form-grid-4" style={{ marginTop: 14 }}>
          <Field label="Goods share (%)"><input inputMode="decimal" value={sp.goods_pct} onChange={(e) => setSplit("goods_pct", e.target.value)} /></Field>
          <Field label="Goods GST rate (%)"><input inputMode="decimal" value={sp.goods_rate} onChange={(e) => setSplit("goods_rate", e.target.value)} /></Field>
          <Field label="Goods HSN"><input value={sp.goods_code} onChange={(e) => setSplit("goods_code", e.target.value)} /></Field>
          <Field label="Goods line on the invoice"><input value={sp.goods_label} onChange={(e) => setSplit("goods_label", e.target.value)} /></Field>
          <Field label="Services share (%)"><input value={String(100 - Number(sp.goods_pct || 0))} readOnly /></Field>
          <Field label="Services GST rate (%)"><input inputMode="decimal" value={sp.service_rate} onChange={(e) => setSplit("service_rate", e.target.value)} /></Field>
          <Field label="Services SAC"><input value={sp.service_code} onChange={(e) => setSplit("service_code", e.target.value)} /></Field>
          <Field label="Services line on the invoice"><input value={sp.service_label} onChange={(e) => setSplit("service_label", e.target.value)} /></Field>
        </div>
        <p className="fine">Effective GST on the split: {Number.isFinite(effective) ? `${+effective.toFixed(2)}%` : "–"} of the invoice value.</p>
        <h3 className="coa-h">One rate, for variations and invoices that are not split</h3>
        <div className="form-grid form-grid-4">
          <Field label="One rate: GST (%)"><input inputMode="decimal" value={f.single.rate} onChange={(e) => setSingle("rate", e.target.value)} /></Field>
          <Field label="One rate: HSN or SAC"><input value={f.single.code} onChange={(e) => setSingle("code", e.target.value)} /></Field>
          <Field label="One rate: line on the invoice" wide><input value={f.single.label} onChange={(e) => setSingle("label", e.target.value)} /></Field>
        </div>

        <h3 className="coa-h">GST rates offered on bills and one-rate invoices</h3>
        <div className="chips">
          {f.gst_rates.map((r) => (
            <span key={r} className="chip on">{Number(r)}%{canManage && <button type="button" className="chip-x" aria-label={`Remove ${r}%`} onClick={() => setF({ ...f, gst_rates: f.gst_rates.filter((x) => x !== r) })}>×</button>}</span>
          ))}
          {canManage && <span className="chip-add"><input aria-label="Add a GST rate" inputMode="decimal" value={newRate} onChange={(e) => setNewRate(e.target.value)} placeholder="Rate" />
            <button type="button" className="btn btn-ghost btn-small" onClick={() => { if (newRate.trim()) { setF({ ...f, gst_rates: [...f.gst_rates, newRate.trim()] }); setNewRate(""); } }}>Add</button></span>}
        </div>

        <h3 className="coa-h">TDS types</h3>
        <div className="table-wrap">
          <table className="data">
            <thead><tr><th>Type of payment</th><th>Section</th><th className="r">Rate (%)</th><th /></tr></thead>
            <tbody>{f.tds.map((n, i) => (
              <tr key={n.key || `new-${i}`}>
                <td><input aria-label="TDS type" value={n.label} onChange={(e) => setF({ ...f, tds: f.tds.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)) })} /></td>
                <td><input aria-label="Section" value={n.section} onChange={(e) => setF({ ...f, tds: f.tds.map((x, j) => (j === i ? { ...x, section: e.target.value } : x)) })} /></td>
                <td className="r"><input aria-label="Rate" className="num-input" inputMode="decimal" value={n.rate} onChange={(e) => setF({ ...f, tds: f.tds.map((x, j) => (j === i ? { ...x, rate: e.target.value } : x)) })} /></td>
                <td className="r">{canManage && <button type="button" className="link-btn" onClick={() => setF({ ...f, tds: f.tds.filter((_, j) => j !== i) })}>Remove</button>}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
        {canManage && <button type="button" className="link-btn" onClick={() => setF({ ...f, tds: [...f.tds, { key: "", label: "", section: "", rate: "" }] })}>Add a TDS type</button>}
        <p className="fine">Since 1 April 2026 TDS falls under section 393 of the Income-tax Act, 2025; the old section numbers are shown for reference.</p>
        {error && <div className="form-error" role="alert">{error}</div>}
        {canManage && <div className="form-actions"><button className="btn btn-primary" disabled={m.isPending}>{m.isPending ? "Saving…" : "Save GST and TDS"}</button></div>}
      </fieldset>
    </form>
  );
}

function LockSection({ c, canManage, done }: { c: FinanceConfig; canManage: boolean; done: (m: string) => void }) {
  const [lock, setLock] = useState(c.lock.lock_date ?? "");
  const [reason, setReason] = useState("");
  const { m, error } = useConfigSave("/api/finance/lock", "PUT", () => { setReason(""); done(lock ? `Books locked up to ${date(lock)}.` : "Lock date removed."); });
  const reopening = !!c.lock.lock_date && (!lock || lock < c.lock.lock_date);
  return (
    <form className="panel" onSubmit={(e) => { e.preventDefault(); m.mutate({ lock_date: lock || null, reason }); }} noValidate>
      <div className="panel-head"><h2>Lock date</h2></div>
      <div className="panel-body">
        <p>{c.lock.lock_date
          ? <>The books are closed up to <strong>{date(c.lock.lock_date)}</strong>. Nothing can be posted on or before that date{c.lock.by_name && <>; set by {c.lock.by_name} {c.lock.at && ago(c.lock.at)}</>}.</>
          : "There is no lock date: any date in the past can be posted."}</p>
        {canManage && (
          <>
            <div className="form-grid">
              <Field label="Close the books up to"><input type="date" value={lock} max={new Date(Date.now() - 864e5).toISOString().slice(0, 10)} onChange={(e) => setLock(e.target.value)} /></Field>
              {reopening && <Field label="Why are you reopening closed books?" required hint="Reopening is recorded in the history."><input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>}
            </div>
            {error && <div className="form-error" role="alert">{error}</div>}
            <div className="form-actions"><button className="btn btn-primary" disabled={m.isPending || lock === (c.lock.lock_date ?? "")}>{m.isPending ? "Saving…" : reopening ? "Reopen the books" : "Save lock date"}</button></div>
          </>
        )}
      </div>
    </form>
  );
}

function HistorySection() {
  const q = useQuery({ queryKey: ["fin", "history"], queryFn: () => api<{ at: string; by: string; subject: string; detail: string }[]>("/api/finance/history") });
  return (
    <section className="panel">
      <div className="panel-head"><h2>History of finance setup</h2></div>
      <div className="panel-body">
        {q.data && !q.data.length && <p className="muted">No changes yet.</p>}
        <ul className="history-list">{q.data?.map((h) => (
          <li key={h.at + h.subject}><strong>{h.subject}</strong><span className="sub">{h.by} · {ago(h.at)}</span><p>{h.detail}</p></li>
        ))}</ul>
      </div>
    </section>
  );
}


type AnnualYears = { years: { year: string; filed: string | null; deadline: string }[] };

/** When each year's GST annual return (GSTR-9) was filed. A credit note for that year's supplies is allowed until
 *  30 November after the year, or this date if it is earlier (section 34 of the CGST Act). */
function AnnualReturns({ canManage, done }: { canManage: boolean; done: (m: string) => void }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["fin", "annual-returns"], queryFn: () => api<AnnualYears>("/api/finance/annual-returns") });
  const [edit, setEdit] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => api<AnnualYears>("/api/finance/annual-returns", { method: "PUT", body: JSON.stringify({ filed: Object.fromEntries(Object.entries(edit).map(([y, d]) => [y, d || null])) }) }),
    onSuccess: (d) => { qc.setQueryData(["fin", "annual-returns"], d); qc.invalidateQueries({ queryKey: ["fin", "history"] }); setEdit({}); setError(null); done("Annual return dates saved. Credit-note deadlines follow them."); },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The dates could not be saved. Try again."),
  });
  if (!q.data) return null;
  const effective = (y: AnnualYears["years"][number]) => {
    const f = edit[y.year] ?? y.filed ?? "";
    return f && f < y.deadline ? f : y.deadline;
  };
  return (
    <section className="panel" aria-labelledby="ar-h" style={{ marginTop: 20 }}>
      <div className="panel-head"><h2 id="ar-h">GST annual return and credit-note deadline</h2></div>
      <div className="panel-body">
        <p className="muted" style={{ fontSize: "var(--t-s)", marginBottom: 12 }}>
          A GST credit note for a year's invoices can be issued until 30 November after that year, or until the annual return (GSTR-9) is filed, if earlier. Record the filing date here.
        </p>
        <div className="table-wrap">
          <table className="data">
            <thead><tr><th>Financial year</th><th>Annual return filed on</th><th>Credit notes allowed until</th></tr></thead>
            <tbody>
              {q.data.years.map((y) => (
                <tr key={y.year}>
                  <td>{y.year}</td>
                  <td>{canManage
                    ? <input type="date" aria-label={`Annual return for ${y.year} filed on`} value={edit[y.year] ?? y.filed ?? ""} max={todayIso()}
                             onChange={(e) => setEdit((x) => ({ ...x, [y.year]: e.target.value }))} />
                    : y.filed ? date(y.filed) : "Not filed"}</td>
                  <td>{date(effective(y))}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {error && <div className="form-error" role="alert">{error}</div>}
        {canManage && <div className="form-actions"><button className="btn btn-primary" disabled={!Object.keys(edit).length || save.isPending} onClick={() => save.mutate()}>Save dates</button></div>}
      </div>
    </section>
  );
}
