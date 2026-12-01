"""Announcements and their deliveries (ADR-0097)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import and_, exists, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ..announcements import (
    INTERVAL,
    LOCK_KEY,
    SCHEDULE_LATE_MAX,
    STAFF_BANNER_DAYS,
    Kind,
    Target,
    kind_of,
    schedule_hours_allow,
    target_of,
)
from ..languages import Language, effective
from ..models import Announcement, AnnouncementDelivery, ParentPatient, TelegramAccount, User
from ..models.enums import UserRole
from . import therapy as therapy_repo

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


async def audience(
    session: AsyncSession, kind: Kind = "important", target: Target = "families"
) -> dict[int, Language]:
    """Every live family chat and the language to write to it in.

    A chat that keeps two children is one recipient: one message per chat.
    A chat shared by two adults takes the language of the first one linked,
    as every other worker message does (`chat_languages`). Revoked links and
    switched-off accounts receive nothing; news skips the adults who turned
    news off. `on_therapy` keeps the chats of children whose therapy has not
    ended — the same condition the reminders use; `staff` has no chats.
    """

    if target == "staff":
        return {}

    query = (
        select(TelegramAccount.chat_id, User.language)
        .join(User, User.id == TelegramAccount.parent_id)
        .where(TelegramAccount.revoked_at.is_(None), User.is_active.is_(True))
        .order_by(TelegramAccount.linked_at, TelegramAccount.id)
    )
    if kind == "news":
        query = query.where(User.news_opt_out.is_(False))
    if target == "on_therapy":
        query = query.where(~therapy_repo.therapy_ended(TelegramAccount.patient_id))
    chats: dict[int, Language] = {}
    for chat_id, language in await session.execute(query):
        chats.setdefault(chat_id, effective(language))
    return chats


async def lock(session: AsyncSession) -> None:
    """Hold the start decision until the transaction ends (API and worker)."""

    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK_KEY})


async def create(
    session: AsyncSession,
    *,
    created_by: uuid.UUID,
    text_ru: str,
    text_uz: str | None,
    button_url: str | None,
    button_label_ru: str | None,
    button_label_uz: str | None,
    kind: Kind = "important",
    target: Target = "families",
    scheduled_for: datetime | None = None,
    recipients: dict[int, Language] | None = None,
) -> Announcement:
    """Write an announcement: started with `recipients`, or scheduled."""

    announcement = Announcement(
        created_by=created_by,
        text_ru=text_ru,
        text_uz=text_uz,
        button_url=button_url,
        button_label_ru=button_label_ru,
        button_label_uz=button_label_uz,
        kind=kind,
        audience=target,
        scheduled_for=scheduled_for,
        status="scheduled" if scheduled_for is not None else "sending",
    )
    session.add(announcement)
    await session.flush()
    if scheduled_for is None:
        await start(session, announcement, recipients or {})
    return announcement


async def start(
    session: AsyncSession, announcement: Announcement, recipients: dict[int, Language]
) -> None:
    """Take the recipients and begin: a delivery row per chat."""

    now = datetime.now(UTC)
    announcement.started_at = now
    announcement.status = "sending" if recipients else "done"
    announcement.finished_at = None if recipients else now
    session.add_all(
        AnnouncementDelivery(announcement_id=announcement.id, chat_id=chat_id, language=language)
        for chat_id, language in recipients.items()
    )
    await session.flush()


async def start_due(session: AsyncSession, now: datetime, tz: str) -> Announcement | None:
    """Start the earliest scheduled announcement whose time has come.

    Under the same lock and the same rules as sending at once: nothing while
    another one is going out, and `INTERVAL` after the last start. Recipients
    are taken now — the families of today, not of the day it was written.
    Outside the day's hours nothing starts (it waits for the morning), and one
    late by more than `SCHEDULE_LATE_MAX` is called off as `missed`.
    """

    await lock(session)
    await session.execute(
        update(Announcement)
        .where(
            Announcement.status == "scheduled",
            Announcement.scheduled_for < now - SCHEDULE_LATE_MAX,
        )
        .values(status="cancelled", stop_reason="missed", finished_at=now)
        .execution_options(synchronize_session=False)
    )
    if not schedule_hours_allow(now.astimezone(ZoneInfo(tz))):
        return None
    due = (
        select(Announcement)
        .where(Announcement.status == "scheduled", Announcement.scheduled_for <= now)
        .order_by(Announcement.scheduled_for, Announcement.created_at)
        .limit(1)
        .with_for_update()
    )
    # A staff banner reaches no chat: it waits for no family announcement.
    announcement = (await session.scalars(due.where(Announcement.audience == "staff"))).first()
    if announcement is None:
        if await sending(session):
            return None
        last = await latest(session)
        if last is not None and last.started_at is not None and last.started_at + INTERVAL > now:
            return None
        announcement = (await session.scalars(due.where(Announcement.audience != "staff"))).first()
    if announcement is None:
        return None
    await start(
        session,
        announcement,
        await audience(session, kind_of(announcement.kind), target_of(announcement.audience)),
    )
    return announcement


async def cancel(session: AsyncSession, announcement_id: uuid.UUID) -> bool:
    """Call off a scheduled announcement. False — it is not scheduled.

    Under the start lock: a cancel landing while the worker starts this very
    announcement waits for it and then finds it `sending` — never "cancelled"
    on the screen and sent to everyone anyway.
    """

    await lock(session)
    result = await session.execute(
        update(Announcement)
        .where(Announcement.id == announcement_id, Announcement.status == "scheduled")
        .values(status="cancelled", stop_reason="admin", finished_at=datetime.now(UTC))
    )
    return bool(getattr(result, "rowcount", 0))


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
    """The family announcement that began sending last.

    A staff banner reaches no chat and does not count against `INTERVAL`.
    """

    rows = await session.scalars(
        select(Announcement)
        .where(Announcement.started_at.is_not(None), Announcement.audience != "staff")
        .order_by(Announcement.started_at.desc())
        .limit(1)
    )
    return rows.first()


async def sending(session: AsyncSession) -> Sequence[Announcement]:
    rows = await session.scalars(
        select(Announcement)
        .where(Announcement.status == "sending")
        .order_by(Announcement.created_at)
    )
    return rows.all()


async def skip_gone(
    session: AsyncSession,
    announcement_id: uuid.UUID,
    kind: Kind = "important",
    target: Target = "families",
) -> int:
    """Pending chats that are no longer a live family chat get nothing.

    The list is taken when the announcement starts; a run resumed hours later
    must not write to a chat unlinked or an account switched off since — nor
    news to a chat whose adults turned news off since.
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
    if kind == "news":
        live = live.where(User.news_opt_out.is_(False))
    if target == "on_therapy":
        live = live.where(~therapy_repo.therapy_ended(TelegramAccount.patient_id))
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


