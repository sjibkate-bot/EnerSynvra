import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Dialog } from "../../components/Dialog";
import { useCan } from "../../lib/access";
import { api, session } from "../../lib/api";
import { date } from "../../lib/format";
import { fileLink, fileSize } from "../../lib/records";

type Doc = {
  id: string; category: string; category_label: string; filename: string; title: string; note: string; version: number; content_type: string;
  size_bytes: number; uploaded_by: string; uploaded_by_email: string; uploaded_at: string;
};
type Documents = {
  project: string; project_id: string; documents: (Doc & { earlier: Doc[] })[]; related: (Doc & { source: string; source_link: string })[];
  categories: { key: string; label: string; types: string[]; max_mb: number }[];
};

async function open(id: string, download = false) {
  const tab = download ? null : window.open("", "_blank");
  const url = await fileLink(id, download);
  if (tab) tab.location.href = url;
  else window.location.href = url;
}

/** The project's documents with versions, and the files attached elsewhere that belong to it. */
export function ProjectDocuments({ code }: { code: string }) {
  const q = useQuery({ queryKey: ["documents", code], queryFn: () => api<Documents>(`/api/execution/projects/${code}/documents`) });
  const canEdit = useCan("projects", "edit");
  const canManage = useCan("projects", "manage");
  const me = session.user()?.email;
  const qc = useQueryClient();
  const [adding, setAdding] = useState<{ replaces?: Doc & { earlier: Doc[] } } | null>(null);
  const [shown, setShown] = useState<string | null>(null);
  const remove = useMutation({
    mutationFn: (d: Doc) => api(`/api/attachments/${d.id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["documents", code] }),
  });
  if (!q.data) return null;
  const d = q.data;
  return (
    <section className="panel" aria-labelledby="docs-h">
      <div className="panel-head">
        <h2 id="docs-h">Documents</h2>
        {canEdit && <button className="btn btn-ghost btn-small" onClick={() => setAdding({})}>Add a document</button>}
      </div>
      <div className="panel-body">
        {d.documents.length === 0 ? (
          <p className="empty">No project documents yet. Add drawings, the agreement, statutory approvals, test reports, warranties and manuals here;
            a new version of a document keeps the earlier ones.</p>
        ) : (
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>Document</th><th>Type</th><th className="r">Version</th><th>Added</th><th /></tr></thead>
              <tbody>{d.documents.map((x) => (
                <tr key={x.id}>
                  <td><button type="button" className="link-btn doc-title" onClick={() => open(x.id)}>{x.title}</button>
                    <span className="sub">{x.filename} · {fileSize(x.size_bytes)}{x.note ? ` · ${x.note}` : ""}</span>
                    {shown === x.id && x.earlier.length > 0 && (
                      <ul className="doc-earlier">{x.earlier.map((e) => (
                        <li key={e.id}>Version {e.version}: <button type="button" className="link-btn" onClick={() => open(e.id)}>{e.filename}</button>
                          <span className="muted"> · {e.uploaded_by}, {date(e.uploaded_at)}{e.note ? ` · ${e.note}` : ""}</span></li>))}</ul>
                    )}</td>
                  <td>{x.category_label}</td>
                  <td className="r num">{x.version}{x.earlier.length > 0 && (
                    <span className="sub"><button type="button" className="link-btn" onClick={() => setShown(shown === x.id ? null : x.id)}>
                      {shown === x.id ? "Hide" : `${x.earlier.length} earlier`}</button></span>)}</td>
                  <td className="nowrap">{date(x.uploaded_at)}<span className="sub">{x.uploaded_by}</span></td>
                  <td className="r nowrap">
                    <button type="button" className="link-btn" onClick={() => open(x.id, true)}>Download</button>
                    {canEdit && <> · <button type="button" className="link-btn" onClick={() => setAdding({ replaces: x })}>New version</button></>}
                    {canEdit && (x.uploaded_by_email === me || canManage) && <> · <button type="button" className="link-btn"
                      onClick={() => confirm(x.version > 1 ? `Remove version ${x.version} of ${x.title}? Version ${x.version - 1} becomes the current one.` : `Remove ${x.title}?`) && remove.mutate(x)}>Remove</button></>}
                  </td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
        {d.related.length > 0 && (
          <>
            <h3 className="vd-section">Attached elsewhere</h3>
            <p className="field-hint">From the lead, opportunity, survey, goods receipts and change orders of this project. Change them where they were attached.</p>
            <ul className="change-list doc-related">{d.related.map((x) => (
              <li key={x.id}><button type="button" className="link-btn" onClick={() => open(x.id)}>{x.filename}</button>
                <span className="muted"> · {x.category_label} · <Link to={x.source_link}>{x.source}</Link> · {date(x.uploaded_at)}</span></li>
            ))}</ul>
          </>
        )}
      </div>
      {adding && <AddDocument data={d} replaces={adding.replaces} onClose={() => setAdding(null)}
                              onDone={() => { setAdding(null); qc.invalidateQueries({ queryKey: ["documents", code] }); }} />}
    </section>
  );
}

function AddDocument({ data, replaces, onClose, onDone }: { data: Documents; replaces?: Doc; onClose: () => void; onDone: () => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [category, setCategory] = useState(replaces?.category ?? "drawing");
  const [title, setTitle] = useState("");
  const [note, setNote] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [pct, setPct] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const cat = data.categories.find((c) => c.key === category);
  const send = () => {
    if (!file) return;
    setError(null); setPct(0);
    const form = new FormData();
    form.append("category", category);
    form.append("file", file);
    form.append("title", title || file.name.replace(/\.[^.]+$/, ""));
    form.append("note", note);
    if (replaces) form.append("replaces", replaces.id);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/records/project/${data.project_id}/attachments`);
    xhr.setRequestHeader("Authorization", `Bearer ${session.token() ?? ""}`);
    xhr.upload.onprogress = (e) => e.lengthComputable && setPct(Math.round((e.loaded / e.total) * 100));
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) onDone();
      else {
        let m = `Upload failed (${xhr.status}).`;
        try { const b = JSON.parse(xhr.responseText); if (typeof b.detail === "string") m = b.detail; } catch { /* not JSON */ }
        if (xhr.status === 413) m = "The file is larger than the server accepts.";
        setError(m); setPct(null);
      }
    };
    xhr.onerror = () => { setError("The upload was interrupted. Check your connection and try again."); setPct(null); };
    xhr.send(form);
  };
  return (
    <Dialog title={replaces ? `New version of ${replaces.title}` : "Add a document"} onClose={onClose}>
      {replaces ? <p className="muted">This becomes version {replaces.version + 1}. Version {replaces.version} stays readable under it.</p> : (
        <div className="form-grid">
          <label className="field"><span className="field-label">Type</span>
            <select value={category} onChange={(e) => setCategory(e.target.value)}>
              {data.categories.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
            </select></label>
          <label className="field"><span className="field-label">Name</span>
            <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="For example: Single line diagram" /></label>
        </div>
      )}
      <label className="field"><span className="field-label">{replaces ? "What changed (optional)" : "Note (optional)"}</span>
        <input value={note} onChange={(e) => setNote(e.target.value)} placeholder={replaces ? "For example: revised after the DISCOM's comments" : ""} /></label>
      <input ref={input} type="file" hidden accept={cat?.types.join(",")} aria-label="Choose the file"
             onChange={(e) => { const f = e.target.files?.[0] ?? null; setFile(f); }} />
      <p className="field-hint">{cat ? `${cat.types.map((t) => t.split("/")[1].toUpperCase().replace("JPEG", "JPG")).join(", ")}, up to ${cat.max_mb} MB.` : ""}</p>
      {pct !== null && <progress max={100} value={pct} aria-label="Upload progress" />}
      {error && <div className="form-error" role="alert">{error}</div>}
      <div className="form-actions">
        <button className="btn btn-ghost" onClick={() => input.current?.click()}>{file ? file.name : "Choose a file"}</button>
        <button className="btn btn-primary" disabled={!file || pct !== null} onClick={send}>{replaces ? "Upload new version" : "Add document"}</button>
      </div>
    </Dialog>
  );
}
