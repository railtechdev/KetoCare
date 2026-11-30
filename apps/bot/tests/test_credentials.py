"""Which token the bot polls with and how it switches (ADR-0096)."""

from __future__ import annotations

import asyncio

import httpx
import pytest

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
    """Stands in for aiogram's: polls until stopped, remembers each bot."""

    def __init__(self) -> None:
        self.started: list[str] = []
        self._stop = asyncio.Event()

    async def start_polling(self, bot) -> None:
        self.started.append(bot.token)
        self._stop.clear()
        await self._stop.wait()

    async def stop_polling(self) -> None:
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

    async def test_a_replaced_token_stops_polling_and_hands_over_the_new_one(self):
        dp = _Dispatcher()
        handler, _ = _answers(OLD, NEW)
        async with _client(handler) as client:
            outcome = await main.poll_until_changed(
                dp,  # type: ignore[arg-type]
                credentials.Credentials(OLD, "api"),
                http=client,
                settings=self._settings(),
            )
        assert dp.started == [OLD]
        assert isinstance(outcome, credentials.Credentials) and outcome.token == NEW

    async def test_polling_that_ends_by_itself_means_stop(self):
        class Stopping(_Dispatcher):
            async def start_polling(self, bot) -> None:
                self.started.append(bot.token)

        dp = Stopping()
        handler, _ = _answers(OLD)
        async with _client(handler) as client:
            outcome = await main.poll_until_changed(
                dp,  # type: ignore[arg-type]
                credentials.Credentials(OLD, "api"),
                http=client,
                settings=self._settings(),
            )
        assert outcome is main.STOP
