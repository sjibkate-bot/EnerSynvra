import { useEffect, useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { DocFooter, DocHeader, DocumentPage, useLetterhead } from "../../components/Letterhead";
import { FilterSelect, ListTools, matches, useListQuery } from "../../components/ListTools";
import { ApiError, api, session } from "../../lib/api";
import { allows, useMe } from "../../lib/access";
import { date, inr, inr2 } from "../../lib/format";
import { Challan, ChallanSettings, EWB_PILL, useChallan, useChallans, useSiteAddress } from "../../lib/supply";
import { LoadError, Loading } from "../Dashboard";
import { Notice, ProcurementShell, errorText } from "./ProcurementPages";

function useRefresh() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ["supply"] });
}

async function downloadPost(path: string, body: object, name: string) {
  const res = await fetch(path, { method: "POST", body: JSON.stringify(body),
    headers: { Authorization: `Bearer ${session.token() ?? ""}`, "Content-Type": "application/json" } });
  if (!res.ok) {
    const j = await res.json().catch(() => ({}));
    throw new ApiError(res.status, typeof j.detail === "string" ? j.detail : "The download failed. Try again.");
  }
  const url = URL.createObjectURL(await res.blob());
  Object.assign(document.createElement("a"), { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** "Make challan" or the challan's number, next to an issue, a return or a transfer. */
export function ChallanLink({ kind, refId, existing, canMake }: { kind: Challan["kind"]; refId: string; existing?: { id: string; number: string }; canMake: boolean }) {
  const nav = useNavigate();
  const refresh = useRefresh();
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<Challan>("/api/supply/challans", { method: "POST", body: JSON.stringify({ kind, ref_id: refId }) }),
    onSuccess: (c) => { refresh(); nav(`/app/procurement/challans/${c.id}`); },
    onError: (e) => setError(errorText(e)),
  });
  if (existing) return <Link to={`/app/procurement/challans/${existing.id}`}>Challan {existing.number}</Link>;
  if (!canMake) return null;
  return <>{" "}<button className="link-btn" disabled={m.isPending} onClick={() => { setError(null); m.mutate(); }}>Make delivery challan</button>
    {error && <span className="bad-text"> {error}</span>}</>;
}

// ---- list and settings ------------------------------------------------------------------------------------------

export function ChallansPage() {
  const q = useChallans();
  const me = useMe().data;
  const [search, setSearch] = useListQuery();
  const [status, setStatus] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const { challans, settings } = q.data;
  const team = allows(me, "supply", "edit") || allows(me, "projects", "edit");
  const rows = challans.filter((c) => (!status || c.ewb_status === status) && matches(search, c.number, c.ref_number, c.project, c.vehicle_no, c.ewb_no ?? "",
    c.from.label, c.to.label, ...c.lines.map((l) => l.name)));
  const pickable = (c: Challan) => !c.ewb_no && c.ready_for_portal && c.ewb_required;
  const setUp = !!settings.pin;
  return (
    <ProcurementShell title="Procurement" summary="Delivery challans for material going to sites, back to the store and between sites, with the e-way bill when the value needs one.">
      <Notice text={notice} onClose={() => setNotice(null)} />
      {(!setUp || editing) && allows(me, "supply", "edit") ? (
        <StoreSettings s={settings} onDone={(m) => { setEditing(false); setNotice(m); }} onCancel={setUp ? () => setEditing(false) : undefined} />
      ) : (
        <section className="panel"><div className="panel-head"><h2>Sent from</h2>
          {allows(me, "supply", "edit") && <button className="link-btn" onClick={() => setEditing(true)}>Change</button>}</div>
          <div className="panel-body"><p>{settings.legal_name} · GSTIN {settings.gstin || <span className="bad-text">missing</span>}<span className="sub">
            {setUp ? `${settings.address.split("\n").join(", ")}, ${settings.place} ${settings.pin}, ${settings.state}` : "The store's address is not set yet."}</span></p>
            <p className="muted">E-way bill needed above {inr(settings.intra_state_limit)} within {settings.state}, and above ₹50,000 between states.</p></div>
        </section>
      )}
      <ListTools q={search} setQ={setSearch} placeholder="Search challan, project, vehicle, e-way bill or item" shown={rows.length} total={challans.length}
                 noun="challans" filtered={!!status} onClear={() => setStatus("")}>
        <FilterSelect label="E-way bill" all="All challans" value={status} onChange={setStatus} options={[
          ["to_generate", "E-way bill needed"], ["generated", "E-way bill generated"], ["expired", "Validity over"], ["not_needed", "No e-way bill needed"]]} />
      </ListTools>
      {team && rows.some(pickable) && (
        <div className="scan-bar">
          <span>{picked.length ? `${picked.length} chosen` : "Tick the challans that are ready, then download one file for the e-way bill portal's bulk upload."}</span>
          <button className="btn btn-primary" disabled={!picked.length} onClick={() => { setError(null); downloadPost("/api/supply/challans/ewb-file", { ids: picked },
            "e-way bills.json").then(() => setNotice("File downloaded. Upload it on the e-way bill portal under Bulk generation, then record each e-way bill number here.")).catch((e) => setError(e.message)); }}>
            Download the e-way bill file</button>
        </div>)}
      {error && <div className="form-error" role="alert">{error}</div>}
      <section className="panel"><div className="panel-body table-wrap">
        {rows.length === 0 ? <p className="empty">{search || status ? "No challans match." : "No challans yet. Make one from an issue on the Stock page, or from a return or transfer on a site's page."}</p> : (
          <table className="data">
            <thead><tr>{team && <th><span className="sr-only">Choose</span></th>}<th>Challan</th><th>From → to</th><th>Items</th><th className="r">Value</th><th>Vehicle</th><th>E-way bill</th></tr></thead>
            <tbody>{rows.map((c) => (
              <tr key={c.id}>
                {team && <td>{pickable(c) && <input type="checkbox" aria-label={`Choose ${c.number}`} checked={picked.includes(c.id)}
                                                     onChange={(e) => setPicked(e.target.checked ? [...picked, c.id] : picked.filter((x) => x !== c.id))} />}</td>}
                <td className="nowrap"><Link to={`/app/procurement/challans/${c.id}`}><strong>{c.number}</strong></Link><span className="sub">{date(c.challan_date)} · {c.ref_number}</span></td>
                <td>{c.from.label} → {c.to.label}{c.inter_state && <span className="sub">Between states</span>}</td>
                <td>{c.lines.map((l) => `${l.name}: ${l.qty} ${l.unit}`).join("; ")}</td>
                <td className="r num">{inr(c.consignment_value)}</td>
                <td className="nowrap">{c.vehicle_no || <span className="muted">–</span>}</td>
                <td><span className={EWB_PILL[c.ewb_status]}>{c.ewb_status_label}</span>
                  {c.ewb_no && <span className="sub">{c.ewb_no}{c.ewb_valid_until && ` · until ${date(c.ewb_valid_until)}`}</span>}
                  {!c.ewb_no && c.ewb_required && c.missing.length > 0 && <span className="sub bad-text">Needs {c.missing.join(", ")}</span>}</td>
              </tr>
            ))}</tbody>
          </table>)}
      </div></section>
    </ProcurementShell>
  );
}

function StoreSettings({ s, onDone, onCancel }: { s: ChallanSettings; onDone: (m: string) => void; onCancel?: () => void }) {
  const refresh = useRefresh();
  const [f, setF] = useState({ address: s.address, place: s.place, pin: s.pin, intra_state_limit: s.intra_state_limit });
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api("/api/supply/challans/settings", { method: "PUT", body: JSON.stringify(f) }),
    onSuccess: () => { refresh(); onDone("Store details saved. They go on every challan."); },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <section className="panel"><div className="panel-head"><h2>The store, as it appears on challans</h2></div>
      <div className="panel-body">
        <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
          <label className="field"><span className="field-label">Address</span><textarea rows={2} value={f.address} onChange={(e) => setF({ ...f, address: e.target.value })} /></label>
          <div className="form-row">
            <label className="field"><span className="field-label">Town or city</span><input value={f.place} onChange={(e) => setF({ ...f, place: e.target.value })} /></label>
            <label className="field"><span className="field-label">PIN code</span><input inputMode="numeric" maxLength={6} value={f.pin} onChange={(e) => setF({ ...f, pin: e.target.value })} /></label>
            <label className="field"><span className="field-label">E-way bill limit within {s.state} (₹)</span>
              <input inputMode="numeric" value={f.intra_state_limit} onChange={(e) => setF({ ...f, intra_state_limit: e.target.value })} />
              <span className="field-hint">₹50,000 in most states; some set ₹1 lakh. Check your state's notification.</span></label>
          </div>
          <p className="muted">Company: {s.legal_name}, GSTIN {s.gstin || "not set (Settings → Company)"}, {s.state}.</p>
          {error && <div className="form-error" role="alert">{error}</div>}
          <div className="form-actions"><button className="btn btn-primary" type="submit" disabled={m.isPending}>Save</button>
            {onCancel && <button className="btn btn-ghost" type="button" onClick={onCancel}>Cancel</button>}</div>
        </form>
      </div>
    </section>
  );
}

