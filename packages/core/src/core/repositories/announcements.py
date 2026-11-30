"""Announcements and their deliveries (ADR-0097)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..languages import Language, effective
from ..models import Announcement, AnnouncementDelivery, TelegramAccount, User

DELIVERY_STATUSES = ("pending", "delivered", "blocked", "failed", "skipped")


@dataclass(frozen=True, slots=True)
class Counts:
    pending: int = 0
    delivered: int = 0
    blocked: int = 0
    failed: int = 0
    skipped: int = 0

    @property
    def total(self) -> int:
        return self.pending + self.delivered + self.blocked + self.failed + self.skipped


async def audience(session: AsyncSession) -> dict[int, Language]:
    """Every live family chat and the language to write to it in.

    A chat that keeps two children is one recipient: one message per chat.
    A chat shared by two adults takes the language of the first one linked,
    as every other worker message does (`chat_languages`). Revoked links and
    switched-off accounts receive nothing.
    """

    rows = await session.execute(
        select(TelegramAccount.chat_id, User.language)
        .join(User, User.id == TelegramAccount.parent_id)
        .where(TelegramAccount.revoked_at.is_(None), User.is_active.is_(True))
        .order_by(TelegramAccount.linked_at, TelegramAccount.id)
    )
    chats: dict[int, Language] = {}
    for chat_id, language in rows:
        chats.setdefault(chat_id, effective(language))
    return chats


async def create(
    session: AsyncSession,
    *,
    created_by: uuid.UUID,
    text_ru: str,
    text_uz: str | None,
    button_url: str | None,
    button_label_ru: str | None,
    button_label_uz: str | None,
    recipients: dict[int, Language],
) -> Announcement:
    announcement = Announcement(
        created_by=created_by,
        text_ru=text_ru,
        text_uz=text_uz,
        button_url=button_url,
        button_label_ru=button_label_ru,
        button_label_uz=button_label_uz,
        status="sending" if recipients else "done",
        finished_at=None if recipients else datetime.now(UTC),
    )
    session.add(announcement)
    await session.flush()
    session.add_all(
        AnnouncementDelivery(announcement_id=announcement.id, chat_id=chat_id, language=language)
        for chat_id, language in recipients.items()
    )
    await session.flush()
    return announcement


async def get(session: AsyncSession, announcement_id: uuid.UUID) -> Announcement | None:
    return await session.get(Announcement, announcement_id)


async def page(
    session: AsyncSession, *, limit: int, offset: int
) -> tuple[Sequence[Announcement], int]:
    total = await session.scalar(select(func.count()).select_from(Announcement))
    items = await session.scalars(
        select(Announcement)
        .order_by(Announcement.created_at.desc(), Announcement.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return items.all(), int(total or 0)


async def counts(
    session: AsyncSession, announcement_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, Counts]:
    if not announcement_ids:
        return {}
    rows = await session.execute(
        select(
            AnnouncementDelivery.announcement_id,
            AnnouncementDelivery.status,
            func.count(),
        )
        .where(AnnouncementDelivery.announcement_id.in_(announcement_ids))
        .group_by(AnnouncementDelivery.announcement_id, AnnouncementDelivery.status)
    )
    raw: dict[uuid.UUID, dict[str, int]] = {}
    for announcement_id, status, count in rows:
        raw.setdefault(announcement_id, {})[status] = int(count)
    return {
        announcement_id: Counts(**raw.get(announcement_id, {}))
        for announcement_id in announcement_ids
    }


async def latest(session: AsyncSession) -> Announcement | None:
    rows = await session.scalars(
        select(Announcement).order_by(Announcement.created_at.desc()).limit(1)
    )
    return rows.first()


async def sending(session: AsyncSession) -> Sequence[Announcement]:
    rows = await session.scalars(
        select(Announcement)
        .where(Announcement.status == "sending")
        .order_by(Announcement.created_at)
    )
    return rows.all()


async def skip_gone(session: AsyncSession, announcement_id: uuid.UUID) -> int:
    """Pending chats that are no longer a live family chat get nothing.

    The list is taken when the announcement is written; a run resumed hours
    later must not write to a chat unlinked or an account switched off since.
    """

    live = (
        select(TelegramAccount.id)
        .join(User, User.id == TelegramAccount.parent_id)
        .where(
            TelegramAccount.chat_id == AnnouncementDelivery.chat_id,
            TelegramAccount.revoked_at.is_(None),
            User.is_active.is_(True),
        )
    )
    result = await session.execute(
        update(AnnouncementDelivery)
        .where(
            AnnouncementDelivery.announcement_id == announcement_id,
            AnnouncementDelivery.status == "pending",
            ~exists(live),
        )
        .values(status="skipped", sent_at=datetime.now(UTC))
        .execution_options(synchronize_session=False)
    )
    return int(getattr(result, "rowcount", 0) or 0)


async def claim_next(
    session: AsyncSession, announcement_id: uuid.UUID
) -> AnnouncementDelivery | None:
    """The next pending chat, locked until the transaction ends.

    `SKIP LOCKED`: two senders running at once take different chats instead
    of the same one twice.
    """

    rows = await session.scalars(
        select(AnnouncementDelivery)
        .where(
            AnnouncementDelivery.announcement_id == announcement_id,
            AnnouncementDelivery.status == "pending",
        )
        .order_by(AnnouncementDelivery.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    return rows.first()


async def has_pending(session: AsyncSession, announcement_id: uuid.UUID) -> bool:
    return bool(
        await session.scalar(
            select(
                exists().where(
                    AnnouncementDelivery.announcement_id == announcement_id,
                    AnnouncementDelivery.status == "pending",
                )
            )
        )
    )


async def delivered_in(session: AsyncSession, announcement_id: uuid.UUID, language: str) -> bool:
    """Telegram already took this announcement in this language at least once."""

    return bool(
        await session.scalar(
            select(
                exists().where(
                    AnnouncementDelivery.announcement_id == announcement_id,
                    AnnouncementDelivery.language == language,
                    AnnouncementDelivery.status == "delivered",
                )
            )
        )
    )


async def mark(
    session: AsyncSession,
    delivery_id: uuid.UUID,
    *,
    status: str,
    error: str | None = None,
) -> None:
    if status not in DELIVERY_STATUSES or status == "pending":
        raise ValueError(f"Unknown final delivery status: {status}")
    await session.execute(
        update(AnnouncementDelivery)
        .where(AnnouncementDelivery.id == delivery_id, AnnouncementDelivery.status == "pending")
        .values(status=status, error=error[:128] if error else None, sent_at=datetime.now(UTC))
    )


async def stop(session: AsyncSession, announcement_id: uuid.UUID, *, reason: str) -> bool:
    """Stop sending: the chats still pending get nothing. False — not sending."""

    result = await session.execute(
        update(Announcement)
        .where(Announcement.id == announcement_id, Announcement.status == "sending")
        .values(status="stopped", stop_reason=reason[:128], finished_at=datetime.now(UTC))
    )
    return bool(getattr(result, "rowcount", 0))


async def finish(session: AsyncSession, announcement_id: uuid.UUID) -> None:
    await session.execute(
        update(Announcement)
        .where(Announcement.id == announcement_id, Announcement.status == "sending")
        .values(status="done", finished_at=datetime.now(UTC))
    )
