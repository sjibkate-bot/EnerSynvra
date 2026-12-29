import { ReactNode, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckIcon } from "../../components/Brand";
import { Dialog } from "../../components/Dialog";
import { ApiError, api } from "../../lib/api";
import { allows, useMe } from "../../lib/access";
import { ago, date, inr, inr2, inrCompact, stageLabel } from "../../lib/format";
import {
  CATEGORY_LABEL, CHARGE_BASES, CHARGE_KINDS, Category, Charge, ChargeBasis, Material, MaterialRequest, Money, RequestDetail, VendorPerformance, Order, OrderRow, REQUEST_PILL, STATUS_PILL, Supply, Vendor,
  useItemMaster, useItems, useOverview, useProjectProcurement, useSite, useVendors,
  Plan,
} from "../../lib/supply";
import { LoadError, Loading } from "../Dashboard";
import { ExtraLines, ForWhat, GLine, GeneralOrderDialog, NewPurchase, extraBody, forText } from "./General";
import { ProjectWorkOrders } from "./WorkOrders";
import { FilterSelect, ListTools, NoMatches, matches, useListQuery } from "../../components/ListTools";

const TABS = [
  { to: "/app/procurement", label: "Purchase orders" },
  { to: "/app/procurement/projects", label: "Projects" },
  { to: "/app/procurement/requests", label: "Requests" },
  { to: "/app/procurement/work-orders", label: "Work orders" },
  { to: "/app/procurement/receipts", label: "Receipts" },
  { to: "/app/procurement/stock", label: "Stock" },
  { to: "/app/procurement/issue-requests", label: "Issue requests" },
  { to: "/app/procurement/sites", label: "Sites" },
  { to: "/app/procurement/stock-control", label: "Stock control" },
  { to: "/app/procurement/challans", label: "Challans" },
  { to: "/app/procurement/solar", label: "Serials and warranty" },
  { to: "/app/procurement/ledger", label: "Ledger" },
  { to: "/app/procurement/bills", label: "Bills" },
  { to: "/app/procurement/vendors", label: "Vendors" },
  { to: "/app/procurement/items", label: "Items" },
];

function Shell({ title, summary, action, children }: { title: string; summary: string; action?: ReactNode; children: ReactNode }) {
  const path = useLocation().pathname;
  const current = TABS.slice(1).filter((t) => path === t.to || path.startsWith(t.to + "/"))
    .sort((a, b) => b.to.length - a.to.length)[0]?.to ?? "/app/procurement";
  return (
    <div className="page">
      <div className="page-head">
        <div><h1>{title}</h1><p>{summary}</p></div>
        {action && <div className="head-actions">{action}</div>}
      </div>
      <nav className="tabs" aria-label="Procurement sections">
        {TABS.map((t) => (
          <Link key={t.to} to={t.to} className={t.to === current ? "active" : undefined} aria-current={t.to === current ? "page" : undefined}>{t.label}</Link>
        ))}
      </nav>
      {children}
    </div>
  );
}

function Notice({ text, onClose }: { text: string | null; onClose: () => void }) {
  if (!text) return null;
  return <div className="notice" role="status"><CheckIcon />{text}<button className="link-btn" onClick={onClose}>Dismiss</button></div>;
}

function errorText(e: unknown) {
  return e instanceof ApiError ? e.message : "That did not work. Try again.";
}

export function OrderStatusPill({ o }: { o: Pick<OrderRow, "status" | "status_label" | "waiting_for" | "returned"> }) {
  if (o.status === "draft" && o.returned) return <span className="pill pill-critical">Sent back</span>;
  return <span className={STATUS_PILL[o.status]}>{o.status === "pending_approval" && o.waiting_for ? `Waiting for ${o.waiting_for}` : o.status_label}</span>;
}

