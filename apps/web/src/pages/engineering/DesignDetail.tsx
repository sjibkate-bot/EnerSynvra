import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckIcon } from "../../components/Brand";
import { ApiError, api, download, session } from "../../lib/api";
import { Dialog } from "../../components/Dialog";
import { useCan } from "../../lib/access";
import { BomEdits, BomImportRow, BomLine, CATEGORY_LABEL, Check, Design, DesignInputs, DesignResults, PARAMS, WaterInputs, capacityText, designPill,
  useEngMeta, useItems } from "../../lib/engineering";
import { date, inr, inrCompact, kwp } from "../../lib/format";
import { LoadError, Loading } from "../Dashboard";

type Draft = { inputs: DesignInputs & Partial<WaterInputs>; overrides: Record<string, string>; edits: BomEdits; notes: string };
const NO_EDITS: BomEdits = { source: "rules", file: null, removed: {}, added: [] };

export default function DesignDetail() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const meta = useEngMeta();
  const items = useItems();
  const q = useQuery({ queryKey: ["eng", "design", id], queryFn: () => api<Design>(`/api/engineering/designs/${id}`) });
  const canEdit = useCan("engineering", "edit");
  const canSeeSales = useCan("acquisition", "view");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [dirty, setDirty] = useState(false);
  const [live, setLive] = useState<{ results: DesignResults; bom: BomLine[] } | null>(null);
  const [error, setError] = useState<{ message: string; missing: string[] } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [removing, setRemoving] = useState<BomLine | null>(null);
  const [importing, setImporting] = useState(false);
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => {
    if (q.data && !dirty) {
      const e = q.data.results.bom_edits;
      setDraft({ inputs: { ...q.data.inputs }, overrides: { ...(q.data.results.overrides ?? {}) }, notes: q.data.notes,
                 edits: e ? { ...NO_EDITS, ...e, removed: { ...e.removed }, added: e.added.map((a) => ({ ...a })) } : { ...NO_EDITS } });
      setLive(null);
    }
  }, [q.data, dirty]);

  // Recalculate on the server shortly after each change, so the screen and the saved design always agree.
  useEffect(() => {
    if (!dirty || !draft) return;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      api<{ results: DesignResults; bom: BomLine[] }>("/api/engineering/designs/preview", {
        method: "POST", body: JSON.stringify({ kind: q.data?.kind ?? "solar", inputs: draft.inputs, bom_overrides: draft.overrides, bom_edits: draft.edits }),
      }).then((r) => { setLive(r); setError(null); })
        .catch((e) => setError({ message: e instanceof ApiError ? e.message : "Could not recalculate.", missing: [] }));
    }, 300);
    return () => window.clearTimeout(timer.current);
  }, [draft, dirty]);

  const done = (d: Design, msg: string) => {
    qc.setQueryData(["eng", "design", d.id], d);
    qc.invalidateQueries({ queryKey: ["eng"] });
    qc.invalidateQueries({ queryKey: ["opp", d.opportunity_id] });
    qc.invalidateQueries({ queryKey: ["opps"] });
    setDirty(false); setLive(null); setError(null); setNotice(msg);
  };
  const fail = (e: unknown) => { setNotice(null); setError(e instanceof ApiError ? { message: e.message, missing: e.missing } : { message: "That did not work. Try again.", missing: [] }); };
  const putDraft = () => api<Design>(`/api/engineering/designs/${id}`, {
    method: "PUT", body: JSON.stringify({ kind: q.data?.kind ?? "solar", inputs: draft!.inputs, bom_overrides: draft!.overrides, bom_edits: draft!.edits, notes: draft!.notes }),
  });
  const save = useMutation({ mutationFn: putDraft, onSuccess: (d) => done(d, "Design saved."), onError: fail });
  const approve = useMutation({
    mutationFn: async () => {
      if (dirty) await putDraft();
      return api<Design>(`/api/engineering/designs/${id}/approve`, { method: "POST" });
    },
    onSuccess: (d) => done(d, d.kind === "solar" ? `Revision ${d.revision} approved. The opportunity's capacity is now ${kwp(d.dc_kwp)}.`
      : `Revision ${d.revision} approved${d.kind === "water" ? `. The opportunity's capacity is now ${capacityText(d)}` : ""}. It can now be quoted.`),
    onError: (e) => { q.refetch(); fail(e); },
  });
  const revise = useMutation({
    mutationFn: () => api<Design>(`/api/engineering/designs/${id}/revise`, { method: "POST" }),
    onSuccess: (d) => { qc.invalidateQueries({ queryKey: ["eng"] }); navigate(`/app/engineering/designs/${d.id}`); },
    onError: fail,
  });

  const byCat = useMemo(() => {
    const m: Record<string, { code: string; name: string }[]> = {};
    items.data?.forEach((i) => { (m[i.category] ??= []).push({ code: i.code, name: i.name }); });
    return m;
  }, [items.data]);

  if (q.isLoading || meta.isLoading || items.isLoading || !draft) return q.error ? <LoadError message={(q.error as Error).message} /> : <Loading />;
  if (!q.data) return <LoadError message="Design not found." />;
  const d = q.data;
  const editable = canEdit && d.status === "draft";
  const results = live?.results ?? d.results;
  const bom = live?.bom ?? d.bom;
  const latest = d.revisions[0]?.id === d.id;
  const hasDraft = d.revisions.some((r) => r.status === "draft");
  const target = Number(d.target_kwp);
  const seesCost = results.bom_total != null;
  const solar = (d.kind ?? "solar") === "solar";
  const setW = (p: Partial<WaterInputs>) => { setDirty(true); setNotice(null); setDraft((x) => x && { ...x, inputs: { ...x.inputs, ...p } }); };

  const setInput = <K extends keyof DesignInputs>(k: K, v: DesignInputs[K]) => {
    setDirty(true); setNotice(null);
    setDraft((x) => {
      if (!x) return x;
      const inputs = { ...x.inputs, [k]: v };
      if (k === "strings" || k === "modules_per_string") inputs.module_count = Number(inputs.strings) * Number(inputs.modules_per_string);
      return { ...x, inputs };
    });
  };
  const num = (k: keyof DesignInputs) => (e: { target: { value: string } }) => setInput(k, (e.target.value === "" ? 0 : Math.max(0, Math.round(Number(e.target.value)))) as never);
  const setQty = (code: string, v: string) => { setDirty(true); setNotice(null); setDraft((x) => x && { ...x, overrides: { ...x.overrides, [code]: v } }); };
  const edit = (f: (e: BomEdits) => BomEdits) => { setDirty(true); setNotice(null); setDraft((x) => x && { ...x, edits: f(x.edits) }); };
  const addedQty = (code: string, v: string) => edit((e) => ({ ...e, added: e.added.map((a) => (a.code === code ? { ...a, qty: v } : a)) }));
  const isAdded = (code: string) => draft.edits.added.some((a) => a.code === code);
  const removeLine = (b: BomLine, why: string) => {
    if (isAdded(b.code)) edit((e) => ({ ...e, added: e.added.filter((a) => a.code !== b.code) }));
    else edit((e) => ({ ...e, removed: { ...e.removed, [b.code]: why } }));
    setRemoving(null);
  };
  const putBack = (code: string) => edit((e) => { const r = { ...e.removed }; delete r[code]; return { ...e, removed: r }; });
  const itemName = (code: string) => items.data?.find((i) => i.code === code)?.name ?? code;
  const resetQty = (code: string) => { setDirty(true); setDraft((x) => { if (!x) return x; const o = { ...x.overrides }; delete o[code]; return { ...x, overrides: o }; }); };

  return (
    <div className="page">
      <nav className="crumbs" aria-label="Breadcrumb"><Link to="/app/engineering/designs">Designs</Link> / {d.number}</nav>
      <div className="page-head">
        <div>
          <h1>{d.customer} <span className={`pill ${designPill(d.status)}`}>{d.status_label}</span></h1>
          <p>
            {d.number} revision {d.revision} · {d.opportunity}
            {d.survey_id && <> · based on survey <Link to={`/app/engineering/surveys/${d.survey_id}`}>{d.survey_number}</Link></>}
          </p>
        </div>
        {canEdit && (
          <div className="head-actions">
            {editable && <button className="btn btn-ghost" onClick={() => save.mutate()} disabled={!dirty || save.isPending}>{save.isPending ? "Saving…" : "Save draft"}</button>}
            {editable && (
              <button className="btn btn-primary" onClick={() => approve.mutate()} disabled={approve.isPending || !results.ok}
                      title={results.ok ? undefined : "Fix the failing checks first"}>
                {approve.isPending ? "Approving…" : "Approve design"}
              </button>
            )}
            {!editable && latest && !hasDraft && <button className="btn btn-primary" onClick={() => revise.mutate()} disabled={revise.isPending}>Start revision {d.revision + 1}</button>}
          </div>
        )}
      </div>

      {notice && <div className="notice" role="status"><CheckIcon />{notice}<button className="link-btn" onClick={() => setNotice(null)}>Dismiss</button></div>}
      {error && (
        <div className="form-error" role="alert" style={{ marginBottom: 16 }}>
          {error.message}
          {error.missing.length > 0 && <ul className="missing-list">{error.missing.map((x) => <li key={x}>{x}</li>)}</ul>}
        </div>
      )}
      {d.status === "approved" && <div className="callout" role="note">Approved by {d.approved_by}{d.approved_at && ` on ${date(d.approved_at)}`}. Approved revisions are locked; start a new revision to change anything.</div>}
      {d.status === "superseded" && <div className="callout" role="note">A newer revision has replaced this one. It is kept for the record.</div>}

      {!solar ? <WaterKpis d={d} results={results} seesCost={seesCost} /> : (
      <section className="panel kpis" aria-label="Design results" aria-live="polite">
        <Kpi label="DC capacity" value={kwp(results.dc_kwp)} sub={target && Number(results.dc_kwp) !== target ? `Opportunity says ${kwp(target)}` : "Matches the opportunity"} />
        <Kpi label="Inverter capacity" value={`${Number(results.ac_kw).toLocaleString("en-IN")} kW`} sub={`DC/AC ratio ${results.dc_ac_ratio}`} />
        <Kpi label="Energy a year" value={`${(Number(results.annual_kwh) / 100000).toLocaleString("en-IN", { maximumFractionDigits: 2 })} lakh kWh`}
             sub={`${Number(results.yield_kwh_per_kwp).toLocaleString("en-IN")} kWh per kWp`} />
        {seesCost ? <Kpi label="Material and installation" value={inrCompact(results.bom_total!)} sub={`₹${results.cost_per_wp} per Wp, before GST and margin`} />
          : <Kpi label="Modules" value={d.inputs.module_count.toLocaleString("en-IN")} sub={`${d.inputs.strings} strings of ${d.inputs.modules_per_string}`} />}
      </section>)}

      <div className="record">
        <div className="record-main">
          {!solar ? <WaterInputsPanel d={d} draft={draft} setW={setW} editable={editable} dirty={dirty} results={results} /> : (
          <section className="panel" aria-labelledby="ds-inputs">
            <div className="panel-head"><h2 id="ds-inputs">System</h2>{dirty && <span className="aside">Recalculated as you type; save to keep it.</span>}</div>
            <div className="panel-body">
              <fieldset className="form-grid form-grid-3" disabled={!editable}>
                <label className="field field-wide"><span className="field-label">Module</span>
                  <select value={draft.inputs.module_code} onChange={(e) => setInput("module_code", e.target.value)}>
                    {byCat.module?.map((i) => <option key={i.code} value={i.code}>{i.name}</option>)}
                  </select>
                </label>
                <label className="field"><span className="field-label">Modules per string</span><input inputMode="numeric" value={draft.inputs.modules_per_string} onChange={num("modules_per_string")} /></label>
                <label className="field"><span className="field-label">Strings</span><input inputMode="numeric" value={draft.inputs.strings} onChange={num("strings")} /></label>
                <div className="field"><span className="field-label">Modules in total</span><output className="output">{draft.inputs.module_count.toLocaleString("en-IN")}</output></div>
                <label className="field field-wide"><span className="field-label">Inverter</span>
                  <select value={draft.inputs.inverter_code} onChange={(e) => setInput("inverter_code", e.target.value)}>
                    {byCat.inverter?.map((i) => <option key={i.code} value={i.code}>{i.name}</option>)}
                  </select>
                </label>
                <label className="field"><span className="field-label">Number of inverters</span><input inputMode="numeric" value={draft.inputs.inverter_count} onChange={num("inverter_count")} /></label>
                <label className="field"><span className="field-label">Roof type</span>
                  <select value={draft.inputs.roof_type} onChange={(e) => setInput("roof_type", e.target.value)}>
                    {meta.data!.roof_types.map((r) => <option key={r.key} value={r.key}>{r.label}</option>)}
                  </select>
                </label>
                <label className="field"><span className="field-label">Tilt (degrees)</span><input inputMode="numeric" value={draft.inputs.tilt} onChange={num("tilt")} /></label>
                <label className="field"><span className="field-label">Faces (degrees, 180 is south)</span><input inputMode="numeric" value={draft.inputs.azimuth} onChange={num("azimuth")} /></label>
                <label className="field"><span className="field-label">Shading</span>
                  <select value={draft.inputs.shading} onChange={(e) => setInput("shading", e.target.value)}>
                    {meta.data!.shading.map((r) => <option key={r.key} value={r.key}>{r.label}</option>)}
                  </select>
                </label>
                <label className="field"><span className="field-label">Usable roof area (m²)</span>
                  <input inputMode="decimal" value={draft.inputs.usable_area_m2 ?? ""} onChange={(e) => setInput("usable_area_m2", e.target.value || null)} />
                </label>
                <label className="field"><span className="field-label">AC cable to panel (m)</span><input inputMode="numeric" value={draft.inputs.ac_cable_m} onChange={num("ac_cable_m")} /></label>
              </fieldset>
            </div>
          </section>)}

          <section className="panel" aria-labelledby="ds-bom">
            <div className="panel-head"><h2 id="ds-bom">Bill of materials</h2><span className="aside">{seesCost ? "Standard costs from the item list" : "Costs are hidden for your role"}</span></div>
            <div className="panel-body table-wrap">
              <table className="data bom">
                <thead><tr><th>Item</th><th className="r">Quantity</th>{seesCost && <><th className="r">Rate</th><th className="r">Amount</th></>}</tr></thead>
                {groupBom(bom).map(([cat, lines]) => (
                  <tbody key={cat}>
                    <tr className="group-row"><td colSpan={seesCost ? 4 : 2}>{CATEGORY_LABEL[cat] ?? cat}</td></tr>
                    {lines.map((b) => {
                      const added = draft.edits.added.find((a) => a.code === b.code);
                      const changed = b.code in draft.overrides;
                      return (
                        <tr key={b.code}>
                          <td>{b.name}<span className="sub">{b.basis}</span></td>
                          <td className="r nowrap">
                            {editable ? (
                              <span className="qty-edit">
                                {added ? (
                                  <input aria-label={`Quantity of ${b.name}`} inputMode="decimal" value={added.qty} onChange={(e) => addedQty(b.code, e.target.value)} />
                                ) : (
                                  <input aria-label={`Quantity of ${b.name}`} inputMode="decimal" value={draft.overrides[b.code] ?? Number(b.qty).toString()}
                                         onChange={(e) => setQty(b.code, e.target.value)} className={changed ? "changed" : ""} />
                                )}
                                <span className="muted">{b.unit}</span>
                                {changed && !added && <button type="button" className="link-btn" onClick={() => resetQty(b.code)}>Reset</button>}
                                <button type="button" className="link-btn" aria-label={`Remove ${b.name}`}
                                        onClick={() => (added ? removeLine(b, "") : setRemoving(b))}>Remove</button>
                              </span>
                            ) : <>{Number(b.qty).toLocaleString("en-IN")} <span className="muted">{b.unit}</span></>}
                          </td>
                          {seesCost && <><td className="r nowrap">{inr(b.unit_cost!)}</td><td className="r nowrap">{inr(b.amount!)}</td></>}
                        </tr>
                      );
                    })}
                  </tbody>
                ))}
                {seesCost && <tfoot><tr><td colSpan={3}>Total, before GST and margin</td><td className="r nowrap">{inr(results.bom_total!)}</td></tr></tfoot>}
              </table>
            </div>
            {(editable || Object.keys(draft.edits.removed).length > 0 || draft.edits.source === "import") && (
              <div className="panel-body bom-edits">
                {draft.edits.source === "import" && (
                  <p className="callout" role="note">
                    This list was imported{draft.edits.file ? ` from ${draft.edits.file}` : ""}; the suggested lines are not used.
                    {editable && <> <button type="button" className="link-btn" onClick={() => { setDirty(true); setDraft((x) => x && { ...x, overrides: {}, edits: { ...NO_EDITS } }); }}>Go back to the suggested list</button></>}
                  </p>
                )}
                {Object.keys(draft.edits.removed).length > 0 && (
                  <div>
                    <h3 className="minor">Removed from the suggested list</h3>
                    <ul className="change-list">
                      {Object.entries(draft.edits.removed).map(([code, why]) => (
                        <li key={code}>{itemName(code)}: {why || <span className="bad-text">no reason given</span>}
                          {editable && <> <button type="button" className="link-btn" onClick={() => putBack(code)}>Put back</button></>}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {editable && <AddBomLine items={items.data ?? []} onBom={new Set(bom.map((b) => b.code))}
                                         onAdd={(a) => edit((e) => ({ ...e, added: [...e.added, a] }))} />}
                <div className="bom-tools">
                  {editable && <button type="button" className="btn btn-ghost btn-small" disabled={dirty} title={dirty ? "Save the draft first" : undefined}
                                       onClick={() => setImporting(true)}>Import from Excel</button>}
                  <button type="button" className="btn btn-ghost btn-small"
                          onClick={() => download(`/api/engineering/designs/${d.id}/bom-export`, `${d.number} revision ${d.revision} bill of materials.xlsx`).catch((e) => fail(e))}>
                    Export to Excel</button>
                  {editable && dirty && <span className="muted">Save the draft before importing.</span>}
                </div>
              </div>
            )}
          </section>
          {removing && <RemoveDialog line={removing} onClose={() => setRemoving(null)} onRemove={(why) => removeLine(removing, why)} />}
          {importing && <BomImport designId={d.id} onClose={() => setImporting(false)}
                                   onDone={(nd, msg) => { setImporting(false); done(nd, msg); }} />}

          <section className="panel" aria-labelledby="ds-notes">
            <div className="panel-head"><h2 id="ds-notes">Engineer's notes</h2></div>
            <div className="panel-body">
              {editable ? (
                <textarea rows={3} className="full" aria-labelledby="ds-notes" value={draft.notes} placeholder="Assumptions, exclusions and anything the proposal should mention."
                          onChange={(e) => { setDirty(true); setDraft((x) => x && { ...x, notes: e.target.value }); }} />
              ) : d.notes ? <p className="record-notes">{d.notes}</p> : <p className="muted">No notes.</p>}
            </div>
          </section>
        </div>

        <aside className="record-side">
          <section className="panel" aria-labelledby="ds-checks">
            <div className="panel-head"><h2 id="ds-checks">Engineering checks</h2></div>
            <div className="panel-body">
              <ul className="checks">{results.checks.map((c) => <CheckRow key={c.key} c={c} />)}</ul>
              {!results.ok && <p className="fine" style={{ marginTop: 10 }}>A design with a failing check cannot be approved.</p>}
            </div>
          </section>
          {!solar ? <WaterSizing results={results} /> : (
          <section className="panel" aria-labelledby="ds-yield">
            <div className="panel-head"><h2 id="ds-yield">How the energy figure is worked out</h2></div>
            <div className="panel-body">
              <dl className="statement">
                <div><dt>Base yield for the region</dt><dd>{Number(meta.data!.base_yield).toLocaleString("en-IN")} kWh per kWp</dd></div>
                {FACTOR_ORDER.filter((k) => k in results.factors).map((k) => [k, results.factors[k]] as const).map(([k, v]) => (
                  <div key={k}><dt>{FACTOR_LABEL[k] ?? k}</dt><dd>× {Number(v).toFixed(2)}</dd></div>
                ))}
                <div className="grand"><dt>Expected yield</dt><dd>{Number(results.yield_kwh_per_kwp).toLocaleString("en-IN")} kWh per kWp</dd></div>
              </dl>
              <p className="fine" style={{ marginTop: 10 }}>A sales-stage estimate. The detailed design uses a full simulation.</p>
            </div>
          </section>)}
          <section className="panel" aria-labelledby="ds-revs">
            <div className="panel-head"><h2 id="ds-revs">Revisions</h2></div>
            <div className="panel-body">
              <ul className="mini-list">
                {d.revisions.map((r) => (
                  <li key={r.id}>
                    {r.id === d.id ? <strong>Revision {r.revision}</strong> : <Link to={`/app/engineering/designs/${r.id}`}>Revision {r.revision}</Link>}
                    <span className="muted">{solar ? kwp(r.dc_kwp) : capacityText({ kind: d.kind, capacity: r.capacity, dc_kwp: r.dc_kwp })}</span>
                    <span className={`pill ${designPill(r.status)}`}>{r.status_label}</span>
                  </li>
                ))}
              </ul>
              {canSeeSales && <Link className="aside" to={`/app/crm/opportunities/${d.opportunity_id}`}>Open the opportunity</Link>}
            </div>
          </section>
        </aside>
      </div>
    </div>
  );
}

const FACTOR_ORDER = ["orientation", "tilt", "shading"];
const FACTOR_LABEL: Record<string, string> = { orientation: "Direction the modules face", tilt: "Tilt", shading: "Shading" };

function groupBom(bom: BomLine[]): [string, BomLine[]][] {
  const out: [string, BomLine[]][] = [];
  bom.forEach((b) => {
    const last = out[out.length - 1];
    if (last && last[0] === b.category) last[1].push(b);
    else out.push([b.category, [b]]);
  });
  return out;
}

function CheckRow({ c }: { c: Check }) {
  const label = c.status === "pass" ? "Passes" : c.status === "warn" ? "Check" : "Fails";
  return (
    <li className={`check check-${c.status}`}>
      <span className="check-mark" aria-hidden="true">{c.status === "pass" ? "✓" : c.status === "warn" ? "!" : "×"}</span>
      <span><span className="sr-only">{label}: </span>{c.message}</span>
    </li>
  );
}

function Kpi({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="kpi">
      <div className="kpi-label">{label}</div>
      <div className="kpi-value">{value}</div>
      {sub && <div className="kpi-sub">{sub}</div>}
    </div>
  );
}

function AddBomLine({ items, onBom, onAdd }: { items: { code: string; name: string; category: string; unit: string }[]; onBom: Set<string>;
  onAdd: (a: { code: string; qty: string; note: string }) => void }) {
  const [code, setCode] = useState("");
  const [qty, setQty] = useState("");
  const [note, setNote] = useState("");
  const choices = items.filter((i) => !onBom.has(i.code));
  const it = items.find((i) => i.code === code);
  const ok = !!it && Number(qty) > 0;
  return (
    <fieldset className="add-bom">
      <legend className="minor">Add a line from the item master</legend>
      <div className="form-grid form-grid-3">
        <label className="field field-wide"><span className="field-label">Item</span>
          <select value={code} onChange={(e) => setCode(e.target.value)}>
            <option value="">Choose an item</option>
            {Object.entries(groupBy(choices)).map(([cat, list]) => (
              <optgroup key={cat} label={CATEGORY_LABEL[cat] ?? cat}>
                {list.map((i) => <option key={i.code} value={i.code}>{i.name} ({i.code})</option>)}
              </optgroup>
            ))}
          </select>
        </label>
        <label className="field"><span className="field-label">Quantity{it ? ` (${it.unit})` : ""}</span>
          <input inputMode="decimal" value={qty} onChange={(e) => setQty(e.target.value)} /></label>
        <label className="field field-wide"><span className="field-label">Note (optional)</span>
          <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Why it is needed" /></label>
        <div className="field"><span className="field-label">&nbsp;</span>
          <button type="button" className="btn btn-ghost" disabled={!ok} onClick={() => { onAdd({ code, qty, note }); setCode(""); setQty(""); setNote(""); }}>Add line</button></div>
      </div>
    </fieldset>
  );
}

function groupBy<T extends { category: string }>(list: T[]): Record<string, T[]> {
  const m: Record<string, T[]> = {};
  list.forEach((i) => { (m[i.category] ??= []).push(i); });
  return m;
}

function RemoveDialog({ line, onClose, onRemove }: { line: BomLine; onClose: () => void; onRemove: (why: string) => void }) {
  const [why, setWhy] = useState("");
  return (
    <Dialog title={`Remove ${line.name}`} onClose={onClose}>
      <p className="muted">The rules put this line on the bill of materials. Say why this design does not need it; the reason stays with the design.</p>
      <label className="field"><span className="field-label">Reason</span>
        <textarea rows={2} className="full" value={why} onChange={(e) => setWhy(e.target.value)} placeholder="For example: the customer supplies it" /></label>
      <div className="form-actions">
        <button className="btn btn-ghost" onClick={onClose}>Keep it</button>
        <button className="btn btn-primary" disabled={why.trim().length < 3} onClick={() => onRemove(why.trim())}>Remove line</button>
      </div>
    </Dialog>
  );
}

function BomImport({ designId, onClose, onDone }: { designId: string; onClose: () => void; onDone: (d: Design, msg: string) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [mode, setMode] = useState<"replace" | "add">("replace");
  const [rows, setRows] = useState<BomImportRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function send(apply: boolean) {
    if (!file) return;
    setBusy(true); setError(null);
    const body = new FormData();
    body.append("file", file);
    body.append("mode", mode);
    body.append("apply", apply ? "true" : "false");
    try {
      const res = await fetch(`/api/engineering/designs/${designId}/bom-import`, { method: "POST", body, headers: { Authorization: `Bearer ${session.token() ?? ""}` } });
      const json = await res.json();
      if (!res.ok) throw new ApiError(res.status, typeof json.detail === "string" ? json.detail : "The import failed.");
      if (json.applied) onDone(json.design, `Bill of materials ${mode === "replace" ? "replaced from" : "added to from"} ${file.name}: ${json.rows.length} lines. Check it and save.`);
      else setRows(json.rows);
    } catch (e) {
      setError(e instanceof Error ? e.message : "The import failed.");
    } finally {
      setBusy(false);
    }
  }
  const problems = rows?.filter((r) => r.problem).length ?? 0;
  return (
    <Dialog title="Import a bill of materials from Excel" onClose={onClose} wide>
      <p className="muted">One row per item, with its Item code and Quantity. Codes are checked against the item master the same way the item import checks them, and nothing is saved while any row has a problem.</p>
      <p><button className="link-btn" onClick={() => download("/api/engineering/bom-template", "Bill of materials template.xlsx").catch((e) => setError(e.message))}>Download the template</button>
        <span className="muted"> or export this design's list and edit it.</span></p>
      <fieldset className="choice-list" onChange={() => setRows(null)}>
        <legend className="field-label">The file</legend>
        <label><input type="radio" name="bom-mode" checked={mode === "replace"} onChange={() => setMode("replace")} /> Replaces the bill of materials</label>
        <label><input type="radio" name="bom-mode" checked={mode === "add"} onChange={() => setMode("add")} /> Adds to it</label>
      </fieldset>
      <input ref={input} type="file" accept=".xlsx,.csv" hidden onChange={(e) => { setFile(e.target.files?.[0] ?? null); setRows(null); }} aria-label="Choose a file to import" />
      <div className="form-actions" style={{ marginTop: 0 }}>
        <button className="btn btn-ghost" onClick={() => input.current?.click()}>{file ? file.name : "Choose a file"}</button>
        <button className="btn btn-primary" disabled={!file || busy} onClick={() => send(false)}>Check the file</button>
      </div>
      {rows && (
        <div style={{ marginTop: 14 }}>
          <p><strong>{rows.length} rows.</strong>{problems ? <span className="bad-text"> {problems} have problems:</span> : " No problems found."}</p>
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>Row</th><th>Item</th><th className="r">Quantity</th><th>Check</th></tr></thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.row}>
                    <td>{r.row}</td>
                    <td>{r.name || r.code}<span className="sub">{r.code}{r.note ? `: ${r.note}` : ""}</span></td>
                    <td className="r nowrap">{r.qty} <span className="muted">{r.unit}</span></td>
                    <td>{r.problem ? <span className="bad-text">{r.problem}</span> : "Ready"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {problems === 0 && rows.length > 0 && <div className="form-actions"><button className="btn btn-primary" disabled={busy} onClick={() => send(true)}>Import {rows.length} lines</button></div>}
        </div>
      )}
      {error && <div className="form-error" role="alert">{error}</div>}
    </Dialog>
  );
}

// ---- water treatment and control panel designs --------------------------------------------------------------

function WaterKpis({ d, results, seesCost }: { d: Design; results: DesignResults; seesCost: boolean }) {
  const water = d.kind === "water";
  const unit = water ? "KLD" : "sets";
  return (
    <section className="panel kpis" aria-label="Design results" aria-live="polite">
      <Kpi label={water ? "Capacity" : "Quantity"} value={capacityText({ kind: d.kind, capacity: results.capacity ?? d.capacity, dc_kwp: "0" })}
           sub={water && d.target_kld && Number(d.target_kld) !== Number(results.capacity) ? `Opportunity says ${Number(d.target_kld).toLocaleString("en-IN")} KLD` : results.template?.name ?? ""} />
      {water && <Kpi label="Design flow" value={`${Number(results.flow_m3h).toLocaleString("en-IN")} m³/h`} sub={`Peak ${Number(results.peak_m3h).toLocaleString("en-IN")} m³/h`} />}
      {water && (results.ro ? <Kpi label="RO feed and reject" value={`${Number(results.ro.feed_kld).toLocaleString("en-IN")} KLD`} sub={`${Number(results.ro.reject_kld).toLocaleString("en-IN")} KLD reject at ${results.ro.recovery_pct}% recovery`} />
        : <Kpi label="BOD load" value={results.loads?.bod ? `${Number(results.loads.bod).toLocaleString("en-IN")} kg/day` : "–"} sub={results.loads?.cod ? `COD ${Number(results.loads.cod).toLocaleString("en-IN")} kg/day` : "Enter the inlet quality"} />)}
      {seesCost ? <Kpi label="Material and installation" value={inrCompact(results.bom_total!)} sub={`${inr(results.cost_per_unit ?? 0)} per ${water ? "KLD" : "set"}, before GST and margin`} />
        : <Kpi label="Lines" value={String(d.bom.length)} sub={`Bill of materials for ${Number(results.capacity).toLocaleString("en-IN")} ${unit}`} />}
    </section>
  );
}

function WaterInputsPanel({ d, draft, setW, editable, dirty, results }: {
  d: Design; draft: Draft; setW: (p: Partial<WaterInputs>) => void; editable: boolean; dirty: boolean; results: DesignResults;
}) {
  const water = d.kind === "water";
  const i = draft.inputs;
  const setQ = (side: "inlet" | "outlet", k: string, v: string) => setW({ [side]: { ...(i[side] ?? {}), [k]: v } });
  const limits = results.limits ?? {};
  return (
    <section className="panel" aria-labelledby="ds-inputs">
      <div className="panel-head"><h2 id="ds-inputs">{water ? results.process_label ?? "Treatment plant" : "Panels"}</h2>
        {dirty ? <span className="aside">Recalculated as you type; save to keep it.</span> : <span className="aside">Template: {results.template?.name}</span>}</div>
      <div className="panel-body">
        <fieldset className="form-grid form-grid-3" disabled={!editable}>
          <label className="field"><span className="field-label">{water ? "Capacity (KLD)" : "Number of panels"}</span>
            <input inputMode="decimal" value={i.capacity ?? ""} onChange={(e) => setW({ capacity: e.target.value })} /></label>
          {water && <>
            <label className="field"><span className="field-label">Operating hours a day</span>
              <input inputMode="decimal" value={i.hours ?? ""} onChange={(e) => setW({ hours: e.target.value })} /></label>
            <label className="field"><span className="field-label">Peak factor</span>
              <input inputMode="decimal" value={i.peak_factor ?? ""} onChange={(e) => setW({ peak_factor: e.target.value })} /></label>
            {results.process === "ro" && <label className="field"><span className="field-label">RO recovery (%)</span>
              <input inputMode="decimal" value={i.recovery_pct ?? ""} onChange={(e) => setW({ recovery_pct: e.target.value })} /></label>}
          </>}
        </fieldset>
        {water && (
          <>
            <h3 className="vd-section">Water quality</h3>
            <p className="field-hint">From the customer's analysis report. The outlet is checked against {results.standard ?? "the standard for the process"}; the
              plant's consent conditions decide in the end.</p>
            <div className="table-wrap">
              <table className="data quality">
                <thead><tr><th>Parameter</th><th className="r">Inlet</th><th className="r">Outlet target</th><th className="r">Limit</th><th className="r">Removal</th></tr></thead>
                <tbody>{PARAMS.map(([k, label, unit]) => (
                  <tr key={k}>
                    <td>{label}{unit && <span className="sub">{unit}</span>}</td>
                    <td className="r"><input className="num-in" inputMode="decimal" aria-label={`Inlet ${label}`} disabled={!editable}
                                             value={i.inlet?.[k] ?? ""} onChange={(e) => setQ("inlet", k, e.target.value)} /></td>
                    <td className="r"><input className="num-in" inputMode="decimal" aria-label={`Outlet ${label}`} disabled={!editable}
                                             value={i.outlet?.[k] ?? ""} onChange={(e) => setQ("outlet", k, e.target.value)}
                                             aria-invalid={limits[k] !== undefined && Number(i.outlet?.[k] ?? 0) > Number(limits[k])} /></td>
                    <td className="r num">{limits[k] ?? (k === "ph" ? "5.5 to 9" : "–")}</td>
                    <td className="r num">{results.removal?.[k] ? `${results.removal[k]}%` : "–"}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </section>
  );
}

function WaterSizing({ results }: { results: DesignResults }) {
  if (results.kind !== "water") {
    return (
      <section className="panel" aria-labelledby="ds-yield">
        <div className="panel-head"><h2 id="ds-yield">How it is worked out</h2></div>
        <div className="panel-body"><p className="muted">Each line of the template is multiplied by the number of panels. Change quantities, remove or add
          lines in the bill of materials.</p></div>
      </section>
    );
  }
  const n = (v?: string) => Number(v ?? 0).toLocaleString("en-IN");
  return (
    <section className="panel" aria-labelledby="ds-yield">
      <div className="panel-head"><h2 id="ds-yield">How it is sized</h2></div>
      <div className="panel-body">
        <dl className="statement">
          <div><dt>Capacity</dt><dd>{n(results.capacity)} KLD (m³ a day)</dd></div>
          <div><dt>Design flow</dt><dd>{n(results.flow_m3h)} m³/h</dd></div>
          <div><dt>Peak flow</dt><dd>{n(results.peak_m3h)} m³/h</dd></div>
          {results.loads?.bod && <div><dt>BOD load</dt><dd>{n(results.loads.bod)} kg/day</dd></div>}
          {results.loads?.cod && <div><dt>COD load</dt><dd>{n(results.loads.cod)} kg/day</dd></div>}
          {results.loads?.tss && <div><dt>TSS load</dt><dd>{n(results.loads.tss)} kg/day</dd></div>}
          {results.ro && <>
            <div><dt>RO feed</dt><dd>{n(results.ro.feed_kld)} KLD, {n(results.ro.feed_m3h)} m³/h</dd></div>
            <div><dt>Reject</dt><dd>{n(results.ro.reject_kld)} KLD</dd></div>
            {results.ro.permeate_tds && <div><dt>Permeate TDS, one pass</dt><dd>about {n(results.ro.permeate_tds)} mg/l</dd></div>}
          </>}
        </dl>
        <p className="fine" style={{ marginTop: 10 }}>Flow is the capacity over the operating hours; loads are flow times inlet strength. A sales-stage estimate: the
          detailed process design is the engineer's.</p>
      </div>
    </section>
  );
}
