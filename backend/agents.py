"""AI Agent tool registry, Smart Tool Selection, Agent Surveys, and bounded execution loop."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from pathlib import Path
from typing import Any

import httpx

from backend.config import Settings, read_env_secret
from backend.db import Database
from backend.memories import add_memory, list_memories
from backend.rag_engine import RagEngine
from backend.scraper import fetch_url_markdown
from backend.web_search import search_web

BUILTIN_TOOLS: list[dict[str, Any]] = [
    {
        "name": "rag_search",
        "description": "Search indexed workspace documents and pinned files using hybrid RAG.",
        "keywords": ["doc", "file", "pdf", "rag", "workspace", "search", "citation", "note"],
        "parameters": {"query": "string", "top_k": "integer"},
    },
    {
        "name": "web_search",
        "description": "Search the live web (disabled in strict Privacy Mode).",
        "keywords": ["web", "internet", "news", "latest", "online", "search", "url"],
        "parameters": {"query": "string"},
    },
    {
        "name": "web_fetch_ssrf_safe",
        "description": "Fetch and read a public web page as Markdown (SSRF-protected).",
        "keywords": ["http", "https", "url", "fetch", "scrape", "read", "page", "link"],
        "parameters": {"url": "string"},
    },
    {
        "name": "memory_save",
        "description": "Save a persistent preference or fact into workspace or global memory.",
        "keywords": ["remember", "memory", "save", "preference", "fact", "store"],
        "parameters": {"content": "string", "global_scope": "boolean"},
    },
    {
        "name": "memory_list",
        "description": "List active global and workspace memories.",
        "keywords": ["memory", "memories", "recall", "remembered", "list"],
        "parameters": {},
    },
    {
        "name": "workspace_list_docs",
        "description": "List documents indexed in the current workspace.",
        "keywords": ["document", "documents", "list", "files", "indexed", "pinned"],
        "parameters": {},
    },
    {
        "name": "file_read_sandboxed",
        "description": "Read a text file strictly inside user-approved watched folders.",
        "keywords": ["read", "file", "folder", "local", "path", "open"],
        "parameters": {"path": "string"},
    },
    {
        "name": "file_export",
        "description": "Write an export file (md/txt/json) safely into data/exports/.",
        "keywords": ["export", "save", "report", "markdown", "write", "download"],
        "parameters": {"filename": "string", "content": "string"},
    },
    {
        "name": "survey_ask",
        "description": "Ask the user a structured multiple-choice survey question in /chat.",
        "keywords": ["ask", "clarify", "survey", "choose", "option", "question", "prefer"],
        "parameters": {"question": "string", "options": "array"},
    },
]


def select_relevant_tools(
    query: str,
    *,
    pinned_tools: list[str] | None = None,
    extra_tools: list[dict[str, Any]] | None = None,
    max_tools: int = 4,
) -> tuple[list[dict[str, Any]], int]:
    """Rank and select only the most relevant tools to save prompt tokens."""
    catalog = [*BUILTIN_TOOLS, *(extra_tools or [])]
    pinned = set(pinned_tools or [])
    q_tokens = set(re.findall(r"[a-zA-Z0-9_]+", query.lower()))

    scored: list[tuple[int, dict[str, Any]]] = []
    for tool in catalog:
        score = 100 if tool["name"] in pinned else 0
        kws = set(tool.get("keywords", []))
        score += len(q_tokens & kws) * 10
        if any(k in query.lower() for k in kws):
            score += 3
        scored.append((score, tool))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    selected = [t for _, t in scored[:max_tools]]
    return selected, len(catalog)


def _read_sandboxed_file(db: Database, raw_path: str) -> str:
    target = Path(raw_path).expanduser().resolve(strict=False)
    folders = db.query_all("SELECT path FROM watched_folders WHERE enabled = 1")
    for f in folders:
        root = Path(f["path"]).expanduser().resolve(strict=False)
        if target.is_relative_to(root) and target.is_file():
            return target.read_text(encoding="utf-8", errors="replace")[:16000]
    raise PermissionError(f"Access denied: '{raw_path}' is outside approved watched folders.")


def _write_safe_export(settings: Settings, filename: str, content: str) -> str:
    exports_root = settings.exports_dir.resolve(strict=False)
    exports_root.mkdir(parents=True, exist_ok=True)
    safe_name = Path(filename).name
    if not safe_name or safe_name.startswith("."):
        safe_name = f"export-{uuid.uuid4().hex[:8]}.md"
    target = (exports_root / safe_name).resolve(strict=False)
    if not target.is_relative_to(exports_root):
        raise PermissionError("Export path escapes data/exports/")
    target.write_text(content, encoding="utf-8")
    return str(target)


async def execute_builtin_tool(
    name: str,
    args: dict[str, Any],
    *,
    db: Database,
    settings: Settings,
    rag_engine: RagEngine,
    workspace_id: str,
    privacy_mode: bool,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Execute a built-in agent tool safely with strict sandboxing."""
    if name == "rag_search":
        hits = await rag_engine.search(
            workspace_id=workspace_id,
            query=str(args.get("query", "")),
            top_k=int(args.get("top_k", 4)),
        )
        return {"ok": True, "results": hits}

    if name == "web_search":
        hits = await search_web(
            query=str(args.get("query", "")),
            settings=settings,
            privacy_mode=privacy_mode,
            http_client=http_client,
        )
        return {"ok": True, "results": hits}

    if name == "web_fetch_ssrf_safe":
        if privacy_mode:
            raise PermissionError("web_fetch blocked while Privacy Mode is active.")
        res = await fetch_url_markdown(str(args.get("url", "")), http_client=http_client)
        return {"ok": True, "url": res["url"], "markdown": res["markdown"][:6000]}

    if name == "memory_save":
        scope_ws = None if args.get("global_scope") else workspace_id
        mem = add_memory(db, content=str(args.get("content", "")), workspace_id=scope_ws)
        return {"ok": True, "memory": mem}

    if name == "memory_list":
        return {"ok": True, "memories": list_memories(db, workspace_id=workspace_id)}

    if name == "workspace_list_docs":
        docs = db.query_all(
            "SELECT id, filename, pinned, chunk_count, created_at FROM workspace_documents "
            "WHERE workspace_id = ?",
            (workspace_id,),
        )
        return {"ok": True, "documents": docs}

    if name == "file_read_sandboxed":
        text = _read_sandboxed_file(db, str(args.get("path", "")))
        return {"ok": True, "content": text}

    if name == "file_export":
        out_path = _write_safe_export(
            settings,
            str(args.get("filename", "report.md")),
            str(args.get("content", "")),
        )
        return {"ok": True, "exported_path": out_path}

    if name == "survey_ask":
        return {
            "ok": True,
            "survey": {
                "id": str(uuid.uuid4()),
                "question": str(args.get("question", "")),
                "options": list(args.get("options") or []),
            },
        }

    raise KeyError(f"Unknown tool '{name}'")


