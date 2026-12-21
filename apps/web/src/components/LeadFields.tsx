import { ReactNode } from "react";
import type { CrmMeta, Lead } from "../lib/crm";

/** Lead form values, as strings while being edited. */
export type LeadForm = {
  kind: "solar" | "water" | "panels"; capacity_kld: string; panel_count: string;
  customer_type: "business" | "individual";
  company_name: string; property_type: string; contact_name: string; designation: string; phone: string; email: string;
  gstin: string; city: string; state: string; industry: string; source: string; tariff_category: string;
  monthly_bill_inr: string; sanctioned_load_kva: string; roof_area_sqm: string; owner: string; notes: string;
};

export type LeadErrors = Partial<Record<keyof LeadForm, string>>;

export const EMPTY_LEAD: LeadForm = {
  kind: "solar", capacity_kld: "", panel_count: "",
  customer_type: "business", company_name: "", property_type: "", contact_name: "", designation: "", phone: "", email: "",
  gstin: "", city: "", state: "Maharashtra", industry: "", source: "website", tariff_category: "HT", monthly_bill_inr: "",
  sanctioned_load_kva: "", roof_area_sqm: "", owner: "", notes: "",
};

export const num = (v: string) => (v.trim() === "" ? null : v.replace(/,/g, ""));

const GSTIN = /^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$/;
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

/**
 * Check the form before saving. Returns a message per field that must be fixed;
 * the server checks the same rules again.
 */
export function validateLead(f: LeadForm): LeadErrors {
  const e: LeadErrors = {};
  const individual = f.customer_type === "individual";
  if (f.company_name.trim().length < 2) e.company_name = individual ? "Enter the customer's full name." : "Enter the company name.";
  if (individual && !f.property_type) e.property_type = "Choose the property type.";
  if (!individual && !f.industry) e.industry = "Choose an industry.";
  if (!individual && f.contact_name.trim().length < 2) e.contact_name = "Enter the contact person.";
  if (f.city.trim().length < 2) e.city = "Enter the city.";
  if (!f.state) e.state = "Choose the state.";
  if (!f.owner) e.owner = "Choose who owns this lead.";
  if (!f.source) e.source = "Choose where the lead came from.";
  const phone = f.phone.replace(/\D/g, "");
  if (!f.phone.trim() && !f.email.trim()) {
    e.phone = "Enter a phone number or an email address.";
    e.email = "Enter an email address or a phone number.";
  }
  if (f.phone.trim() && phone.length < 10) e.phone = "Enter a 10-digit mobile or landline number.";
  if (f.email.trim() && !EMAIL.test(f.email.trim())) e.email = "Enter an email address like name@example.com.";
  if (f.gstin.trim() && !GSTIN.test(f.gstin.trim().toUpperCase())) e.gstin = "A GSTIN has 15 characters, for example 27AAACS4821K1Z2.";
  const sized = f.kind === "solar" ? (["monthly_bill_inr", "sanctioned_load_kva", "roof_area_sqm"] as const) : f.kind === "water" ? (["capacity_kld"] as const) : [];
  for (const k of sized) {
    const v = num(f[k]);
    if (v !== null && (Number.isNaN(Number(v)) || Number(v) < 0)) e[k] = "Enter a number, or leave it blank.";
  }
  const pc = num(f.panel_count);
  if (f.kind === "panels" && pc !== null && !/^[1-9]\d*$/.test(pc)) e.panel_count = "Enter a whole number of panels, or leave it blank.";
  return e;
}

/** Move keyboard focus to the first field that needs fixing. */
export function focusFirstError(errors: LeadErrors) {
  const order: (keyof LeadForm)[] = ["capacity_kld", "panel_count", "company_name", "property_type", "industry", "gstin", "city", "state", "contact_name", "phone",
    "email", "monthly_bill_inr", "sanctioned_load_kva", "roof_area_sqm", "source", "owner"];
  const first = order.find((k) => errors[k]);
  if (first) document.getElementById(`lf-${first}`)?.focus();
}

export function leadToForm(l: Lead): LeadForm {
  const n = (v: string | null) => (v === null ? "" : String(Number(v)));
  return {
    kind: l.kind ?? "solar", capacity_kld: n(l.capacity_kld), panel_count: l.panel_count ? String(l.panel_count) : "",
    customer_type: l.customer_type, company_name: l.company_name, property_type: l.property_type ?? "",
    contact_name: l.customer_type === "individual" ? "" : l.contact_name, designation: l.designation ?? "", phone: l.phone ?? "",
    email: l.email ?? "", gstin: l.gstin ?? "", city: l.city, state: l.state, industry: l.customer_type === "individual" ? "" : l.industry,
    source: l.source, tariff_category: l.tariff_category ?? "", monthly_bill_inr: n(l.monthly_bill_inr),
    sanctioned_load_kva: n(l.sanctioned_load_kva), roof_area_sqm: n(l.roof_area_sqm), owner: l.owner, notes: l.notes,
  };
}

