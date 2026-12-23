import { DragEvent, FormEvent, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Dialog } from "../../components/Dialog";
import { FilterSelect, ListTools, matches, useListQuery } from "../../components/ListTools";
import { ViewSwitch, useView } from "../../components/ViewSwitch";
import { ApiError, api } from "../../lib/api";
import { useCan } from "../../lib/access";
import { KIND_OPTIONS, Opp, oppCapacity, useMeta } from "../../lib/crm";
import { inrCompact } from "../../lib/format";
import { LoadError, Loading } from "../Dashboard";
import { CrmHeader } from "./CrmTabs";

const STALE_DAYS = 21; // an opportunity sitting longer than this in one stage needs attention

type Move = { opp: Opp; to: string };

export default function Pipeline() {
  const meta = useMeta();
  const qc = useQueryClient();
  const opps = useQuery({ queryKey: ["opps"], queryFn: () => api<Opp[]>("/api/crm/opportunities") });
  const [owner, setOwner] = useState("");
  const [tier, setTier] = useState("");
  const [kind, setKind] = useState("");
  const [q, setQ] = useListQuery();
  const [dragging, setDragging] = useState<string | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [pendingClose, setPendingClose] = useState<Move | null>(null);
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const canEdit = useCan("acquisition", "edit");
  const [view, setView] = useView("pipeline", "board");

  const move = useMutation({
    mutationFn: (m: Move & { lost_reason?: string; note?: string }) =>
      api<Opp>(`/api/crm/opportunities/${m.opp.id}/stage`, {
        method: "POST",
        body: JSON.stringify({ to_stage: m.to, lost_reason: m.lost_reason ?? null, note: m.note ?? "" }),
      }),
    onMutate: async (m) => {
      // Move the card at once; roll back if the server refuses.
      await qc.cancelQueries({ queryKey: ["opps"] });
      const before = qc.getQueryData<Opp[]>(["opps"]);
      qc.setQueryData<Opp[]>(["opps"], (list) => list?.map((o) => (o.id === m.opp.id ? { ...o, stage: m.to, days_in_stage: 0 } : o)));
      return { before };
    },
    onError: (e, _m, ctx) => {
      qc.setQueryData(["opps"], ctx?.before);
      setError(e instanceof ApiError ? e.message : "The opportunity could not be moved. Try again.");
    },
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["opps"] });
      qc.invalidateQueries({ queryKey: ["history"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["segments"] });
    },
  });

  function request(opp: Opp, to: string) {
    setError(null);
    if (to === opp.stage) return;
    if (to === "won" || to === "lost") setPendingClose({ opp, to });
    else move.mutate({ opp, to });
  }

  const filtered = useMemo(
    () => (opps.data ?? []).filter((o) => (!owner || o.owner === owner) && (!tier || o.size_tier === tier)
      && (!kind || o.kind === kind) && matches(q, o.customer, o.title, o.owner)),
    [opps.data, owner, tier, kind, q],
  );

  if (opps.isLoading || meta.isLoading) return <Loading />;
  if (opps.error || !opps.data || !meta.data) return <LoadError message={(opps.error as Error)?.message ?? ""} />;

  const openStages = meta.data.stages.filter((s) => s.open);
  const openOpps = filtered.filter((o) => openStages.some((s) => s.key === o.stage));
  const total = openOpps.reduce((s, o) => s + Number(o.value), 0);
  const weighted = openOpps.reduce((s, o) => s + Number(o.weighted_value), 0);
  const won = filtered.filter((o) => o.stage === "won");
  const lost = filtered.filter((o) => o.stage === "lost");
  const winRate = won.length + lost.length ? Math.round((won.length / (won.length + lost.length)) * 100) : null;

  const onDrop = (stage: string) => (e: DragEvent) => {
    e.preventDefault();
    setOver(null);
    const opp = opps.data!.find((o) => o.id === e.dataTransfer.getData("text/plain"));
    if (opp) request(opp, stage);
  };

  return (
    <div className="page page-wide">
      <CrmHeader title="Customer acquisition"
                 summary={`${openOpps.length} open opportunities worth ${inrCompact(total)}, ${inrCompact(weighted)} weighted by stage probability.`} />

      <ListTools q={q} setQ={setQ} placeholder="Search customer or opportunity" filtered={!!kind}
                 onClear={() => setKind("")}>
        <FilterSelect label="Kinds" all="Solar, water and panels" value={kind} onChange={setKind} options={KIND_OPTIONS} />
      </ListTools>

      <div className="toolbar">
        <label className="inline-field">Owner
          <select value={owner} onChange={(e) => setOwner(e.target.value)}>
            <option value="">Everyone</option>
            {meta.data.owners.map((o) => <option key={o}>{o}</option>)}
          </select>
        </label>
        <label className="inline-field">Size
          <select value={tier} onChange={(e) => setTier(e.target.value)}>
            <option value="">All sizes</option>
            {meta.data.size_tiers.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}
          </select>
        </label>
        <span className="toolbar-note">
          Won {won.length} ({inrCompact(won.reduce((s, o) => s + Number(o.value), 0))}) · Lost {lost.length}
          {winRate !== null && ` · Win rate ${winRate}%`}
        </span>
        <ViewSwitch view={view} onChange={setView} />
      </div>

      {error && <div className="form-error" role="alert" style={{ marginBottom: 12 }}>{error}</div>}

      {view === "list" && (
        <section className="panel">
          {openOpps.length === 0 ? <div className="empty">No open opportunities match these filters.</div> : (
            <div className="table-wrap">
              <table className="data">
                <thead><tr><th>Customer and opportunity</th><th>Stage</th><th className="r">Value</th><th className="r">Capacity</th><th>Owner</th><th>In stage</th></tr></thead>
                <tbody>
                  {openStages.flatMap((s) => openOpps.filter((o) => o.stage === s.key)).map((o) => (
                    <tr key={o.id}>
                      <td><button className="row-link link-like" onClick={() => navigate(`/app/crm/opportunities/${o.id}`)}>{o.customer}</button><span className="sub">{o.title}</span></td>
                      <td>
                        {canEdit ? (
                          <label className="stage-select">
                            <span className="sr-only">Stage of {o.customer}</span>
                            <select value={o.stage} onChange={(e) => request(o, e.target.value)}>
                              {meta.data!.stages.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}
                            </select>
                          </label>
                        ) : meta.data!.stages.find((x) => x.key === o.stage)?.label}
                        <span className="sub">{o.probability}% win chance</span>
                      </td>
                      <td className="r">{inrCompact(o.value)}</td>
                      <td className="r">{oppCapacity(o)}</td>
                      <td>{o.owner}</td>
                      <td className={`nowrap${o.days_in_stage > STALE_DAYS ? " stale" : ""}`}>{o.days_in_stage === 0 ? "Moved today" : `${o.days_in_stage} ${o.days_in_stage === 1 ? "day" : "days"}`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {view === "board" && <div className="board" role="list" aria-label="Pipeline stages">
        {openStages.map((s) => {
          const cards = openOpps.filter((o) => o.stage === s.key);
          const value = cards.reduce((t, o) => t + Number(o.value), 0);
          return (
            <section key={s.key} role="listitem" aria-label={s.label}
                     className={`column${over === s.key ? " drop" : ""}`}
                     onDragOver={(e) => { if (canEdit) { e.preventDefault(); setOver(s.key); } }}
                     onDragLeave={() => setOver(null)} onDrop={onDrop(s.key)}>
              <header className="column-head">
                <h2>{s.label} <span className="count">{cards.length}</span></h2>
                <div className="column-value">{inrCompact(value)}<span> · {s.probability}% probability</span></div>
              </header>
              <div className="cards">
                {cards.map((o) => (
                  <article key={o.id} className={`card${dragging === o.id ? " dragging" : ""}`} draggable={canEdit}
                           onDragStart={(e) => { e.dataTransfer.setData("text/plain", o.id); setDragging(o.id); }}
                           onDragEnd={() => setDragging(null)}>
                    <button className="card-open" onClick={() => navigate(`/app/crm/opportunities/${o.id}`)} aria-label={`Open ${o.customer}, ${o.title}`}>
                      <span className="card-customer">{o.customer}</span>
                      <span className="card-title">{o.title}</span>
                    </button>
                    <div className="card-figures">
                      <span className="card-value">{inrCompact(o.value)}</span>
                      <span>{oppCapacity(o)}</span>
                    </div>
                    <div className="card-meta">
                      <span>{o.owner}</span>
                      <span className={o.days_in_stage > STALE_DAYS ? "stale" : undefined}
                            title={o.days_in_stage > STALE_DAYS ? `More than ${STALE_DAYS} days in this stage` : "Time in this stage"}>
                        {o.days_in_stage === 0 ? "Moved today" : `${o.days_in_stage} ${o.days_in_stage === 1 ? "day" : "days"}`}
                      </span>
                    </div>
                    {canEdit && (
                      <label className="card-move">
                        <span className="sr-only">Move {o.customer} to</span>
                        <select value="" onChange={(e) => e.target.value && request(o, e.target.value)}>
                          <option value="">Move to…</option>
                          {meta.data!.stages.filter((x) => x.key !== o.stage).map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}
                        </select>
                      </label>
                    )}
                  </article>
                ))}
                {cards.length === 0 && <p className="column-empty">{canEdit ? "Drag an opportunity here" : "No opportunities"}</p>}
              </div>
            </section>
          );
        })}
      </div>}

      {pendingClose && (
        <CloseDialog move={pendingClose} reasons={meta.data.lost_reasons} onCancel={() => setPendingClose(null)}
                     onConfirm={(extra) => { move.mutate({ ...pendingClose, ...extra }); setPendingClose(null); }} />
      )}
    </div>
  );
}

function CloseDialog({ move, reasons, onCancel, onConfirm }: {
  move: Move; reasons: string[]; onCancel: () => void; onConfirm: (x: { lost_reason?: string; note?: string }) => void;
}) {
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const lost = move.to === "lost";
  function submit(e: FormEvent) {
    e.preventDefault();
    onConfirm(lost ? { lost_reason: reason, note } : { note });
  }
  return (
    <Dialog title={lost ? `Mark ${move.opp.customer} as lost` : `Mark ${move.opp.customer} as won`} onClose={onCancel}>
      <form onSubmit={submit}>
        <p className="muted">
          {move.opp.title}, {inrCompact(move.opp.value)}. {lost ? "Lost" : "Won"} opportunities are closed and cannot be moved again.
        </p>
        {lost && (
          <label className="field"><span className="field-label">Reason</span>
            <select value={reason} onChange={(e) => setReason(e.target.value)} required>
              <option value="">Choose…</option>
              {reasons.map((r) => <option key={r}>{r}</option>)}
            </select>
          </label>
        )}
        <label className="field"><span className="field-label">Note</span>
          <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} placeholder={lost ? "Who won it, and at what price?" : "Purchase order reference"} />
        </label>
        <div className="form-actions">
          <button className={`btn ${lost ? "btn-danger" : "btn-primary"}`} type="submit" disabled={lost && !reason}>
            {lost ? "Mark as lost" : "Mark as won"}
          </button>
          <button className="btn btn-ghost" type="button" onClick={onCancel}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}