async def run_agent_loop(
    *,
    query: str,
    db: Database,
    settings: Settings,
    rag_engine: RagEngine,
    workspace_id: str,
    lane: dict[str, Any],
    model_id: str,
    privacy_mode: bool,
    http_client: httpx.AsyncClient,
    max_steps: int = 6,
    pinned_tools: list[str] | None = None,
) -> dict[str, Any]:
    """Run a bounded agent tool-call loop with Smart Tool Selection."""
    if privacy_mode and lane.get("is_public_free_pool"):
        raise PermissionError("Privacy Mode blocks Public Free Pool lanes for agent execution.")

    selected_tools, total_tools = select_relevant_tools(query, pinned_tools=pinned_tools)
    tool_names = [t["name"] for t in selected_tools]
    tools_desc = "\n".join(
        f"- {t['name']}: {t['description']} args={t['parameters']}" for t in selected_tools
    )

    messages: list[dict[str, str]] = [
        {
            "role": "system",
            "content": (
                "You are a helpful Clearlane Agent. You may call ONE tool by replying ONLY with "
                'JSON: {"tool": "<name>", "args": {...}}. When finished, reply normally.\n'
                f"Available tools ({len(selected_tools)}/{total_tools} loaded):\n{tools_desc}"
            ),
        },
        {"role": "user", "content": query},
    ]

    headers = {"Content-Type": "application/json"}
    api_key = read_env_secret(lane.get("api_key_env_var"))
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    url = f"{lane['base_url'].rstrip('/')}/chat/completions"

    trace: list[dict[str, Any]] = []
    final_answer = ""
    surveys: list[dict[str, Any]] = []

    for _step in range(max_steps):
        resp = await http_client.post(
            url,
            json={"model": model_id, "messages": messages, "stream": False},
            headers=headers,
            timeout=30.0,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Agent LLM HTTP {resp.status_code}")

        content = (
            (resp.json().get("choices") or [{}])[0].get("message", {}).get("content", "").strip()
        )
        tool_call: dict[str, Any] | None = None
        if content.startswith("{") and '"tool"' in content:
            try:
                parsed = json.loads(content)
                if isinstance(parsed, dict) and parsed.get("tool") in tool_names:
                    tool_call = parsed
            except json.JSONDecodeError:
                tool_call = None

        if not tool_call:
            final_answer = content
            break

        tname = str(tool_call["tool"])
        targs = dict(tool_call.get("args") or {})
        try:
            res = await asyncio.wait_for(
                execute_builtin_tool(
                    tname,
                    targs,
                    db=db,
                    settings=settings,
                    rag_engine=rag_engine,
                    workspace_id=workspace_id,
                    privacy_mode=privacy_mode,
                    http_client=http_client,
                ),
                timeout=15.0,
            )
            if "survey" in res:
                surveys.append(res["survey"])
        except Exception as exc:
            res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        trace.append({"tool": tname, "args": targs, "result": res})
        messages.append({"role": "assistant", "content": content})
        messages.append({"role": "user", "content": f"Tool result ({tname}): {json.dumps(res)}"})

        if tname == "survey_ask" and res.get("ok"):
            final_answer = res["survey"]["question"]
            break

    return {
        "answer": final_answer or "Agent completed tool steps.",
        "tools_loaded": len(selected_tools),
        "tools_total": total_tools,
        "selected_tool_names": tool_names,
        "tool_trace": trace,
        "surveys": surveys,
    }
