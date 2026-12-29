import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Dialog } from "../../components/Dialog";
import { api, download } from "../../lib/api";
import { allows, useMe } from "../../lib/access";
import { date } from "../../lib/format";
import {
  AsString, Claim, FileFormat, FormatColumn, Learned, NeedsFormat, Scheme, SerialCard, postFile, useAsBuilt, useDcr, useDeclarations, useFormats,
  useSolarProject, useWarranty,
} from "../../lib/solar";
import { LoadError, Loading } from "../Dashboard";
import { Notice, ProcurementShell, errorText } from "./ProcurementPages";

function useRefresh() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ["supply"] });
}

// ---- file formats -----------------------------------------------------------------------------------------------

/** Set up a format from a sample file: each of the sample's headings is matched to an EnerVelo field (or left out). */
export function FormatDialog({ purpose, learned: given, editing, onClose, onSaved }: {
  purpose: string; learned?: Learned; editing?: FileFormat; onClose: () => void; onSaved: (f: FileFormat) => void;
}) {
  const refresh = useRefresh();
  const formats = useFormats();
  const spec = formats.data?.catalog.find((c) => c.purpose === purpose);
  const [learned, setLearned] = useState<Learned | undefined>(given);
  const [cols, setCols] = useState<FormatColumn[]>(editing?.columns ?? given?.suggested ?? []);
  const [name, setName] = useState(editing?.name ?? "");
  const [isDefault, setIsDefault] = useState(editing?.is_default ?? false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fields = learned?.fields ?? spec?.fields ?? [];
  const exporting = (learned?.direction ?? spec?.direction) === "export";
  const read = async (file: File) => {
    setBusy(true); setError(null);
    try {
      const l = await postFile<Learned>(`/api/supply/formats/learn?purpose=${purpose}`, file);
      setLearned(l); setCols(l.suggested);
      if (!name) setName(file.name.replace(/\.(xlsx|xlsm|csv)$/i, ""));
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  const m = useMutation({
    mutationFn: () => api<FileFormat>(editing ? `/api/supply/formats/${editing.id}` : "/api/supply/formats", {
      method: editing ? "PUT" : "POST", body: JSON.stringify({ purpose, name, columns: cols, is_default: isDefault, sheet_title: learned?.sheet_title ?? editing?.sheet_title ?? "" }) }),
    onSuccess: (f) => { refresh(); onSaved(f); },
    onError: (e) => setError(errorText(e)),
  });
  const used = new Set(cols.map((c) => c.field).filter(Boolean));
  const missing = fields.filter((f) => f.required && !used.has(f.field));
  return (
    <Dialog title={editing ? `Edit format: ${editing.name}` : `New format: ${spec?.label ?? learned?.label ?? ""}`} onClose={onClose} wide>
      {!learned && !editing ? (
        <div>
          <p className="muted">{exporting ? "Upload the sample the DISCOM, portal or customer expects. Its column headings, in its order, become the layout of the file EnerVelo produces."
            : "Upload one sample file from the supplier. EnerVelo reads its column headings; you confirm what each one is. Their later files with the same headings are recognised by themselves."}</p>
          <label className="field"><span className="field-label">Sample file (Excel or CSV)</span>
            <input type="file" accept=".xlsx,.xlsm,.csv" onChange={(e) => e.target.files?.[0] && read(e.target.files[0])} disabled={busy} /></label>
          {busy && <p className="muted">Reading the sample…</p>}
          {error && <div className="form-error" role="alert">{error}</div>}
        </div>
      ) : (
        <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
          {learned && <p className="muted">Headings found on row {learned.header_row}{learned.matches ? `. This layout is already saved as ${learned.matches.name}.` : "."}
            {" "}Check each match; choose “Not used” for columns EnerVelo should {exporting ? "leave empty" : "ignore"}.</p>}
          <div className="table-wrap">
            <table className="data order-lines">
              <thead><tr><th>Heading in the sample</th>{learned && <th>Sample value</th>}<th>EnerVelo field</th></tr></thead>
              <tbody>{cols.map((c, i) => (
                <tr key={i}>
                  <td><strong>{c.heading || <span className="muted">(no heading)</span>}</strong></td>
                  {learned && <td className="muted">{learned.sample_rows[0]?.[i] ?? ""}</td>}
                  <td><select aria-label={`Field for ${c.heading}`} value={c.field} onChange={(e) => setCols(cols.map((x, j) => (j === i ? { ...x, field: e.target.value } : x)))}>
                    <option value="">Not used</option>
                    {fields.map((f) => <option key={f.field} value={f.field} disabled={!exporting && used.has(f.field) && c.field !== f.field}>{f.label}{f.required ? " *" : ""}</option>)}
                  </select></td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          {missing.length > 0 && <p className="bad-text">Still to match: {missing.map((f) => f.label).join(", ")}.</p>}
          <div className="form-row">
            <label className="field grow"><span className="field-label">Name</span>
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder={exporting ? "For example: MSEDCL DCR format" : "For example: Aditya Solar flash list"} /></label>
          </div>
          {exporting && <label className="inline-check"><input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} /> Use this layout by default</label>}
          {error && <div className="form-error" role="alert">{error}</div>}
          <div className="form-actions">
            <button className="btn btn-primary" type="submit" disabled={m.isPending || missing.length > 0 || !name.trim()}>Save the format</button>
            <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
          </div>
        </form>
      )}
    </Dialog>
  );
}

/** Download an export in a chosen layout: the company's formats for it, or EnerVelo's standard one. */
function ExportButton({ purpose, path, name, label = "Download Excel" }: { purpose: string; path: string; name: string; label?: string }) {
  const formats = useFormats();
  const list = (formats.data?.formats ?? []).filter((f) => f.purpose === purpose);
  const [pick, setPick] = useState("");
  const [error, setError] = useState<string | null>(null);
  const chosen = pick || list.find((f) => f.is_default)?.id || "";
  return (
    <span className="export-pick">
      {list.length > 0 && (
        <select aria-label="Layout" value={chosen} onChange={(e) => setPick(e.target.value)}>
          <option value="">EnerVelo standard layout</option>
          {list.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
        </select>)}
      <button className="btn btn-small" onClick={() => { setError(null); download(`${path}${path.includes("?") ? "&" : "?"}${chosen ? `format=${chosen}` : ""}`, `${name}.xlsx`).catch((e) => setError(e.message)); }}>{label}</button>
      {error && <span className="bad-text"> {error}</span>}
    </span>
  );
}

type ImportResult = { format: string; applied: boolean; problems: { row: string; problem: string }[]; problem_count: number; [k: string]: unknown };

/** Upload a supplier's file: recognised by its headings, or set up once from this very file. Check first, then save. */
function ImportBox({ purpose, path, summary, extra, onDone }: {
  purpose: string; path: string; summary: (r: ImportResult) => string; extra?: (set: (k: string, v: string) => void, v: Record<string, string>) => React.ReactNode;
  onDone: (m: string) => void;
}) {
  const refresh = useRefresh();
  const [file, setFile] = useState<File | null>(null);
  const [fields, setFields] = useState<Record<string, string>>({});
  const [result, setResult] = useState<ImportResult | null>(null);
  const [needs, setNeeds] = useState<NeedsFormat | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const send = async (apply: boolean, f = file) => {
    if (!f) return;
    setBusy(true); setError(null);
    try {
      const r = await postFile<ImportResult | NeedsFormat>(`${path}${apply ? "?apply=true" : ""}`, f, fields);
      if ("needs_format" in r && r.needs_format === true) { setNeeds(r as NeedsFormat); setResult(null); }
      else if (apply) { refresh(); setResult(null); setFile(null); onDone(summary(r as ImportResult)); }
      else setResult(r as ImportResult);
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  return (
    <div className="import-box">
      <div className="form-row">
        <label className="field grow"><span className="field-label">File (Excel or CSV)</span>
          <input type="file" accept=".xlsx,.xlsm,.csv" onChange={(e) => { setFile(e.target.files?.[0] ?? null); setResult(null); }} /></label>
        {extra?.((k, v) => setFields({ ...fields, [k]: v }), fields)}
        <button className="btn" disabled={!file || busy} onClick={() => send(false)}>Check the file</button>
      </div>
      {error && <div className="form-error" role="alert">{error}</div>}
      {result && (
        <div className="import-result">
          <p>Read as <strong>{result.format}</strong>. {summary(result)}</p>
          {result.problem_count > 0 && (
            <><p className="bad-text">{result.problem_count} rows have problems. Nothing is saved until they are fixed.</p>
              <ul className="change-list">{result.problems.slice(0, 12).map((p, i) => <li key={i}>{p.row && `Row ${p.row}: `}{p.problem}</li>)}</ul></>)}
          {result.problem_count === 0 && <button className="btn btn-primary" disabled={busy} onClick={() => send(true)}>Save</button>}
        </div>
      )}
      {needs && <FormatDialog purpose={purpose} learned={needs} onClose={() => setNeeds(null)}
                              onSaved={() => { setNeeds(null); send(false); }} />}
    </div>
  );
}

// ---- scanning ---------------------------------------------------------------------------------------------------

type Detector = { detect: (v: HTMLVideoElement) => Promise<{ rawValue: string }[]> };
const canScan = typeof window !== "undefined" && "BarcodeDetector" in window && !!navigator.mediaDevices;

/** Type, paste, or scan: a barcode gun types into the box; on phones that support it, the camera reads the label. */
function ScanInput({ onScan, placeholder, busy }: { onScan: (serials: string[]) => void; placeholder: string; busy?: boolean }) {
  const [v, setV] = useState("");
  const [camera, setCamera] = useState(false);
  const submit = () => {
    const list = v.split(/[\s,;]+/).map((x) => x.trim().toUpperCase()).filter(Boolean);
    if (list.length) { onScan(list); setV(""); }
  };
  return (
    <div className="scan-input">
      <input value={v} onChange={(e) => setV(e.target.value)} placeholder={placeholder} aria-label={placeholder} autoCapitalize="characters"
             onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); submit(); } }} disabled={busy} />
      <button type="button" className="btn btn-small" onClick={submit} disabled={busy || !v.trim()}>Add</button>
      {canScan && <button type="button" className="btn btn-small" onClick={() => setCamera(true)}>Scan with camera</button>}
      {camera && <CameraScan onClose={() => setCamera(false)} onRead={(x) => { setCamera(false); onScan([x.toUpperCase()]); }} />}
    </div>
  );
}

function CameraScan({ onRead, onClose }: { onRead: (v: string) => void; onClose: () => void }) {
  const video = useRef<HTMLVideoElement>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let stream: MediaStream | null = null;
    let stop = false;
    const Ctor = (window as unknown as { BarcodeDetector: new (o: object) => Detector }).BarcodeDetector;
    const det = new Ctor({ formats: ["code_128", "code_39", "qr_code", "data_matrix", "ean_13"] });
    navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } }).then(async (s) => {
      stream = s;
      if (!video.current) return;
      video.current.srcObject = s;
      await video.current.play();
      const tick = async () => {
        if (stop || !video.current) return;
        try {
          const found = await det.detect(video.current);
          if (found[0]?.rawValue) { onRead(found[0].rawValue.trim()); return; }
        } catch { /* keep looking */ }
        setTimeout(tick, 250);
      };
      tick();
    }).catch(() => setError("The camera could not be opened. Allow camera access, or type the serial number."));
    return () => { stop = true; stream?.getTracks().forEach((t) => t.stop()); };
  }, [onRead]);
  return (
    <Dialog title="Scan the label" onClose={onClose}>
      {error ? <p className="form-error">{error}</p> : <video ref={video} className="scan-video" muted playsInline />}
      <p className="muted">Hold the barcode or QR code on the label inside the frame.</p>
    </Dialog>
  );
}

