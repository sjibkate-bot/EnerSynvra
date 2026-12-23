import { DragEvent, FormEvent, useMemo, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckIcon } from "../../components/Brand";
import { ContactDialog } from "../../components/ContactDialog";
import { ViewSwitch, useView } from "../../components/ViewSwitch";
import { Dialog } from "../../components/Dialog";
import { FilterSelect, ListTools, matches, useListQuery } from "../../components/ListTools";
import { ApiError, api } from "../../lib/api";
import { useCan } from "../../lib/access";
import { Duplicate, KIND_OPTIONS, Lead, leadSize, statusLabel, useMeta } from "../../lib/crm";
import { ago, followUp, inrCompact, kwp } from "../../lib/format";
import { LoadError, Loading } from "../Dashboard";
import { CrmHeader } from "./CrmTabs";

const FILTERS = [
  { key: "open", label: "Open", statuses: ["new", "contacted"] },
  { key: "qualified", label: "Qualified", statuses: ["qualified"] },
  { key: "disqualified", label: "Disqualified", statuses: ["disqualified"] },
  { key: "all", label: "All", statuses: ["new", "contacted", "qualified", "disqualified"] },
];

const statusPill: Record<Lead["status"], string> = { new: "pill-info", contacted: "", qualified: "pill-good", disqualified: "pill-critical" };

