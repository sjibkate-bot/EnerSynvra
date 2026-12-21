import { useEffect, useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckIcon } from "../../components/Brand";
import { Dialog } from "../../components/Dialog";
import { DocFooter, DocHeader, DocumentPage, useLetterhead } from "../../components/Letterhead";
import { RecordFiles } from "../../components/RecordFiles";
import { useCan } from "../../lib/access";
import { ApiError, api, session } from "../../lib/api";
import {
  ChangeDraftData, ChangeKind, ChangeLine, ChangeOrder, DesignProposal, EditItem, STATUS_PILL, useChange, useProjectChanges,
} from "../../lib/changes";
import { ago, date, inr, inrCompact } from "../../lib/format";
import { LoadError, Loading } from "../Dashboard";

const err = (e: unknown) => (e instanceof ApiError || e instanceof Error ? e.message : "Something went wrong. Try again.");
const signed = (v: string | number | null) => {
  const n = Number(v ?? 0);
  return n === 0 ? "–" : `${n > 0 ? "+" : "−"}${inr(Math.abs(n))}`;
};

// ---- on the project page ---------------------------------------------------------------------------------------

/** The project's change orders, with a way to raise one, on the project page. */
export function ChangeOrdersPanel({ code }: { code: string }) {
  const q = useProjectChanges(code);
  const canEdit = useCan("projects", "edit");
  const [raising, setRaising] = useState<ChangeKind | "design" | null>(null);
  if (!q.data) return null;
  const c = q.data;
  return (
    <section className="panel" aria-labelledby="co-h">
      <div className="panel-head">
        <h2 id="co-h">Change orders</h2>
        {canEdit && c.open && (
          <div className="head-actions">
            <button className="btn btn-ghost btn-small" onClick={() => setRaising("materials")}>Materials revision</button>
            <button className="btn btn-primary btn-small" onClick={() => setRaising("customer")}>Customer change</button>
          </div>
        )}
      </div>
      <div className="panel-body">
        {c.new_design && canEdit && c.open && (
          <p className="callout" role="note">Engineering approved {c.new_design.label} after this project was won. The materials list still follows
            the earlier revision. <button className="link-btn" onClick={() => setRaising("design")}>Raise a materials revision from it</button></p>
        )}
        {c.items.length === 0 ? (
          <p className="empty">No change orders. A customer change alters the contract, billing, budget and materials; a materials revision only
            the materials list and budget. Nothing changes until it is approved.</p>
        ) : (
          <>
            <ul className="inbox">
              {c.items.map((x) => (
                <li key={x.id}>
                  <div>
                    <Link to={`/app/projects/${code}/changes/${x.id}`}><strong>{x.number}: {x.title}</strong></Link>
                    <div className="muted">{x.kind_label} · {x.created_by}, {ago(x.created_at)}
                      {x.kind === "customer" && Number(x.contract_change) !== 0 && <> · contract {signed(x.contract_change)}</>}
                      {x.cost_change !== null && Number(x.cost_change) !== 0 && <> · budget {signed(x.cost_change)}</>}</div>
                    {x.returned && <p className="bad-text">Sent back: see the note.</p>}
                  </div>
                  <div className="inbox-act"><span className={STATUS_PILL[x.status]}>{x.status_label}</span></div>
                </li>
              ))}
            </ul>
            {(Number(c.approved_contract_change) !== 0 || Number(c.approved_cost_change ?? 0) !== 0) && (
              <p className="fine">Approved so far: contract {signed(c.approved_contract_change)}
                {c.approved_cost_change !== null && <>, budget {signed(c.approved_cost_change)}</>}.</p>
            )}
          </>
        )}
      </div>
      {raising && <NewChange code={code} kind={raising} onClose={() => setRaising(null)} />}
    </section>
  );
}

