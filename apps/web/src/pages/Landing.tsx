import { Link } from "react-router-dom";
import { Wordmark } from "../components/Brand";

// One sample project traced through all eight modules. The amber stop is "now".
const TRACE = [
  { stage: "01 Customer acquisition", fact: "Enquiry logged", note: "Shree Ganesh Textiles, Bhiwandi" },
  { stage: "02 Survey & engineering", fact: "250 kWp designed", note: "1,980 m² usable roof, 3.6 lakh kWh a year" },
  { stage: "03 Commercial", fact: "₹1.13 Cr accepted", note: "18.2% budget margin, approved before sending" },
  { stage: "04 Procurement", fact: "455 panels received", note: "Every serial number on record" },
  { stage: "05 Project execution", fact: "Commissioned", note: "Meter, photos and customer sign-off attached" },
  { stage: "06 Energy intelligence", fact: "1,012 kWh today", note: "Live from both inverters", now: true },
  { stage: "07 Asset lifecycle", fact: "AMC visit due", note: "Warranty tracked for every module" },
  { stage: "08 Business intelligence", fact: "10 journals, balanced", note: "14.6% forecast margin" },
];

const MODULES = [
  ["Customer acquisition", "Leads, sites and opportunities in one customer record."],
  ["Survey & engineering", "GPS surveys, system design and energy estimates."],
  ["Commercial management", "Costing, ROI, proposals and customer approval."],
  ["Procurement & supply chain", "Purchasing, stock, serial numbers and warranty."],
  ["Project execution", "Installation, crews, commissioning and margin to date."],
  ["Energy intelligence", "Generation monitoring and underperformance alerts."],
  ["Asset lifecycle", "AMC contracts, preventive maintenance and field service."],
  ["Business intelligence", "The ledger, profitability and management dashboards."],
];

export default function Landing() {
  return (
    <div className="site">
      <header className="site-nav">
        <Wordmark />
        <nav aria-label="Main">
          <a href="#modules">Platform</a>
          <a href="#finance">Finance</a>
          <Link to="/login" className="btn btn-primary">Sign in</Link>
        </nav>
      </header>

      <main>
        <section className="hero">
          <h1>From the first enquiry to year twenty-five of the plant.</h1>
          <p className="hero-lede">
            EnerVelo runs a solar EPC business on one record: leads, surveys, quotes, purchases, installation,
            the ledger and every inverter you have commissioned.
          </p>
          <div className="hero-actions">
            <Link to="/login" className="btn btn-primary">Sign in to the demo</Link>
            <a href="#modules" className="btn btn-ghost">See the eight modules</a>
          </div>
        </section>

        <section className="trace-wrap" aria-label="One project traced through EnerVelo">
          <div className="trace-caption">
            <span><strong>One project, one record.</strong> A 250 kWp rooftop, followed through every module.</span>
            <span>Sample project</span>
          </div>
          <ol className="trace" role="list">
            {TRACE.map((t) => (
              <li key={t.stage} className={`trace-stop${t.now ? " is-now" : ""}`} style={{ listStyle: "none" }}>
                <span className="trace-dot" aria-hidden="true" />
                <div className="trace-stage">{t.stage}</div>
                <div className="trace-fact">{t.fact}</div>
                <div className="trace-note">{t.note}</div>
              </li>
            ))}
          </ol>
        </section>

        <section className="band" id="modules">
          <div className="band-inner">
            <div>
              <h2>Eight modules, one record</h2>
              <p className="band-intro">
                Each step inherits the customer, the project and the asset from the step before. Nobody types a price
                or a serial number twice.
              </p>
            </div>
            <ol className="module-list">
              {MODULES.map(([name, desc], i) => (
                <li key={name}>
                  <span className="no">{String(i + 1).padStart(2, "0")}</span>
                  <div>
                    <h3>{name}</h3>
                    <p>{desc}</p>
                  </div>
                </li>
              ))}
            </ol>
          </div>
        </section>

        <section className="band" id="finance">
          <div className="band-inner">
            <div>
              <h2>Finance you can close the month on</h2>
              <p className="band-intro">Built finance-first, so project margins and the books always agree.</p>
            </div>
            <div className="proof-list">
              <div>
                <h3>Every rupee posts through rules</h3>
                <p>Receipts, bills, material issues and invoices become balanced journals through approved, versioned rules. Nothing is edited after posting.</p>
              </div>
              <div>
                <h3>Tally stays in the loop</h3>
                <p>EnerVelo is designed to send vouchers to Tally, so your CA keeps filing as today while projects run here.</p>
              </div>
              <div>
                <h3>Each company sealed off</h3>
                <p>Every record carries its company, and the database itself hides other companies' rows from every query.</p>
              </div>
            </div>
          </div>
        </section>

        <section className="site-cta">
          <div className="band-inner">
            <div>
              <h2>See a solar EPC run on EnerVelo</h2>
              <p className="band-intro">The demo company has live projects, a pipeline and a balanced ledger.</p>
            </div>
            <div>
              <Link to="/login" className="btn btn-on-dark">Sign in to the demo</Link>
            </div>
          </div>
        </section>
      </main>

      <footer className="site-footer">
        <span>EnerVelo · Everything Connected. Business Accelerated.</span>
        <span>An Iniksa Technologies product</span>
      </footer>
    </div>
  );
}
