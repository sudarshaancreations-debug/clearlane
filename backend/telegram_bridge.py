"""Optional Telegram Bot Bridge (off by default, strict chat ID allowlist)."""

from __future__ import annotations

from typing import Any

import httpx

from backend.config import Settings, read_env_secret
from backend.db import Database
from backend.router_engine import RouterEngine


def parse_allowed_chat_ids(raw: str) -> set[str]:
    return {part.strip() for part in (raw or "").split(",") if part.strip()}


class TelegramBridge:
    """Stateless-friendly Telegram webhook/poll handler with strict chat ID allowlist."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        router_engine: RouterEngine,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.router_engine = router_engine
        self.client = http_client

    def is_enabled(self) -> bool:
        tok = self.settings.telegram_bot_token or read_env_secret("TELEGRAM_BOT_TOKEN")
        allowed = parse_allowed_chat_ids(self.settings.telegram_allowed_chat_ids)
        return bool(tok and allowed)

    async def handle_update(self, update: dict[str, Any]) -> dict[str, Any]:
        """Process an incoming Telegram update only if chat_id is in TELEGRAM_ALLOWED_CHAT_IDS."""
        tok = self.settings.telegram_bot_token or read_env_secret("TELEGRAM_BOT_TOKEN")
        allowed = parse_allowed_chat_ids(self.settings.telegram_allowed_chat_ids)
        if not tok or not allowed:
            return {"ok": False, "ignored": True, "reason": "telegram_bridge_disabled"}

        msg = update.get("message") or {}
        chat_id = str((msg.get("chat") or {}).get("id", "")).strip()
        text = str(msg.get("text", "")).strip()

        if not chat_id or chat_id not in allowed:
            return {"ok": False, "ignored": True, "reason": "unauthorized_chat_id"}

        if not text:
            return {"ok": True, "ignored": True, "reason": "empty_text"}

        data, lane_id, _, _, _ = await self.router_engine.route_chat_completion(
            body={"model": "auto", "messages": [{"role": "user", "content": text}]}
        )
        reply = (data.get("choices") or [{}])[0].get("message", {}).get(
            "content", ""
        ) or "(empty response)"

        if self.client is not None:
            await self.client.post(
                f"https://api.telegram.org/bot{tok}/sendMessage",
                json={"chat_id": chat_id, "text": reply[:4000]},
                timeout=10.0,
            )
        return {"ok": True, "chat_id": chat_id, "lane_id": lane_id, "reply": reply}
