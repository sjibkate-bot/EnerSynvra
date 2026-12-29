import { FilterSelect, ListTools, matches, useListQuery } from "../components/ListTools";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CheckIcon } from "../components/Brand";
import { Dialog } from "../components/Dialog";
import { ApiError, api } from "../lib/api";
import { PendingChange, useInbox } from "../lib/approvals";
import { ago, date, inrCompact } from "../lib/format";
import { LoadError, Loading } from "./Dashboard";

export default function Approvals() {
  const q = useInbox();
  const [deciding, setDeciding] = useState<{ change: PendingChange; approve: boolean } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [search, setSearch] = useListQuery();
  const [type, setType] = useState("");
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const { duties } = q.data;
  // Search every text field of an item (number, customer, project, vendor, title, who sent it).
  const text = (x: object) => Object.values(x).flatMap((v) => typeof v === "string" ? [v]
    : Array.isArray(v) ? v.map((l) => (l && typeof l === "object" && "name" in l ? String(l.name) : "")) : []);
  const pick = <T extends object,>(key: string, arr: T[] | undefined) => (!type || type === key ? (arr ?? []).filter((x) => matches(search, ...text(x))) : []);
  const quotes = pick("quotes", q.data.quotes);
  const changes = pick("rules", q.data.changes);
  const plans = pick("plans", q.data.plans);
  const orders = pick("orders", q.data.orders);
  const requests = pick("requests", q.data.requests);
  const heldBills = pick("bills", q.data.held_bills);
  const changeOrders = pick("change_orders", q.data.change_orders);
  const workOrders = pick("work_orders", q.data.work_orders);
  const issueReqs = pick("issue_requests", q.data.material_requests);
  const all = q.data.quotes.length + q.data.changes.length + (q.data.plans?.length ?? 0) + (q.data.orders?.length ?? 0) + (q.data.requests?.length ?? 0)
    + (q.data.held_bills?.length ?? 0) + (q.data.change_orders?.length ?? 0) + (q.data.work_orders?.length ?? 0) + (q.data.material_requests?.length ?? 0);
  const shownCount = quotes.length + changes.length + plans.length + orders.length + requests.length + heldBills.length + changeOrders.length + workOrders.length + issueReqs.length;
  const roleLine = duties.length
    ? `You approve as ${duties.map((d) => d.label + (d.acting_as === "delegate" ? " (standing in)" : "")).join(" and ")}.`
    : "You do not hold an approval duty. An administrator assigns them in Settings.";

  return (
    <div className="page">
      <div className="page-head"><div><h1>Approvals</h1><p>{roleLine} Steps run in order: Purchase head, then Finance head, then CEO.</p></div></div>
      {notice && <div className="notice" role="status"><CheckIcon />{notice}<button className="link-btn" onClick={() => setNotice(null)}>Dismiss</button></div>}

      {all > 3 && (
        <ListTools q={search} setQ={setSearch} placeholder="Search number, customer, project, vendor or who sent it"
                   shown={shownCount} total={all} noun="items" filtered={!!type} onClear={() => setType("")}>
          <FilterSelect label="Types" all="Everything waiting" value={type} onChange={setType} options={[
            ["quotes", "Quotations"], ["change_orders", "Change orders"], ["work_orders", "Work orders"], ["orders", "Purchase orders"],
            ["bills", "Held supplier bills"], ["requests", "Purchase requests"], ["issue_requests", "Material from the store"], ["plans", "Project plans"], ["rules", "Business rule changes"]]} />
        </ListTools>
      )}
      {(!type || type === "quotes") && <section className="panel" aria-labelledby="ap-q">
        <div className="panel-head"><h2 id="ap-q">Quotations waiting for you</h2><span className="aside">{quotes.length}</span></div>
        <div className="panel-body">
          {quotes.length === 0 ? <p className="empty">{search ? "No quotations match." : "Nothing is waiting for you."}</p> : (
            <ul className="inbox">
              {quotes.map((x) => (
                <li key={x.id}>
                  <div>
                    <Link to={`/app/commercial/quotes/${x.id}`}><strong>{x.title}</strong></Link>
                    <div className="muted">
                      {inrCompact(x.price)} before GST · margin <span className="bad-text">{x.margin_pct}%</span> · from {x.submitted_by}
                      {x.submitted_at && <>, {ago(x.submitted_at)}</>}
                    </div>
                    {x.reason && <p className="inbox-reason">“{x.reason}”</p>}
                  </div>
                  <div className="inbox-act">
                    <span className="pill pill-warning">Your step: {x.duty}{x.acting_as === "delegate" ? " (standing in)" : ""}</span>
                    <Link className="btn btn-small btn-primary" to={`/app/commercial/quotes/${x.id}`}>Review</Link>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>}

      {changeOrders.length > 0 && (
        <section className="panel" aria-labelledby="ap-co">
          <div className="panel-head"><h2 id="ap-co">Change orders waiting for you</h2><span className="aside">{changeOrders.length}</span></div>
          <div className="panel-body">
            <ul className="inbox">
              {changeOrders.map((x) => (
                <li key={x.id}>
                  <div>
                    <Link to={`/app/projects/${x.project}/changes/${x.id}`}><strong>{x.number}: {x.title}</strong></Link> on {x.project}
                    <div className="muted">{x.kind_label}{Number(x.contract_change) ? ` · contract ${Number(x.contract_change) > 0 ? "+" : "−"}${inrCompact(Math.abs(Number(x.contract_change)))}` : ""}
                      {x.cost_change !== null && Number(x.cost_change) ? ` · budget ${Number(x.cost_change) > 0 ? "+" : "−"}${inrCompact(Math.abs(Number(x.cost_change)))}` : ""}
                      {" "}· from {x.submitted_by}{x.submitted_at && <>, {ago(x.submitted_at)}</>}</div>
                  </div>
                  <div className="inbox-act">
                    <span className="pill pill-warning">Your step: {x.duty}{x.acting_as === "delegate" ? " (standing in)" : ""}</span>
                    <Link className="btn btn-small btn-primary" to={`/app/projects/${x.project}/changes/${x.id}`}>Review</Link>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        </section>
      )}

      {workOrders.length > 0 && (
        <section className="panel" aria-labelledby="ap-wo">
          <div className="panel-head"><h2 id="ap-wo">Work orders waiting for you</h2><span className="aside">{workOrders.length}</span></div>
          <div className="panel-body">
            <ul className="inbox">
              {workOrders.map((x) => (
                <li key={x.id}>
                  <div>
                    <Link to={`/app/procurement/work-orders/${x.id}`}><strong>{x.number}: {x.vendor}</strong></Link> for {x.project}
                    <div className="muted">{inrCompact(x.taxable)} before GST · {x.title} · from {x.submitted_by}{x.submitted_at && <>, {ago(x.submitted_at)}</>}</div>
                  </div>
                  <div className="inbox-act">
                    <span className="pill pill-warning">Your step: {x.duty}{x.acting_as === "delegate" ? " (standing in)" : ""}</span>
                    <Link className="btn btn-small btn-primary" to={`/app/procurement/work-orders/${x.id}`}>Review</Link>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        </section>
      )}

      {issueReqs.length > 0 && (
        <section className="panel" aria-labelledby="ap-ir">
          <div className="panel-head"><h2 id="ap-ir">Material asked from the store</h2><span className="aside">{issueReqs.length}</span></div>
          <div className="panel-body">
            <ul className="inbox">
              {issueReqs.map((x) => (
                <li key={x.id}>
                  <div>
                    <Link to={`/app/procurement/issue-requests/${x.id}`}><strong>{x.number}</strong></Link> for {x.project} {x.project_name}
                    <div className="muted">{x.lines.map((l) => `${l.name}: ${l.qty} ${l.unit}`).join("; ")} · from {x.requested_by}, {ago(x.created_at)}</div>
                    {x.reason && <p className="inbox-reason">“{x.reason}”</p>}
                  </div>
                  <div className="inbox-act">
                    <Link className="btn btn-small btn-primary" to={`/app/procurement/issue-requests/${x.id}`}>Review</Link>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        </section>
      )}

      {orders.length > 0 && (
        <section className="panel" aria-labelledby="ap-o">
          <div className="panel-head"><h2 id="ap-o">Purchase orders waiting for you</h2><span className="aside">{orders.length}</span></div>
          <div className="panel-body">
            <ul className="inbox">
              {orders.map((x) => (
                <li key={x.id}>
                  <div>
                    <Link to={`/app/procurement/orders/${x.id}`}><strong>{x.number}: {x.vendor}</strong></Link> for {x.project ? `${x.project} ${x.project_name}` : x.charge_label}
                    <div className="muted">{inrCompact(x.taxable)} before GST · {x.summary} · from {x.created_by}{x.submitted_at && <>, {ago(x.submitted_at)}</>}</div>
                    {x.over_budget && <p className="bad-text">Above budget: check the rates before approving.</p>}
                  </div>
                  <div className="inbox-act">
                    <span className="pill pill-warning">Your step: {x.duty}{x.acting_as === "delegate" ? " (standing in)" : ""}</span>
                    <Link className="btn btn-small btn-primary" to={`/app/procurement/orders/${x.id}`}>Review</Link>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        </section>
      )}

      {heldBills.length > 0 && (
        <section className="panel" aria-labelledby="ap-b">
          <div className="panel-head"><h2 id="ap-b">Supplier bills held: they do not match the order</h2><span className="aside">{heldBills.length}</span></div>
          <div className="panel-body">
            <ul className="inbox">
              {heldBills.map((b) => (
                <li key={b.id}>
                  <div>
                    <Link to={`/app/procurement/orders/${b.order_id}`}><strong>{b.vendor}: invoice {b.reference}</strong></Link> on {b.order_number} for {b.project ?? b.charge_label}
                    <div className="muted">{inrCompact(b.taxable)} before GST · entered by {b.created_by}, {ago(b.created_at)}</div>
                    <ul className="change-list">{b.problems.map((p) => <li key={p} className="bad-text">{p}</li>)}</ul>
                  </div>
                  <div className="inbox-act">
                    <span className="pill pill-warning">Your step: release or leave held</span>
                    <Link className="btn btn-small btn-primary" to={`/app/procurement/orders/${b.order_id}`}>Review</Link>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        </section>
      )}

      {requests.length > 0 && (
        <section className="panel" aria-labelledby="ap-r">
          <div className="panel-head"><h2 id="ap-r">Requests for more material</h2><span className="aside">{requests.length}</span></div>
          <div className="panel-body">
            <ul className="inbox">
              {requests.map((x) => (
                <li key={x.id}>
                  <div>
                    <Link to={`/app/procurement/requests/${x.id}`}><strong>{x.number}</strong></Link> for {x.project ? <Link to={`/app/procurement/projects/${x.project}`}>{x.project} {x.project_name}</Link> : x.charge_label}
                    <div className="muted">{x.lines.map((l) => `${l.name}: ${l.qty} ${l.unit}`).join("; ")} · from {x.requested_by}, {ago(x.requested_at)}</div>
                    <p className="inbox-reason">“{x.reason}”</p>
                  </div>
                  <div className="inbox-act">
                    <span className="pill pill-warning">Your step: Purchase head{x.acting_as === "delegate" ? " (standing in)" : ""}</span>
                    <Link className="btn btn-small btn-primary" to={`/app/procurement/requests/${x.id}`}>Review</Link>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        </section>
      )}

      {plans.length > 0 && (
        <section className="panel" aria-labelledby="ap-p">
          <div className="panel-head"><h2 id="ap-p">Project plans and changes waiting for you</h2><span className="aside">{plans.length}</span></div>
          <div className="panel-body">
            <ul className="inbox">
              {plans.map((x) => (
                <li key={`${x.project}-${x.kind ?? "plan"}`}>
                  <div>
                    <Link to={`/app/projects/${x.project}`}><strong>{x.title}</strong></Link>
                    <div className="muted">{x.kind === "revision" ? "Proposed" : "Drawn up"} by {x.submitted_by}, {ago(x.submitted_at)}{x.finish && <> · {x.kind === "revision" ? "would finish" : "finishes"} {date(x.finish)}</>}</div>
                  </div>
                  <div className="inbox-act">
                    <span className="pill pill-warning">Your step: {x.acting_as === "delegate" ? "standing in" : x.kind === "revision" ? "plan change" : "plan approval"}</span>
                    <Link className="btn btn-small btn-primary" to={`/app/projects/${x.project}`}>Review</Link>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        </section>
      )}

      {changes.length > 0 && (
        <section className="panel" aria-labelledby="ap-c">
          <div className="panel-head"><h2 id="ap-c">Business rule changes waiting for the CEO</h2><span className="aside">{changes.length}</span></div>
          <div className="panel-body">
            <ul className="inbox">
              {changes.map((c) => (
                <li key={c.id}>
                  <div>
                    <strong>{c.area_label}</strong>
                    <div className="muted">Proposed by {c.proposed_by}, {ago(c.proposed_at)}</div>
                    <ul className="change-list">{c.summary.split("; ").map((line) => <li key={line}>{line}</li>)}</ul>
                  </div>
                  <div className="inbox-act">
                    <button className="btn btn-small btn-ghost" onClick={() => setDeciding({ change: c, approve: false })}>Reject</button>
                    <button className="btn btn-small btn-primary" onClick={() => setDeciding({ change: c, approve: true })}>Approve</button>
                  </div>
                </li>
              ))}
            </ul>
            <p className="fine">A change takes effect only once you approve it. Every decision is recorded in the change history.</p>
          </div>
        </section>
      )}
      {deciding && <ChangeDecision {...deciding} onClose={() => setDeciding(null)}
                                   onDone={(msg) => { setDeciding(null); setNotice(msg); }} />}
    </div>
  );
}

function ChangeDecision({ change, approve, onClose, onDone }: { change: PendingChange; approve: boolean; onClose: () => void; onDone: (m: string) => void }) {
  const qc = useQueryClient();
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: () => api(`/api/approvals/changes/${change.id}/${approve ? "approve" : "reject"}`, { method: "POST", body: JSON.stringify({ note }) }),
    onSuccess: () => {
      for (const k of [["approvals"], ["settings"], ["com"]]) qc.invalidateQueries({ queryKey: k });
      onDone(approve ? `${change.area_label}: change approved and now in force.` : `${change.area_label}: change rejected.`);
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "That did not work. Try again."),
  });
  return (
    <Dialog title={approve ? `Approve the change to ${change.area_label.toLowerCase()}` : `Reject the change to ${change.area_label.toLowerCase()}`} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); if (!approve && !note.trim()) { setError("Say why, so the administrator knows what to change."); return; } m.mutate(); }} noValidate>
        <ul className="change-list">{change.summary.split("; ").map((line) => <li key={line}>{line}</li>)}</ul>
        <label className="field"><span className="field-label">{approve ? "Note (optional)" : "Why"}{!approve && <span className="req" aria-label="required"> *</span>}</span>
          <textarea className="full" rows={3} value={note} onChange={(e) => setNote(e.target.value)} />
        </label>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={m.isPending}>{approve ? "Approve change" : "Reject change"}</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}
