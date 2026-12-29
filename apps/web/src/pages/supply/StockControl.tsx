import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Dialog } from "../../components/Dialog";
import { FilterSelect, ListTools, matches, useListQuery } from "../../components/ListTools";
import { api } from "../../lib/api";
import { allows, useMe } from "../../lib/access";
import { ago, date, inr, inr2 } from "../../lib/format";
import {
  ISSUE_REQ_PILL, IssueReq, Recon, SheetLine, StockCount, useCountSheet, useIssueRequest, useIssueRequests, useItemMaster, useItems, useSiteStock, useSites,
  useStock, useStockControl,
} from "../../lib/supply";
import { LoadError, Loading } from "../Dashboard";
import { Notice, ProcurementShell, errorText } from "./ProcurementPages";
import { IssueDialog } from "./Receiving";
import { ChallanLink, SiteAddressPanel } from "./Challans";

function useRefresh() {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: ["supply"] });
    qc.invalidateQueries({ queryKey: ["approvals"] });
    qc.invalidateQueries({ queryKey: ["fin"] });
  };
}

const n = (v: string | null | undefined) => (v && Number(v) ? v : "–");
const signed = (v: string) => (Number(v) > 0 ? `+${v}` : n(v));

// ---- issue requests: the site asks the store, the Purchase head approves, the store issues ---------------------

export function IssueRequests() {
  const q = useIssueRequests();
  const me = useMe().data;
  const [raising, setRaising] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [search, setSearch] = useListQuery();
  const [status, setStatus] = useState("");
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const d = q.data;
  const canRaise = allows(me, "supply", "edit") || allows(me, "projects", "edit");
  const open = (r: IssueReq) => ["pending", "approved", "part_issued"].includes(r.status);
  const rows = d.requests.filter((r) => (!status || (status === "open" ? open(r) : r.status === status))
    && matches(search, r.number, r.project, r.project_name, r.reason, r.requested_by, ...r.lines.map((l) => l.name)));
  return (
    <ProcurementShell title="Procurement" summary={`The site asks the store for material. The ${d.approver} approves, then the store issues it, all at once or in parts.`}
                      action={canRaise ? <button className="btn btn-primary" onClick={() => setRaising(true)}>Ask the store for material</button> : undefined}>
      <Notice text={notice} onClose={() => setNotice(null)} />
      <ListTools q={search} setQ={setSearch} placeholder="Search request, project, item or who asked" shown={rows.length} total={d.requests.length}
                 noun="requests" filtered={!!status} onClear={() => setStatus("")}>
        <FilterSelect label="Status" all="Every status" value={status} onChange={setStatus} options={[
          ["open", "Still open"], ["pending", "Waiting for approval"], ["approved", "Approved, to issue"], ["part_issued", "Partly issued"],
          ["issued", "Issued"], ["rejected", "Returned"], ["withdrawn", "Withdrawn"], ["closed", "Closed"]]} />
      </ListTools>
      <section className="panel">
        <div className="panel-body table-wrap">
          {rows.length === 0 ? <p className="empty">{search || status ? "No requests match." : "No issue requests yet. The site team asks for material here."}</p> : (
            <table className="data">
              <thead><tr><th>Request</th><th>Project</th><th>Items</th><th>Needed by</th><th>Status</th></tr></thead>
              <tbody>{rows.map((r) => (
                <tr key={r.id}>
                  <td className="nowrap"><Link to={`/app/procurement/issue-requests/${r.id}`}><strong>{r.number}</strong></Link><span className="sub">{r.requested_by}, {ago(r.created_at)}</span></td>
                  <td>{r.project}<span className="sub">{r.project_name}</span></td>
                  <td>{r.lines.map((l) => `${l.name}: ${l.qty} ${l.unit}`).join("; ")}</td>
                  <td className="nowrap">{r.needed_by ? date(r.needed_by) : "–"}</td>
                  <td><span className={ISSUE_REQ_PILL[r.status]}>{r.status === "pending" ? `Waiting for ${d.approver}` : r.status_label}</span></td>
                </tr>
              ))}</tbody>
            </table>
          )}
        </div>
      </section>
      {raising && <RaiseDialog projects={d.projects} onClose={() => setRaising(false)} onDone={(m) => { setRaising(false); setNotice(m); }} />}
    </ProcurementShell>
  );
}

