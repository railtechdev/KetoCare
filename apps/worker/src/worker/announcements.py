"""Sending an announcement to every family chat (ADR-0097).

The delivery rows written by the API are the queue: each chat is taken under
a row lock and marked as soon as Telegram answers for it, so a worker
restarted halfway (a deploy, a crash) resumes with the chats still pending.
The one repeat left is a chat whose message Telegram took while the answer was
lost in transit. The job is queued right after the administrator presses
"send"; `resume_announcements` picks up whatever a lost job left behind.

A refusal of the MESSAGE (a bad button, say), not of a chat, is told apart by
language: until Telegram has taken the announcement in a language once, a 400
there stops the announcement instead of burning it chat by chat.

Telegram takes about 30 messages a second from a bot; we send 20 and wait as
long as it asks when it answers 429.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any, Final
from zoneinfo import ZoneInfo

import httpx
import structlog

from core import announcements as rules
from core.config import Settings
from core.db import get_sessionmaker
from core.languages import Language
from core.models import Announcement
from core.repositories import announcements as repo

from .reminders import buttons
from .reminders.telegram import TelegramSendError, effective_bot_token, send_message

logger = structlog.get_logger(__name__)

#: 20 a second — under Telegram's ~30, leaving room for the bot's own replies.
SEND_INTERVAL_S: Final = 0.05
#: How often the run re-checks that pending chats are still family chats.
RECHECK_EVERY: Final = 50
#: Telegram asked to wait more than this — stop; the cron resumes later.
RETRY_AFTER_MAX_S: Final = 60.0
RETRIES_ON_429: Final = 3
#: Held while one worker sends an announcement; refreshed on every message.
LOCK_TTL_S: Final = 300


def message(announcement: Announcement, language: str) -> tuple[str, dict[str, Any] | None]:
    """The text and the button for one chat, in its language.

    An Uzbek chat without an Uzbek text reads the Russian one — the API does
    not let that happen, but a row written by hand must not break the run.
    """

    use_uz = language == "uz" and bool(announcement.text_uz)
    written: Language = "uz" if use_uz else "ru"
    body = announcement.text_uz if use_uz and announcement.text_uz else announcement.text_ru
    text = rules.render(body, written, rules.kind_of(announcement.kind))
    if not announcement.button_url:
        return text, None
    label = (
        announcement.button_label_uz
        if use_uz and announcement.button_label_uz
        else announcement.button_label_ru
    )
    keyboard = {"inline_keyboard": [[{"text": label, "url": announcement.button_url}]]}
    return text, keyboard


async def send_announcement(ctx: dict[str, Any], announcement_id: str) -> int:
    """Send to every pending chat. Returns how many were delivered this run."""

    return await _run(ctx, uuid.UUID(announcement_id))


async def resume_announcements(ctx: dict[str, Any]) -> int:
    """Start a scheduled announcement whose time has come, and finish what a
    lost job left: every announcement still `sending`. Runs every minute."""

    await _start_due()
    async with get_sessionmaker()() as session:
        ids = [item.id for item in await repo.sending(session)]
    delivered = 0
    for announcement_id in ids:
        delivered += await _run(ctx, announcement_id)
    return delivered


async def _start_due() -> None:
    """A scheduled announcement whose time came takes its recipients now.

    Without a bot it waits: started, it would only wait the same way while its
    recipient list grew stale.
    """

    settings = Settings()  # type: ignore[call-arg]
    if not await effective_bot_token(settings):
        return
    async with get_sessionmaker()() as session:
        started = await repo.start_due(session, datetime.now(UTC), settings.tz)
        await session.commit()
    if started is not None:
        logger.info("announcement_started", announcement=str(started.id))


#: Release the lock only if it is still ours: a run that outlived its lock
#: must not drop the lock another run took since.
_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
end
return 0
"""


async def _run(ctx: dict[str, Any], announcement_id: uuid.UUID) -> int:
    redis = ctx.get("redis")
    key = f"announcement:{announcement_id}"
    owner = uuid.uuid4().hex
    if redis is not None and not await redis.set(key, owner, nx=True, ex=LOCK_TTL_S):
        # Another worker is on it.
        return 0
    try:
        return await _send_pending(announcement_id, redis=redis, key=key)
    finally:
        if redis is not None:
            await redis.eval(_RELEASE, 1, key, owner)


