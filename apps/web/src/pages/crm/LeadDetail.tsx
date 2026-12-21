import { FormEvent, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckIcon } from "../../components/Brand";
import { ContactDialog } from "../../components/ContactDialog";
import { LeadFields, LeadForm, focusFirstError, leadBody, leadToForm, validateLead } from "../../components/LeadFields";
import { RecordActivity } from "../../components/RecordActivity";
import { RecordFiles } from "../../components/RecordFiles";
import { ApiError, api } from "../../lib/api";
import { useCan } from "../../lib/access";
import { Lead, statusLabel, useMeta, leadSize } from "../../lib/crm";
import { ago, date, followUp, inr, kwp } from "../../lib/format";
import { LoadError, Loading } from "../Dashboard";
import { DisqualifyDialog, QualifyDialog } from "./Leads";

const statusPill: Record<Lead["status"], string> = { new: "pill-info", contacted: "", qualified: "pill-good", disqualified: "pill-critical" };

export default function LeadDetail() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const meta = useMeta();
  const q = useQuery({ queryKey: ["lead", id], queryFn: () => api<Lead>(`/api/crm/leads/${id}`) });
  const [editing, setEditing] = useState<LeadForm | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [dialog, setDialog] = useState<"qualify" | "disqualify" | "contact" | null>(null);
  const [tried, setTried] = useState(false);
  const canEdit = useCan("acquisition", "edit");

  const save = useMutation({
    mutationFn: (f: LeadForm) => api<Lead>(`/api/crm/leads/${id}`, { method: "PUT", body: JSON.stringify(leadBody(f)) }),
    onSuccess: (lead) => {
      qc.setQueryData(["lead", id], lead);
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["activity", "lead", id] });
      setEditing(null);
      setNotice("Changes saved.");
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The changes could not be saved. Try again."),
  });

  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? "Lead not found."} />;
  const l = q.data;
  const open = ["new", "contacted"].includes(l.status);
  const source = meta.data?.sources.find((s) => s.key === l.source)?.label ?? l.source_label;

  function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!editing) return;
    setTried(true);
    const found = validateLead(editing);
    const n = Object.keys(found).length;
    if (n) {
      setError(`The changes were not saved. Complete the ${n === 1 ? "highlighted field" : `${n} highlighted fields`} first.`);
      focusFirstError(found);
      return;
    }
    save.mutate(editing);
  }

  return (
    <div className="page">
      <nav className="crumbs" aria-label="Breadcrumb"><Link to="/app/crm/leads">Leads</Link> / {l.company_name}</nav>
      <div className="page-head">
        <div>
          <h1>{l.company_name} <span className={`pill ${statusPill[l.status]}`}>{statusLabel[l.status]}</span></h1>
          <p>{l.customer_type === "individual" ? `Individual · ${l.property_label ?? "Residence"}` : l.industry} · {l.city}, {l.state} · {source} · received {date(l.created_at)}</p>
        </div>
        <div className="head-actions">
          {l.opportunity_id && <Link className="btn btn-primary" to={`/app/crm/opportunities/${l.opportunity_id}`}>Open opportunity</Link>}
          {canEdit && open && <button className="btn btn-ghost" onClick={() => setDialog("contact")}>{l.status === "new" ? "Mark contacted" : "Log contact"}</button>}
          {canEdit && open && !editing && <button className="btn btn-ghost" onClick={() => { setNotice(null); setTried(false); setEditing(leadToForm(l)); }}>Edit details</button>}
          {canEdit && open && <button className="btn btn-primary" onClick={() => setDialog("qualify")}>Qualify</button>}
          {canEdit && open && <button className="btn btn-quiet" onClick={() => setDialog("disqualify")}>Disqualify</button>}
        </div>
      </div>

      {notice && <div className="notice" role="status"><CheckIcon />{notice}<button className="link-btn" onClick={() => setNotice(null)}>Dismiss</button></div>}
      {open && (l.last_contacted_at || l.next_follow_up_on) && (
        <p className={`contact-line${l.next_follow_up_on && followUp(l.next_follow_up_on).overdue ? " overdue" : ""}`}>
          {l.last_contacted_at && <>Last contact {ago(l.last_contacted_at)}</>}
          {l.last_contacted_at && l.next_follow_up_on && " · "}
          {l.next_follow_up_on && followUp(l.next_follow_up_on).text}
        </p>
      )}
      {l.status === "disqualified" && <div className="form-error" style={{ marginBottom: 16 }}>Disqualified: {l.disqualify_reason}</div>}

      <div className="record">
        <div className="record-main">
          {editing ? (
            <form className="capture-main" onSubmit={submit} noValidate>
              <p className="form-legend"><span className="req">*</span> Required</p>
              <LeadFields f={editing} setF={(u) => setEditing((p) => (p ? u(p) : p))} meta={meta.data}
                          errors={tried ? validateLead(editing) : {}} />
              {error && <div className="form-error" role="alert">{error}</div>}
              <div className="form-actions">
                <button className="btn btn-primary" type="submit" disabled={save.isPending}>{save.isPending ? "Saving…" : "Save changes"}</button>
                <button className="btn btn-ghost" type="button" onClick={() => { setEditing(null); setError(null); }}>Cancel</button>
              </div>
            </form>
          ) : (
            <section className="panel" aria-labelledby="lead-details">
              <div className="panel-head"><h2 id="lead-details">Details</h2></div>
              <div className="panel-body">
                <dl className="facts facts-3">
                  {l.customer_type === "business" && <Fact k="Contact" v={`${l.contact_name}${l.designation ? `, ${l.designation}` : ""}`} />}
                  {l.customer_type === "individual" && <Fact k="Property" v={l.property_label} />}
                  <Fact k="Enquiry for" v={l.kind_label} />
                  <Fact k="Phone" v={l.phone} />
                  <Fact k="Email" v={l.email} />
                  <Fact k="GSTIN" v={l.gstin} />
                  <Fact k="Owner" v={l.owner} />
                  <Fact k="Created by" v={l.created_by} />
                  {l.kind === "water" && <Fact k="Capacity" v={leadSize(l)} />}
                  {l.kind === "panels" && <Fact k="Panels" v={leadSize(l)} />}
                  <Fact k="Connection" v={l.tariff_category} />
                  <Fact k="Monthly bill" v={l.monthly_bill_inr && inr(l.monthly_bill_inr)} />
                  <Fact k="Sanctioned load" v={l.sanctioned_load_kva && `${Number(l.sanctioned_load_kva).toLocaleString("en-IN")} kVA`} />
                  <Fact k="Roof area" v={l.roof_area_sqm && `${Number(l.roof_area_sqm).toLocaleString("en-IN")} m²`} />
                  <Fact k="Estimated size" v={l.estimated_kwp && kwp(l.estimated_kwp)} />
                </dl>
                {l.notes && <p className="record-notes">{l.notes}</p>}
              </div>
            </section>
          )}
          <RecordFiles entity="lead" id={l.id} canEdit={canEdit} />
        </div>
        <aside className="record-side">
          <RecordActivity entity="lead" id={l.id} />
        </aside>
      </div>

      {dialog === "qualify" && (
        <QualifyDialog lead={l} onClose={() => setDialog(null)} onDone={() => {
          setDialog(null);
          qc.invalidateQueries({ queryKey: ["lead", id] }).then(() => {
            const fresh = qc.getQueryData<Lead>(["lead", id]);
            if (fresh?.opportunity_id) navigate(`/app/crm/opportunities/${fresh.opportunity_id}`);
          });
        }} />
      )}
      {dialog === "contact" && (
        <ContactDialog lead={l} onClose={() => setDialog(null)} onDone={(msg) => { setDialog(null); setNotice(msg); }} />
      )}
      {dialog === "disqualify" && (
        <DisqualifyDialog lead={l} onClose={() => setDialog(null)} onDone={(msg) => {
          setDialog(null);
          setNotice(msg);
          qc.invalidateQueries({ queryKey: ["lead", id] });
        }} />
      )}
    </div>
  );
}

export function Fact({ k, v }: { k: string; v: string | null | undefined | false }) {
  return (
    <div>
      <dt>{k}</dt>
      <dd>{v || <span className="muted">Not recorded</span>}</dd>
    </div>
  );
}
