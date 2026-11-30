"""Точка входа Telegram-бота KetoCare (раздел 7 ТЗ).

Собственного доступа к БД у бота нет — только вызовы API по двухключевой схеме
(ADR-0009). Состояния FSM и секреты привязок живут в Redis: и то и другое обязано
переживать перезапуск, иначе после каждого деплоя семьи оказывались бы отвязаны
посреди начатого ввода.
"""

from __future__ import annotations

import asyncio
import contextlib
import signal
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import httpx
import structlog
from aiogram import BaseMiddleware, Bot, Dispatcher
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.types import (
    MenuButtonDefault,
    MenuButtonWebApp,
    TelegramObject,
    WebAppInfo,
)
from redis.asyncio import Redis

from . import credentials, i18n, texts
from .api import BotApi
from .config import BotSettings, load_settings
from .handlers import fallback, records, scenarios, start
from .language import LanguageMiddleware, commands
from .observability import init_sentry
from .storage import BindingStore

logger = structlog.get_logger(__name__)


class DepsMiddleware(BaseMiddleware):
    """Кладёт клиент API, хранилище привязок и настройки в аргументы обработчиков.

    Глобальных объектов нет намеренно: тест подставляет свои и не трогает ни
    сеть, ни Redis. Настройки здесь же и по той же причине: шагу «когда это
    было» нужен часовой пояс семьи, а читать его из глобального объекта значит
    сделать разбор времени непроверяемым.
    """

    def __init__(self, api: BotApi, store: BindingStore, settings: BotSettings) -> None:
        self._api = api
        self._store = store
        self._settings = settings

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        data["api"] = self._api
        data["store"] = self._store
        data["settings"] = self._settings
        return await handler(event, data)


def build_dispatcher(
    *, storage: RedisStorage, api: BotApi, store: BindingStore, settings: BotSettings
) -> Dispatcher:
    dp = Dispatcher(storage=storage)

    middleware = DepsMiddleware(api, store, settings)
    dp.message.middleware(middleware)
    dp.callback_query.middleware(middleware)
    # Язык — после зависимостей и только для обновлений, которые кто-то
    # обработает: молчание в группах не стоит запроса к API (ADR-0052).
    language = LanguageMiddleware(api, store, settings)
    dp.message.middleware(language)
    dp.callback_query.middleware(language)

    # Порядок важен: fallback ловит всё подряд и обязан быть последним.
    dp.include_router(start.router)
    dp.include_router(scenarios.router)
    dp.include_router(records.router)
    dp.include_router(fallback.router)
    return dp


#: Команды синего меню Telegram. Без них меню пустое, и родителю негде увидеть,
#: что здесь вообще есть /help. Русские — по умолчанию; узбекские Telegram
#: показывает тем, у кого узбекский интерфейс, а выбравшему язык кнопкой бот
#: ставит их на его чат (`language.apply_chat_ui`).
BOT_COMMANDS = commands()


