import { useEffect } from "react";
import { Navigate, useParams } from "react-router-dom";
import { DocFooter, DocHeader, DocumentPage, useLetterhead } from "../../components/Letterhead";
import { useQuery } from "@tanstack/react-query";
import { api, session } from "../../lib/api";
import { Quote } from "../../lib/commercial";
import { date, inr, kwp } from "../../lib/format";

/** The customer's proposal: printed or saved as PDF from the browser. Shows prices only, never costs or margins. */
export default function Proposal() {
  const { id = "" } = useParams();
  const signedIn = !!session.user();
  const q = useQuery({ queryKey: ["com", "quote", id], queryFn: () => api<Quote>(`/api/commercial/quotes/${id}`), enabled: signedIn });
  const brand = useLetterhead();
  useEffect(() => {
    if (q.data) document.title = `${q.data.number}-R${q.data.revision} ${q.data.customer} proposal`;
  }, [q.data]);
  if (!signedIn) return <Navigate to="/login" replace />;
  if (q.isLoading || brand.isLoading) return <p className="proposal-loading">Preparing the proposal…</p>;
  if (!brand.data) return <p className="proposal-loading">The company letterhead could not be loaded. Reload the page.</p>;
  if (q.error || !q.data) return <p className="proposal-loading">{(q.error as Error)?.message ?? "Quotation not found."}</p>;
  const x = q.data;
  const solar = (x.design.kind ?? "solar") === "solar";
  const water = x.design.kind === "water";
  const t = x.totals;
  const draft = x.status !== "approved";
  const issued = x.approved_at ?? x.updated_at;
  // Place of supply from the first two digits of each GSTIN: same state = CGST + SGST, otherwise IGST.
  // Place of supply follows the site (ship to); the server works out CGST + SGST or IGST.
  const split = x.supply_type;
  const halfRate = Number(t.gst_rate) / 2;
  const ship = x.ship_to.same_as_bill_to ? x.bill_to : x.ship_to;

  return (
    <DocumentPage brand={brand.data} back={`/app/commercial/quotes/${x.id}`} backLabel="Back to the quotation"
                  hint={draft ? "Preview only: this revision is not approved, so it must not be sent."
                    : "This is what the customer sees. To send it, choose Print, then Save as PDF as the printer."}
                  canPrint={!draft} printBlockedReason="Approve the quotation first">
        {draft && <div className="proposal-draft" aria-hidden="true">Draft</div>}
        <DocHeader brand={brand.data} refs={[["Quotation", `${x.number} rev. ${x.revision}`], ["Date", date(issued)], ["Valid until", date(x.valid_until)]]} />

        <section className="pp-parties">
          <div>
            <div className="pp-small">Bill to</div>
            <div className="pp-customer">{x.bill_to.name}</div>
            <div className="pp-small">{x.bill_to.address.split("\n").join(", ")}{x.bill_to.gstin && <span className="pp-line-text">GSTIN {x.bill_to.gstin}</span>}</div>
          </div>
          <div>
            <div className="pp-small">Ship to (site)</div>
            {x.ship_to.same_as_bill_to ? <div className="pp-small">Same as bill to</div> : (
              <>
                <div className="pp-customer pp-customer-s">{ship.name}</div>
                <div className="pp-small">{ship.address.split("\n").join(", ")}{ship.gstin && <span className="pp-line-text">GSTIN {ship.gstin}</span>}</div>
              </>
            )}
            <div className="pp-small pp-line-text">Place of supply: {x.place_of_supply}{x.place_code && ` (${x.place_code})`}</div>
          </div>
        </section>
        <section className="pp-title">
          <h1>{solar ? `Proposal for a ${kwp(x.design.dc_kwp)} solar plant`
            : water ? `Proposal for a ${Number(x.design.capacity ?? 0).toLocaleString("en-IN")} KLD ${(x.design.process_label ?? "water treatment plant").replace(/\s*\(.*\)$/, "")}`
            : `Proposal for ${Number(x.design.capacity ?? 0).toLocaleString("en-IN")} ${x.design.template ?? "control panels"}`}</h1>
          {x.ship_to.same_as_bill_to && <div className="pp-sub">{x.opportunity}</div>}
        </section>

        {solar && x.savings && <section className="pp-figures" aria-label="The plant at a glance">
          <div><span>{kwp(x.design.dc_kwp)}</span>Solar capacity (DC)</div>
          <div><span>{Number(x.design.ac_kw).toLocaleString("en-IN")} kW</span>Inverter capacity (AC)</div>
          <div><span>{(Number(x.design.annual_kwh) / 100000).toLocaleString("en-IN", { maximumFractionDigits: 2 })} lakh kWh</span>Expected energy a year</div>
          <div><span>{inr(x.savings.first_year)}</span>Saving in the first year at ₹{x.tariff_per_kwh}/kWh</div>
          <div><span>{x.savings.payback_years} years</span>Simple payback</div>
        </section>}
        {water && <section className="pp-figures" aria-label="The plant at a glance">
          <div><span>{Number(x.design.capacity ?? 0).toLocaleString("en-IN")} KLD</span>Treatment capacity</div>
          {x.design.flow_m3h && <div><span>{x.design.flow_m3h} m³/h</span>Design flow</div>}
          {x.design.process_label && <div><span>{x.design.process_label}</span>Process</div>}
          {x.design.standard && <div><span>{x.design.standard}</span>Treated water meets</div>}
        </section>}

        <section>
          <h2>Price</h2>
          <table className="pp-table">
            <thead><tr><th>Scope</th><th className="r">Amount (₹)</th></tr></thead>
            <tbody>
              {x.proposal_groups.map((g) => <tr key={g.label}><td>{g.label}</td><td className="r">{inr(g.amount)}</td></tr>)}
              {x.freight.mode === "included" && <tr><td>Delivery and freight to site</td><td className="r pp-muted">Included</td></tr>}
              {x.freight.mode === "actuals" && <tr><td>Delivery and freight to site</td><td className="r pp-muted">At actuals, invoiced on delivery</td></tr>}
            </tbody>
            <tfoot>
              <tr><td>Total before GST</td><td className="r">{inr(t.price)}</td></tr>
              {split === "intra" ? (
                <>
                  <tr><td>CGST at {halfRate}%</td><td className="r">{inr(x.gst_split.cgst ?? "0")}</td></tr>
                  <tr><td>SGST at {halfRate}%</td><td className="r">{inr(x.gst_split.sgst ?? "0")}</td></tr>
                </>
              ) : <tr><td>IGST at {t.gst_rate}%</td><td className="r">{inr(t.gst)}</td></tr>}
              <tr className="pp-grand"><td>Total payable</td><td className="r">{inr(t.total)}</td></tr>
            </tfoot>
          </table>
        </section>

        <section>
          <h2>Payment schedule</h2>
          <table className="pp-table">
            <thead><tr><th>Milestone</th><th className="r">Share</th><th className="r">Amount with GST (₹)</th></tr></thead>
            <tbody>
              {x.payment_terms.map((m) => (
                <tr key={m.label}><td>{m.label}</td><td className="r">{m.percent}%</td><td className="r">{inr(String((Number(t.total) * Number(m.percent)) / 100))}</td></tr>
              ))}
            </tbody>
          </table>
        </section>

        {x.customer_note && <section><h2>Terms</h2><p className="pp-terms">{x.customer_note}</p></section>}
        <p className="pp-small">
          {split === "inter" && "Inter-state supply: IGST applies. "}
          {split === "intra" && "Supply within the state: CGST and SGST apply. "}
          {x.freight.mode === "actuals" && "Delivery and freight are not in the total above; they are billed at actual cost with the delivery milestone. "}
          {solar ? <>Energy and savings are estimates for the site as surveyed, using an expected yield of {Number(x.design.yield_kwh_per_kwp).toLocaleString("en-IN")} kWh per kWp a year.
          Actual generation depends on weather and site conditions.</>
            : water ? <>Treated water quality assumes the inlet quality in the customer's analysis; a change in the inlet changes the outlet. Civil work and consents are as listed in the scope.</> : null}
        </p>

        <DocFooter brand={brand.data} counterparty={x.customer} />
    </DocumentPage>
  );
}
