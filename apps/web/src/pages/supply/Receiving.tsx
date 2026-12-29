import { ListTools, matches, useListQuery } from "../../components/ListTools";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Dialog } from "../../components/Dialog";
import { RecordFiles } from "../../components/RecordFiles";
import { api } from "../../lib/api";
import { allows, useMe } from "../../lib/access";
import { ago, date, inr, inr2 } from "../../lib/format";
import {
  BillMatch, IssueReqDetail, MATCH_PILL, Order, RECEIPT_LABEL, Receipt, Receiving, StockLine, useBills, useReceiving, useStock,
} from "../../lib/supply";
import { LoadError, Loading } from "../Dashboard";
import { Notice, ProcurementShell, errorText } from "./ProcurementPages";
import { ChallanLink } from "./Challans";

const today = () => new Date().toISOString().slice(0, 10);
const RECEIPT_PILL = { none: "pill", partial: "pill pill-warning", full: "pill pill-good", closed: "pill" } as const;

function invalidate(qc: ReturnType<typeof useQueryClient>) {
  qc.invalidateQueries({ queryKey: ["supply"] });
  qc.invalidateQueries({ queryKey: ["approvals"] });
  qc.invalidateQueries({ queryKey: ["fin"] });
}

// ---- on an approved order: what has arrived and what has been billed ------------------------------------