/** The request body for creating or updating a lead. */
export function leadBody(f: LeadForm) {
  const individual = f.customer_type === "individual";
  return {
    ...f,
    property_type: individual ? f.property_type || null : null,
    industry: individual ? null : f.industry || null,
    contact_name: individual ? null : f.contact_name,
    designation: individual ? null : f.designation || null,
    phone: f.phone || null, email: f.email || null, gstin: f.gstin.trim().toUpperCase() || null,
    tariff_category: f.tariff_category || null, monthly_bill_inr: num(f.monthly_bill_inr),
    sanctioned_load_kva: num(f.sanctioned_load_kva), roof_area_sqm: num(f.roof_area_sqm),
    capacity_kld: f.kind === "water" ? num(f.capacity_kld) : null,
    panel_count: f.kind === "panels" && num(f.panel_count) ? Number(num(f.panel_count)) : null,
  };
}

/** The lead form, shared by capture and edit. Required fields are marked; `errors` highlights what blocks saving. */
export function LeadFields({ f, setF, meta, errors = {}, autoFocus = false }: {
  f: LeadForm; setF: (u: (p: LeadForm) => LeadForm) => void; meta: CrmMeta | undefined; errors?: LeadErrors; autoFocus?: boolean;
}) {
  const set = (k: keyof LeadForm) => (e: { target: { value: string } }) => setF((p) => ({ ...p, [k]: e.target.value }));
  const individual = f.customer_type === "individual";
  const m = meta;
  const input = (k: keyof LeadForm) => ({
    id: `lf-${k}`, value: f[k], onChange: set(k),
    "aria-invalid": errors[k] ? true : undefined, "aria-describedby": errors[k] ? `lf-${k}-err` : undefined,
  });

  function setType(t: LeadForm["customer_type"]) {
    // Homes are almost always on LT connections; businesses default to HT.
    setF((p) => ({ ...p, customer_type: t, tariff_category: t === "individual" && p.tariff_category === "HT" ? "LT"
      : t === "business" && p.tariff_category === "LT" && !p.sanctioned_load_kva ? "HT" : p.tariff_category }));
  }

  return (
    <>
      <fieldset className="panel form-section">
        <legend>Enquiry</legend>
        <div className="form-grid">
          <Field label="Enquiry for" group wide>
            <div className="segmented" role="radiogroup" aria-label="Enquiry for">
              {([["solar", "Solar"], ["water", "Water treatment"], ["panels", "Control panels"]] as const).map(([k, label]) => (
                <label key={k} className={f.kind === k ? "on" : ""}>
                  <input type="radio" name="kind" value={k} checked={f.kind === k} onChange={() => setF((p) => ({ ...p, kind: k }))} />
                  {label}
                </label>
              ))}
            </div>
          </Field>
          {f.kind === "water" && (
            <Field label="Capacity (KLD)" error={errors.capacity_kld} k="capacity_kld" hint="Kilolitres a day to treat, if the customer knows it.">
              <input {...input("capacity_kld")} inputMode="decimal" placeholder="60" />
            </Field>
          )}
          {f.kind === "panels" && (
            <Field label="Number of panels" error={errors.panel_count} k="panel_count" hint="If the customer has said; describe the panels in the notes.">
              <input {...input("panel_count")} inputMode="numeric" placeholder="12" />
            </Field>
          )}
        </div>
      </fieldset>

      <fieldset className="panel form-section">
        <legend>Customer</legend>
        <div className="form-grid">
          <Field label="Customer type" group wide>
            <div className="segmented" role="radiogroup" aria-label="Customer type">
              {([["business", "Business or institution"], ["individual", "Individual (home, villa, apartment)"]] as const).map(([k, label]) => (
                <label key={k} className={f.customer_type === k ? "on" : ""}>
                  <input type="radio" name="customer_type" value={k} checked={f.customer_type === k} onChange={() => setType(k)} />
                  {label}
                </label>
              ))}
            </div>
          </Field>
          <Field label={individual ? "Full name" : "Company name"} required wide error={errors.company_name} k="company_name">
            <input {...input("company_name")} autoFocus={autoFocus} autoComplete={individual ? "name" : "organization"} />
          </Field>
          {individual ? (
            <Field label="Property type" required error={errors.property_type} k="property_type">
              <select {...input("property_type")}>
                <option value="">Choose…</option>
                {m?.property_types.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}
              </select>
            </Field>
          ) : (
            <Field label="Industry" required error={errors.industry} k="industry">
              <select {...input("industry")}>
                <option value="">Choose…</option>
                {m?.industries.map((i) => <option key={i}>{i}</option>)}
              </select>
            </Field>
          )}
          <Field label="GSTIN" error={errors.gstin} k="gstin"
                 hint={individual ? "Optional. Only if the person is GST registered." : "Optional. Used to find existing customers."}>
            <input {...input("gstin")} maxLength={15} placeholder="27AAACS4821K1Z2" style={{ textTransform: "uppercase" }} />
          </Field>
          <Field label="City" required error={errors.city} k="city"><input {...input("city")} autoComplete="address-level2" /></Field>
          <Field label="State" required error={errors.state} k="state">
            <select {...input("state")}>{m?.states.map((s) => <option key={s}>{s}</option>)}</select>
          </Field>
        </div>
      </fieldset>

      <fieldset className="panel form-section">
        <legend>Contact</legend>
        <div className="form-grid">
          {!individual && (
            <>
              <Field label="Contact person" required error={errors.contact_name} k="contact_name"><input {...input("contact_name")} /></Field>
              <Field label="Designation" k="designation"><input {...input("designation")} placeholder="Plant head" /></Field>
            </>
          )}
          <Field label="Phone" required="either" error={errors.phone} k="phone">
            <input {...input("phone")} type="tel" placeholder="98200 41122" autoComplete="tel" />
          </Field>
          <Field label="Email" required="either" error={errors.email} k="email">
            <input {...input("email")} type="email" placeholder={individual ? "name@example.com" : "name@company.com"} autoComplete="email" />
          </Field>
        </div>
        <p className="form-note">Phone or email: at least one is required.</p>
      </fieldset>

      {f.kind === "solar" && <fieldset className="panel form-section">
        <legend>Energy profile</legend>
        <div className="form-grid">
          <Field label="Connection" group>
            <div className="segmented" role="radiogroup" aria-label="Connection">
              {["HT", "LT"].map((t) => (
                <label key={t} className={f.tariff_category === t ? "on" : ""}>
                  <input type="radio" name="tariff" value={t} checked={f.tariff_category === t} onChange={set("tariff_category")} />
                  {t === "HT" ? "HT (high tension)" : "LT (low tension)"}
                </label>
              ))}
            </div>
          </Field>
          <Field label="Average monthly bill (₹)" error={errors.monthly_bill_inr} k="monthly_bill_inr">
            <input {...input("monthly_bill_inr")} inputMode="numeric" placeholder={individual ? "4,500" : "11,50,000"} />
          </Field>
          <Field label={individual ? "Sanctioned load (kW)" : "Sanctioned load (kVA)"} error={errors.sanctioned_load_kva} k="sanctioned_load_kva">
            <input {...input("sanctioned_load_kva")} inputMode="numeric" placeholder={individual ? "5" : "450"} />
          </Field>
          <Field label="Usable roof area (m²)" hint="Shadow-free area the customer can offer." error={errors.roof_area_sqm} k="roof_area_sqm">
            <input {...input("roof_area_sqm")} inputMode="numeric" placeholder={individual ? "60" : "3,800"} />
          </Field>
        </div>
      </fieldset>}

      <fieldset className="panel form-section">
        <legend>Source and ownership</legend>
        <div className="form-grid">
          <Field label="Lead source" required error={errors.source} k="source">
            <select {...input("source")}>{m?.sources.filter((s) => s.active || s.key === f.source).map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}</select>
          </Field>
          <Field label="Owner" required error={errors.owner} k="owner">
            <select {...input("owner")}>
              <option value="">Choose…</option>
              {m?.owners.map((o) => <option key={o}>{o}</option>)}
            </select>
          </Field>
          <Field label="Notes" wide k="notes">
            <textarea {...input("notes")} rows={3} placeholder="What did the customer ask for? When to call back?" />
          </Field>
        </div>
      </fieldset>
    </>
  );
}

export function Field({ label, hint, wide, group, required, error, k, children }: {
  label: string; hint?: string; wide?: boolean; group?: boolean; required?: boolean | "either"; error?: string; k?: string; children: ReactNode;
}) {
  const Tag = group ? "div" : "label"; // a radio group has its own labels, so it cannot sit inside one
  return (
    <Tag className={`field${wide ? " field-wide" : ""}${error ? " has-error" : ""}`}>
      <span className="field-label">
        {label}
        {required === true && <span className="req" aria-label="required"> *</span>}
        {required === "either" && <span className="req-either"> (phone or email)</span>}
      </span>
      {children}
      {error ? <span className="field-error" id={k ? `lf-${k}-err` : undefined} role="alert">{error}</span> : hint && <span className="field-hint">{hint}</span>}
    </Tag>
  );
}
