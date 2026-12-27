"""SSRF-safe bulk web link scraper converting HTML cleanly to Markdown."""

from __future__ import annotations

import ipaddress
import socket
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

_BLOCKED_SCHEMES = {"file", "ftp", "gopher", "javascript", "data"}
MAX_SCRAPE_BYTES = 5 * 1024 * 1024


class SSRFBlockedError(ValueError):
    """Raised when a URL resolves to a private, loopback, link-local, or disallowed target."""


def _is_forbidden_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_url(url: str) -> str:
    """Validate scheme and resolve DNS to ensure no private/loopback/metadata IPs are targeted."""
    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https") or scheme in _BLOCKED_SCHEMES:
        raise SSRFBlockedError(f"Disallowed URL scheme '{parsed.scheme}'")

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise SSRFBlockedError("Missing URL hostname")
    if hostname in ("localhost", "ip6-localhost", "metadata.google.internal"):
        raise SSRFBlockedError(f"Blocked internal hostname '{hostname}'")

    # Direct IP literal check
    try:
        if _is_forbidden_ip(hostname):
            raise SSRFBlockedError(f"Blocked private/loopback IP '{hostname}'")
        return url
    except ValueError:
        pass

    # Resolve DNS before connecting
    try:
        infos = socket.getaddrinfo(hostname, parsed.port or (443 if scheme == "https" else 80))
    except socket.gaierror as exc:
        raise SSRFBlockedError(f"DNS resolution failed for '{hostname}'") from exc

    for info in infos:
        addr = info[4][0]
        if _is_forbidden_ip(addr):
            raise SSRFBlockedError(f"Hostname '{hostname}' resolved to blocked IP '{addr}'")
    return url


class _FallbackHTMLToText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = False
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "noscript"):
            self._skip = True
        elif tag in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr"):
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript"):
            self._skip = False

    def handle_data(self, data: str) -> None:
        if not self._skip:
            cleaned = " ".join(data.split())
            if cleaned:
                self._parts.append(cleaned + " ")

    def text(self) -> str:
        return "\n".join(line.strip() for line in "".join(self._parts).splitlines() if line.strip())


def html_to_markdown(html: str) -> str:
    """Convert HTML to clean Markdown using beautifulsoup4/html2text when available."""
    try:
        import html2text  # type: ignore[import-not-found]
        from bs4 import BeautifulSoup  # type: ignore[import-not-found]

        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        converter = html2text.HTML2Text()
        converter.ignore_links = False
        converter.body_width = 0
        return converter.handle(str(soup)).strip()
    except ImportError:
        parser = _FallbackHTMLToText()
        parser.feed(html)
        return parser.text()


async def fetch_url_markdown(
    url: str,
    *,
    http_client: httpx.AsyncClient | None = None,
    max_redirects: int = 3,
    allow_loopback_for_test: bool = False,
) -> dict[str, Any]:
    """Fetch a URL safely (checking DNS before each redirect hop) and convert HTML to Markdown."""
    current = url.strip()
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(follow_redirects=False, timeout=10.0)
    try:
        for _ in range(max_redirects + 1):
            if not allow_loopback_for_test:
                validate_public_url(current)
            resp = await client.get(current, follow_redirects=False, timeout=10.0)
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("location")
                if not loc:
                    break
                current = urljoin(current, loc)
                continue
            if resp.status_code >= 400:
                raise ValueError(f"HTTP {resp.status_code} fetching URL")
            if len(resp.content) > MAX_SCRAPE_BYTES:
                raise ValueError(f"Response exceeds {MAX_SCRAPE_BYTES} bytes limit")
            ctype = resp.headers.get("content-type", "").lower()
            text = resp.text
            md = (
                html_to_markdown(text) if "html" in ctype or "<html" in text[:200].lower() else text
            )
            return {"url": current, "markdown": md, "bytes": len(resp.content)}
        raise ValueError("Too many redirects")
    finally:
        if owns_client:
            await client.aclose()