// ---- solar records for the company -------------------------------------------------------------------------------

export function SolarRecordsPage() {
  const me = useMe().data;
  const [notice, setNotice] = useState<string | null>(null);
  if (!me) return <Loading />;
  const edit = allows(me, "supply", "edit");
  return (
    <ProcurementShell title="Procurement" summary="Panel and inverter serials: DCR proof, flash-test results, where each one is installed, and its warranty.">
      <Notice text={notice} onClose={() => setNotice(null)} />
      <SerialLookup />
      <WarrantyPanel onNotice={setNotice} />
      {edit && <DeclarationsPanel onNotice={setNotice} />}
      {edit && (
        <section className="panel"><div className="panel-head"><h2>Flash-test results</h2><span className="aside">The panel maker's list of measured power per serial</span></div>
          <div className="panel-body">
            <ImportBox purpose="flash_list" path="/api/supply/solar/flash-import" onDone={setNotice}
                       summary={(r) => `${r.rows} serials${r.applied ? " saved" : ""}: ${r.received} already received, ${r.not_received_yet} not received yet${Number(r.replacing) ? `, ${r.replacing} replacing earlier results` : ""}.`} />
          </div>
        </section>)}
      <FormatsPanel />
    </ProcurementShell>
  );
}

function SerialLookup() {
  const [card, setCard] = useState<SerialCard | null>(null);
  const [error, setError] = useState<string | null>(null);
  const find = async (sn: string) => {
    setError(null);
    try { setCard(await api<SerialCard>(`/api/supply/solar/serials/${encodeURIComponent(sn)}`)); } catch (e) { setCard(null); setError(errorText(e)); }
  };
  return (
    <section className="panel"><div className="panel-head"><h2>Find a serial number</h2></div>
      <div className="panel-body">
        <ScanInput placeholder="Panel or inverter serial number" onScan={(l) => find(l[0])} />
        {error && <p className="bad-text">{error}</p>}
        {card && (
          <dl className="kv serial-card">
            <dt>Item</dt><dd><strong>{card.serial}</strong> · {card.item}{card.make && ` · ${card.make}`}</dd>
            <dt>Where</dt><dd>{card.now_at === "replaced" ? <>Replaced under {card.replaced_by_claim}</> : card.now_at === "installed"
              ? <>Installed at <Link to={`/app/procurement/sites/${card.project}/solar`}>{card.project}</Link>{card.installed_on && ` on ${date(card.installed_on)}`}</>
              : card.now_at === "store" ? "In the store" : card.now_at === "gone" ? "Found missing on a count" : <>At {card.project} site, not installed yet</>}
              {card.position && <span className="sub">{card.position}</span>}</dd>
            <dt>Received</dt><dd>{card.receipt ? `${card.receipt}${card.received_on ? `, ${date(card.received_on)}` : ""}${card.vendor ? ` from ${card.vendor}` : ""}` : "–"}</dd>
            <dt>DCR</dt><dd>{card.dcr ? `${card.dcr.cert_no} (${card.dcr.number})${card.dcr.cell_maker ? ` · cells by ${card.dcr.cell_maker}` : ""}` : <span className="muted">No declaration</span>}</dd>
            <dt>Flash test</dt><dd>{card.flash ? `Pmax ${card.flash.pmax} W${card.flash.voc ? ` · Voc ${card.flash.voc} V` : ""}${card.flash.isc ? ` · Isc ${card.flash.isc} A` : ""}` : <span className="muted">No result</span>}</dd>
            <dt>Warranty</dt><dd>{card.warranty ? <>{card.warranty.status_label}{card.warranty.product_until && ` · product until ${date(card.warranty.product_until)}`}
              {card.warranty.performance_until && ` · performance until ${date(card.warranty.performance_until)}`}</> : <span className="muted">Starts once installed</span>}</dd>
            {card.claims.length > 0 && <><dt>Claims</dt><dd>{card.claims.map((c) => `${c.number}: ${c.status_label}`).join(" · ")}</dd></>}
          </dl>)}
      </div>
    </section>
  );
}

