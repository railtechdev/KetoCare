"""Announcements to families (ADR-0097): check a draft, send it, show the result.

The administrator writes; the worker sends (`send_announcement`). Here the
rules that keep a broadcast to every family from becoming a mistake that
cannot be taken back: a text in every language somebody reads, a button
only to our stand or to Telegram, one announcement at a time, an explicit
"yes" to wording that reads like medical advice.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from core import announcements as rules
from core import telegram_bot
from core.config import Settings
from core.languages import Language
from core.models import Announcement
from core.repositories import announcements as repo
from core.repositories import audit as audit_repo
from core.repositories import users as users_repo
from core.textguard import assistant_guard

from .. import after_commit
from ..deps.auth import CurrentUser
from ..errors import ApiError, ErrorCode
from ..schemas_announcements import (
    AnnouncementCheck,
    AnnouncementCounts,
    AnnouncementDraft,
    AnnouncementInput,
    AnnouncementPage,
    AnnouncementStatus,
    AnnouncementView,
    AnnouncementWarning,
    Audience,
)

TASK = "send_announcement"

_WARNINGS: dict[assistant_guard.Kind, AnnouncementWarning] = {
    assistant_guard.Kind.DOSING: "dosing",
    assistant_guard.Kind.THERAPY_CHANGE: "therapy_change",
    assistant_guard.Kind.SYMPTOM_READING: "symptom_reading",
    assistant_guard.Kind.DIAGNOSIS: "diagnosis",
}


def _now() -> datetime:
    return datetime.now(UTC)


async def audience(
    session: AsyncSession, settings: Settings, kind: rules.Kind = "important"
) -> Audience:
    chats = await repo.audience(session, kind)
    return await _audience(session, settings, chats, kind)


async def _audience(
    session: AsyncSession, settings: Settings, chats: dict[int, Language], kind: rules.Kind
) -> Audience:
    uz = sum(1 for language in chats.values() if language == "uz")
    opted_out = len(await repo.audience(session)) - len(chats) if kind == "news" else 0
    bot = await telegram_bot.credentials(session, settings)
    in_progress = bool(await repo.sending(session))
    last = await repo.latest(session)
    next_allowed = (
        last.started_at + rules.INTERVAL if last is not None and last.started_at else None
    )
    return Audience(
        kind=kind,
        total=len(chats),
        ru=len(chats) - uz,
        uz=uz,
        opted_out=max(opted_out, 0),
        bot_connected=bool(bot.token),
        sending=in_progress,
        next_allowed_at=next_allowed if next_allowed and next_allowed > _now() else None,
    )


def _clean(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


def _normalized(draft: AnnouncementDraft) -> AnnouncementDraft:
    url = _clean(draft.button_url)
    return AnnouncementDraft(
        text_ru=draft.text_ru.strip(),
        text_uz=_clean(draft.text_uz),
        button_url=url,
        button_label_ru=_clean(draft.button_label_ru) if url else None,
        button_label_uz=_clean(draft.button_label_uz) if url else None,
        kind=draft.kind,
        scheduled_for=draft.scheduled_for,
    )


def _validate(draft: AnnouncementDraft, settings: Settings, chats: dict[int, Language]) -> None:
    def invalid(field: str, message: str) -> ApiError:
        return ApiError(ErrorCode.VALIDATION_ERROR, message, details={"field": field})

    if draft.scheduled_for is not None:
        now = _now()
        if draft.scheduled_for < now + rules.SCHEDULE_AHEAD_MIN:
            raise invalid(
                "scheduled_for",
                "Это время уже прошло или наступит через минуту. Чтобы отправить сейчас, "
                "уберите время отправки.",
            )
        if draft.scheduled_for > now + rules.SCHEDULE_AHEAD_MAX:
            raise invalid("scheduled_for", "Запланировать можно не дальше чем на 30 дней вперёд.")
        local = draft.scheduled_for.astimezone(ZoneInfo(settings.tz))
        if not rules.schedule_hours_allow(local):
            raise invalid(
                "scheduled_for",
                f"Объявления уходят с {rules.SCHEDULE_FROM:%H:%M} до {rules.SCHEDULE_TO:%H:%M}: "
                "ночью сообщение от клиники будит семью, а не помогает ей.",
            )
    if not draft.text_ru:
        raise invalid("text_ru", "Напишите текст объявления на русском.")
    uz_readers = sum(1 for language in chats.values() if language == "uz")
    if uz_readers and not draft.text_uz:
        raise invalid(
            "text_uz",
            f"Семей, выбравших узбекский язык: {uz_readers}. Им нужен текст на узбекском — "
            "русский они могут не прочитать.",
        )
    for field, value in (("text_ru", draft.text_ru), ("text_uz", draft.text_uz)):
        foreign = rules.foreign_links(value or "", settings)
        if foreign:
            raise invalid(
                field,
                "В тексте есть ссылки, которые Telegram сделает кликабельными: "
                + ", ".join(foreign[:3])
                + ". Ссылки в объявлении — только на адреса системы или на бота и канал "
                "в Telegram (t.me), по https.",
            )
    if draft.button_url is None:
        return
    if not rules.link_allowed(draft.button_url, settings):
        raise invalid(
            "button_url",
            "Кнопка может вести только на адреса системы или на бота и канал в Telegram "
            "(t.me/имя), и только по https.",
        )
    if not draft.button_label_ru:
        raise invalid("button_label_ru", "Напишите надпись на кнопке.")
    if draft.text_uz and not draft.button_label_uz:
        raise invalid("button_label_uz", "Напишите надпись на кнопке по-узбекски.")


def _warnings(draft: AnnouncementDraft) -> list[AnnouncementWarning]:
    verdict = assistant_guard.check(draft.text_ru)
    warning = _WARNINGS.get(verdict.kind) if verdict.kind else None
    return [warning] if warning else []


async def check(
    session: AsyncSession, settings: Settings, draft: AnnouncementDraft
) -> AnnouncementCheck:
    """What sending this draft would do: who receives it, what they read, what is odd."""

    draft = _normalized(draft)
    chats = await repo.audience(session, draft.kind)
    _validate(draft, settings, chats)
    return AnnouncementCheck(
        audience=await _audience(session, settings, chats, draft.kind),
        warnings=_warnings(draft),
        preview_ru=rules.render(draft.text_ru, "ru", draft.kind),
        preview_uz=rules.render(draft.text_uz, "uz", draft.kind) if draft.text_uz else None,
    )


async def send(
    session: AsyncSession,
    settings: Settings,
    *,
    actor: CurrentUser,
    body: AnnouncementInput,
    ip: str | None,
) -> Announcement:
    """Record the announcement and its deliveries; the worker sends after commit.

    A scheduled one is recorded without deliveries: its recipients are taken
    when its time comes (`repo.start_due`), by the worker.
    """

    await repo.lock(session)
    draft = _normalized(body)
    chats = await repo.audience(session, draft.kind)
    _validate(draft, settings, chats)
    scheduled = draft.scheduled_for is not None

    def conflict(reason: str, message: str, **details: object) -> ApiError:
        return ApiError(ErrorCode.CONFLICT, message, details={"reason": reason, **details})

    if not (await telegram_bot.credentials(session, settings)).token:
        raise conflict(
            "no_bot",
            "Telegram-бот не подключён — отправлять не через кого. "
            "Подключите его в разделе «Интеграции».",
        )
    if not chats and not scheduled:
        raise conflict(
            "no_recipients",
            "Все семьи отключили новости — отправлять некому. Важное объявление получат все."
            if draft.kind == "news" and await repo.audience(session)
            else "Ни одна семья ещё не подключила Telegram.",
        )
    if not scheduled and await repo.sending(session):
        raise conflict(
            "sending", "Предыдущее объявление ещё отправляется. Дождитесь, пока оно уйдёт всем."
        )
    last = await repo.latest(session)
    if (
        not scheduled
        and last is not None
        and last.started_at is not None
        and last.started_at + rules.INTERVAL > _now()
    ):
        next_at = last.started_at + rules.INTERVAL
        raise conflict(
            "too_soon",
            "Объявления уходят не чаще одного раза в пять минут: частые сообщения "
            "заставляют семьи выключать бота, а с ним и напоминания.",
            next_at=next_at.isoformat(),
        )
    warnings = _warnings(draft)
    if warnings and not body.acknowledged_warnings:
        raise conflict(
            "medical_wording",
            "Текст похож на медицинский совет. Проверьте его и подтвердите отправку.",
            warnings=warnings,
        )

    announcement = await repo.create(
        session,
        created_by=actor.id,
        text_ru=draft.text_ru,
        text_uz=draft.text_uz,
        button_url=draft.button_url,
        button_label_ru=draft.button_label_ru,
        button_label_uz=draft.button_label_uz,
        kind=draft.kind,
        scheduled_for=draft.scheduled_for,
        recipients=None if scheduled else chats,
    )
    uz = sum(1 for language in chats.values() if language == "uz")
    # Two literals, not one expression: the audit filter test reads them.
    action = "announcement_sent"
    if scheduled:
        action = "announcement_scheduled"
    await audit_repo.write_audit_log(
        session,
        user_id=actor.id,
        action=action,
        entity="announcements",
        entity_id=announcement.id,
        ip=ip,
        after={
            "kind": draft.kind,
            "text_ru": draft.text_ru,
            "text_uz": draft.text_uz,
            "button_url": draft.button_url,
            "scheduled_for": draft.scheduled_for.isoformat() if draft.scheduled_for else None,
            # Scheduled: how many it would reach today; the count is taken again
            # when it starts.
            "recipients": len(chats),
            "recipients_ru": len(chats) - uz,
            "recipients_uz": uz,
            "warnings": warnings,
        },
    )
    if not scheduled:
        after_commit.defer(session, TASK, str(announcement.id))
    return announcement


async def page(session: AsyncSession, *, limit: int, offset: int) -> AnnouncementPage:
    items, total = await repo.page(session, limit=limit, offset=offset)
    return AnnouncementPage(items=await views(session, items), total=total)


async def views(session: AsyncSession, items: Sequence[Announcement]) -> list[AnnouncementView]:
    counts = await repo.counts(session, [item.id for item in items])
    names: dict[uuid.UUID, str | None] = {}
    for author_id in {item.created_by for item in items}:
        author = await users_repo.get(session, author_id)
        names[author_id] = author.full_name if author is not None else None
    return [
        AnnouncementView(
            id=item.id,
            created_at=item.created_at,
            created_by_name=names.get(item.created_by),
            text_ru=item.text_ru,
            text_uz=item.text_uz,
            button_url=item.button_url,
            button_label_ru=item.button_label_ru,
            button_label_uz=item.button_label_uz,
            kind=rules.kind_of(item.kind),
            status=_status(item.status),
            scheduled_for=item.scheduled_for,
            started_at=item.started_at,
            finished_at=item.finished_at,
            stop_reason=item.stop_reason,
            counts=AnnouncementCounts(
                total=counts[item.id].total,
                pending=counts[item.id].pending,
                delivered=counts[item.id].delivered,
                blocked=counts[item.id].blocked,
                failed=counts[item.id].failed,
                skipped=counts[item.id].skipped,
            ),
        )
        for item in items
    ]


def _status(value: str) -> AnnouncementStatus:
    if value == "done":
        return "done"
    if value == "stopped":
        return "stopped"
    if value == "scheduled":
        return "scheduled"
    if value == "cancelled":
        return "cancelled"
    return "sending"


async def stop(
    session: AsyncSession, *, actor: CurrentUser, announcement_id: uuid.UUID, ip: str | None
) -> Announcement:
    """Stop an announcement that is still going out; chats not reached get nothing.

    A scheduled one is called off: nobody gets it.
    """

    announcement = await repo.get(session, announcement_id)
    if announcement is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Объявление не найдено.")
    if await repo.cancel(session, announcement_id):
        await audit_repo.write_audit_log(
            session,
            user_id=actor.id,
            action="announcement_cancelled",
            entity="announcements",
            entity_id=announcement_id,
            ip=ip,
            after={"scheduled_for": _iso(announcement.scheduled_for)},
        )
        await session.refresh(announcement)
        return announcement
    counts = (await repo.counts(session, [announcement_id]))[announcement_id]
    if not await repo.stop(session, announcement_id, reason="admin"):
        raise ApiError(
            ErrorCode.CONFLICT,
            "Объявление уже не отправляется — останавливать нечего.",
            details={"reason": "not_sending"},
        )
    await audit_repo.write_audit_log(
        session,
        user_id=actor.id,
        action="announcement_stopped",
        entity="announcements",
        entity_id=announcement_id,
        ip=ip,
        after={"delivered": counts.delivered, "not_sent": counts.pending},
    )
    await session.refresh(announcement)
    return announcement


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment else None