function RaiseDialog({ projects, project: fixed, onClose, onDone }: {
  projects: { code: string; name: string }[]; project?: string; onClose: () => void; onDone: (m: string, id: string) => void;
}) {
  const refresh = useRefresh();
  const items = useItems();
  const stock = useStock();
  const [project, setProject] = useState(fixed ?? "");
  const [neededBy, setNeededBy] = useState("");
  const [reason, setReason] = useState("");
  const [lines, setLines] = useState<{ item_code: string; qty: string }[]>([{ item_code: "", qty: "" }]);
  const [error, setError] = useState<string | null>(null);
  const inStore = Object.fromEntries((stock.data?.store ?? []).map((x) => [x.item_code, `${x.qty} ${x.unit}`]));
  const stockItems = (items.data ?? []).filter((i) => i.item_type !== "service");
  const m = useMutation({
    mutationFn: () => api<{ id: string; number: string }>("/api/supply/issue-requests", { method: "POST", body: JSON.stringify({
      project, needed_by: neededBy || null, reason, lines: lines.filter((l) => l.item_code && Number(l.qty) > 0) }) }),
    onSuccess: (r) => { refresh(); onDone(`${r.number} sent for approval.`, r.id); },
    onError: (e) => setError(errorText(e)),
  });
  const put = (i: number, v: Partial<{ item_code: string; qty: string }>) => setLines(lines.map((l, j) => (j === i ? { ...l, ...v } : l)));
  return (
    <Dialog title="Ask the store for material" onClose={onClose} wide>
      <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
        {!fixed && (
          <label className="field"><span className="field-label">For project</span>
            <select value={project} onChange={(e) => setProject(e.target.value)}>
              <option value="">Choose…</option>{projects.map((p) => <option key={p.code} value={p.code}>{p.code} {p.name}</option>)}
            </select></label>)}
        <div className="table-wrap">
          <table className="data order-lines">
            <thead><tr><th>Item</th><th className="r">In store</th><th className="r">Quantity</th><th><span className="sr-only">Remove</span></th></tr></thead>
            <tbody>{lines.map((l, i) => (
              <tr key={i}>
                <td><select aria-label={`Item ${i + 1}`} value={l.item_code} onChange={(e) => put(i, { item_code: e.target.value })}>
                  <option value="">Choose an item…</option>{stockItems.map((it) => <option key={it.code} value={it.code}>{it.name} ({it.unit})</option>)}
                </select></td>
                <td className="r num nowrap">{l.item_code ? inStore[l.item_code] ?? "None" : ""}</td>
                <td className="r"><input className="num-in" aria-label={`Quantity ${i + 1}`} inputMode="decimal" value={l.qty} onChange={(e) => put(i, { qty: e.target.value })} /></td>
                <td>{lines.length > 1 && <button type="button" className="link-btn" onClick={() => setLines(lines.filter((_, j) => j !== i))}>Remove</button>}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
        <button type="button" className="link-btn" onClick={() => setLines([...lines, { item_code: "", qty: "" }])}>Add an item</button>
        <div className="form-row">
          <label className="field"><span className="field-label">Needed by</span><input type="date" value={neededBy} onChange={(e) => setNeededBy(e.target.value)} /></label>
        </div>
        <label className="field"><span className="field-label">What it is for</span>
          <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="For example: second row of structures, block B" /></label>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending || !project}>Send for approval</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

export function IssueRequestPage() {
  const { id = "" } = useParams();
  const q = useIssueRequest(id);
  const stock = useStock();
  const me = useMe().data;
  const refresh = useRefresh();
  const [note, setNote] = useState("");
  const [issuing, setIssuing] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const act = useMutation({
    mutationFn: (a: { path: string; body?: object }) => api<{ number: string; status: string }>(`/api/supply/issue-requests/${id}/${a.path}`, { method: "POST", body: JSON.stringify(a.body ?? {}) }),
    onSuccess: (r) => { refresh(); setNote(""); setNotice(`${r.number}: ${{ approved: "approved; the store can issue it now.", rejected: "returned to the person who asked.",
      withdrawn: "withdrawn.", closed: "closed. Nothing more will be issued against it." }[r.status] ?? r.status}`); },
    onError: (e) => setError(errorText(e)),
  });
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const r = q.data;
  const canIssue = allows(me, "supply", "edit") && (r.status === "approved" || r.status === "part_issued");
  return (
    <ProcurementShell title={`Issue request ${r.number}`} summary={`For ${r.project} ${r.project_name}, asked by ${r.requested_by} ${ago(r.created_at)}.`}
                      action={canIssue && stock.data ? <button className="btn btn-primary" onClick={() => setIssuing(true)}>Issue from the store</button> : undefined}>
      <Notice text={notice} onClose={() => setNotice(null)} />
      <section className="panel">
        <div className="panel-head"><h2>Items</h2><span className={ISSUE_REQ_PILL[r.status]}>{r.status === "pending" ? `Waiting for ${r.approver}` : r.status_label}</span></div>
        <div className="panel-body table-wrap">
          <table className="data">
            <thead><tr><th>Item</th><th className="r">Asked for</th><th className="r">Issued</th><th className="r">Still to issue</th><th className="r">In store now</th></tr></thead>
            <tbody>{r.lines.map((l) => (
              <tr key={l.item_code}><td>{l.name}</td><td className="r num nowrap">{l.qty} {l.unit}</td><td className="r num">{n(l.issued)}</td>
                <td className="r num">{n(l.left)}</td><td className={`r num${Number(l.in_store) < Number(l.left) ? " bad-text" : ""}`}>{l.in_store}</td></tr>
            ))}</tbody>
          </table>
          <p className="muted">{r.reason}{r.needed_by && <> · needed by {date(r.needed_by)}</>}</p>
          {r.decided_by && <p className="muted">{r.status === "rejected" ? "Returned" : "Approved"} by {r.decided_by}{r.decided_at && <>, {ago(r.decided_at)}</>}{r.decision_note && <>: “{r.decision_note}”</>}</p>}
        </div>
      </section>
      {r.issues.length > 0 && (
        <section className="panel"><div className="panel-head"><h2>Issued against this request</h2></div>
          <div className="panel-body"><ul className="inbox">{r.issues.map((x) => <li key={x.id}><div><strong>{x.number}</strong> · {date(x.issued_on)} · {inr(x.value)}</div></li>)}</ul></div>
        </section>)}
      {(r.can_decide && r.status === "pending") || (r.status === "pending" && r.requested_by_email === me.email)
        || (allows(me, "supply", "edit") && (r.status === "approved" || r.status === "part_issued")) ? (
        <section className="panel"><div className="panel-head"><h2>Your action</h2></div>
          <div className="panel-body">
            <label className="field"><span className="field-label">Note{r.can_decide && r.status === "pending" ? " (needed to return it)" : ""}</span>
              <input value={note} onChange={(e) => setNote(e.target.value)} /></label>
            {error && <div className="form-error" role="alert">{error}</div>}
            <div className="form-actions">
              {r.can_decide && r.status === "pending" && <>
                <button className="btn btn-primary" disabled={act.isPending} onClick={() => { setError(null); act.mutate({ path: "decision", body: { approve: true, note } }); }}>Approve</button>
                <button className="btn" disabled={act.isPending} onClick={() => { setError(null); act.mutate({ path: "decision", body: { approve: false, note } }); }}>Return</button>
              </>}
              {r.status === "pending" && r.requested_by_email === me.email &&
                <button className="btn btn-ghost" disabled={act.isPending} onClick={() => { setError(null); act.mutate({ path: "withdraw" }); }}>Withdraw</button>}
              {allows(me, "supply", "edit") && (r.status === "approved" || r.status === "part_issued") &&
                <button className="btn btn-ghost" disabled={act.isPending} onClick={() => { setError(null); act.mutate({ path: "close", body: { note } }); }}>Close without issuing the rest</button>}
            </div>
          </div>
        </section>) : null}
      {issuing && stock.data && <IssueDialog store={stock.data.store} projects={stock.data.projects} request={r} onClose={() => setIssuing(false)}
                                             onDone={(m) => { setIssuing(false); setNotice(m); }} />}
    </ProcurementShell>
  );
}

// ---- reconciliation table, shared by the store and each site --------------------------------------------------

function ReconTable({ rec, site }: { rec: Recon; site: boolean }) {
  if (rec.rows.length === 0) return <p className="empty">Nothing has moved here in this period.</p>;
  const out = (x: Recon["rows"][number]) => String(Number(x.returned) + Number(x.transferred_out));
  return (
    <table className="data recon">
      <thead><tr><th>Item</th><th className="r">Opening</th><th className="r">{site ? "Delivered" : "Received"}</th>
        {site ? <><th className="r">Issued from store</th><th className="r">From other sites</th><th className="r">Used</th><th className="r">Returned or sent on</th></>
          : <><th className="r">Returned from site</th><th className="r">Issued to site</th></>}
        <th className="r">Count difference</th><th className="r">Closing</th><th className="r">Value</th>
        {site && <th className="r">Planned</th>}<th>Last counted</th></tr></thead>
      <tbody>{rec.rows.map((x) => (
        <tr key={x.item_code}>
          <td>{x.name}<span className="sub">{x.category_label}</span></td>
          <td className="r num">{n(x.opening)}</td><td className="r num">{n(x.received)}</td>
          {site ? <><td className="r num">{n(x.issued_in)}</td><td className="r num">{n(x.transferred_in)}</td><td className="r num">{n(x.consumed)}</td><td className="r num">{n(out(x))}</td></>
            : <><td className="r num">{n(x.returned)}</td><td className="r num">{n(x.issued_out)}</td></>}
          <td className={`r num${Number(x.adjusted) < 0 ? " bad-text" : ""}`}>{signed(x.adjusted)}</td>
          <td className="r num nowrap"><strong>{x.closing}</strong> {x.unit}</td><td className="r num">{inr(x.closing_value)}</td>
          {site && <td className="r num">{x.planned ?? "–"}{x.used_vs_plan && Number(x.used_vs_plan) > 0 && <span className="sub bad-text">{x.used_vs_plan} over plan</span>}</td>}
          <td className="nowrap">{x.last_count ? <>{date(x.last_count.on)}<span className="sub">{Number(x.last_count.difference) ? `Difference ${signed(x.last_count.difference)}` : "Matched"}</span></> : "–"}</td>
        </tr>
      ))}</tbody>
    </table>
  );
}

/** Tick which units, for serial-numbered items (panels, inverters, VFDs, PLCs). */
function SerialPick({ serials, picked, setPicked, legend }: { serials: string[]; picked: string[]; setPicked: (v: string[]) => void; legend: string }) {
  if (serials.length === 0) return null;
  return (
    <fieldset className="serial-pick">
      <legend className="sub">{legend}</legend>
      {serials.map((sn) => (
        <label key={sn}><input type="checkbox" checked={picked.includes(sn)}
                               onChange={() => setPicked(picked.includes(sn) ? picked.filter((x) => x !== sn) : [...picked, sn])} /> {sn}</label>
      ))}
    </fieldset>
  );
}

function Period({ from, to, setFrom, setTo }: { from: string; to: string; setFrom: (v: string) => void; setTo: (v: string) => void }) {
  return (
    <div className="form-row period">
      <label className="field"><span className="field-label">From</span><input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
      <label className="field"><span className="field-label">To</span><input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
      {(from || to) && <button className="link-btn" onClick={() => { setFrom(""); setTo(""); }}>All dates</button>}
    </div>
  );
}

function CountList({ rows }: { rows: StockCount[] }) {
  if (rows.length === 0) return <p className="empty">Not counted yet.</p>;
  return (
    <ul className="inbox">{rows.map((c) => (
      <li key={c.id}><div><strong>{c.number}</strong> · {date(c.counted_on)} · {c.items} {c.items === 1 ? "item" : "items"}, {c.differences ? `${c.differences} with a difference` : "all matched"}
        {Number(c.value_difference) !== 0 && <> · <span className={Number(c.value_difference) < 0 ? "bad-text" : undefined}>{inr(c.value_difference)}</span>{c.posted && " posted to the books"}</>}
        <div className="muted">by {c.created_by}{c.lines.filter((l) => Number(l.difference)).map((l) => ` · ${l.name} ${signed(l.difference)}${l.reason ? ` (${l.reason})` : ""}`).join("")}</div>
      </div></li>
    ))}</ul>
  );
}

function CountDialog({ location, label, onClose, onDone }: { location: string; label: string; onClose: () => void; onDone: (m: string) => void }) {
  const refresh = useRefresh();
  const sheet = useCountSheet(location, true);
  const master = useItemMaster(false);
  const goods = (master.data?.items ?? []).filter((i) => i.item_type !== "service");
  const [extra, setExtra] = useState<SheetLine[]>([]);
  const [adding, setAdding] = useState("");
  const [missing, setMissing] = useState<Record<string, string[]>>({});
  const [found, setFound] = useState<Record<string, string>>({});
  const [counted, setCounted] = useState<Record<string, string>>({});
  const [reason, setReason] = useState<Record<string, string>>({});
  const [showBook, setShowBook] = useState(false);
  const [on, setOn] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const diff = (x: SheetLine) => (counted[x.item_code] ?? "") === "" ? 0 : Number(counted[x.item_code]) - Number(x.book);
  const m = useMutation({
    mutationFn: () => api<{ number: string; value_difference: string; posted: boolean }>("/api/supply/counts", { method: "POST", body: JSON.stringify({
      location, counted_on: on || null, note,
      lines: Object.entries(counted).filter(([, v]) => v !== "").map(([item_code, v]) => ({ item_code, counted: v, reason: reason[item_code] ?? "",
        missing: missing[item_code] ?? [], found: (found[item_code] ?? "").split(/[\s,;]+/).filter(Boolean) })) }) }),
    onSuccess: (r) => { refresh(); onDone(`${r.number} recorded.${Number(r.value_difference) ? ` Difference ${inr(r.value_difference)}${r.posted ? ", posted to the books" : ""}.` : " Everything counted matched."}`); },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={`Count stock: ${label}`} onClose={onClose} wide>
      {sheet.isLoading ? <Loading /> : (
        <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
          <p className="muted">Enter what you find. Leave an item blank if you did not count it. A difference needs a reason{location === "STORE" ? "; store differences are posted to the books at average cost" : ""}.</p>
          <label className="inline-check"><input type="checkbox" checked={showBook} onChange={(e) => setShowBook(e.target.checked)} /> Show what the books say</label>
          <div className="table-wrap">
            <table className="data order-lines">
              <thead><tr><th>Item</th>{showBook && <th className="r">Books</th>}<th className="r">Counted</th><th className="r">Difference</th><th>Reason</th></tr></thead>
              <tbody>{[...(sheet.data ?? []), ...extra].map((x) => {
                const d = diff(x);
                return (
                  <tr key={x.item_code}>
                    <td>{x.name}<span className="sub">{x.category_label} · {x.unit}{Number(x.book) === 0 ? " · not in the books here" : ""}</span>
                      {x.serial_tracked && d < 0 && <SerialPick serials={x.serials} picked={missing[x.item_code] ?? []} legend={`Tick the ${-d} missing`}
                                                                 setPicked={(v) => setMissing({ ...missing, [x.item_code]: v })} />}
                      {x.serial_tracked && d > 0 && <input className="serial-in" aria-label={`Serial numbers found for ${x.name}`} value={found[x.item_code] ?? ""}
                                                           placeholder={`Serial numbers of the ${d} found`} onChange={(e) => setFound({ ...found, [x.item_code]: e.target.value })} />}</td>
                    {showBook && <td className="r num">{x.book}</td>}
                    <td className="r"><input className="num-in" aria-label={`Counted ${x.name}`} inputMode="decimal" value={counted[x.item_code] ?? ""}
                                             onChange={(e) => setCounted({ ...counted, [x.item_code]: e.target.value })} /></td>
                    <td className={`r num${d < 0 ? " bad-text" : ""}`}>{d ? (d > 0 ? `+${d}` : d) : "–"}</td>
                    <td>{d !== 0 && <input aria-label={`Reason for ${x.name}`} value={reason[x.item_code] ?? ""} onChange={(e) => setReason({ ...reason, [x.item_code]: e.target.value })}
                                           placeholder="Damaged, misplaced, not booked…" />}</td>
                  </tr>
                );
              })}</tbody>
            </table>
          </div>
          {sheet.data?.length === 0 && extra.length === 0 && <p className="empty">The books show nothing here. Add anything you find.</p>}
          <div className="form-row">
            <label className="field grow"><span className="field-label">Found something not on the sheet?</span>
              <select value={adding} onChange={(e) => setAdding(e.target.value)}>
                <option value="">Choose the item…</option>
                {goods.filter((i) => ![...(sheet.data ?? []), ...extra].some((x) => x.item_code === i.code))
                  .map((i) => <option key={i.code} value={i.code}>{i.name} ({i.unit})</option>)}
              </select></label>
            <button type="button" className="btn" disabled={!adding} onClick={() => {
              const it = goods.find((i) => i.code === adding);
              if (it) setExtra([...extra, { item_code: it.code, name: it.name, category_label: it.category_label, unit: it.unit, book: "0", rate: it.unit_cost,
                                            serials: [], serial_tracked: it.serial_tracked }]);
              setAdding("");
            }}>Add to the count</button>
          </div>
          <div className="form-row">
            <label className="field"><span className="field-label">Counted on</span><input type="date" value={on} onChange={(e) => setOn(e.target.value)} /></label>
            <label className="field grow"><span className="field-label">Note</span><input value={note} onChange={(e) => setNote(e.target.value)} /></label>
          </div>
          {error && <div className="form-error" role="alert">{error}</div>}
          <div className="form-actions">
            <button className="btn btn-primary" type="submit" disabled={m.isPending || !Object.values(counted).some((v) => v !== "")}>Record the count</button>
            <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
          </div>
        </form>
      )}
    </Dialog>
  );
}

// ---- sites ------------------------------------------------------------------------------------------------------

export function SitesPage() {
  const q = useSites();
  const [search, setSearch] = useListQuery();
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const rows = q.data.filter((r) => matches(search, r.project, r.name));
  return (
    <ProcurementShell title="Procurement" summary="Material at each site: what is there now, what was used, and how the last count compared with the books.">
      <ListTools q={search} setQ={setSearch} placeholder="Search project" shown={rows.length} total={q.data.length} noun="sites" />
      <section className="panel"><div className="panel-body table-wrap">
        {rows.length === 0 ? <p className="empty">{search ? "No sites match." : "No material has reached a site yet."}</p> : (
          <table className="data">
            <thead><tr><th>Site</th><th className="r">At site now</th><th className="r">Used</th><th className="r">Count differences</th><th>Last counted</th></tr></thead>
            <tbody>{rows.map((r) => (
              <tr key={r.project}><td><Link to={`/app/procurement/sites/${r.project}`}><strong>{r.project}</strong></Link><span className="sub">{r.name}</span></td>
                <td className="r num">{inr(r.value)}</td><td className="r num">{inr(r.used)}</td>
                <td className={`r num${Number(r.adjusted) < 0 ? " bad-text" : ""}`}>{Number(r.adjusted) ? inr(r.adjusted) : "–"}</td>
                <td>{r.last_counted ? date(r.last_counted) : <span className="muted">Never</span>}</td></tr>
            ))}</tbody>
          </table>
        )}
      </div></section>
    </ProcurementShell>
  );
}

export function SiteStockPage() {
  const { code = "" } = useParams();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const q = useSiteStock(code, from, to);
  const me = useMe().data;
  const nav = useNavigate();
  const [dialog, setDialog] = useState<"use" | "count" | "ask" | "return" | "transfer" | null>(null);
  const projects = useIssueRequests().data?.projects ?? [];
  const [notice, setNotice] = useState<string | null>(null);
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const d = q.data;
  const team = allows(me, "supply", "edit") || allows(me, "projects", "edit");
  const done = (m: string) => { setDialog(null); setNotice(m); };
  return (
    <ProcurementShell title={`${code} site`} summary="Delivered and issued to site, used, counted. Material at site is already project cost, so differences here change quantities, not the books."
                      action={team ? <div className="head-actions">
                        <button className="btn btn-primary" onClick={() => setDialog("use")} disabled={!d.sheet.length}>Record use</button>
                        <button className="btn" onClick={() => setDialog("count")}>Count</button>
                        <button className="btn" onClick={() => setDialog("ask")}>Ask the store</button>
                        <button className="btn" onClick={() => setDialog("return")} disabled={!d.sheet.length}>Return to store</button>
                        <button className="btn" onClick={() => setDialog("transfer")} disabled={!d.sheet.length}>Send to another site</button></div> : undefined}>
      <Notice text={notice} onClose={() => setNotice(null)} />
      <p><Link to={`/app/procurement/projects/${code}`}>Project buying</Link> · <Link to={`/app/procurement/sites/${code}/solar`}>Solar records: DCR, as-built, warranty</Link> · <Link to="/app/procurement/sites">All sites</Link></p>
      <SiteAddressPanel code={code} team={team} />
      <section className="panel" aria-labelledby="rec-h">
        <div className="panel-head"><h2 id="rec-h">Site reconciliation</h2><span className="aside">{d.last_counted ? `Last counted ${date(d.last_counted)}` : "Not counted yet"}</span></div>
        <div className="panel-body">
          <Period from={from} to={to} setFrom={setFrom} setTo={setTo} />
          <div className="table-wrap"><ReconTable rec={d} site /></div>
          <p className="muted">Used {inr(d.totals.consumed_value)} · at site {inr(d.totals.closing_value)}{Number(d.totals.adjusted_value) ? ` · count differences ${inr(d.totals.adjusted_value)}` : ""}</p>
        </div>
      </section>
      <section className="panel"><div className="panel-head"><h2>Used at site</h2></div>
        <div className="panel-body">{d.consumptions.length === 0 ? <p className="empty">No use recorded yet.</p> : (
          <ul className="inbox">{d.consumptions.map((c) => (
            <li key={c.id}><div><strong>{c.number}</strong> · {date(c.used_on)}{c.task && <> · {c.task}</>} · {inr(c.value)}
              <div className="muted">{c.lines.map((l) => `${l.name}: ${l.qty} ${l.unit}`).join("; ")} · by {c.created_by}</div>
              {c.note && <p className="inbox-reason">“{c.note}”</p>}</div></li>
          ))}</ul>)}</div>
      </section>
      {d.moves.length > 0 && (
        <section className="panel"><div className="panel-head"><h2>Returned and transferred</h2></div>
          <div className="panel-body"><ul className="inbox">{d.moves.map((x) => (
            <li key={x.id}><div><strong>{x.number}</strong> · {date(x.moved_on)} · {x.kind === "return" ? "back to the store"
              : x.direction === "out" ? <>sent to <Link to={`/app/procurement/sites/${x.to_project}`}>{x.to_project}</Link></>
              : <>received from <Link to={`/app/procurement/sites/${x.from_project}`}>{x.from_project}</Link></>} · {inr(x.value)}
              {x.direction === "out" && <>{" · "}<ChallanLink kind={x.kind} refId={x.id} existing={d.challan_of?.[x.id]} canMake={team} /></>}
              <div className="muted">{x.lines.map((l) => `${l.name}: ${l.qty} ${l.unit}${l.serials?.length ? ` (${l.serials.join(", ")})` : ""}`).join("; ")} · by {x.created_by}</div>
              <p className="inbox-reason">“{x.reason}”</p></div></li>
          ))}</ul></div>
        </section>)}
      <section className="panel"><div className="panel-head"><h2>Counts at site</h2></div><div className="panel-body"><CountList rows={d.counts} /></div></section>
      <section className="panel"><div className="panel-head"><h2>Asked from the store</h2></div>
        <div className="panel-body">{d.requests.length === 0 ? <p className="empty">No issue requests for this site.</p> : (
          <ul className="inbox">{d.requests.map((r) => (
            <li key={r.id}><div><Link to={`/app/procurement/issue-requests/${r.id}`}><strong>{r.number}</strong></Link> · {r.lines.map((l) => `${l.name}: ${l.qty} ${l.unit}`).join("; ")}</div>
              <div className="inbox-act"><span className={ISSUE_REQ_PILL[r.status]}>{r.status_label}</span></div></li>
          ))}</ul>)}</div>
      </section>
      {dialog === "use" && <UseDialog code={code} sheet={d.sheet} onClose={() => setDialog(null)} onDone={done} />}
      {dialog === "count" && <CountDialog location={code} label={`${code} site`} onClose={() => setDialog(null)} onDone={done} />}
      {(dialog === "return" || dialog === "transfer") && <MoveDialog code={code} sheet={d.sheet} transfer={dialog === "transfer"} projects={projects}
                                                                    onClose={() => setDialog(null)} onDone={done} />}
      {dialog === "ask" && <RaiseDialog projects={[]} project={code} onClose={() => setDialog(null)} onDone={(_, id) => nav(`/app/procurement/issue-requests/${id}`)} />}
    </ProcurementShell>
  );
}

function UseDialog({ code, sheet, onClose, onDone }: { code: string; sheet: SheetLine[]; onClose: () => void; onDone: (m: string) => void }) {
  const refresh = useRefresh();
  const [qty, setQty] = useState<Record<string, string>>({});
  const [picked, setPicked] = useState<Record<string, string[]>>({});
  const [on, setOn] = useState("");
  const [task, setTask] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<{ number: string; value: string }>(`/api/supply/projects/${code}/consumption`, { method: "POST", body: JSON.stringify({
      used_on: on || null, task, note, lines: Object.entries(qty).filter(([, v]) => Number(v) > 0).map(([item_code, v]) => ({ item_code, qty: v, serials: picked[item_code] ?? [] })) }) }),
    onSuccess: (r) => { refresh(); onDone(`${r.number}: ${inr(r.value)} of material recorded as used at ${code}.`); },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={`Record use at ${code}`} onClose={onClose} wide>
      <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
        <div className="table-wrap">
          <table className="data order-lines">
            <thead><tr><th>Item</th><th className="r">At site</th><th className="r">Used</th></tr></thead>
            <tbody>{sheet.map((x) => (
              <tr key={x.item_code}><td>{x.name}<span className="sub">{x.category_label}</span>
                <SerialPick serials={x.serials} picked={picked[x.item_code] ?? []} legend="Tick the units installed"
                            setPicked={(v) => { setPicked({ ...picked, [x.item_code]: v }); setQty({ ...qty, [x.item_code]: v.length ? String(v.length) : "" }); }} /></td>
                <td className="r num nowrap">{x.book} {x.unit}</td>
                <td className="r">{x.serials.length ? <span className="num">{(picked[x.item_code] ?? []).length || "–"}</span> : (
                  <input className="num-in" aria-label={`Used ${x.name}`} inputMode="decimal" value={qty[x.item_code] ?? ""}
                         onChange={(e) => setQty({ ...qty, [x.item_code]: e.target.value })} />)}</td></tr>
            ))}</tbody>
          </table>
        </div>
        <div className="form-row">
          <label className="field"><span className="field-label">Used on</span><input type="date" value={on} onChange={(e) => setOn(e.target.value)} /></label>
          <label className="field grow"><span className="field-label">Work done (optional)</span><input value={task} onChange={(e) => setTask(e.target.value)} placeholder="For example: structure erection, block A" /></label>
        </div>
        <label className="field"><span className="field-label">Note</span><input value={note} onChange={(e) => setNote(e.target.value)} /></label>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending || !Object.values(qty).some((v) => Number(v) > 0)}>Record use</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

function MoveDialog({ code, sheet, transfer, projects, onClose, onDone }: {
  code: string; sheet: SheetLine[]; transfer: boolean; projects: { code: string; name: string }[]; onClose: () => void; onDone: (m: string) => void;
}) {
  const refresh = useRefresh();
  const [to, setTo] = useState("");
  const [qty, setQty] = useState<Record<string, string>>({});
  const [picked, setPicked] = useState<Record<string, string[]>>({});
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<{ number: string; value: string; to: string }>(`/api/supply/projects/${code}/${transfer ? "transfers" : "returns"}`, { method: "POST", body: JSON.stringify({
      to_project: transfer ? to : undefined, reason,
      lines: Object.entries(qty).filter(([, v]) => Number(v) > 0).map(([item_code, v]) => ({ item_code, qty: v, serials: picked[item_code] ?? [] })) }) }),
    onSuccess: (r) => { refresh(); onDone(transfer ? `${r.number}: ${inr(r.value)} of material sent to ${r.to}. The cost moved with it.`
      : `${r.number}: ${inr(r.value)} of material back in the store and taken off ${code}'s cost.`); },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={transfer ? `Send material from ${code} to another site` : `Return surplus from ${code} to the store`} onClose={onClose} wide>
      <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
        {transfer && (
          <label className="field"><span className="field-label">To project</span>
            <select value={to} onChange={(e) => setTo(e.target.value)}>
              <option value="">Choose…</option>{projects.filter((p) => p.code !== code).map((p) => <option key={p.code} value={p.code}>{p.code} {p.name}</option>)}
            </select></label>)}
        <div className="table-wrap">
          <table className="data order-lines">
            <thead><tr><th>Item</th><th className="r">At site</th><th className="r">{transfer ? "Send" : "Return"}</th></tr></thead>
            <tbody>{sheet.map((x) => (
              <tr key={x.item_code}><td>{x.name}<span className="sub">{x.category_label}</span>
                <SerialPick serials={x.serials} picked={picked[x.item_code] ?? []} legend="Tick the units going"
                            setPicked={(v) => { setPicked({ ...picked, [x.item_code]: v }); setQty({ ...qty, [x.item_code]: v.length ? String(v.length) : "" }); }} /></td>
                <td className="r num nowrap">{x.book} {x.unit}</td>
                <td className="r">{x.serials.length ? <span className="num">{(picked[x.item_code] ?? []).length || "–"}</span> : (
                  <input className="num-in" aria-label={`${transfer ? "Send" : "Return"} ${x.name}`} inputMode="decimal" value={qty[x.item_code] ?? ""}
                         onChange={(e) => setQty({ ...qty, [x.item_code]: e.target.value })} />)}</td></tr>
            ))}</tbody>
          </table>
        </div>
        <label className="field"><span className="field-label">Why</span>
          <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder={transfer ? "For example: short at the other site" : "For example: spare after commissioning"} /></label>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending || (transfer && !to) || !Object.values(qty).some((v) => Number(v) > 0)}>
            {transfer ? "Send to the site" : "Return to the store"}</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

// ---- store: reorder, valuation, reconciliation, counts --------------------------------------------------------

export function StockControlPage() {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const q = useStockControl(from, to);
  const me = useMe().data;
  const [counting, setCounting] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const { reorder, valuation, store } = q.data;
  return (
    <ProcurementShell title="Procurement" summary={`Store stock valued at ${valuation.method.toLowerCase()}, items to reorder, and the store reconciliation with physical counts.`}
                      action={allows(me, "supply", "edit") ? <button className="btn btn-primary" onClick={() => setCounting(true)}>Count the store</button> : undefined}>
      <Notice text={notice} onClose={() => setNotice(null)} />
      <section className="panel" aria-labelledby="ro-h">
        <div className="panel-head"><h2 id="ro-h">At or below reorder level</h2><span className="aside">{reorder.length ? `${reorder.length} items` : "Nothing to reorder"}</span></div>
        <div className="panel-body table-wrap">
          {reorder.length === 0 ? <p className="empty">No store item is at or below its reorder level. Set levels in Items.</p> : (
            <table className="data">
              <thead><tr><th>Item</th><th className="r">In store</th><th className="r">Reorder level</th><th className="r">On order</th><th className="r">Suggested order</th></tr></thead>
              <tbody>{reorder.map((x) => (
                <tr key={x.item_code}><td>{x.name}<span className="sub">{x.category_label}</span></td><td className="r num bad-text">{x.in_store}</td>
                  <td className="r num">{x.reorder_level}</td><td className="r num">{n(x.on_order)}</td><td className="r num nowrap"><strong>{n(x.suggest)}</strong> {x.unit}</td></tr>
              ))}</tbody>
            </table>
          )}
        </div>
      </section>
      <section className="panel" aria-labelledby="va-h">
        <div className="panel-head"><h2 id="va-h">Store valuation</h2><span className="aside">{inr(valuation.total)} on {date(valuation.as_of)}</span></div>
        <div className="panel-body">
          {valuation.by_category.length > 0 && <p className="muted">{valuation.by_category.map((c) => `${c.category} ${inr(c.value)}`).join(" · ")}</p>}
          <div className="table-wrap">
            {valuation.rows.length === 0 ? <p className="empty">The store is empty.</p> : (
              <table className="data">
                <thead><tr><th>Item</th><th className="r">Quantity</th><th className="r">Average rate</th><th className="r">Value</th><th>Last received</th></tr></thead>
                <tbody>{valuation.rows.map((x) => (
                  <tr key={x.item_code}><td>{x.name}<span className="sub">{x.category_label}</span></td><td className="r num nowrap">{x.qty} {x.unit}</td>
                    <td className="r num">{inr2(x.rate)}</td><td className="r num">{inr(x.value)}</td>
                    <td className="nowrap">{x.last_received ? <>{date(x.last_received)}<span className="sub">{x.age_days} days ago</span></> : "–"}</td></tr>
                ))}</tbody>
              </table>
            )}
          </div>
        </div>
      </section>
      <section className="panel" aria-labelledby="sr-h">
        <div className="panel-head"><h2 id="sr-h">Store reconciliation</h2><span className="aside">{store.last_counted ? `Last counted ${date(store.last_counted)}` : "Not counted yet"}</span></div>
        <div className="panel-body">
          <Period from={from} to={to} setFrom={setFrom} setTo={setTo} />
          <div className="table-wrap"><ReconTable rec={store} site={false} /></div>
        </div>
      </section>
      <section className="panel"><div className="panel-head"><h2>Store counts</h2></div><div className="panel-body"><CountList rows={store.counts} /></div></section>
      {counting && <CountDialog location="STORE" label="Store" onClose={() => setCounting(false)} onDone={(m) => { setCounting(false); setNotice(m); }} />}
    </ProcurementShell>
  );
}
