import { useEffect, useState } from "react";
import { Link, Navigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Dialog } from "../../components/Dialog";
import { ListTools, matches, useListQuery } from "../../components/ListTools";
import { DocFooter, DocHeader, DocumentPage, useLetterhead } from "../../components/Letterhead";
import { RecordFiles } from "../../components/RecordFiles";
import { api, session } from "../../lib/api";
import { allows, useMe } from "../../lib/access";
import { Drill, exportDrill, exportStamp } from "../../lib/bi";
import { date, inr, inr2 } from "../../lib/format";
import { Receipt } from "../../lib/supply";
import { LoadError, Loading } from "../Dashboard";
import { FinanceShell } from "../finance/FinancePages";
import { Notice, ProcurementShell } from "./ProcurementPages";

type RegRow = Receipt & {
  project_name: string; unbilled_value: string; bill_state: "billed" | "partly" | "none"; accepted_qty: string; rejected_qty: string;
  lines: (Receipt["lines"][number] & { billed?: string; unbilled?: string })[];
};
type Register = { receipts: RegRow[]; vendors: { id: string; name: string }[]; projects: { code: string; name: string }[] };
type Serial = { serial: string; item: string; receipt: string; receipt_id: string; received_on: string; order: string; order_id: string; vendor: string; project: string; location: string; now_at: string; issue: string | null };
const BILL_LABEL = { billed: "Billed", partly: "Partly billed", none: "Not billed" } as const;
const BILL_PILL = { billed: "pill pill-good", partly: "pill pill-warning", none: "pill" } as const;

// ---- Receipts: the register and serial number lookup ---------------------------------------------------------