function NewChange({ code, kind, onClose }: { code: string; kind: ChangeKind | "design"; onClose: () => void }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [title, setTitle] = useState(kind === "design" ? "" : "");
  const [error, setError] = useState<string | null>(null);
  const design = useQuery({ queryKey: ["change-design", code], enabled: kind === "design",
    queryFn: () => api<DesignProposal>(`/api/execution/projects/${code}/change-orders/from-design`) });
  useEffect(() => { if (design.data) setTitle(`Materials from ${design.data.design}`); }, [design.data]);
  const m = useMutation({
    mutationFn: () => {
      const lines = kind === "design" ? (design.data?.lines ?? []).map((l) => (l.action === "add"
        ? { item_code: l.item_code, name: l.name, unit: l.unit, qty: l.qty_to, rate: l.budget_rate } : { material_id: l.material_id, qty: l.qty_to })) : [];
      return api<ChangeOrder>(`/api/execution/projects/${code}/change-orders`, { method: "POST", body: JSON.stringify({
        kind: kind === "design" ? "materials" : kind, title, lines, design_id: kind === "design" ? design.data?.design_id : undefined }) });
    },
    onSuccess: (c) => { qc.invalidateQueries({ queryKey: ["changes", code] }); navigate(`/app/projects/${code}/changes/${c.id}`); },
    onError: (e) => setError(err(e)),
  });
  const label = kind === "customer" ? "Customer change" : "Materials revision";
  return (
    <Dialog title={`New ${label.toLowerCase()}`} onClose={onClose}>
      <p className="muted">{kind === "customer"
        ? "The customer asks for more or less. You can change the contract value and how it is billed, the materials, other costs and the target date. Attach the customer's signed copy before sending it for approval."
        : "An internal revision of the bill of materials: quantities, lines removed and lines added. The contract stays as it is."}</p>
      {kind === "design" && (design.isLoading ? <Loading /> : design.error ? <p className="form-error">{err(design.error)}</p> : design.data && (
        <div className="callout" role="note">
          {design.data.already ? <>Already raised as {design.data.already}. </> : null}
          {design.data.lines.length === 0 ? "The materials list already matches this design."
            : <>{design.data.lines.length} line{design.data.lines.length === 1 ? "" : "s"} differ from {design.data.design}:
              <ul className="change-list">{design.data.lines.map((l, i) => <li key={i}>{l.name}: {l.qty_from} → {l.qty_to} {l.unit}</li>)}</ul></>}
        </div>
      ))}
      <label className="field"><span className="field-label">Title</span>
        <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder={kind === "customer" ? "For example: Add a 20 kWp carport" : "For example: Revised array after structural check"} /></label>
      {error && <div className="form-error" role="alert">{error}</div>}
      <div className="form-actions">
        <button className="btn btn-primary" disabled={m.isPending || title.trim().length < 5 || (kind === "design" && !design.data?.lines.length)}
                onClick={() => { setError(null); m.mutate(); }}>Create draft</button>
        <button className="btn btn-ghost" onClick={onClose}>Cancel</button>
      </div>
    </Dialog>
  );
}

// ---- the change order ------------------------------------------------------------------------------------------

type AddLine = { item_code: string; name: string; unit: string; qty: string; rate: string };
type Draft = {
  title: string; reason: string; customer_ref: string; contract_change: string; billing: "own" | "spread"; other_cost: string;
  other_cost_note: string; new_target: string; qty: Record<string, string>; adds: AddLine[]; design_id: string | null;
};

function toDraft(c: ChangeDraftData): Draft {
  const qty: Record<string, string> = {};
  const adds: AddLine[] = [];
  c.line_items.forEach((l) => {
    if (l.action === "add") adds.push({ item_code: l.item_code ?? "", name: l.name, unit: l.unit, qty: l.qty_to, rate: l.budget_rate ?? "" });
    else if (l.material_id) qty[l.material_id] = l.qty_to;
  });
  return { title: c.title, reason: c.reason, customer_ref: c.customer_ref, contract_change: Number(c.contract_change) ? c.contract_change : "",
    billing: c.billing ?? "own", other_cost: Number(c.other_cost ?? 0) ? c.other_cost ?? "" : "", other_cost_note: c.other_cost_note,
    new_target: c.new_target ?? "", qty, adds, design_id: c.design_id };
}

