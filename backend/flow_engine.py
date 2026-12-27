"""Safe declarative JSON DAG Visual Flow Builder & Runner (zero eval/exec)."""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any

import httpx

from backend.config import Settings, is_loopback_url, read_env_secret
from backend.db import Database, utc_now_iso
from backend.rag_engine import RagEngine
from backend.scraper import validate_public_url
from backend.web_search import search_web

_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")


def _render_template(template: str, vars_ctx: dict[str, Any]) -> str:
    def _sub(match: re.Match[str]) -> str:
        key = match.group(1)
        return str(vars_ctx.get(key, ""))

    return _VAR_RE.sub(_sub, template)


def _eval_branch(op: str, left: str, right: str) -> bool:
    if op == "contains":
        return right.lower() in left.lower()
    if op == "equals":
        return left.strip() == right.strip()
    if op == "gt":
        try:
            return float(left) > float(right)
        except ValueError:
            return False
    if op == "regex":
        try:
            return bool(re.search(right, left, re.IGNORECASE))
        except re.error:
            return False
    return False


async def run_flow(
    *,
    db: Database,
    settings: Settings,
    rag_engine: RagEngine,
    flow_id: str,
    input_vars: dict[str, Any],
    http_client: httpx.AsyncClient,
    allow_loopback_http: bool = False,
) -> dict[str, Any]:
    """Execute a declarative JSON flow step-by-step without eval/exec."""
    flow = db.query_one("SELECT * FROM flows WHERE id = ?", (flow_id,))
    if not flow:
        raise KeyError(f"Flow '{flow_id}' not found")

    nodes = json.loads(flow.get("nodes_json") or "[]")
    vars_ctx: dict[str, Any] = dict(input_vars)
    trace: list[dict[str, Any]] = []
    start = time.perf_counter()
    status = "success"
    final_output: Any = None

    try:
        for node in nodes:
            ntype = str(node.get("type", ""))
            nid = str(node.get("id", ""))
            cfg = dict(node.get("config") or {})
            out_var = str(cfg.get("output_var", nid))

            if ntype == "start":
                trace.append({"node_id": nid, "type": ntype, "status": "ok"})
            elif ntype == "set_var":
                val = _render_template(str(cfg.get("value", "")), vars_ctx)
                vars_ctx[str(cfg.get("name", out_var))] = val
                trace.append({"node_id": nid, "type": ntype, "status": "ok"})
            elif ntype == "condition":
                left = _render_template(str(cfg.get("left", "")), vars_ctx)
                right = _render_template(str(cfg.get("right", "")), vars_ctx)
                op = str(cfg.get("op", "contains"))
                passed = _eval_branch(op, left, right)
                vars_ctx[out_var] = passed
                trace.append({"node_id": nid, "type": ntype, "passed": passed})
            elif ntype == "rag_search":
                q = _render_template(str(cfg.get("query", "{{input}}")), vars_ctx)
                ws = str(cfg.get("workspace_id", "default"))
                hits = await rag_engine.search(workspace_id=ws, query=q, top_k=4)
                vars_ctx[out_var] = json.dumps(hits)
                trace.append({"node_id": nid, "type": ntype, "hits": len(hits)})
            elif ntype == "web_search":
                q = _render_template(str(cfg.get("query", "{{input}}")), vars_ctx)
                priv = db.get_setting("privacy_mode", "false") == "true"
                hits = await search_web(
                    query=q,
                    settings=settings,
                    privacy_mode=priv,
                    http_client=http_client,
                )
                vars_ctx[out_var] = json.dumps(hits)
                trace.append({"node_id": nid, "type": ntype, "hits": len(hits)})
            elif ntype == "http_call":
                url = _render_template(str(cfg.get("url", "")), vars_ctx)
                if not (allow_loopback_http and is_loopback_url(url)):
                    validate_public_url(url)
                method = str(cfg.get("method", "GET")).upper()
                resp = await http_client.request(method, url, timeout=10.0)
                vars_ctx[out_var] = resp.text[:4000]
                trace.append({"node_id": nid, "type": ntype, "http_status": resp.status_code})
            elif ntype == "llm":
                prompt_text = _render_template(str(cfg.get("prompt", "{{input}}")), vars_ctx)
                lane_id = str(cfg.get("lane_id", "ollama-local"))
                lane = db.query_one("SELECT * FROM lanes WHERE id = ?", (lane_id,))
                if not lane:
                    raise ValueError(f"Flow LLM lane '{lane_id}' not found")
                headers = {"Content-Type": "application/json"}
                key = read_env_secret(lane.get("api_key_env_var"))
                if key:
                    headers["Authorization"] = f"Bearer {key}"
                resp = await http_client.post(
                    f"{lane['base_url'].rstrip('/')}/chat/completions",
                    json={
                        "model": cfg.get("model_id") or lane["model_id"],
                        "messages": [{"role": "user", "content": prompt_text}],
                        "stream": False,
                    },
                    headers=headers,
                    timeout=30.0,
                )
                if resp.status_code >= 400:
                    raise RuntimeError(f"Flow LLM HTTP {resp.status_code}")
                ans = (resp.json().get("choices") or [{}])[0].get("message", {}).get("content", "")
                vars_ctx[out_var] = ans
                trace.append({"node_id": nid, "type": ntype, "status": "ok"})
            elif ntype == "end":
                final_output = _render_template(str(cfg.get("output", "")), vars_ctx)
                trace.append({"node_id": nid, "type": ntype, "status": "ok"})
    except Exception as exc:
        status = "failed"
        final_output = f"{type(exc).__name__}: {exc}"

    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
    run_id = str(uuid.uuid4())
    db.execute(
        """
        INSERT INTO flow_runs (
            id, flow_id, status, input_json, output_json, trace_json, duration_ms, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            flow_id,
            status,
            json.dumps(input_vars),
            json.dumps({"output": final_output}),
            json.dumps(trace),
            duration_ms,
            utc_now_iso(),
        ),
    )
    return {
        "run_id": run_id,
        "flow_id": flow_id,
        "status": status,
        "output": final_output,
        "trace": trace,
        "duration_ms": duration_ms,
    }
