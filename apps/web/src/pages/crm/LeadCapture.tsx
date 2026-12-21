import { FormEvent, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { SeverityIcon } from "../../components/Brand";
import { ApiError, api, session } from "../../lib/api";
import { Duplicate, Estimate, Lead, limitLabel, useDebounced, useMeta } from "../../lib/crm";
import { inrCompact, kwp } from "../../lib/format";
import { EMPTY_LEAD, LeadErrors, LeadFields, LeadForm, focusFirstError, leadBody, num, validateLead } from "../../components/LeadFields";


export default function LeadCapture() {
  const meta = useMeta();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const me = session.user();
  const [f, setF] = useState<LeadForm>({ ...EMPTY_LEAD, owner: me && !me.is_admin && me.access?.acquisition === "edit" ? me.name : "" });
  const [error, setError] = useState<string | null>(null);
  const [tried, setTried] = useState(false); // show field errors only after the first save attempt
  const errors: LeadErrors = tried ? validateLead(f) : {};

  // Live size estimate from the energy profile.
  const energy = useDebounced({ b: num(f.monthly_bill_inr), l: num(f.sanctioned_load_kva), r: num(f.roof_area_sqm), t: f.tariff_category });
  const estimate = useQuery({
    queryKey: ["estimate", energy],
    queryFn: () => api<Estimate>("/api/crm/estimate", {
      method: "POST",
      body: JSON.stringify({ monthly_bill_inr: energy.b, sanctioned_load_kva: energy.l, roof_area_sqm: energy.r, tariff_category: energy.t || null }),
    }),
    enabled: f.kind === "solar" && Boolean(energy.b || energy.l || energy.r),
  });

  // Live duplicate check on identity fields.
  const identity = useDebounced({ gstin: f.gstin.trim(), phone: f.phone.trim(), email: f.email.trim(), company: f.company_name.trim(),
                                  customer_type: f.customer_type }, 500);
  const dupParams = useMemo(() => {
    const { customer_type, ...keys } = identity;
    const filled = Object.entries(keys).filter(([, v]) => v.length >= 3);
    return filled.length ? new URLSearchParams([...filled, ["customer_type", customer_type]]).toString() : "";
  }, [identity]);
  const dups = useQuery({
    queryKey: ["dups", dupParams],
    queryFn: () => api<Duplicate[]>(`/api/crm/duplicates?${dupParams}`),
    enabled: dupParams.length > 0,
  });

  const save = useMutation({
    mutationFn: () => api<Lead>("/api/crm/leads", {
      method: "POST",
      body: JSON.stringify(leadBody(f)),
    }),
    onSuccess: (lead) => {
      qc.invalidateQueries({ queryKey: ["leads"] });
      navigate("/app/crm/leads", { state: { saved: lead.company_name } });
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The lead could not be saved. Try again."),
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setTried(true);
    const found = validateLead(f);
    const n = Object.keys(found).length;
    if (n) {
      setError(`The lead was not saved. Complete the ${n === 1 ? "highlighted field" : `${n} highlighted fields`} first.`);
      focusFirstError(found);
      return;
    }
    save.mutate();
  }

  const est = estimate.data;
  const canEstimate = Boolean(energy.b || energy.l || energy.r);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Capture lead</h1>
          <p>Record an enquiry from any source. The size estimate and duplicate check update as you type.</p>
        </div>
        <Link to="/app/crm/leads" className="btn btn-ghost">Cancel</Link>
      </div>

      <form className="capture" onSubmit={submit} noValidate>
        <div className="capture-main">
          <p className="form-legend"><span className="req">*</span> Required</p>
          <LeadFields f={f} setF={setF} meta={meta.data} errors={errors} autoFocus />

          {error && <div className="form-error" role="alert">{error}</div>}
          <div className="form-actions">
            <button className="btn btn-primary" type="submit" disabled={save.isPending}>{save.isPending ? "Saving…" : "Save lead"}</button>
            <Link to="/app/crm/leads" className="btn btn-ghost">Cancel</Link>
          </div>
        </div>

        <aside className="capture-side">
          {f.kind !== "solar" ? (
            <section className="panel side-card">
              <h2>{f.kind === "water" ? "Water treatment enquiry" : "Control panel enquiry"}</h2>
              <p className="muted">{f.kind === "water"
                ? "Note what is to be treated (sewage, effluent from which process, or raw water for RO) and any Pollution Control Board deadline. The design is sized from the customer's water analysis after qualifying."
                : "Note the panel type, ratings and quantity. The design starts from a panel template after qualifying."}</p>
            </section>
          ) : (
          <section className="panel side-card" aria-live="polite">
            <h2>Indicative system size</h2>
            {!canEstimate && <p className="muted">Enter the monthly bill, sanctioned load or roof area to see an estimate.</p>}
            {canEstimate && est?.kwp && (
              <>
                <div className="big-figure">{kwp(est.kwp)}</div>
                <p className="muted">
                  Limited by {limitLabel[est.limited_by ?? "consumption"]}. Indicative value {inrCompact(est.indicative_value_inr ?? 0)}.
                </p>
                <table className="limits">
                  <tbody>
                    <Limit label="By electricity use" value={est.by_consumption} active={est.limited_by === "consumption"} />
                    <Limit label="By sanctioned load" value={est.by_sanctioned_load} active={est.limited_by === "sanctioned_load"} />
                    <Limit label="By roof area" value={est.by_roof_area} active={est.limited_by === "roof_area"} />
                  </tbody>
                </table>
                <p className="fine">
                  Assumes ₹{est.assumptions.tariff_inr_per_kwh}/kWh, {est.assumptions.specific_yield_kwh_per_kwp} kWh per kWp a year,
                  {" "}{Number(est.assumptions.self_consumption_target_pct).toFixed(0)}% of use covered and {est.assumptions.roof_sqm_per_kwp} m² per kWp.
                  The site survey replaces this with an engineered size.
                </p>
              </>
            )}
          </section>
          )}

          <section className="panel side-card" aria-live="polite">
            <h2>Possible duplicates</h2>
            {!dups.data?.length && <p className="muted">{dupParams ? "No matching customers or open leads." : "Checks GSTIN, phone, email and company name."}</p>}
            {dups.data && dups.data.length > 0 && (
              <ul className="dup-list">
                {dups.data.map((d) => (
                  <li key={d.kind + d.id}>
                    <span className="pill pill-warning"><SeverityIcon severity="warning" />{d.kind === "customer" ? "Existing customer" : "Open lead"}</span>
                    <strong>{d.name}</strong>
                    <span className="muted">{d.city}{d.owner ? ` · owned by ${d.owner}` : ""} · {d.reasons.join(", ")}</span>
                  </li>
                ))}
              </ul>
            )}
            {dups.data && dups.data.length > 0 && (
              <p className="fine">You can still save. When you qualify the lead, link it to the existing customer instead of creating a new one.</p>
            )}
          </section>
        </aside>
      </form>
    </div>
  );
}

function Limit({ label, value, active }: { label: string; value: string | null; active: boolean }) {
  return (
    <tr className={active ? "on" : ""}>
      <td>{label}</td>
      <td className="r">{value ? kwp(value) : "–"}</td>
    </tr>
  );
}
