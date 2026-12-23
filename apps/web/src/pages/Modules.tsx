import { FilterSelect, ListTools, NoMatches, matches, useListQuery } from "../components/ListTools";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { SeverityIcon } from "../components/Brand";
import { api } from "../lib/api";
import { ago, date, inrCompact, pct, stageLabel } from "../lib/format";
import { oppCapacity } from "../lib/crm";
import { ConsentsDue } from "./projects/Consents";
import type { Alert, Project } from "../lib/types";
import { LoadError, Loading } from "./Dashboard";

export function Projects() {
  const { data, isLoading, error } = useQuery({ queryKey: ["projects"], queryFn: () => api<Project[]>("/api/projects") });
  const [search, setSearch] = useListQuery();
  const [stage, setStage] = useState("");
  const [kind, setKind] = useState("");
  const [only, setOnly] = useState("");
  if (isLoading) return <Loading />;
  if (error || !data) return <LoadError message={(error as Error)?.message ?? ""} />;
  const stages = [...new Set(data.map((p) => p.stage))];
  const rows = data.filter((p) => (!stage || p.stage === stage) && (!kind || (p.kind ?? "solar") === kind)
    && (only !== "risk" || p.at_risk) && (only !== "blocked" || (p.plan?.blocked ?? 0) > 0)
    && (only !== "late" || (p.plan?.late ?? 0) > 0) && (only !== "noplan" || !p.plan)
    && matches(search, p.code, p.name, p.customer, p.city));
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Project execution</h1>
          <p>Estimate at completion is cost incurred, plus open commitments, plus the estimate for work not yet committed.</p>
        </div>
      </div>
      <ListTools q={search} setQ={setSearch} placeholder="Search project code, name, customer or city"
                 shown={rows.length} total={data.length} noun="projects" filtered={!!(stage || kind || only)}
                 onClear={() => { setStage(""); setKind(""); setOnly(""); }}>
        <FilterSelect label="Stages" value={stage} onChange={setStage} options={stages.map((x) => [x, stageLabel[x] ?? x])} />
        <FilterSelect label="Kinds" all="Solar and water" value={kind} onChange={setKind} options={[["solar", "Solar"], ["water", "Water treatment"], ["panels", "Control panels"]]} />
        <FilterSelect label="Projects" all="All projects" value={only} onChange={setOnly}
                      options={[["risk", "Margin at risk"], ["blocked", "Plan has blocked tasks"], ["late", "Plan has late tasks"], ["noplan", "No plan yet"]]} />
      </ListTools>
      <section className="panel">
        <div className="table-wrap">
          {rows.length === 0 ? <NoMatches onClear={() => { setSearch(""); setStage(""); setKind(""); setOnly(""); }} /> :
          <table className="data">
            <thead>
              <tr>
                <th>Project</th><th>Stage</th><th className="r">Contract</th><th className="r">Estimate at completion</th>
                <th className="r">Budget margin</th><th className="r">Forecast margin</th><th className="r">Receivable</th><th>Plan</th><th>Target commissioning</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((p) => (
                <tr key={p.code}>
                  <td><Link to={`/app/projects/${p.code}`}><strong>{p.code}</strong> {p.name}</Link><span className="sub">{p.customer} · {p.city} · {oppCapacity(p)}</span></td>
                  <td><span className="pill">{stageLabel[p.stage]}</span></td>
                  <td className="r">{inrCompact(p.contract_value)}</td>
                  <td className="r">{p.eac === null ? <span className="muted" title="Your role does not see project costs">Not shown</span> : (
                    <>{inrCompact(p.eac)}<span className="sub">{inrCompact(p.actual_cost ?? 0)} spent, {inrCompact(p.committed_cost ?? 0)} committed</span></>)}</td>
                  <td className="r">{p.budget_margin_pct === null ? <span className="muted">Not shown</span> : pct(p.budget_margin_pct)}</td>
                  <td className="r">
                    {p.forecast_margin_pct === null ? <span className="muted">Not shown</span> : p.at_risk ? (
                      <span className="pill pill-critical"><SeverityIcon severity="critical" />{pct(p.forecast_margin_pct)} at risk</span>
                    ) : pct(p.forecast_margin_pct)}
                  </td>
                  <td className="r">{inrCompact(p.receivable)}</td>
                  <td className="nowrap">
                    {!p.plan ? <Link className="muted" to={`/app/projects/${p.code}`}>No plan yet</Link>
                      : p.plan.status === "draft" ? <span className="pill pill-warning">Draft, awaiting approval</span>
                      : <>{p.plan.pct}% done{p.plan.blocked > 0 && <span className="sub bad-text">{p.plan.blocked} blocked</span>}
                          {p.plan.late > 0 && <span className="sub warn-text">{p.plan.late} late</span>}</>}
                  </td>
                  <td className="nowrap">{date(p.target_commissioning)}</td>
                </tr>
              ))}
            </tbody>
          </table>}
        </div>
      </section>
      <ConsentsDue />
    </div>
  );
}

