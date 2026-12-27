"""Pydantic Settings for Clearlane (loopback-only, env-only secrets)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import urlparse

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_SAFE_ENV_VAR_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_ALLOWED_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def is_loopback_url(url: str) -> bool:
    """Return True only when the URL targets a local loopback hostname."""
    try:
        parsed = urlparse(url)
        return (parsed.hostname or "").lower() in _ALLOWED_LOOPBACK_HOSTS
    except Exception:
        return False


def mask_secret_prefix(value: str | None) -> str | None:
    """Return a non-sensitive masked prefix for UI diagnostics, never the raw secret."""
    if not value:
        return None
    if len(value) <= 6:
        return "***"
    return f"{value[:4]}***"


def read_env_secret(env_var_name: str | None) -> str | None:
    """Safely read an optional secret from the environment by validated variable name."""
    if not env_var_name:
        return None
    if not _SAFE_ENV_VAR_RE.match(env_var_name):
        return None
    val = os.environ.get(env_var_name, "").strip()
    return val or None


class Settings(BaseSettings):
    """Application settings loaded from environment / .env with safe loopback defaults."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    host: str = Field(default="127.0.0.1")
    port: int = Field(default=18900, ge=1024, le=65535)
    db_path: Path = Field(default=Path("data/clearlane.db"))
    lancedb_dir: Path = Field(default=Path("data/lancedb"))
    uploads_dir: Path = Field(default=Path("data/uploads"))
    exports_dir: Path = Field(default=Path("data/exports"))
    audio_cache_dir: Path = Field(default=Path("data/audio_cache"))

    # Optional security tokens (never hardcoded, never logged)
    gateway_auth_token: str | None = Field(default=None)
    webhook_signing_secret: str | None = Field(default=None)
    webhook_replay_window_seconds: int = Field(default=300, ge=10, le=3600)

    # AnythingLLM companion settings
    anythingllm_base_url: str = Field(default="http://127.0.0.1:3001")
    anythingllm_api_key: str | None = Field(default=None)
    anythingllm_workspace_slug: str = Field(default="default")
    anythingllm_upload_endpoint: str = Field(default="/api/v1/document/upload")
    anythingllm_workspace_update_endpoint: str = Field(
        default="/api/v1/workspace/{slug}/update-embeddings"
    )

    # Optional upstream API keys & external OFM sidecar
    ofm_base_url: str = Field(default="http://127.0.0.1:18902/v1")
    ofm_api_key: str | None = Field(default=None)
    ollama_base_url: str = Field(default="http://127.0.0.1:11434")
    image_backend_url: str | None = Field(default=None)
    audio_backend_url: str | None = Field(default=None)
    brave_search_api_key: str | None = Field(default=None)

    # Optional multi-user RBAC & Telegram bridge (off by default)
    enable_multi_user: bool = Field(default=False)
    session_signing_secret: str | None = Field(default=None)
    telegram_bot_token: str | None = Field(default=None)
    telegram_allowed_chat_ids: str = Field(default="")
    daily_budget_usd: float = Field(default=5.0, ge=0.0, le=10000.0)

    # Resource & resilience tuning (16 GB MacBook Air friendly)
    max_sync_file_size_mb: int = Field(default=25, ge=1, le=250)
    default_lane_timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)
    default_circuit_cooldown_seconds: int = Field(default=30, ge=1, le=3600)
    circuit_failure_threshold: int = Field(default=3, ge=1, le=20)
    log_retention_days: int = Field(default=14, ge=1, le=365)
    max_in_memory_logs: int = Field(default=200, ge=20, le=2000)

    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://127.0.0.1:18900", "http://localhost:18900"]
    )
    frontend_dist_dir: Path = Field(default=Path("frontend/out"))

    @field_validator("host")
    @classmethod
    def validate_loopback_host(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if cleaned not in _ALLOWED_LOOPBACK_HOSTS:
            raise ValueError(
                f"Clearlane must bind strictly to loopback ({_ALLOWED_LOOPBACK_HOSTS}); got '{v}'."
            )
        return cleaned

    @field_validator("cors_origins")
    @classmethod
    def validate_cors_origins(cls, v: list[str]) -> list[str]:
        allowed = {"http://127.0.0.1:18900", "http://localhost:18900"}
        for origin in v:
            if origin not in allowed:
                raise ValueError(f"Disallowed CORS origin '{origin}'. Only {allowed} permitted.")
        return v

    def secret_presence(self) -> dict[str, dict[str, object]]:
        """Return boolean presence and masked prefixes for configured secrets."""
        env_keys = {
            "GATEWAY_AUTH_TOKEN": self.gateway_auth_token or read_env_secret("GATEWAY_AUTH_TOKEN"),
            "WEBHOOK_SIGNING_SECRET": (
                self.webhook_signing_secret or read_env_secret("WEBHOOK_SIGNING_SECRET")
            ),
            "ANYTHINGLLM_API_KEY": (
                self.anythingllm_api_key or read_env_secret("ANYTHINGLLM_API_KEY")
            ),
            "OPENAI_API_KEY": read_env_secret("OPENAI_API_KEY"),
            "OPENROUTER_API_KEY": read_env_secret("OPENROUTER_API_KEY"),
            "OFM_API_KEY": self.ofm_api_key or read_env_secret("OFM_API_KEY"),
            "BRAVE_SEARCH_API_KEY": (
                self.brave_search_api_key or read_env_secret("BRAVE_SEARCH_API_KEY")
            ),
            "TELEGRAM_BOT_TOKEN": (
                self.telegram_bot_token or read_env_secret("TELEGRAM_BOT_TOKEN")
            ),
        }
        return {
            name: {
                "configured": bool(val),
                "prefix": mask_secret_prefix(val),
            }
            for name, val in env_keys.items()
        }