export function ProcurementReceipts() {
  const me = useMe().data;
  const [params, setParams] = useSearchParams();
  const f = Object.fromEntries(["date_from", "date_to", "vendor", "project", "location", "rejected", "unbilled"].map((k) => [k, params.get(k) ?? ""]));
  const qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString();
  const q = useQuery({ queryKey: ["supply", "register", qs], queryFn: () => api<Register>(`/api/supply/receipt-register${qs ? `?${qs}` : ""}`) });
  const [notice, setNotice] = useState<string | null>(null);
  const set = (k: string, v: string) => { const p = new URLSearchParams(params); if (v) p.set(k, v); else p.delete(k); setParams(p, { replace: true }); };
  if (!me) return <Loading />;
  const search = params.get("q") ?? "";
  const rows = (q.data?.receipts ?? []).filter((g) => matches(search, g.number, g.vendor, g.order_number, g.challan_no, g.project, g.project_name, ...g.lines.map((l) => l.name)));
  const total = rows.reduce((t, g) => t + Number(g.value), 0);
  const unbilled = rows.reduce((t, g) => t + Number(g.unbilled_value), 0);
  const drill: Drill<RegRow> = {
    title: "Goods receipts", load: () => rows,
    columns: [
      { label: "Receipt", value: (g) => g.number }, { label: "Date", kind: "date", value: (g) => g.received_on },
      { label: "Vendor", value: (g) => g.vendor }, { label: "Order", value: (g) => g.order_number }, { label: "For", value: (g) => g.project ?? g.project_name },
      { label: "At", value: (g) => (g.location === "site" ? "Site" : g.location === "office" ? "Office" : "Store") }, { label: "Challan", value: (g) => g.challan_no },
      { label: "Accepted qty", kind: "count", value: (g) => Number(g.accepted_qty) }, { label: "Rejected qty", kind: "count", value: (g) => Number(g.rejected_qty) },
      { label: "Value (landed)", kind: "money", value: (g) => Number(g.value) }, { label: "Not yet billed", kind: "money", value: (g) => Number(g.unbilled_value) },
      { label: "Billing", value: (g) => BILL_LABEL[g.bill_state] }, { label: "Received by", value: (g) => g.created_by },
    ],
  };
  return (
    <ProcurementShell title="Procurement" summary="Every goods receipt against an approved order: where it went, what was rejected, and whether it has been billed.">
      <Notice text={notice} onClose={() => setNotice(null)} />
      <SerialLookup />
      <section className="panel" aria-labelledby="rg-h">
        <div className="panel-head">
          <h2 id="rg-h">Goods receipts</h2>
          <span className="aside">{rows.length} · {inr(total)} received · {inr(unbilled)} not yet billed</span>
        </div>
        <div className="panel-body">
          <ListTools q={search} setQ={(v) => set("q", v)} placeholder="Search receipt, vendor, order, challan or item"
                     shown={rows.length} total={q.data?.receipts.length ?? 0} noun="receipts" />
          <div className="filter-row">
            <label className="inline-field">From <input type="date" value={f.date_from} onChange={(e) => set("date_from", e.target.value)} /></label>
            <label className="inline-field">To <input type="date" value={f.date_to} onChange={(e) => set("date_to", e.target.value)} /></label>
            <select aria-label="Vendor" value={f.vendor} onChange={(e) => set("vendor", e.target.value)}>
              <option value="">All vendors</option>{(q.data?.vendors ?? []).map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
            </select>
            <select aria-label="Project" value={f.project} onChange={(e) => set("project", e.target.value)}>
              <option value="">All projects</option>{(q.data?.projects ?? []).map((p) => <option key={p.code} value={p.code}>{p.code} {p.name}</option>)}
            </select>
            <select aria-label="Received at" value={f.location} onChange={(e) => set("location", e.target.value)}>
              <option value="">Everywhere</option><option value="site">At site</option><option value="store">At the store</option><option value="office">At the office</option>
            </select>
            <label className="tick-row"><input type="checkbox" checked={!!f.rejected} onChange={(e) => set("rejected", e.target.checked ? "true" : "")} /><span>With rejections</span></label>
            <label className="tick-row"><input type="checkbox" checked={!!f.unbilled} onChange={(e) => set("unbilled", e.target.checked ? "true" : "")} /><span>Not fully billed</span></label>
            {me.can_export && rows.length > 0 && (
              <span className="filter-end"><button className="link-btn" onClick={() => exportDrill(drill, rows, exportStamp(me.name, me.company_line)).catch(() => setNotice("The export failed. Try again."))}>Export to Excel</button></span>
            )}
          </div>
          {q.isLoading ? <Loading /> : q.error ? <LoadError message={(q.error as Error).message} /> : rows.length === 0 ? <p className="empty">No receipts match.</p> : (
            <div className="table-wrap">
              <table className="data">
                <thead><tr><th>Receipt</th><th>Vendor and order</th><th>Project</th><th>At</th><th className="r">Value</th><th>Billing</th></tr></thead>
                <tbody>
                  {rows.map((g) => (
                    <tr key={g.id}>
                      <td className="nowrap"><Link to={`/app/procurement/receipts/${g.id}`}><strong>{g.number}</strong></Link><span className="sub">{date(g.received_on)} · challan {g.challan_no}</span></td>
                      <td>{g.vendor}<span className="sub"><Link to={`/app/procurement/orders/${g.order_id}`}>{g.order_number}</Link> · {g.lines.map((l) => l.name).join(", ")}</span></td>
                      <td>{g.project ? <>{g.project}<span className="sub">{g.project_name}</span></> : <span className="muted">{g.project_name}</span>}</td>
                      <td>{g.location === "site" ? "Site" : g.location === "office" ? "Office" : "Store"}{g.rejected && <span className="sub bad-text">{g.rejected_qty} rejected</span>}</td>
                      <td className="r num">{inr(g.value)}{Number(g.unbilled_value) > 0 && g.bill_state !== "none" && <span className="sub">{inr(g.unbilled_value)} to bill</span>}</td>
                      <td><span className={BILL_PILL[g.bill_state]}>{BILL_LABEL[g.bill_state]}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </section>
    </ProcurementShell>
  );
}

function SerialLookup() {
  const [params] = useSearchParams();
  const fromLink = params.get("serial") ?? "";
  const [term, setTerm] = useState(fromLink);
  const [query, setQuery] = useState(fromLink);
  const q = useQuery({ queryKey: ["supply", "serial", query], queryFn: () => api<Serial[]>(`/api/supply/serials?q=${encodeURIComponent(query)}`), enabled: query.length >= 3 });
  return (
    <section className="panel" aria-labelledby="sn-h">
      <div className="panel-head"><h2 id="sn-h">Find a serial number</h2><span className="aside">For warranty claims and site checks</span></div>
      <div className="panel-body">
        <form className="filter-row" onSubmit={(e) => { e.preventDefault(); setQuery(term.trim()); }}>
          <input type="search" aria-label="Serial number" placeholder="At least 3 characters" value={term} onChange={(e) => setTerm(e.target.value)} />
          <button className="btn btn-small btn-ghost" type="submit" disabled={term.trim().length < 3}>Find</button>
        </form>
        {query && (q.isLoading ? <Loading /> : (q.data ?? []).length === 0 ? <p className="muted">No serial number contains “{query}”.</p> : (
          <ul className="change-list">
            {(q.data ?? []).map((x) => (
              <li key={x.serial + x.receipt}><strong>{x.serial}</strong>: {x.item} · received {date(x.received_on)} on <Link to={`/app/procurement/receipts/${x.receipt_id}`}>{x.receipt}</Link>
                {" "}against <Link to={`/app/procurement/orders/${x.order_id}`}>{x.order}</Link> from {x.vendor}
                {x.project ? ` for ${x.project}` : ""}. <strong>Now {x.now_at === "store" ? "in the store" : <>at the <Link to={`/app/procurement/projects/${x.now_at}`}>{x.now_at}</Link> site</>}</strong>
                {x.issue ? `, issued on ${x.issue}` : ""}.</li>
            ))}
          </ul>
        ))}
      </div>
    </section>
  );
}

// ---- one receipt, and its printable note ----------------------------------------------------------------------

type Detail = Omit<RegRow, "lines"> & { journals: string[]; customer: string; city: string;
  lines: (Receipt["lines"][number] & { billed?: string; unbilled?: string })[] };

export function ReceiptPage() {
  const { id = "" } = useParams();
  const me = useMe().data;
  const q = useQuery({ queryKey: ["supply", "receipt", id], queryFn: () => api<Detail>(`/api/supply/receipts/${id}/detail`) });
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const g = q.data;
  const canAttach = allows(me, "supply", "edit") || allows(me, "projects", "edit");
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="crumbs"><Link to="/app/procurement/receipts">Receipts</Link> / {g.number}</p>
          <h1>Goods receipt {g.number}</h1>
          <p>{date(g.received_on)} · {g.location === "site" ? `at the ${g.project} site` : g.location === "office" ? "at the office" : "at the store"} · {g.vendor} · <Link to={`/app/procurement/orders/${g.order_id}`}>{g.order_number}</Link> · received by {g.created_by}</p>
        </div>
        <div className="head-actions">
          <span className={BILL_PILL[g.bill_state]}>{BILL_LABEL[g.bill_state]}</span>
          <Link className="btn btn-primary" to={`/goods-receipt/${g.id}`}>Print receipt note</Link>
        </div>
      </div>
      <section className="panel" aria-labelledby="gl-h">
        <div className="panel-head"><h2 id="gl-h">What was received</h2><span className="aside">Challan {g.challan_no}{g.vehicle_no && ` · vehicle ${g.vehicle_no}`}</span></div>
        <div className="panel-body table-wrap">
          <table className="data">
            <thead><tr><th>Item</th><th className="r">Received</th><th className="r">Rejected</th><th className="r">Accepted</th><th className="r">Landed rate</th><th className="r">Value</th><th className="r">Billed</th></tr></thead>
            <tbody>
              {g.lines.map((l) => (
                <tr key={l.material_id}>
                  <td>{l.name}<span className="sub">{l.category_label}{l.reject_reason ? ` · rejected: ${l.reject_reason}` : ""}</span>
                    {l.serials.length > 0 && <span className="sub">Serials: {l.serials.join(", ")}</span>}</td>
                  <td className="r num nowrap">{l.received} {l.unit}</td>
                  <td className={`r num${Number(l.rejected) ? " bad-text" : ""}`}>{Number(l.rejected) ? l.rejected : "–"}</td>
                  <td className="r num">{l.accepted}</td>
                  <td className="r num">{inr2(l.landed_rate ?? l.rate)}{l.landed_rate && l.landed_rate !== l.rate && <span className="sub">order {inr2(l.rate)}</span>}</td>
                  <td className="r num">{inr(Number(l.accepted) * Number(l.landed_rate ?? l.rate))}</td>
                  <td className="r num">{l.billed ?? "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {g.note && <p className="inbox-reason">“{g.note}”</p>}
        </div>
      </section>
      <div className="grid-2">
        <section className="panel" aria-labelledby="ga-h">
          <div className="panel-head"><h2 id="ga-h">In the books</h2></div>
          <div className="panel-body">
            <p>{g.location === "site" ? `Received at site, so charged to ${g.project} the same day.` : g.location === "office" ? `Received at the office: ${g.project_name}.` : "Received into the store: stock until issued to a project."}</p>
            <p className="muted">Journals: {g.journals.join(", ")}. {inr(g.value)} to goods received, not yet billed; {inr(g.unbilled_value)} of it still to bill.</p>
          </div>
        </section>
        <section className="panel" aria-labelledby="gf-h">
          <div className="panel-head"><h2 id="gf-h">Challan and photos</h2></div>
          <div className="panel-body"><RecordFiles entity="goods_receipt" id={g.id} canEdit={canAttach} /></div>
        </section>
      </div>
    </div>
  );
}

export function GoodsReceiptPrint() {
  const { id = "" } = useParams();
  const signedIn = !!session.user();
  const q = useQuery({ queryKey: ["supply", "receipt", id], queryFn: () => api<Detail>(`/api/supply/receipts/${id}/detail`), enabled: signedIn });
  const brand = useLetterhead();
  useEffect(() => { if (q.data) document.title = `${q.data.number} goods receipt note`; }, [q.data]);
  if (!signedIn) return <Navigate to="/login" replace />;
  if (q.isLoading || brand.isLoading) return <p className="proposal-loading">Preparing the receipt note…</p>;
  if (!brand.data || !q.data) return <p className="proposal-loading">The receipt note could not be loaded. Reload the page.</p>;
  const g = q.data;
  return (
    <DocumentPage brand={brand.data} back={`/app/procurement/receipts/${g.id}`} backLabel="Back to the receipt" hint="For the store file. Choose Print, then Save as PDF as the printer.">
      <DocHeader brand={brand.data} refs={[["Goods receipt", g.number], ["Date", date(g.received_on)], ["Order", g.order_number ?? ""], ["Challan", g.challan_no]]} />
      <section className="pp-parties">
        <div><div className="pp-small">From (vendor)</div><div className="pp-customer pp-customer-s">{g.vendor}</div>{g.vehicle_no && <div className="pp-small">Vehicle {g.vehicle_no}</div>}</div>
        <div><div className="pp-small">Received at</div><div className="pp-customer pp-customer-s">{g.location === "site" ? `${g.project_name}, ${g.customer}` : g.location === "office" ? "Our office" : "Our store"}</div>
          <div className="pp-small">{g.project ? `Project ${g.project}${g.location === "site" ? `, ${g.city}` : ""}` : g.project_name}</div></div>
      </section>
      <section className="pp-title"><h1>Goods receipt note</h1></section>
      <table className="pp-table">
        <thead><tr><th>#</th><th>Description</th><th className="r">Received</th><th className="r">Rejected</th><th className="r">Accepted</th></tr></thead>
        <tbody>
          {g.lines.map((l, i) => (
            <tr key={l.material_id}><td>{i + 1}</td>
              <td>{l.name}{l.reject_reason && <span className="pp-line-text pp-small">Rejected: {l.reject_reason}</span>}
                {l.serials.length > 0 && <span className="pp-line-text pp-small">Serial numbers: {l.serials.join(", ")}</span>}</td>
              <td className="r">{l.received} {l.unit}</td><td className="r">{Number(l.rejected) ? l.rejected : "–"}</td><td className="r">{l.accepted}</td></tr>
          ))}
        </tbody>
      </table>
      {g.note && <p className="pp-small" style={{ marginTop: 10 }}>Note: {g.note}</p>}
      <p className="pp-small" style={{ marginTop: 10 }}>Received and checked by {g.created_by}. Rejected material was returned with the vehicle.</p>
      <DocFooter brand={brand.data} counterparty={g.vendor ?? "the vendor"} />
    </DocumentPage>
  );
}

// ---- Ledger: stock summary and stock cards --------------------------------------------------------------------

type SummaryRow = { item_code: string; name: string; unit: string; location: string; location_label: string; opening: string; opening_value: string; in: string; in_value: string; out: string; out_value: string; closing: string; closing_value: string };
type Card = { item_code: string; name: string; unit: string; location: string; opening: { qty: string; value: string }; closing: { qty: string; value: string };
  rows: { date: string; kind_label: string; document: string; ref_type: string; ref_id: string; project: string | null; in: string; out: string; rate: string; value_in: string; value_out: string; balance: string; balance_value: string }[] };

export function ProcurementLedger() {
  const [f, setF] = useState({ date_from: "", date_to: "", location: "" });
  const qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString();
  const q = useQuery({ queryKey: ["supply", "summary", qs], queryFn: () => api<{ rows: SummaryRow[]; locations: string[] }>(`/api/supply/stock-summary${qs ? `?${qs}` : ""}`) });
  const [card, setCard] = useState<{ item: string; location: string } | null>(null);
  const [search, setSearch] = useListQuery();
  const rows = (q.data?.rows ?? []).filter((r) => matches(search, r.item_code, r.name, r.location_label));
  const sum = (k: keyof SummaryRow) => rows.reduce((t, r) => t + Number(r[k]), 0);
  return (
    <ProcurementShell title="Procurement" summary="Stock in and out for a period, by item and location, at landed cost. Open an item for its stock card.">
      <section className="panel" aria-labelledby="ls-h">
        <div className="panel-head"><h2 id="ls-h">Stock movement summary</h2><span className="aside">Closing value {inr(sum("closing_value"))}</span></div>
        <div className="panel-body">
          <ListTools q={search} setQ={setSearch} placeholder="Search item code, name or location"
                     shown={rows.length} total={q.data?.rows.length ?? 0} noun="lines" />
          <div className="filter-row">
            <label className="inline-field">From <input type="date" value={f.date_from} onChange={(e) => setF({ ...f, date_from: e.target.value })} /></label>
            <label className="inline-field">To <input type="date" value={f.date_to} onChange={(e) => setF({ ...f, date_to: e.target.value })} /></label>
            <select aria-label="Location" value={f.location} onChange={(e) => setF({ ...f, location: e.target.value })}>
              <option value="">Store and all sites</option>
              {(q.data?.locations ?? []).map((l) => <option key={l} value={l}>{l === "STORE" ? "Store" : `${l} site`}</option>)}
            </select>
          </div>
          {q.isLoading ? <Loading /> : rows.length === 0 ? <p className="empty">{search ? "No items match the search." : "No stock movements in this period."}</p> : (
            <div className="table-wrap">
              <table className="data">
                <thead><tr><th>Item</th><th>Location</th><th className="r">Opening</th><th className="r">In</th><th className="r">Out</th><th className="r">Closing</th><th className="r">Closing value</th></tr></thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.item_code + r.location}>
                      <td><button className="link-btn strong" onClick={() => setCard({ item: r.item_code, location: r.location })}>{r.item_code}</button><span className="sub">{r.name}</span></td>
                      <td>{r.location_label}</td>
                      <td className="r num">{Number(r.opening) ? r.opening : "–"}</td>
                      <td className="r num">{Number(r.in) ? r.in : "–"}</td>
                      <td className="r num">{Number(r.out) ? r.out : "–"}</td>
                      <td className="r num nowrap"><strong>{r.closing}</strong> {r.unit}</td>
                      <td className="r num">{inr(r.closing_value)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="fine">Material at a project's site has been charged to that project; the store holds stock not yet issued.</p>
        </div>
      </section>
      {card && <StockCard item={card.item} location={card.location} from={f.date_from} to={f.date_to} onClose={() => setCard(null)} />}
    </ProcurementShell>
  );
}

function StockCard({ item, location, from, to, onClose }: { item: string; location: string; from: string; to: string; onClose: () => void }) {
  const qs = new URLSearchParams({ item, location, ...(from ? { date_from: from } : {}), ...(to ? { date_to: to } : {}) }).toString();
  const q = useQuery({ queryKey: ["supply", "card", qs], queryFn: () => api<Card>(`/api/supply/stock-card?${qs}`) });
  const c = q.data;
  return (
    <Dialog title={c ? `${c.item_code}: ${c.name}, ${location === "STORE" ? "store" : `${location} site`}` : "Stock card"} onClose={onClose} wide>
      {!c ? <Loading /> : (
        <div className="table-wrap">
          <table className="data">
            <thead><tr><th>Date</th><th>Movement</th><th className="r">In</th><th className="r">Out</th><th className="r">Rate</th><th className="r">Balance</th><th className="r">Value</th></tr></thead>
            <tbody>
              <tr className="row-off"><td colSpan={5}>Opening balance</td><td className="r num">{c.opening.qty}</td><td className="r num">{inr(c.opening.value)}</td></tr>
              {c.rows.map((r, i) => (
                <tr key={i}>
                  <td className="nowrap">{date(r.date)}</td>
                  <td>{r.kind_label}<span className="sub">{r.ref_type === "goods_receipt" ? <Link to={`/app/procurement/receipts/${r.ref_id}`}>{r.document}</Link> : r.document}{r.project ? ` · ${r.project}` : ""}</span></td>
                  <td className="r num">{r.in}</td><td className="r num">{r.out}</td><td className="r num">{inr2(r.rate)}</td>
                  <td className="r num"><strong>{r.balance}</strong></td><td className="r num">{inr(r.balance_value)}</td>
                </tr>
              ))}
              <tr><td colSpan={5}><strong>Closing balance</strong></td><td className="r num"><strong>{c.closing.qty}</strong> {c.unit}</td><td className="r num"><strong>{inr(c.closing.value)}</strong></td></tr>
            </tbody>
          </table>
        </div>
      )}
    </Dialog>
  );
}

// ---- Finance: the two monthly checks -------------------------------------------------------------------------

type Checks = {
  stock: { accounts: string[]; ledger_store: string; books_store: string; difference: string; site_in_books: string; ok: boolean; earlier: { warehouse: string; value: string }[]; earlier_total: string };
  grni: { as_of: string; rows: { order_id: string; order: string; vendor: string; project: string; value: string; oldest: string; receipts: string[]; age_days: number; bucket: string; held_bill: string | null }[];
    buckets: Record<string, string>; total: string; books: string; books_orders: string; outside_orders: string; difference: string; ok: boolean };
};

export function FinanceStockChecks() {
  const [asOf, setAsOf] = useState("");
  const q = useQuery({ queryKey: ["supply", "checks", asOf], queryFn: () => api<Checks>(`/api/supply/checks${asOf ? `?as_of=${asOf}` : ""}`) });
  return (
    <FinanceShell title="Finance" summary="Two checks for month end: the store against the stock accounts, and goods received but not yet billed.">
      {() => q.isLoading ? <Loading /> : q.error || !q.data ? <LoadError message={(q.error as Error)?.message ?? ""} /> : (
        <>
          <section className="panel" aria-labelledby="ck1">
            <div className="panel-head"><h2 id="ck1">Store stock against the books</h2>
              <span className={q.data.stock.ok ? "pill pill-good" : "pill pill-critical"}>{q.data.stock.ok ? "Agrees" : "Does not agree"}</span></div>
            <div className="panel-body">
              <dl className="po-total po-total-left">
                <dt>Store stock (stock ledger)</dt><dd>{inr2(q.data.stock.ledger_store)}</dd>
                <dt>Stock accounts {q.data.stock.accounts.join(" and ")}, store</dt><dd>{inr2(q.data.stock.books_store)}</dd>
                <dt>Difference</dt><dd className={Number(q.data.stock.difference) ? "bad-text" : "good-text"}>{inr2(q.data.stock.difference)}</dd>
                <dt>Left at project sites in stock accounts</dt><dd className={Number(q.data.stock.site_in_books) ? "bad-text" : ""}>{inr2(q.data.stock.site_in_books)}</dd>
              </dl>
              {q.data.stock.earlier.length > 0 && (
                <p className="fine">The stock accounts also hold {inr2(q.data.stock.earlier_total)} entered before store tracking ({q.data.stock.earlier.map((e) => `${e.warehouse} ${inr(e.value)}`).join(", ")}). Bring it into the store by stock count when the store starts, so it is tracked from then on.</p>
              )}
            </div>
          </section>
          <section className="panel" aria-labelledby="ck2">
            <div className="panel-head"><h2 id="ck2">Goods received, not yet billed</h2>
              <span className={q.data.grni.ok ? "pill pill-good" : "pill pill-critical"}>{q.data.grni.ok ? "Agrees with the books" : "Does not agree"}</span></div>
            <div className="panel-body">
              <div className="filter-row"><label className="inline-field">As of <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} /></label></div>
              <div className="kpis-inline">
                {Object.entries(q.data.grni.buckets).map(([k, v]) => <div key={k}><span className="muted">{k} days</span><strong>{inr(v)}</strong></div>)}
                <div><span className="muted">Total</span><strong>{inr(q.data.grni.total)}</strong></div>
              </div>
              {q.data.grni.rows.length === 0 ? <p className="empty">Every receipt has been billed.</p> : (
                <div className="table-wrap">
                  <table className="data">
                    <thead><tr><th>Order</th><th>Vendor</th><th>Project</th><th className="r">Not billed</th><th className="r">Oldest receipt</th><th>Note</th></tr></thead>
                    <tbody>{q.data.grni.rows.map((r) => (
                      <tr key={r.order_id}>
                        <td><Link to={`/app/procurement/orders/${r.order_id}`}><strong>{r.order}</strong></Link><span className="sub">{r.receipts.join(", ")}</span></td>
                        <td>{r.vendor}</td><td>{r.project ?? "Office or asset"}</td><td className="r num">{inr(r.value)}</td>
                        <td className={`r num${r.age_days > 30 ? " bad-text" : ""}`}>{date(r.oldest)}<span className="sub">{r.age_days} days</span></td>
                        <td>{r.held_bill ? <span className="pill pill-critical">Bill of {inr(r.held_bill)} held</span> : <span className="muted">Waiting for the supplier's bill</span>}</td>
                      </tr>
                    ))}</tbody>
                  </table>
                </div>
              )}
              <dl className="po-total po-total-left">
                <dt>In the books from purchase orders</dt><dd>{inr2(q.data.grni.books_orders)}</dd>
                <dt>Difference from the list above</dt><dd className={Number(q.data.grni.difference) ? "bad-text" : "good-text"}>{inr2(q.data.grni.difference)}</dd>
                {Number(q.data.grni.outside_orders) !== 0 && <><dt>Entered in Finance without a purchase order</dt><dd>{inr2(q.data.grni.outside_orders)}</dd></>}
              </dl>
              <p className="fine">At month end, this list is the accrual for goods received but not yet billed. Chase anything over 30 days with the supplier.</p>
            </div>
          </section>
        </>
      )}
    </FinanceShell>
  );
}
