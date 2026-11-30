"""Schemas of the Telegram bot section and of the bot's own credentials (ADR-0096)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Source = Literal["admin", "env"]


class TelegramBotView(BaseModel):
    """What the administrator sees. The token itself never leaves the server."""

    #: Where the token in effect comes from: the cabinet, the server's
    #: environment, or nowhere (`None` — the stand has no bot).
    source: Source | None
    #: `@`-less name of the bot in effect, as Telegram reported it.
    username: str | None
    #: A token is typed in the cabinet.
    stored: bool
    #: …but cannot be read: encrypted under another key. The environment works on.
    stored_unreadable: bool
    hint: str | None
    updated_at: datetime | None
    updated_by_name: str | None
    #: The server's environment carries a token — what removing the cabinet's
    #: one falls back to.
    env_configured: bool


class TelegramBotTokenInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=200)


class BotCredentialsRead(BaseModel):
    """For the bot process only (service token, never through the proxy)."""

    token: str | None
    username: str | None
    source: Source | None


class BotHealth(BaseModel):
    """For the uptime monitor (`/health/bot`): no token, no chats."""

    configured: bool
    source: Source | None = None
    token_valid: bool | None = None
    username: str | None = None
    webhook_set: bool | None = None
    pending_updates: int | None = None
    #: Telegram did not answer: the class of the failure, never its text.
    error: str | None = None
