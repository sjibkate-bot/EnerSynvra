import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckIcon } from "../../components/Brand";
import { useCan } from "../../lib/access";
import { ApiError, api } from "../../lib/api";
import { BomTemplate, Kind, useBomTemplates, useItems } from "../../lib/engineering";
import { LoadError, Loading } from "../Dashboard";
import { EngHeader } from "./EngineeringPages";

const KIND_LABEL: Record<string, string> = { water: "Water treatment", panels: "Control panels", solar: "Solar" };

/** Bill of materials templates: what a water treatment plant or a control panel is made of, scaled by its size. */
export function BomTemplateList() {
  const q = useBomTemplates();
  const canManage = useCan("engineering", "manage");
  const navigate = useNavigate();
  return (
    <div className="page">
      <EngHeader title="Survey & engineering" summary="Templates for water treatment plants and control panels. A design starts from one; quantities scale with the plant's capacity or the number of panels." />
      {q.isLoading ? <Loading /> : q.error || !q.data ? <LoadError message={(q.error as Error)?.message ?? ""} /> : (
        <section className="panel" aria-labelledby="tpl-h">
          <div className="panel-head"><h2 id="tpl-h">Bill of materials templates</h2>
            {canManage && <div className="head-actions">
              <button className="btn btn-ghost btn-small" onClick={() => navigate("/app/engineering/templates/new?kind=panels")}>New panel template</button>
              <button className="btn btn-primary btn-small" onClick={() => navigate("/app/engineering/templates/new?kind=water")}>New water template</button>
            </div>}</div>
          <div className="panel-body table-wrap">
            {q.data.templates.length === 0 ? <p className="empty">No templates yet.</p> : (
              <table className="data">
                <thead><tr><th>Template</th><th>For</th><th>Range</th><th className="r">Lines</th><th>Status</th></tr></thead>
                <tbody>{q.data.templates.map((t) => (
                  <tr key={t.id} className="clickable" onClick={() => navigate(`/app/engineering/templates/${t.id}`)}>
                    <td><Link to={`/app/engineering/templates/${t.id}`} onClick={(e) => e.stopPropagation()}><strong>{t.name}</strong></Link>
                      <span className="sub">{t.description}</span></td>
                    <td>{t.process_label ?? KIND_LABEL[t.kind]}</td>
                    <td className="nowrap">{t.min_capacity && t.max_capacity ? `${Number(t.min_capacity)} to ${Number(t.max_capacity)} ${t.kind === "water" ? "KLD" : "sets"}` : "Any size"}</td>
                    <td className="r num">{t.lines}</td>
                    <td><span className={`pill ${t.active ? "pill-good" : "pill-muted"}`}>{t.active ? "In use" : "Retired"}</span></td>
                  </tr>
                ))}</tbody>
              </table>
            )}
            <p className="fine">Quantities are worked out per line: fixed, per KLD of capacity, per m³/h of flow, per m³/h of RO feed, per kg a day of BOD, or per panel.
              Makes come from each item's approved makes in the item master.</p>
          </div>
        </section>
      )}
    </div>
  );
}

type Line = { item_code: string; basis: string; qty: string; round_up: boolean; note: string };
type Form = { kind: Kind; name: string; description: string; process: string; min_capacity: string; max_capacity: string; active: boolean; lines: Line[] };

