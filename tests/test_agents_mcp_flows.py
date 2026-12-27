"""Offline tests for Agents, Smart Tool Selection, Surveys, MCP validation, and Flow DAGs."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from backend.agents import execute_builtin_tool, select_relevant_tools
from backend.mcp_manager import validate_stdio_command


def test_smart_tool_selection_and_sandboxed_file_read(test_client, tmp_path) -> None:
    selected, total = select_relevant_tools("search workspace pdf documents", max_tools=3)
    assert len(selected) == 3
    assert total >= 9
    assert any(t["name"] == "rag_search" for t in selected)

    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    db = test_client.app.state.services["db"]
    settings = test_client.app.state.services["settings"]
    rag = test_client.app.state.services["rag_engine"]

    import asyncio

    with pytest.raises(PermissionError):
        asyncio.run(
            execute_builtin_tool(
                "file_read_sandboxed",
                {"path": str(outside)},
                db=db,
                settings=settings,
                rag_engine=rag,
                workspace_id="default",
                privacy_mode=False,
            )
        )


def test_agent_survey_execution(test_client) -> None:
    with respx.mock(assert_all_called=False) as mock:
        mock.post("http://127.0.0.1:11434/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "tool": "survey_ask",
                                        "args": {
                                            "question": "Which format do you prefer?",
                                            "options": ["PDF", "Markdown"],
                                        },
                                    }
                                )
                            }
                        }
                    ]
                },
            )
        )
        res = test_client.post(
            "/api/agents/run",
            json={
                "query": "Ask me which export format I prefer",
                "lane_id": "ollama-local",
                "model_id": "llama3.2:latest",
                "pinned_tools": ["survey_ask"],
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert len(data["surveys"]) == 1
        assert data["surveys"][0]["question"] == "Which format do you prefer?"


def test_mcp_command_validation_and_flow_dag_ssrf_block(test_client) -> None:
    ok, warn = validate_stdio_command("npx", ["-y", "@modelcontextprotocol/server-memory"])
    assert ok is True
    assert warn is None

    ok_bad, warn_bad = validate_stdio_command("npx; rm -rf /", [])
    assert ok_bad is False
    assert "forbidden" in (warn_bad or "")

    bad_mcp = test_client.post(
        "/api/v1/mcp-servers",
        json={"name": "Bad", "transport": "stdio", "command": "bash | cat", "args": []},
    )
    assert bad_mcp.status_code == 400

    # Flow with SSRF http_call fails safely
    flow = test_client.post(
        "/api/flows",
        json={
            "name": "SSRF Flow",
            "nodes": [
                {
                    "id": "n1",
                    "type": "http_call",
                    "config": {"url": "http://127.0.0.1:18900/api/health"},
                },
                {"id": "n2", "type": "end", "config": {"output": "{{n1}}"}},
            ],
        },
    ).json()
    run_res = test_client.post(f"/api/flows/{flow['id']}/run", json={"input_vars": {}})
    assert run_res.status_code == 200
    assert run_res.json()["status"] == "failed"
    assert "SSRFBlockedError" in run_res.json()["output"]