#: How far back the Mini App lists the clinic's messages.
FAMILY_HISTORY: Final = timedelta(days=180)
FAMILY_LIST_MAX: Final = 30
#: Statuses a family sees: it went out, to everyone it was meant for.
FAMILY_STATUSES: Final = ("sending", "done")


def _meant_for(user: User) -> ColumnElement[bool]:
    """Announcements this adult is in the audience of.

    Staff banners never; `on_therapy` only while the adult has a child whose
    therapy goes on — a family whose therapy ended (sometimes for a grave
    reason) must not find "for families on therapy" in its list.
    """

    on_therapy = (
        select(ParentPatient.id)
        .where(
            ParentPatient.parent_id == user.id,
            ~therapy_repo.therapy_ended(ParentPatient.patient_id),
        )
        .exists()
    )
    return and_(
        Announcement.audience != "staff",
        or_(Announcement.audience != "on_therapy", on_therapy),
    )


async def for_family(session: AsyncSession, user: User, now: datetime) -> Sequence[Announcement]:
    """What the Mini App lists: announcements that went out, newest first.

    Stopped and cancelled ones are not there: the administrator called them
    off, and a family that got part of one sees it in the chat anyway. News is
    listed even to whoever turned news off — the switch is about Telegram
    pinging, the list pings nobody.
    """

    rows = await session.scalars(
        select(Announcement)
        .where(
            Announcement.status.in_(FAMILY_STATUSES),
            _meant_for(user),
            Announcement.started_at >= now - FAMILY_HISTORY,
        )
        .order_by(Announcement.started_at.desc(), Announcement.id.desc())
        .limit(FAMILY_LIST_MAX)
    )
    return rows.all()


async def unread_for(session: AsyncSession, user: User, now: datetime) -> int:
    """How many went out since the person last opened the list.

    Before the account existed nothing is unread: a family joining today is
    not greeted with last month's notices as news. News does not count for
    whoever turned it off.
    """

    since = max(
        (moment for moment in (user.announcements_seen_at, user.created_at) if moment),
        default=now - FAMILY_HISTORY,
    )
    since = max(since, now - FAMILY_HISTORY)
    query = select(func.count()).where(
        Announcement.status.in_(FAMILY_STATUSES),
        _meant_for(user),
        Announcement.started_at > since,
    )
    if user.news_opt_out:
        query = query.where(Announcement.kind == "important")
    return int(await session.scalar(query) or 0)


async def mark_seen(session: AsyncSession, user: User, now: datetime) -> None:
    await session.execute(
        update(User)
        .where(
            User.id == user.id,
            or_(User.announcements_seen_at.is_(None), User.announcements_seen_at < now),
        )
        .values(announcements_seen_at=now)
    )


STAFF_ROLES: Final = (UserRole.DOCTOR, UserRole.DIETITIAN, UserRole.ADMIN)


async def staff_count(session: AsyncSession) -> int:
    """How many people see a staff banner: active doctors, dietitians, administrators."""

    return int(
        await session.scalar(
            select(func.count())
            .select_from(User)
            .where(User.role.in_(STAFF_ROLES), User.is_active.is_(True))
        )
        or 0
    )


async def staff_banner(session: AsyncSession, user: User, now: datetime) -> Announcement | None:
    """The newest staff announcement this person has not closed, if still fresh.

    Closing it (`mark_seen`) closes every older one too: a banner is "what is
    new since you last looked", not an inbox.
    """

    since = now - timedelta(days=STAFF_BANNER_DAYS)
    if user.announcements_seen_at is not None and user.announcements_seen_at > since:
        since = user.announcements_seen_at
    rows = await session.scalars(
        select(Announcement)
        .where(
            Announcement.audience == "staff",
            Announcement.status == "done",
            Announcement.started_at > since,
        )
        .order_by(Announcement.started_at.desc())
        .limit(1)
    )
    return rows.first()


async def withdraw(session: AsyncSession, announcement_id: uuid.UUID) -> bool:
    """Take down a staff banner already shown. False — not a shown banner."""

    await lock(session)
    result = await session.execute(
        update(Announcement)
        .where(
            Announcement.id == announcement_id,
            Announcement.audience == "staff",
            Announcement.status == "done",
        )
        .values(status="stopped", stop_reason="admin", finished_at=datetime.now(UTC))
    )
    return bool(getattr(result, "rowcount", 0))