function WarrantyPanel({ project, onNotice }: { project?: string; onNotice: (m: string) => void }) {
  const [status, setStatus] = useState("");
  const q = useWarranty(project ?? "", status);
  const me = useMe().data;
  const [raising, setRaising] = useState<string | null>(null);
  const [updating, setUpdating] = useState<Claim | null>(null);
  if (!q.data || !me) return <Loading />;
  const d = q.data;
  const team = allows(me, "supply", "edit") || allows(me, "projects", "edit");
  const claims = d.claims.filter((c) => !project || c.project === project);
  return (
    <section className="panel" aria-labelledby="wr-h">
      <div className="panel-head"><h2 id="wr-h">Warranty register</h2>
        <ExportButton purpose="warranty_register" path={`/api/supply/solar/warranty.xlsx?${new URLSearchParams({ ...(project && { project }), ...(status && { status }) })}`}
                      name={`Warranty register${project ? ` ${project}` : ""}`} /></div>
      <div className="panel-body">
        <div className="form-row">
          <label className="field"><span className="field-label">Show</span>
            <select value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">Everything installed</option><option value="active">Under warranty</option>
              <option value="expiring">Product warranty ending soon</option><option value="expired">Out of warranty</option>
              <option value="no_terms">No warranty terms on the item</option>
            </select></label>
          <p className="muted">{d.counts.active} under warranty · {d.counts.expiring} ending within 90 days · {d.counts.expired} expired{d.counts.no_terms ? ` · ${d.counts.no_terms} without terms` : ""}</p>
        </div>
        <div className="table-wrap">
          {d.rows.length === 0 ? <p className="empty">Nothing installed yet. Units appear here once they are placed in the as-built or recorded as used at site.</p> : (
            <table className="data">
              <thead><tr><th>Serial</th>{!project && <th>Project</th>}<th>Item</th><th>From</th><th>Product until</th><th>Performance until</th><th>Status</th><th /></tr></thead>
              <tbody>{d.rows.slice(0, 300).map((r) => (
                <tr key={r.serial}><td className="nowrap"><strong>{r.serial}</strong></td>
                  {!project && <td><Link to={`/app/procurement/sites/${r.project}/solar`}>{r.project}</Link><span className="sub">{r.customer}</span></td>}
                  <td>{r.item}<span className="sub">{r.make}</span></td>
                  <td className="nowrap">{r.commissioned_on ? date(r.commissioned_on) : r.installed_on ? date(r.installed_on) : "–"}<span className="sub">{r.starts_from === "commissioning" ? "Commissioning" : "Installation, until commissioning is recorded"}</span></td>
                  <td className="nowrap">{r.product_until ? date(r.product_until) : "–"}</td><td className="nowrap">{r.performance_until ? date(r.performance_until) : "–"}</td>
                  <td><span className={r.status === "active" ? "pill pill-good" : r.status === "expiring" ? "pill pill-warning" : r.status === "expired" ? "pill pill-critical" : "pill"}>{r.status_label}</span>
                    {r.open_claims > 0 && <span className="sub">Open claim</span>}</td>
                  <td>{team && r.open_claims === 0 && <button className="link-btn" onClick={() => setRaising(r.serial)}>Raise a claim</button>}</td></tr>
              ))}</tbody>
            </table>)}
        </div>
        <h3 className="vd-section">Warranty claims</h3>
        {claims.length === 0 ? <p className="empty">No claims.</p> : (
          <ul className="inbox">{claims.map((c) => (
            <li key={c.id}><div><strong>{c.number}</strong> · {c.serial} at {c.project} · raised {date(c.raised_on)}{c.maker_ref && ` · maker's ref ${c.maker_ref}`}
              <div className="muted">{c.fault}{c.replacement && ` · replaced by ${c.replacement}`}</div></div>
              <div className="inbox-act"><span className={["open", "with_maker"].includes(c.status) ? "pill pill-warning" : "pill"}>{c.status_label}</span>
                {team && ["open", "with_maker"].includes(c.status) && <button className="btn btn-small" onClick={() => setUpdating(c)}>Update</button>}</div></li>
          ))}</ul>)}
      </div>
      {raising && <RaiseClaim serial={raising} onClose={() => setRaising(null)} onDone={(m) => { setRaising(null); onNotice(m); }} />}
      {updating && <UpdateClaim claim={updating} statuses={d.statuses} onClose={() => setUpdating(null)} onDone={(m) => { setUpdating(null); onNotice(m); }} />}
    </section>
  );
}

