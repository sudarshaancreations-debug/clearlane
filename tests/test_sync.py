"""Offline tests for watchdog folder sync, SHA-256 deduplication, and path security."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from backend.sync_watcher import PathValidationError, validate_watch_path


def test_sha256_dedup_identical_copy_and_rehash_on_modify(
    make_test_app,
    temp_watch_dir: Path,
) -> None:
    with respx.mock(assert_all_called=False) as mock:
        upload_route = mock.post("http://127.0.0.1:3001/api/v1/document/upload").mock(
            return_value=httpx.Response(
                200,
                json={"documents": [{"location": "custom-documents/doc1.md"}]},
            )
        )
        mock.post("http://127.0.0.1:3001/api/v1/workspace/default/update-embeddings").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )

        client = make_test_app()
        folder_resp = client.post(
            "/api/sync/folders",
            json={"path": str(temp_watch_dir), "workspace_slug": "default"},
        )
        assert folder_resp.status_code == 201

        doc1 = temp_watch_dir / "notes.md"
        doc1.write_text("# AnythingRouter RAG Doc\nHello world.", encoding="utf-8")

        # First rescan uploads doc1
        r1 = client.post("/api/sync/rescan", json={"dry_run": False})
        assert r1.status_code == 200
        assert upload_route.call_count == 1

        # Add identical copy -> must be marked deduplicated without uploading
        doc_copy = temp_watch_dir / "notes_copy.md"
        doc_copy.write_text("# AnythingRouter RAG Doc\nHello world.", encoding="utf-8")
        r2 = client.post("/api/sync/rescan", json={"dry_run": False})
        assert r2.status_code == 200
        assert upload_route.call_count == 1

        files = client.get("/api/sync/files").json()
        by_path = {f["file_path"]: f for f in files}
        assert by_path[str(doc1.resolve())]["status"] == "synced"
        assert by_path[str(doc_copy.resolve())]["status"] == "deduplicated"

        # Modify doc1 -> new SHA-256 -> must re-upload
        doc1.write_text("# AnythingRouter RAG Doc\nUpdated content!", encoding="utf-8")
        r3 = client.post("/api/sync/rescan", json={"dry_run": False})
        assert r3.status_code == 200
        assert upload_route.call_count == 2


def test_path_traversal_symlink_escape_and_ignored_files_rejected(
    tmp_path: Path,
    temp_watch_dir: Path,
) -> None:
    outside_file = tmp_path / "secret.txt"
    outside_file.write_text("top secret", encoding="utf-8")

    # Direct traversal outside root
    traversal = temp_watch_dir / ".." / "secret.txt"
    with pytest.raises(PathValidationError):
        validate_watch_path(traversal, temp_watch_dir, 25 * 1024 * 1024)

    # Symlink escaping root
    symlink_path = temp_watch_dir / "escape.txt"
    symlink_path.symlink_to(outside_file)
    with pytest.raises(PathValidationError):
        validate_watch_path(symlink_path, temp_watch_dir, 25 * 1024 * 1024)

    # Hidden / temp / disallowed extensions
    ds_store = temp_watch_dir / ".DS_Store"
    ds_store.write_bytes(b"abc")
    with pytest.raises(PathValidationError):
        validate_watch_path(ds_store, temp_watch_dir, 25 * 1024 * 1024)

    tmp_file = temp_watch_dir / "draft.tmp"
    tmp_file.write_text("temp", encoding="utf-8")
    with pytest.raises(PathValidationError):
        validate_watch_path(tmp_file, temp_watch_dir, 25 * 1024 * 1024)

    exe_file = temp_watch_dir / "script.sh"
    exe_file.write_text("echo hi", encoding="utf-8")
    with pytest.raises(PathValidationError):
        validate_watch_path(exe_file, temp_watch_dir, 25 * 1024 * 1024)

    # File exceeding max size limit (25 MB) rejected
    oversized = temp_watch_dir / "huge.txt"
    oversized.write_bytes(b"a" * 1024)
    with pytest.raises(PathValidationError):
        validate_watch_path(oversized, temp_watch_dir, 512)


def test_partial_upload_pending_embed_resumes_without_reupload(
    make_test_app,
    temp_watch_dir: Path,
) -> None:
    with respx.mock(assert_all_called=False) as mock:
        upload_route = mock.post("http://127.0.0.1:3001/api/v1/document/upload").mock(
            return_value=httpx.Response(
                200,
                json={"documents": [{"location": "custom-documents/partial.md"}]},
            )
        )
        embed_route = mock.post(
            "http://127.0.0.1:3001/api/v1/workspace/default/update-embeddings"
        ).mock(
            side_effect=[
                httpx.Response(500, json={"error": "embed failed"}),
                httpx.Response(200, json={"ok": True}),
            ]
        )

        client = make_test_app()
        client.post(
            "/api/sync/folders",
            json={"path": str(temp_watch_dir), "workspace_slug": "default"},
        )

        doc = temp_watch_dir / "partial.md"
        doc.write_text("Partial upload recovery test", encoding="utf-8")

        # First pass: upload succeeds (1), update-embeddings fails (500) -> uploaded_pending_embed
        client.post("/api/sync/rescan", json={"dry_run": False})
        assert upload_route.call_count == 1
        assert embed_route.call_count == 1
        files = client.get("/api/sync/files").json()
        assert files[0]["status"] == "uploaded_pending_embed"
        assert files[0]["document_location"] == "custom-documents/partial.md"

        # Second pass: resumes directly at update-embeddings without re-uploading
        client.post("/api/sync/rescan", json={"dry_run": False})
        assert upload_route.call_count == 1
        assert embed_route.call_count == 2
        files_after = client.get("/api/sync/files").json()
        assert files_after[0]["status"] == "synced"
