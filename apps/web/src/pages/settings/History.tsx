import { ListTools, matches, useListQuery } from "../../components/ListTools";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { AuditEntry } from "../../lib/settings";
import { LoadError, Loading } from "../Dashboard";
import { SettingsHeader } from "./SettingsTabs";

const AREAS = [
  { key: "all", label: "All" },
  { key: "users", label: "Users and access" },
  { key: "roles", label: "Roles" },
  { key: "company", label: "Company" },
  { key: "sales", label: "Sales setup" },
] as const;

const when = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });

export default function History() {
  const q = useQuery({ queryKey: ["settings", "audit"], queryFn: () => api<AuditEntry[]>("/api/settings/audit") });
  const [area, setArea] = useState<(typeof AREAS)[number]["key"]>("all");
  const [search, setSearch] = useListQuery();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const day = (a: AuditEntry) => a.at.slice(0, 10);
  const found = q.data.filter((a) => (!from || day(a) >= from) && (!to || day(a) <= to) && matches(search, a.actor_name, a.actor, a.subject, a.detail));
  const rows = found.filter((a) => area === "all" || a.area === area);

  return (
    <div className="page">
      <SettingsHeader title="Settings" summary="Every change made in Settings: who made it and when. Entries cannot be edited or deleted." />
      <ListTools q={search} setQ={setSearch} placeholder="Search who, what or the change" shown={found.length} total={q.data.length}
                 noun="changes" filtered={!!(from || to)} onClear={() => { setFrom(""); setTo(""); }}>
        <label className="inline-field">From <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label className="inline-field">To <input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
      </ListTools>
      <div className="chips" role="tablist" aria-label="Area">
        {AREAS.map((a) => (
          <button key={a.key} role="tab" aria-selected={area === a.key} className={`chip${area === a.key ? " on" : ""}`} onClick={() => setArea(a.key)}>
            {a.label} <span className="chip-count">{a.key === "all" ? found.length : found.filter((x) => x.area === a.key).length}</span>
          </button>
        ))}
      </div>
      <section className="panel">
        {rows.length === 0 ? <div className="empty">{found.length < q.data.length ? "No changes match the search or dates." : "No changes recorded yet."}</div> : (
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>When</th><th>Changed by</th><th>What</th><th>Change</th></tr></thead>
              <tbody>
                {rows.map((a) => (
                  <tr key={a.id}>
                    <td className="nowrap">{when.format(new Date(a.at))}</td>
                    <td>{a.actor_name}<span className="sub">{a.actor}</span></td>
                    <td>{a.subject}<span className="sub">{AREAS.find((x) => x.key === a.area)?.label}</span></td>
                    <td className="wrap-text">{a.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
