"""`/admin/integrations/telegram` — the bot's token in the cabinet (ADR-0096).

The administrator only, checked on the router. The token is write-only: no
response carries it, only its last characters and the bot's name.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from core.config import get_settings
from core.models.enums import UserRole

from ..client_address import client_address
from ..deps.auth import CurrentUserDep, SessionDep, require_roles
from ..errors import ApiError, ErrorCode
from ..ratelimit import limiter
from ..schemas_telegram_bot import TelegramBotTokenInput, TelegramBotView
from ..services import telegram_bot as service

router = APIRouter(
    prefix="/admin/integrations/telegram",
    tags=["admin"],
    dependencies=[Depends(require_roles(UserRole.ADMIN))],
)

#: Saving asks Telegram first; a held-down button must not become a flood.
SAVE_RATE_LIMIT = "10/minute"


@router.get("", response_model=TelegramBotView, summary="Telegram-бот: что подключено")
async def read_bot(session: SessionDep) -> TelegramBotView:
    return await service.view(session, get_settings())


@router.put("", response_model=TelegramBotView, summary="Подключить или заменить бота")
@limiter.limit(SAVE_RATE_LIMIT)
async def replace_bot(
    request: Request, body: TelegramBotTokenInput, user: CurrentUserDep, session: SessionDep
) -> TelegramBotView:
    """Telegram checks the token first (`getMe`) and names the bot; only a token
    it knows is stored. The bot, the worker and the API take it within half a
    minute."""

    settings = get_settings()
    await service.replace(
        session, settings, actor=user, token=body.token, ip=client_address(request)
    )
    await session.commit()
    return await service.view(session, settings)


@router.delete("", response_model=TelegramBotView, summary="Убрать бота из кабинета")
async def remove_bot(
    request: Request, user: CurrentUserDep, session: SessionDep
) -> TelegramBotView:
    """The token typed in the cabinet is removed; the server's own one, if any,
    takes over."""

    settings = get_settings()
    if not await service.remove(session, settings, actor=user, ip=client_address(request)):
        raise ApiError(ErrorCode.NOT_FOUND, "Бот в кабинете не задан.")
    await session.commit()
    return await service.view(session, settings)
