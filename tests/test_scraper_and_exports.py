"""Offline tests for SSRF-safe web scraper, web search Privacy Mode, and chat exports."""

from __future__ import annotations

import pytest

from backend.scraper import SSRFBlockedError, validate_public_url


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://127.0.0.1:18900/api/health",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/admin",
        "http://192.168.1.1/",
        "file:///etc/passwd",
        "ftp://example.com/file",
    ],
)
def test_ssrf_blocks_private_loopback_metadata_and_unsafe_schemes(bad_url: str) -> None:
    with pytest.raises(SSRFBlockedError):
        validate_public_url(bad_url)


def test_scrape_endpoint_rejects_ssrf_and_web_search_respects_privacy(test_client) -> None:
    res = test_client.post(
        "/api/workspaces/default/scrape",
        json={"urls": ["http://127.0.0.1:18900/api/health"]},
    )
    assert res.status_code == 400

    search_blocked = test_client.post(
        "/api/search/web",
        json={"query": "clearlane", "privacy_mode": True, "allow_web_search_in_privacy": False},
    )
    assert search_blocked.status_code == 403


def test_chat_exports_md_json_csv_rating_and_pdf(test_client) -> None:
    sess = test_client.post("/api/chat/sessions", json={"title": "Export Test"}).json()
    sid = sess["id"]
    db = test_client.app.state.services["db"]
    db.execute(
        "INSERT INTO chat_messages (id, session_id, role, content, rating, created_at) "
        "VALUES ('m_exp', ?, 'assistant', 'Exported answer', 1, '2026-01-01T00:00:00Z')",
        (sid,),
    )

    csv_res = test_client.get(f"/api/chat/sessions/{sid}/export?format=csv")
    assert csv_res.status_code == 200
    assert "rating" in csv_res.text
    assert "Exported answer" in csv_res.text

    md_res = test_client.get(f"/api/chat/sessions/{sid}/export?format=md")
    assert md_res.status_code == 200
    assert "[Thumbs Up]" in md_res.text

    pdf_res = test_client.get(f"/api/chat/sessions/{sid}/export?format=pdf")
    assert pdf_res.status_code == 200
    assert pdf_res.content.startswith(b"%PDF-")