export function BomTemplateEditor() {
  const { id = "new" } = useParams();
  const isNew = id === "new";
  const kindParam = (new URLSearchParams(window.location.search).get("kind") ?? "water") as Kind;
  const meta = useBomTemplates();
  const items = useItems();
  const canManage = useCan("engineering", "manage");
  const qc = useQueryClient();
  const navigate = useNavigate();
  const q = useQuery({ queryKey: ["eng", "bom-template", id], enabled: !isNew, queryFn: () => api<BomTemplate>(`/api/engineering/bom-templates/${id}`) });
  const [f, setF] = useState<Form | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  useEffect(() => {
    if (isNew && !f) setF({ kind: kindParam, name: "", description: "", process: kindParam === "water" ? "stp" : "", min_capacity: "", max_capacity: "", active: true,
                            lines: [{ item_code: "", basis: kindParam === "water" ? "fixed" : "per_set", qty: "1", round_up: true, note: "" }] });
    if (q.data) setF({ kind: q.data.kind, name: q.data.name, description: q.data.description, process: q.data.process ?? "",
                       min_capacity: q.data.min_capacity ? String(Number(q.data.min_capacity)) : "", max_capacity: q.data.max_capacity ? String(Number(q.data.max_capacity)) : "",
                       active: q.data.active, lines: q.data.lines.map((l) => ({ item_code: l.item_code, basis: l.basis, qty: l.qty, round_up: l.round_up, note: l.note })) });
  }, [q.data, isNew]); // eslint-disable-line react-hooks/exhaustive-deps
  const save = useMutation({
    mutationFn: () => api<BomTemplate>(isNew ? "/api/engineering/bom-templates" : `/api/engineering/bom-templates/${id}`, {
      method: isNew ? "POST" : "PUT", body: JSON.stringify({ ...f, process: f!.kind === "water" ? f!.process : null,
        min_capacity: f!.min_capacity || null, max_capacity: f!.max_capacity || null }) }),
    onSuccess: (t) => { qc.invalidateQueries({ queryKey: ["eng"] }); setError(null); if (isNew) navigate(`/app/engineering/templates/${t.id}`, { replace: true }); else setNotice("Template saved. Designs saved from now on use it; existing designs keep their lines."); },
    onError: (e) => { setNotice(null); setError(e instanceof ApiError ? e.message : "The template could not be saved."); },
  });
  if (!f || meta.isLoading || items.isLoading) return (q.error ? <LoadError message={(q.error as Error).message} /> : <Loading />);
  const water = f.kind === "water";
  const bases = Object.entries(meta.data?.bases ?? {}).filter(([k]) => (water ? k !== "per_set" : k === "fixed" || k === "per_set"));
  const set = (p: Partial<Form>) => { setNotice(null); setF({ ...f, ...p }); };
  const put = (i: number, p: Partial<Line>) => set({ lines: f.lines.map((l, j) => (j === i ? { ...l, ...p } : l)) });
  const unit = (code: string) => items.data?.find((x) => x.code === code)?.unit ?? "";
  const ro = !canManage;
  return (
    <div className="page">
      <nav className="crumbs" aria-label="Breadcrumb"><Link to="/app/engineering/templates">Templates</Link> / {isNew ? "New" : f.name}</nav>
      <div className="page-head">
        <div><h1>{isNew ? `New ${KIND_LABEL[f.kind].toLowerCase()} template` : f.name}</h1><p>{KIND_LABEL[f.kind]}{water && f.process ? `: ${meta.data?.processes[f.process]}` : ""}</p></div>
        {canManage && <div className="head-actions"><button className="btn btn-primary" disabled={save.isPending} onClick={() => save.mutate()}>{isNew ? "Create template" : "Save template"}</button></div>}
      </div>
      {notice && <div className="notice" role="status"><CheckIcon />{notice}<button className="link-btn" onClick={() => setNotice(null)}>Dismiss</button></div>}
      {error && <div className="form-error" role="alert" style={{ marginBottom: 16 }}>{error}</div>}
      <section className="panel" aria-labelledby="te-h">
        <div className="panel-head"><h2 id="te-h">Template</h2></div>
        <div className="panel-body">
          <fieldset className="form-grid form-grid-3" disabled={ro}>
            <label className="field field-wide"><span className="field-label">Name</span><input value={f.name} onChange={(e) => set({ name: e.target.value })} /></label>
            {water && <label className="field"><span className="field-label">Process</span>
              <select value={f.process} onChange={(e) => set({ process: e.target.value })}>
                {Object.entries(meta.data?.processes ?? {}).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select></label>}
            <label className="field"><span className="field-label">Smallest ({water ? "KLD" : "sets"})</span><input inputMode="decimal" value={f.min_capacity} onChange={(e) => set({ min_capacity: e.target.value })} /></label>
            <label className="field"><span className="field-label">Largest ({water ? "KLD" : "sets"})</span><input inputMode="decimal" value={f.max_capacity} onChange={(e) => set({ max_capacity: e.target.value })} /></label>
            <label className="field field-wide"><span className="field-label">Description</span><input value={f.description} onChange={(e) => set({ description: e.target.value })} placeholder="What the plant or panel includes" /></label>
            {!isNew && <label className="tick-row" style={{ alignSelf: "end", paddingBottom: 10 }}><input type="checkbox" checked={f.active} onChange={(e) => set({ active: e.target.checked })} /> In use for new designs</label>}
          </fieldset>
        </div>
      </section>
      <section className="panel" aria-labelledby="tl-h">
        <div className="panel-head"><h2 id="tl-h">Lines</h2><span className="aside">Items from the item master</span></div>
        <div className="panel-body">
          <div className="table-wrap">
            <table className="data order-lines tpl-lines">
              <thead><tr><th>Item</th><th>Quantity worked out</th><th className="r">Quantity</th><th>Round up</th><th>Note</th><th /></tr></thead>
              <tbody>{f.lines.map((l, i) => (
                <tr key={i}>
                  <td><select aria-label={`Line ${i + 1}: item`} value={l.item_code} disabled={ro} onChange={(e) => put(i, { item_code: e.target.value })}>
                    <option value="">Choose an item</option>
                    {items.data?.map((it) => <option key={it.code} value={it.code}>{it.name} ({it.code})</option>)}
                  </select></td>
                  <td><select aria-label={`Line ${i + 1}: basis`} value={l.basis} disabled={ro} onChange={(e) => put(i, { basis: e.target.value })}>
                    {bases.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></td>
                  <td className="r nowrap"><input className="num-in" inputMode="decimal" aria-label={`Line ${i + 1}: quantity`} value={l.qty} disabled={ro}
                                                  onChange={(e) => put(i, { qty: e.target.value })} /> <span className="muted">{unit(l.item_code)}</span></td>
                  <td><input type="checkbox" aria-label={`Line ${i + 1}: round up to whole units`} checked={l.round_up} disabled={ro} onChange={(e) => put(i, { round_up: e.target.checked })} /></td>
                  <td><input className="full" aria-label={`Line ${i + 1}: note`} value={l.note} disabled={ro} onChange={(e) => put(i, { note: e.target.value })} /></td>
                  <td>{!ro && f.lines.length > 1 && <button type="button" className="link-btn" onClick={() => set({ lines: f.lines.filter((_, j) => j !== i) })}>Remove</button>}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          {!ro && <button type="button" className="btn btn-small btn-ghost" style={{ marginTop: 10 }}
                          onClick={() => set({ lines: [...f.lines, { item_code: "", basis: water ? "fixed" : "per_set", qty: "1", round_up: true, note: "" }] })}>Add a line</button>}
          <p className="fine">For example, membranes at 1 per m³/h of flow, rounded up; MBBR media at 0.12 m³ per kg a day of BOD; erection at 1 per KLD.</p>
        </div>
      </section>
    </div>
  );
}
