"""Document parser with lazy-loaded PDF/DOCX extractors and CJK/international encoding detection."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path


def detect_and_decode(raw_bytes: bytes) -> tuple[str, str]:
    """Decode bytes using UTF-8 first, then charset_normalizer or CJK/latin1 fallbacks."""
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return raw_bytes.decode(enc), enc
        except UnicodeDecodeError:
            pass

    try:
        from charset_normalizer import from_bytes  # type: ignore[import-not-found]

        best = from_bytes(raw_bytes).best()
        if best is not None:
            return str(best), best.encoding
    except ImportError:
        pass

    for enc in ("gb18030", "big5", "shift_jis", "euc-kr", "cp1252", "latin-1"):
        try:
            return raw_bytes.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace"), "utf-8-replace"


def parse_document_bytes(
    raw_bytes: bytes,
    filename: str,
) -> tuple[str, str]:
    """Extract text from .txt, .md, .csv, .json, .pdf, or .docx bytes. Returns (text, encoding)."""
    ext = Path(filename).suffix.lower()

    if ext == ".pdf":
        try:
            from pypdf import PdfReader  # type: ignore[import-not-found]

            reader = PdfReader(io.BytesIO(raw_bytes))
            pages = [page.extract_text() or "" for page in reader.pages]
            return "\n\n".join(pages).strip(), "pdf"
        except ImportError as exc:
            raise RuntimeError(
                "PDF parsing requires 'pypdf'. Install with: pip install -e '.[rag]'"
            ) from exc

    if ext == ".docx":
        try:
            from docx import Document  # type: ignore[import-not-found]

            doc = Document(io.BytesIO(raw_bytes))
            paras = [p.text for p in doc.paragraphs if p.text.strip()]
            return "\n\n".join(paras).strip(), "docx"
        except ImportError as exc:
            raise RuntimeError(
                "DOCX parsing requires 'python-docx'. Install with: pip install -e '.[rag]'"
            ) from exc

    text, enc = detect_and_decode(raw_bytes)
    if ext == ".json":
        try:
            parsed = json.loads(text)
            return json.dumps(parsed, indent=2, ensure_ascii=False), enc
        except json.JSONDecodeError:
            return text, enc

    if ext == ".csv":
        rows = list(csv.reader(io.StringIO(text)))
        lines = [" | ".join(row) for row in rows if any(cell.strip() for cell in row)]
        return "\n".join(lines), enc

    return text, enc


def chunk_text(
    text: str,
    *,
    chunk_size: int = 900,
    chunk_overlap: int = 150,
) -> list[str]:
    """Split text into overlapping chunks cleanly at whitespace boundaries."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    step = max(1, chunk_size - chunk_overlap)
    while start < len(cleaned):
        end = min(len(cleaned), start + chunk_size)
        if end < len(cleaned):
            space_idx = cleaned.rfind(" ", start + step // 2, end)
            if space_idx > start:
                end = space_idx
        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(cleaned):
            break
        start = max(end - chunk_overlap, start + 1)
    return chunks
