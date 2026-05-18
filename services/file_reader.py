from __future__ import annotations

from pathlib import Path
from typing import Any, Dict
import json

import pandas as pd

try:
    import fitz  # PyMuPDF
except Exception:  # pragma: no cover
    fitz = None

try:
    import docx
except Exception:  # pragma: no cover
    docx = None

from agent.models import Attachment


def read_text_file(path: Path, max_chars: int) -> str:
    for encoding in ["utf-8", "utf-8-sig", "cp949", "latin-1"]:
        try:
            return path.read_text(encoding=encoding)[:max_chars]
        except UnicodeDecodeError:
            continue
    return path.read_text(errors="ignore")[:max_chars]


def read_pdf_file(path: Path, max_chars: int) -> str:
    if fitz is None:
        return "PDF reader is unavailable because PyMuPDF is not installed."

    texts = []
    total = 0

    with fitz.open(path) as doc:
        for page_index, page in enumerate(doc, start=1):
            text = page.get_text("text") or ""
            if not text.strip():
                continue
            page_text = f"[page {page_index}]\n{text.strip()}"
            texts.append(page_text)
            total += len(page_text)
            if total >= max_chars:
                break

    return "\n\n".join(texts)[:max_chars]


def read_docx_file(path: Path, max_chars: int) -> str:
    if docx is None:
        return "DOCX reader is unavailable because python-docx is not installed."

    document = docx.Document(path)
    parts = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
    return "\n".join(parts)[:max_chars]


def preview_table_file(path: Path, max_rows: int = 20) -> Dict[str, Any]:
    suffix = path.suffix.lower()

    if suffix == ".csv":
        df = pd.read_csv(path)
    elif suffix == ".tsv":
        df = pd.read_csv(path, sep="\t")
    elif suffix in {".xlsx", ".xls"}:
        df = pd.read_excel(path)
    else:
        df = pd.read_csv(path, sep=None, engine="python")

    return {
        "columns": list(df.columns),
        "shape": list(df.shape),
        "preview_rows": df.head(max_rows).to_dict(orient="records"),
    }


def read_attachment_for_prompt(
    attachment: Attachment,
    max_chars: int = 12000,
) -> Dict[str, Any]:
    path = Path(attachment.path)
    suffix = path.suffix.lower()
    base = {
        "type": "uploaded_file",
        "kind": attachment.kind,
        "file_name": attachment.original_name or path.name,
        "stored_path": str(path),
        "mime_type": attachment.mime_type,
    }

    try:
        if attachment.kind == "pdf" or suffix == ".pdf":
            base["text_excerpt"] = read_pdf_file(path, max_chars)
            return base

        if attachment.kind == "document" or suffix == ".docx":
            base["text_excerpt"] = read_docx_file(path, max_chars)
            return base

        if attachment.kind == "text" or suffix in {".txt", ".md", ".json", ".yaml", ".yml"}:
            base["text_excerpt"] = read_text_file(path, max_chars)
            return base

        if attachment.kind == "table" or suffix in {".csv", ".tsv", ".xlsx", ".xls"}:
            base["table_preview"] = preview_table_file(path)
            return base

        base["note"] = "This file type was stored successfully, but no text preview extractor is available yet."
        return base

    except Exception as exc:
        base["error"] = f"Failed to read attachment preview: {exc}"
        return base