function OrdersTable({ rows, showProject = true }: { rows: OrderRow[]; showProject?: boolean }) {
  if (rows.length === 0) return <p className="empty">No purchase orders yet.</p>;
  return (
    <div className="table-wrap">
      <table className="data">
        <thead><tr><th>Order</th>{showProject && <th>For</th>}<th>Vendor and lines</th><th>Status</th><th className="r">Before GST</th></tr></thead>
        <tbody>
          {rows.map((o) => (
            <tr key={o.id}>
              <td className="nowrap"><Link to={`/app/procurement/orders/${o.id}`}><strong>{o.number}</strong></Link><span className="sub">{ago(o.created_at)}</span></td>
              {showProject && <td>{o.project ? <><Link to={`/app/procurement/projects/${o.project}`}>{o.project}</Link><span className="sub">{o.project_name}</span></>
                : <span className="muted">{o.charge_label}</span>}</td>}
              <td>{o.vendor}<span className="sub">{o.summary}</span></td>
              <td><OrderStatusPill o={o} />{o.receipt && <span className="sub">{o.receipt === "full" ? "Fully received" : o.receipt === "partial" ? "Partly received" : "Not received yet"}</span>}</td>
              <td className="r num">{inr(o.taxable)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ---- Purchase orders ---------------------------------------------------------------------------

export function ProcurementOrders() {
  const q = useOverview();
  const me = useMe().data;
  const [filter, setFilter] = useState<"open" | "all">("open");
  const [adding, setAdding] = useState(false);
  const [search, setSearch] = useListQuery();
  const [vendor, setVendor] = useState("");
  const [forWhat, setForWhat] = useState("");
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const { orders, requests, policy } = q.data;
  const waiting = orders.filter((o) => o.status === "pending_approval");
  const drafts = orders.filter((o) => o.status === "draft");
  const approved = orders.filter((o) => o.status === "approved");
  const byStatus = filter === "open" ? orders.filter((o) => o.status === "draft" || o.status === "pending_approval") : orders;
  const shown = byStatus.filter((o) => (!vendor || o.vendor === vendor)
    && (!forWhat || (forWhat === "project" ? o.charge_to === "project" : forWhat.startsWith("p:") ? o.project === forWhat.slice(2) : o.charge_to === forWhat))
    && matches(search, o.number, o.vendor, o.project, o.project_name, o.charge_label, o.summary));
  const vendors = [...new Set(orders.map((o) => o.vendor))].sort();
  const projects = [...new Map(orders.filter((o) => o.project).map((o) => [o.project!, o.project_name ?? ""])).entries()].sort();
  const clear = () => { setSearch(""); setVendor(""); setForWhat(""); };
  const narrowed = !!(search || vendor || forWhat);
  const sum = (rows: OrderRow[]) => rows.reduce((t, o) => t + Number(o.taxable), 0);
  return (
    <Shell title="Procurement" summary={`Project orders come from each project's materials list; office items and company assets are ordered directly. ${policy.describe}.`}
           action={me && allows(me, "supply", "edit") ? <button className="btn btn-primary" onClick={() => setAdding(true)}>New purchase order</button> : undefined}>
      {adding && <NewPurchase kind="order" canOrder onClose={() => setAdding(false)} />}
      <section className="panel kpis" aria-label="Key figures">
        <Kpi label="Waiting for approval" value={inrCompact(sum(waiting))} sub={`${waiting.length} orders`} />
        <Kpi label="Drafts" value={inrCompact(sum(drafts))} sub={`${drafts.length} orders, ${drafts.filter((d) => d.returned).length} sent back`} />
        <Kpi label="Approved" value={inrCompact(sum(approved))} sub={`${approved.length} orders, counted as committed`} />
        <Kpi label="Requests waiting" value={String(requests.filter((r) => r.status === "pending").length)} sub="For the Purchase head" />
      </section>
      <section className="panel" aria-labelledby="po-h">
        <div className="panel-head">
          <h2 id="po-h">Purchase orders</h2>
          <div className="segmented seg-small" role="radiogroup" aria-label="Show">
            {(["open", "all"] as const).map((v) => (
              <label key={v} className={filter === v ? "on" : ""}>
                <input type="radio" name="po-filter" value={v} checked={filter === v} onChange={() => setFilter(v)} />
                {v === "open" ? "Open" : "All"}
              </label>
            ))}
          </div>
        </div>
        <div className="panel-body">
          <ListTools q={search} setQ={setSearch} placeholder="Search order number, vendor, project or item"
                     shown={shown.length} total={byStatus.length} noun="orders" filtered={!!(vendor || forWhat)} onClear={clear}>
            <FilterSelect label="Vendors" value={vendor} onChange={setVendor} options={vendors.map((v) => [v, v])} />
            <FilterSelect label="For" all="Everything" value={forWhat} onChange={setForWhat}
                          options={[["project", "All projects"], ...projects.map(([c, n]) => [`p:${c}`, `${c} ${n}`] as [string, string]), ["overhead", "Office and overheads"], ["asset", "Company assets"]]} />
          </ListTools>
          {narrowed && shown.length === 0 ? <NoMatches onClear={clear} /> : <OrdersTable rows={shown} />}
          {narrowed && filter === "open" && shown.length < orders.filter((o) => matches(search, o.number, o.vendor, o.project, o.project_name, o.charge_label, o.summary)).length &&
            <p className="muted list-hint">Only open orders are shown. <button className="link-btn" onClick={() => setFilter("all")}>Show all orders</button></p>}
        </div>
      </section>
    </Shell>
  );
}

function Kpi({ label, value, sub, tone }: { label: string; value: string; sub?: ReactNode; tone?: "bad" }) {
  return (
    <div className="kpi">
      <div className="kpi-label">{label}</div>
      <div className={`kpi-value${tone === "bad" ? " kpi-bad" : ""}`}>{value}</div>
      {sub && <div className="kpi-sub">{sub}</div>}
    </div>
  );
}

// ---- Projects: budget against what is committed ---------------------------------------------------

function BudgetBar({ m }: { m: Money }) {
  const b = Math.max(Number(m.budget), 1);
  const parts = [
    { k: "spent", v: Number(m.spent), cls: "bb-spent", label: "Spent" },
    { k: "committed", v: Number(m.committed), cls: "bb-committed", label: "Committed" },
    { k: "waiting", v: Number(m.waiting), cls: "bb-waiting", label: "Waiting for approval" },
  ];
  const total = parts.reduce((t, p) => t + p.v, 0);
  const scale = Math.max(b, total);
  return (
    <div className="budget-bar" role="img" aria-label={`Budget ${inr(m.budget)}: spent ${inr(m.spent)}, committed ${inr(m.committed)}, waiting ${inr(m.waiting)}, left ${inr(m.left)}`}>
      <div className="bb-track">
        {parts.map((p) => p.v > 0 && <span key={p.k} className={p.cls} style={{ width: `${(p.v / scale) * 100}%` }} title={`${p.label}: ${inr(p.v)}`} />)}
        {total > b && <i className="bb-line" style={{ left: `${(b / scale) * 100}%` }} title="Budget" />}
      </div>
    </div>
  );
}

const LEGEND = (
  <p className="bb-legend"><span><i className="bb-spent" />Spent</span><span><i className="bb-committed" />Committed</span>
    <span><i className="bb-waiting" />Waiting for approval</span><span><i className="bb-left" />Left</span></p>
);

export function ProcurementProjects() {
  const q = useOverview();
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  return (
    <Shell title="Procurement" summary="Each project's budget against what is spent, committed on approved orders, and waiting for approval.">
      <section className="panel" aria-labelledby="pp-h">
        <div className="panel-head"><h2 id="pp-h">Budget against committed</h2></div>
        <div className="panel-body">
          {LEGEND}
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>Project</th><th className="bb-col">Budget used</th><th className="r">Budget</th><th className="r">Committed</th><th className="r">Waiting</th><th className="r">Left</th></tr></thead>
              <tbody>
                {q.data.projects.map((p) => (
                  <tr key={p.code}>
                    <td><Link to={`/app/procurement/projects/${p.code}`}><strong>{p.code}</strong></Link><span className="sub">{p.customer} · {stageLabel[p.stage] ?? p.stage}{p.materials === 0 ? " · no materials list" : ""}</span></td>
                    <td className="bb-col"><BudgetBar m={p.money} /></td>
                    <td className="r num">{inrCompact(p.money.budget)}</td>
                    <td className="r num">{inrCompact(p.money.committed)}</td>
                    <td className="r num">{Number(p.money.waiting) ? inrCompact(p.money.waiting) : "–"}</td>
                    <td className={`r num${p.money.over ? " bad-text" : ""}`}>{inrCompact(p.money.left)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="fine">Left is the budget less spent, committed and waiting for approval. An approved order moves its value from the estimate to complete into committed.</p>
        </div>
      </section>
      <section className="panel" aria-labelledby="pvb-h">
        <div className="panel-head"><h2 id="pvb-h">Bill of materials against what was bought</h2><span className="aside">Materials only, at budget rates</span></div>
        <div className="panel-body table-wrap">
          <table className="data">
            <thead><tr><th>Project</th><th className="r">Bill of materials</th><th className="r">Added since</th><th className="r">Ordered</th><th className="r">In draft or approval</th>
              <th className="r">Paid above budget rates</th><th className="r">Still to order</th><th className="r">Expected in all</th><th className="r">Lines received</th></tr></thead>
            <tbody>
              {q.data.projects.filter((p) => p.plan).map((p) => <PlanRow key={p.code} code={p.code} plan={p.plan!} />)}
            </tbody>
          </table>
          <p className="fine">Added since: lines from approved requests at their budget, plus lines bought on orders that were not on the list. Expected in all is what is ordered, plus orders in draft or approval at their rates, plus what is still to order at budget rates; compare it with the bill of materials and what was added since.</p>
        </div>
      </section>
    </Shell>
  );
}

// ---- Requests ------------------------------------------------------------------------------------

function RequestList({ rows, canDecide, me, onDecide, onWithdraw }: {
  rows: MaterialRequest[]; canDecide: boolean; me: string; onDecide: (r: MaterialRequest, approve: boolean) => void; onWithdraw: (r: MaterialRequest) => void;
}) {
  if (rows.length === 0) return <p className="empty">No requests.</p>;
  return (
    <ul className="inbox">
      {rows.map((r) => (
        <li key={r.id}>
          <div>
            <Link to={`/app/procurement/requests/${r.id}`}><strong>{r.number}</strong></Link> · <ForWhat x={r} />
            <div className="muted">{r.lines.map((l) => `${l.name}: ${l.qty} ${l.unit}`).join("; ")}{Number(r.value) > 0 ? ` · about ${inr(r.value)}` : ""}{r.ordered_on ? ` · ordered on ${r.ordered_on}` : ""}</div>
            <p className="inbox-reason">“{r.reason}”</p>
            <div className="muted">Raised by {r.requested_by}, {ago(r.requested_at)}
              {r.decided_by && <> · {r.status_label} by {r.decided_by}{r.decided_as === "delegate" ? " (standing in)" : ""}{r.decision_note ? `: ${r.decision_note}` : ""}</>}</div>
          </div>
          <div className="inbox-act">
            <span className={REQUEST_PILL[r.status]}>{r.status_label}</span>
            {r.status === "pending" && canDecide && r.requested_email !== me && <>
              <button className="btn btn-small btn-ghost" onClick={() => onDecide(r, false)}>Return</button>
              <button className="btn btn-small btn-primary" onClick={() => onDecide(r, true)}>Approve</button>
            </>}
            {r.status === "pending" && r.requested_email === me && <button className="btn btn-small btn-ghost" onClick={() => onWithdraw(r)}>Withdraw</button>}
          </div>
        </li>
      ))}
    </ul>
  );
}

function RequestDecision({ req, approve, onClose, onDone }: { req: MaterialRequest; approve: boolean; onClose: () => void; onDone: (m: string) => void }) {
  const qc = useQueryClient();
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api(`/api/supply/requests/${req.id}/decision`, { method: "POST", body: JSON.stringify({ approve, note }) }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["supply"] }); qc.invalidateQueries({ queryKey: ["approvals"] });
      onDone(approve ? (req.project ? `${req.number} approved: its lines are now on the ${req.project} materials list.` : `${req.number} approved: Purchase can now order it.`) : `${req.number} returned.`);
    },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={`${approve ? "Approve" : "Return"} request ${req.number}`} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); m.mutate(); }} noValidate>
        <p>{req.lines.map((l) => `${l.name}: ${l.qty} ${l.unit}`).join("; ")} for {forText(req)}.{Number(req.value) > 0 ? ` About ${inr(req.value)}.` : ""}</p>
        <p className="inbox-reason">“{req.reason}”</p>
        <label className="field"><span className="field-label">{approve ? "Note (optional)" : "Why it is returned"}{!approve && <span className="req" aria-label="required"> *</span>}</span>
          <textarea className="full" rows={3} value={note} onChange={(e) => setNote(e.target.value)} />
        </label>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending}>{approve ? "Approve request" : "Return request"}</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

function useWithdraw(onDone: (m: string) => void) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (r: MaterialRequest) => api(`/api/supply/requests/${r.id}/withdraw`, { method: "POST" }).then(() => r),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["supply"] }); qc.invalidateQueries({ queryKey: ["approvals"] }); onDone(`${r.number} withdrawn.`); },
  });
}

