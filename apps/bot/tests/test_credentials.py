"""Which token the bot polls with and how it switches (ADR-0096)."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.methods import GetMe

from bot import credentials, main
from bot.config import BotSettings

SERVICE = "service-token-for-tests-0123456789"
NEW = "222222:" + "B" * 35
OLD = "111111:" + "A" * 35


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://api")


def _answers(*tokens: str | None | int):
    """A handler returning the given answers in turn; an int is an HTTP status."""

    queue = list(tokens)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, int):
            return httpx.Response(item)
        return httpx.Response(200, json={"token": item, "username": "x", "source": "admin"})

    return handler, seen


class TestFetch:
    async def test_asks_with_the_service_token_and_returns_the_token(self):
        handler, seen = _answers(NEW)
        async with _client(handler) as client:
            assert await credentials.fetch(client, service_token=SERVICE) == NEW
        assert seen[0].url.path == credentials.PATH
        assert seen[0].headers["X-Bot-Token"] == SERVICE

    async def test_no_token_in_the_cabinet_is_empty(self):
        handler, _ = _answers(None)
        async with _client(handler) as client:
            assert await credentials.fetch(client, service_token=SERVICE) == ""

    async def test_an_older_api_without_the_handle_leaves_it_to_the_environment(self):
        handler, _ = _answers(404)
        async with _client(handler) as client:
            assert await credentials.fetch(client, service_token=SERVICE) == ""

    @pytest.mark.parametrize("status", [401, 500, 502])
    async def test_a_failing_api_is_not_an_answer(self, status):
        handler, _ = _answers(status)
        async with _client(handler) as client:
            with pytest.raises(credentials.Unavailable):
                await credentials.fetch(client, service_token=SERVICE)

    async def test_an_unreachable_api_is_not_an_answer(self):
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        async with _client(handler) as client:
            with pytest.raises(credentials.Unavailable):
                await credentials.fetch(client, service_token=SERVICE)


class TestChoose:
    def test_the_cabinet_wins(self):
        chosen = credentials.choose(NEW, OLD)
        assert chosen is not None and chosen.token == NEW

    def test_the_environment_is_the_fallback(self):
        chosen = credentials.choose("", OLD)
        assert chosen is not None and chosen.token == OLD and chosen.source == "env"

    def test_nothing_anywhere(self):
        assert credentials.choose("", "") is None

    def test_the_token_stays_out_of_repr(self):
        assert NEW not in repr(credentials.choose(NEW, ""))


class TestResolve:
    async def test_an_unreachable_api_starts_with_the_environment(self):
        handler, _ = _answers(503)
        async with _client(handler) as client:
            chosen = await credentials.resolve(client, service_token=SERVICE, env_token=OLD)
        assert chosen is not None and chosen.token == OLD


class TestWaitForChange:
    async def test_returns_on_a_different_token(self):
        handler, _ = _answers(OLD, OLD, NEW)
        async with _client(handler) as client:
            fresh = await credentials.wait_for_change(
                client,
                service_token=SERVICE,
                env_token="",
                current=credentials.Credentials(OLD, "api"),
                interval=0,
            )
        assert fresh is not None and fresh.token == NEW

    async def test_an_unreachable_api_is_not_a_change(self):
        handler, seen = _answers(502, 502, OLD, NEW)
        async with _client(handler) as client:
            fresh = await credentials.wait_for_change(
                client,
                service_token=SERVICE,
                env_token="",
                current=credentials.Credentials(OLD, "api"),
                interval=0,
            )
        assert fresh is not None and fresh.token == NEW
        assert len(seen) == 4

    async def test_a_removed_token_is_a_change_to_nothing(self):
        handler, _ = _answers(None)
        async with _client(handler) as client:
            fresh = await credentials.wait_for_change(
                client,
                service_token=SERVICE,
                env_token="",
                current=credentials.Credentials(OLD, "api"),
                interval=0,
            )
        assert fresh is None


class _Dispatcher:
    """Stands in for aiogram's: polls until stopped, remembers each bot.

    `stop_polling` before the startup hook ran is lost — as in aiogram, which
    clears its stop signal when polling begins.
    """

    def __init__(self, *, start_delay: float = 0) -> None:
        self.started: list[str] = []
        self._delay = start_delay
        self._stop = asyncio.Event()
        self._running = False

    async def start_polling(self, bot, **kwargs) -> None:
        await asyncio.sleep(self._delay)
        self._running = True
        self._stop.clear()
        self.started.append(bot.token)
        await main._mark_polling_started(**kwargs)
        await self._stop.wait()
        self._running = False

    async def stop_polling(self) -> None:
        if not self._running:
            raise RuntimeError("Polling is not started")
        self._stop.set()


class TestPollUntilChanged:
    @pytest.fixture(autouse=True)
    def _no_telegram(self, monkeypatch):
        async def no_profile(bot, settings) -> None:
            return None

        monkeypatch.setattr(main, "setup_bot_profile", no_profile)
        monkeypatch.setattr(credentials, "WATCH_INTERVAL_S", 0)

    def _settings(self) -> BotSettings:
        return BotSettings(bot_token="", bot_api_token=SERVICE)  # type: ignore[call-arg]

    async def _poll(self, dp, handler, stop: asyncio.Event | None = None):
        async with _client(handler) as client:
            return await asyncio.wait_for(
                main.poll_until_changed(
                    dp,
                    credentials.Credentials(OLD, "api"),
                    http=client,
                    settings=self._settings(),
                    stop=stop or asyncio.Event(),
                ),
                timeout=5,
            )

    async def test_a_replaced_token_stops_polling_and_hands_over_the_new_one(self):
        dp = _Dispatcher()
        handler, _ = _answers(OLD, NEW)

        outcome = await self._poll(dp, handler)

        assert dp.started == [OLD]
        assert isinstance(outcome, credentials.Credentials) and outcome.token == NEW

    async def test_a_change_before_polling_began_still_stops_it(self):
        """The review's case: the change arrives while polling is starting."""

        dp = _Dispatcher(start_delay=0.05)
        handler, _ = _answers(NEW)

        outcome = await self._poll(dp, handler)

        assert dp.started == [OLD]
        assert isinstance(outcome, credentials.Credentials) and outcome.token == NEW

    async def test_polling_that_ends_by_itself_means_stop(self):
        class Stopping(_Dispatcher):
            async def start_polling(self, bot, **kwargs) -> None:
                self.started.append(bot.token)

        handler, _ = _answers(OLD)

        assert await self._poll(Stopping(), handler) is main.STOP

    async def test_a_signal_stops_polling(self):
        stop = asyncio.Event()
        dp = _Dispatcher()
        handler, _ = _answers(OLD)
        asyncio.get_running_loop().call_later(0.05, stop.set)

        assert await self._poll(dp, handler, stop) is main.STOP
        assert dp.started == [OLD]

    async def test_a_rejected_token_waits_for_a_replacement(self):
        class Rejected(_Dispatcher):
            async def start_polling(self, bot, **kwargs) -> None:
                raise TelegramUnauthorizedError(method=GetMe(), message="Unauthorized")

        handler, _ = _answers(OLD, OLD, NEW)

        outcome = await self._poll(Rejected(), handler)

        assert isinstance(outcome, credentials.Credentials) and outcome.token == NEW


class TestWaitForToken:
    async def test_a_signal_ends_the_wait(self, monkeypatch):
        monkeypatch.setattr(credentials, "IDLE_INTERVAL_S", 0)
        stop = asyncio.Event()
        stop.set()
        handler, _ = _answers(None)
        settings = BotSettings(bot_token="", bot_api_token=SERVICE)  # type: ignore[call-arg]

        async with _client(handler) as client:
            outcome = await asyncio.wait_for(main.wait_for_token(client, settings, stop), 5)

        assert outcome is main.STOP

    async def test_a_token_ends_the_wait(self, monkeypatch):
        monkeypatch.setattr(credentials, "IDLE_INTERVAL_S", 0)
        handler, _ = _answers(None, NEW)
        settings = BotSettings(bot_token="", bot_api_token=SERVICE)  # type: ignore[call-arg]

        async with _client(handler) as client:
            outcome = await asyncio.wait_for(
                main.wait_for_token(client, settings, asyncio.Event()), 5
            )

        assert isinstance(outcome, credentials.Credentials) and outcome.token == NEW
