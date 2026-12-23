import { FilterSelect, ListTools, matches, useListQuery } from "../../components/ListTools";
import { Fragment, ReactNode, useState } from "react";
import { Link, NavLink, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { CheckIcon } from "../../components/Brand";
import { AgeingBars, CashFlowChart, ProjectMarginBars } from "../../components/FinanceCharts";
import { api } from "../../lib/api";
import { useCan } from "../../lib/access";
import { FinDoc, Proforma, Overview as OverviewData, Payables as PayablesData, ProfitLoss as PL, Receivables as ReceivablesData, statusPill } from "../../lib/finance";
import type { Journal, TrialBalance } from "../../lib/types";
import { date, dayMonth, eventLabel, inr, inr2, inrCompact } from "../../lib/format";
import { LoadError, Loading } from "../Dashboard";
import { DocumentDrawer, PaymentDialog, ProformaDialog, RaiseInvoiceDialog, RecordBillDialog } from "./FinanceDialogs";

export type Modal = { kind: "invoice"; project?: string; milestone?: string; proforma?: Proforma } | { kind: "bill" }
  | { kind: "proforma"; project: string; milestone?: string } | { kind: "pay"; doc: FinDoc } | { kind: "doc"; id: string } | null;

/** Header, tabs and the two everyday actions, shared by all Finance screens. */
export function FinanceShell({ title, summary, children }: { title: string; summary: string; children: (open: (m: Modal) => void) => ReactNode }) {
  const canEdit = useCan("finance", "edit");
  // A link with ?doc=<id> (from Business intelligence) opens that document straight away.
  const [params, setParams] = useSearchParams();
  const [modal, setModalState] = useState<Modal>(() => (params.get("doc") ? { kind: "doc", id: params.get("doc")! } : null));
  const setModal = (m: Modal) => {
    setModalState(m);
    if (!m && params.get("doc")) { params.delete("doc"); setParams(params, { replace: true }); }
  };
  const [notice, setNotice] = useState<string | null>(null);
  const done = (msg: string) => { setModal(null); setNotice(msg); };
  return (
    <div className="page page-wide">
      <div className="page-head">
        <div><h1>{title}</h1><p>{summary}</p></div>
        {canEdit && (
          <div className="head-actions">
            <button className="btn btn-ghost" onClick={() => setModal({ kind: "bill" })}>Record bill</button>
            <button className="btn btn-primary" onClick={() => setModal({ kind: "invoice" })}>Raise invoice</button>
          </div>
        )}
      </div>
      <nav className="tabs" aria-label="Finance">
        <NavLink to="/app/finance" end>Cash and bank</NavLink>
        <NavLink to="/app/finance/receivables">Receivables</NavLink>
        <NavLink to="/app/finance/payables">Payables</NavLink>
        <NavLink to="/app/finance/profit-and-loss">Profit and loss</NavLink>
        <NavLink to="/app/finance/billing">Billing</NavLink>
        <NavLink to="/app/finance/gst">GST and TDS</NavLink>
        <NavLink to="/app/finance/books">Books</NavLink>
        <NavLink to="/app/finance/stock-checks">Stock checks</NavLink>
        <NavLink to="/app/finance/setup">Setup</NavLink>
      </nav>
      {notice && <div className="notice" role="status"><CheckIcon />{notice}<button className="link-btn" onClick={() => setNotice(null)}>Dismiss</button></div>}
      {children(setModal)}
      {modal?.kind === "proforma" && <ProformaDialog project={modal.project} milestone={modal.milestone} onClose={() => setModal(null)}
        onDone={(pf) => done(`${pf.number} saved for ${inr2(pf.amount)}, without GST. Open it to print or save as PDF.`)} />}
      {modal?.kind === "invoice" && <RaiseInvoiceDialog project={modal.project} milestone={modal.milestone} proforma={modal.proforma} onClose={() => setModal(null)} onDone={(d) => done(`${d.number} raised to ${d.counterparty} for ${inr2(d.total)} and posted to the books.`)} />}
      {modal?.kind === "bill" && <RecordBillDialog onClose={() => setModal(null)} onDone={(d) => done(`${d.number} from ${d.counterparty} recorded: ${inr2(d.total)} to pay by ${d.due_date ? date(d.due_date) : "the due date"}.`)} />}
      {modal?.kind === "pay" && <PaymentDialog doc={modal.doc} onClose={() => setModal(null)}
        onDone={(d) => done(d.status === "paid" ? `${d.number} is now fully paid.` : `Payment recorded on ${d.number}; ${inr2(d.outstanding)} still outstanding.`)} />}
      {modal?.kind === "doc" && <DocumentDrawer id={modal.id} canEdit={canEdit} onClose={() => setModal(null)} onPay={(doc) => setModal({ kind: "pay", doc })} />}
    </div>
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

// ---- Cash and bank ---------------------------------------------------------------------------

export function FinanceOverview() {
  const q = useQuery({ queryKey: ["fin", "overview"], queryFn: () => api<OverviewData>("/api/finance/overview") });
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const { cash, receivables: r, payables: p } = q.data;
  return (
    <FinanceShell title="Finance" summary="Money in the bank, what customers owe, and what is due to suppliers. Every figure comes from the posted books.">
      {(open) => (
        <>
          <section className="panel kpis" aria-label="Key figures">
            <Kpi label="Bank balance" value={inrCompact(cash.bank_balance)} sub={`This month: in ${inrCompact(cash.this_month_in)}, out ${inrCompact(cash.this_month_out)}`} />
            <Kpi label="Customers owe us" value={inrCompact(r.total)} sub={<><span className={Number(r.overdue) ? "delta-down" : undefined}>{inrCompact(r.overdue)} late</span> · {r.open_count} invoices</>} />
            <Kpi label="We owe suppliers" value={inrCompact(p.total)} sub={<><span className={Number(p.overdue) ? "delta-down" : undefined}>{inrCompact(p.overdue)} late</span> · {inrCompact(p.due_next_7_days)} due in 7 days</>} />
            <Kpi label="Advances not yet applied" value={inrCompact(r.advances_unapplied)} sub="Customer money held against future invoices" />
          </section>

          <div className="grid-2">
            <section className="panel" aria-labelledby="cash-h">
              <div className="panel-head"><h2 id="cash-h">Money in and out of the bank</h2><span className="aside">Last 6 months</span></div>
              <div className="panel-body"><CashFlowChart months={cash.months} /></div>
            </section>
            <section className="panel" aria-labelledby="late-h">
              <div className="panel-head"><h2 id="late-h">Chase these payments</h2><Link className="aside" to="/app/finance/receivables">All receivables</Link></div>
              <div className="panel-body">
                {q.data.late_invoices.length === 0 ? <p className="muted">No late invoices.</p> : (
                  <ul className="todo-list">
                    {q.data.late_invoices.map((d) => (
                      <li key={d.id}>
                        <button className="link-like row-link" onClick={() => open({ kind: "doc", id: d.id })}>{d.counterparty}</button>
                        <strong>{inrCompact(d.outstanding)}</strong>
                        <span className="sub">{d.number} · {d.description}</span>
                        <span className="pill pill-critical">{d.status_label}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </section>
          </div>

          <div className="grid-2">
            <section className="panel" aria-labelledby="mov-h">
              <div className="panel-head"><h2 id="mov-h">Latest bank movements</h2></div>
              <div className="panel-body table-wrap">
                <table className="data">
                  <thead><tr><th>Date</th><th>What</th><th className="r">In</th><th className="r">Out</th></tr></thead>
                  <tbody>
                    {cash.recent.map((m, i) => (
                      <tr key={i}>
                        <td className="nowrap">{dayMonth(m.date)}</td>
                        <td>{m.counterparty ?? m.what}<span className="sub">{m.what} · {m.document}</span></td>
                        <td className="r money-in">{m.direction === "in" ? inr(m.amount) : ""}</td>
                        <td className="r">{m.direction === "out" ? inr(m.amount) : ""}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
            <section className="panel" aria-labelledby="due-h">
              <div className="panel-head"><h2 id="due-h">Supplier bills to pay next</h2><Link className="aside" to="/app/finance/payables">All payables</Link></div>
              <div className="panel-body">
                {q.data.bills_due.length === 0 ? <p className="muted">Nothing to pay.</p> : (
                  <ul className="todo-list">
                    {q.data.bills_due.map((d) => (
                      <li key={d.id}>
                        <button className="link-like row-link" onClick={() => open({ kind: "doc", id: d.id })}>{d.counterparty}</button>
                        <strong>{inrCompact(d.outstanding)}</strong>
                        <span className="sub">{d.number} · {d.description}</span>
                        <span className={`pill ${statusPill[d.status]}`}>{d.status_label}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </section>
          </div>
        </>
      )}
    </FinanceShell>
  );
}

// ---- Receivables and payables ----------------------------------------------------------------

const FILTERS = [
  { key: "open", label: "To collect", test: (d: FinDoc) => Number(d.outstanding) > 0 },
  { key: "late", label: "Late", test: (d: FinDoc) => d.status === "overdue" },
  { key: "paid", label: "Paid", test: (d: FinDoc) => d.status === "paid" },
  { key: "all", label: "All", test: () => true },
];

function bucketOf(d: FinDoc): string {
  if (d.status !== "overdue") return "not_due";
  return d.days_late <= 30 ? "d1_30" : d.days_late <= 60 ? "d31_60" : d.days_late <= 90 ? "d61_90" : "d90";
}

function DocList({ docs, side, open, canEdit, bucket, setBucket }: {
  docs: FinDoc[]; side: "customer" | "supplier"; open: (m: Modal) => void; canEdit: boolean;
  bucket: string | null; setBucket: (b: string | null) => void;
}) {
  const [search, setSearch] = useListQuery();
  // A link from the global search carries ?q=<number>; show every status so a paid document is found too.
  const [filter, setFilter] = useState(search ? "all" : "open");
  const [project, setProject] = useState("");
  const f = FILTERS.find((x) => x.key === filter)!;
  const found = docs.filter((d) => (!project || (project === "-" ? !d.project : d.project === project))
    && matches(search, d.counterparty, d.number, d.description, d.project));
  const rows = found.filter((d) => f.test(d) && (!bucket || (Number(d.outstanding) > 0 && bucketOf(d) === bucket)));
  const projects = [...new Set(docs.map((d) => d.project).filter((x): x is string => !!x))].sort();
  const label = side === "customer" ? { who: "Customer", pay: "Record payment", paid: "Received" } : { who: "Supplier", pay: "Pay", paid: "Paid" };
  return (
    <>
      <ListTools q={search} setQ={setSearch} placeholder={`Search ${side === "customer" ? "customer" : "supplier"}, document number or project`}
                 shown={found.length} total={docs.length} noun={side === "customer" ? "invoices" : "bills"} filtered={!!project} onClear={() => setProject("")}>
        <FilterSelect label="Projects" value={project} onChange={setProject} options={[...projects.map((x) => [x, x] as [string, string]), ["-", "Not for a project"]]} />
      </ListTools>
      <div className="toolbar-row">
        <div className="chips" role="tablist" aria-label="Show">
          {FILTERS.map((x) => (
            <button key={x.key} role="tab" aria-selected={filter === x.key && !bucket} className={`chip${filter === x.key && !bucket ? " on" : ""}`}
                    onClick={() => { setFilter(x.key); setBucket(null); }}>
              {x.key === "open" && side === "supplier" ? "To pay" : x.label} <span className="chip-count">{found.filter(x.test).length}</span>
            </button>
          ))}
        </div>
        {bucket && <button className="link-btn" onClick={() => setBucket(null)}>Clear the ageing filter</button>}
      </div>
      <section className="panel">
        {rows.length === 0 ? <div className="empty">{found.length < docs.length ? "Nothing matches the search or filters." : "Nothing here."}</div> : (
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>{label.who} and document</th><th>Project</th><th>Dated</th><th>Due</th><th className="r">Total</th><th className="r">{label.paid}</th><th className="r">Outstanding</th><th>Status</th>{canEdit && <th><span className="sr-only">Actions</span></th>}</tr></thead>
              <tbody>
                {rows.map((d) => (
                  <tr key={d.id}>
                    <td><button className="link-like row-link" onClick={() => open({ kind: "doc", id: d.id })}>{d.counterparty}</button>
                      <span className="sub">{d.number} · {d.description}{d.bill_kind ? ` · ${d.bill_kind === "goods" ? "goods" : "service"}` : ""}</span></td>
                    <td className="nowrap">{d.project ?? "–"}</td>
                    <td className="nowrap">{dayMonth(d.date)}</td>
                    <td className="nowrap">{d.due_date ? dayMonth(d.due_date) : "–"}</td>
                    <td className="r">{inr(d.total)}</td>
                    <td className="r">{Number(d.settled) ? inr(d.settled) : "–"}</td>
                    <td className="r"><strong>{Number(d.outstanding) ? inr(d.outstanding) : "–"}</strong></td>
                    <td><span className={`pill ${statusPill[d.status]}`}>{d.status_label}</span></td>
                    {canEdit && <td className="row-actions">{Number(d.outstanding) > 0 && <button className="btn btn-small btn-ghost" onClick={() => open({ kind: "pay", doc: d })}>{label.pay}</button>}</td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}

function PartyTable({ rows, who }: { rows: { name: string; outstanding: string; overdue: string; oldest_days_late: number; documents: number }[]; who: string }) {
  return (
    <table className="data compact">
      <thead><tr><th>{who}</th><th className="r">Outstanding</th><th className="r">Late</th></tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.name}>
            <td>{r.name}<span className="sub">{r.documents} open{r.oldest_days_late ? ` · oldest ${r.oldest_days_late} days late` : ""}</span></td>
            <td className="r">{inrCompact(r.outstanding)}</td>
            <td className={`r${Number(r.overdue) ? " money-late" : ""}`}>{Number(r.overdue) ? inrCompact(r.overdue) : "–"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function FinanceReceivables() {
  const canEdit = useCan("finance", "edit");
  const [bucket, setBucket] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["fin", "receivables"], queryFn: () => api<ReceivablesData>("/api/finance/receivables") });
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const s = q.data.summary;
  return (
    <FinanceShell title="Finance" summary={`Customers owe ${inrCompact(s.total)} on ${s.open_count} invoices; ${inrCompact(s.overdue)} of it is late.`}>
      {(open) => (
        <>
          <div className="grid-2">
            <section className="panel" aria-labelledby="age-h">
              <div className="panel-head"><h2 id="age-h">How late is the money?</h2><span className="aside">Select a bar to list those invoices</span></div>
              <div className="panel-body"><AgeingBars buckets={s.buckets} onPick={setBucket} /></div>
            </section>
            <section className="panel" aria-labelledby="cust-h">
              <div className="panel-head"><h2 id="cust-h">By customer</h2><span className="aside">Advances held {inrCompact(s.advances_unapplied)}</span></div>
              <div className="panel-body table-wrap"><PartyTable rows={s.by_customer} who="Customer" /></div>
            </section>
          </div>
          <h2 className="section-h">Invoices</h2>
          <DocList docs={q.data.invoices} side="customer" open={open} canEdit={canEdit} bucket={bucket} setBucket={setBucket} />
        </>
      )}
    </FinanceShell>
  );
}

export function FinancePayables() {
  const canEdit = useCan("finance", "edit");
  const [bucket, setBucket] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["fin", "payables"], queryFn: () => api<PayablesData>("/api/finance/payables") });
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const s = q.data.summary;
  return (
    <FinanceShell title="Finance" summary={`We owe suppliers ${inrCompact(s.total)}; ${inrCompact(s.due_next_7_days)} falls due in the next 7 days.`}>
      {(open) => (
        <>
          <section className="panel kpis kpis-3" aria-label="Payables figures">
            <Kpi label="Late to suppliers" value={inrCompact(s.overdue)} tone={Number(s.overdue) ? "bad" : undefined} sub={`${s.overdue_count} bills`} />
            <Kpi label="Goods received, not yet billed" value={inrCompact(s.goods_not_billed)} sub="Bills still expected from suppliers" />
            <Kpi label="TDS to deposit" value={inrCompact(s.tds_payable)} sub="Deducted from supplier bills" />
          </section>
          <div className="grid-2">
            <section className="panel" aria-labelledby="page-h">
              <div className="panel-head"><h2 id="page-h">How late are we paying?</h2><span className="aside">Select a bar to list those bills</span></div>
              <div className="panel-body"><AgeingBars buckets={s.buckets} onPick={setBucket} /></div>
            </section>
            <section className="panel" aria-labelledby="ven-h">
              <div className="panel-head"><h2 id="ven-h">By supplier</h2></div>
              <div className="panel-body table-wrap"><PartyTable rows={s.by_vendor} who="Supplier" /></div>
            </section>
          </div>
          <h2 className="section-h">Supplier bills</h2>
          <DocList docs={q.data.bills} side="supplier" open={open} canEdit={canEdit} bucket={bucket} setBucket={setBucket} />
        </>
      )}
    </FinanceShell>
  );
}

// ---- Profit and loss -------------------------------------------------------------------------

export function FinanceProfitLoss() {
  const q = useQuery({ queryKey: ["fin", "pnl"], queryFn: () => api<PL>("/api/finance/profit-and-loss") });
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const p = q.data;
  return (
    <FinanceShell title="Finance" summary={`Profit booked this financial year, ${date(p.from)} to ${date(p.to)}, from invoices and the cost recognised against them.`}>
      {() => (
        <>
          <section className="panel kpis" aria-label="Profit figures">
            <Kpi label="Revenue" value={inrCompact(p.revenue)} sub="Invoiced, before GST" />
            {p.visibility === "full" ? (
              <>
                <Kpi label="Cost of sales" value={inrCompact(p.cost_of_sales ?? 0)} sub="Materials and work charged to billed milestones" />
                <Kpi label="Gross profit" value={inrCompact(p.gross_profit ?? 0)} sub={p.gross_margin_pct ? `${p.gross_margin_pct}% gross margin` : undefined} />
                <Kpi label="Work in progress" value={inrCompact(p.wip ?? 0)} sub="Cost on site, not yet billed" />
              </>
            ) : (
              <Kpi label="Gross margin" value={p.gross_margin_pct ? `${p.gross_margin_pct}%` : "Not shown"}
                   sub={p.visibility === "margin" ? "Your role sees margin %, not costs" : "Your role sees prices only"} />
            )}
          </section>
          <div className="grid-2">
            <section className="panel" aria-labelledby="pm-h">
              <div className="panel-head"><h2 id="pm-h">Revenue and margin by project</h2><span className="aside">Dark part of each bar is gross profit</span></div>
              <div className="panel-body"><ProjectMarginBars rows={p.projects} /></div>
            </section>
            <section className="panel" aria-labelledby="st-h">
              <div className="panel-head"><h2 id="st-h">Statement</h2></div>
              <div className="panel-body">
                <dl className="statement">
                  <div><dt>Revenue from projects</dt><dd>{inr2(p.revenue)}</dd></div>
                  {p.cost_of_sales !== null && <div><dt>Less cost of sales</dt><dd>({inr2(p.cost_of_sales)})</dd></div>}
                  {p.gross_profit !== null && <div className="grand"><dt>Gross profit</dt><dd>{inr2(p.gross_profit)}</dd></div>}
                </dl>
                {p.visibility !== "full" && <p className="fine" style={{ marginTop: 12 }}>Costs are not shown for your role.</p>}
                <p className="fine" style={{ marginTop: 12 }}>Overheads such as salaries and rent are added in the next release. Figures are before tax.</p>
              </div>
            </section>
          </div>
        </>
      )}
    </FinanceShell>
  );
}

// ---- Books: trial balance and journals, for the accountant ----------------------------------

const TYPE_ORDER = [["asset", "Assets"], ["liability", "Liabilities"], ["income", "Income"], ["expense", "Expenses"]] as const;

export function FinanceBooks() {
  const tb = useQuery({ queryKey: ["tb"], queryFn: () => api<TrialBalance>("/api/finance/trial-balance") });
  const js = useQuery({ queryKey: ["journals"], queryFn: () => api<Journal[]>("/api/finance/journals?limit=200") });
  const [open, setOpen] = useState<string | null>(null);
  const [q, setQ] = useState("");
  if (tb.isLoading || js.isLoading) return <Loading />;
  if (tb.error || js.error || !tb.data || !js.data) return <LoadError message={((tb.error ?? js.error) as Error)?.message ?? ""} />;
  const balanced = Number(tb.data.total) === 0;
  const debit = tb.data.rows.reduce((s, r) => s + Math.max(Number(r.balance), 0), 0);
  const credit = tb.data.rows.reduce((s, r) => s + Math.max(-Number(r.balance), 0), 0);
  const needle = q.trim().toLowerCase();
  const journals = js.data.filter((j) => !needle || [j.journal_id, j.source_document, eventLabel(j.event_type), j.rule].some((x) => x.toLowerCase().includes(needle)));
  return (
    <FinanceShell title="Finance" summary="The books behind every figure: each journal was posted by an approved rule from a business document.">
      {() => (
        <div className="grid-2 books">
          <section className="panel" aria-labelledby="tb-h">
            <div className="panel-head"><h2 id="tb-h">Trial balance, {tb.data!.company}</h2>{balanced && <span className="status-ok"><CheckIcon />Debits equal credits</span>}</div>
            <div className="panel-body table-wrap">
              <table className="data compact">
                <thead><tr><th>Account</th><th className="r">Debit</th><th className="r">Credit</th></tr></thead>
                <tbody>
                  {TYPE_ORDER.map(([type, label]) => {
                    const rows = tb.data!.rows.filter((r) => r.type === type && Number(r.balance) !== 0);
                    if (!rows.length) return null;
                    return (
                      <Fragment key={type}>
                        <tr className="group-row"><td colSpan={3}>{label}</td></tr>
                        {rows.map((r) => {
                          const b = Number(r.balance);
                          return (
                            <tr key={r.account}>
                              <td>{r.name}<span className="sub">{r.account}</span></td>
                              <td className="r">{b > 0 ? inr2(b) : ""}</td>
                              <td className="r">{b < 0 ? inr2(-b) : ""}</td>
                            </tr>
                          );
                        })}
                      </Fragment>
                    );
                  })}
                </tbody>
                <tfoot><tr><td>Total</td><td className="r">{inr2(debit)}</td><td className="r">{inr2(credit)}</td></tr></tfoot>
              </table>
            </div>
          </section>
          <section className="panel" aria-labelledby="j-h">
            <div className="panel-head"><h2 id="j-h">Journals</h2>
              <input className="search" type="search" placeholder="Search number, document or rule" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search journals" /></div>
            <div className="panel-body table-wrap">
              <table className="data compact">
                <thead><tr><th>Journal</th><th>Date</th><th className="r">Amount</th></tr></thead>
                <tbody>
                  {journals.map((j) => (
                    <Fragment key={j.journal_id}>
                      <tr>
                        <td>
                          <button className="link-like row-link" aria-expanded={open === j.journal_id} onClick={() => setOpen(open === j.journal_id ? null : j.journal_id)}>
                            {open === j.journal_id ? "▾" : "▸"} {eventLabel(j.event_type)}
                          </button>
                          <span className="sub">{j.journal_id} · {j.source_document} · rule {j.rule}</span>
                        </td>
                        <td className="nowrap">{dayMonth(j.date)}</td>
                        <td className="r">{inr(j.total)}</td>
                      </tr>
                      {open === j.journal_id && (
                        <tr><td colSpan={3} className="lines-cell">
                          <table className="lines">
                            <colgroup><col /><col style={{ width: "24%" }} /><col style={{ width: "24%" }} /></colgroup>
                            <thead><tr><th>Account</th><th className="r">Debit</th><th className="r">Credit</th></tr></thead>
                            <tbody>
                              {j.lines.map((l) => (
                                <tr key={l.line}>
                                  <td>{l.account_name}<span className="sub">{l.account}{l.dimensions.project ? ` · ${l.dimensions.project}` : ""} · {l.memo}</span></td>
                                  <td className="r">{l.side === "debit" ? inr2(l.amount) : ""}</td>
                                  <td className="r">{l.side === "credit" ? inr2(l.amount) : ""}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </td></tr>
                      )}
                    </Fragment>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
    </FinanceShell>
  );
}