/** The site's address on its own page: needed for challans and the e-way bill. */
export function SiteAddressPanel({ code, team }: { code: string; team: boolean }) {
  const q = useSiteAddress(code);
  const refresh = useRefresh();
  const [open, setOpen] = useState(false);
  const [f, setF] = useState<{ site_address: string; site_pin: string; site_distance_km: string; site_state: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api(`/api/supply/projects/${code}/site-address`, { method: "PUT", body: JSON.stringify(f) }),
    onSuccess: () => { refresh(); setOpen(false); },
    onError: (e) => setError(errorText(e)),
  });
  if (!q.data) return null;
  const d = q.data;
  const complete = !!(d.site_address && d.site_pin && d.site_state);
  return (
    <section className="panel"><div className="panel-head"><h2>Site address for challans</h2>
      {team && !open && <button className="link-btn" onClick={() => { setF({ site_address: d.site_address, site_pin: d.site_pin, site_distance_km: String(d.site_distance_km ?? ""), site_state: d.site_state ?? "" }); setOpen(true); }}>
        {complete ? "Change" : "Add"}</button>}</div>
      <div className="panel-body">
        {!open ? (complete ? <p>{d.site_address.split("\n").join(", ")}, {d.city} {d.site_pin}, {d.site_state}{d.site_distance_km ? ` · ${d.site_distance_km} km from the store` : ""}</p>
          : <p className="muted">Add the site's address and PIN code: every delivery challan and e-way bill to or from this site needs them.</p>) : f && (
          <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
            <label className="field"><span className="field-label">Site address</span><textarea rows={2} value={f.site_address} onChange={(e) => setF({ ...f, site_address: e.target.value })} /></label>
            <div className="form-row">
              <label className="field"><span className="field-label">PIN code</span><input inputMode="numeric" maxLength={6} value={f.site_pin} onChange={(e) => setF({ ...f, site_pin: e.target.value })} /></label>
              <label className="field"><span className="field-label">State</span>
                <select value={f.site_state} onChange={(e) => setF({ ...f, site_state: e.target.value })}><option value="">Choose…</option>
                  {d.states.map((x) => <option key={x} value={x}>{x}</option>)}</select></label>
              <label className="field"><span className="field-label">Road distance from the store (km)</span>
                <input inputMode="numeric" value={f.site_distance_km} onChange={(e) => setF({ ...f, site_distance_km: e.target.value })} />
                <span className="field-hint">Decides how long the e-way bill is valid.</span></label>
            </div>
            {error && <div className="form-error" role="alert">{error}</div>}
            <div className="form-actions"><button className="btn btn-primary" type="submit" disabled={m.isPending}>Save</button>
              <button className="btn btn-ghost" type="button" onClick={() => setOpen(false)}>Cancel</button></div>
          </form>)}
      </div>
    </section>
  );
}