export function ProcurementRequests() {
  const q = useOverview();
  const me = useMe().data;
  const [deciding, setDeciding] = useState<{ req: MaterialRequest; approve: boolean } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const withdraw = useWithdraw(setNotice);
  const [adding, setAdding] = useState(false);
  const [search, setSearch] = useListQuery();
  const [status, setStatus] = useState("");
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const reqs = q.data.requests.filter((r) => (!status || r.status === status)
    && matches(search, r.number, r.project, r.project_name, r.charge_label, r.requested_by, r.reason, ...r.lines.map((l) => l.name)));
  const clearReq = () => { setSearch(""); setStatus(""); };
  return (
    <Shell title="Procurement" summary={`Ask here for office items, a company asset, or material beyond a project's bill of materials. The ${q.data.vendor_approver} approves; Purchase then orders it.`}
           action={<button className="btn btn-primary" onClick={() => setAdding(true)}>New request</button>}>
      {adding && <NewPurchase kind="request" canOrder={false} onClose={() => setAdding(false)} />}
      <Notice text={notice} onClose={() => setNotice(null)} />
      <section className="panel" aria-labelledby="rq-h">
        <div className="panel-head"><h2 id="rq-h">Requests</h2></div>
        <div className="panel-body">
          <ListTools q={search} setQ={setSearch} placeholder="Search request number, project, item or who raised it"
                     shown={reqs.length} total={q.data.requests.length} noun="requests" filtered={!!status} onClear={clearReq}>
            <FilterSelect label="Statuses" value={status} onChange={setStatus}
                          options={[["pending", "Waiting"], ["approved", "Approved"], ["rejected", "Returned"], ["withdrawn", "Withdrawn"]]} />
          </ListTools>
          {reqs.length === 0 && q.data.requests.length > 0 ? <NoMatches onClear={clearReq} /> :
          <RequestList rows={reqs} canDecide={q.data.can_approve_vendors} me={me.email}
                       onDecide={(req, approve) => setDeciding({ req, approve })} onWithdraw={(r) => withdraw.mutate(r)} />}
        </div>
      </section>
      {deciding && <RequestDecision {...deciding} onClose={() => setDeciding(null)} onDone={(m) => { setDeciding(null); setNotice(m); }} />}
    </Shell>
  );
}

export function RequestPage() {
  const { id = "" } = useParams();
  const me = useMe().data;
  const q = useQuery({ queryKey: ["supply", "request", id], queryFn: () => api<RequestDetail>(`/api/supply/requests/${id}`) });
  const [deciding, setDeciding] = useState<boolean | null>(null);
  const [ordering, setOrdering] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const withdraw = useWithdraw(setNotice);
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const r = q.data;
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="crumbs"><Link to="/app/procurement/requests">Requests</Link> / {r.number}</p>
          <h1>Request {r.number}</h1>
          <p>For <ForWhat x={r} /> · raised by {r.requested_by}, {date(r.requested_at)}</p>
        </div>
        <div className="head-actions">
          <span className={REQUEST_PILL[r.status]}>{r.status_label}</span>
          {r.can_withdraw && <button className="btn btn-ghost" onClick={() => withdraw.mutate(r)}>Withdraw</button>}
          {!r.project && r.status === "approved" && r.orders.length === 0 && allows(me, "supply", "edit") &&
            <button className="btn btn-primary" onClick={() => setOrdering(true)}>Raise purchase order</button>}
          {r.can_decide && <>
            <button className="btn btn-ghost" onClick={() => setDeciding(false)}>Return</button>
            <button className="btn btn-primary" onClick={() => setDeciding(true)}>Approve</button>
          </>}
        </div>
      </div>
      <Notice text={notice} onClose={() => setNotice(null)} />
      <section className="panel" aria-labelledby="rd-h">
        <div className="panel-head"><h2 id="rd-h">What is asked for</h2>{Number(r.value) > 0 && <span className="aside">About {inr(r.value)}{r.project ? " at standard cost" : ", estimated"}</span>}</div>
        <div className="panel-body">
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>Item</th><th className="r">Quantity</th><th className="r">{r.project ? "Standard rate" : "Estimated rate"}</th><th className="r">Value</th></tr></thead>
              <tbody>{r.lines.map((l, i) => (
                <tr key={i}><td>{l.name}{l.item_code && <span className="sub">{l.item_code}</span>}</td><td className="r num nowrap">{l.qty} {l.unit}</td>
                  <td className="r num">{Number(l.budget_rate) ? inr(l.budget_rate) : "–"}</td><td className="r num">{Number(l.budget_rate) ? inr(Number(l.qty) * Number(l.budget_rate)) : "–"}</td></tr>
              ))}</tbody>
            </table>
          </div>
          <p className="inbox-reason">“{r.reason}”</p>
          {r.decided_by && <p className="muted">{r.status_label} by {r.decided_by}{r.decided_as === "delegate" ? " (standing in)" : ""}{r.decided_at ? `, ${date(r.decided_at)}` : ""}{r.decision_note ? `: “${r.decision_note}”` : ""}</p>}
        </div>
      </section>
      {r.status === "approved" && (
        <section className="panel" aria-labelledby="ro-h">
          <div className="panel-head"><h2 id="ro-h">Ordered against it</h2></div>
          <div className="panel-body">
            {r.orders.length === 0 ? <p className="empty">{r.project ? `Not ordered yet. The lines are on ${r.project}'s materials list, ready for an order.` : "Not ordered yet. Purchase raises the order from this page."}</p> : (
              <ul className="inbox">{r.orders.map((o) => (
                <li key={o.id}><div><Link to={`/app/procurement/orders/${o.id}`}><strong>{o.number}</strong></Link> · {o.vendor}
                  <div className="muted">{o.lines.map((l) => `${l.name}: ${l.qty} ${l.unit}`).join("; ")}</div></div>
                  <div className="inbox-act"><span className="pill">{o.status_label}</span></div></li>
              ))}</ul>
            )}
          </div>
        </section>
      )}
      {ordering && <GeneralOrderDialog initial="overhead" request={r} onClose={() => setOrdering(false)} />}
      {deciding !== null && <RequestDecision req={r} approve={deciding} onClose={() => setDeciding(null)} onDone={(m) => { setDeciding(null); setNotice(m); }} />}
    </div>
  );
}