function RaiseClaim({ serial, onClose, onDone }: { serial: string; onClose: () => void; onDone: (m: string) => void }) {
  const refresh = useRefresh();
  const [fault, setFault] = useState("");
  const [ref, setRef] = useState("");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<{ number: string }>("/api/supply/solar/claims", { method: "POST", body: JSON.stringify({ serial, fault, maker_ref: ref }) }),
    onSuccess: (r) => { refresh(); onDone(`${r.number} raised for ${serial}.`); },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={`Warranty claim: ${serial}`} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
        <label className="field"><span className="field-label">Fault</span><textarea rows={3} value={fault} onChange={(e) => setFault(e.target.value)}
          placeholder="What was found, how, and when. For example: hot spot on cell row 3, seen on IR scan" /></label>
        <label className="field"><span className="field-label">Maker's reference (if any)</span><input value={ref} onChange={(e) => setRef(e.target.value)} /></label>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions"><button className="btn btn-primary" type="submit" disabled={m.isPending}>Raise the claim</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button></div>
      </form>
    </Dialog>
  );
}

function UpdateClaim({ claim, statuses, onClose, onDone }: { claim: Claim; statuses: Record<string, string>; onClose: () => void; onDone: (m: string) => void }) {
  const refresh = useRefresh();
  const [status, setStatus] = useState(claim.status === "open" ? "with_maker" : "replaced");
  const [note, setNote] = useState("");
  const [ref, setRef] = useState(claim.maker_ref);
  const [replacement, setReplacement] = useState("");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<{ number: string; status: string }>(`/api/supply/solar/claims/${claim.id}`, { method: "POST",
      body: JSON.stringify({ status, note, maker_ref: ref, replacement }) }),
    onSuccess: (r) => { refresh(); onDone(`${r.number}: ${statuses[r.status]}.`); },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={`Update ${claim.number} (${claim.serial})`} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
        <label className="field"><span className="field-label">What happened</span>
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            {Object.entries(statuses).filter(([k]) => k !== "open").map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select></label>
        {status === "replaced" && (
          <label className="field"><span className="field-label">Replacement serial number</span>
            <input value={replacement} onChange={(e) => setReplacement(e.target.value.toUpperCase())} placeholder="A unit already at the site" />
            <span className="field-hint">It takes the failed unit's place in the as-built and its warranty starts from the project's commissioning.</span></label>)}
        <label className="field"><span className="field-label">Maker's reference</span><input value={ref} onChange={(e) => setRef(e.target.value)} /></label>
        <label className="field"><span className="field-label">Note{["rejected", "closed"].includes(status) ? " (needed)" : ""}</span><input value={note} onChange={(e) => setNote(e.target.value)} /></label>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions"><button className="btn btn-primary" type="submit" disabled={m.isPending}>Save</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button></div>
      </form>
    </Dialog>
  );
}