#: A 400 about the chat rather than the message: that chat fails, the rest go on.
_CHAT_REFUSALS: Final = (
    "chat not found",
    "peer_id_invalid",
    "user not found",
    "chat_id is empty",
    "user is deactivated",
    "bot can't initiate",
)


async def _send_pending(announcement_id: uuid.UUID, *, redis: Any, key: str) -> int:
    settings = Settings()  # type: ignore[call-arg]
    token = await effective_bot_token(settings)
    if not token:
        # The bot was removed after the announcement was written: wait for one.
        logger.warning("announcement_without_bot", announcement=str(announcement_id))
        return 0
    quiet = buttons.quiet(datetime.now(ZoneInfo(settings.tz)))
    delivered = 0
    sent = 0
    sessionmaker = get_sessionmaker()

    async with httpx.AsyncClient(timeout=10.0) as client:
        while True:
            async with sessionmaker() as session:
                announcement = await repo.get(session, announcement_id)
                if announcement is None or announcement.status != "sending":
                    return delivered
                if sent % RECHECK_EVERY == 0:
                    await repo.skip_gone(
                        session,
                        announcement_id,
                        rules.kind_of(announcement.kind),
                        rules.target_of(announcement.audience),
                    )
                delivery = await repo.claim_next(session, announcement_id)
                if delivery is None:
                    if not await repo.has_pending(session, announcement_id):
                        await repo.finish(session, announcement_id)
                        logger.info("announcement_sent", announcement=str(announcement_id))
                    # Otherwise another run holds the rest; it finishes them.
                    await session.commit()
                    return delivered
                text, keyboard = message(announcement, delivery.language)
                outcome = await _deliver(
                    client,
                    token=token,
                    chat_id=delivery.chat_id,
                    text=text,
                    keyboard=keyboard,
                    quiet=quiet,
                )
                if outcome is None:
                    # Telegram or the network is down: leave the rest pending
                    # for the cron rather than mark them failed.
                    await session.commit()
                    return delivered
                status, error = outcome
                if (
                    status == "failed"
                    and not _about_the_chat(error)
                    and not await repo.delivered_in(session, announcement_id, delivery.language)
                ):
                    await repo.stop(session, announcement_id, reason=error or "rejected")
                    await session.commit()
                    logger.warning("announcement_rejected", announcement=str(announcement_id))
                    return delivered
                await repo.mark(session, delivery.id, status=status, error=error)
                await session.commit()
            sent += 1
            if status == "delivered":
                delivered += 1
            if redis is not None:
                await redis.expire(key, LOCK_TTL_S)
            await asyncio.sleep(SEND_INTERVAL_S)


def _about_the_chat(error: str | None) -> bool:
    text = (error or "").lower()
    return any(marker in text for marker in _CHAT_REFUSALS)


async def _deliver(
    client: httpx.AsyncClient,
    *,
    token: str,
    chat_id: int,
    text: str,
    keyboard: dict[str, Any] | None,
    quiet: bool,
) -> tuple[str, str | None] | None:
    """`(status, error)` for the chat, or None — stop and try later."""

    for _ in range(RETRIES_ON_429 + 1):
        try:
            await send_message(
                client,
                token=token,
                chat_id=chat_id,
                text=text,
                reply_markup=keyboard,
                disable_notification=quiet,
            )
            return "delivered", None
        except TelegramSendError as exc:
            if exc.status == 429:
                wait = exc.retry_after or 1.0
                if wait > RETRY_AFTER_MAX_S:
                    return None
                await asyncio.sleep(wait)
                continue
            if exc.status == 403:
                # Blocked the bot or left Telegram: the person's decision.
                return "blocked", str(exc)
            if exc.status is not None and exc.status >= 500:
                return None
            return "failed", str(exc)
        except httpx.HTTPError as exc:
            logger.warning("announcement_network_error", reason=type(exc).__name__)
            return None
    return None
