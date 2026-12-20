"""Offline security tests: secret redaction, bearer auth, loopback-only bind, and CORS."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.config import Settings


def test_secret_redaction_in_settings_api(make_test_app) -> None:
    raw_token = "tok_super_secret_value_abc"
    raw_whsec = "whsec_super_secret_webhook_xyz"
    raw_allm = "allm_super_secret_key_999"

    client = make_test_app(
        gateway_auth_token=raw_token,
        webhook_signing_secret=raw_whsec,
        anythingllm_api_key=raw_allm,
    )

    resp = client.get("/api/settings", headers={"Authorization": f"Bearer {raw_token}"})
    assert resp.status_code == 200
    text = resp.text
    assert raw_token not in text
    assert raw_whsec not in text
    assert raw_allm not in text

    secrets = resp.json()["secrets"]
    assert secrets["GATEWAY_AUTH_TOKEN"]["configured"] is True
    assert secrets["GATEWAY_AUTH_TOKEN"]["prefix"] == "tok_***"
    assert secrets["WEBHOOK_SIGNING_SECRET"]["configured"] is True
    assert secrets["ANYTHINGLLM_API_KEY"]["configured"] is True


def test_optional_gateway_bearer_auth_on_v1_endpoints(make_test_app) -> None:
    client = make_test_app(gateway_auth_token="secret-bearer-token")

    unauth = client.get("/v1/models")
    assert unauth.status_code == 401

    wrong = client.get("/v1/models", headers={"Authorization": "Bearer wrong-token"})
    assert wrong.status_code == 401

    ok = client.get("/v1/models", headers={"Authorization": "Bearer secret-bearer-token"})
    assert ok.status_code == 200


def test_loopback_only_bind_and_strict_cors() -> None:
    cfg = Settings()
    assert cfg.host == "127.0.0.1"
    assert cfg.port == 18900
    assert cfg.cors_origins == ["http://127.0.0.1:18900", "http://localhost:18900"]

    with pytest.raises(ValidationError):
        Settings(host="0.0.0.0")

    with pytest.raises(ValidationError):
        Settings(cors_origins=["https://evil.example.com"])


def test_static_route_path_traversal_rejected(tmp_path) -> None:
    from backend.main import _resolve_static_page

    dist_dir = tmp_path / "out"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text("<html>ok</html>", encoding="utf-8")
    outside = tmp_path / "secret.html"
    outside.write_text("secret", encoding="utf-8")

    assert _resolve_static_page(dist_dir, "") is not None
    assert _resolve_static_page(dist_dir, "../secret") is None
    assert _resolve_static_page(dist_dir, "../../etc/passwd") is None
