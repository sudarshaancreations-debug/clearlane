"""Live web search (lazy ddgs + optional Brave SERP) and SSRF-safe page reader."""

from __future__ import annotations

from typing import Any

import httpx

from backend.config import Settings, read_env_secret
from backend.scraper import fetch_url_markdown


class PrivacyModeSearchBlockedError(PermissionError):
    """Raised when outbound web search is blocked by Privacy Mode."""


async def search_web(
    *,
    query: str,
    settings: Settings,
    max_results: int = 5,
    privacy_mode: bool = False,
    allow_web_search_in_privacy: bool = False,
    http_client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    """Run web search via Brave (if configured) or keyless ddgs, honoring Privacy Mode."""
    if privacy_mode and not allow_web_search_in_privacy:
        raise PrivacyModeSearchBlockedError(
            "Outbound web search is disabled while Privacy Mode (Local Only) is active."
        )

    brave_key = settings.brave_search_api_key or read_env_secret("BRAVE_SEARCH_API_KEY")
    if brave_key and http_client is not None:
        resp = await http_client.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": query, "count": max_results},
            headers={"X-Subscription-Token": brave_key, "Accept": "application/json"},
            timeout=10.0,
        )
        if resp.status_code < 400:
            items = (resp.json().get("web") or {}).get("results") or []
            return [
                {
                    "title": it.get("title", ""),
                    "url": it.get("url", ""),
                    "snippet": it.get("description", ""),
                    "source": "brave",
                }
                for it in items[:max_results]
            ]

    try:
        from ddgs import DDGS  # type: ignore[import-not-found]

        results = DDGS().text(query, max_results=max_results)
        return [
            {
                "title": r.get("title", ""),
                "url": r.get("href", r.get("url", "")),
                "snippet": r.get("body", r.get("snippet", "")),
                "source": "ddgs",
            }
            for r in (results or [])[:max_results]
        ]
    except ImportError:
        return []


async def read_web_url(
    *,
    url: str,
    privacy_mode: bool = False,
    allow_web_search_in_privacy: bool = False,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    if privacy_mode and not allow_web_search_in_privacy:
        raise PrivacyModeSearchBlockedError(
            "Outbound web read is disabled while Privacy Mode (Local Only) is active."
        )
    return await fetch_url_markdown(url, http_client=http_client)