function DeclarationsPanel({ onNotice }: { onNotice: (m: string) => void }) {
  const q = useDeclarations();
  return (
    <section className="panel"><div className="panel-head"><h2>DCR declarations</h2><span className="aside">Which panel serials each maker's DCR certificate covers</span></div>
      <div className="panel-body">
        <ImportBox purpose="dcr_serials" path="/api/supply/solar/dcr-import" onDone={onNotice}
                   summary={(r) => `${r.serials} serials under ${(r.declarations as unknown[]).length} certificate${(r.declarations as unknown[]).length === 1 ? "" : "s"}${r.applied ? " saved" : ""}.`}
                   extra={(set, v) => (<>
                     <label className="field"><span className="field-label">Certificate no. (if not in the file)</span><input value={v.cert_no ?? ""} onChange={(e) => set("cert_no", e.target.value)} /></label>
                     <label className="field"><span className="field-label">Invoice no.</span><input value={v.invoice_no ?? ""} onChange={(e) => set("invoice_no", e.target.value)} /></label>
                   </>)} />
        {!q.data ? <Loading /> : q.data.length === 0 ? <p className="empty">No DCR declarations yet.</p> : (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Declaration</th><th>Certificate</th><th>Makers</th><th className="r">Serials</th><th className="r">Received</th></tr></thead>
            <tbody>{q.data.map((d) => (
              <tr key={d.id}><td><strong>{d.number}</strong><span className="sub">{d.created_by}, {date(d.created_at.slice(0, 10))}</span></td>
                <td>{d.cert_no}{d.cert_date && <span className="sub">{date(d.cert_date)}</span>}</td>
                <td>{d.module_maker || "–"}{d.cell_maker && <span className="sub">Cells: {d.cell_maker}</span>}</td>
                <td className="r num">{d.serials}</td><td className="r num">{d.received}</td></tr>
            ))}</tbody></table></div>)}
      </div>
    </section>
  );
}

