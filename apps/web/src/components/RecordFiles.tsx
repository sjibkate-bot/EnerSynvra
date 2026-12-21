import { DragEvent, useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, session } from "../lib/api";
import { useCan } from "../lib/access";
import { Attachment, ENTITY_MODULE, EntityType, FileCategory, fileLink, fileSize, uploadFile } from "../lib/records";
import { date } from "../lib/format";
import { Dialog } from "./Dialog";

type Pending = { name: string; pct: number; error?: string };

/** Electricity bills, site photos and videos on a lead or opportunity. */
export function RecordFiles({ entity, id, canEdit }: { entity: EntityType; id: string; canEdit: boolean }) {
  const qc = useQueryClient();
  const key = ["attachments", entity, id];
  const allCats = useQuery({ queryKey: ["file-categories"], queryFn: () => api<FileCategory[]>("/api/files/categories"), staleTime: Infinity });
  // Only the kinds of file that belong on this record (vendor documents are not offered on a lead, and the other way round).
  const cats = { data: allCats.data?.filter((c) => !c.for || c.for.includes(entity)) };
  const list = useQuery({ queryKey: key, queryFn: () => api<Attachment[]>(`/api/records/${entity}/${id}/attachments`) });
  const [category, setCategory] = useState(entity === "survey" || entity === "goods_receipt" ? "site_photo" : entity === "vendor" ? "other" : entity === "change_order" ? "customer_approval" : "electricity_bill");
  const [pending, setPending] = useState<Pending[]>([]);
  const [over, setOver] = useState(false);
  const [viewing, setViewing] = useState<Attachment | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const me = session.user();
  const canManage = useCan(ENTITY_MODULE[entity], "manage");

  const remove = useMutation({
    mutationFn: (a: Attachment) => api(`/api/attachments/${a.id}`, { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: key });
      qc.invalidateQueries({ queryKey: ["activity", entity, id] });
    },
  });

  async function send(fileList: FileList | File[]) {
    const items = Array.from(fileList);
    setPending(items.map((f) => ({ name: f.name, pct: 0 })));
    await Promise.all(items.map(async (f, i) => {
      try {
        await uploadFile(entity, id, category, f, (pct) => setPending((p) => p.map((x, j) => (j === i ? { ...x, pct } : x))));
        setPending((p) => p.map((x, j) => (j === i ? { ...x, pct: 100 } : x)));
      } catch (e) {
        setPending((p) => p.map((x, j) => (j === i ? { ...x, error: (e as Error).message } : x)));
      }
    }));
    qc.invalidateQueries({ queryKey: key });
    qc.invalidateQueries({ queryKey: ["activity", entity, id] });
    setPending((p) => p.filter((x) => x.error));
  }

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    if (canEdit && e.dataTransfer.files.length) send(e.dataTransfer.files);
  };

  const current = cats.data?.find((c) => c.key === category);
  const accept = current?.types.join(",") ?? "";
  const groups = (cats.data ?? []).map((c) => ({ cat: c, items: (list.data ?? []).filter((a) => a.category === c.key) })).filter((g) => g.items.length);

  return (
    <section className="panel" aria-labelledby={`files-${id}`}>
      <div className="panel-head">
        <h2 id={`files-${id}`}>Files</h2>
        <span className="aside">{list.data?.length ?? 0} attached</span>
      </div>
      <div className="panel-body">
        {canEdit && (
          <div className={`dropzone${over ? " over" : ""}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }}
               onDragLeave={() => setOver(false)} onDrop={onDrop}>
            <label className="inline-field">Type
              <select value={category} onChange={(e) => setCategory(e.target.value)}>
                {cats.data?.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
              </select>
            </label>
            <button type="button" className="btn btn-small btn-primary" onClick={() => input.current?.click()}>Choose files</button>
            <span className="muted">or drop them here</span>
            <input ref={input} type="file" multiple accept={accept} hidden
                   onChange={(e) => { if (e.target.files?.length) send(e.target.files); e.target.value = ""; }} />
            {current && (
              <span className="fine dz-rule">
                {current.label}: {current.types.map((t) => t.split("/")[1].replace("quicktime", "MOV").toUpperCase()).join(", ")}, up to {current.max_mb} MB
              </span>
            )}
          </div>
        )}

        {pending.map((p) => (
          <div key={p.name} className={`upload-row${p.error ? " failed" : ""}`} role="status">
            <span>{p.name}</span>
            {p.error ? <span className="upload-error">{p.error}</span> : <progress max={100} value={p.pct} aria-label={`Uploading ${p.name}`} />}
          </div>
        ))}

        {list.data?.length === 0 && pending.length === 0 && (
          <p className="muted" style={{ marginTop: canEdit ? 12 : 0 }}>{entity === "survey" ? "No photos yet. Add at least one roof photo before submitting."
            : entity === "goods_receipt" ? "No files yet. Attach the signed delivery challan and photos of the material as unloaded."
            : entity === "vendor" ? "No files yet."
            : "No files yet. Attach the latest electricity bill and site photos."}</p>
        )}

        {groups.map(({ cat, items }) => (
          <div key={cat.key} className="file-group">
            <h3>{cat.label} <span className="muted">({items.length})</span></h3>
            <ul className="file-grid">
              {items.map((a) => (
                <li key={a.id}>
                  <button type="button" className="file-tile" onClick={() => (a.content_type === "application/pdf" ? openPdf(a) : setViewing(a))}
                          aria-label={`Open ${a.filename}`}>
                    <Thumb a={a} />
                  </button>
                  <div className="file-meta">
                    <span className="file-name" title={a.filename}>{a.filename}</span>
                    <span className="muted">{fileSize(a.size_bytes)} · {date(a.uploaded_at)}{a.from_lead ? " · from lead" : ""}</span>
                    <span className="file-actions">
                      <button type="button" className="link-btn" onClick={() => downloadFile(a)}>Download</button>
                      {canEdit && !a.from_lead && (a.uploaded_by === me?.email || canManage) && (
                        <button type="button" className="link-btn" onClick={() => confirm(`Remove ${a.filename}?`) && remove.mutate(a)}>Remove</button>
                      )}
                    </span>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      {viewing && <Viewer a={viewing} onClose={() => setViewing(null)} />}
    </section>
  );
}

async function openPdf(a: Attachment) {
  const tab = window.open("", "_blank");
  const url = await fileLink(a.id);
  if (tab) tab.location.href = url;
  else window.location.href = url;
}

async function downloadFile(a: Attachment) {
  window.location.href = await fileLink(a.id, true);
}

function useLink(id: string) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!id) return;
    let live = true;
    fileLink(id).then((u) => live && setUrl(u)).catch(() => undefined);
    return () => { live = false; };
  }, [id]);
  return url;
}

function Thumb({ a }: { a: Attachment }) {
  const isImage = a.content_type.startsWith("image/") && a.content_type !== "image/heic";
  const url = useLink(isImage ? a.id : "");
  if (isImage) return url ? <img src={url} alt="" loading="lazy" /> : <span className="thumb-icon" aria-hidden="true" />;
  const label = a.content_type === "application/pdf" ? "PDF" : a.content_type.startsWith("video/") ? "Video" : "HEIC";
  return <span className={`thumb-icon thumb-${label.toLowerCase()}`} aria-hidden="true">{label === "Video" ? "▶" : label}</span>;
}

function Viewer({ a, onClose }: { a: Attachment; onClose: () => void }) {
  const url = useLink(a.id);
  return (
    <Dialog title={a.filename} onClose={onClose} wide>
      <div className="viewer">
        {!url && <div className="skeleton" style={{ height: 320 }} />}
        {url && a.content_type.startsWith("video/") && <video src={url} controls autoPlay playsInline />}
        {url && a.content_type.startsWith("image/") && a.content_type !== "image/heic" && <img src={url} alt={a.filename} />}
        {url && a.content_type === "image/heic" && <p className="muted">HEIC photos cannot be previewed in most browsers. Download to view.</p>}
      </div>
      <p className="fine">{a.category_label} · {fileSize(a.size_bytes)} · uploaded by {a.uploaded_by} on {date(a.uploaded_at)}</p>
    </Dialog>
  );
}
