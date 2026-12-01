"""`/admin/announcements` — announcements from the clinic to families (ADR-0097).

The administrator only, checked on the router. Answers carry texts and counts;
which chats received what stays on the server.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request, status

from core.announcements import Kind, Target
from core.config import get_settings
from core.models.enums import UserRole

from ..client_address import client_address
from ..deps.auth import CurrentUserDep, SessionDep, require_roles
from ..ratelimit import limiter
from ..schemas_announcements import (
    AnnouncementCheck,
    AnnouncementDraft,
    AnnouncementInput,
    AnnouncementPage,
    AnnouncementView,
    Audience,
    TranslationDraft,
    TranslationRequest,
)
from ..services import announcements as service

router = APIRouter(
    prefix="/admin/announcements",
    tags=["admin"],
    dependencies=[Depends(require_roles(UserRole.ADMIN))],
)

SEND_RATE_LIMIT = "10/minute"


@router.get("", response_model=AnnouncementPage, summary="Объявления семьям")
async def list_announcements(
    session: SessionDep,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> AnnouncementPage:
    return await service.page(session, limit=limit, offset=offset)


@router.get("/audience", response_model=Audience, summary="Кому уйдёт объявление")
async def read_audience(
    session: SessionDep, kind: Kind = "important", audience: Target = "families"
) -> Audience:
    return await service.audience(session, get_settings(), kind, audience)


@router.post("/check", response_model=AnnouncementCheck, summary="Проверить объявление")
async def check_announcement(session: SessionDep, body: AnnouncementDraft) -> AnnouncementCheck:
    """Nothing is stored: who would receive it, how it reads, what looks off."""

    return await service.check(session, get_settings(), body)


@router.post(
    "",
    response_model=AnnouncementView,
    status_code=status.HTTP_201_CREATED,
    summary="Отправить объявление",
)
@limiter.limit(SEND_RATE_LIMIT)
async def send_announcement(
    request: Request, body: AnnouncementInput, user: CurrentUserDep, session: SessionDep
) -> AnnouncementView:
    """Every family chat gets the text in its language; the worker sends it."""

    announcement = await service.send(
        session, get_settings(), actor=user, body=body, ip=client_address(request)
    )
    (view,) = await service.views(session, [announcement])
    return view


@router.post(
    "/{announcement_id}/stop",
    response_model=AnnouncementView,
    summary="Остановить отправку или отменить запланированное объявление",
)
async def stop_announcement(
    request: Request, announcement_id: uuid.UUID, user: CurrentUserDep, session: SessionDep
) -> AnnouncementView:
    """The chats not reached yet get nothing; what was delivered stays delivered."""

    announcement = await service.stop(
        session, actor=user, announcement_id=announcement_id, ip=client_address(request)
    )
    (view,) = await service.views(session, [announcement])
    return view


TRANSLATE_RATE_LIMIT = "10/minute"


@router.post(
    "/translate",
    response_model=TranslationDraft,
    summary="Черновик текста объявления на узбекском",
)
@limiter.limit(TRANSLATE_RATE_LIMIT)
async def translate_announcement(
    request: Request, body: TranslationRequest, user: CurrentUserDep, session: SessionDep
) -> TranslationDraft:
    """A model's draft for the Uzbek field; nothing is stored or sent."""

    return await service.translate(session, get_settings(), actor=user, body=body)