async def setup_bot_profile(bot: Bot, settings: BotSettings) -> None:
    """Команды и описания бота — то, что родитель видит до первого сообщения.

    Экран «Что умеет этот бот?» до /start и строка в списке чатов были пустыми.
    Вызовы идемпотентны и повторяются при каждом старте; их отказ не роняет
    бота — без описания он хуже выглядит, но работает, а вот не запуститься
    из-за косметики нельзя.
    """

    try:
        await bot.set_my_commands(BOT_COMMANDS)
        await bot.set_my_description(description=texts.BOT_DESCRIPTION)
        await bot.set_my_short_description(short_description=texts.BOT_SHORT_DESCRIPTION)
        await _setup_menu_button(bot, settings)
    except Exception as exc:  # noqa: BLE001 — косметика не должна ронять запуск
        logger.warning("bot_profile_setup_failed", reason=str(exc))
        return

    # Узбекский профиль — для клиентов Telegram с узбекским интерфейсом: экран
    # «Что умеет этот бот?» они видят до первого сообщения, когда выбрать язык
    # ещё негде (ADR-0052). Отдельной попыткой: его сбой русский не отменяет.
    try:
        with i18n.use("uz"):
            await bot.set_my_commands(commands(), language_code="uz")
            await bot.set_my_description(description=texts.BOT_DESCRIPTION, language_code="uz")
            await bot.set_my_short_description(
                short_description=texts.BOT_SHORT_DESCRIPTION, language_code="uz"
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("bot_profile_uz_setup_failed", reason=str(exc))


async def _setup_menu_button(bot: Bot, settings: BotSettings) -> None:
    """Mini App открывается КНОПКОЙ МЕНЮ, а не кнопкой клавиатуры.

    Разница не косметическая, она решающая. Документация Telegram:
    «initData … empty if the Mini App was launched from a keyboard button» —
    приложение, запущенное из обычной клавиатуры, подписи не получает вовсе,
    такие кнопки рассчитаны на `sendData()`. Проверено на живом стенде: клиент
    передавал `tgWebAppVersion`, `tgWebAppPlatform`, `tgWebAppThemeParams` — и
    ни одного `tgWebAppData`, поэтому вход был невозможен в принципе.

    Кнопка меню работает «exactly the same way as when using inline buttons»,
    то есть с полной подписью, и стоит постоянно слева от поля ввода — искать
    её не нужно.

    Пустой или не-https адрес возвращает кнопку по умолчанию: кнопка меню,
    ведущая в никуда, хуже отсутствующей — она занимает единственное видное
    место рядом с полем ввода.
    """

    if not settings.has_miniapp:
        await bot.set_chat_menu_button(menu_button=MenuButtonDefault())
        return

    await bot.set_chat_menu_button(
        menu_button=MenuButtonWebApp(
            text=texts.BTN_APP_MENU,
            web_app=WebAppInfo(url=settings.miniapp_url.strip()),
        )
    )


#: Сколько живёт незаконченный сценарий в Redis (Н11, SECURITY_REVIEW). В
#: данных сценария лежит то, что семья успела ввести: свободный текст еды,
#: подробности приступа, черновик записи с ключом повтора. Без срока брошенный
#: сценарий держал бы их вечно. Сутки — тот же срок, что у ключей повтора на
#: сервере (`purge_idempotency_keys`): позже повтор с прежним ключом сервер уже
#: не узнает, и держать черновик ради него незачем. Срок продлевается каждым
#: шагом сценария — aiogram ставит его при каждой записи состояния и данных.
FSM_TTL = timedelta(hours=24)


def build_storage(redis: Redis) -> RedisStorage:
    """Хранилище сценариев со сроком жизни и состояния, и данных."""

    return RedisStorage(redis, state_ttl=FSM_TTL, data_ttl=FSM_TTL)


#: `poll_until_changed` ended because the process is asked to stop (SIGTERM).
STOP = object()


async def _mark_polling_started(polling_started: asyncio.Event | None = None, **_: Any) -> None:
    """Startup hook: polling is running, `stop_polling` is safe from now on."""

    if polling_started is not None:
        polling_started.set()


async def _stop_polling(
    dp: Dispatcher, polling: asyncio.Task[None], started: asyncio.Event
) -> None:
    """Stop polling once it has begun; before that `stop_polling` is lost.

    aiogram clears the stop signal at the start of polling, so a stop asked
    too early would leave the old token polling with no one watching.
    """

    began = asyncio.create_task(started.wait())
    await asyncio.wait({began, polling}, return_when=asyncio.FIRST_COMPLETED)
    began.cancel()
    if not polling.done():
        await dp.stop_polling()
    with contextlib.suppress(Exception):
        await polling


async def poll_until_changed(
    dp: Dispatcher,
    current: credentials.Credentials,
    *,
    http: httpx.AsyncClient,
    settings: BotSettings,
    stop: asyncio.Event,
) -> credentials.Credentials | None | object:
    """Poll with `current` until the token in effect changes or the process stops.

    Returns the new credentials (`None` — no token any more), or `STOP`. The
    dispatcher is reused: its routers can be attached only once, and aiogram
    lets the same dispatcher start polling again after `stop_polling`. Signals
    are ours (`stop`), not aiogram's: its handler ignores SIGTERM while nothing
    polls, and the bot also waits without polling.
    """

    bot = Bot(token=current.token)
    started = asyncio.Event()
    watcher = asyncio.create_task(
        credentials.wait_for_change(
            http,
            service_token=settings.bot_api_token,
            env_token=settings.bot_token,
            current=current,
        )
    )
    stopping = asyncio.create_task(stop.wait())
    polling: asyncio.Task[None] | None = None
    try:
        await setup_bot_profile(bot, settings)
        polling = asyncio.create_task(
            dp.start_polling(
                bot, handle_signals=False, close_bot_session=False, polling_started=started
            )
        )
        done, _ = await asyncio.wait(
            {polling, watcher, stopping}, return_when=asyncio.FIRST_COMPLETED
        )
        if polling in done:
            if isinstance(polling.exception(), TelegramUnauthorizedError):
                # A revoked or mistyped token: wait for the administrator to
                # replace it instead of restarting the container in a loop.
                logger.error("bot_token_rejected", source=current.source)
                done, _ = await asyncio.wait(
                    {watcher, stopping}, return_when=asyncio.FIRST_COMPLETED
                )
                return watcher.result() if watcher in done else STOP
            polling.result()
            return STOP
        await _stop_polling(dp, polling, started)
        if stopping in done:
            return STOP
        fresh = watcher.result()
        logger.info("bot_token_changed", source=(fresh or credentials.NONE).source)
        return fresh
    finally:
        for task in (watcher, stopping, polling):
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        await bot.session.close()


async def wait_for_token(
    http: httpx.AsyncClient, settings: BotSettings, stop: asyncio.Event
) -> credentials.Credentials | None | object:
    """No token anywhere: ask again every half a minute until one appears."""

    logger.info("bot_waiting_for_token")
    change = asyncio.create_task(
        credentials.wait_for_change(
            http,
            service_token=settings.bot_api_token,
            env_token=settings.bot_token,
            current=None,
            interval=credentials.IDLE_INTERVAL_S,
        )
    )
    stopping = asyncio.create_task(stop.wait())
    done, _ = await asyncio.wait({change, stopping}, return_when=asyncio.FIRST_COMPLETED)
    for task in (change, stopping):
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    return change.result() if change in done else STOP


async def main() -> None:
    settings = load_settings()

    # Бот падает так же молча, как воркер: у семьи это выглядит как «не
    # отвечает». Ничего не делает, пока SENTRY_DSN пуст.
    init_sentry(settings)

    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    http = httpx.AsyncClient(base_url=settings.bot_api_base_url, timeout=10.0)

    dp = build_dispatcher(
        storage=build_storage(redis),
        api=BotApi(http, service_token=settings.bot_api_token),
        store=BindingStore(redis),
        settings=settings,
    )
    dp.startup.register(_mark_polling_started)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(signum, stop.set)

    try:
        # Токен — из кабинета через API, окружение запасное (ADR-0096). Сменили
        # бота в кабинете — опрос перезапускается с новым токеном сам.
        current: credentials.Credentials | None | object = await credentials.resolve(
            http, service_token=settings.bot_api_token, env_token=settings.bot_token
        )
        while current is not STOP:
            if current is None:
                current = await wait_for_token(http, settings, stop)
            else:
                current = await poll_until_changed(
                    dp,
                    current,  # type: ignore[arg-type]
                    http=http,
                    settings=settings,
                    stop=stop,
                )
    finally:
        await http.aclose()
        await redis.aclose()


if __name__ == "__main__":
    asyncio.run(main())
