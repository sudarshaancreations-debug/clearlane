"""Voice/TTS helpers, optional Whisper/proxy transcription, and Meeting Notes action items."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Any

import httpx

from backend.config import Settings
from backend.db import Database, utc_now_iso


def strip_markdown_for_tts(text: str) -> str:
    """Strip Markdown syntax so browser/server TTS does not read raw asterisks or backticks."""
    cleaned = re.sub(r"```[\s\S]*?```", " code block omitted. ", text)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"[*_~#>]+", "", cleaned)
    return " ".join(cleaned.split())


def cache_audio_bytes(
    cache_dir: Path, key: str, audio_bytes: bytes, max_bytes: int = 50 * 1024 * 1024
) -> Path:
    """Store TTS audio in LRU-bounded data/audio_cache/."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    target = cache_dir / f"{digest}.mp3"
    target.write_bytes(audio_bytes)

    files = sorted(cache_dir.glob("*.mp3"), key=lambda p: p.stat().st_mtime)
    total = sum(p.stat().st_size for p in files)
    while total > max_bytes and len(files) > 1:
        oldest = files.pop(0)
        total -= oldest.stat().st_size
        oldest.unlink(missing_ok=True)
    return target


async def transcribe_audio_bytes(
    *,
    audio_bytes: bytes,
    filename: str,
    settings: Settings,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Transcribe audio via AUDIO_BACKEND_URL proxy or lazy faster-whisper."""
    if settings.audio_backend_url and http_client is not None:
        url = f"{settings.audio_backend_url.rstrip('/')}/v1/audio/transcriptions"
        resp = await http_client.post(
            url,
            files={"file": (filename, audio_bytes, "application/octet-stream")},
            timeout=60.0,
        )
        if resp.status_code < 400:
            return {"ok": True, "text": resp.json().get("text", ""), "backend": "proxy"}

    try:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]

        tmp_path = settings.audio_cache_dir / f"tmp_{uuid.uuid4().hex[:8]}_{Path(filename).name}"
        settings.audio_cache_dir.mkdir(parents=True, exist_ok=True)
        tmp_path.write_bytes(audio_bytes)
        try:
            model = WhisperModel("tiny", device="cpu", compute_type="int8")
            segments, _ = model.transcribe(str(tmp_path))
            text = " ".join(seg.text.strip() for seg in segments)
            return {"ok": True, "text": text, "backend": "faster-whisper"}
        finally:
            tmp_path.unlink(missing_ok=True)
    except ImportError:
        return {
            "ok": False,
            "text": "",
            "error": (
                "No STT backend configured. Set AUDIO_BACKEND_URL or install "
                "optional voice extra: pip install -e '.[voice]'"
            ),
        }


def create_meeting_from_transcript(
    db: Database,
    *,
    title: str,
    transcript: str,
    audio_filename: str | None = None,
) -> dict[str, Any]:
    """Save meeting transcript, extract heuristic summary/decisions/action items."""
    mid = str(uuid.uuid4())
    now = utc_now_iso()
    lines = [ln.strip() for ln in transcript.splitlines() if ln.strip()]
    summary = " ".join(lines[:3])[:400] if lines else "Empty transcript."

    decisions = [
        ln for ln in lines if any(k in ln.lower() for k in ("decided", "decision", "agreed"))
    ]
    actions = [
        ln
        for ln in lines
        if any(k in ln.lower() for k in ("todo", "action:", "follow up", "will "))
    ]

    db.execute(
        """
        INSERT INTO meetings (
            id, title, transcript, summary, decisions_json, audio_filename, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            mid,
            title.strip() or "Meeting Notes",
            transcript,
            summary,
            json.dumps(decisions),
            audio_filename,
            now,
        ),
    )
    for act in actions[:20]:
        db.execute(
            """
            INSERT INTO meeting_action_items (id, meeting_id, description, completed, created_at)
            VALUES (?, ?, ?, 0, ?)
            """,
            (str(uuid.uuid4()), mid, act[:300], now),
        )
    return get_meeting_detail(db, mid) or {}


def get_meeting_detail(db: Database, meeting_id: str) -> dict[str, Any] | None:
    m = db.query_one("SELECT * FROM meetings WHERE id = ?", (meeting_id,))
    if not m:
        return None
    m["decisions"] = json.loads(m.get("decisions_json") or "[]")
    m["action_items"] = db.query_all(
        "SELECT * FROM meeting_action_items WHERE meeting_id = ? ORDER BY created_at ASC",
        (meeting_id,),
    )
    return m