function FormatsPanel() {
  const q = useFormats();
  const me = useMe().data;
  const refresh = useRefresh();
  const [creating, setCreating] = useState("");
  const [editing, setEditing] = useState<FileFormat | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (!q.data || !me) return <Loading />;
  const team = allows(me, "supply", "edit") || allows(me, "projects", "edit");
  const remove = async (f: FileFormat) => {
    setError(null);
    try { await api(`/api/supply/formats/${f.id}`, { method: "DELETE" }); refresh(); } catch (e) { setError(errorText(e)); }
  };
  return (
    <section className="panel"><div className="panel-head"><h2>File formats</h2><span className="aside">Learned from sample files: suppliers' lists coming in, DISCOM and customer layouts going out</span></div>
      <div className="panel-body">
        {error && <p className="bad-text">{error}</p>}
        {q.data.catalog.map((c) => {
          const list = q.data.formats.filter((f) => f.purpose === c.purpose);
          return (
            <div key={c.purpose} className="format-group">
              <h3 className="vd-section">{c.label} <span className="muted">· {c.direction === "import" ? "coming in" : "going out"}</span></h3>
              {list.length === 0 ? <p className="muted">{c.direction === "export" ? "Uses EnerVelo's standard layout." : "No format yet. One is set up the first time a file of this kind is uploaded."}</p> : (
                <ul className="change-list">{list.map((f) => (
                  <li key={f.id}><strong>{f.name}</strong>{f.is_default && <span className="pill pill-good">Default</span>} · {f.columns.length} columns · {f.columns.map((x) => x.heading).slice(0, 5).join(", ")}{f.columns.length > 5 ? "…" : ""}
                    {team && <> · <button className="link-btn" onClick={() => setEditing(f)}>Edit</button> · <button className="link-btn" onClick={() => remove(f)}>Remove</button></>}</li>
                ))}</ul>)}
              {team && <button className="link-btn" onClick={() => setCreating(c.purpose)}>Add a format from a sample file</button>}
            </div>);
        })}
      </div>
      {creating && <FormatDialog purpose={creating} onClose={() => setCreating("")} onSaved={() => setCreating("")} />}
      {editing && <FormatDialog purpose={editing.purpose} editing={editing} onClose={() => setEditing(null)} onSaved={() => setEditing(null)} />}
    </section>
  );
}

// ---- one project's solar records --------------------------------------------------------------------------------

export function ProjectSolarPage() {
  const { code = "" } = useParams();
  const q = useSolarProject(code);
  const me = useMe().data;
  const [notice, setNotice] = useState<string | null>(null);
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const p = q.data;
  const team = allows(me, "supply", "edit") || allows(me, "projects", "edit");
  return (
    <ProcurementShell title={`${p.project} solar records`} summary={`${p.name} · ${p.customer}. DCR proof, the as-built map and warranties for this plant.`}>
      <Notice text={notice} onClose={() => setNotice(null)} />
      <p><Link to={`/app/procurement/sites/${code}`}>Site stock</Link> · <Link to="/app/procurement/solar">All serials and warranties</Link></p>
      <SchemePanel p={p} team={team} onNotice={setNotice} />
      <AsBuiltPanel code={code} team={team} onNotice={setNotice} />
      <DcrPanel code={code} />
      <WarrantyPanel project={code} onNotice={setNotice} />
    </ProcurementShell>
  );
}

function SchemePanel({ p, team, onNotice }: { p: NonNullable<ReturnType<typeof useSolarProject>["data"]>; team: boolean; onNotice: (m: string) => void }) {
  const refresh = useRefresh();
  const [scheme, setScheme] = useState<Scheme>(p.scheme);
  const [comm, setComm] = useState(p.commissioned_on ?? "");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<{ scheme_label: string }>(`/api/supply/solar/projects/${p.project}`, { method: "PUT", body: JSON.stringify({ scheme, commissioned_on: comm || null }) }),
    onSuccess: (r) => { refresh(); onNotice(`Saved: ${r.scheme_label}${comm ? `, commissioned ${date(comm)}` : ""}.`); },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <section className="panel"><div className="panel-head"><h2>Scheme and commissioning</h2>
      {p.dcr_required ? <span className={p.dcr_ready ? "pill pill-good" : "pill pill-warning"}>{p.dcr_ready ? "DCR proof complete" : `DCR: ${p.panels_with_problems} of ${p.panels} panels need attention`}</span>
        : <span className="aside">DCR not required</span>}</div>
      <div className="panel-body">
        <div className="form-row">
          <label className="field"><span className="field-label">Scheme</span>
            <select value={scheme} onChange={(e) => setScheme(e.target.value as Scheme)} disabled={!team}>
              {Object.entries(p.schemes).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
            </select></label>
          <label className="field"><span className="field-label">Commissioned on</span><input type="date" value={comm} onChange={(e) => setComm(e.target.value)} disabled={!team} /></label>
          {team && <button className="btn" disabled={m.isPending} onClick={() => { setError(null); m.mutate(); }}>Save</button>}
        </div>
        <p className="muted">Net metering, open access and PM Surya Ghar need DCR panels: ALMM List-I modules made with ALMM List-II cells. Warranties run from the commissioning date.</p>
        {error && <div className="form-error" role="alert">{error}</div>}
      </div>
    </section>
  );
}

