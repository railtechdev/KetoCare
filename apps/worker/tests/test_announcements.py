"""Sending an announcement (ADR-0097) on a real database and a fake Telegram."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from core.models import Announcement, AnnouncementDelivery, TelegramAccount
from core.models.enums import Sex, UserRole
from core.repositories import announcements as repo
from core.repositories import patients as patients_repo
from core.repositories import telegram as telegram_repo
from core.repositories import users as users_repo
from worker import announcements
from worker.reminders import telegram
from worker.reminders.telegram import TelegramSendError

from .conftest import DATABASE_URL

CHATS = {7_100_000_001: "ru", 7_100_000_002: "uz", 7_100_000_003: "ru"}


class FakeRedis:
    def __init__(self) -> None:
        self.keys: dict[str, str] = {}

    async def set(self, key: str, value: str, *, nx: bool, ex: int) -> bool:
        if nx and key in self.keys:
            return False
        self.keys[key] = value
        return True

    async def expire(self, key: str, ttl: int) -> None:
        return None

    async def eval(self, script: str, numkeys: int, key: str, owner: str) -> int:
        if self.keys.get(key) == owner:
            del self.keys[key]
            return 1
        return 0


@pytest.fixture
def sent(monkeypatch, sessionmaker) -> dict[str, Any]:
    """Telegram answers per chat as `state["answers"]` says; default — delivered."""

    state: dict[str, Any] = {"calls": [], "answers": {}, "sleeps": []}

    async def send_message(client, *, token, chat_id, text, reply_markup=None, **kwargs):
        state["calls"].append((chat_id, text, reply_markup, kwargs))
        answers = state["answers"].get(chat_id)
        if answers:
            answer = answers.pop(0)
            if answer is not None:
                raise answer

    async def token(settings):
        return "123456789:" + "A" * 35

    async def sleep(seconds: float) -> None:
        state["sleeps"].append(seconds)

    monkeypatch.setattr(announcements, "send_message", send_message)
    monkeypatch.setattr(announcements, "effective_bot_token", token)
    monkeypatch.setattr(announcements, "get_sessionmaker", lambda: sessionmaker)
    monkeypatch.setattr(announcements.asyncio, "sleep", sleep)
    return state


@pytest_asyncio.fixture
async def announcement_id(sessionmaker) -> uuid.UUID:
    async with sessionmaker() as session:
        admin = await users_repo.create(
            session,
            role=UserRole.ADMIN,
            full_name="Администратор",
            email=f"admin-{uuid.uuid4()}@example.com",
            password_hash="x",
        )
        # Every chat is a live family chat, as it is when the API writes the rows.
        for chat_id, language in CHATS.items():
            parent = await users_repo.create(
                session,
                role=UserRole.PARENT,
                full_name="Родитель",
                email=f"parent-{uuid.uuid4()}@example.com",
                password_hash="x",
            )
            parent.language = language
            patient = await patients_repo.create(
                session, full_name="Ребёнок", birth_date=date(2018, 5, 1), sex=Sex.M
            )
            await telegram_repo.create_link(
                session,
                parent_id=parent.id,
                patient_id=patient.id,
                chat_id=chat_id,
                secret=uuid.uuid4().hex,
            )
        item = await repo.create(
            session,
            created_by=admin.id,
            text_ru="Мы сменили бота.",
            text_uz="Botni almashtirdik.",
            button_url="https://t.me/ketocare_new_bot",
            button_label_ru="Открыть",
            button_label_uz="Ochish",
            recipients=dict(CHATS),  # type: ignore[arg-type]
        )
        await session.commit()
        return item.id


async def _statuses(sessionmaker, announcement_id) -> dict[int, str]:
    async with sessionmaker() as session:
        rows = await session.scalars(
            select(AnnouncementDelivery).where(
                AnnouncementDelivery.announcement_id == announcement_id
            )
        )
        return {row.chat_id: row.status for row in rows}


async def _status(sessionmaker, announcement_id) -> str:
    async with sessionmaker() as session:
        item = await session.get(Announcement, announcement_id)
        assert item is not None
        return item.status


class TestSend:
    async def test_each_chat_in_its_language_with_its_button(
        self, sessionmaker, sent, announcement_id
    ) -> None:
        delivered = await announcements.send_announcement({}, str(announcement_id))

        assert delivered == 3
        by_chat = {chat: (text, markup) for chat, text, markup, _ in sent["calls"]}
        text, markup = by_chat[7_100_000_002]
        assert text == "📢 Klinikadan xabar\n\nBotni almashtirdik."
        assert markup == {
            "inline_keyboard": [[{"text": "Ochish", "url": "https://t.me/ketocare_new_bot"}]]
        }
        assert by_chat[7_100_000_001][0] == "📢 Сообщение от клиники\n\nМы сменили бота."
        assert set((await _statuses(sessionmaker, announcement_id)).values()) == {"delivered"}
        assert await _status(sessionmaker, announcement_id) == "done"

    async def test_blocked_and_failed_do_not_stop_the_rest(
        self, sessionmaker, sent, announcement_id
    ) -> None:
        sent["answers"] = {
            7_100_000_001: [TelegramSendError("Forbidden: bot was blocked", status=403)],
            7_100_000_002: [TelegramSendError("Bad Request: chat not found", status=400)],
        }
        await announcements.send_announcement({}, str(announcement_id))
        assert await _statuses(sessionmaker, announcement_id) == {
            7_100_000_001: "blocked",
            7_100_000_002: "failed",
            7_100_000_003: "delivered",
        }
        assert await _status(sessionmaker, announcement_id) == "done"

    async def test_waits_as_long_as_telegram_asks(
        self, sessionmaker, sent, announcement_id
    ) -> None:
        sent["answers"] = {
            7_100_000_001: [TelegramSendError("Too Many Requests", status=429, retry_after=7)]
        }
        await announcements.send_announcement({}, str(announcement_id))
        assert 7 in sent["sleeps"]
        assert (await _statuses(sessionmaker, announcement_id))[7_100_000_001] == "delivered"
        assert [call[0] for call in sent["calls"]].count(7_100_000_001) == 2

    async def test_telegram_down_leaves_the_rest_for_later(
        self, sessionmaker, sent, announcement_id
    ) -> None:
        sent["answers"] = {
            7_100_000_002: [TelegramSendError("Bad Gateway", status=502)],
        }
        first = await announcements.send_announcement({}, str(announcement_id))
        assert await _status(sessionmaker, announcement_id) == "sending"

        # The queue order is the delivery ids (random UUIDs): the 502 chat may
        # come first or last. What matters: the run stopped at it, and the
        # chats before it were delivered once.
        calls_before = list(sent["calls"])
        assert calls_before[-1][0] == 7_100_000_002
        delivered_first = {call[0] for call in calls_before if call[0] != 7_100_000_002}
        assert first == len(delivered_first)

        await announcements.resume_announcements({})
        resumed = [call[0] for call in sent["calls"][len(calls_before) :]]
        assert not delivered_first & set(resumed)
        assert set((await _statuses(sessionmaker, announcement_id)).values()) == {"delivered"}
        assert await _status(sessionmaker, announcement_id) == "done"

    async def test_two_workers_do_not_send_twice(self, sessionmaker, sent, announcement_id) -> None:
        redis = FakeRedis()
        redis.keys[f"announcement:{announcement_id}"] = "another-run"
        assert await announcements.send_announcement({"redis": redis}, str(announcement_id)) == 0
        assert sent["calls"] == []
        # Its lock stays: only the run that took it releases it.
        assert redis.keys == {f"announcement:{announcement_id}": "another-run"}

    async def test_releases_its_own_lock(self, sessionmaker, sent, announcement_id) -> None:
        redis = FakeRedis()
        await announcements.send_announcement({"redis": redis}, str(announcement_id))
        assert redis.keys == {}

    async def test_a_refused_message_stops_instead_of_burning_every_chat(
        self, sessionmaker, sent, announcement_id
    ) -> None:
        refusal = TelegramSendError("Bad Request: BUTTON_URL_INVALID", status=400)
        sent["answers"] = {chat: [refusal] for chat in CHATS}
        await announcements.send_announcement({}, str(announcement_id))

        async with sessionmaker() as session:
            item = await session.get(Announcement, announcement_id)
            assert item is not None
            assert item.status == "stopped"
            assert "BUTTON_URL_INVALID" in (item.stop_reason or "")
        assert len(sent["calls"]) == 1
        assert set((await _statuses(sessionmaker, announcement_id)).values()) == {"pending"}

    async def test_unlinked_since_gets_nothing(self, sessionmaker, sent, announcement_id) -> None:
        async with sessionmaker() as session:
            await session.execute(
                update(TelegramAccount)
                .where(TelegramAccount.chat_id == 7_100_000_003)
                .values(revoked_at=datetime.now(UTC))
            )
            await session.commit()
        await announcements.send_announcement({}, str(announcement_id))
        assert 7_100_000_003 not in [call[0] for call in sent["calls"]]
        assert (await _statuses(sessionmaker, announcement_id))[7_100_000_003] == "skipped"
        assert await _status(sessionmaker, announcement_id) == "done"

    async def test_without_a_bot_nothing_is_lost(
        self, sessionmaker, sent, announcement_id, monkeypatch
    ) -> None:
        async def no_token(settings):
            return ""

        monkeypatch.setattr(announcements, "effective_bot_token", no_token)
        await announcements.send_announcement({}, str(announcement_id))
        assert set((await _statuses(sessionmaker, announcement_id)).values()) == {"pending"}


class TestScheduled:
    @pytest.fixture(autouse=True)
    def daytime(self, monkeypatch) -> None:
        monkeypatch.setattr(repo, "schedule_hours_allow", lambda moment: True)

    async def test_cancel_waits_for_a_start_in_progress(self) -> None:
        """A cancel racing the start waits for it, then finds it sending.

        Two real connections (the test sessions share one, where the lock is
        re-entrant); nothing is written — the cancel targets no row.
        """

        engine = create_async_engine(DATABASE_URL, poolclass=NullPool)
        try:
            maker = async_sessionmaker(engine, expire_on_commit=False)
            async with maker() as starting, maker() as cancelling:
                await repo.lock(starting)  # what `start_due` holds while starting
                cancel = asyncio.create_task(repo.cancel(cancelling, uuid.uuid4()))
                # `asyncio.sleep` is faked elsewhere; `wait` runs on the loop's clock.
                await asyncio.wait({cancel}, timeout=0.5)
                assert not cancel.done()
                await starting.rollback()
                assert await cancel is False
                await cancelling.rollback()
        finally:
            await engine.dispose()

    async def test_starts_when_due_and_sends_news_as_news(
        self, sessionmaker, sent, announcement_id
    ) -> None:
        hour_ago = datetime.now(UTC) - timedelta(hours=1)
        async with sessionmaker() as session:
            # Nothing else going out, the interval long passed.
            await session.execute(
                update(Announcement)
                .where(Announcement.status == "sending")
                .values(status="done", started_at=hour_ago)
            )
            first = await session.get(Announcement, announcement_id)
            assert first is not None
            item = await repo.create(
                session,
                created_by=first.created_by,
                text_ru="Новый раздел рецептов.",
                text_uz="Retseptlar bo‘limi yangilandi.",
                button_url=None,
                button_label_ru=None,
                button_label_uz=None,
                kind="news",
                scheduled_for=datetime.now(UTC) + timedelta(hours=1),
            )
            await session.commit()
            scheduled_id = item.id

        await announcements.resume_announcements({})
        assert await _status(sessionmaker, scheduled_id) == "scheduled"
        assert not sent["calls"]

        async with sessionmaker() as session:
            await session.execute(
                update(Announcement)
                .where(Announcement.id == scheduled_id)
                .values(scheduled_for=datetime.now(UTC) - timedelta(minutes=1))
            )
            await session.commit()
        await announcements.resume_announcements({})

        assert await _status(sessionmaker, scheduled_id) == "done"
        texts = {chat: text for chat, text, _, _ in sent["calls"]}
        assert texts[7_100_000_001].startswith("📰 Новости клиники\n\nНовый раздел рецептов.")
        assert texts[7_100_000_001].endswith("⚙️ Настройки.")
        assert texts[7_100_000_002].startswith("📰 Klinika yangiliklari")


class TestTelegramRefusal:
    async def test_carries_status_and_retry_after(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                429,
                json={
                    "ok": False,
                    "description": "Too Many Requests: retry after 5",
                    "parameters": {"retry_after": 5},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(TelegramSendError) as caught:
                await telegram.send_message(client, token="t", chat_id=1, text="x")
        assert caught.value.status == 429
        assert caught.value.retry_after == 5.0
