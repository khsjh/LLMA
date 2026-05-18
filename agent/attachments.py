from __future__ import annotations

from pathlib import Path
from typing import Iterable, List, Optional

from agent.models import Attachment

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
TABLE_EXTENSIONS = {".csv", ".tsv", ".xlsx", ".xls"}
PDF_EXTENSIONS = {".pdf"}
DOCUMENT_EXTENSIONS = {".docx", ".doc", ".rtf", ".odt"}
TEXT_EXTENSIONS = {".txt", ".md", ".markdown", ".json", ".yaml", ".yml"}


def infer_attachment_kind(path: str | Path, explicit_kind: Optional[str] = None) -> str:
    if explicit_kind:
        return explicit_kind

    suffix = Path(path).suffix.lower()

    if suffix in IMAGE_EXTENSIONS:
        return "image"
    if suffix in TABLE_EXTENSIONS:
        return "table"
    if suffix in PDF_EXTENSIONS:
        return "pdf"
    if suffix in DOCUMENT_EXTENSIONS:
        return "document"
    if suffix in TEXT_EXTENSIONS:
        return "text"

    return "unknown"


def make_attachment(
    path: str | Path,
    kind: Optional[str] = None,
    original_name: Optional[str] = None,
    mime_type: Optional[str] = None,
) -> Attachment:
    p = Path(path)
    return Attachment(
        path=p,
        kind=infer_attachment_kind(p, kind),
        original_name=original_name or p.name,
        mime_type=mime_type,
    )


def make_attachments(
    images: Iterable[str] | None = None,
    tables: Iterable[str] | None = None,
    pdfs: Iterable[str] | None = None,
    files: Iterable[str] | None = None,
) -> List[Attachment]:
    attachments: List[Attachment] = []

    for path in images or []:
        attachments.append(make_attachment(path, "image"))
    for path in tables or []:
        attachments.append(make_attachment(path, "table"))
    for path in pdfs or []:
        attachments.append(make_attachment(path, "pdf"))
    for path in files or []:
        attachments.append(make_attachment(path, None))

    return attachments