function body(d: Draft, kind: ChangeKind) {
  return {
    kind, title: d.title, reason: d.reason, customer_ref: d.customer_ref, other_cost: d.other_cost || "0", other_cost_note: d.other_cost_note,
    contract_change: kind === "customer" ? d.contract_change || "0" : "0", billing: kind === "customer" && Number(d.contract_change) ? (Number(d.contract_change) < 0 ? "spread" : d.billing) : null,
    new_target: kind === "customer" && d.new_target ? d.new_target : null, design_id: d.design_id,
    lines: [...Object.entries(d.qty).map(([material_id, qty]) => ({ material_id, qty })),
      ...d.adds.filter((a) => a.item_code || a.name.trim()).map((a) => ({ item_code: a.item_code || undefined, name: a.name, unit: a.unit, qty: a.qty, rate: a.rate }))],
  };
}

export function ChangeOrderPage() {
  const { code = "", id = "" } = useParams();
  const q = useChange(id);
  const qc = useQueryClient();
  const canEdit = useCan("projects", "edit");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [dirty, setDirty] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [deciding, setDeciding] = useState<boolean | null>(null);
  useEffect(() => { if (q.data && !dirty) setDraft(toDraft(q.data)); }, [q.data, dirty]);
  const done = (c: ChangeOrder, msg: string) => {
    qc.setQueryData(["change", id], c); qc.invalidateQueries({ queryKey: ["changes", code] }); qc.invalidateQueries({ queryKey: ["change", id] });
    qc.invalidateQueries({ queryKey: ["approvals"] }); setDirty(false); setNotice(msg); setError(null);
  };
  const save = useMutation({
    mutationFn: () => api<ChangeOrder>(`/api/execution/change-orders/${id}`, { method: "PUT", body: JSON.stringify(body(draft!, q.data!.kind)) }),
    onSuccess: (c) => done(c, "Draft saved."), onError: (e) => setError(err(e)),
  });
  const submit = useMutation({
    mutationFn: async () => {
      if (dirty) await api(`/api/execution/change-orders/${id}`, { method: "PUT", body: JSON.stringify(body(draft!, q.data!.kind)) });
      return api<ChangeOrder>(`/api/execution/change-orders/${id}/submit`, { method: "POST" });
    },
    onSuccess: (c) => done(c, `Sent for approval: ${c.chain.join(", then ")}.`), onError: (e) => setError(err(e)),
  });
  const cancel = useMutation({
    mutationFn: () => api<ChangeOrder>(`/api/execution/change-orders/${id}/cancel`, { method: "POST" }),
    onSuccess: (c) => done(c, "Change order cancelled."), onError: (e) => setError(err(e)),
  });
  if (q.isLoading || !draft) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const c = q.data;
  const editable = c.status === "draft" && canEdit;
  const set = (p: Partial<Draft>) => { setDirty(true); setNotice(null); setDraft({ ...draft, ...p }); };
  const sees = c.cost_change !== null;
  // While editing, the figures follow the draft; once sent, they are the saved ones.
  const live = editable ? preview(c, draft) : null;
  const k = live ? live.contract : Number(c.contract_change);
  const mat = live ? live.materials : Number(c.materials_change ?? 0);
  const oth = live ? live.other : Number(c.other_cost ?? 0);
  const cost = mat + oth;
  const before = Number(c.status === "approved" ? c.applied?.contract_from ?? c.contract_value : c.contract_value);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="crumbs"><Link to={`/app/projects/${code}`}>{code}</Link> / Change orders / {c.number}</p>
          <h1>{c.number}: {c.title}</h1>
          <p>{c.kind_label} · {c.project_name}, {c.customer} · raised by {c.created_by} {ago(c.created_at)}</p>
        </div>
        <div className="head-actions">
          <span className={STATUS_PILL[c.status]}>{c.status === "pending_approval" && c.waiting_for ? `Waiting for ${c.waiting_for}` : c.status_label}</span>
          {c.kind === "customer" && c.status !== "cancelled" && <Link className="btn btn-ghost" to={`/change-order/${c.id}`}>Print for the customer</Link>}
          {editable && <button className="btn btn-ghost" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>Save draft</button>}
          {editable && <button className="btn btn-primary" disabled={submit.isPending} onClick={() => submit.mutate()}>Send for approval</button>}
          {c.can_decide && <>
            <button className="btn btn-ghost" onClick={() => setDeciding(false)}>Send back</button>
            <button className="btn btn-primary" onClick={() => setDeciding(true)}>Approve</button></>}
        </div>
      </div>
      {notice && <div className="notice" role="status"><CheckIcon />{notice}<button className="link-btn" onClick={() => setNotice(null)}>Dismiss</button></div>}
      {error && <div className="form-error" role="alert">{error}</div>}
      {c.return_note && c.status === "draft" && <p className="callout bad" role="note">Sent back by {c.return_note}</p>}

      <section className="panel kpis" aria-label="Effect of the change">
        {c.kind === "customer" && <Kpi label="Contract value" value={signed(k)} sub={k ? `${inrCompact(before)} before, ${inrCompact(before + k)} after` : `${inrCompact(before)}`} />}
        {sees && <Kpi label="Budget" value={signed(cost)} sub={`Materials ${signed(mat)}, other ${signed(oth)}`} />}
        {c.margin_change !== null && c.kind === "customer" && <Kpi label="Margin" value={signed(k - cost)} tone={k - cost < 0 ? "bad" : undefined} sub="Contract change less cost change" />}
        {c.kind === "customer" && (() => {
          const nt = live ? draft.new_target : c.new_target;
          const was = c.applied?.target_from ?? c.target;
          return <Kpi label="Target commissioning" value={nt ? date(nt) : "No change"} sub={nt ? `Was ${date(was)}` : date(c.target)} />;
        })()}
        {c.kind === "materials" && <Kpi label="Lines changed" value={String(c.line_items.length)} sub={`${c.line_items.filter((l) => l.action === "add").length} added, ${c.line_items.filter((l) => l.action === "remove").length} removed`} />}
      </section>

      {editable ? (
        <section className="panel" aria-labelledby="ce-h">
          <div className="panel-head"><h2 id="ce-h">The change</h2><span className="aside">Edit freely until it is sent for approval</span></div>
          <div className="panel-body">
            <div className="form-grid">
              <label className="field field-wide"><span className="field-label">Title</span><input value={draft.title} onChange={(e) => set({ title: e.target.value })} /></label>
              <label className="field field-wide"><span className="field-label">What changes and why</span>
                <textarea rows={3} value={draft.reason} onChange={(e) => set({ reason: e.target.value })}
                          placeholder={c.kind === "customer" ? "What the customer asked for; this is printed on the customer's copy" : "For example: engineering revision 2 after the structural check"} /></label>
              {c.kind === "customer" && <>
                <label className="field"><span className="field-label">Change in contract value (before GST)</span>
                  <input inputMode="decimal" value={draft.contract_change} onChange={(e) => set({ contract_change: e.target.value })} placeholder="Use a minus sign for a reduction" />
                  <span className="field-hint">Now {inr(c.contract_value)}</span></label>
                <label className="field"><span className="field-label">Customer's reference</span>
                  <input value={draft.customer_ref} onChange={(e) => set({ customer_ref: e.target.value })} placeholder="Their amendment or email reference" /></label>
                {Number(draft.contract_change) !== 0 && (
                  <fieldset className="choice-list field-wide">
                    <legend className="field-label">Billing</legend>
                    <label><input type="radio" name="billing" checked={Number(draft.contract_change) > 0 && draft.billing === "own"} disabled={Number(draft.contract_change) < 0}
                                  onChange={() => set({ billing: "own" })} /> A milestone of its own, billed when the change is done</label>
                    <label><input type="radio" name="billing" checked={Number(draft.contract_change) < 0 || draft.billing === "spread"} onChange={() => set({ billing: "spread" })} /> Spread over the milestones not yet billed</label>
                  </fieldset>
                )}
                <label className="field"><span className="field-label">New target commissioning date</span>
                  <input type="date" value={draft.new_target} onChange={(e) => set({ new_target: e.target.value })} />
                  <span className="field-hint">Now {date(c.target)}. The plan is changed through Propose a change.</span></label>
              </>}
              {sees && <>
                <label className="field"><span className="field-label">Other cost (labour, services, hire)</span>
                  <input inputMode="decimal" value={draft.other_cost} onChange={(e) => set({ other_cost: e.target.value })} placeholder="0" /></label>
                <label className="field"><span className="field-label">What the other cost is for</span>
                  <input value={draft.other_cost_note} onChange={(e) => set({ other_cost_note: e.target.value })} /></label>
              </>}
            </div>
            <MaterialsEditor data={c} draft={draft} set={set} sees={sees} />
          </div>
        </section>
      ) : (
        <ChangeSummary c={c} />
      )}

      {c.kind === "customer" && (
        <>
          {!c.signed_copy && c.status === "draft" && <p className="callout" role="note">Attach the customer's signed approval below before sending it: print the customer's copy for
            them to sign, or attach their email agreeing to it.</p>}
          <RecordFiles entity="change_order" id={c.id} canEdit={canEdit && c.status !== "cancelled"} />
        </>
      )}

      <section className="panel" aria-labelledby="ca-h">
        <div className="panel-head"><h2 id="ca-h">Approval</h2><span className="aside">{c.chain.join(", then ")}</span></div>
        <div className="panel-body">
          {c.steps.length === 0 ? <p className="muted">Not sent for approval yet. Each step needs a different person from whoever sends it.</p> : (
            <ul className="change-list">{c.steps.map((s, i) => (
              <li key={i}><strong>{s.duty}</strong>: {s.status === "approved" ? `approved by ${s.by}${s.as === "delegate" ? " (standing in)" : ""}`
                : s.status === "returned" ? `sent back by ${s.by}` : s.status === "pending" ? "waiting" : "not needed"}
                {s.at && `, ${date(s.at.slice(0, 10))}`}{s.note && <>: “{s.note}”</>}</li>))}</ul>
          )}
          {c.applied && (
            <div className="applied">
              <h3 className="minor">What the approval changed</h3>
              <ul className="change-list">
                {c.applied.contract_to && <li>Contract value {inr(c.applied.contract_from!)} → {inr(c.applied.contract_to)}</li>}
                {c.applied.budget_to && <li>Budget {inr(c.applied.budget_from!)} → {inr(c.applied.budget_to)}</li>}
                {c.applied.target_to && <li>Target commissioning {date(c.applied.target_from!)} → {date(c.applied.target_to)}</li>}
                {c.applied.milestones?.map((m) => <li key={m.name}>Billing milestone {m.name}: {inr(m.from)} → {inr(m.to)}</li>)}
                {c.line_items.length > 0 && <li>{c.line_items.length} materials line{c.line_items.length === 1 ? "" : "s"} changed on the <Link to={`/app/procurement/projects/${code}`}>materials list</Link></li>}
              </ul>
            </div>
          )}
          {editable && <div className="form-actions"><button className="btn btn-ghost" onClick={() => cancel.mutate()}>Cancel this change order</button></div>}
        </div>
      </section>
      {deciding !== null && <Decide c={c} approve={deciding} onClose={() => setDeciding(null)}
                                    onDone={(n, m) => { setDeciding(null); done(n, m); }} />}
    </div>
  );
}

