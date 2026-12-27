"""Chat and document exporters: Markdown, JSON, CSV (with ratings), PDF, DOCX, and PPTX."""

from __future__ import annotations

import csv
import io
import json
from typing import Any


def _minimal_pdf_bytes(title: str, lines: list[str]) -> bytes:
    """Pure-Python minimal valid PDF-1.4 fallback when fpdf2 is not installed."""
    safe_lines = [title, ""] + lines[:60]
    escaped = [
        ln.encode("latin-1", errors="replace")
        .decode("latin-1")
        .replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")[:95]
        for ln in safe_lines
    ]
    y = 760
    text_cmds = ["BT", "/F1 10 Tf"]
    for ln in escaped:
        text_cmds.append(f"1 0 0 1 48 {y} Tm ({ln}) Tj")
        y -= 13
        if y < 50:
            break
    text_cmds.append("ET")
    stream_data = "\n".join(text_cmds).encode("latin-1")

    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream_data)} >> stream\n".encode("latin-1")
        + stream_data
        + b"\nendstream endobj\n",
    ]
    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets: list[int] = []
    for obj in objs:
        offsets.append(buf.tell())
        buf.write(obj)
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets:
        buf.write(f"{off:010d} 00000 n \n".encode("latin-1"))
    buf.write(
        f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "latin-1"
        )
    )
    return buf.getvalue()


def export_chat_bytes(
    *,
    session: dict[str, Any],
    messages: list[dict[str, Any]],
    fmt: str,
) -> tuple[bytes, str, str]:
    """Export a chat session in md, json, csv, pdf, docx, or pptx. Returns (bytes, mime, ext)."""
    fmt_low = fmt.strip().lower()
    title = str(session.get("title") or "Clearlane Chat")

    if fmt_low == "json":
        payload = json.dumps({"session": session, "messages": messages}, indent=2)
        return payload.encode("utf-8"), "application/json", "json"

    if fmt_low == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["role", "content", "model_used", "lane_used", "rating", "created_at"])
        for m in messages:
            writer.writerow(
                [
                    m.get("role", ""),
                    m.get("content", ""),
                    m.get("model_used", ""),
                    m.get("lane_used", ""),
                    m.get("rating", 0),
                    m.get("created_at", ""),
                ]
            )
        return buf.getvalue().encode("utf-8"), "text/csv", "csv"

    if fmt_low in ("md", "markdown"):
        lines = [f"# {title}", ""]
        for m in messages:
            role = str(m.get("role", "assistant")).capitalize()
            rating = m.get("rating", 0)
            tag = " [Thumbs Up]" if rating == 1 else " [Thumbs Down]" if rating == -1 else ""
            lines.append(f"## {role}{tag}")
            lines.append(str(m.get("content", "")))
            lines.append("")
        return "\n".join(lines).encode("utf-8"), "text/markdown", "md"

    if fmt_low == "pdf":
        try:
            from fpdf import FPDF  # type: ignore[import-not-found]

            pdf = FPDF()
            pdf.set_auto_page_break(auto=True, margin=15)
            pdf.add_page()
            pdf.set_font("Helvetica", "B", 14)
            pdf.cell(0, 10, title.encode("latin-1", "replace").decode("latin-1"), ln=True)
            pdf.set_font("Helvetica", "", 10)
            for m in messages:
                role = str(m.get("role", "")).upper()
                body = str(m.get("content", "")).encode("latin-1", "replace").decode("latin-1")
                pdf.multi_cell(0, 6, f"[{role}] {body}\n")
            return bytes(pdf.output()), "application/pdf", "pdf"
        except ImportError:
            lines = [f"[{m.get('role', '').upper()}] {m.get('content', '')}" for m in messages]
            return _minimal_pdf_bytes(title, lines), "application/pdf", "pdf"

    if fmt_low == "docx":
        try:
            from docx import Document  # type: ignore[import-not-found]

            doc = Document()
            doc.add_heading(title, level=1)
            for m in messages:
                doc.add_heading(str(m.get("role", "assistant")).capitalize(), level=2)
                doc.add_paragraph(str(m.get("content", "")))
            out = io.BytesIO()
            doc.save(out)
            return (
                out.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "docx",
            )
        except ImportError as exc:
            raise RuntimeError(
                "DOCX export requires 'python-docx'. Install with: pip install -e '.[exports]'"
            ) from exc

    if fmt_low == "pptx":
        try:
            from pptx import Presentation  # type: ignore[import-not-found]
            from pptx.dml.color import RGBColor  # type: ignore[import-not-found]
            from pptx.util import Inches, Pt  # type: ignore[import-not-found]

            prs = Presentation()
            pearl = RGBColor(0xF5, 0xF6, 0xF8)
            ink = RGBColor(0x1D, 0x21, 0x29)
            amber = RGBColor(0xD9, 0xA4, 0x4E)
            slate = RGBColor(0x6B, 0x72, 0x80)

            blank = prs.slide_layouts[6]
            # Title slide
            s0 = prs.slides.add_slide(blank)
            bg = s0.background.fill
            bg.solid()
            bg.fore_color.rgb = pearl
            tb = s0.shapes.add_textbox(Inches(0.8), Inches(2.2), Inches(8.4), Inches(1.5))
            tf = tb.text_frame
            p = tf.paragraphs[0]
            p.text = title
            p.font.size = Pt(34)
            p.font.bold = True
            p.font.color.rgb = ink

            sub = tf.add_paragraph()
            sub.text = "Exported from Clearlane · Bright Light-Mode Liquid Glass Deck"
            sub.font.size = Pt(14)
            sub.font.color.rgb = amber

            # Content slides (one per assistant message or pair)
            for idx, m in enumerate(messages, start=1):
                if m.get("role") == "user" and idx < len(messages):
                    continue
                slide = prs.slides.add_slide(blank)
                sbg = slide.background.fill
                sbg.solid()
                sbg.fore_color.rgb = pearl
                box = slide.shapes.add_textbox(Inches(0.8), Inches(0.8), Inches(8.4), Inches(5.6))
                stf = box.text_frame
                stf.word_wrap = True
                h = stf.paragraphs[0]
                h.text = f"{str(m.get('role', 'assistant')).capitalize()} · Slide {idx}"
                h.font.size = Pt(20)
                h.font.bold = True
                h.font.color.rgb = amber

                bp = stf.add_paragraph()
                bp.text = str(m.get("content", ""))[:1200]
                bp.font.size = Pt(13)
                bp.font.color.rgb = slate if m.get("role") == "user" else ink

            out = io.BytesIO()
            prs.save(out)
            return (
                out.getvalue(),
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                "pptx",
            )
        except ImportError as exc:
            raise RuntimeError(
                "PPTX export requires 'python-pptx'. Install with: pip install -e '.[exports]'"
            ) from exc

    raise ValueError(f"Unsupported export format '{fmt}'")