export function ReceivingPanel({ order }: { order: Order }) {
  const q = useReceiving(order.id);
  const me = useMe().data;
  const [modal, setModal] = useState<"receive" | "bill" | { bill: BillMatch; release: boolean } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const r = q.data;
  const canReceive = (allows(me, "supply", "edit") || allows(me, "projects", "edit")) && r.status !== "full" && r.status !== "closed";
  const canBill = allows(me, "finance", "edit") && r.lines.some((l) => Number(l.to_bill) > 0);
  const canCancel = allows(me, "supply", "edit") || allows(me, "finance", "edit");
  return (
    <>
      <Notice text={notice} onClose={() => setNotice(null)} />
      <section className="panel" aria-labelledby="rcv-h">
        <div className="panel-head">
          <h2 id="rcv-h">Received and billed</h2>
          <div className="head-actions">
            <span className={RECEIPT_PILL[r.status]}>{RECEIPT_LABEL[r.status]}</span>
            {canBill && <button className="btn btn-small btn-ghost" onClick={() => setModal("bill")}>Match a supplier bill</button>}
            {canReceive && <button className="btn btn-small btn-primary" onClick={() => setModal("receive")}>Record goods received</button>}
          </div>
        </div>
        <div className="panel-body table-wrap">
          <table className="data">
            <thead><tr><th>Item</th><th className="r">Ordered</th><th className="r">Accepted</th><th className="r">Rejected</th><th className="r">Still to come</th><th className="r" title="Includes bills held for the Finance head">On bills</th><th className="r">To bill</th></tr></thead>
            <tbody>
              {r.lines.map((l) => (
                <tr key={l.material_id}>
                  <td>{l.name}{l.serials_required && <span className="sub">Serial numbers required</span>}</td>
                  <td className="r num nowrap">{l.ordered} {l.unit}</td>
                  <td className="r num">{Number(l.accepted) ? l.accepted : "–"}</td>
                  <td className={`r num${Number(l.rejected) ? " bad-text" : ""}`}>{Number(l.rejected) ? l.rejected : "–"}</td>
                  <td className="r num"><strong>{l.to_receive}</strong></td>
                  <td className="r num">{Number(l.billed) ? l.billed : "–"}</td>
                  <td className="r num">{l.to_bill}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {r.receipts.length > 0 && (
        <section className="panel" aria-labelledby="grn-h">
          <div className="panel-head"><h2 id="grn-h">Goods receipts</h2><span className="aside">{r.receipts.length}</span></div>
          <div className="panel-body"><ReceiptList rows={r.receipts} /></div>
        </section>
      )}

      {r.bills.length > 0 && (
        <section className="panel" aria-labelledby="bill-h">
          <div className="panel-head"><h2 id="bill-h">Supplier bills</h2><span className="aside">Checked against this order and what was accepted</span></div>
          <div className="panel-body"><BillList rows={r.bills} canCancel={canCancel} onDecide={(bill, release) => setModal({ bill, release })} /></div>
        </section>
      )}

      {modal === "receive" && <ReceiveDialog order={order} r={r} onClose={() => setModal(null)} onDone={(m) => { setModal(null); setNotice(m); }} />}
      {modal === "bill" && <BillDialog order={order} r={r} onClose={() => setModal(null)} onDone={(m) => { setModal(null); setNotice(m); }} />}
      {modal && typeof modal === "object" && <DecideBill {...modal} releaser={r.releaser} onClose={() => setModal(null)} onDone={(m) => { setModal(null); setNotice(m); }} />}
    </>
  );
}

export function ReceiptList({ rows, showOrder = false }: { rows: Receipt[]; showOrder?: boolean }) {
  const [open, setOpen] = useState<string | null>(null);
  const me = useMe().data;
  const canAttach = !!me && (allows(me, "supply", "edit") || allows(me, "projects", "edit"));
  return (
    <ul className="inbox">
      {rows.map((g) => (
        <li key={g.id}>
          <div>
            <Link to={`/app/procurement/receipts/${g.id}`}><strong>{g.number}</strong></Link> · {date(g.received_on)} · {g.location === "site" ? `at the ${g.project} site` : g.location === "office" ? "at the office" : "at the store"}
            {showOrder && <> · <Link to={`/app/procurement/orders/${g.order_id}`}>{g.order_number}</Link> {g.vendor}</>}
            <div className="muted">Challan {g.challan_no}{g.vehicle_no && `, vehicle ${g.vehicle_no}`} · {inr(g.value)} accepted at landed cost · by {g.created_by}</div>
            <div className="muted">{g.lines.map((l) => `${l.name}: ${l.accepted} ${l.unit} accepted${Number(l.rejected) ? `, ${l.rejected} rejected (${l.reject_reason})` : ""}`).join("; ")}</div>
            {g.note && <p className="inbox-reason">“{g.note}”</p>}
            {open === g.id && (
              <div className="grn-more">
                {g.lines.filter((l) => l.serials.length).map((l) => (
                  <p key={l.material_id} className="fine"><strong>{l.name} serial numbers:</strong> {l.serials.join(", ")}</p>
                ))}
                <RecordFiles entity="goods_receipt" id={g.id} canEdit={canAttach} />
              </div>
            )}
          </div>
          <div className="inbox-act">
            {g.rejected && <span className="pill pill-critical">Some rejected</span>}
            <button className="btn btn-small btn-ghost" aria-expanded={open === g.id} onClick={() => setOpen(open === g.id ? null : g.id)}>
              {open === g.id ? "Hide" : "Serials and photos"}</button>
          </div>
        </li>
      ))}
    </ul>
  );
}

export function BillList({ rows, canCancel, onDecide, showOrder = false }: {
  rows: BillMatch[]; canCancel: boolean; onDecide: (b: BillMatch, release: boolean) => void; showOrder?: boolean;
}) {
  return (
    <ul className="inbox">
      {rows.map((b) => (
        <li key={b.id}>
          <div>
            <strong>Invoice {b.reference}</strong> · {date(b.bill_date)} · {inr2(b.taxable)} before GST, {inr2(b.gst)} GST
            {showOrder && <> · <Link to={`/app/procurement/orders/${b.order_id}`}>{b.order_number}</Link> {b.vendor}</>}
            <div className="muted">{b.lines.map((l) => `${l.name}: ${l.qty} ${l.unit} at ${inr2(l.rate)}`).join("; ")} · entered by {b.created_by}, {ago(b.created_at)}</div>
            {b.charges.length > 0 && <div className="muted">Charges: {b.charges.map((c) => `${c.label} ${inr2(c.amount)}`).join("; ")}</div>}
            {b.problems.length > 0 && <ul className="change-list">{b.problems.map((p) => <li key={p} className="bad-text">{p}</li>)}</ul>}
            {b.bill_number && <div className="muted">In Finance as {b.bill_number}{b.status === "released" && b.decided_by ? `; released by ${b.decided_by}: “${b.decision_note}”` : ""}</div>}
            {b.price_difference && Number(b.price_difference) !== 0 && (
              <div className={Number(b.price_difference) > 0 ? "bad-text" : "good-text"}>
                {Number(b.price_difference) > 0 ? "Over" : "Under"} the order value of {inr2(b.order_value ?? "0")} by {inr2(Math.abs(Number(b.price_difference)))}, {Number(b.price_difference) > 0 ? "charged to" : "credited to"} {b.project ?? b.charge_label ?? "the project"}
              </div>
            )}
            {b.status === "cancelled" && <div className="muted">Cancelled by {b.decided_by}: “{b.decision_note}”</div>}
          </div>
          <div className="inbox-act">
            <span className={MATCH_PILL[b.status]}>{b.status_label}</span>
            {b.status === "held" && canCancel && <button className="btn btn-small btn-ghost" onClick={() => onDecide(b, false)}>Cancel</button>}
            {b.can_release && <button className="btn btn-small btn-primary" onClick={() => onDecide(b, true)}>Release for payment</button>}
          </div>
        </li>
      ))}
    </ul>
  );
}

function ReceiveDialog({ order, r, onClose, onDone }: { order: Order; r: Receiving; onClose: () => void; onDone: (m: string) => void }) {
  const qc = useQueryClient();
  const open = r.lines.filter((l) => Number(l.to_receive) > 0);
  const [f, setF] = useState({ location: order.deliver_to, received_on: today(), challan_no: "", vehicle_no: "", note: "" });
  const [lines, setLines] = useState(Object.fromEntries(open.map((l) => [l.material_id, { received: "", rejected: "", reject_reason: "", serials: "" }])));
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<Receipt>(`/api/supply/orders/${order.id}/receipts`, {
      method: "POST", body: JSON.stringify({ ...f, lines: Object.entries(lines).map(([material_id, x]) => ({ material_id, ...x })) }),
    }),
    onSuccess: (g) => { invalidate(qc); onDone(`${g.number} recorded: ${inr(g.value)} accepted${g.location === "site" ? ` and charged to ${g.project}` : g.location === "office" ? ` at the office, ${order.charge_to === "asset" ? "as a company asset" : `charged to ${order.cost_centre}`}` : " into the store"}.`); },
    onError: (e) => setError(errorText(e)),
  });
  const set = (id: string, k: string, v: string) => setLines({ ...lines, [id]: { ...lines[id], [k]: v } });
  return (
    <Dialog title={`Goods received against ${order.number}`} onClose={onClose} wide>
      <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
        <div className="form-grid">
          {order.project ? (
          <label className="field"><span className="field-label">Received at</span>
            <select value={f.location} onChange={(e) => setF({ ...f, location: e.target.value as "site" | "store" })}>
              <option value="site">{order.project} site (charged to the project now)</option><option value="store">Our store (into stock)</option>
            </select></label>) : <div className="field"><span className="field-label">Received at</span><span>The office ({order.charge_label})</span></div>}
          <label className="field"><span className="field-label">Date received</span>
            <input type="date" max={today()} value={f.received_on} onChange={(e) => setF({ ...f, received_on: e.target.value })} /></label>
          <label className="field"><span className="field-label">Delivery challan number<span className="req" aria-label="required"> *</span></span>
            <input value={f.challan_no} onChange={(e) => setF({ ...f, challan_no: e.target.value })} /></label>
          <label className="field"><span className="field-label">Vehicle number</span>
            <input value={f.vehicle_no} onChange={(e) => setF({ ...f, vehicle_no: e.target.value })} /></label>
        </div>
        {open.map((l) => {
          const x = lines[l.material_id];
          const rec = Number(x.received || 0), rej = Number(x.rejected || 0);
          const accepted = Math.max(rec - rej, 0);
          return (
            <fieldset key={l.material_id} className="rcv-line">
              <legend><strong>{l.name}</strong> <span className="muted">{l.to_receive} {l.unit} still to come</span></legend>
              <div className="rcv-grid">
                <label className="field"><span className="field-label">Received</span>
                  <input className="num-in" inputMode="decimal" value={x.received} onChange={(e) => set(l.material_id, "received", e.target.value)} /></label>
                <label className="field"><span className="field-label">Rejected</span>
                  <input className="num-in" inputMode="decimal" value={x.rejected} onChange={(e) => set(l.material_id, "rejected", e.target.value)} /></label>
                <div className="field"><span className="field-label">Accepted</span><strong className="rcv-acc">{accepted} {l.unit}</strong></div>
                {rej > 0 && <label className="field rcv-wide"><span className="field-label">Why rejected<span className="req" aria-label="required"> *</span></span>
                  <input value={x.reject_reason} placeholder="Damaged in transit, wrong make, short…" onChange={(e) => set(l.material_id, "reject_reason", e.target.value)} /></label>}
                {l.serials_allowed && accepted > 0 && (
                  <label className="field rcv-wide"><span className="field-label">Serial numbers{l.serials_required && <span className="req" aria-label="required"> *</span>}</span>
                    <textarea rows={3} value={x.serials} onChange={(e) => set(l.material_id, "serials", e.target.value)}
                              placeholder="One per line, or separated by commas. Paste from the challan or a scanner." />
                    <span className="field-hint">{x.serials.split(/[\s,;]+/).filter(Boolean).length} of {accepted} entered{l.serials_required ? "" : " (optional for modules)"}</span></label>
                )}
              </div>
            </fieldset>
          );
        })}
        <label className="field"><span className="field-label">Note</span>
          <input value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} placeholder="Anything the store or Finance should know" /></label>
        <p className="field-hint">Attach the challan and photos to the receipt once it is recorded.</p>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending}>Record receipt</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

type Check = { lines: { name: string; amount: string; problems: string[] }[]; taxable: string; gst: string; problems: string[]; matches: boolean };

function BillDialog({ order, r, onClose, onDone }: { order: Order; r: Receiving; onClose: () => void; onDone: (m: string) => void }) {
  const qc = useQueryClient();
  const open = r.lines.filter((l) => Number(l.to_bill) > 0);
  const [f, setF] = useState({ reference: "", bill_date: today(), taxable: "", gst: "" });
  const rateOf = Object.fromEntries(order.lines.map((l) => [l.material_id, Number(l.gst_rate)]));
  const [lines, setLines] = useState(Object.fromEntries(open.map((l) => [l.material_id, { qty: l.to_bill, rate: l.rate }])));
  const [check, setCheck] = useState<Check | null>(null);
  const [error, setError] = useState<string | null>(null);
  const billable = order.charges.filter((c) => c.basis === "amount" || c.basis === "percent");
  const [charges, setCharges] = useState<Record<string, string>>(Object.fromEntries(billable.map((c) => [c.label, ""])));
  const body = () => JSON.stringify({ ...f, lines: Object.entries(lines).map(([material_id, x]) => ({ material_id, ...x })),
    charges: Object.entries(charges).map(([label, amount]) => ({ label, amount })) });
  const chargeSum = Object.values(charges).reduce((t, v) => t + Number(v || 0), 0);
  const sum = Object.values(lines).reduce((t, x) => t + Number(x.qty || 0) * Number(x.rate || 0), 0) + chargeSum;
  const expectedGst = Object.entries(lines).reduce((t, [id, x]) => t + Number(x.qty || 0) * Number(x.rate || 0) * (rateOf[id] ?? 0) / 100, 0)
    + chargeSum * Number(order.gst_rate) / 100;
  const runCheck = useMutation({
    mutationFn: () => api<Check>(`/api/supply/orders/${order.id}/bills/check`, { method: "POST", body: body() }),
    onSuccess: (c) => { setCheck(c); setError(null); }, onError: (e) => setError(errorText(e)),
  });
  const save = useMutation({
    mutationFn: () => api<BillMatch>(`/api/supply/orders/${order.id}/bills`, { method: "POST", body: body() }),
    onSuccess: (b) => { invalidate(qc); onDone(b.status === "matched" ? `Invoice ${b.reference} matches. Recorded in Finance as ${b.bill_number}, ready for payment.`
      : `Invoice ${b.reference} does not match, so it is held for the ${r.releaser}.`); },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={`Match a supplier bill to ${order.number}`} onClose={onClose} wide>
      <form onSubmit={(e) => { e.preventDefault(); setError(null); save.mutate(); }} noValidate>
        <p className="muted">Enter the bill as the supplier wrote it. It is checked against the order rate and the goods accepted and not yet billed.</p>
        <div className="form-grid">
          <label className="field"><span className="field-label">Supplier's invoice number<span className="req" aria-label="required"> *</span></span>
            <input value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} /></label>
          <label className="field"><span className="field-label">Invoice date</span>
            <input type="date" max={today()} value={f.bill_date} onChange={(e) => setF({ ...f, bill_date: e.target.value })} /></label>
          <label className="field"><span className="field-label">Total before GST on the invoice<span className="req" aria-label="required"> *</span></span>
            <input inputMode="decimal" value={f.taxable} placeholder={sum ? String(sum) : ""} onChange={(e) => setF({ ...f, taxable: e.target.value })} /></label>
          <label className="field"><span className="field-label">GST on the invoice (₹)<span className="req" aria-label="required"> *</span></span>
            <input inputMode="decimal" value={f.gst} placeholder={expectedGst ? expectedGst.toFixed(2) : ""} onChange={(e) => { setF({ ...f, gst: e.target.value }); setCheck(null); }} />
            <span className="field-hint">At the items' rates it should be {inr2(expectedGst)}.</span></label>
        </div>
        <div className="table-wrap">
          <table className="data order-lines">
            <thead><tr><th>Item</th><th className="r">Accepted, not billed</th><th className="r">Quantity billed</th><th className="r">Rate billed</th><th className="r">Amount</th></tr></thead>
            <tbody>
              {open.map((l) => {
                const x = lines[l.material_id];
                return (
                  <tr key={l.material_id}>
                    <td>{l.name}<span className="sub">Order rate {inr2(l.rate)} · GST {rateOf[l.material_id]}%</span></td>
                    <td className="r num">{l.to_bill} {l.unit}</td>
                    <td className="r"><input className="num-in" aria-label={`Quantity billed for ${l.name}`} inputMode="decimal" value={x.qty}
                                             onChange={(e) => { setLines({ ...lines, [l.material_id]: { ...x, qty: e.target.value } }); setCheck(null); }} /></td>
                    <td className="r"><input className="num-in" aria-label={`Rate billed for ${l.name}`} inputMode="decimal" value={x.rate}
                                             onChange={(e) => { setLines({ ...lines, [l.material_id]: { ...x, rate: e.target.value } }); setCheck(null); }} /></td>
                    <td className="r num">{inr2(Number(x.qty || 0) * Number(x.rate || 0))}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {order.charges.length > 0 && (
          <div className="bill-charges">
            <h3 className="vd-section">Charges on the invoice</h3>
            {billable.map((c) => (
              <label key={c.label} className="promised-row"><span>{c.label}<span className="sub">On the order: {inr2(c.amount ?? "0")}</span></span>
                <input className="num-in" inputMode="decimal" aria-label={`${c.label} billed`} placeholder="0" value={charges[c.label]}
                       onChange={(e) => { setCharges({ ...charges, [c.label]: e.target.value }); setCheck(null); }} /></label>
            ))}
            {order.charges.filter((c) => !billable.includes(c)).map((c) => <p key={c.label} className="fine">{c.label}: {(c.basis_label ?? "").toLowerCase()}, so the supplier should not bill it.</p>)}
          </div>
        )}
        {check && (check.matches
          ? <div className="callout callout-good">It matches: quantities within what was accepted, rates at or below the order, same GST rate.</div>
          : <div className="callout"><strong>It does not match. Saving holds the bill for the {r.releaser}.</strong>
              <ul className="change-list">{check.problems.map((p) => <li key={p}>{p}</li>)}</ul></div>)}
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-ghost" type="button" disabled={runCheck.isPending || !f.taxable || !f.gst} onClick={() => runCheck.mutate()}>Check against the order</button>
          <button className="btn btn-primary" type="submit" disabled={save.isPending || !check}>{check && !check.matches ? "Save and hold" : "Save and send to Finance"}</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

function DecideBill({ bill, release, releaser, onClose, onDone }: { bill: BillMatch; release: boolean; releaser: string; onClose: () => void; onDone: (m: string) => void }) {
  const qc = useQueryClient();
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<BillMatch>(`/api/supply/bills/${bill.id}/${release ? "release" : "cancel"}`, { method: "POST", body: JSON.stringify({ note }) }),
    onSuccess: (b) => { invalidate(qc); onDone(release ? `Invoice ${b.reference} released. Recorded in Finance as ${b.bill_number}.` : `Invoice ${b.reference} cancelled.`); },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={release ? `Release invoice ${bill.reference} for payment` : `Cancel invoice ${bill.reference}`} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); m.mutate(); }} noValidate>
        <p>{bill.vendor}, {inr2(bill.taxable)} before GST. It does not match because:</p>
        <ul className="change-list">{bill.problems.map((p) => <li key={p} className="bad-text">{p}</li>)}</ul>
        <p className="muted">{release ? `Releasing records it in Finance as billed, so it can be paid. As the ${releaser}, say why that is right.`
          : "Cancel when the supplier will send a corrected invoice. Nothing is recorded in Finance."}</p>
        <label className="field"><span className="field-label">{release ? "Why it can be paid" : "Why it is cancelled"}<span className="req" aria-label="required"> *</span></span>
          <textarea className="full" rows={3} value={note} onChange={(e) => setNote(e.target.value)} /></label>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending}>{release ? "Release for payment" : "Cancel the invoice"}</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Back</button>
        </div>
      </form>
    </Dialog>
  );
}

// ---- Stock and Bills tabs --------------------------------------------------------------------------------

export function ProcurementStock() {
  const q = useStock();
  const me = useMe().data;
  const [issuing, setIssuing] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [search, setSearch] = useListQuery();
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const d = q.data;
  const store = d.store.filter((x) => matches(search, x.item_code, x.name, x.category_label, x.bought_for, ...x.serials));
  const receipts = d.receipts.filter((g) => matches(search, g.number, g.vendor, g.order_number, g.challan_no, g.project, ...g.lines.flatMap((l) => [l.name, ...l.serials])));
  const issues = d.issues.filter((x) => matches(search, x.number, x.project, x.created_by, ...x.lines.flatMap((l) => [l.name, ...(l.serials ?? [])])));
  const total = d.store.reduce((t, x) => t + Number(x.value), 0);
  return (
    <ProcurementShell title="Procurement" summary="What is in the store at average cost, what was received, and what was issued to site."
                      action={allows(me, "supply", "edit") && d.store.length > 0 ? <button className="btn btn-primary" onClick={() => setIssuing(true)}>Issue to a project</button> : undefined}>
      <Notice text={notice} onClose={() => setNotice(null)} />
      <ListTools q={search} setQ={setSearch} placeholder="Search item, serial number, receipt, issue or project"
                 shown={store.length + receipts.length + issues.length} total={d.store.length + d.receipts.length + d.issues.length} noun="entries" />
      <section className="panel" aria-labelledby="st-h">
        <div className="panel-head"><h2 id="st-h">In the store</h2><span className="aside">{inr(total)} at average cost</span></div>
        <div className="panel-body table-wrap">
          {search && store.length === 0 ? <p className="empty">Nothing in the store matches.</p> : d.store.length === 0 ? <p className="empty">The store is empty. Goods received at the store appear here.</p> : (
            <table className="data">
              <thead><tr><th>Item</th><th className="r">Quantity</th><th className="r">Average rate</th><th className="r">Value</th><th>Bought for</th></tr></thead>
              <tbody>{store.map((x) => (
                <tr key={x.item_code}><td>{x.name}<span className="sub">{x.category_label}</span></td><td className="r num nowrap">{x.qty} {x.unit}</td>
                  <td className="r num">{inr2(x.rate)}</td><td className="r num">{inr(x.value)}</td><td>{x.bought_for}</td></tr>
              ))}</tbody>
            </table>
          )}
        </div>
      </section>
      <section className="panel" aria-labelledby="gr-h">
        <div className="panel-head"><h2 id="gr-h">Goods received</h2><span className="aside">Recorded from an approved order</span></div>
        <div className="panel-body">{receipts.length ? <ReceiptList rows={receipts} showOrder /> : <p className="empty">{search ? "No receipts match." : "No goods received yet."}</p>}</div>
      </section>
      <section className="panel" aria-labelledby="is-h">
        <div className="panel-head"><h2 id="is-h">Issued to site</h2></div>
        <div className="panel-body">
          {issues.length === 0 ? <p className="empty">{search ? "No issues match." : "Nothing issued from the store yet."}</p> : (
            <ul className="inbox">{issues.map((x) => (
              <li key={x.id}><div><strong>{x.number}</strong> · {date(x.issued_on)} · to <Link to={`/app/procurement/projects/${x.project}`}>{x.project}</Link> · {inr(x.value)}
                {" · "}<ChallanLink kind="issue" refId={x.id} existing={d.challan_of?.[x.id]} canMake={allows(me, "supply", "edit")} />
                <div className="muted">{x.lines.map((l) => `${l.name}: ${l.qty} ${l.unit}${l.serials?.length ? ` (${l.serials.join(", ")})` : ""}`).join("; ")} · by {x.created_by}</div>
                {x.note && <p className="inbox-reason">“{x.note}”</p>}</div></li>
            ))}</ul>
          )}
        </div>
      </section>
      {issuing && <IssueDialog store={d.store} projects={d.projects} onClose={() => setIssuing(false)} onDone={(m) => { setIssuing(false); setNotice(m); }} />}
    </ProcurementShell>
  );
}

export function IssueDialog({ store, projects, request, onClose, onDone }: {
  store: StockLine[]; projects: { code: string; name: string }[]; request?: IssueReqDetail; onClose: () => void; onDone: (m: string) => void;
}) {
  const qc = useQueryClient();
  const [project, setProject] = useState(request?.project ?? "");
  // Against an approved request: only its items, prefilled with what is still to issue (up to what the store holds).
  const left = Object.fromEntries((request?.lines ?? []).map((l) => [l.item_code, l.left]));
  const rows = request ? store.filter((x) => Number(left[x.item_code] ?? 0) > 0) : store;
  const [qty, setQty] = useState<Record<string, string>>(() => Object.fromEntries(request ? rows.filter((x) => x.serials.length === 0)
    .map((x) => [x.item_code, String(Math.min(Number(left[x.item_code]), Number(x.qty)))]) : []));
  const [picked, setPicked] = useState<Record<string, string[]>>({});
  const [note, setNote] = useState("");
  const bySerial = (x: StockLine) => x.serials.length > 0;
  const toggle = (code: string, sn: string) => {
    const cur = picked[code] ?? [];
    const next = cur.includes(sn) ? cur.filter((x) => x !== sn) : [...cur, sn];
    setPicked({ ...picked, [code]: next });
    setQty({ ...qty, [code]: next.length ? String(next.length) : "" });
  };
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<{ number: string; value: string }>("/api/supply/issues", { method: "POST", body: JSON.stringify({
      project, note, request_id: request?.id, lines: Object.entries(qty).filter(([, v]) => Number(v) > 0).map(([item_code, v]) => ({ item_code, qty: v, serials: picked[item_code] ?? [] })) }) }),
    onSuccess: (r) => { invalidate(qc); onDone(`${r.number}: ${inr(r.value)} of material issued to ${project}, now charged to the project.`); },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={request ? `Issue against ${request.number}` : "Issue material to a project"} onClose={onClose} wide>
      <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
        {request ? <p className="muted">To {request.project} {request.project_name}. Issue all of it now or part of it; the rest stays open on the request.</p> : (
        <label className="field"><span className="field-label">To project</span>
          <select value={project} onChange={(e) => setProject(e.target.value)}>
            <option value="">Choose…</option>{projects.map((p) => <option key={p.code} value={p.code}>{p.code} {p.name}</option>)}
          </select></label>)}
        {request && rows.length === 0 && <p className="empty">None of the items still to issue are in the store.</p>}
        <div className="table-wrap">
          <table className="data order-lines">
            <thead><tr><th>Item</th>{request && <th className="r">Still to issue</th>}<th className="r">In store</th><th className="r">Issue</th></tr></thead>
            <tbody>{rows.map((x) => (
              <tr key={x.item_code}><td>{x.name}<span className="sub">Bought for {x.bought_for || "stock"}</span>
                {bySerial(x) && (
                  <fieldset className="serial-pick">
                    <legend className="sub">Tick the serial numbers going to site</legend>
                    {x.serials.map((sn) => (
                      <label key={sn}><input type="checkbox" checked={(picked[x.item_code] ?? []).includes(sn)} onChange={() => toggle(x.item_code, sn)} /> {sn}</label>
                    ))}
                  </fieldset>
                )}</td>{request && <td className="r num">{left[x.item_code]}</td>}<td className="r num">{x.qty} {x.unit}</td>
                <td className="r">{bySerial(x) ? <span className="num">{(picked[x.item_code] ?? []).length || "–"}</span> : (
                  <input className="num-in" aria-label={`Issue ${x.name}`} inputMode="decimal" value={qty[x.item_code] ?? ""}
                         onChange={(e) => setQty({ ...qty, [x.item_code]: e.target.value })} />)}</td></tr>
            ))}</tbody>
          </table>
        </div>
        <label className="field"><span className="field-label">Note</span><input value={note} onChange={(e) => setNote(e.target.value)} /></label>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending || !project}>Issue</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

export function ProcurementBills() {
  const q = useBills();
  const me = useMe().data;
  const [deciding, setDeciding] = useState<{ bill: BillMatch; release: boolean } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const held = q.data.bills.filter((b) => b.status === "held");
  const rest = q.data.bills.filter((b) => b.status !== "held");
  const canCancel = allows(me, "supply", "edit") || allows(me, "finance", "edit");
  return (
    <ProcurementShell title="Procurement" summary={`Supplier bills checked against the order and the goods accepted. Matching bills go to Finance; the rest wait for the ${q.data.releaser}.`}>
      <Notice text={notice} onClose={() => setNotice(null)} />
      <section className="panel" aria-labelledby="hb-h">
        <div className="panel-head"><h2 id="hb-h">Held: do not match</h2><span className="aside">{held.length}</span></div>
        <div className="panel-body">{held.length ? <BillList rows={held} showOrder canCancel={canCancel} onDecide={(bill, release) => setDeciding({ bill, release })} />
          : <p className="empty">No bills held.</p>}</div>
      </section>
      <section className="panel" aria-labelledby="ab-h">
        <div className="panel-head"><h2 id="ab-h">All bills</h2><span className="aside">Enter a bill from its purchase order</span></div>
        <div className="panel-body">{rest.length ? <BillList rows={rest} showOrder canCancel={false} onDecide={() => undefined} /> : <p className="empty">No bills yet.</p>}</div>
      </section>
      {deciding && <DecideBill {...deciding} releaser={q.data.releaser} onClose={() => setDeciding(null)} onDone={(m) => { setDeciding(null); setNotice(m); }} />}
    </ProcurementShell>
  );
}