// ---- one challan ------------------------------------------------------------------------------------------------

export function ChallanPage() {
  const { id = "" } = useParams();
  const q = useChallan(id);
  const me = useMe().data;
  const [notice, setNotice] = useState<string | null>(null);
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const c = q.data;
  const team = allows(me, "supply", "edit") || allows(me, "projects", "edit");
  return (
    <ProcurementShell title={`Delivery challan ${c.number}`} summary={`${c.kind_label}: ${c.from.label} to ${c.to.label}, for ${c.ref_number}, dated ${date(c.challan_date)}.`}
                      action={<a className="btn btn-primary" href={`/delivery-challan/${c.id}`} target="_blank" rel="noreferrer">Print the challan</a>}>
      <Notice text={notice} onClose={() => setNotice(null)} />
      <section className="panel"><div className="panel-head"><h2>What is moving</h2><span className={EWB_PILL[c.ewb_status]}>{c.ewb_status_label}</span></div>
        <div className="panel-body">
          <div className="pp-parties-app">
            <div><span className="sub">From</span><strong>{c.from.label}</strong><span className="sub">{c.from.address.split("\n").join(", ")}, {c.from.place} {c.from.pin}, {c.from.state}</span></div>
            <div><span className="sub">To</span><strong>{c.to.label}</strong><span className="sub">{c.to.address.split("\n").join(", ")}, {c.to.place} {c.to.pin}, {c.to.state}</span></div>
          </div>
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Item</th><th>HSN</th><th className="r">Quantity</th><th className="r">Value</th></tr></thead>
            <tbody>{c.lines.map((l, i) => <tr key={i}><td>{l.name}{l.serials.length > 0 && <span className="sub serial-list">Serials: {l.serials.join(", ")}</span>}</td>
              <td>{l.hsn || <span className="bad-text">missing</span>}</td><td className="r num nowrap">{l.qty} {l.unit}</td><td className="r num">{inr2(l.value)}</td></tr>)}</tbody>
          </table></div>
          <p className="muted">{c.reason_label} · no GST: our own goods under our own GSTIN · value {inr(c.consignment_value)}
            {c.ewb_required ? ` is over the ${c.inter_state ? "between-states" : "within-state"} e-way bill limit of ${inr(c.ewb_limit)}` : ` is within the ${inr(c.ewb_limit)} limit, so no e-way bill is needed`}.</p>
          {c.inter_state && <p className="bad-text">This goes to another state. Check with your tax adviser whether a delivery challan under your GSTIN is right for this movement.</p>}
        </div>
      </section>
      <TransportForm c={c} team={team} onNotice={setNotice} />
      <EwbPanel c={c} team={team} onNotice={setNotice} />
    </ProcurementShell>
  );
}