// ---- Vendors -------------------------------------------------------------------------------------

export function RatingCell({ p }: { p?: VendorPerformance }) {
  if (!p || (!p.score && !p.on_time_pct)) return <span className="muted">Not yet</span>;
  return (
    <span className="nowrap">
      {p.score ? <strong>{p.score} / 5</strong> : <span className="muted">No score</span>}
      <span className="sub">{[p.on_time_pct && `${p.on_time_pct}% on time`, p.rejected_pct && Number(p.rejected_pct) > 0 && `${p.rejected_pct}% rejected`].filter(Boolean).join(" · ")}</span>
    </span>
  );
}

export function ProcurementVendors() {
  const q = useVendors();
  const navigate = useNavigate();
  const me = useMe().data;
  const qc = useQueryClient();
  const [editing, setEditing] = useState<Vendor | "new" | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [search, setSearch] = useListQuery();
  const [state, setState] = useState("");
  const [supplies, setSupplies] = useState("");
  const approve = useMutation({
    mutationFn: (v: Vendor) => api<Vendor>(`/api/supply/vendors/${v.id}/approve`, { method: "POST" }),
    onSuccess: (v) => { qc.invalidateQueries({ queryKey: ["supply"] }); setNotice(`${v.name} is approved. Purchase can now order from them.`); },
    onError: (e) => setNotice(errorText(e)),
  });
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const canEdit = allows(me, "supply", "edit");
  const label = (c: string, l?: string | null) => l ?? CATEGORY_LABEL[c] ?? c;
  const cats = [...new Map(q.data.vendors.flatMap((v) => v.supplies.map((x) => [x.category, label(x.category, x.label)] as [string, string]))).entries()];
  const vendorRows = q.data.vendors.filter((v) => (!state || (state === "approved" ? v.approved : !v.approved))
    && (!supplies || v.supplies.some((x) => x.category === supplies))
    && matches(search, v.name, v.gstin, v.city, v.contact_name, v.phone, v.email, ...v.supplies.flatMap((x) => [label(x.category, x.label), ...x.makes])));
  const clearV = () => { setSearch(""); setState(""); setSupplies(""); };
  return (
    <Shell title="Procurement" summary={`Orders go only to approved vendors, for the makes they are approved for. The ${q.data.approver} approves vendors.`}
           action={canEdit ? <button className="btn btn-primary" onClick={() => setEditing("new")}>Add vendor</button> : undefined}>
      <Notice text={notice} onClose={() => setNotice(null)} />
      <section className="panel" aria-labelledby="vd-h">
        <div className="panel-head"><h2 id="vd-h">Vendors</h2><span className="aside">{q.data.vendors.filter((v) => v.approved).length} of {q.data.vendors.length} approved</span></div>
        <div className="panel-body table-wrap">
          <ListTools q={search} setQ={setSearch} placeholder="Search vendor, GSTIN, city, contact or make"
                     shown={vendorRows.length} total={q.data.vendors.length} noun="vendors" filtered={!!(state || supplies)} onClear={clearV}>
            <FilterSelect label="Statuses" value={state} onChange={setState} options={[["approved", "Approved"], ["waiting", "Not approved yet"]]} />
            <FilterSelect label="Supplies" all="Everything" value={supplies} onChange={setSupplies} options={cats} />
          </ListTools>
          {vendorRows.length === 0 ? <NoMatches onClear={clearV} /> :
          <table className="data">
            <thead><tr><th>Vendor</th><th>Supplies and approved makes</th><th>Status</th><th>Rating</th><th className="r">Approved orders</th><th className="row-actions"><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>
              {vendorRows.map((v) => (
                <tr key={v.id}>
                  <td><Link to={`/app/procurement/vendors/${v.id}`}><strong>{v.name}</strong></Link><span className="sub">{[v.contact_name, v.phone, v.city].filter(Boolean).join(" · ")}{v.msme_label ? ` · MSME ${v.msme_label.toLowerCase()}` : ""}</span></td>
                  <td>{v.supplies.length === 0 ? <span className="muted">Not set</span> : v.supplies.map((x) => (
                    <div key={x.category}>{x.label ?? CATEGORY_LABEL[x.category] ?? x.category}: <span className="muted">{x.makes.length ? x.makes.join(", ") : "any make"}{x.lead_days ? ` · ${x.lead_days} days` : ""}</span></div>
                  ))}</td>
                  <td>{v.approved ? <span className="pill pill-good" title={`By ${v.approved_by}`}>Approved</span>
                    : v.missing.length ? <><span className="pill pill-warning">Onboarding</span><span className="sub">{v.missing.length} to add</span></>
                    : <span className="pill pill-warning">Ready to approve</span>}</td>
                  <td><RatingCell p={v.performance} /></td>
                  <td className="r num">{v.orders ? <>{v.orders}<span className="sub">{inrCompact(v.ordered)}</span></> : "–"}</td>
                  <td className="row-actions"><div className="row-actions-inner">
                    {!v.approved && q.data.can_approve && v.missing.length === 0 && <button className="btn btn-small btn-primary" disabled={approve.isPending} onClick={() => approve.mutate(v)}>Approve</button>}
                    {canEdit && <button className="btn btn-small btn-ghost" onClick={() => setEditing(v)}>Edit</button>}
                  </div></td>
                </tr>
              ))}
            </tbody>
          </table>}
        </div>
      </section>
      {editing && <VendorDialog vendor={editing === "new" ? null : editing} approver={q.data.approver} onClose={() => setEditing(null)}
                                onDone={(v) => { setEditing(null); if (editing === "new") { navigate(`/app/procurement/vendors/${v.id}`); return; }
                                  setNotice(v.approval_reset ? `${v.name} saved. The ${v.reset_because?.join(" and ")} changed, so the ${q.data.approver} needs to approve them again.` : `${v.name} saved.`); }} />}
    </Shell>
  );
}