export function Energy() {
  const { data, isLoading, error } = useQuery({ queryKey: ["alerts"], queryFn: () => api<Alert[]>("/api/energy/alerts") });
  if (isLoading) return <Loading />;
  if (error || !data) return <LoadError message={(error as Error)?.message ?? ""} />;
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Energy intelligence</h1>
          <p>Preview with sample alerts. Live inverter connections arrive in release 2.</p>
        </div>
      </div>
      <section className="panel">
        <div className="table-wrap">
          <table className="data">
            <thead><tr><th>Severity</th><th>Alert</th><th>Plant and device</th><th className="r">Energy lost today</th><th>Raised</th></tr></thead>
            <tbody>
              {data.map((a) => (
                <tr key={a.raised_at + a.device}>
                  <td><span className={`pill pill-${a.severity}`}><SeverityIcon severity={a.severity} />{a.severity[0].toUpperCase() + a.severity.slice(1)}</span></td>
                  <td>{a.message}</td>
                  <td>{a.plant}<span className="sub">{a.device}</span></td>
                  <td className="r">{Number(a.lost_kwh).toLocaleString("en-IN")} kWh</td>
                  <td>{ago(a.raised_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

const PLANNED: Record<string, { title: string; release: string; items: string[] }> = {
  engineering: {
    title: "Survey & engineering",
    release: "First release (month 9)",
    items: ["GPS site survey with geo-tagged photos", "Roof geometry on a satellite map", "System sizing and string checks",
            "Energy estimate from irradiance data", "BOM generated from the approved design"],
  },
  commercial: {
    title: "Commercial management",
    release: "First release (month 9)",
    items: ["Cost build-up from the BOM", "Margin approval below threshold", "Customer ROI and payback",
            "Branded proposal with digital acceptance", "Contract, milestones and sales order"],
  },
  supply: {
    title: "Procurement & supply chain",
    release: "First release (month 9)",
    items: ["Requisitions from project BOMs", "Purchase orders with budget checks", "Goods receipt with serial capture",
            "Three-way match of PO, receipt and bill", "Stock valuation reconciled to the ledger"],
  },
  assets: {
    title: "Asset lifecycle management",
    release: "Release 2 (month 14)",
    items: ["Digital asset passport for every plant", "AMC contracts and renewals", "Preventive and reactive work orders",
            "Technician mobile app", "Warranty claims to manufacturers"],
  },
};

export function Planned() {
  const { slug = "" } = useParams();
  const m = PLANNED[slug];
  if (!m) return <LoadError message="This module does not exist." />;
  return (
    <div className="page">
      <div className="page-head"><div><h1>{m.title}</h1><p>Planned for {m.release}.</p></div></div>
      <section className="panel planned">
        <div className="panel-body">
          <p>This module is designed but not built yet. It will cover:</p>
          <ul>{m.items.map((i) => <li key={i}>{i}</li>)}</ul>
        </div>
      </section>
    </div>
  );
}
