"""Ollama local model manager with 16 GB MacBook Air RAM-fit hints."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from backend.config import Settings
from backend.db import Database, utc_now_iso


def ram_fit_hint_16gb(size_bytes: int) -> str:
    """Estimate memory comfort on a 16 GB unified-memory MacBook Air."""
    gb = size_bytes / (1024**3)
    if gb <= 6.5:
        return "Comfortably fits (16 GB)"
    if gb <= 10.5:
        return "Tight on 16 GB"
    return "Likely swaps on 16 GB"


async def list_ollama_models(
    settings: Settings,
    http_client: httpx.AsyncClient,
) -> dict[str, Any]:
    url = f"{settings.ollama_base_url.rstrip('/')}/api/tags"
    try:
        resp = await http_client.get(url, timeout=4.0)
        if resp.status_code >= 400:
            return {"online": False, "models": [], "error": f"HTTP {resp.status_code}"}
        raw = resp.json().get("models") or []
        models = [
            {
                "name": m.get("name", ""),
                "size_bytes": int(m.get("size", 0)),
                "ram_fit": ram_fit_hint_16gb(int(m.get("size", 0))),
                "modified_at": m.get("modified_at"),
            }
            for m in raw
            if m.get("name")
        ]
        return {"online": True, "models": models}
    except Exception as exc:
        return {"online": False, "models": [], "error": f"Ollama offline ({type(exc).__name__})"}


async def pull_ollama_model_stream(
    model_name: str,
    settings: Settings,
    http_client: httpx.AsyncClient,
) -> AsyncIterator[bytes]:
    url = f"{settings.ollama_base_url.rstrip('/')}/api/pull"
    async with http_client.stream(
        "POST", url, json={"name": model_name, "stream": True}, timeout=300.0
    ) as resp:
        async for line in resp.aiter_lines():
            if line.strip():
                yield f"data: {line}\n\n".encode()
    yield b'data: {"status":"done"}\n\n'


async def delete_ollama_model(
    model_name: str,
    settings: Settings,
    http_client: httpx.AsyncClient,
) -> dict[str, Any]:
    url = f"{settings.ollama_base_url.rstrip('/')}/api/delete"
    resp = await http_client.request("DELETE", url, json={"name": model_name}, timeout=15.0)
    return {"ok": resp.status_code < 400, "status_code": resp.status_code}


async def refresh_ollama_lane_catalog(
    db: Database,
    settings: Settings,
    http_client: httpx.AsyncClient,
) -> dict[str, Any]:
    res = await list_ollama_models(settings, http_client)
    if not res["online"]:
        return {"ok": False, **res}
    names = [m["name"] for m in res["models"]]
    now = utc_now_iso()
    db.execute(
        """
        UPDATE lanes
        SET last_synced_models_json = ?, last_models_sync_at = ?, updated_at = ?
        WHERE id = 'ollama-local'
        """,
        (json.dumps(names), now, now),
    )
    return {"ok": True, "count": len(names), "models": names}