function DcrPanel({ code }: { code: string }) {
  const q = useDcr(code);
  const [all, setAll] = useState(false);
  if (!q.data) return <Loading />;
  const d = q.data;
  const rows = all ? d.rows : d.rows.filter((r) => r.problems.length).concat(d.rows.filter((r) => !r.problems.length)).slice(0, 10);
  return (
    <section className="panel"><div className="panel-head"><h2>Panel serials and DCR proof</h2>
      <ExportButton purpose="dcr_report" path={`/api/supply/solar/projects/${code}/dcr.xlsx`} name={`${code} DCR serials`} /></div>
      <div className="panel-body">
        <p className="muted">{d.panels} panels have reached this project{d.panels ? `; ${d.with_problems ? `${d.with_problems} need attention` : "all have their proof"}` : ""}.
          {" "}The download comes out in the layout chosen; set up a DISCOM's layout from their sample under File formats.</p>
        {d.rows.length === 0 ? <p className="empty">No panel serials here yet. They appear when panels are delivered or issued to the site with their serial numbers.</p> : (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Serial</th><th>Item</th><th>ALMM model</th><th className="r">Wp</th><th className="r">Pmax</th><th>DCR certificate</th><th>Where</th><th>Check</th></tr></thead>
            <tbody>{rows.map((r) => (
              <tr key={r.serial}><td className="nowrap"><strong>{r.serial}</strong></td><td>{r.item}<span className="sub">{r.make}</span></td>
                <td>{r.almm_model || "–"}</td><td className="r num">{r.rated_wp ?? "–"}</td><td className="r num">{r.measured_pmax ?? "–"}</td>
                <td>{r.dcr_cert_no ?? "–"}{r.cell_maker && <span className="sub">Cells: {r.cell_maker}</span>}</td>
                <td>{r.string ?? (r.installed ? "Installed" : "At site")}</td>
                <td>{r.problems.length ? <span className="bad-text">{r.problems.join("; ")}</span> : <span className="pill pill-good">OK</span>}</td></tr>
            ))}</tbody></table></div>)}
        {d.rows.length > 10 && <button className="link-btn" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${d.rows.length}`}</button>}
      </div>
    </section>
  );
}

function AsBuiltPanel({ code, team, onNotice }: { code: string; team: boolean; onNotice: (m: string) => void }) {
  const q = useAsBuilt(code);
  const refresh = useRefresh();
  const [active, setActive] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [gen, setGen] = useState({ inverters: "1", mppts: "2", strings: "2", modules: "18" });
  if (!q.data) return <Loading />;
  const d = q.data;
  const act = async (fn: () => Promise<unknown>, ok?: (r: never) => string) => {
    setBusy(true); setError(null);
    try { const r = await fn(); refresh(); if (ok) onNotice(ok(r as never)); } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  const strings = d.inverters.flatMap((i) => i.strings.map((s) => ({ ...s, inverter: i.inverter })));
  const current = strings.find((s) => s.id === active) ?? strings.find((s) => s.placed < s.modules);
  const place = (serials: string[]) => current && act(() => api(`/api/supply/solar/projects/${code}/asbuilt/modules`, { method: "POST",
    body: JSON.stringify({ string_id: current.id, serials }) }), (r: { placed: number; used: string | null }) =>
    `${r.placed} panel${r.placed === 1 ? "" : "s"} placed in ${current.inverter} MPPT ${current.mppt} string ${current.string_no}${r.used ? `, recorded as used (${r.used})` : ""}.`);
  return (
    <section className="panel" aria-labelledby="ab-h">
      <div className="panel-head"><h2 id="ab-h">As-built</h2>
        {d.positions > 0 && <ExportButton purpose="asbuilt" path={`/api/supply/solar/projects/${code}/asbuilt.xlsx`} name={`${code} as-built`} />}</div>
      <div className="panel-body">
        {error && <div className="form-error" role="alert">{error}</div>}
        {d.positions === 0 ? (
          team ? (
            <>
              <p className="muted">Lay out the plant once. Then scan or type each panel into its string; placing a panel also records it as used at the site.</p>
              <div className="form-row">
                {([["inverters", "Inverters"], ["mppts", "MPPTs per inverter"], ["strings", "Strings per MPPT"], ["modules", "Panels per string"]] as const).map(([k, l]) => (
                  <label key={k} className="field"><span className="field-label">{l}</span>
                    <input inputMode="numeric" value={gen[k]} onChange={(e) => setGen({ ...gen, [k]: e.target.value })} /></label>))}
                <button className="btn btn-primary" disabled={busy} onClick={() => act(() => api(`/api/supply/solar/projects/${code}/asbuilt/layout`, { method: "POST", body: JSON.stringify(gen) }),
                  () => "Layout drawn. Pick a string and scan its panels.")}>Draw the layout</button>
              </div>
            </>) : <p className="empty">No layout yet.</p>
        ) : (
          <>
            <p className="muted">{d.placed} of {d.positions} panel positions filled · {d.inverters_placed} of {d.inverters.length} inverters · {d.rated_kwp} kWp rated
              {d.measured_kwp && ` · ${d.measured_kwp} kWp by flash test`} · {d.capacity_kwp} kWp contracted</p>
            {team && current && (
              <div className="scan-bar">
                <label className="field"><span className="field-label">Filling</span>
                  <select value={current.id} onChange={(e) => setActive(e.target.value)}>
                    {strings.map((s) => <option key={s.id} value={s.id}>{s.inverter} · MPPT {s.mppt} · string {s.string_no} ({s.placed}/{s.modules})</option>)}
                  </select></label>
                <ScanInput busy={busy} placeholder="Scan or type panel serials, in order" onScan={place} />
              </div>)}
            {d.inverters.map((inv) => (
              <div key={inv.inverter} className="ab-inverter">
                <h3 className="vd-section">{inv.inverter} {inv.serial ? <span className="muted">· {inv.serial}{inv.item && ` · ${inv.item}`}</span> : <span className="bad-text">· no serial yet</span>}</h3>
                {team && !inv.serial && (
                  <ScanInput busy={busy} placeholder={`Inverter serial for ${inv.inverter}`} onScan={(l) => act(() => api(`/api/supply/solar/projects/${code}/asbuilt/inverters`,
                    { method: "POST", body: JSON.stringify({ inverter: inv.inverter, serial: l[0] }) }), () => `${l[0]} placed as ${inv.inverter}.`)} />)}
                {inv.strings.map((st) => <StringRow key={st.id} st={st} code={code} team={team} active={current?.id === st.id} onPick={() => setActive(st.id)}
                                                    onRemove={(pos) => act(() => api(`/api/supply/solar/projects/${code}/asbuilt/strings/${st.id}/positions/${pos}`, { method: "DELETE" }))}
                                                    onResize={(n) => act(() => api(`/api/supply/solar/projects/${code}/asbuilt/strings/${st.id}`, { method: "PUT", body: JSON.stringify({ modules: n }) }))} />)}
              </div>
            ))}
            {team && d.available.module.length > 0 && <p className="muted">Panels at the site not placed yet: {d.available.module.length}{d.available.module.length <= 12 ? ` (${d.available.module.join(", ")})` : ""}.</p>}
          </>
        )}
      </div>
    </section>
  );
}

function StringRow({ st, team, active, onPick, onRemove, onResize }: {
  st: AsString; code: string; team: boolean; active: boolean; onPick: () => void; onRemove: (pos: number) => void; onResize: (n: number) => void;
}) {
  const [size, setSize] = useState(String(st.modules));
  return (
    <div className={`ab-string${active ? " ab-active" : ""}`}>
      <div className="ab-string-head">
        <button className="link-btn" onClick={onPick}>MPPT {st.mppt} · string {st.string_no}</button>
        <span className="muted">{st.placed}/{st.modules}</span>
        {st.pmax_spread_pct && <span className={st.mismatch ? "pill pill-warning" : "muted"}>{st.mismatch ? `Mismatch ${st.pmax_spread_pct}%` : `Spread ${st.pmax_spread_pct}%`}</span>}
        {team && <span className="ab-size"><input aria-label="Panels in this string" inputMode="numeric" value={size} onChange={(e) => setSize(e.target.value)} />
          {size !== String(st.modules) && <button className="link-btn" onClick={() => onResize(Number(size))}>Set</button>}</span>}
      </div>
      <ol className="ab-slots">{st.slots.map((m) => (
        <li key={m.position} className={m.serial ? "ab-filled" : "ab-empty"} title={m.serial ? `${m.serial}${m.pmax ? ` · Pmax ${m.pmax} W` : ""}${m.dcr ? " · DCR" : ""}` : `Position ${m.position}`}>
          <span className="ab-pos">{m.position}</span>{m.serial ?? "–"}{m.pmax && <span className="ab-pmax">{Number(m.pmax).toFixed(1)}</span>}
          {team && m.serial && <button className="ab-x" aria-label={`Take ${m.serial} out of position ${m.position}`} onClick={() => onRemove(m.position)}>×</button>}
        </li>))}</ol>
    </div>
  );
}
