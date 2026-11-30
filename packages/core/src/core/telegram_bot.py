"""The Telegram bot's token and name, typed by the administrator (ADR-0096).

One row of `app_settings` under `KEY`: the token encrypted with `core.secret_box`
(as the AI key, ADR-0080), its hint, and the bot's name and id as Telegram
reported them when the token was saved. The environment (`BOT_TOKEN`,
`BOT_USERNAME`) is the fallback, so an empty table keeps a stand exactly as it
was before the section existed.

Everything that talks to Telegram reads the token here: the API (Mini App launch
signatures, links in access codes), the worker (reminders and notices) and,
through the API, the bot process itself. A replaced token reaches each of them
within `CACHE_TTL_S` — no deploy, no restart by hand.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from . import secret_box
from .config import Settings
from .models import AppSetting

KEY = "telegram.bot"

#: How long a process trusts what it read. The API drops its copy on every
#: change it makes; the worker and the bot see a change within this time.
CACHE_TTL_S = 30.0

Source = Literal["admin", "env"]


@dataclass(frozen=True)
class BotCredentials:
    """The token in effect and where it came from. `source is None` — no bot."""

    #: Out of `repr`: error reporters print local variables of a failing frame.
    token: str = field(repr=False)
    username: str
    source: Source | None
    #: The bot's id as Telegram reported it — known for a token typed in the
    #: cabinet; the Mini App launch is then checked by Telegram's own signature.
    bot_id: int | None = None


@dataclass(frozen=True)
class StoredBot:
    """The bot typed in the cabinet, as the cabinet may show it."""

    #: `None` — the row is there but cannot be read (encrypted under another key).
    token: str | None = field(repr=False)
    hint: str
    username: str
    bot_id: int | None
    updated_at: datetime | None
    updated_by: uuid.UUID | None


@dataclass(frozen=True)
class _Row:
    """A copy of the row: an ORM object would expire with its session."""

    value: dict[str, Any]
    updated_at: datetime | None
    updated_by: uuid.UUID | None


_cache: tuple[float, _Row | None] | None = None


def clear_cache() -> None:
    global _cache
    _cache = None


async def _row(session: AsyncSession) -> _Row | None:
    global _cache
    now = time.monotonic()
    if _cache is not None and now - _cache[0] < CACHE_TTL_S:
        return _cache[1]
    found = await session.get(AppSetting, KEY)
    row = (
        _Row(value=dict(found.value), updated_at=found.updated_at, updated_by=found.updated_by)
        if found is not None
        else None
    )
    _cache = (now, row)
    return row


def _stored(row: _Row | None, settings: Settings) -> StoredBot | None:
    if row is None:
        return None
    value: dict[str, Any] = dict(row.value)
    ciphertext = value.get("ciphertext")
    if not isinstance(ciphertext, str):
        return None
    try:
        token = secret_box.decrypt(settings, ciphertext)
    except secret_box.BadEncryptionKey:
        # A malformed SETTINGS_ENCRYPTION_KEY must not take the bot down: the
        # stored token reads as unreadable and the environment works on.
        token = None
    bot_id = value.get("bot_id")
    return StoredBot(
        token=token,
        hint=str(value.get("hint", "")),
        username=str(value.get("username", "")),
        bot_id=bot_id if isinstance(bot_id, int) else None,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


async def stored(session: AsyncSession, settings: Settings) -> StoredBot | None:
    return _stored(await _row(session), settings)


async def credentials(session: AsyncSession, settings: Settings) -> BotCredentials:
    """The cabinet first, the environment as the fallback."""

    own = _stored(await _row(session), settings)
    if own is not None and own.token:
        return BotCredentials(
            token=own.token, username=own.username, source="admin", bot_id=own.bot_id
        )
    if settings.bot_token:
        return BotCredentials(
            token=settings.bot_token, username=settings.bot_username.lstrip("@"), source="env"
        )
    return BotCredentials(token="", username="", source=None)


async def save(
    session: AsyncSession,
    settings: Settings,
    token: str,
    *,
    username: str,
    bot_id: int,
    by: uuid.UUID | None,
) -> str:
    """Store the token encrypted; return the hint the cabinet will show."""

    value = token.strip()
    shown = secret_box.hint(value)
    payload: dict[str, Any] = {
        "ciphertext": secret_box.encrypt(settings, value),
        "hint": shown,
        "username": username.lstrip("@"),
        "bot_id": bot_id,
        "saved_at": datetime.now(UTC).isoformat(),
    }
    row = await session.get(AppSetting, KEY)
    if row is None:
        session.add(AppSetting(key=KEY, value=payload, updated_by=by))
    else:
        row.value = payload
        row.updated_by = by
    await session.flush()
    clear_cache()
    return shown


async def remove(session: AsyncSession) -> bool:
    row = await session.get(AppSetting, KEY)
    if row is None:
        return False
    await session.delete(row)
    await session.flush()
    clear_cache()
    return True