function TransportForm({ c, team, onNotice }: { c: Challan; team: boolean; onNotice: (m: string) => void }) {
  const refresh = useRefresh();
  const [f, setF] = useState({ trans_mode: c.trans_mode, vehicle_no: c.vehicle_no, odc: c.odc, transporter_name: c.transporter_name, transporter_id: c.transporter_id,
    trans_doc_no: c.trans_doc_no, trans_doc_date: c.trans_doc_date ?? "", distance_km: String(c.distance_km ?? ""), driver: c.driver });
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<Challan>(`/api/supply/challans/${c.id}`, { method: "PUT", body: JSON.stringify(f) }),
    onSuccess: (r) => { refresh(); setF({ ...f, vehicle_no: r.vehicle_no, transporter_id: r.transporter_id }); onNotice("Transport details saved."); },
    onError: (e) => setError(errorText(e)),
  });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  return (
    <section className="panel"><div className="panel-head"><h2>Transport</h2></div>
      <div className="panel-body">
        <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
          <div className="form-row">
            <label className="field"><span className="field-label">Mode</span><select value={f.trans_mode} onChange={set("trans_mode")} disabled={!team}>
              <option value="road">Road</option><option value="rail">Rail</option><option value="air">Air</option><option value="ship">Ship</option></select></label>
            <label className="field"><span className="field-label">Vehicle number</span><input value={f.vehicle_no} onChange={set("vehicle_no")} placeholder="MH12AB1234" disabled={!team} /></label>
            <label className="field"><span className="field-label">Distance (km)</span><input inputMode="numeric" value={f.distance_km} onChange={set("distance_km")} disabled={!team} /></label>
            <label className="field"><span className="field-label">Driver</span><input value={f.driver} onChange={set("driver")} disabled={!team} /></label>
          </div>
          <div className="form-row">
            <label className="field"><span className="field-label">Transporter</span><input value={f.transporter_name} onChange={set("transporter_name")} disabled={!team} /></label>
            <label className="field"><span className="field-label">Transporter ID (GSTIN or TRANSIN)</span><input value={f.transporter_id} onChange={set("transporter_id")} maxLength={15} disabled={!team} /></label>
            <label className="field"><span className="field-label">LR or transport doc no.</span><input value={f.trans_doc_no} onChange={set("trans_doc_no")} disabled={!team} /></label>
            <label className="field"><span className="field-label">Its date</span><input type="date" value={f.trans_doc_date} onChange={set("trans_doc_date")} disabled={!team} /></label>
          </div>
          <label className="inline-check"><input type="checkbox" checked={f.odc} onChange={(e) => setF({ ...f, odc: e.target.checked })} disabled={!team} /> Over-dimensional cargo (e-way bill valid one day per 20 km)</label>
          {error && <div className="form-error" role="alert">{error}</div>}
          {team && <div className="form-actions"><button className="btn" type="submit" disabled={m.isPending}>Save transport details</button></div>}
        </form>
      </div>
    </section>
  );
}