function Kpi({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone?: "bad" }) {
  return <div className="kpi"><div className="kpi-label">{label}</div><div className={`kpi-value${tone === "bad" ? " kpi-bad" : ""}`}>{value}</div>{sub && <div className="kpi-sub">{sub}</div>}</div>;
}

function MaterialsEditor({ data, draft, set, sees }: { data: ChangeDraftData; draft: Draft; set: (p: Partial<Draft>) => void; sees: boolean }) {
  const mats = data.materials ?? [];
  const items = data.items ?? [];
  const putAdd = (i: number, a: AddLine) => set({ adds: draft.adds.map((x, j) => (j === i ? a : x)) });
  const pick = (i: number, code: string) => {
    const it: EditItem | undefined = items.find((x) => x.code === code);
    putAdd(i, it ? { item_code: it.code, name: it.name, unit: it.unit, qty: draft.adds[i].qty, rate: it.unit_cost ?? "" } : { ...draft.adds[i], item_code: "" });
  };
  return (
    <div className="co-materials">
      <h3 className="vd-section">Materials list</h3>
      <p className="field-hint">Change a quantity, or set it to 0 to remove the line. A line cannot go below what is already on purchase orders.</p>
      {mats.length === 0 ? <p className="muted">This project has no materials list yet. Lines added here start it.</p> : (
        <div className="table-wrap">
          <table className="data order-lines">
            <thead><tr><th>Item</th><th className="r">Now</th><th className="r">On orders</th><th className="r">New quantity</th>{sees && <th className="r">Budget effect</th>}</tr></thead>
            <tbody>{mats.map((m) => {
              const v = draft.qty[m.id];
              const changed = v !== undefined && v !== "" && Number(v) !== Number(m.qty);
              const low = changed && Number(v) < Number(m.floor);
              return (
                <tr key={m.id} className={changed ? "row-changed" : undefined}>
                  <td>{m.name}<span className="sub">{m.category_label}</span></td>
                  <td className="r num nowrap">{m.qty} {m.unit}</td>
                  <td className="r num">{Number(m.floor) ? m.floor : "–"}</td>
                  <td className="r"><input className="num-in" inputMode="decimal" aria-label={`New quantity of ${m.name}`} value={v ?? ""} placeholder={m.qty}
                                           onChange={(e) => { const q = { ...draft.qty }; if (e.target.value === "") delete q[m.id]; else q[m.id] = e.target.value; set({ qty: q }); }} />
                    {low && <span className="sub bad-text">At least {m.floor}</span>}</td>
                  {sees && <td className="r num">{changed && m.budget_rate ? signed((Number(v) - Number(m.qty)) * Number(m.budget_rate)) : "–"}</td>}
                </tr>
              );
            })}</tbody>
          </table>
        </div>
      )}
      <h3 className="vd-section">New lines</h3>
      {draft.adds.length > 0 && (
        <div className="table-wrap">
          <table className="data order-lines">
            <thead><tr><th>Item</th><th>Unit</th><th className="r">Quantity</th>{sees && <th className="r">Budget rate</th>}<th /></tr></thead>
            <tbody>{draft.adds.map((a, i) => (
              <tr key={i}>
                <td>
                  <select aria-label={`New line ${i + 1}: item`} value={a.item_code} onChange={(e) => pick(i, e.target.value)}>
                    <option value="">Not in the item master: type it</option>
                    {items.map((it) => <option key={it.code} value={it.code}>{it.name} ({it.code})</option>)}
                  </select>
                  {!a.item_code && <input className="full" aria-label={`New line ${i + 1}: what it is`} placeholder="What it is" value={a.name}
                                          onChange={(e) => putAdd(i, { ...a, name: e.target.value })} />}
                </td>
                <td>{a.item_code ? a.unit : <input className="unit-in" aria-label={`New line ${i + 1}: unit`} value={a.unit} onChange={(e) => putAdd(i, { ...a, unit: e.target.value })} />}</td>
                <td className="r"><input className="num-in" inputMode="decimal" aria-label={`New line ${i + 1}: quantity`} value={a.qty} onChange={(e) => putAdd(i, { ...a, qty: e.target.value })} /></td>
                {sees && <td className="r"><input className="num-in" inputMode="decimal" aria-label={`New line ${i + 1}: budget rate`} value={a.rate} onChange={(e) => putAdd(i, { ...a, rate: e.target.value })} /></td>}
                <td><button type="button" className="link-btn" onClick={() => set({ adds: draft.adds.filter((_, j) => j !== i) })}>Remove</button></td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      <button type="button" className="btn btn-small btn-ghost" onClick={() => set({ adds: [...draft.adds, { item_code: "", name: "", unit: "nos", qty: "", rate: "" }] })}>Add a line</button>
    </div>
  );
}

function ChangeSummary({ c }: { c: ChangeOrder }) {
  const sees = c.cost_change !== null;
  return (
    <section className="panel" aria-labelledby="cs-h">
      <div className="panel-head"><h2 id="cs-h">The change</h2>{c.customer_ref && <span className="aside">Customer's reference {c.customer_ref}</span>}</div>
      <div className="panel-body">
        {c.reason && <p className="pre-wrap">{c.reason}</p>}
        {c.kind === "customer" && Number(c.contract_change) !== 0 && <p>Contract value {signed(c.contract_change)}: {c.billing_label.toLowerCase()}.</p>}
        {sees && Number(c.other_cost) !== 0 && <p>Other cost {signed(c.other_cost)}: {c.other_cost_note}.</p>}
        {c.line_items.length > 0 && <LinesTable lines={c.line_items} sees={sees} />}
      </div>
    </section>
  );
}

function LinesTable({ lines, sees }: { lines: ChangeLine[]; sees: boolean }) {
  const label = { add: "Added", change: "Changed", remove: "Removed" };
  return (
    <div className="table-wrap">
      <table className="data">
        <thead><tr><th>Item</th><th>Change</th><th className="r">Before</th><th className="r">After</th>{sees && <th className="r">Budget effect</th>}</tr></thead>
        <tbody>{lines.map((l, i) => (
          <tr key={i}><td>{l.name}{l.item_code && <span className="sub">{l.item_code}</span>}</td><td>{label[l.action]}</td>
            <td className="r num nowrap">{l.qty_from} {l.unit}</td><td className="r num nowrap">{l.qty_to} {l.unit}</td>
            {sees && <td className="r num">{signed(l.value)}</td>}</tr>
        ))}</tbody>
      </table>
    </div>
  );
}

function Decide({ c, approve, onClose, onDone }: { c: ChangeOrder; approve: boolean; onClose: () => void; onDone: (c: ChangeOrder, m: string) => void }) {
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<ChangeOrder>(`/api/execution/change-orders/${c.id}/decision`, { method: "POST", body: JSON.stringify({ approve, note }) }),
    onSuccess: (n) => onDone(n, approve ? (n.status === "approved" ? `${n.number} approved: the project now carries the change.` : `Approved. Next: ${n.waiting_for}.`) : `${n.number} sent back.`),
    onError: (e) => setError(err(e)),
  });
  return (
    <Dialog title={approve ? `Approve ${c.number}` : `Send ${c.number} back`} onClose={onClose}>
      <p className="muted">{approve ? (c.steps.filter((s) => s.status === "pending").length === 1
        ? "You are the last step. On approval the materials list, budget" + (c.kind === "customer" ? ", contract value, billing milestones and target date" : "") + " change at once."
        : `You approve as ${c.acting_as === "delegate" ? "a stand-in for the " : ""}${c.waiting_for}. The next step follows.`)
        : "It goes back to a draft with your note."}</p>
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

// ---- the customer's copy ---------------------------------------------------------------------------------------

/** The customer's copy of a change order on the letterhead, to sign and return. No costs or rates are shown. */
export function ChangeOrderPrint() {
  const { id = "" } = useParams();
  const signedIn = !!session.user();
  const q = useQuery({ queryKey: ["change", id], queryFn: () => api<ChangeOrder>(`/api/execution/change-orders/${id}`), enabled: signedIn });
  const brand = useLetterhead();
  useEffect(() => { if (q.data) document.title = `${q.data.number} ${q.data.customer} change order`; }, [q.data]);
  if (!signedIn) return <Navigate to="/login" replace />;
  if (q.isLoading || brand.isLoading) return <p className="proposal-loading">Preparing the change order…</p>;
  if (!brand.data) return <p className="proposal-loading">The company letterhead could not be loaded. Reload the page.</p>;
  if (q.error || !q.data) return <p className="proposal-loading">{(q.error as Error)?.message ?? "Change order not found."}</p>;
  const c = q.data;
  const before = Number(c.status === "approved" ? c.applied?.contract_from ?? c.contract_value : c.contract_value);
  const after = before + Number(c.contract_change);
  return (
    <DocumentPage brand={brand.data} back={`/app/projects/${c.project}/changes/${c.id}`} backLabel="Back to the change order"
                  hint="The customer's copy to sign. To send it, choose Print, then Save as PDF as the printer.">
      <DocHeader brand={brand.data} refs={[["Change order", c.number], ["Date", date(c.created_at)], ["Project", c.project],
        ...(c.customer_ref ? [["Your reference", c.customer_ref] as [string, string]] : [])]} />
      <section className="pp-title">
        <div className="pp-doc">Change order {c.number}</div>
        <div className="pp-sub">{c.title}: {c.project_name}, {c.customer}</div>
      </section>
      {c.reason && <p className="pp-small pre-wrap">{c.reason}</p>}
      {c.line_items.length > 0 && (
        <table className="pp-table">
          <thead><tr><th>#</th><th>Item</th><th className="r">Quantity before</th><th className="r">Quantity after</th></tr></thead>
          <tbody>{c.line_items.map((l, i) => <tr key={i}><td>{i + 1}</td><td>{l.name}</td><td className="r">{l.qty_from} {l.unit}</td><td className="r">{l.qty_to} {l.unit}</td></tr>)}</tbody>
        </table>
      )}
      <table className="pp-table" style={{ marginTop: 14 }}>
        <tbody>
          <tr><td>Contract value before this change (before GST)</td><td className="r">{inr(before)}</td></tr>
          <tr><td>This change</td><td className="r">{signed(c.contract_change)}</td></tr>
          <tr className="pp-grand"><td>Contract value after this change (before GST)</td><td className="r">{inr(after)}</td></tr>
        </tbody>
      </table>
      <p className="pp-small" style={{ marginTop: 10 }}>
        {Number(c.contract_change) !== 0 && <><strong>Billing.</strong> {c.billing === "own" || (Number(c.contract_change) > 0 && !c.billing) ? "Billed as a separate milestone when this change is complete." : "Adjusted across the milestones not yet billed."} GST is charged as on the contract. </>}
        {c.new_target && <><strong>Target commissioning.</strong> {date(c.new_target)}. </>}
        All other terms of the contract stay as they are.</p>
      <DocFooter brand={brand.data} counterparty={c.customer} />
    </DocumentPage>
  );
}

function preview(c: ChangeDraftData, d: Draft) {
  const rate = (id: string) => Number(c.materials?.find((m) => m.id === id)?.budget_rate ?? 0);
  const now = (id: string) => Number(c.materials?.find((m) => m.id === id)?.qty ?? 0);
  const materials = Object.entries(d.qty).reduce((t, [id, q]) => t + (q === "" ? 0 : (Number(q) - now(id)) * rate(id)), 0)
    + d.adds.reduce((t, a) => t + (Number(a.qty) || 0) * (Number(a.rate) || 0), 0);
  return { contract: c.kind === "customer" ? Number(d.contract_change) || 0 : 0, materials, other: Number(d.other_cost) || 0 };
}