export function VendorDialog({ vendor, approver, onClose, onDone }: { vendor: Vendor | null; approver: string; onClose: () => void; onDone: (v: Vendor) => void }) {
  const qc = useQueryClient();
  const [f, setF] = useState({
    name: vendor?.name ?? "", gstin: vendor?.gstin ?? "", pan: vendor?.pan ?? "", city: vendor?.city ?? "", contact_name: vendor?.contact_name ?? "",
    phone: vendor?.phone ?? "", email: vendor?.email ?? "", address: vendor?.address ?? "", payment_days: String(vendor?.payment_days ?? 30),
    payment_terms: vendor?.payment_terms ?? "", msme_category: vendor?.msme_category ?? "", udyam_number: vendor?.udyam_number ?? "",
    msme_trader: vendor?.msme_trader ?? false,
    bank_account_name: vendor?.bank.account_name ?? "", bank_name: vendor?.bank.bank_name ?? "", bank_account_number: vendor?.bank.account_number ?? "",
    bank_ifsc: vendor?.bank.ifsc ?? "", bank_branch: vendor?.bank.branch ?? "",
  });
  const [supplies, setSupplies] = useState<{ category: Category; makes: string; lead_days: string }[]>(
    (vendor?.supplies ?? []).map((x: Supply) => ({ category: x.category, makes: x.makes.join(", "), lead_days: String(x.lead_days ?? "") })));
  const [charges, setCharges] = useState<Charge[]>((vendor?.charge_terms ?? []).map((c) => ({ kind: c.kind, label: c.label, basis: c.basis, value: c.value })));
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api<Vendor>(vendor ? `/api/supply/vendors/${vendor.id}` : "/api/supply/vendors", {
      method: vendor ? "PUT" : "POST",
      body: JSON.stringify({ ...f, payment_days: Number(f.payment_days), msme_category: f.msme_category || null,
        udyam_number: f.msme_category ? f.udyam_number : null,
        charge_terms: charges,
        supplies: supplies.map((x) => ({ category: x.category, makes: x.makes.split(",").map((s) => s.trim()).filter(Boolean), lead_days: Number(x.lead_days || 0) })) }),
    }),
    onSuccess: (v) => { qc.invalidateQueries({ queryKey: ["supply"] }); qc.invalidateQueries({ queryKey: ["fin"] }); onDone(v); },
    onError: (e) => setError(errorText(e)),
  });
  const master = useItemMaster(false);
  const cats: Record<string, string> = Object.fromEntries((master.data?.categories ?? []).map((c) => [c.key, c.label]));
  const free = Object.keys(cats).filter((c) => !supplies.some((x) => x.category === c));
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => setF({ ...f, [k]: e.target.value });
  const protectedMsme = (f.msme_category === "micro" || f.msme_category === "small") && !f.msme_trader;
  const Field = ({ k, label, req, hint, ...rest }: { k: keyof typeof f; label: string; req?: boolean; hint?: string } & React.InputHTMLAttributes<HTMLInputElement>) => (
    <label className="field"><span className="field-label">{label}{req && <span className="req" aria-label="required"> *</span>}</span>
      <input value={String(f[k])} onChange={set(k)} {...rest} />{hint && <span className="field-hint">{hint}</span>}</label>
  );
  return (
    <Dialog title={vendor ? `Edit ${vendor.name}` : "Add a vendor"} onClose={onClose} wide>
      <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
        <h3 className="vd-section">Company</h3>
        <div className="form-grid">
          {Field({ k: "name", label: "Name", req: true })}
          {Field({ k: "city", label: "City" })}
          {Field({ k: "gstin", label: "GSTIN", maxLength: 15, hint: "Leave empty if not registered for GST." })}
          {Field({ k: "pan", label: "PAN", maxLength: 10, hint: "Taken from the GSTIN if left empty." })}
          <label className="field field-wide"><span className="field-label">Address</span><input value={f.address} onChange={set("address")} /></label>
          {Field({ k: "contact_name", label: "Contact person" })}
          {Field({ k: "phone", label: "Phone", inputMode: "tel" })}
          {Field({ k: "email", label: "Email", type: "email" })}
        </div>
        <h3 className="vd-section">MSME</h3>
        <div className="form-grid">
          <label className="field"><span className="field-label">MSME category</span>
            <select value={f.msme_category} onChange={set("msme_category")}>
              <option value="">Not registered</option><option value="micro">Micro</option><option value="small">Small</option><option value="medium">Medium</option>
            </select></label>
          {f.msme_category && Field({ k: "udyam_number", label: "Udyam registration number", req: true, placeholder: "UDYAM-MH-26-0012345" })}
          {f.msme_category && (
            <label className="tick-row field-wide"><input type="checkbox" checked={f.msme_trader} onChange={(e) => setF({ ...f, msme_trader: e.target.checked })} />
              <span>Registered as a trader<span className="sub">Traders are not covered by the 45-day payment rule.</span></span></label>
          )}
        </div>
        <h3 className="vd-section">Payment terms</h3>
        <p className="field-hint">These are the default on every new purchase order to this vendor; an order can change them.</p>
        <div className="form-grid">
          {Field({ k: "payment_days", label: "Payment days", inputMode: "numeric",
                   hint: protectedMsme ? "Micro and small enterprises are paid within 45 days (MSMED Act section 15)." : "Days from a correct invoice." })}
          <label className="field field-wide"><span className="field-label">Payment terms</span>
            <textarea rows={2} value={f.payment_terms} onChange={set("payment_terms")} placeholder="For example: 10% advance with the order; balance within 30 days of delivery and inspection." /></label>
        </div>
        <h3 className="vd-section">Bank account</h3>
        <div className="form-grid">
          {Field({ k: "bank_account_name", label: "Account name", req: true })}
          {Field({ k: "bank_name", label: "Bank" })}
          {Field({ k: "bank_account_number", label: "Account number", req: true, inputMode: "numeric", autoComplete: "off" })}
          {Field({ k: "bank_ifsc", label: "IFSC", req: true, maxLength: 11 })}
          {Field({ k: "bank_branch", label: "Branch" })}
        </div>
        {vendor?.approved && <p className="field-hint">Changing the GSTIN, PAN, bank account or what they supply needs the {approver} to approve this vendor again.</p>}
        <fieldset className="supplies">
          <legend className="field-label">What they supply, and approved makes<span className="req" aria-label="required"> *</span></legend>
          <p className="field-hint">Separate makes with commas. Leave makes empty to accept any make. Lead time sets the promised date on new orders.</p>
          {supplies.map((x, i) => (
            <div className="supply-row supply-row-lead" key={x.category}>
              <span>{cats[x.category] ?? x.category}</span>
              <input aria-label={`Approved makes for ${cats[x.category] ?? x.category}`} placeholder="Any make" value={x.makes}
                     onChange={(e) => setSupplies(supplies.map((y, j) => (j === i ? { ...y, makes: e.target.value } : y)))} />
              <input className="num-in" aria-label={`Lead time in days for ${cats[x.category] ?? x.category}`} placeholder="Days" inputMode="numeric" value={x.lead_days}
                     onChange={(e) => setSupplies(supplies.map((y, j) => (j === i ? { ...y, lead_days: e.target.value } : y)))} />
              <button type="button" className="link-btn" onClick={() => setSupplies(supplies.filter((_, j) => j !== i))}>Remove</button>
            </div>
          ))}
          {free.length > 0 && (
            <select aria-label="Add what they supply" value="" onChange={(e) => e.target.value && setSupplies([...supplies, { category: e.target.value as Category, makes: "", lead_days: "" }])}>
              <option value="">Add what they supply…</option>
              {free.map((c) => <option key={c} value={c}>{cats[c] ?? c}</option>)}
            </select>
          )}
        </fieldset>
        <h3 className="vd-section">Usual charges</h3>
        <p className="field-hint">The default on new orders to this vendor; an order can change them.</p>
        <ChargesEditor charges={charges} setCharges={setCharges} />
        {!vendor && <p className="field-hint">Next you attach the GST certificate, PAN card, cancelled cheque and Udyam certificate on the vendor's page.</p>}
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending}>{vendor ? "Save vendor" : "Add vendor and attach documents"}</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

// ---- One project: materials, orders and requests --------------------------------------------------

export function ProjectProcurementPage() {
  const { code = "" } = useParams();
  const q = useProjectProcurement(code);
  const me = useMe().data;
  const [modal, setModal] = useState<"order" | "request" | { req: MaterialRequest; approve: boolean } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const withdraw = useWithdraw(setNotice);
  if (q.isLoading || !me) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const p = q.data;
  const canOrder = allows(me, "supply", "edit") && p.open;
  const canRequest = (allows(me, "supply", "edit") || allows(me, "projects", "edit")) && p.open;
  const orderable = p.materials.some((m) => Number(m.left) > 0);
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="crumbs"><Link to="/app/procurement/projects">Procurement</Link> / {p.code}</p>
          <h1>{p.name}</h1>
          <p>{p.customer} · {p.city} · {stageLabel[p.stage] ?? p.stage} · <Link to={`/app/projects/${p.code}`}>Project plan</Link></p>
        </div>
        <div className="head-actions">
          {canRequest && <button className="btn btn-ghost" onClick={() => setModal("request")}>Request more material</button>}
          {canOrder && <button className="btn btn-primary" disabled={!orderable} title={orderable ? undefined : "Everything on the list is ordered"} onClick={() => setModal("order")}>New purchase order</button>}
        </div>
      </div>
      <Notice text={notice} onClose={() => setNotice(null)} />

      <section className="panel kpis" aria-label="Budget">
        <Kpi label="Budget" value={inrCompact(p.money.budget)} sub={`Materials list ${inrCompact(p.materials_budget)} at budget rates`} />
        <Kpi label="Spent and committed" value={inrCompact(Number(p.money.spent) + Number(p.money.committed))} sub={`Spent ${inrCompact(p.money.spent)}, committed ${inrCompact(p.money.committed)}`} />
        <Kpi label="Waiting for approval" value={inrCompact(p.money.waiting)} sub={Number(p.money.drafts) ? `Plus ${inrCompact(p.money.drafts)} in drafts` : "No drafts"} />
        <Kpi label="Left" value={inrCompact(p.money.left)} tone={p.money.over ? "bad" : undefined} sub={p.money.over ? "Over budget" : "After all of the above"} />
      </section>
      <section className="panel"><div className="panel-body"><BudgetBar m={p.money} />{LEGEND}</div></section>

      {p.materials.length > 0 && <PlanPanel plan={p.plan} />}

      <section className="panel" aria-labelledby="mat-h">
        <div className="panel-head"><h2 id="mat-h">Materials list</h2><span className="aside">{p.materials.length} lines</span></div>
        <div className="panel-body">
          {p.materials.length === 0 ? (
            <>
              <p className="empty">{p.has_bom_source ? "The bill of materials will appear here." : "This project was set up without a bill of materials. Request the material it needs; approved lines appear here and can be ordered."}</p>
              {canOrder && !p.has_bom_source && <StartFromTemplate code={p.code} list={p.templates ?? []} capacity={p.capacity_kld ?? undefined} onDone={setNotice} />}
            </>
          ) : (
            <div className="table-wrap">
              <table className="data">
                <thead><tr><th>Item</th><th className="r">Needed</th><th className="r">Ordered</th><th className="r">Received</th><th className="r">In draft or approval</th><th className="r">Left to order</th><th className="r">Budget rate</th><th className="r">Budget</th><th className="r">Ordered value</th></tr></thead>
                <tbody>
                  {p.materials.map((m) => (
                    <tr key={m.id} className={Number(m.qty) === 0 ? "row-removed" : undefined}>
                      <td>{m.name}<span className="sub">{m.category_label}{m.source === "request" && <> · added by {m.request_id ? <Link to={`/app/procurement/requests/${m.request_id}`}>{m.request_number}</Link> : m.request_number}</>}
                        {m.source === "order" && m.order_id && <> · added on <Link to={`/app/procurement/orders/${m.order_id}`}>{m.order_number}</Link>, unbudgeted</>}
                        {m.change_id && <> · {m.source === "change" ? "added" : Number(m.qty) === 0 ? "removed" : "changed"} by <Link to={`/app/projects/${p.code}/changes/${m.change_id}`}>{m.change_number}</Link></>}</span></td>
                      <td className="r num nowrap">{m.qty} {m.unit}</td>
                      <td className="r num">{Number(m.ordered) ? m.ordered : "–"}</td>
                      <td className="r num">{Number(m.received) ? m.received : "–"}</td>
                      <td className="r num">{Number(m.in_progress) ? m.in_progress : "–"}</td>
                      <td className={`r num${Number(m.left) === 0 ? " muted" : ""}`}><strong>{m.left}</strong></td>
                      <td className="r num">{inr(m.budget_rate)}</td>
                      <td className="r num">{inr(m.budget)}</td>
                      <td className="r num nowrap">{Number(m.ordered_value) ? inr(m.ordered_value) : "–"}
                        {Number(m.price_difference) !== 0 && <span className={`sub${Number(m.price_difference) > 0 ? " bad-text" : ""}`}>
                          {Number(m.price_difference) > 0 ? "+" : "−"}{inr(Math.abs(Number(m.price_difference)))} against budget</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </section>

      <AtSite code={p.code} />

      <ProjectWorkOrders code={p.code} open={p.open} />

      <section className="panel" aria-labelledby="ord-h">
        <div className="panel-head"><h2 id="ord-h">Purchase orders</h2></div>
        <div className="panel-body"><OrdersTable rows={p.orders} showProject={false} /></div>
      </section>

      <section className="panel" aria-labelledby="req-h">
        <div className="panel-head"><h2 id="req-h">Requests for more material</h2><span className="aside">Approved by the {p.request_approver}</span></div>
        <div className="panel-body">
          <RequestList rows={p.requests} canDecide={p.can_decide_requests} me={me.email}
                       onDecide={(req, approve) => setModal({ req, approve })} onWithdraw={(r) => withdraw.mutate(r)} />
        </div>
      </section>

      {modal === "order" && <NewOrderDialog code={p.code} materials={p.materials} onClose={() => setModal(null)} />}
      {modal === "request" && <RequestDialog code={p.code} approver={p.request_approver} onClose={() => setModal(null)} onDone={(m) => { setModal(null); setNotice(m); }} />}
      {modal && typeof modal === "object" && <RequestDecision {...modal} onClose={() => setModal(null)} onDone={(m) => { setModal(null); setNotice(m); }} />}
    </div>
  );
}

export function ChargesEditor({ charges, setCharges, goods }: { charges: Charge[]; setCharges: (c: Charge[]) => void; goods?: number }) {
  const put = (i: number, c: Partial<Charge>) => setCharges(charges.map((x, j) => (j === i ? { ...x, ...c } : x)));
  const amount = (c: Charge) => c.basis === "amount" ? Number(c.value || 0) : c.basis === "percent" && goods !== undefined ? goods * Number(c.value || 0) / 100 : 0;
  return (
    <div className="charges">
      {charges.length === 0 && <p className="muted">No charges: freight, packing and the rest are taken as part of the rates.</p>}
      {charges.map((c, i) => (
        <div className="charge-row" key={i}>
          <select aria-label="Charge" value={c.kind} onChange={(e) => put(i, { kind: e.target.value, label: e.target.value === "other" ? "" : CHARGE_KINDS[e.target.value] })}>
            {Object.entries(CHARGE_KINDS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
          {c.kind === "other" && <input aria-label="Name of the charge" placeholder="For example crane hire" value={c.label} onChange={(e) => put(i, { label: e.target.value })} />}
          <select aria-label={`How ${c.label || "the charge"} applies`} value={c.basis} onChange={(e) => put(i, { basis: e.target.value as ChargeBasis })}>
            {Object.entries(CHARGE_BASES).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
          {(c.basis === "amount" || c.basis === "percent") && (
            <input className="num-in" aria-label={`${c.label || "Charge"} ${c.basis === "amount" ? "amount" : "percentage"}`} inputMode="decimal"
                   placeholder={c.basis === "amount" ? "₹" : "%"} value={c.value} onChange={(e) => put(i, { value: e.target.value })} />
          )}
          {goods !== undefined && (c.basis === "amount" || c.basis === "percent") && <span className="muted num">{inr(amount(c))}</span>}
          <button type="button" className="link-btn" onClick={() => setCharges(charges.filter((_, j) => j !== i))}>Remove</button>
        </div>
      ))}
      <button type="button" className="link-btn" onClick={() => setCharges([...charges, { kind: "freight", label: "Freight", basis: "amount", value: "" }])}>Add a charge</button>
      <p className="field-hint">Billed by the supplier, charges take the GST rate of the main goods and are spread across the lines as landed cost. "Paid by us" means a transporter bills us separately.</p>
    </div>
  );
}

function AtSite({ code }: { code: string }) {
  const q = useSite(code);
  if (!q.data || q.data.at_site.length === 0) return null;
  return (
    <section className="panel" aria-labelledby="site-h">
      <div className="panel-head"><h2 id="site-h">At site</h2><span className="aside">Charged to the project · <Link to={`/app/procurement/sites/${code}`}>Record use, count and reconcile</Link></span></div>
      <div className="panel-body table-wrap">
        <table className="data">
          <thead><tr><th>Item</th><th className="r">Delivered to site</th><th className="r">Issued from store</th><th className="r">Used</th><th className="r">Count difference</th><th className="r">At site now</th><th className="r">Value</th></tr></thead>
          <tbody>{q.data.at_site.map((x) => (
            <tr key={x.name}><td>{x.name}<span className="sub">{x.category_label}</span>
              {x.serials.length > 0 && <span className="sub serial-list">Serial numbers: {x.serials.join(", ")}</span>}</td><td className="r num">{Number(x.delivered) ? x.delivered : "–"}</td>
              <td className="r num">{Number(x.issued) ? x.issued : "–"}</td><td className="r num">{Number(x.used) ? x.used : "–"}</td>
              <td className="r num">{Number(x.adjusted) ? x.adjusted : "–"}</td><td className="r num nowrap"><strong>{x.qty}</strong> {x.unit}</td><td className="r num">{inr(x.value)}</td></tr>
          ))}</tbody>
        </table>
      </div>
    </section>
  );
}

type DraftLine = { material_id: string; qty: string; rate: string; make: string; on: boolean };

export function LineEditor({ materials, vendor, lines, setLines }: {
  materials: Material[]; vendor: Vendor | undefined; lines: DraftLine[]; setLines: (l: DraftLine[]) => void;
}) {
  const master = useItemMaster(false);
  const gst = Object.fromEntries((master.data?.items ?? []).map((i) => [i.code, i.gst_rate]));
  const itemMakes = Object.fromEntries((master.data?.items ?? []).map((i) => [i.code, i.makes]));
  if (!vendor) return <p className="muted">Choose a vendor to see the lines they can supply.</p>;
  const vendorMakes = Object.fromEntries(vendor.supplies.map((x) => [x.category, x.makes]));
  // Both must allow a make: the vendor's approved makes for the category and the item's approved makes.
  const makesFor = (m: Material): string[] => {
    const v = vendorMakes[m.category] ?? [], it = itemMakes[m.item_code ?? ""] ?? [];
    if (v.length && it.length) return v.filter((x) => it.some((y) => y.toLowerCase() === x.toLowerCase()));
    return v.length ? v : it;
  };
  const makes = vendorMakes;
  const rows = materials.filter((m) => m.category in makes && (Number(m.left) > 0 || lines.some((l) => l.material_id === m.id && l.on)));
  if (rows.length === 0) return <p className="muted">Nothing left on this project's list that {vendor.name} is approved to supply.</p>;
  const get = (m: Material) => lines.find((l) => l.material_id === m.id) ?? { material_id: m.id, qty: m.left, rate: m.budget_rate, make: makesFor(m).length === 1 ? makesFor(m)[0] : "", on: false };
  const put = (n: DraftLine) => setLines([...lines.filter((l) => l.material_id !== n.material_id), n]);
  return (
    <div className="table-wrap">
      <table className="data order-lines">
        <thead><tr><th><span className="sr-only">Include</span></th><th>Item</th><th>Make</th><th className="r">Quantity</th><th className="r">Rate before GST</th><th className="r">GST</th><th className="r">Amount</th></tr></thead>
        <tbody>
          {rows.map((m) => {
            const l = get(m);
            const list = makesFor(m);
            const over = l.on && Number(l.rate) > Number(m.budget_rate);
            return (
              <tr key={m.id} className={l.on ? undefined : "row-off"}>
                <td><input type="checkbox" aria-label={`Order ${m.name}`} checked={l.on} onChange={(e) => put({ ...l, on: e.target.checked })} /></td>
                <td>{m.name}<span className="sub">{m.left} {m.unit} left · budget {inr(m.budget_rate)}</span></td>
                <td>{list.length ? (
                  <select aria-label={`Make for ${m.name}`} value={l.make} disabled={!l.on} onChange={(e) => put({ ...l, make: e.target.value })}>
                    <option value="">Choose…</option>{list.map((x) => <option key={x}>{x}</option>)}
                  </select>
                ) : <input aria-label={`Make for ${m.name}`} placeholder="Any make" value={l.make} disabled={!l.on} onChange={(e) => put({ ...l, make: e.target.value })} />}</td>
                <td className="r"><input className="num-in" aria-label={`Quantity of ${m.name}`} inputMode="decimal" value={l.qty} disabled={!l.on} onChange={(e) => put({ ...l, qty: e.target.value })} /></td>
                <td className="r"><input className={`num-in${over ? " warn-in" : ""}`} aria-label={`Rate for ${m.name}`} inputMode="decimal" value={l.rate} disabled={!l.on} onChange={(e) => put({ ...l, rate: e.target.value })} />
                  {over && <span className="sub bad-text">Above budget</span>}</td>
                <td className="r num">{gst[m.item_code ?? ""] ? `${gst[m.item_code ?? ""]}%` : "–"}</td>
                <td className="r num">{l.on ? inr(Number(l.qty || 0) * Number(l.rate || 0)) : ""}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function NewOrderDialog({ code, materials, onClose }: { code: string; materials: Material[]; onClose: () => void }) {
  const v = useVendors();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [vendorId, setVendorId] = useState("");
  const [lines, setLines] = useState<DraftLine[]>([]);
  const [extras, setExtras] = useState<GLine[]>([]);
  const [error, setError] = useState<string | null>(null);
  const vendors = (v.data?.vendors ?? []).filter((x) => x.approved);
  const vendor = vendors.find((x) => x.id === vendorId);
  const chosen = [...lines.filter((l) => l.on), ...extras.filter((l) => l.name.trim()).map((l) => ({ qty: l.qty, rate: l.rate }))];
  const m = useMutation({
    mutationFn: () => api<Order>(`/api/supply/projects/${code}/orders`, { method: "POST",
      body: JSON.stringify({ vendor_id: vendorId, lines: [...lines.filter((l) => l.on), ...extraBody(extras)] }) }),
    onSuccess: (o) => { qc.invalidateQueries({ queryKey: ["supply"] }); navigate(`/app/procurement/orders/${o.id}`); },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={`New purchase order for ${code}`} onClose={onClose} wide>
      <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
        <label className="field"><span className="field-label">Vendor</span>
          <select value={vendorId} onChange={(e) => { setVendorId(e.target.value); setLines([]); }}>
            <option value="">Choose an approved vendor…</option>
            {vendors.map((x) => <option key={x.id} value={x.id}>{x.name} ({x.supplies.map((s) => s.label ?? CATEGORY_LABEL[s.category] ?? s.category).join(", ")})</option>)}
          </select>
          <span className="field-hint">Only approved vendors are listed. <Link to="/app/procurement/vendors">Vendors</Link></span>
        </label>
        <div style={{ marginTop: 16 }}><LineEditor materials={materials} vendor={vendor} lines={lines} setLines={setLines} /></div>
        {vendor && <ExtraLines lines={extras} setLines={setExtras} />}
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending || !vendor || chosen.length === 0}>Create draft</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
          {chosen.length > 0 && <span className="muted">{chosen.length} {chosen.length === 1 ? "line" : "lines"} · {inr2(chosen.reduce((t, l) => t + Number(l.qty || 0) * Number(l.rate || 0), 0))} before GST</span>}
        </div>
      </form>
    </Dialog>
  );
}

function RequestDialog({ code, approver, onClose, onDone }: { code: string; approver: string; onClose: () => void; onDone: (m: string) => void }) {
  const items = useItems();
  const qc = useQueryClient();
  const [lines, setLines] = useState([{ item_code: "", qty: "" }]);
  const [typed, setTyped] = useState<{ name: string; unit: string; qty: string; rate: string }[]>([]);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api(`/api/supply/projects/${code}/requests`, { method: "POST",
      body: JSON.stringify({ reason, lines: [...lines.filter((l) => l.item_code), ...typed.filter((t) => t.name.trim())] }) }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["supply"] }); qc.invalidateQueries({ queryKey: ["approvals"] }); onDone(`Request sent to the ${approver}.`); },
    onError: (e) => setError(errorText(e)),
  });
  return (
    <Dialog title={`Request more material for ${code}`} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }} noValidate>
        <p className="muted">For anything beyond the bill of materials. Once the {approver} approves, the lines join the project's list and Purchase can order them.</p>
        {lines.map((l, i) => (
          <div className="request-row" key={i}>
            <select aria-label={`Item ${i + 1}`} value={l.item_code} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, item_code: e.target.value } : x)))}>
              <option value="">Choose an item…</option>
              {(items.data ?? []).map((it) => <option key={it.code} value={it.code}>{it.name} ({it.unit})</option>)}
            </select>
            <input aria-label={`Quantity ${i + 1}`} className="num-in" inputMode="decimal" placeholder="Qty" value={l.qty} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, qty: e.target.value } : x)))} />
            {lines.length > 1 && <button type="button" className="link-btn" onClick={() => setLines(lines.filter((_, j) => j !== i))}>Remove</button>}
          </div>
        ))}
        <button type="button" className="link-btn" onClick={() => setLines([...lines, { item_code: "", qty: "" }])}>Add another item</button>
        <div className="typed-lines">
          {typed.length > 0 && <p className="field-hint">Not in the item master yet: type it, with an estimated rate as its budget.</p>}
          {typed.map((t, i) => {
            const put = (n: typeof t) => setTyped(typed.map((x, j) => (j === i ? n : x)));
            return (
              <div className="request-row" key={i}>
                <input aria-label={`New item ${i + 1}: name`} placeholder="What it is" value={t.name} onChange={(e) => put({ ...t, name: e.target.value })} />
                <input aria-label={`New item ${i + 1}: unit`} className="unit-in" placeholder="Unit" value={t.unit} onChange={(e) => put({ ...t, unit: e.target.value })} />
                <input aria-label={`New item ${i + 1}: quantity`} className="num-in" inputMode="decimal" placeholder="Qty" value={t.qty} onChange={(e) => put({ ...t, qty: e.target.value })} />
                <input aria-label={`New item ${i + 1}: estimated rate`} className="num-in" inputMode="decimal" placeholder="Est. rate" value={t.rate} onChange={(e) => put({ ...t, rate: e.target.value })} />
                <button type="button" className="link-btn" onClick={() => setTyped(typed.filter((_, j) => j !== i))}>Remove</button>
              </div>
            );
          })}
          <button type="button" className="link-btn" onClick={() => setTyped([...typed, { name: "", unit: "nos", qty: "", rate: "" }])}>Add an item that is not in the item master</button>
        </div>
        <label className="field"><span className="field-label">Why it is needed<span className="req" aria-label="required"> *</span></span>
          <textarea className="full" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="For example: strings on the east block run longer than the layout assumed." />
        </label>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending}>Send request</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