function EwbPanel({ c, team, onNotice }: { c: Challan; team: boolean; onNotice: (m: string) => void }) {
  const refresh = useRefresh();
  const [no, setNo] = useState("");
  const [at, setAt] = useState("");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<Challan>(`/api/supply/challans/${c.id}/ewb`, { method: "POST", body: JSON.stringify({ ewb_no: no, generated_at: at || null }) }),
    onSuccess: (r) => { refresh(); onNotice(`E-way bill ${r.ewb_no} recorded, valid until the end of ${date(r.ewb_valid_until ?? "")}.`); },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <section className="panel"><div className="panel-head"><h2>E-way bill</h2></div>
      <div className="panel-body">
        {c.ewb_no ? (
          <p><strong>{c.ewb_no}</strong> · generated {c.ewb_generated_at && new Date(c.ewb_generated_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })}
            {c.ewb_valid_until && <> · valid until the end of {date(c.ewb_valid_until)}</>}{" "}<span className="sub">Validity follows the distance ({c.distance_km} km{c.odc ? ", over-dimensional" : ""}). The portal shows the exact time.</span></p>
        ) : (
          <>
            {c.missing.length > 0 && <p className="bad-text">Before the e-way bill: add {c.missing.join(", ")}.</p>}
            {team && c.ready_for_portal && (
              <p><button className="btn btn-small" onClick={() => { setError(null); downloadPost("/api/supply/challans/ewb-file", { ids: [c.id] }, `${c.number} e-way bill.json`)
                .then(() => onNotice("File downloaded. Upload it on the e-way bill portal under Bulk generation.")).catch((e) => setError(e.message)); }}>
                Download the file for the e-way bill portal</button>
                <span className="muted"> Or type the details on the portal yourself.</span></p>)}
            {team && (
              <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate className="form-row">
                <label className="field"><span className="field-label">E-way bill number from the portal</span>
                  <input inputMode="numeric" maxLength={14} value={no} onChange={(e) => setNo(e.target.value)} placeholder="12 digits" /></label>
                <label className="field"><span className="field-label">Generated at</span><input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} /></label>
                <button className="btn btn-primary" type="submit" disabled={m.isPending || !no}>Record</button>
              </form>)}
          </>)}
        {error && <div className="form-error" role="alert">{error}</div>}
      </div>
    </section>
  );
}

// ---- the printed challan ----------------------------------------------------------------------------------------

