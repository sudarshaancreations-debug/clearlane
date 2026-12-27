"""Offline tests for Workspaces, CJK decoding, stale vector cleanup, hybrid RAG, and thread fork."""

from __future__ import annotations

from backend.doc_parser import chunk_text, detect_and_decode


def test_cjk_encoding_detection_and_chunking() -> None:
    sample = "测试中文文档 Clearlane RAG 引擎。"
    raw_gb = sample.encode("gb18030")
    decoded, enc = detect_and_decode(raw_gb)
    assert "Clearlane" in decoded
    assert enc in ("gb18030", "gbk", "gb2312", "cp936")

    chunks = chunk_text("word " * 400, chunk_size=300, chunk_overlap=50)
    assert len(chunks) >= 4


def test_workspace_rag_stale_vector_cleanup_pin_fork_and_rating(test_client) -> None:
    ws = test_client.post(
        "/api/workspaces",
        json={"name": "Research Lab", "system_prompt": "Be precise."},
    ).json()
    ws_id = ws["id"]

    # Upload v1 document
    up1 = test_client.post(
        f"/api/workspaces/{ws_id}/upload",
        files={"file": ("notes.txt", b"Alpha beta gamma vector content.", "text/plain")},
    )
    assert up1.status_code == 201
    doc_id = up1.json()["id"]

    # Pin doc
    pin_res = test_client.patch(f"/api/workspaces/{ws_id}/documents/{doc_id}/pin?pinned=true")
    assert pin_res.status_code == 200
    assert pin_res.json()["pinned"] == 1

    # Hybrid search finds citation
    hits = test_client.post(
        f"/api/workspaces/{ws_id}/search",
        json={"query": "Alpha beta", "top_k": 3},
    ).json()
    assert len(hits) >= 1
    assert hits[0]["filename"] == "notes.txt"

    # Re-upload same filename -> stale chunks replaced cleanly
    up2 = test_client.post(
        f"/api/workspaces/{ws_id}/upload",
        files={"file": ("notes.txt", b"Completely new delta epsilon content.", "text/plain")},
    )
    assert up2.status_code == 201
    hits_after = test_client.post(
        f"/api/workspaces/{ws_id}/search",
        json={"query": "Alpha beta", "top_k": 3},
    ).json()
    assert all("Alpha beta" not in h["content"] for h in hits_after)

    # Compact vector store
    cmp_res = test_client.post("/api/rag/compact")
    assert cmp_res.status_code == 200
    assert cmp_res.json()["ok"] is True

    # Delete doc removes chunks
    del_res = test_client.delete(f"/api/workspaces/{ws_id}/documents/{doc_id}")
    # Note: doc_id changed on re-upload; fetch current doc id
    docs = test_client.get(f"/api/workspaces/{ws_id}/documents").json()
    assert len(docs) == 1
    del_res = test_client.delete(f"/api/workspaces/{ws_id}/documents/{docs[0]['id']}")
    assert del_res.status_code == 200
    assert del_res.json()["deleted"] is True

    # Thread fork + message rating
    sess = test_client.post("/api/chat/sessions", json={"title": "Original"}).json()
    db = test_client.app.state.services["db"]
    db.execute(
        "INSERT INTO chat_messages (id, session_id, role, content, created_at) "
        "VALUES ('m1', ?, 'user', 'Hello', '2026-01-01T00:00:00Z')",
        (sess["id"],),
    )
    rate_res = test_client.post("/api/chat/messages/m1/rate", json={"rating": 1})
    assert rate_res.status_code == 200
    assert rate_res.json()["rating"] == 1

    forked = test_client.post(
        f"/api/chat/sessions/{sess['id']}/fork",
        json={"up_to_message_id": "m1"},
    )
    assert forked.status_code == 201
    assert forked.json()["is_forked_from"] == sess["id"]