export type { DraftLine };
export { Shell as ProcurementShell, errorText, Notice, date as fmtDate };

function PlanRow({ code, plan: x }: { code: string; plan: Plan }) {
  const added = Number(x.added_by_requests) + Number(x.unbudgeted);
  const over = Number(x.expected) - Number(x.planned);
  return (
    <tr>
      <td><Link to={`/app/procurement/projects/${code}`}><strong>{code}</strong></Link></td>
      <td className="r num">{inrCompact(x.planned)}</td>
      <td className="r num">{added ? inrCompact(added) : "–"}{Number(x.unbudgeted) > 0 && <span className="sub bad-text">{inrCompact(x.unbudgeted)} unbudgeted</span>}</td>
      <td className="r num">{Number(x.ordered) ? inrCompact(x.ordered) : "–"}</td>
      <td className="r num">{Number(x.in_progress) ? inrCompact(x.in_progress) : "–"}</td>
      <td className={`r num${Number(x.price_difference) > 0 ? " bad-text" : ""}`}>{Number(x.price_difference) ? inrCompact(x.price_difference) : "–"}</td>
      <td className="r num">{Number(x.not_ordered) ? inrCompact(x.not_ordered) : "–"}</td>
      <td className="r num">{inrCompact(x.expected)}{over !== 0 && <span className={`sub${over > 0 ? " bad-text" : ""}`}>{over > 0 ? "+" : "−"}{inrCompact(Math.abs(over))} against the plan</span>}</td>
      <td className="r num">{x.lines_received} of {x.lines}</td>
    </tr>
  );
}