export function DeliveryChallanPrint() {
  const { id = "" } = useParams();
  const signedIn = !!session.user();
  const q = useQuery({ queryKey: ["supply", "challan", id], queryFn: () => api<Challan>(`/api/supply/challans/${id}`), enabled: signedIn });
  const brand = useLetterhead();
  useEffect(() => { if (q.data) document.title = `${q.data.number} delivery challan`; }, [q.data]);
  if (!signedIn) return <Navigate to="/login" replace />;
  if (q.isLoading || brand.isLoading) return <p className="proposal-loading">Preparing the challan…</p>;
  if (!brand.data || q.error || !q.data) return <p className="proposal-loading">{(q.error as Error)?.message ?? "The challan could not be loaded."}</p>;
  const c = q.data;
  const party = (p: Challan["from"], title: string) => (
    <div><div className="pp-small">{title}</div><div className="pp-customer pp-customer-s">{p.name}</div>
      <div className="pp-small">{p.address.split("\n").map((l, i) => <span key={i} className="pp-line-text">{l}</span>)}
        <span className="pp-line-text">{p.place} {p.pin}, {p.state} (state code {p.state_code})</span>
        <span className="pp-line-text">GSTIN {p.gstin}</span></div></div>);
  return (
    <DocumentPage brand={brand.data} back={`/app/procurement/challans/${c.id}`} backLabel="Back to the challan"
                  hint="Print three copies: for the transporter, the site and the store. Or save as PDF.">
      <DocHeader brand={brand.data} refs={[["Delivery challan", c.number], ["Date", date(c.challan_date)], ["For", c.ref_number],
        ...(c.ewb_no ? [["E-way bill", c.ewb_no] as [string, string]] : [])]} />
      <section className="pp-parties">{party(c.from, "Consignor (from)")}{party(c.to, "Consignee (to)")}</section>
      <section className="pp-title"><h1>Delivery challan</h1>
        <div className="pp-sub">{c.reason_label}. Not a sale: no GST is charged on this movement (Rule 55, CGST Rules).</div></section>
      <section>
        <table className="pp-table">
          <thead><tr><th>#</th><th>Description</th><th>HSN</th><th className="r">Quantity</th><th className="r">Value (₹)</th></tr></thead>
          <tbody>{c.lines.map((l, i) => (
            <tr key={i}><td>{i + 1}</td><td>{l.name}{l.serials.length > 0 && <span className="pp-line-text pp-small">Serial numbers: {l.serials.join(", ")}</span>}</td>
              <td>{l.hsn}</td><td className="r">{l.qty} {l.unit}</td><td className="r">{inr2(l.value).replace("₹", "")}</td></tr>))}</tbody>
          <tfoot><tr className="pp-grand"><td colSpan={4}>Value of goods</td><td className="r">{inr2(c.consignment_value)}</td></tr></tfoot>
        </table>
      </section>
      <section className="pp-small" style={{ marginTop: 12 }}>
        <p><strong>Transport.</strong> {c.trans_mode_label}{c.vehicle_no && `, vehicle ${c.vehicle_no}`}{c.transporter_name && `, ${c.transporter_name}`}
          {c.transporter_id && ` (${c.transporter_id})`}{c.trans_doc_no && `, LR ${c.trans_doc_no}`}{c.trans_doc_date && ` of ${date(c.trans_doc_date)}`}
          {c.distance_km && `, ${c.distance_km} km`}{c.driver && `. Driver: ${c.driver}`}.</p>
        {c.ewb_no ? <p><strong>E-way bill</strong> {c.ewb_no}{c.ewb_valid_until && `, valid until ${date(c.ewb_valid_until)}`}.</p>
          : c.ewb_required ? <p><strong>E-way bill required</strong> before the goods move (value over {inr(c.ewb_limit)}).</p> : null}
      </section>
      <section className="dc-sign">
        <div><div className="dc-line" />Driver: name and signature</div>
        <div><div className="dc-line" />Goods received in good condition (count and condition checked)</div>
      </section>
      <DocFooter brand={brand.data} counterparty={c.to.label} />
    </DocumentPage>
  );
}
