// Comments, activity and attachments on leads and opportunities.
import { api, session } from "./api";

export type EntityType = "lead" | "opportunity" | "survey" | "vendor" | "goods_receipt" | "change_order";
export const ENTITY_MODULE = { lead: "acquisition", opportunity: "acquisition", survey: "engineering", vendor: "supply", goods_receipt: "supply",
  change_order: "projects" } as const;

export type ActivityEntry = {
  id: string;
  kind: "comment" | "change" | "file" | "stage" | "contact";
  body: string;
  author: string;
  author_name: string;
  created_at: string;
  from_lead: boolean;
  channel?: string | null;
  channel_label?: string | null;
  follow_up_on?: string | null;
};

export type Attachment = {
  id: string;
  category: "electricity_bill" | "site_photo" | "site_video" | "other" | "gst_certificate" | "pan_card" | "cancelled_cheque" | "msme_certificate" | "customer_approval";
  category_label: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  uploaded_by: string;
  uploaded_at: string;
  from_lead: boolean;
};

export type FileCategory = { key: Attachment["category"]; label: string; types: string[]; max_mb: number; for?: EntityType[] };

/** A short-lived URL to show a file in the browser (img, video, or a PDF tab). */
export async function fileLink(id: string, download = false): Promise<string> {
  const { url } = await api<{ url: string }>(`/api/attachments/${id}/link`);
  return download ? `${url}&download=true` : url;
}

/** Upload with progress, which fetch cannot report. */
export function uploadFile(entity: EntityType, id: string, category: string, file: File, onProgress: (pct: number) => void): Promise<Attachment> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/records/${entity}/${id}/attachments`);
    const token = session.token();
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(Math.round((e.loaded / e.total) * 100));
    xhr.onload = () => {
      let body: { detail?: unknown } = {};
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        /* not JSON */
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as Attachment);
      else if (xhr.status === 413) reject(new Error("The file is larger than the server accepts."));
      else reject(new Error(typeof body.detail === "string" ? body.detail : `Upload failed (${xhr.status}).`));
    };
    xhr.onerror = () => reject(new Error("The upload was interrupted. Check your connection and try again."));
    const form = new FormData();
    form.append("category", category);
    form.append("file", file);
    xhr.send(form);
  });
}

export function fileSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}