function PlanPanel({ plan: x }: { plan: Plan }) {
  const added = Number(x.added_by_requests) + Number(x.unbudgeted);
  const over = Number(x.expected) - Number(x.planned);
  return (
    <section className="panel kpis" aria-label="Bill of materials against what was bought">
      <Kpi label="Bill of materials" value={inrCompact(x.planned)} sub={added ? `Plus ${inrCompact(added)} added since${Number(x.unbudgeted) ? `, ${inrCompact(x.unbudgeted)} unbudgeted` : ""}` : "Nothing added since"} />
      <Kpi label="Ordered" value={inrCompact(x.ordered)} sub={`${x.lines_ordered} of ${x.lines} lines fully ordered${Number(x.in_progress) ? `; ${inrCompact(x.in_progress)} more in draft or approval` : ""}`} />
      <Kpi label="Paid above budget rates" value={Number(x.price_difference) ? inrCompact(x.price_difference) : "–"} tone={Number(x.price_difference) > 0 ? "bad" : undefined}
           sub={Number(x.price_difference) < 0 ? "Bought below budget rates" : "On ordered quantities"} />
      <Kpi label="Expected in all" value={inrCompact(x.expected)} tone={over > 0 ? "bad" : undefined}
           sub={`${over > 0 ? "+" : over < 0 ? "−" : ""}${over ? inrCompact(Math.abs(over)) + " against the bill of materials" : "Same as the bill of materials"}; ${x.lines_received} of ${x.lines} lines received`} />
    </section>
  );
}

