"""`/users/me/announcements` and `/users/me/notifications` — the clinic's
messages as a family reads them in the Mini App (ADR-0097, stage 2) — and
`/users/me/staff-announcement`, the banner staff read in the cabinet (stage 3).

A message in a chat is lost when the bot changes and scrolls away among
reminders; the list keeps the last half-year of what the clinic said, in the
reader's language. Parents only: staff do not get announcements.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request

from core import announcements as rules
from core import languages
from core.models.enums import UserRole
from core.repositories import announcements as repo
from core.repositories import audit as audit_repo
from core.repositories import users as users_repo

from ..client_address import client_address
from ..deps.auth import CurrentUserDep, SessionDep, require_roles
from ..errors import ApiError, ErrorCode
from ..schemas_announcements import (
    FamilyAnnouncement,
    FamilyAnnouncements,
    NotificationSettings,
    StaffBanner,
    StaffBannerState,
)

router = APIRouter(
    prefix="/users/me",
    tags=["users"],
    dependencies=[Depends(require_roles(UserRole.PARENT))],
)

#: Staff read their announcements as a banner in the cabinet (stage 3).
staff_router = APIRouter(
    prefix="/users/me",
    tags=["users"],
    dependencies=[Depends(require_roles(*repo.STAFF_ROLES))],
)


@router.get("/announcements", response_model=FamilyAnnouncements, summary="Сообщения клиники семье")
async def list_my_announcements(user: CurrentUserDep, session: SessionDep) -> FamilyAnnouncements:
    """Newest first, in the reader's language; reading does not mark them read."""

    me = await users_repo.get(session, user.id)
    if me is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Учётная запись не найдена.")
    now = datetime.now(UTC)
    language = languages.effective(me.language)
    seen = max((m for m in (me.announcements_seen_at, me.created_at) if m), default=None)
    items: list[FamilyAnnouncement] = []
    for item in await repo.for_family(session, me, now):
        use_uz = language == "uz" and bool(item.text_uz)
        sent_at = item.started_at or item.created_at
        kind = rules.kind_of(item.kind)
        items.append(
            FamilyAnnouncement(
                id=item.id,
                kind=kind,
                text=(item.text_uz if use_uz and item.text_uz else item.text_ru).strip(),
                button_url=item.button_url,
                button_label=(
                    item.button_label_uz
                    if use_uz and item.button_label_uz
                    else item.button_label_ru
                ),
                sent_at=sent_at,
                unread=(seen is None or sent_at > seen)
                and not (kind == "news" and me.news_opt_out),
            )
        )
    return FamilyAnnouncements(items=items, unread=await repo.unread_for(session, me, now))


@router.post(
    "/announcements/seen",
    response_model=FamilyAnnouncements,
    summary="Отметить сообщения клиники прочитанными",
)
async def mark_my_announcements_seen(
    user: CurrentUserDep, session: SessionDep
) -> FamilyAnnouncements:
    me = await users_repo.get(session, user.id)
    if me is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Учётная запись не найдена.")
    await repo.mark_seen(session, me, datetime.now(UTC))
    await session.refresh(me)
    return await list_my_announcements(user, session)


@router.get(
    "/notifications", response_model=NotificationSettings, summary="Какие сообщения получать"
)
async def read_my_notifications(user: CurrentUserDep, session: SessionDep) -> NotificationSettings:
    me = await users_repo.get(session, user.id)
    if me is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Учётная запись не найдена.")
    return NotificationSettings(news=not me.news_opt_out)


@router.put(
    "/notifications", response_model=NotificationSettings, summary="Получать ли новости клиники"
)
async def update_my_notifications(
    payload: NotificationSettings, request: Request, user: CurrentUserDep, session: SessionDep
) -> NotificationSettings:
    """News on or off in Telegram. Important messages come regardless.

    Logged like the language: it decides what the clinic can reach a family
    with, and a switch flipped by somebody else's open session is a "who and
    when" question.
    """

    me = await users_repo.get(session, user.id)
    if me is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Учётная запись не найдена.")
    opt_out = not payload.news
    if me.news_opt_out != opt_out:
        before = me.news_opt_out
        me.news_opt_out = opt_out
        await session.flush()
        await audit_repo.write_audit_log(
            session,
            user_id=me.id,
            action="notifications_changed",
            entity="users",
            entity_id=me.id,
            before={"news": not before},
            after={"news": payload.news},
            ip=client_address(request),
        )
    return NotificationSettings(news=not me.news_opt_out)


@staff_router.get(
    "/staff-announcement",
    response_model=StaffBannerState,
    summary="Объявление для персонала, которое ещё не закрыто",
)
async def read_staff_banner(user: CurrentUserDep, session: SessionDep) -> StaffBannerState:
    me = await users_repo.get(session, user.id)
    if me is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Учётная запись не найдена.")
    item = await repo.staff_banner(session, me, datetime.now(UTC))
    if item is None:
        return StaffBannerState(banner=None)
    author = await users_repo.get(session, item.created_by)
    return StaffBannerState(
        banner=StaffBanner(
            id=item.id,
            text=item.text_ru.strip(),
            button_url=item.button_url,
            button_label=item.button_label_ru,
            sent_at=item.started_at or item.created_at,
            author_name=author.full_name if author is not None else None,
        )
    )


@staff_router.post(
    "/staff-announcement/seen",
    response_model=StaffBannerState,
    summary="Закрыть объявление для персонала",
)
async def close_staff_banner(user: CurrentUserDep, session: SessionDep) -> StaffBannerState:
    me = await users_repo.get(session, user.id)
    if me is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Учётная запись не найдена.")
    await repo.mark_seen(session, me, datetime.now(UTC))
    await session.refresh(me)
    return await read_staff_banner(user, session)
