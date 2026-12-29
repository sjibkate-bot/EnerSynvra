import { matches, useListQuery } from "../../components/ListTools";
import { useMemo, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Dialog } from "../../components/Dialog";
import { ApiError, api, download, session } from "../../lib/api";
import { allows, useMe } from "../../lib/access";
import { ago, date, inr, inr2 } from "../../lib/format";
import { ItemCategory, ItemMaster as IM, ItemType, MasterItem, useItemMaster, useMasterItem } from "../../lib/supply";
import { LoadError, Loading } from "../Dashboard";
import { Notice, ProcurementShell, errorText } from "./ProcurementPages";

const FIELD_LABELS: Record<string, string> = {
  name: "Name", description: "Description", spec: "Specification", category: "Category", item_type: "Type", unit: "Unit",
  purchase_unit: "Purchase unit", purchase_factor: "Units per purchase unit", hsn: "HSN or SAC", gst_rate: "GST %",
  unit_cost: "Standard cost", serial_tracked: "Serial numbers", reorder_level: "Reorder level", lead_time_days: "Lead time (days)",
  makes: "Approved makes", make: "Make", watt_peak: "Watt peak", ac_kw: "AC kW", area_m2: "Area (m²)",
};

export function ProcurementItems() {
  const me = useMe().data;
  const [retired, setRetired] = useState(false);
  const q = useItemMaster(retired);
  const [industry, setIndustry] = useState("all");
  const [category, setCategory] = useState("");
  const [search, setSearch] = useListQuery();
  const [modal, setModal] = useState<"new" | "category" | "import" | { edit: MasterItem } | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const rows = useMemo(() => {
    return (q.data?.items ?? []).filter((i) => (industry === "all" || i.industry === industry) && (!category || i.category === category)
      && matches(search, i.code, i.name, i.hsn, ...i.makes));
  }, [q.data, industry, category, search]);
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const m = q.data;
  const canEdit = allows(me, "supply", "edit");
  const low = m.items.filter((i) => i.below_reorder).length;
  return (
    <ProcurementShell title="Procurement" summary="Every item the company buys: tax, units, makes, how it is accounted for, and what it last cost."
      action={canEdit ? <><button className="btn btn-ghost" onClick={() => setModal("import")}>Import from Excel</button>
        <button className="btn btn-primary" onClick={() => setModal("new")}>Add item</button></> : undefined}>
      <Notice text={notice} onClose={() => setNotice(null)} />
      <section className="panel" aria-labelledby="im-h">
        <div className="panel-head">
          <h2 id="im-h">Items</h2>
          <span className="aside">{rows.length} of {m.items.length}{low ? ` · ${low} below reorder level` : ""}</span>
        </div>
        <div className="panel-body">
          <div className="filter-row">
            <div className="segmented seg-small" role="radiogroup" aria-label="Business">
              {[["all", "All"], ...Object.entries(m.industries)].map(([k, l]) => (
                <label key={k} className={industry === k ? "on" : ""}>
                  <input type="radio" name="industry" checked={industry === k} onChange={() => { setIndustry(k); setCategory(""); }} />{l}
                </label>
              ))}
            </div>
            <select aria-label="Category" value={category} onChange={(e) => setCategory(e.target.value)}>
              <option value="">All categories</option>
              {m.categories.filter((c) => industry === "all" || c.industry === industry).map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
            </select>
            <input type="search" aria-label="Search items" placeholder="Code, name, HSN or make" value={search} onChange={(e) => setSearch(e.target.value)} />
            <label className="tick-row"><input type="checkbox" checked={retired} onChange={(e) => setRetired(e.target.checked)} /><span>Show retired</span></label>
            <span className="filter-end">
              {canEdit && <button className="link-btn" onClick={() => setModal("category")}>Add a category</button>}
              <button className="link-btn" onClick={() => download("/api/supply/item-master-export", "Items.xlsx").catch((e) => setNotice(e.message))}>Export to Excel</button>
            </span>
          </div>
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>Item</th><th>Category</th><th>Type</th><th>HSN</th><th className="r">GST</th><th className="r">Standard cost</th><th className="r">In store</th><th className="r">Last bought</th></tr></thead>
              <tbody>
                {rows.map((i) => (
                  <tr key={i.code} className={i.active ? undefined : "row-off"}>
                    <td><button className="link-btn strong" onClick={() => setOpen(i.code)}>{i.code}</button><span className="sub">{i.name}{i.active ? "" : " · retired"}</span></td>
                    <td>{i.category_label}<span className="sub">{i.industry_label}</span></td>
                    <td>{i.type_label}{i.serial_tracked && <span className="sub">Serial numbers</span>}</td>
                    <td className="num">{i.hsn || <span className="bad-text">Missing</span>}</td>
                    <td className="r num">{i.gst_rate}%</td>
                    <td className="r num nowrap">{inr(i.unit_cost)}<span className="sub">per {i.unit}</span></td>
                    <td className={`r num${i.below_reorder ? " bad-text" : ""}`}>{i.item_type === "stock" ? (Number(i.in_store) || i.below_reorder ? i.in_store : "–") : <span className="muted">n/a</span>}
                      {i.below_reorder && <span className="sub">Reorder at {i.reorder_level}</span>}</td>
                    <td className="r num">{i.last_rates[0] ? <>{inr2(i.last_rates[0].rate)}<span className="sub">{i.last_rates[0].vendor}</span></> : "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {rows.length === 0 && <p className="empty">No items match.</p>}
          </div>
        </div>
      </section>
      {open && <ItemDetail code={open} master={m} canEdit={canEdit} onClose={() => setOpen(null)}
                           onEdit={(edit) => { setOpen(null); setModal({ edit }); }} onMessage={setNotice} />}
      {modal === "new" && <ItemDialog master={m} item={null} onClose={() => setModal(null)} onDone={(i) => { setModal(null); setNotice(`${i.code} added.`); setOpen(i.code); }} />}
      {modal && typeof modal === "object" && <ItemDialog master={m} item={modal.edit} onClose={() => setModal(null)} onDone={(i) => { setModal(null); setNotice(`${i.code} saved.`); setOpen(i.code); }} />}
      {modal === "category" && <CategoryDialog master={m} onClose={() => setModal(null)} onDone={(c) => { setModal(null); setNotice(`Category ${c.label} added.`); }} />}
      {modal === "import" && <ImportDialog onClose={() => setModal(null)} onDone={(t) => { setModal(null); setNotice(t); }} />}
    </ProcurementShell>
  );
}

function ItemDetail({ code, master, canEdit, onClose, onEdit, onMessage }: {
  code: string; master: IM; canEdit: boolean; onClose: () => void; onEdit: (i: MasterItem) => void; onMessage: (m: string) => void;
}) {
  const q = useMasterItem(code);
  const qc = useQueryClient();
  const toggle = useMutation({
    mutationFn: (active: boolean) => api<MasterItem>(`/api/supply/item-master/${encodeURIComponent(code)}/${active ? "restore" : "retire"}`, { method: "POST" }),
    onSuccess: (i) => { qc.invalidateQueries({ queryKey: ["supply"] }); onMessage(i.active ? `${code} is back in use.` : `${code} retired. It stays on past orders and designs.`); onClose(); },
  });
  const i = q.data;
  return (
    <Dialog title={i ? `${i.code}: ${i.name}` : code} onClose={onClose} wide>
      {!i ? <Loading /> : (
        <>
          <dl className="kv">
            <dt>Category</dt><dd>{i.category_label} <span className="muted">({i.industry_label})</span></dd>
            <dt>Type</dt><dd>{i.type_label}<span className="sub">{master.type_help[i.item_type]}</span></dd>
            <dt>Tax</dt><dd>HSN or SAC {i.hsn || <span className="bad-text">missing</span>} · GST {i.gst_rate}%</dd>
            <dt>Units</dt><dd>Counted in {i.unit}{i.purchase_unit && Number(i.purchase_factor) !== 1 ? `; bought by the ${i.purchase_unit} of ${i.purchase_factor} ${i.unit}` : ""}</dd>
            <dt>Standard cost</dt><dd>{inr2(i.unit_cost)} per {i.unit}<span className="sub">The budget rate on new materials lists.</span></dd>
            {i.item_type === "stock" && <><dt>Stock</dt><dd>{i.in_store} {i.unit} in store{Number(i.reorder_level) ? `, reorder at ${i.reorder_level}` : ""}{i.serial_tracked ? " · serial numbers on receipt" : ""}</dd></>}
            <dt>Lead time</dt><dd>{i.lead_time_days ? `${i.lead_time_days} days` : <span className="muted">Not set</span>}</dd>
            {i.category === "module" && <><dt>ALMM and DCR</dt><dd>{i.almm_model || <span className="muted">No ALMM model</span>}{i.almm_manufacturer && ` · ${i.almm_manufacturer}`}
              {" · "}{i.dcr ? <span className="pill pill-good">DCR</span> : <span className="muted">Not DCR</span>}</dd></>}
            {(i.warranty_product_years > 0 || i.warranty_performance_years > 0) && <><dt>Warranty</dt><dd>{i.warranty_product_years ? `${i.warranty_product_years} years product` : ""}
              {i.warranty_performance_years ? `${i.warranty_product_years ? ", " : ""}${i.warranty_performance_years} years performance` : ""}<span className="sub">From commissioning</span></dd></>}
            <dt>Approved makes</dt><dd>{i.makes.length ? i.makes.join(", ") : <span className="muted">Any make</span>}</dd>
            {i.description && <><dt>Description</dt><dd>{i.description}</dd></>}
            {i.spec && <><dt>Specification</dt><dd className="pre">{i.spec}</dd></>}
          </dl>
          <h3 className="vd-section">Last purchase rates</h3>
          {i.last_rates.length === 0 ? <p className="muted">Not bought on an approved order yet.</p> : (
            <ul className="change-list">{i.last_rates.map((r) => <li key={r.order}>{inr2(r.rate)} from {r.vendor} on {r.order}{r.on ? `, ${date(r.on)}` : ""}</li>)}</ul>
          )}
          <h3 className="vd-section">Changes</h3>
          <ul className="change-list">
            {(i.changes ?? []).map((c, n) => (
              <li key={n}><strong>{c.action[0].toUpperCase() + c.action.slice(1)}</strong> by {c.by}, {ago(c.at)}
                {Object.keys(c.changes).length > 0 && c.action === "changed" && (
                  <span className="muted">: {Object.entries(c.changes).map(([k, [a, b]]) => `${FIELD_LABELS[k] ?? k} ${fmt(a)} → ${fmt(b)}`).join("; ")}</span>
                )}</li>
            ))}
          </ul>
          {canEdit && (
            <div className="form-actions">
              {i.active && <button className="btn btn-primary" onClick={() => onEdit(i)}>Edit item</button>}
              <button className="btn btn-ghost" disabled={toggle.isPending} onClick={() => toggle.mutate(!i.active)}>{i.active ? "Retire" : "Bring back into use"}</button>
            </div>
          )}
        </>
      )}
    </Dialog>
  );
}

function fmt(v: unknown): string {
  if (v === null || v === undefined || v === "") return "(none)";
  if (Array.isArray(v)) return v.length ? v.join(", ") : "(none)";
  if (typeof v === "boolean") return v ? "yes" : "no";
  return String(v);
}

function ItemDialog({ master, item, onClose, onDone }: { master: IM; item: MasterItem | null; onClose: () => void; onDone: (i: MasterItem) => void }) {
  const qc = useQueryClient();
  const [f, setF] = useState({
    code: item?.code ?? "", name: item?.name ?? "", description: item?.description ?? "", spec: item?.spec ?? "",
    category: item?.category ?? "", item_type: (item?.item_type ?? "stock") as ItemType, unit: item?.unit ?? "nos",
    purchase_unit: item?.purchase_unit ?? "", purchase_factor: item?.purchase_factor ?? "1", hsn: item?.hsn ?? "",
    gst_rate: item?.gst_rate ?? "18", unit_cost: item?.unit_cost ?? "", serial_tracked: item?.serial_tracked ?? false,
    reorder_level: item?.reorder_level ?? "0", lead_time_days: String(item?.lead_time_days ?? 0), makes: (item?.makes ?? []).join(", "),
    watt_peak: String(item?.watt_peak ?? 0), ac_kw: item?.ac_kw ?? "0", area_m2: item?.area_m2 ?? "0",
    almm_model: item?.almm_model ?? "", almm_manufacturer: item?.almm_manufacturer ?? "", dcr: item?.dcr ?? false,
    warranty_product_years: String(item?.warranty_product_years ?? 0), warranty_performance_years: String(item?.warranty_performance_years ?? 0),
  });
  const [error, setError] = useState<string | null>(null);
  const cats = master.categories;
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => setF({ ...f, [k]: e.target.value });
  const pickCategory = (key: string) => {
    const c = cats.find((x) => x.key === key);
    setF({ ...f, category: key, ...(item || !c ? {} : { item_type: c.default_type, serial_tracked: c.serial_default }) });
  };
  const m = useMutation({
    mutationFn: () => api<MasterItem>(item ? `/api/supply/item-master/${encodeURIComponent(item.code)}` : "/api/supply/item-master", {
      method: item ? "PUT" : "POST", body: JSON.stringify(f) }),
    onSuccess: (i) => { qc.invalidateQueries({ queryKey: ["supply"] }); onDone(i); },
    onError: (e) => setError(errorText(e)),
  });
  const Field = ({ k, label, req, hint, ...rest }: { k: keyof typeof f; label: string; req?: boolean; hint?: string } & React.InputHTMLAttributes<HTMLInputElement>) => (
    <label className="field"><span className="field-label">{label}{req && <span className="req" aria-label="required"> *</span>}</span>
      <input value={String(f[k])} onChange={set(k)} {...rest} />{hint && <span className="field-hint">{hint}</span>}</label>
  );
  const grouped = Object.entries(master.industries).map(([k, l]) => [l, cats.filter((c) => c.industry === k)] as const);
  return (
    <Dialog title={item ? `Edit ${item.code}` : "Add an item"} onClose={onClose} wide>
      <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
        <div className="form-grid">
          {Field({ k: "code", label: "Item code", req: true, disabled: !!item, hint: item ? "Codes do not change." : "Letters, digits, - _ / ." })}
          {Field({ k: "name", label: "Name", req: true })}
          <label className="field"><span className="field-label">Category<span className="req" aria-label="required"> *</span></span>
            <select value={f.category} onChange={(e) => pickCategory(e.target.value)} disabled={!!item?.in_use}>
              <option value="">Choose…</option>
              {grouped.map(([label, list]) => list.length > 0 && <optgroup key={label} label={label}>{list.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}</optgroup>)}
            </select>
            {item?.in_use && <span className="field-hint">Fixed: the item is on materials lists or orders.</span>}</label>
          <label className="field"><span className="field-label">Type</span>
            <select value={f.item_type} onChange={(e) => setF({ ...f, item_type: e.target.value as ItemType })}>
              {Object.entries(master.types).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
            </select><span className="field-hint">{master.type_help[f.item_type]}</span></label>
          <label className="field field-wide"><span className="field-label">Description</span><input value={f.description} onChange={set("description")} /></label>
        </div>
        <h3 className="vd-section">Tax and cost</h3>
        <div className="form-grid">
          {Field({ k: "hsn", label: f.item_type === "service" ? "SAC code" : "HSN code", inputMode: "numeric", hint: "4, 6 or 8 digits. Printed on orders." })}
          <label className="field"><span className="field-label">GST rate</span>
            <select value={f.gst_rate} onChange={set("gst_rate")}>{master.gst_rates.map((r) => <option key={r} value={r}>{r}%</option>)}</select>
            <span className="field-hint">Orders and bills use this rate for the line.</span></label>
          {Field({ k: "unit", label: "Unit", req: true, hint: "What it is counted in: nos, m, kg, set" })}
          {Field({ k: "unit_cost", label: "Standard cost per unit", inputMode: "decimal", hint: "The budget rate on new materials lists." })}
          {f.item_type !== "service" && Field({ k: "purchase_unit", label: "Purchase unit", hint: "If bought in packs, e.g. drum, box" })}
          {f.item_type !== "service" && f.purchase_unit && Field({ k: "purchase_factor", label: `${f.unit} per ${f.purchase_unit}`, inputMode: "decimal" })}
        </div>
        <h3 className="vd-section">Buying and stock</h3>
        <div className="form-grid">
          {Field({ k: "lead_time_days", label: "Lead time (days)", inputMode: "numeric", hint: "Default when the vendor has none" })}
          <label className="field field-wide"><span className="field-label">Approved makes</span>
            <input value={f.makes} onChange={set("makes")} placeholder="Any make" />
            <span className="field-hint">Separate with commas. Orders must use one of these, and the vendor must be approved for it too.</span></label>
          {f.item_type === "stock" && Field({ k: "reorder_level", label: "Reorder level", inputMode: "decimal", hint: "Flag when store stock falls below" })}
          {f.item_type === "stock" && (
            <label className="tick-row field-wide"><input type="checkbox" checked={f.serial_tracked} onChange={(e) => setF({ ...f, serial_tracked: e.target.checked })} />
              <span>Serial numbers on receipt<span className="sub">Each unit's serial number is entered when goods are received.</span></span></label>
          )}
        </div>
        {(f.category === "module" || f.category === "inverter") && (
          <>
            <h3 className="vd-section">For designs</h3>
            <div className="form-grid">
              {f.category === "module" && Field({ k: "watt_peak", label: "Watt peak", inputMode: "numeric" })}
              {f.category === "module" && Field({ k: "area_m2", label: "Area (m²)", inputMode: "decimal" })}
              {f.category === "inverter" && Field({ k: "ac_kw", label: "AC output (kW)", inputMode: "decimal" })}
            </div>
            {f.category === "module" && (
              <>
                <h3 className="vd-section">ALMM and DCR</h3>
                <div className="form-grid">
                  {Field({ k: "almm_model", label: "ALMM model number", hint: "As listed on ALMM List-I" })}
                  {Field({ k: "almm_manufacturer", label: "ALMM manufacturer" })}
                  <label className="tick-row field-wide"><input type="checkbox" checked={f.dcr} onChange={(e) => setF({ ...f, dcr: e.target.checked })} />
                    <span>DCR panel<span className="sub">Made with cells from ALMM List-II. Only DCR panels can go to net-metering, open access and PM Surya Ghar projects. Tick it only when the maker's DCR declaration covers this model.</span></span></label>
                </div>
              </>
            )}
          </>
        )}
        {f.item_type !== "service" && (
          <>
            <h3 className="vd-section">Maker's warranty</h3>
            <div className="form-grid">
              {Field({ k: "warranty_product_years", label: "Product warranty (years)", inputMode: "numeric", hint: "From the project's commissioning date" })}
              {f.category === "module" && Field({ k: "warranty_performance_years", label: "Performance warranty (years)", inputMode: "numeric" })}
            </div>
          </>
        )}
        <label className="field"><span className="field-label">Specification</span>
          <textarea rows={3} value={f.spec} onChange={set("spec")} placeholder="Technical details Purchase and the store need" /></label>
        {item && <p className="field-hint">Every change is logged with your name.</p>}
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending}>{item ? "Save item" : "Add item"}</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

function CategoryDialog({ master, onClose, onDone }: { master: IM; onClose: () => void; onDone: (c: ItemCategory) => void }) {
  const qc = useQueryClient();
  const [f, setF] = useState({ label: "", industry: "water", default_type: "stock" as ItemType, serial_default: false });
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<ItemCategory>("/api/supply/item-categories", { method: "POST", body: JSON.stringify(f) }),
    onSuccess: (c) => { qc.invalidateQueries({ queryKey: ["supply"] }); onDone(c); },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title="Add a category" onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
        <label className="field"><span className="field-label">Name<span className="req" aria-label="required"> *</span></span>
          <input value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} placeholder="For example UV systems" /></label>
        <div className="form-grid">
          <label className="field"><span className="field-label">Business</span>
            <select value={f.industry} onChange={(e) => setF({ ...f, industry: e.target.value })}>
              {Object.entries(master.industries).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
          <label className="field"><span className="field-label">Usual type</span>
            <select value={f.default_type} onChange={(e) => setF({ ...f, default_type: e.target.value as ItemType })}>
              {Object.entries(master.types).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        </div>
        <label className="tick-row"><input type="checkbox" checked={f.serial_default} onChange={(e) => setF({ ...f, serial_default: e.target.checked })} />
          <span>Usually serial numbered</span></label>
        <p className="field-hint">Standard categories ({master.categories.filter((c) => c.standard).length}) cover solar, water treatment and control panels; add your own for anything else.</p>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending}>Add category</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

type ImportResult = { rows: { row: number; code: string; action: string }[]; problems: { row: number; code: string; problem: string }[]; applied: boolean; creates: number; updates: number };

function ImportDialog({ onClose, onDone }: { onClose: () => void; onDone: (t: string) => void }) {
  const qc = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function send(apply: boolean) {
    if (!file) return;
    setBusy(true); setError(null);
    const body = new FormData();
    body.append("file", file);
    try {
      const res = await fetch(`/api/supply/item-master-import${apply ? "?apply=true" : ""}`, { method: "POST", body, headers: { Authorization: `Bearer ${session.token() ?? ""}` } });
      const json = await res.json();
      if (!res.ok) throw new ApiError(res.status, typeof json.detail === "string" ? json.detail : "The import failed.");
      if (apply) { qc.invalidateQueries({ queryKey: ["supply"] }); onDone(`Imported: ${json.creates} new items, ${json.updates} updated.`); }
      else setResult(json);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog title="Import items from Excel" onClose={onClose} wide>
      <p className="muted">One row per item. New codes are added; existing codes are updated, and each change is logged. The file is checked first, and nothing is saved while any row has a problem.</p>
      <p><button className="link-btn" onClick={() => download("/api/supply/item-master-template", "Item import template.xlsx").catch((e) => setError(e.message))}>Download the template</button>
        <span className="muted"> or export the current items and edit them.</span></p>
      <input ref={input} type="file" accept=".xlsx,.csv" hidden onChange={(e) => { setFile(e.target.files?.[0] ?? null); setResult(null); }} aria-label="Choose a file to import" />
      <div className="form-actions" style={{ marginTop: 0 }}>
        <button className="btn btn-ghost" onClick={() => input.current?.click()}>{file ? file.name : "Choose a file"}</button>
        <button className="btn btn-primary" disabled={!file || busy} onClick={() => send(false)}>Check the file</button>
      </div>
      {result && (
        <div style={{ marginTop: 14 }}>
          <p><strong>{result.creates} new items, {result.updates} updates.</strong>{result.problems.length ? <span className="bad-text"> {result.problems.length} rows have problems:</span> : " No problems found."}</p>
          {result.problems.length > 0 && <ul className="change-list">{result.problems.map((p) => <li key={p.row}>Row {p.row} ({p.code}): {p.problem}</li>)}</ul>}
          {result.problems.length === 0 && result.rows.length > 0 && <button className="btn btn-primary" disabled={busy} onClick={() => send(true)}>Import {result.rows.length} rows</button>}
        </div>
      )}
      {error && <div className="form-error" role="alert">{error}</div>}
    </Dialog>
  );
}