/** A project set up without a design: start its materials list from a water treatment or panel template. */
function StartFromTemplate({ code, list, capacity, onDone }: {
  code: string; list: { id: string; kind: string; name: string }[]; capacity?: string; onDone: (t: string) => void;
}) {
  const qc = useQueryClient();
  const [tid, setTid] = useState("");
  const [cap, setCap] = useState(capacity ? String(Number(capacity)) : "");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api(`/api/supply/projects/${code}/materials/from-template`, { method: "POST", body: JSON.stringify({ template_id: tid, capacity: cap }) }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["supply"] }); onDone("Materials list started from the template. Adjust it with a materials change order if the plant differs."); },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The list could not be started."),
  });
  if (list.length === 0) return null;
  const chosen = list.find((x) => x.id === tid);
  return (
    <form className="inline-form" style={{ marginTop: 12, flexWrap: "wrap" }} onSubmit={(e) => { e.preventDefault(); setError(null); m.mutate(); }}>
      <span className="muted">Or start it from a template:</span>
      <select aria-label="Template" value={tid} onChange={(e) => setTid(e.target.value)} required>
        <option value="">Choose a template</option>
        {list.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
      </select>
      <input aria-label={chosen?.kind === "panels" ? "Number of panels" : "Capacity in KLD"} inputMode="decimal" value={cap} onChange={(e) => setCap(e.target.value)}
             placeholder={chosen?.kind === "panels" ? "Panels" : "KLD"} required style={{ width: 90 }} />
      <button className="btn btn-small btn-primary" disabled={m.isPending || !tid || !cap}>Start the list</button>
      {error && <span className="bad-text" role="alert">{error}</span>}
    </form>
  );
}
