"""The Telegram bot in the cabinet: check a token, store it, report on it (ADR-0096).

A token is saved only after Telegram confirmed it (`getMe`): the cabinet must
not accept a typo that silences reminders for every family. The bot's name is
taken from the same answer — the administrator never types it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from core import secret_box
from core import telegram_bot as stored_bot
from core.config import Settings
from core.repositories import audit as audit_repo
from core.repositories import users as users_repo

from ..deps.auth import CurrentUser
from ..errors import ApiError, ErrorCode
from ..schemas_telegram_bot import BotHealth, TelegramBotView

TELEGRAM_API = "https://api.telegram.org"

#: `123456789:AA…` — the bot's id, a colon and a secret (BotFather's format).
#: Checked before the request: anything else would only cost a round trip and
#: could put arbitrary text into the address.
TOKEN_PATTERN = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{30,64}$")

#: More updates waiting than this — nobody is taking them (the same bound as
#: the uptime monitor's, `infra/scripts/uptime_check.py`).
PENDING_UPDATES_MAX = 100


@dataclass(frozen=True)
class BotIdentity:
    bot_id: int
    username: str


class TelegramUnavailable(Exception):
    """Telegram did not answer: neither yes nor no about the token."""


def _client() -> httpx.AsyncClient:
    """A seam for tests: they replace it with a client on a mock transport."""

    return httpx.AsyncClient(timeout=10.0)


async def _call(token: str, method: str) -> dict[str, Any] | None:
    """`result` of a Bot API method; `None` — Telegram refused the token."""

    try:
        async with _client() as client:
            response = await client.get(f"{TELEGRAM_API}/bot{token}/{method}")
    except httpx.HTTPError as error:
        # The address carries the token: the error text never leaves this frame.
        raise TelegramUnavailable(type(error).__name__) from None
    if response.status_code in (401, 404):
        return None
    try:
        body = response.json()
    except ValueError:
        raise TelegramUnavailable(f"HTTP {response.status_code}") from None
    if response.status_code != 200 or not isinstance(body, dict) or body.get("ok") is not True:
        raise TelegramUnavailable(f"HTTP {response.status_code}")
    result = body.get("result")
    return result if isinstance(result, dict) else {}


async def identify(token: str) -> BotIdentity | None:
    """Who the token belongs to; `None` — Telegram does not know it."""

    me = await _call(token, "getMe")
    if me is None:
        return None
    bot_id, username = me.get("id"), me.get("username")
    if not isinstance(bot_id, int) or not isinstance(username, str) or not me.get("is_bot"):
        raise TelegramUnavailable("getMe without a bot")
    return BotIdentity(bot_id=bot_id, username=username)


async def view(session: AsyncSession, settings: Settings) -> TelegramBotView:
    own = await stored_bot.stored(session, settings)
    effective = await stored_bot.credentials(session, settings)
    updated_by_name = None
    if own is not None and own.updated_by is not None:
        author = await users_repo.get(session, own.updated_by)
        updated_by_name = author.full_name if author is not None else None
    return TelegramBotView(
        source=effective.source,
        username=effective.username or None,
        stored=own is not None,
        stored_unreadable=own is not None and own.token is None,
        hint=own.hint if own is not None else None,
        updated_at=own.updated_at if own is not None else None,
        updated_by_name=updated_by_name,
        env_configured=bool(settings.bot_token),
    )


async def _audit(
    session: AsyncSession,
    *,
    actor: CurrentUser,
    action: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    ip: str | None,
) -> None:
    await audit_repo.write_audit_log(
        session,
        user_id=actor.id,
        action=action,
        entity="app_settings",
        before=before,
        after=after,
        ip=ip,
    )


def _shown(bot: stored_bot.StoredBot | None) -> dict[str, Any] | None:
    """What the journal keeps of a token: the bot's name and the last characters."""

    if bot is None:
        return None
    return {"key": stored_bot.KEY, "username": bot.username, "hint": bot.hint}


async def replace(
    session: AsyncSession, settings: Settings, *, actor: CurrentUser, token: str, ip: str | None
) -> None:
    token = token.strip()
    if not TOKEN_PATTERN.fullmatch(token):
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            "Это не похоже на токен бота. BotFather выдаёт его в виде "
            "«123456789:AA…» — скопируйте строку целиком.",
            details={"field": "token"},
        )
    try:
        identity = await identify(token)
    except TelegramUnavailable as error:
        raise ApiError(
            ErrorCode.CONFLICT,
            "Telegram сейчас не отвечает, токен не проверен и не сохранён. "
            "Попробуйте через минуту.",
            details={"reason": "telegram_unavailable"},
        ) from error
    if identity is None:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            "Telegram не знает такого токена. Возможно, его отозвали в BotFather "
            "или скопировали не целиком.",
            details={"field": "token"},
        )

    previous = await stored_bot.stored(session, settings)
    try:
        await stored_bot.save(
            session,
            settings,
            token,
            username=identity.username,
            bot_id=identity.bot_id,
            by=actor.id,
        )
    except secret_box.BadEncryptionKey as error:
        raise ApiError(
            ErrorCode.CONFLICT,
            "Токен нельзя сохранить: ключ шифрования на сервере задан неверно. "
            "Его исправляет тот, кто обслуживает сервер.",
        ) from error
    await _audit(
        session,
        actor=actor,
        action="telegram_bot_replaced",
        before=_shown(previous),
        after=_shown(await stored_bot.stored(session, settings)),
        ip=ip,
    )


async def remove(
    session: AsyncSession, settings: Settings, *, actor: CurrentUser, ip: str | None
) -> bool:
    previous = await stored_bot.stored(session, settings)
    if not await stored_bot.remove(session):
        return False
    await _audit(
        session,
        actor=actor,
        action="telegram_bot_removed",
        before=_shown(previous),
        after=None,
        ip=ip,
    )
    return True


async def health(session: AsyncSession, settings: Settings) -> BotHealth:
    """For the uptime monitor: is the bot in effect alive and taking updates.

    The monitor used to call Telegram with its own copy of the token, and a
    token replaced in the cabinet left it checking the old bot. Asking the
    server checks the bot that actually runs.
    """

    effective = await stored_bot.credentials(session, settings)
    if effective.source is None:
        return BotHealth(configured=False)
    try:
        me = await identify(effective.token)
        hook = await _call(effective.token, "getWebhookInfo") if me is not None else None
    except TelegramUnavailable as error:
        return BotHealth(configured=True, source=effective.source, error=str(error))
    if me is None or hook is None:
        return BotHealth(configured=True, source=effective.source, token_valid=False)
    pending = hook.get("pending_update_count", 0)
    return BotHealth(
        configured=True,
        source=effective.source,
        token_valid=True,
        username=me.username,
        webhook_set=bool(hook.get("url")),
        pending_updates=pending if isinstance(pending, int) else 0,
    )