export default function Leads() {
  const location = useLocation();
  const saved = (location.state as { saved?: string } | null)?.saved;
  const [filter, setFilter] = useState("open");
  const [qualifying, setQualifying] = useState<Lead | null>(null);
  const [disqualifying, setDisqualifying] = useState<Lead | null>(null);
  const [contacting, setContacting] = useState<Lead | null>(null);
  const [notice, setNotice] = useState<string | null>(saved ? `Lead saved: ${saved}.` : null);
  const canEdit = useCan("acquisition", "edit");
  const [view, setView] = useView("leads", "board");

  const leads = useQuery({ queryKey: ["leads"], queryFn: () => api<Lead[]>("/api/crm/leads") });
  const [q, setQ] = useListQuery();
  const [kind, setKind] = useState("");
  const [source, setSource] = useState("");
  const [owner, setOwner] = useState("");

  // Search and filters apply to the board and the list alike; the status chips only to the list.
  const found = useMemo(() => (leads.data ?? []).filter((l) =>
    (!kind || l.kind === kind) && (!source || l.source === source) && (!owner || l.owner === owner)
    && matches(q, l.company_name, l.contact_name, l.phone, l.email, l.city, l.gstin, l.industry)), [leads.data, q, kind, source, owner]);
  const rows = useMemo(() => {
    const st = FILTERS.find((x) => x.key === filter)!.statuses;
    return found.filter((l) => st.includes(l.status));
  }, [found, filter]);

  if (leads.isLoading) return <Loading />;
  if (leads.error || !leads.data) return <LoadError message={(leads.error as Error)?.message ?? ""} />;

  const counts = Object.fromEntries(FILTERS.map((x) => [x.key, found.filter((l) => x.statuses.includes(l.status)).length]));
  const sources = [...new Set(leads.data.map((l) => l.source).filter(Boolean))].sort();
  const owners = [...new Set(leads.data.map((l) => l.owner).filter(Boolean))].sort();
  const clear = () => { setQ(""); setKind(""); setSource(""); setOwner(""); };
  const openLeads = leads.data.filter((l) => ["new", "contacted"].includes(l.status));
  const openKwp = openLeads.filter((l) => l.kind === "solar").reduce((s, l) => s + Number(l.estimated_kwp ?? 0), 0);
  const openOther = openLeads.filter((l) => l.kind !== "solar").length;

  return (
    <div className={view === "board" ? "page page-wide" : "page"}>
      <CrmHeader title="Customer acquisition"
                 summary={`${counts.open} open leads waiting to be qualified: about ${kwp(openKwp)} of solar${openOther ? `, and ${openOther} for water treatment or control panels` : ""}.`} />

      {notice && <div className="notice" role="status"><CheckIcon />{notice}<button className="link-btn" onClick={() => setNotice(null)}>Dismiss</button></div>}

      <ListTools q={q} setQ={setQ} placeholder="Search company, contact, phone, email or city"
                 shown={found.length} total={leads.data.length} noun="leads" filtered={!!(kind || source || owner)} onClear={clear}>
        <FilterSelect label="Kinds" all="Solar, water and panels" value={kind} onChange={setKind} options={KIND_OPTIONS} />
        <FilterSelect label="Sources" value={source} onChange={setSource} options={sources.map((x) => [x, x.charAt(0).toUpperCase() + x.slice(1).replace(/_/g, " ")])} />
        <FilterSelect label="Owners" all="Everyone" value={owner} onChange={setOwner} options={owners.map((x) => [x, x])} />
      </ListTools>

      <div className="toolbar-row">
        {view === "list" ? (
          <div className="chips" role="tablist" aria-label="Lead status">
            {FILTERS.map((x) => (
              <button key={x.key} role="tab" aria-selected={filter === x.key} className={`chip${filter === x.key ? " on" : ""}`} onClick={() => setFilter(x.key)}>
                {x.label} <span className="chip-count">{counts[x.key]}</span>
              </button>
            ))}
          </div>
        ) : <p className="toolbar-note">{canEdit ? "Drag a lead to the next column, or use Move to on the card." : "Leads by status."}</p>}
        <ViewSwitch view={view} onChange={setView} />
      </div>

      {view === "board" && (
        <LeadBoard leads={found} canEdit={canEdit}
                   onContact={setContacting} onQualify={setQualifying} onDisqualify={setDisqualifying}
                   onShowAll={(f) => { setFilter(f); setView("list"); }} />
      )}

      {view === "list" && <section className="panel">
        {rows.length === 0 ? (
          <div className="empty">{found.length < leads.data.length ? <>No leads match the search or filters. <button className="link-btn" onClick={clear}>Clear them</button></> : "No leads here. Capture a lead to start the pipeline."}</div>
        ) : (
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th>Customer and contact</th><th>Type and location</th><th>Source</th><th className="r">Estimated size</th>
                  <th>Owner</th><th>Received</th><th>Status</th>{canEdit && <th><span className="sr-only">Actions</span></th>}
                </tr>
              </thead>
              <tbody>
                {rows.map((l) => (
                  <tr key={l.id}>
                    <td>
                      <Link to={`/app/crm/leads/${l.id}`} className="row-link">{l.company_name}</Link>
                      <span className="sub">{l.customer_type === "individual" ? "Individual" : `${l.contact_name}${l.designation ? `, ${l.designation}` : ""}`} · {l.phone ?? l.email}</span>
                      {l.notes && <span className="sub note">{l.notes}</span>}
                    </td>
                    <td>{l.customer_type === "individual" ? l.property_label : l.industry}<span className="sub">{l.city}, {l.state}{l.tariff_category ? ` · ${l.tariff_category}` : ""}</span></td>
                    <td>{l.source_label}</td>
                    <td className="r">{leadSize(l) ?? "–"}{l.kind !== "solar" && <span className="sub">{l.kind_label}</span>}</td>
                    <td>{l.owner}</td>
                    <td className="nowrap">{ago(l.created_at)}</td>
                    <td>
                      <span className={`pill ${statusPill[l.status]}`}>{statusLabel[l.status]}</span>
                      {l.disqualify_reason && <span className="sub">{l.disqualify_reason}</span>}
                      <ContactStatus lead={l} />
                    </td>
                    {canEdit && (
                      <td className="row-actions"><div className="row-actions-inner">
                        {["new", "contacted"].includes(l.status) && (
                          <button className="btn btn-small btn-ghost" onClick={() => setContacting(l)}>{l.status === "new" ? "Mark contacted" : "Log contact"}</button>
                        )}
                        {["new", "contacted"].includes(l.status) && (
                          <>
                            <button className="btn btn-small btn-primary" onClick={() => setQualifying(l)}>Qualify</button>
                            <button className="btn btn-small btn-quiet" onClick={() => setDisqualifying(l)}>Disqualify</button>
                          </>
                        )}
                      </div></td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>}

      {qualifying && <QualifyDialog lead={qualifying} onClose={() => setQualifying(null)}
                                    onDone={(msg) => { setQualifying(null); setNotice(msg); }} />}
      {contacting && <ContactDialog lead={contacting} onClose={() => setContacting(null)}
                                    onDone={(msg) => { setContacting(null); setNotice(msg); }} />}
      {disqualifying && <DisqualifyDialog lead={disqualifying} onClose={() => setDisqualifying(null)}
                                          onDone={(msg) => { setDisqualifying(null); setNotice(msg); }} />}
    </div>
  );
}

const COLUMNS: { key: Lead["status"]; label: string; empty: string }[] = [
  { key: "new", label: "New", empty: "No new leads. Capture a lead to start." },
  { key: "contacted", label: "Contacted", empty: "Drop a lead here after the first call." },
  { key: "qualified", label: "Qualified", empty: "Drop a lead here to create an opportunity." },
  { key: "disqualified", label: "Disqualified", empty: "Drop a lead here if it is not a fit." },
];
const CLOSED_SHOWN = 6;

/**
 * Leads as a board. Moving a card always asks for what the step needs: notes of the
 * conversation for Contacted, the deal details for Qualified, a reason for Disqualified.
 */
function LeadBoard({ leads, canEdit, onContact, onQualify, onDisqualify, onShowAll }: {
  leads: Lead[]; canEdit: boolean;
  onContact: (l: Lead) => void; onQualify: (l: Lead) => void; onDisqualify: (l: Lead) => void;
  onShowAll: (filter: string) => void;
}) {
  const [dragging, setDragging] = useState<Lead | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [hint, setHint] = useState<string | null>(null);

  function moveTo(l: Lead, to: Lead["status"]) {
    setHint(null);
    if (to === "new") { setHint("A lead cannot go back to New once it has been worked."); return; }
    if (to === "contacted") onContact(l);
    else if (to === "qualified") onQualify(l);
    else if (to === "disqualified") onDisqualify(l);
  }
  const accepts = (to: Lead["status"]) => !!dragging && to !== "new" && !(to === "contacted" && dragging.status === "contacted") && to !== dragging.status;
  const onDrop = (to: Lead["status"]) => (e: DragEvent) => {
    e.preventDefault();
    setOver(null);
    const l = dragging;
    setDragging(null);
    if (l && accepts(to)) moveTo(l, to);
    else if (l && to === "new") moveTo(l, to);
  };

  return (
    <>
      {hint && <div className="form-error" role="alert" style={{ marginBottom: 12 }}>{hint}</div>}
      <div className="board board-4" role="list" aria-label="Leads by status">
        {COLUMNS.map((c) => {
          const all = leads.filter((l) => l.status === c.key);
          const closed = c.key === "qualified" || c.key === "disqualified";
          const cards = closed ? all.slice(0, CLOSED_SHOWN) : all;
          const est = all.filter((l) => l.kind === "solar").reduce((s, l) => s + Number(l.estimated_kwp ?? 0), 0);
          const dropState = dragging ? (accepts(c.key) ? (over === c.key ? " drop" : " can-drop") : " no-drop") : "";
          return (
            <section key={c.key} role="listitem" aria-label={c.label} className={`column${closed ? " column-closed" : ""}${dropState}`}
                     onDragOver={(e) => { if (canEdit && dragging) { e.preventDefault(); e.dataTransfer.dropEffect = accepts(c.key) ? "move" : "none"; setOver(c.key); } }}
                     onDragLeave={() => setOver(null)} onDrop={onDrop(c.key)}>
              <header className="column-head">
                <h2>{c.label} <span className="count">{all.length}</span></h2>
                <div className="column-value">{est ? `about ${kwp(est)} of solar` : "\u00a0"}</div>
              </header>
              <div className="cards">
                {cards.map((l) => {
                  const movable = canEdit && (l.status === "new" || l.status === "contacted");
                  return (
                    <article key={l.id} className={`card lead-card${dragging?.id === l.id ? " dragging" : ""}${movable ? "" : " static"}`} draggable={movable}
                             onDragStart={(e) => { e.dataTransfer.setData("text/plain", l.id); e.dataTransfer.effectAllowed = "move"; setDragging(l); setHint(null); }}
                             onDragEnd={() => { setDragging(null); setOver(null); }}>
                      <Link to={`/app/crm/leads/${l.id}`} className="card-open">
                        <span className="card-customer">{l.company_name}</span>
                        <span className="card-title">{l.kind !== "solar" && <>{l.kind_label} · </>}{l.customer_type === "individual" ? l.property_label : l.industry} · {l.city}</span>
                      </Link>
                      <div className="card-figures">
                        <span className="card-value">{leadSize(l) ?? "Size unknown"}</span>
                        <span>{l.source_label}</span>
                      </div>
                      <div className="card-meta">
                        <span>{l.owner}</span>
                        <span>{l.status === "disqualified" ? "" : ago(l.created_at)}</span>
                      </div>
                      <ContactStatus lead={l} />
                      {l.status === "disqualified" && l.disqualify_reason && <span className="sub">{l.disqualify_reason}</span>}
                      {movable && (
                        <label className="card-move">
                          <span className="sr-only">Move {l.company_name} to</span>
                          <select value="" onChange={(e) => e.target.value && moveTo(l, e.target.value as Lead["status"])}>
                            <option value="">Move to…</option>
                            <option value="contacted">{l.status === "new" ? "Contacted" : "Contacted (log another contact)"}</option>
                            <option value="qualified">Qualified</option>
                            <option value="disqualified">Disqualified</option>
                          </select>
                        </label>
                      )}
                    </article>
                  );
                })}
                {all.length === 0 && <p className="column-empty">{canEdit ? c.empty : "No leads"}</p>}
                {all.length > cards.length && (
                  <button className="link-btn column-more" onClick={() => onShowAll(c.key)}>Show all {all.length} in the list</button>
                )}
              </div>
            </section>
          );
        })}
      </div>
    </>
  );
}

/** Last contact and the next follow-up, under the status of an open lead. */
export function ContactStatus({ lead }: { lead: Lead }) {
  if (!["new", "contacted"].includes(lead.status)) return null;
  if (lead.next_follow_up_on) {
    const f = followUp(lead.next_follow_up_on);
    return <span className={`sub follow${f.overdue ? " overdue" : ""}`}>{f.text}</span>;
  }
  return lead.last_contacted_at ? <span className="sub">Last contact {ago(lead.last_contacted_at)}</span> : null;
}

export function QualifyDialog({ lead, onClose, onDone }: { lead: Lead; onClose: () => void; onDone: (msg: string) => void }) {
  const meta = useMeta();
  const qc = useQueryClient();
  const [title, setTitle] = useState(lead.kind === "water" ? "Effluent treatment plant" : lead.kind === "panels" ? "Control panels"
    : lead.customer_type === "individual" ? `${lead.property_label ?? "Home"} rooftop solar` : "Rooftop solar");
  const [capacity, setCapacity] = useState(lead.estimated_kwp ? String(Number(lead.estimated_kwp)) : "");
  const [kind, setKind] = useState<string>(lead.kind ?? "solar");
  const [kld, setKld] = useState(lead.capacity_kld ? String(Number(lead.capacity_kld)) : "");
  const [value, setValue] = useState("");
  const [close, setClose] = useState("");
  const [owner, setOwner] = useState(lead.owner);
  const [link, setLink] = useState<string>("");
  const [error, setError] = useState<string | null>(null);

  const params = new URLSearchParams(Object.entries({ gstin: lead.gstin ?? "", phone: lead.phone ?? "", email: lead.email ?? "", company: lead.company_name })
    .filter(([, v]) => v)).toString();
  const dups = useQuery({ queryKey: ["dups", params], queryFn: () => api<Duplicate[]>(`/api/crm/duplicates?${params}`) });
  const customers = (dups.data ?? []).filter((d) => d.kind === "customer");
  const indicative = kind === "solar" ? Number(capacity || 0) * 42000 : 0;

  const go = useMutation({
    mutationFn: () => api(`/api/crm/leads/${lead.id}/qualify`, {
      method: "POST",
      body: JSON.stringify({ title, kind, capacity_kwp: kind === "solar" ? capacity : "0", capacity_kld: kind === "water" ? kld || null : null,
                             value_inr: value || null, expected_close: close || null, owner,
                             existing_customer_id: link || null }),
    }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["opps"] });
      qc.invalidateQueries({ queryKey: ["segments"] });
      onDone(`${lead.company_name} qualified. The opportunity is in the pipeline under Qualified.`);
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The lead could not be qualified. Try again."),
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    go.mutate();
  }

  return (
    <Dialog title={`Qualify ${lead.company_name}`} onClose={onClose}>
      <form onSubmit={submit}>
        <p className="muted">This creates the opportunity{link ? "" : " and the customer record"} and moves it into the sales pipeline.</p>
        <label className="field"><span className="field-label">Opportunity title</span><input value={title} onChange={(e) => setTitle(e.target.value)} required minLength={3} /></label>
        <div className="form-grid">
          <label className="field"><span className="field-label">What it is for</span>
            <select value={kind} onChange={(e) => { setKind(e.target.value); if (e.target.value !== "solar" && title === "Rooftop solar") setTitle(e.target.value === "water" ? "Effluent treatment plant" : "Control panels"); }}>
              {KIND_OPTIONS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
            </select></label>
          {kind === "solar" && <label className="field"><span className="field-label">Capacity (kWp)</span><input inputMode="decimal" value={capacity} onChange={(e) => setCapacity(e.target.value)} required /></label>}
          {kind === "water" && <label className="field"><span className="field-label">Capacity (KLD)</span>
            <input inputMode="decimal" value={kld} onChange={(e) => setKld(e.target.value)} required />
            <span className="field-hint">Kilolitres a day of water or effluent to treat.</span></label>}
          <label className="field"><span className="field-label">Deal value (₹)</span>
            <input inputMode="numeric" value={value} onChange={(e) => setValue(e.target.value)} placeholder={kind === "solar" ? "Leave blank for indicative" : ""} required={kind !== "solar"} />
            <span className="field-hint">{kind !== "solar" ? "Your estimate until the design is priced." : indicative ? `Indicative: ${inrCompact(indicative)} at ₹42,000 per kWp.` : "Indicative: ₹42,000 per kWp."}</span>
          </label>
          <label className="field"><span className="field-label">Expected close</span><input type="date" value={close} onChange={(e) => setClose(e.target.value)} /></label>
          <label className="field"><span className="field-label">Owner</span>
            <select value={owner} onChange={(e) => setOwner(e.target.value)}>{meta.data?.owners.map((o) => <option key={o}>{o}</option>)}</select>
          </label>
        </div>
        {customers.length > 0 && (
          <fieldset className="link-choice">
            <legend>This company may already be a customer</legend>
            <label><input type="radio" name="link" checked={link === ""} onChange={() => setLink("")} /> Create a new customer</label>
            {customers.map((c) => (
              <label key={c.id}><input type="radio" name="link" checked={link === c.id} onChange={() => setLink(c.id)} />
                Link to {c.name}, {c.city} <span className="muted">({c.reasons.join(", ")})</span></label>
            ))}
          </fieldset>
        )}
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={go.isPending || !capacity}>{go.isPending ? "Qualifying…" : "Qualify lead"}</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

export function DisqualifyDialog({ lead, onClose, onDone }: { lead: Lead; onClose: () => void; onDone: (msg: string) => void }) {
  const qc = useQueryClient();
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const go = useMutation({
    mutationFn: () => api(`/api/crm/leads/${lead.id}/disqualify`, { method: "POST", body: JSON.stringify({ reason }) }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["leads"] });
      onDone(`${lead.company_name} disqualified.`);
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The lead could not be disqualified. Try again."),
  });
  return (
    <Dialog title={`Disqualify ${lead.company_name}`} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); go.mutate(); }}>
        <label className="field"><span className="field-label">Reason</span>
          <textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="For example: load too small, no roof rights, duplicate enquiry" required />
        </label>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-danger" type="submit" disabled={go.isPending || reason.trim().length < 3}>Disqualify lead</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}
