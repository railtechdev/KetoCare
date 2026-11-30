"""Отправка сообщения в Telegram из воркера.

Бот и воркер — разные процессы: бот слушает обновления (long polling), воркер
ходит по расписанию. Напоминание отправляет именно воркер — у бота нет ни
расписания, ни доступа к базе (раздел 7 ТЗ), а очередь «воркер → бот» означала
бы третий канал доставки со своими отказами.

Токен один и тот же (`BOT_TOKEN`): сообщение приходит от того же бота, к
которому семья привязала чат, — иначе это был бы незнакомый отправитель.
"""

from __future__ import annotations

from typing import Any

import httpx
import structlog

from core import telegram_bot
from core.config import Settings
from core.db import get_sessionmaker

logger = structlog.get_logger(__name__)

TELEGRAM_API = "https://api.telegram.org"


class TelegramSendError(RuntimeError):
    """Сообщение не ушло. Разбирается вызывающей стороной, а не глотается.

    `status` — HTTP-код ответа Telegram (403 — бот заблокирован человеком),
    `retry_after` — сколько секунд Telegram просит подождать при 429.
    """

    def __init__(
        self, description: str, *, status: int | None = None, retry_after: float | None = None
    ) -> None:
        super().__init__(description)
        self.status = status
        self.retry_after = retry_after


async def send_message(
    client: httpx.AsyncClient,
    *,
    token: str,
    chat_id: int,
    text: str,
    reply_markup: dict[str, Any] | None = None,
    disable_notification: bool = False,
) -> None:
    """Отправляет текст в чат — с кнопками и без звука, если сказано (ADR-0076).

    Ошибка поднимается наверх: напоминание, которое не ушло, не должно
    выглядеть отправленным. Единственное исключение разбирает вызывающая
    сторона — блокировка бота пользователем: это не сбой доставки, а решение
    человека, и повторять его нечего.
    """

    payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    if disable_notification:
        payload["disable_notification"] = True
    response = await client.post(f"{TELEGRAM_API}/bot{token}/sendMessage", json=payload)
    if response.is_success:
        return

    body = _describe(response)
    # `chat_id` в лог не пишется: раздел 10.2 ТЗ называет его идентификатором,
    # который не должен покидать систему, а json-file логи лежат на диске VPS
    # открытым текстом — это прямая связь строки лога с конкретной семьёй.
    # Для разбора достаточно кода ответа и хвоста идентификатора.
    logger.warning(
        "telegram_send_failed", chat=f"…{str(chat_id)[-4:]}", status=response.status_code
    )
    raise TelegramSendError(body, status=response.status_code, retry_after=_retry_after(response))


def _retry_after(response: httpx.Response) -> float | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    parameters = payload.get("parameters") if isinstance(payload, dict) else None
    value = parameters.get("retry_after") if isinstance(parameters, dict) else None
    return float(value) if isinstance(value, int | float) else None


def _describe(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return f"HTTP {response.status_code}"
    return str(payload.get("description") or f"HTTP {response.status_code}")


async def effective_bot_token(settings: Settings) -> str:
    """The token to send with: the cabinet's, otherwise the environment's (ADR-0096).

    Read per task, not once per process: a token replaced in the cabinet must
    reach the next reminder, not the next deploy.
    """

    async with get_sessionmaker()() as session:
        return (await telegram_bot.credentials(session, settings)).token
