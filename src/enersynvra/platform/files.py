"""File storage for attachments.

Files are checked by their content (magic bytes), not by the name or the
browser's claimed type, and size limits are enforced while streaming, so an
oversized upload is stopped without being stored. Storage is a local directory
(a Docker volume); an S3-compatible store replaces it in production behind the
same two functions.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Iterator
from uuid import UUID

MB = 1024 * 1024

# What each attachment category accepts, and how large a file may be.
CATEGORIES: dict[str, dict[str, object]] = {
    "electricity_bill": {"label": "Electricity bill", "types": ("application/pdf", "image/png", "image/jpeg"), "max_bytes": 15 * MB},
    "site_photo": {"label": "Site photo", "types": ("image/png", "image/jpeg", "image/heic", "image/webp"), "max_bytes": 25 * MB,
                   "for": ("lead", "opportunity", "survey", "goods_receipt")},
    "site_video": {"label": "Site video", "types": ("video/mp4", "video/quicktime", "video/webm"), "max_bytes": 250 * MB},
    "other": {"label": "Other document", "types": ("application/pdf", "image/png", "image/jpeg"), "max_bytes": 15 * MB},
    # Vendor onboarding documents.
    "gst_certificate": {"label": "GST certificate", "types": ("application/pdf", "image/png", "image/jpeg"), "max_bytes": 15 * MB, "for": ("vendor",)},
    "pan_card": {"label": "PAN card", "types": ("application/pdf", "image/png", "image/jpeg"), "max_bytes": 15 * MB, "for": ("vendor",)},
    "cancelled_cheque": {"label": "Cancelled cheque or bank letter", "types": ("application/pdf", "image/png", "image/jpeg"), "max_bytes": 15 * MB, "for": ("vendor",)},
    # Project documents, kept with versions.
    "drawing": {"label": "Drawing", "types": ("application/pdf", "image/png", "image/jpeg"), "max_bytes": 50 * MB, "for": ("project",)},
    "agreement": {"label": "Agreement or contract", "types": ("application/pdf", "image/png", "image/jpeg"), "max_bytes": 25 * MB, "for": ("project",)},
    "statutory_approval": {"label": "Statutory approval", "types": ("application/pdf", "image/png", "image/jpeg"), "max_bytes": 25 * MB, "for": ("project",)},
    "test_report": {"label": "Test or commissioning report", "types": ("application/pdf", "image/png", "image/jpeg"), "max_bytes": 25 * MB, "for": ("project",)},
    "warranty_certificate": {"label": "Warranty certificate", "types": ("application/pdf", "image/png", "image/jpeg"), "max_bytes": 25 * MB, "for": ("project",)},
    "om_manual": {"label": "O&M manual or datasheet", "types": ("application/pdf",), "max_bytes": 50 * MB, "for": ("project",)},
    "customer_kyc": {"label": "Customer KYC", "types": ("application/pdf", "image/png", "image/jpeg"), "max_bytes": 15 * MB, "for": ("project",)},
    "handover": {"label": "Handover document", "types": ("application/pdf", "image/png", "image/jpeg"), "max_bytes": 25 * MB, "for": ("project",)},
    # The customer's signed agreement to a change order.
    "customer_approval": {"label": "Customer's signed approval", "types": ("application/pdf", "image/png", "image/jpeg"), "max_bytes": 15 * MB,
                          "for": ("change_order",)},
    "msme_certificate": {"label": "Udyam (MSME) certificate", "types": ("application/pdf", "image/png", "image/jpeg"), "max_bytes": 15 * MB, "for": ("vendor",)},
}
# Categories without "for" apply to leads, opportunities and surveys.
RECORD_ENTITIES = ("lead", "opportunity", "survey")


def allowed_for(category: str, entity: str) -> bool:
    rules = CATEGORIES.get(category)
    if rules is None:
        return False
    if category == "other":
        return True
    return entity in rules.get("for", RECORD_ENTITIES)  # type: ignore[operator]

EXTENSIONS = {
    "application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg", "image/heic": ".heic", "image/webp": ".webp",
    "video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm",
}


class FileRejected(ValueError):
    pass


def sniff(head: bytes) -> str | None:
    """Content type from the first bytes of a file, or None if not a type we accept."""
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"heic", b"heix", b"mif1", b"msf1", b"hevc"):
            return "image/heic"
        if brand == b"qt  ":
            return "video/quicktime"
        return "video/mp4"  # isom, mp41, mp42, avc1, M4V and similar
    return None


@dataclass(frozen=True)
class StoredFile:
    storage_key: str
    content_type: str
    size_bytes: int
    sha256: str


def files_root() -> Path:
    root = Path(os.environ.get("ENERSYNVRA_FILES_DIR", Path.home() / ".enersynvra" / "files"))
    root.mkdir(parents=True, exist_ok=True)
    return root


def save(stream: BinaryIO, tenant_id: UUID, category: str, chunk: int = 1 * MB) -> StoredFile:
    """Check and store an uploaded file. Raises ``FileRejected`` with a message for the user."""
    rules = CATEGORIES.get(category)
    if rules is None:
        raise FileRejected("Choose what kind of file this is.")
    allowed: tuple[str, ...] = rules["types"]  # type: ignore[assignment]
    limit: int = rules["max_bytes"]  # type: ignore[assignment]

    first = stream.read(chunk)
    if not first:
        raise FileRejected("The file is empty.")
    kind = sniff(first[:64])
    if kind not in allowed:
        names = ", ".join(sorted({EXTENSIONS[t].lstrip('.').upper() for t in allowed}))
        raise FileRejected(f"{rules['label']} must be one of: {names}. This file is a different type.")

    now = datetime.now(timezone.utc)
    key = f"{tenant_id}/{now:%Y/%m}/{uuid.uuid4()}{EXTENSIONS[kind]}"
    path = files_root() / key
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    digest = hashlib.sha256()
    size = 0
    try:
        with tmp.open("wb") as out:
            data = first
            while data:
                size += len(data)
                if size > limit:
                    raise FileRejected(f"{rules['label']} files can be up to {limit // MB} MB.")
                digest.update(data)
                out.write(data)
                data = stream.read(chunk)
        tmp.rename(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return StoredFile(key, kind, size, digest.hexdigest())


def open_file(storage_key: str) -> Path:
    path = (files_root() / storage_key).resolve()
    if files_root().resolve() not in path.parents:
        raise FileNotFoundError(storage_key)
    return path


def iter_file(path: Path, chunk: int = 1 * MB) -> Iterator[bytes]:
    with path.open("rb") as f:
        while data := f.read(chunk):
            yield data
