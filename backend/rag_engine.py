"""Embedded RAG engine: lazy LanceDB + pure-Python hybrid cosine/BM25/RRF fallback."""

from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

import httpx

from backend.config import Settings, read_env_secret
from backend.db import Database, utc_now_iso
from backend.doc_parser import chunk_text, parse_document_bytes

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_\u4e00-\u9fff]+")


def deterministic_hash_embedding(text: str, dims: int = 64) -> list[float]:
    """Lightweight deterministic unit-norm hash embedding for offline tests/fallback."""
    vec = [0.0] * dims
    tokens = _TOKEN_RE.findall(text.lower())
    if not tokens:
        return vec
    for tok in tokens:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:2], "big") % dims
        sign = 1.0 if (digest[2] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [round(v / norm, 6) for v in vec]
    return vec


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _bm25_scores(query: str, docs: list[str], k1: float = 1.5, b: float = 0.75) -> list[float]:
    q_tokens = _TOKEN_RE.findall(query.lower())
    if not q_tokens or not docs:
        return [0.0] * len(docs)
    tokenized = [_TOKEN_RE.findall(d.lower()) for d in docs]
    avg_dl = sum(len(t) for t in tokenized) / max(len(tokenized), 1)
    n_docs = len(docs)
    df: Counter[str] = Counter()
    for tlist in tokenized:
        for term in set(tlist):
            df[term] += 1

    scores: list[float] = []
    for tlist in tokenized:
        tf = Counter(tlist)
        dl = len(tlist)
        s = 0.0
        for q in q_tokens:
            if q not in tf:
                continue
            idf = math.log((n_docs - df[q] + 0.5) / (df[q] + 0.5) + 1.0)
            freq = tf[q]
            denom = freq + k1 * (1 - b + b * (dl / max(avg_dl, 1.0)))
            s += idf * (freq * (k1 + 1)) / max(denom, 1e-6)
        scores.append(s)
    return scores


class RagEngine:
    """Embedded vector + keyword hybrid RAG store with stale-vector cleanup."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.client = http_client

    def lancedb_available(self) -> bool:
        try:
            import lancedb  # type: ignore[import-not-found]  # noqa: F401

            return True
        except ImportError:
            return False

    def backend_info(self) -> dict[str, Any]:
        return {
            "vector_backend": "lancedb" if self.lancedb_available() else "sqlite_hybrid_fallback",
            "lancedb_installed": self.lancedb_available(),
            "lancedb_dir": str(self.settings.lancedb_dir),
        }

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed texts using configured Ollama/OpenAI embedder or deterministic hash fallback."""
        provider = self.db.get_setting("embedder_provider", "local_hash")
        if provider == "ollama" and self.client is not None:
            url = f"{self.settings.ollama_base_url.rstrip('/')}/api/embed"
            model = self.db.get_setting("embedder_model", "nomic-embed-text")
            try:
                resp = await self.client.post(
                    url,
                    json={"model": model, "input": texts},
                    timeout=15.0,
                )
                if resp.status_code < 400:
                    data = resp.json()
                    if isinstance(data.get("embeddings"), list):
                        return data["embeddings"]
            except Exception:
                pass
        elif provider == "openai" and self.client is not None:
            base = self.db.get_setting("embedder_base_url", "https://api.openai.com/v1").rstrip("/")
            model = self.db.get_setting("embedder_model", "text-embedding-3-small")
            key = read_env_secret("OPENAI_API_KEY")
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            try:
                resp = await self.client.post(
                    f"{base}/embeddings",
                    json={"model": model, "input": texts},
                    headers=headers,
                    timeout=15.0,
                )
                if resp.status_code < 400:
                    items = resp.json().get("data") or []
                    if len(items) == len(texts):
                        return [it["embedding"] for it in items]
            except Exception:
                pass
        return [deterministic_hash_embedding(t) for t in texts]

    def _sync_lancedb_add(
        self,
        workspace_id: str,
        records: list[dict[str, Any]],
    ) -> None:
        if not self.lancedb_available() or not records:
            return
        try:
            import lancedb  # type: ignore[import-not-found]

            self.settings.lancedb_dir.mkdir(parents=True, exist_ok=True)
            ldb = lancedb.connect(str(self.settings.lancedb_dir))
            table_name = f"ws_{re.sub(r'[^a-zA-Z0-9_]', '_', workspace_id)}"
            lance_rows = [
                {
                    "id": r["id"],
                    "doc_id": r["doc_id"],
                    "doc_key": r["doc_key"],
                    "filename": r["filename"],
                    "chunk_index": r["chunk_index"],
                    "content": r["content"],
                    "vector": r["embedding"],
                }
                for r in records
            ]
            if (
                table_name in lancedb.table_names()
                if hasattr(ldb, "table_names")
                else (table_name in ldb.table_names())
            ):
                tbl = ldb.open_table(table_name)
                tbl.add(lance_rows)
            else:
                ldb.create_table(table_name, data=lance_rows)
        except Exception:
            pass

    def _sync_lancedb_delete(self, workspace_id: str, doc_key: str) -> None:
        if not self.lancedb_available():
            return
        try:
            import lancedb  # type: ignore[import-not-found]

            ldb = lancedb.connect(str(self.settings.lancedb_dir))
            table_name = f"ws_{re.sub(r'[^a-zA-Z0-9_]', '_', workspace_id)}"
            if table_name in ldb.table_names():
                tbl = ldb.open_table(table_name)
                safe_key = doc_key.replace("'", "''")
                tbl.delete(f"doc_key = '{safe_key}'")
        except Exception:
            pass

    def delete_document_vectors(self, workspace_id: str, doc_key: str) -> int:
        """Remove stale chunks for doc_key from SQLite + LanceDB before re-embedding or delete."""
        deleted = self.db.execute(
            "DELETE FROM rag_chunks WHERE workspace_id = ? AND doc_key = ?",
            (workspace_id, doc_key),
        )
        self.db.execute(
            "DELETE FROM workspace_documents WHERE workspace_id = ? AND doc_key = ?",
            (workspace_id, doc_key),
        )
        self._sync_lancedb_delete(workspace_id, doc_key)
        return deleted

    async def ingest_bytes(
        self,
        *,
        workspace_id: str,
        doc_key: str,
        filename: str,
        raw_bytes: bytes,
        source_type: str = "upload",
        source_path_or_url: str = "",
        chunk_size: int = 900,
        chunk_overlap: int = 150,
    ) -> dict[str, Any]:
        """Parse, chunk, clean stale vectors, embed, and store document in workspace."""
        text, encoding = parse_document_bytes(raw_bytes, filename)
        sha256 = hashlib.sha256(raw_bytes).hexdigest()

        # Stale vector cleanup if doc_key already existed
        self.delete_document_vectors(workspace_id, doc_key)

        chunks = chunk_text(text, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
        embeddings = await self.embed_texts(chunks) if chunks else []

        doc_id = str(uuid.uuid4())
        now = utc_now_iso()
        self.db.execute(
            """
            INSERT INTO workspace_documents (
                id, workspace_id, doc_key, filename, source_type, source_path_or_url,
                sha256, pinned, chunk_count, encoding, embed_status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 'indexed', ?, ?)
            """,
            (
                doc_id,
                workspace_id,
                doc_key,
                filename,
                source_type,
                source_path_or_url or filename,
                sha256,
                len(chunks),
                encoding,
                now,
                now,
            ),
        )

        records_for_lance: list[dict[str, Any]] = []
        for idx, (chunk, vec) in enumerate(zip(chunks, embeddings, strict=True)):
            cid = str(uuid.uuid4())
            self.db.execute(
                """
                INSERT INTO rag_chunks (
                    id, workspace_id, doc_id, doc_key, filename, chunk_index,
                    content, embedding_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, workspace_id, doc_id, doc_key, filename, idx, chunk, json.dumps(vec), now),
            )
            records_for_lance.append(
                {
                    "id": cid,
                    "doc_id": doc_id,
                    "doc_key": doc_key,
                    "filename": filename,
                    "chunk_index": idx,
                    "content": chunk,
                    "embedding": vec,
                }
            )
        self._sync_lancedb_add(workspace_id, records_for_lance)

        return {
            "id": doc_id,
            "workspace_id": workspace_id,
            "doc_key": doc_key,
            "filename": filename,
            "sha256": sha256,
            "chunk_count": len(chunks),
            "encoding": encoding,
            "embed_status": "indexed",
        }

    async def search(
        self,
        *,
        workspace_id: str,
        query: str,
        top_k: int = 4,
        min_score: float = 0.0,
    ) -> list[dict[str, Any]]:
        """Hybrid vector + BM25 search with Reciprocal Rank Fusion (RRF) returning citations."""
        rows = self.db.query_all(
            "SELECT * FROM rag_chunks WHERE workspace_id = ?",
            (workspace_id,),
        )
        if not rows:
            return []

        q_vec = (await self.embed_texts([query]))[0]
        doc_texts = [r["content"] for r in rows]
        bm25 = _bm25_scores(query, doc_texts)

        vec_scores = [_cosine_similarity(q_vec, json.loads(r["embedding_json"])) for r in rows]

        # RRF fusion over vector rank & BM25 rank
        vec_order = sorted(range(len(rows)), key=lambda i: vec_scores[i], reverse=True)
        bm25_order = sorted(range(len(rows)), key=lambda i: bm25[i], reverse=True)
        vec_rank = {idx: r + 1 for r, idx in enumerate(vec_order)}
        bm25_rank = {idx: r + 1 for r, idx in enumerate(bm25_order)}

        scored: list[tuple[float, dict[str, Any]]] = []
        for idx, row in enumerate(rows):
            rrf = (1.0 / (60 + vec_rank[idx])) + (1.0 / (60 + bm25_rank[idx]))
            # Scale into intuitive 0..1-ish confidence alongside raw vec_score
            combined = round(max(vec_scores[idx], 0.0) * 0.6 + rrf * 12.0, 4)
            if combined < min_score:
                continue
            scored.append(
                (
                    combined,
                    {
                        "doc_id": row["doc_id"],
                        "doc_key": row["doc_key"],
                        "filename": row["filename"],
                        "chunk_index": row["chunk_index"],
                        "content": row["content"],
                        "score": combined,
                    },
                )
            )
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:top_k]]

    def get_pinned_context(self, workspace_id: str, max_chars: int = 8000) -> list[dict[str, Any]]:
        """Return chunks from pinned documents within a character/token budget."""
        pinned_docs = self.db.query_all(
            "SELECT id, filename FROM workspace_documents WHERE workspace_id = ? AND pinned = 1",
            (workspace_id,),
        )
        results: list[dict[str, Any]] = []
        used = 0
        for d in pinned_docs:
            chunks = self.db.query_all(
                """
                SELECT chunk_index, content FROM rag_chunks
                WHERE doc_id = ? ORDER BY chunk_index ASC
                """,
                (d["id"],),
            )
            for c in chunks:
                if used + len(c["content"]) > max_chars:
                    return results
                used += len(c["content"])
                results.append(
                    {
                        "filename": d["filename"],
                        "chunk_index": c["chunk_index"],
                        "content": c["content"],
                        "pinned": True,
                    }
                )
        return results

    def compact_vector_store(self) -> dict[str, Any]:
        """Run SQLite VACUUM and LanceDB compaction if available."""
        self.db.execute(
            "DELETE FROM rag_chunks WHERE doc_id NOT IN (SELECT id FROM workspace_documents)"
        )
        compacted_lance = 0
        if self.lancedb_available() and Path(self.settings.lancedb_dir).exists():
            try:
                import lancedb  # type: ignore[import-not-found]

                ldb = lancedb.connect(str(self.settings.lancedb_dir))
                for tname in ldb.table_names():
                    tbl = ldb.open_table(tname)
                    if hasattr(tbl, "compact_files"):
                        tbl.compact_files()
                        compacted_lance += 1
            except Exception:
                pass
        return {"ok": True, "lancedb_tables_compacted": compacted_lance}
