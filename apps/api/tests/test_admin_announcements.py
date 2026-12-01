"""Announcements from the clinic to families (ADR-0097).

Consumers: the cabinet (`/admin/announcements`,
`apps/web/src/features/admin/AnnouncementsPanel.tsx`) and the worker, which
reads the delivery rows written here (`apps/worker/src/worker/announcements.py`).

The local database may hold demo chats, so audiences are compared with the
count before the test, not with zero.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from sqlalchemy import func, select, update

from api.services import announcements as service
from core import telegram_bot
from core.models import Announcement, AnnouncementDelivery, AuditLog, TelegramAccount
from core.models.enums import UserRole
from core.repositories import announcements as repo
from core.repositories import telegram as telegram_repo

URL = "/api/v1/admin/announcements"

_chat_seq = iter(range(7_000_000_001, 7_000_999_999))


@pytest_asyncio.fixture
async def admin(make_user):
    return await make_user(UserRole.ADMIN)


def bot_credentials(state):
    async def credentials(session, settings):
        return telegram_bot.BotCredentials(
            token=state["token"], username="ketocare_bot", source="admin", bot_id=123456789
        )

    return credentials


@pytest.fixture
def bot(monkeypatch):
    """A bot is connected unless the test says otherwise."""

    state = {"token": "123456789:" + "A" * 35}
    monkeypatch.setattr(service.telegram_bot, "credentials", bot_credentials(state))
    return state


@pytest.fixture
def family(session, make_user, make_patient):
    """A parent with a Telegram chat; returns the chat id."""

    async def _make(
        *,
        language: str | None = None,
        children: int = 1,
        active: bool = True,
        news_opt_out: bool = False,
    ):
        parent = await make_user(UserRole.PARENT, is_active=active)
        parent.language = language
        parent.news_opt_out = news_opt_out
        chat_id = next(_chat_seq)
        for _ in range(children):
            patient = await make_patient()
            await telegram_repo.create_link(
                session,
                parent_id=parent.id,
                patient_id=patient.id,
                chat_id=chat_id,
                secret=uuid.uuid4().hex,
            )
        await session.flush()
        return chat_id

    return _make


async def _audience(client, headers) -> dict:
    response = await client.get(f"{URL}/audience", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _draft(**overrides) -> dict:
    body = {
        "text_ru": "Мы сменили бота. Нажмите кнопку и «Старт».",
        "text_uz": "Botni almashtirdik.",
    }
    body.update(overrides)
    return body


async def _make_old(session) -> None:
    """Move every announcement out of the five-minute window and finish it."""

    hour_ago = datetime.now(UTC) - timedelta(hours=1)
    await session.execute(
        update(Announcement)
        .where(Announcement.status.in_(("sending", "done")))
        .values(created_at=hour_ago, started_at=hour_ago, status="done")
    )
    await session.flush()


class TestAccess:
    @pytest.mark.parametrize("role", [UserRole.DOCTOR, UserRole.DIETITIAN, UserRole.PARENT])
    async def test_only_the_administrator(self, client, make_user, auth_headers, role) -> None:
        headers = auth_headers(await make_user(role))
        assert (await client.get(URL, headers=headers)).status_code == 403
        assert (await client.get(f"{URL}/audience", headers=headers)).status_code == 403
        assert (await client.post(URL, json=_draft(), headers=headers)).status_code == 403
        assert (
            await client.post(f"{URL}/check", json=_draft(), headers=headers)
        ).status_code == 403
        assert (await client.post(f"{URL}/{uuid.uuid4()}/stop", headers=headers)).status_code == 403

    async def test_anonymous(self, client) -> None:
        assert (await client.get(URL)).status_code == 401


class TestAudience:
    async def test_one_recipient_per_chat_in_its_language(
        self, client, admin, auth_headers, family, bot
    ) -> None:
        headers = auth_headers(admin)
        before = await _audience(client, headers)

        await family(language="uz")
        await family(language="ru", children=2)  # two children, one chat
        await family(language=None)  # not chosen — Russian
        await family(language="uz", active=False)  # switched off — nobody

        after = await _audience(client, headers)
        assert after["total"] - before["total"] == 3
        assert after["uz"] - before["uz"] == 1
        assert after["ru"] - before["ru"] == 2
        assert after["bot_connected"] is True

    async def test_revoked_chat_receives_nothing(
        self, client, session, admin, auth_headers, family, bot
    ) -> None:
        headers = auth_headers(admin)
        before = await _audience(client, headers)
        chat = await family()
        await session.execute(
            update(TelegramAccount)
            .where(TelegramAccount.chat_id == chat)
            .values(revoked_at=datetime.now(UTC))
        )
        assert (await _audience(client, headers))["total"] == before["total"]

    async def test_no_chat_ids_leave_the_server(
        self, client, admin, auth_headers, family, bot
    ) -> None:
        chat = await family()
        headers = auth_headers(admin)
        assert str(chat) not in (await client.get(f"{URL}/audience", headers=headers)).text
        await client.post(URL, json=_draft(), headers=headers)
        assert str(chat) not in (await client.get(URL, headers=headers)).text


class TestCheck:
    async def test_shows_the_message_as_the_chat_will(
        self, client, admin, auth_headers, family, bot
    ) -> None:
        await family(language="uz")
        response = await client.post(f"{URL}/check", json=_draft(), headers=auth_headers(admin))
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["preview_ru"].startswith("📢 Сообщение от клиники\n\n")
        assert body["preview_uz"].startswith("📢 Klinikadan xabar\n\n")
        assert body["warnings"] == []

    async def test_uzbek_readers_need_an_uzbek_text(
        self, client, admin, auth_headers, family, bot
    ) -> None:
        await family(language="uz")
        response = await client.post(
            f"{URL}/check", json=_draft(text_uz="  "), headers=auth_headers(admin)
        )
        assert response.status_code == 422
        assert response.json()["error"]["details"]["field"] == "text_uz"

    async def test_medical_wording_is_flagged(
        self, client, admin, auth_headers, family, bot
    ) -> None:
        await family()
        response = await client.post(
            f"{URL}/check",
            json=_draft(text_ru="Увеличьте дозу до 200 мг на ночь."),
            headers=auth_headers(admin),
        )
        assert response.status_code == 200, response.text
        assert response.json()["warnings"] == ["dosing"]

    @pytest.mark.parametrize(
        "url",
        [
            "https://t.me/ketocare_new_bot",
            "https://app.ketocare.uz/app",
            "https://ketocare.uz/",
        ],
    )
    async def test_button_to_telegram_or_our_stand(
        self, client, admin, auth_headers, family, bot, monkeypatch, url
    ) -> None:
        from core.config import get_settings

        monkeypatch.setattr(get_settings(), "web_origin", "https://app.ketocare.uz")
        await family()
        response = await client.post(
            f"{URL}/check",
            json=_draft(button_url=url, button_label_ru="Открыть", button_label_uz="Ochish"),
            headers=auth_headers(admin),
        )
        assert response.status_code == 200, response.text

    @pytest.mark.parametrize(
        "url",
        [
            "https://evil.example.com/login",
            "http://t.me/ketocare_new_bot",
            "https://t.me.evil.example.com/",
            "https://user:pass@t.me/x",
            "javascript:alert(1)",
            "https://evil.com\\.ketocare.uz",
            "https://t.me/proxy?server=evil.example&port=443&secret=x",
            "https://t.me/socks?server=evil.example",
            "https://t.me/iv?url=https://evil.example&rhash=1",
            "https://t.me/share/url?url=https://evil.example",
            "https://t.me/+AbCdEfGh",
            "https://t.me/ketocare_bot?url=https://evil.example",
            "https://ketocare.uz:8443/",
            "https://[::1",
        ],
    )
    async def test_button_anywhere_else_is_refused(
        self, client, admin, auth_headers, family, bot, url
    ) -> None:
        await family()
        response = await client.post(
            f"{URL}/check",
            json=_draft(button_url=url, button_label_ru="Открыть", button_label_uz="Ochish"),
            headers=auth_headers(admin),
        )
        assert response.status_code == 422
        assert response.json()["error"]["details"]["field"] == "button_url"

    async def test_button_needs_its_words(self, client, admin, auth_headers, family, bot) -> None:
        await family()
        headers = auth_headers(admin)
        response = await client.post(
            f"{URL}/check", json=_draft(button_url="https://t.me/ketocare_new_bot"), headers=headers
        )
        assert response.json()["error"]["details"]["field"] == "button_label_ru"
        response = await client.post(
            f"{URL}/check",
            json=_draft(button_url="https://t.me/ketocare_new_bot", button_label_ru="Открыть"),
            headers=headers,
        )
        assert response.json()["error"]["details"]["field"] == "button_label_uz"


class TestLinksInTheText:
    @pytest.mark.parametrize(
        "text",
        [
            "Новый адрес: evil.example/login",
            "Перейдите https://evil.example",
            "Пишите в http://t.me/ketocare_new_bot",
            "Подключите прокси t.me/proxy?server=evil.example",
        ],
    )
    async def test_foreign_links_in_the_text_are_refused(
        self, client, admin, auth_headers, family, bot, text
    ) -> None:
        await family()
        response = await client.post(
            f"{URL}/check", json=_draft(text_ru=text), headers=auth_headers(admin)
        )
        assert response.status_code == 422, response.text
        assert response.json()["error"]["details"]["field"] == "text_ru"

    async def test_uzbek_text_is_checked_too(
        self, client, admin, auth_headers, family, bot
    ) -> None:
        await family()
        response = await client.post(
            f"{URL}/check",
            json=_draft(text_uz="Yangi manzil: evil.example"),
            headers=auth_headers(admin),
        )
        assert response.json()["error"]["details"]["field"] == "text_uz"

    @pytest.mark.parametrize(
        "text",
        [
            "Новый бот: @ketocare_new_bot или https://t.me/ketocare_new_bot. Т.е. нажмите «Старт».",
            "Кабинет: https://app.ketocare.uz/app — как и раньше.",
            "Время работы — с 9.00 до 18.00, т.д. и т.п.",
        ],
    )
    async def test_our_links_and_ordinary_text_pass(
        self, client, admin, auth_headers, family, bot, monkeypatch, text
    ) -> None:
        from core.config import get_settings

        monkeypatch.setattr(get_settings(), "web_origin", "https://app.ketocare.uz")
        await family()
        response = await client.post(
            f"{URL}/check", json=_draft(text_ru=text), headers=auth_headers(admin)
        )
        assert response.status_code == 200, response.text


class TestStop:
    async def test_stops_what_is_still_going_out(
        self, client, session, admin, auth_headers, family, bot
    ) -> None:
        await family()
        headers = auth_headers(admin)
        sent = (await client.post(URL, json=_draft(), headers=headers)).json()
        response = await client.post(f"{URL}/{sent['id']}/stop", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "stopped"
        assert body["stop_reason"] == "admin"
        entry = await session.scalar(
            select(AuditLog).where(
                AuditLog.action == "announcement_stopped",
                AuditLog.entity_id == uuid.UUID(sent["id"]),
            )
        )
        assert entry is not None
        assert (await _audience(client, headers))["sending"] is False

    async def test_nothing_to_stop(self, client, session, admin, auth_headers, family, bot) -> None:
        await family()
        headers = auth_headers(admin)
        sent = (await client.post(URL, json=_draft(), headers=headers)).json()
        await session.execute(update(Announcement).values(status="done"))
        response = await client.post(f"{URL}/{sent['id']}/stop", headers=headers)
        assert response.status_code == 409
        missing = await client.post(f"{URL}/{uuid.uuid4()}/stop", headers=headers)
        assert missing.status_code == 404


class TestSend:
    async def test_every_chat_gets_a_delivery_and_the_worker_a_task(
        self, client, session, admin, auth_headers, family, bot, enqueued
    ) -> None:
        uz_chat = await family(language="uz")
        ru_chat = await family(language="ru", children=2)
        response = await client.post(
            URL,
            json=_draft(
                button_url="https://t.me/ketocare_new_bot",
                button_label_ru="Открыть нового бота",
                button_label_uz="Yangi botni ochish",
            ),
            headers=auth_headers(admin),
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["status"] == "sending"
        assert body["counts"]["pending"] == body["counts"]["total"]
        assert body["created_by_name"] == admin.full_name

        deliveries = {
            row.chat_id: row.language
            for row in await session.scalars(
                select(AnnouncementDelivery).where(
                    AnnouncementDelivery.announcement_id == uuid.UUID(body["id"])
                )
            )
        }
        assert deliveries[uz_chat] == "uz"
        assert deliveries[ru_chat] == "ru"
        assert [args for task, args in enqueued if task == "send_announcement"] == [(body["id"],)]

    async def test_audited_with_its_text(
        self, client, session, admin, auth_headers, family, bot
    ) -> None:
        await family()
        response = await client.post(URL, json=_draft(), headers=auth_headers(admin))
        entry = await session.scalar(
            select(AuditLog).where(
                AuditLog.action == "announcement_sent",
                AuditLog.entity_id == uuid.UUID(response.json()["id"]),
            )
        )
        assert entry is not None
        assert entry.user_id == admin.id
        assert entry.after["text_ru"] == _draft()["text_ru"]
        assert entry.after["recipients"] >= 1

    async def test_medical_wording_needs_a_yes(
        self, client, admin, auth_headers, family, bot
    ) -> None:
        await family()
        headers = auth_headers(admin)
        draft = _draft(text_ru="Увеличьте дозу до 200 мг на ночь.")
        refused = await client.post(URL, json=draft, headers=headers)
        assert refused.status_code == 409
        assert refused.json()["error"]["details"] == {
            "reason": "medical_wording",
            "warnings": ["dosing"],
        }
        sent = await client.post(
            URL, json={**draft, "acknowledged_warnings": True}, headers=headers
        )
        assert sent.status_code == 201, sent.text

    async def test_one_at_a_time_and_not_too_often(
        self, client, session, admin, auth_headers, family, bot
    ) -> None:
        await family()
        headers = auth_headers(admin)
        assert (await client.post(URL, json=_draft(), headers=headers)).status_code == 201

        still_sending = await client.post(URL, json=_draft(), headers=headers)
        assert still_sending.json()["error"]["details"]["reason"] == "sending"

        await session.execute(update(Announcement).values(status="done"))
        too_soon = await client.post(URL, json=_draft(), headers=headers)
        assert too_soon.status_code == 409
        assert too_soon.json()["error"]["details"]["reason"] == "too_soon"
        assert (await _audience(client, headers))["next_allowed_at"] is not None

        await _make_old(session)
        assert (await client.post(URL, json=_draft(), headers=headers)).status_code == 201

    async def test_without_a_bot(self, client, admin, auth_headers, family, bot) -> None:
        await family()
        bot["token"] = ""
        response = await client.post(URL, json=_draft(), headers=auth_headers(admin))
        assert response.status_code == 409
        assert response.json()["error"]["details"]["reason"] == "no_bot"

    async def test_without_families(self, client, session, admin, auth_headers, bot) -> None:
        await session.execute(update(TelegramAccount).values(revoked_at=datetime.now(UTC)))
        response = await client.post(URL, json=_draft(), headers=auth_headers(admin))
        assert response.status_code == 409
        assert response.json()["error"]["details"]["reason"] == "no_recipients"

    async def test_refused_draft_leaves_nothing(
        self, client, session, admin, auth_headers, family, bot, enqueued
    ) -> None:
        await family(language="uz")
        before = await session.scalar(select(func.count()).select_from(Announcement))
        response = await client.post(URL, json=_draft(text_uz=None), headers=auth_headers(admin))
        assert response.status_code == 422
        assert await session.scalar(select(func.count()).select_from(Announcement)) == before
        assert not [task for task, _ in enqueued if task == "send_announcement"]


class TestList:
    async def test_newest_first_with_counts(
        self, client, session, admin, auth_headers, family, bot
    ) -> None:
        await family()
        headers = auth_headers(admin)
        first = (await client.post(URL, json=_draft(text_ru="Первое"), headers=headers)).json()
        await _make_old(session)
        second = (await client.post(URL, json=_draft(text_ru="Второе"), headers=headers)).json()

        await session.execute(
            update(AnnouncementDelivery)
            .where(AnnouncementDelivery.announcement_id == uuid.UUID(first["id"]))
            .values(status="delivered")
        )
        listed = (await client.get(URL, headers=headers)).json()
        ids = [item["id"] for item in listed["items"]]
        assert ids.index(second["id"]) < ids.index(first["id"])
        old = next(item for item in listed["items"] if item["id"] == first["id"])
        assert old["counts"]["delivered"] == old["counts"]["total"] >= 1


# --- Stage 2: news, scheduled sending, the list in the Mini App ---------------

TZ_NAME = "Asia/Tashkent"
TZ = ZoneInfo(TZ_NAME)


@pytest.fixture(autouse=True)
def daytime(monkeypatch):
    """Starting is allowed whatever the clock of the run; the hours have their own test."""

    monkeypatch.setattr(repo, "schedule_hours_allow", lambda moment: True)


def _tomorrow_at(hour: int, minute: int = 0) -> str:
    day = datetime.now(TZ).date() + timedelta(days=1)
    return datetime.combine(day, time(hour, minute), tzinfo=TZ).isoformat()


async def _make_due(session, announcement_id: str) -> None:
    await session.execute(
        update(Announcement)
        .where(Announcement.id == uuid.UUID(announcement_id))
        .values(scheduled_for=datetime.now(UTC) - timedelta(minutes=1))
    )
    await session.flush()


class TestNews:
    async def test_news_skips_who_turned_it_off(
        self, client, admin, auth_headers, family, bot
    ) -> None:
        headers = auth_headers(admin)
        important_before = await _audience(client, headers)
        news_before = (
            await client.get(f"{URL}/audience", params={"kind": "news"}, headers=headers)
        ).json()

        await family()
        await family(news_opt_out=True)

        important = await _audience(client, headers)
        news = (
            await client.get(f"{URL}/audience", params={"kind": "news"}, headers=headers)
        ).json()
        assert important["total"] - important_before["total"] == 2
        assert important["opted_out"] == 0
        assert news["kind"] == "news"
        assert news["total"] - news_before["total"] == 1
        assert news["opted_out"] - news_before["opted_out"] == 1

    async def test_news_say_so_and_how_to_turn_them_off(
        self, client, admin, auth_headers, family, bot
    ) -> None:
        await family()
        response = await client.post(
            f"{URL}/check", json=_draft(kind="news"), headers=auth_headers(admin)
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["preview_ru"].startswith("📰 Новости клиники")
        assert body["preview_ru"].endswith("Новости можно отключить в приложении: ⚙️ Настройки.")
        assert body["preview_uz"].startswith("📰 Klinika yangiliklari")

    async def test_sent_news_does_not_reach_who_turned_it_off(
        self, client, session, admin, auth_headers, family, bot
    ) -> None:
        reader = await family()
        silent = await family(news_opt_out=True)
        response = await client.post(URL, json=_draft(kind="news"), headers=auth_headers(admin))
        assert response.status_code == 201, response.text
        assert response.json()["kind"] == "news"
        chats = set(
            await session.scalars(
                select(AnnouncementDelivery.chat_id).where(
                    AnnouncementDelivery.announcement_id == uuid.UUID(response.json()["id"])
                )
            )
        )
        assert reader in chats
        assert silent not in chats


class TestSchedule:
    async def test_scheduled_waits_without_recipients(
        self, client, session, admin, auth_headers, family, bot, enqueued
    ) -> None:
        await family()
        response = await client.post(
            URL, json=_draft(scheduled_for=_tomorrow_at(10)), headers=auth_headers(admin)
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["status"] == "scheduled"
        assert body["started_at"] is None
        assert body["counts"]["total"] == 0
        assert not [task for task, _ in enqueued if task == "send_announcement"]
        logged = (
            await session.scalars(
                select(AuditLog).where(AuditLog.entity_id == uuid.UUID(body["id"]))
            )
        ).one()
        assert logged.action == "announcement_scheduled"
        assert logged.after["scheduled_for"] is not None

    @pytest.mark.parametrize(
        ("when", "why"),
        [
            (lambda: (datetime.now(UTC) - timedelta(hours=1)).isoformat(), "прошло"),
            (lambda: _tomorrow_at(23, 30), "ночью"),
            (lambda: _tomorrow_at(6, 0), "ночью"),
            (lambda: (datetime.now(UTC) + timedelta(days=40)).isoformat(), "30 дней"),
        ],
    )
    async def test_refuses_a_bad_time(
        self, client, admin, auth_headers, family, bot, when, why
    ) -> None:
        await family()
        response = await client.post(
            f"{URL}/check", json=_draft(scheduled_for=when()), headers=auth_headers(admin)
        )
        assert response.status_code == 422, response.text
        error = response.json()["error"]
        assert error["details"]["field"] == "scheduled_for"
        assert why in error["message"]

    async def test_time_without_zone_is_refused(
        self, client, admin, auth_headers, family, bot
    ) -> None:
        await family()
        response = await client.post(
            f"{URL}/check",
            json=_draft(scheduled_for="2030-01-01T10:00:00"),
            headers=auth_headers(admin),
        )
        assert response.status_code == 422

    async def test_scheduling_does_not_wait_for_the_one_going_out(
        self, client, admin, auth_headers, family, bot
    ) -> None:
        await family()
        headers = auth_headers(admin)
        assert (await client.post(URL, json=_draft(), headers=headers)).status_code == 201
        later = await client.post(URL, json=_draft(scheduled_for=_tomorrow_at(10)), headers=headers)
        assert later.status_code == 201, later.text

    async def test_cancel_before_its_time(
        self, client, session, admin, auth_headers, family, bot
    ) -> None:
        await family()
        headers = auth_headers(admin)
        created = (
            await client.post(URL, json=_draft(scheduled_for=_tomorrow_at(10)), headers=headers)
        ).json()
        cancelled = await client.post(f"{URL}/{created['id']}/stop", headers=headers)
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == "cancelled"
        again = await client.post(f"{URL}/{created['id']}/stop", headers=headers)
        assert again.status_code == 409
        actions = set(
            await session.scalars(
                select(AuditLog.action).where(AuditLog.entity_id == uuid.UUID(created["id"]))
            )
        )
        assert actions == {"announcement_scheduled", "announcement_cancelled"}

        await _make_due(session, created["id"])
        assert await repo.start_due(session, datetime.now(UTC), TZ_NAME) is None


class TestStartDue:
    async def test_takes_the_families_of_the_day_it_starts(
        self, client, session, admin, auth_headers, family, bot
    ) -> None:
        await _make_old(session)
        await family()
        created = (
            await client.post(
                URL,
                json=_draft(kind="news", scheduled_for=_tomorrow_at(10)),
                headers=auth_headers(admin),
            )
        ).json()
        joined_later = await family()
        opted_out = await family(news_opt_out=True)
        await _make_due(session, created["id"])

        started = await repo.start_due(session, datetime.now(UTC), TZ_NAME)
        assert started is not None and str(started.id) == created["id"]
        assert started.status == "sending"
        assert started.started_at is not None
        chats = set(
            await session.scalars(
                select(AnnouncementDelivery.chat_id).where(
                    AnnouncementDelivery.announcement_id == started.id
                )
            )
        )
        assert joined_later in chats
        assert opted_out not in chats

    async def test_waits_for_the_one_going_out_and_the_interval(
        self, client, session, admin, auth_headers, family, bot
    ) -> None:
        await _make_old(session)
        await family()
        headers = auth_headers(admin)
        scheduled = (
            await client.post(URL, json=_draft(scheduled_for=_tomorrow_at(10)), headers=headers)
        ).json()
        assert (await client.post(URL, json=_draft(), headers=headers)).status_code == 201
        await _make_due(session, scheduled["id"])

        assert await repo.start_due(session, datetime.now(UTC), TZ_NAME) is None  # still sending
        await session.execute(
            update(Announcement).where(Announcement.status == "sending").values(status="done")
        )
        assert await repo.start_due(session, datetime.now(UTC), TZ_NAME) is None  # too soon
        await _make_old(session)
        started = await repo.start_due(session, datetime.now(UTC), TZ_NAME)
        assert started is not None and str(started.id) == scheduled["id"]


FAMILY_URL = "/api/v1/users/me/announcements"
NOTIFICATIONS_URL = "/api/v1/users/me/notifications"


async def _sent(session, admin, *, kind="important", started_at=None, status="done", **texts):
    item = await repo.create(
        session,
        created_by=admin.id,
        text_ru=texts.get("text_ru", "Клиника закрыта 1 января."),
        text_uz=texts.get("text_uz", "Klinika 1-yanvar yopiq."),
        button_url=None,
        button_label_ru=None,
        button_label_uz=None,
        kind=kind,
        recipients={},
    )
    item.status = status
    if started_at is not None:
        item.started_at = started_at
    await session.flush()
    return item


class TestFamilyList:
    async def test_in_the_readers_language_newest_first(
        self, client, session, admin, make_user, auth_headers
    ) -> None:
        parent = await make_user(UserRole.PARENT)
        parent.language = "uz"
        first = await _sent(session, admin)
        second = await _sent(session, admin, kind="news", text_ru="Новый рецепт")
        await session.flush()

        response = await client.get(FAMILY_URL, headers=auth_headers(parent))
        assert response.status_code == 200, response.text
        body = response.json()
        ids = [item["id"] for item in body["items"]]
        assert ids.index(str(second.id)) < ids.index(str(first.id))
        mine = next(item for item in body["items"] if item["id"] == str(first.id))
        assert mine["text"] == "Klinika 1-yanvar yopiq."
        assert mine["unread"] is True
        assert body["unread"] >= 2

    async def test_called_off_and_waiting_ones_are_not_listed(
        self, client, session, admin, make_user, auth_headers
    ) -> None:
        parent = await make_user(UserRole.PARENT)
        stopped = await _sent(session, admin, status="stopped")
        scheduled = await repo.create(
            session,
            created_by=admin.id,
            text_ru="Потом",
            text_uz=None,
            button_url=None,
            button_label_ru=None,
            button_label_uz=None,
            scheduled_for=datetime.now(UTC) + timedelta(days=1),
        )
        await session.flush()
        ids = {
            item["id"]
            for item in (await client.get(FAMILY_URL, headers=auth_headers(parent))).json()["items"]
        }
        assert str(stopped.id) not in ids
        assert str(scheduled.id) not in ids

    async def test_seen_clears_the_mark(
        self, client, session, admin, make_user, auth_headers
    ) -> None:
        parent = await make_user(UserRole.PARENT)
        await _sent(session, admin)
        headers = auth_headers(parent)
        assert (await client.get(FAMILY_URL, headers=headers)).json()["unread"] >= 1

        seen = await client.post(f"{FAMILY_URL}/seen", headers=headers)
        assert seen.status_code == 200, seen.text
        assert seen.json()["unread"] == 0
        assert not [item for item in seen.json()["items"] if item["unread"]]

    async def test_before_the_account_nothing_is_unread(
        self, client, session, admin, make_user, auth_headers
    ) -> None:
        parent = await make_user(UserRole.PARENT)
        old = await _sent(session, admin, started_at=datetime.now(UTC) - timedelta(days=60))
        await session.execute(
            update(type(parent))
            .where(type(parent).id == parent.id)
            .values(created_at=datetime.now(UTC) - timedelta(days=1))
        )
        body = (await client.get(FAMILY_URL, headers=auth_headers(parent))).json()
        listed = next(item for item in body["items"] if item["id"] == str(old.id))
        assert listed["unread"] is False

    async def test_news_turned_off_does_not_count(
        self, client, session, admin, make_user, auth_headers
    ) -> None:
        parent = await make_user(UserRole.PARENT)
        parent.news_opt_out = True
        headers = auth_headers(parent)
        await client.post(f"{FAMILY_URL}/seen", headers=headers)
        news = await _sent(session, admin, kind="news")
        body = (await client.get(FAMILY_URL, headers=headers)).json()
        assert body["unread"] == 0
        listed = next(item for item in body["items"] if item["id"] == str(news.id))
        assert listed["unread"] is False

    @pytest.mark.parametrize("role", [UserRole.DOCTOR, UserRole.DIETITIAN, UserRole.ADMIN])
    async def test_families_only(self, client, make_user, auth_headers, role) -> None:
        headers = auth_headers(await make_user(role))
        assert (await client.get(FAMILY_URL, headers=headers)).status_code == 403
        assert (await client.post(f"{FAMILY_URL}/seen", headers=headers)).status_code == 403
        assert (await client.get(NOTIFICATIONS_URL, headers=headers)).status_code == 403
        assert (
            await client.put(NOTIFICATIONS_URL, json={"news": False}, headers=headers)
        ).status_code == 403


class TestNotifications:
    async def test_news_on_by_default_and_turned_off_with_a_record(
        self, client, session, make_user, auth_headers
    ) -> None:
        parent = await make_user(UserRole.PARENT)
        headers = auth_headers(parent)
        assert (await client.get(NOTIFICATIONS_URL, headers=headers)).json() == {"news": True}

        off = await client.put(NOTIFICATIONS_URL, json={"news": False}, headers=headers)
        assert off.status_code == 200, off.text
        assert off.json() == {"news": False}
        await session.refresh(parent)
        assert parent.news_opt_out is True
        logged = (
            await session.scalars(
                select(AuditLog).where(
                    AuditLog.entity_id == parent.id, AuditLog.action == "notifications_changed"
                )
            )
        ).one()
        assert logged.after == {"news": False}

        # The same value again changes nothing and logs nothing.
        await client.put(NOTIFICATIONS_URL, json={"news": False}, headers=headers)
        count = await session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.entity_id == parent.id, AuditLog.action == "notifications_changed")
        )
        assert count == 1

    async def test_unknown_fields_are_refused(self, client, make_user, auth_headers) -> None:
        headers = auth_headers(await make_user(UserRole.PARENT))
        response = await client.put(
            NOTIFICATIONS_URL, json={"news": False, "important": False}, headers=headers
        )
        assert response.status_code == 422


class TestStartDueGuards:
    async def _scheduled(self, client, session, admin, auth_headers, *, due: datetime) -> str:
        created = (
            await client.post(
                URL, json=_draft(scheduled_for=_tomorrow_at(10)), headers=auth_headers(admin)
            )
        ).json()
        await session.execute(
            update(Announcement)
            .where(Announcement.id == uuid.UUID(created["id"]))
            .values(scheduled_for=due)
        )
        await session.flush()
        return created["id"]

    async def test_not_at_night(
        self, client, session, admin, auth_headers, family, bot, monkeypatch
    ) -> None:
        monkeypatch.undo()  # the real hours
        monkeypatch.setattr(service.telegram_bot, "credentials", bot_credentials(bot))
        await _make_old(session)
        await family()
        night = datetime.combine(datetime.now(TZ).date(), time(23, 30), tzinfo=TZ)
        announcement_id = await self._scheduled(
            client, session, admin, auth_headers, due=night - timedelta(minutes=1)
        )
        assert await repo.start_due(session, night, TZ_NAME) is None
        item = await session.get(Announcement, uuid.UUID(announcement_id))
        assert item is not None and item.status == "scheduled"

    async def test_too_late_is_called_off(
        self, client, session, admin, auth_headers, family, bot
    ) -> None:
        await _make_old(session)
        await family()
        announcement_id = await self._scheduled(
            client, session, admin, auth_headers, due=datetime.now(UTC) - timedelta(hours=4)
        )
        assert await repo.start_due(session, datetime.now(UTC), TZ_NAME) is None
        item = await session.get(Announcement, uuid.UUID(announcement_id))
        assert item is not None
        await session.refresh(item)
        assert (item.status, item.stop_reason) == ("cancelled", "missed")
        listed = (await client.get(URL, headers=auth_headers(admin))).json()["items"]
        shown = next(row for row in listed if row["id"] == announcement_id)
        assert shown["stop_reason"] == "missed"


class TestSkipGone:
    async def test_news_turned_off_since_is_skipped(
        self, client, session, admin, auth_headers, family, bot, make_user
    ) -> None:
        reader = await family()
        response = await client.post(URL, json=_draft(kind="news"), headers=auth_headers(admin))
        announcement_id = uuid.UUID(response.json()["id"])
        account = (
            await session.scalars(select(TelegramAccount).where(TelegramAccount.chat_id == reader))
        ).one()
        parent = await session.get(type(admin), account.parent_id)
        assert parent is not None
        parent.news_opt_out = True
        await session.flush()

        await repo.skip_gone(session, announcement_id, "news")
        status = await session.scalar(
            select(AnnouncementDelivery.status).where(
                AnnouncementDelivery.announcement_id == announcement_id,
                AnnouncementDelivery.chat_id == reader,
            )
        )
        assert status == "skipped"

    async def test_all_news_turned_off_says_so(
        self, client, admin, auth_headers, family, bot, session
    ) -> None:
        await session.execute(update(type(admin)).values(news_opt_out=True))
        await family(news_opt_out=True)
        response = await client.post(URL, json=_draft(kind="news"), headers=auth_headers(admin))
        assert response.status_code == 409
        assert "отключили новости" in response.json()["error"]["message"]


class TestMiniAppContract:
    """The Mini App reads these shapes (`apps/miniapp/src/features/announcements`)."""

    async def test_shapes(self, client, session, admin, make_user, auth_headers) -> None:
        parent = await make_user(UserRole.PARENT)
        await _sent(session, admin)
        headers = auth_headers(parent)
        body = (await client.get(FAMILY_URL, headers=headers)).json()
        assert set(body) == {"items", "unread"}
        assert set(body["items"][0]) == {
            "id",
            "kind",
            "text",
            "button_url",
            "button_label",
            "sent_at",
            "unread",
        }
        seen = (await client.post(f"{FAMILY_URL}/seen", headers=headers)).json()
        assert set(seen) == {"items", "unread"}
        assert (await client.get(NOTIFICATIONS_URL, headers=headers)).json() == {"news": True}


# --- Stage 3: families on therapy, staff banner, Uzbek draft ------------------


async def _end_therapy(session, chat_id: int) -> None:
    from core.models import MedicalProfile
    from core.models.enums import TherapyEndReason

    links = (
        await session.scalars(select(TelegramAccount).where(TelegramAccount.chat_id == chat_id))
    ).all()
    for link in links:
        session.add(
            MedicalProfile(
                patient_id=link.patient_id,
                therapy_ended_on=datetime.now(UTC).date(),
                therapy_end_reason=TherapyEndReason.COURSE_COMPLETED,
            )
        )
    await session.flush()


class TestOnTherapy:
    async def test_only_children_whose_therapy_goes_on(
        self, client, session, admin, auth_headers, family, bot
    ) -> None:
        await _make_old(session)
        on = await family()
        ended = await family()
        await _end_therapy(session, ended)
        headers = auth_headers(admin)

        everyone = (
            await client.get(f"{URL}/audience", params={"audience": "families"}, headers=headers)
        ).json()
        therapy = (
            await client.get(f"{URL}/audience", params={"audience": "on_therapy"}, headers=headers)
        ).json()
        assert therapy["audience"] == "on_therapy"
        assert everyone["total"] - therapy["total"] >= 1

        sent = await client.post(URL, json=_draft(audience="on_therapy"), headers=headers)
        assert sent.status_code == 201, sent.text
        assert sent.json()["audience"] == "on_therapy"
        chats = set(
            await session.scalars(
                select(AnnouncementDelivery.chat_id).where(
                    AnnouncementDelivery.announcement_id == uuid.UUID(sent.json()["id"])
                )
            )
        )
        assert on in chats
        assert ended not in chats


STAFF_URL = "/api/v1/users/me/staff-announcement"


class TestStaffBanner:
    async def test_shown_to_staff_until_closed_and_never_to_families(
        self, client, session, admin, make_user, auth_headers, bot, enqueued
    ) -> None:
        bot["token"] = ""  # a banner needs no bot
        doctor = await make_user(UserRole.DOCTOR)
        parent = await make_user(UserRole.PARENT)
        response = await client.post(
            URL,
            json=_draft(
                audience="staff",
                kind="news",
                text_ru="С понедельника новый раздел «Объявления».",
                text_uz="Bu yerda bo‘lmasligi kerak.",
            ),
            headers=auth_headers(admin),
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert (body["audience"], body["kind"], body["status"]) == ("staff", "important", "done")
        assert body["text_uz"] is None
        assert body["counts"]["total"] == 0
        assert not [task for task, _ in enqueued if task == "send_announcement"]

        banner = (await client.get(STAFF_URL, headers=auth_headers(doctor))).json()["banner"]
        assert banner["id"] == body["id"]
        assert banner["text"] == "С понедельника новый раздел «Объявления»."

        family_list = (await client.get(FAMILY_URL, headers=auth_headers(parent))).json()
        assert body["id"] not in {item["id"] for item in family_list["items"]}

        closed = await client.post(f"{STAFF_URL}/seen", headers=auth_headers(doctor))
        assert closed.status_code == 200
        assert closed.json() == {"banner": None}

    async def test_does_not_hold_back_the_families(
        self, client, session, admin, auth_headers, family, bot
    ) -> None:
        await _make_old(session)
        await family()
        headers = auth_headers(admin)
        staff = await client.post(URL, json=_draft(audience="staff"), headers=headers)
        assert staff.status_code == 201
        families = await client.post(URL, json=_draft(), headers=headers)
        assert families.status_code == 201, families.text

    async def test_staff_audience_counts_people(
        self, client, admin, make_user, auth_headers
    ) -> None:
        headers = auth_headers(admin)
        before = (
            await client.get(f"{URL}/audience", params={"audience": "staff"}, headers=headers)
        ).json()["total"]
        await make_user(UserRole.DIETITIAN)
        await make_user(UserRole.PARENT)
        after = (
            await client.get(f"{URL}/audience", params={"audience": "staff"}, headers=headers)
        ).json()
        assert after["total"] - before == 1
        assert after["uz"] == 0

    async def test_parents_have_no_banner(self, client, make_user, auth_headers) -> None:
        headers = auth_headers(await make_user(UserRole.PARENT))
        assert (await client.get(STAFF_URL, headers=headers)).status_code == 403
        assert (await client.post(f"{STAFF_URL}/seen", headers=headers)).status_code == 403


TRANSLATE_URL = f"{URL}/translate"


@pytest.fixture
def translator(monkeypatch):
    from api.services import queue as queue_service

    state: dict = {"answer": None, "calls": []}

    async def run(task, *args, timeout_s):
        state["calls"].append((task, args))
        return state["answer"]

    monkeypatch.setattr(queue_service, "run", run)
    return state


class TestTranslate:
    async def test_draft_lands_in_the_form_and_nothing_is_stored(
        self, client, session, admin, auth_headers, translator
    ) -> None:
        translator["answer"] = {
            "status": "ok",
            "text_uz": "Botni almashtirdik: https://t.me/ketocare_new_bot",
            "button_label_uz": "Ochish",
            "ai_job_id": str(uuid.uuid4()),
        }
        before = await session.scalar(select(func.count()).select_from(Announcement))
        response = await client.post(
            TRANSLATE_URL,
            json={
                "text_ru": "Мы сменили бота: https://t.me/ketocare_new_bot",
                "button_label_ru": "Открыть",
            },
            headers=auth_headers(admin),
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["text_uz"].startswith("Botni almashtirdik")
        assert body["button_label_uz"] == "Ochish"
        assert body["warnings"] == []
        task, args = translator["calls"][0]
        assert task == "translate_announcement"
        assert args[0] == str(admin.id)
        assert await session.scalar(select(func.count()).select_from(Announcement)) == before

    async def test_a_lost_link_is_flagged(self, client, admin, auth_headers, translator) -> None:
        translator["answer"] = {"status": "ok", "text_uz": "Botni almashtirdik.", "ai_job_id": None}
        response = await client.post(
            TRANSLATE_URL,
            json={"text_ru": "Мы сменили бота: https://t.me/ketocare_new_bot"},
            headers=auth_headers(admin),
        )
        assert response.json()["warnings"] == ["links_differ"]
        assert response.json()["button_label_uz"] is None

    @pytest.mark.parametrize(
        ("answer", "status"),
        [({"status": "limited", "message": "Хватит"}, 429), ({"status": "unavailable"}, 503)],
    )
    async def test_refusals(self, client, admin, auth_headers, translator, answer, status) -> None:
        translator["answer"] = answer
        response = await client.post(
            TRANSLATE_URL, json={"text_ru": "Клиника закрыта."}, headers=auth_headers(admin)
        )
        assert response.status_code == status

    @pytest.mark.parametrize("role", [UserRole.DOCTOR, UserRole.DIETITIAN, UserRole.PARENT])
    async def test_administrator_only(self, client, make_user, auth_headers, role) -> None:
        response = await client.post(
            TRANSLATE_URL,
            json={"text_ru": "Клиника закрыта."},
            headers=auth_headers(await make_user(role)),
        )
        assert response.status_code == 403


class TestCabinetContract:
    """The cabinet reads these shapes: the staff banner
    (`apps/web/src/features/auth/StaffAnnouncement.tsx`) and the Uzbek draft
    (`apps/web/src/features/admin/AnnouncementsPanel.tsx`)."""

    async def test_staff_banner_shape(
        self, client, session, admin, make_user, auth_headers, bot
    ) -> None:
        doctor = await make_user(UserRole.DOCTOR)
        await client.post(URL, json=_draft(audience="staff"), headers=auth_headers(admin))
        body = (await client.get(STAFF_URL, headers=auth_headers(doctor))).json()
        assert set(body) == {"banner"}
        assert set(body["banner"]) == {
            "id",
            "text",
            "button_url",
            "button_label",
            "sent_at",
            "author_name",
        }

    async def test_translation_shape(self, client, admin, auth_headers, translator) -> None:
        translator["answer"] = {"status": "ok", "text_uz": "Klinika yopiq.", "ai_job_id": None}
        body = (
            await client.post(
                TRANSLATE_URL, json={"text_ru": "Клиника закрыта."}, headers=auth_headers(admin)
            )
        ).json()
        assert set(body) == {"text_uz", "button_label_uz", "warnings", "ai_job_id"}


class TestStage3ReviewFixes:
    async def test_on_therapy_is_not_listed_to_a_family_whose_therapy_ended(
        self, client, session, admin, make_user, make_patient, auth_headers
    ) -> None:
        from core.models import ParentPatient

        async def parent_of_child(*, ended: bool):
            parent = await make_user(UserRole.PARENT)
            patient = await make_patient()
            session.add(ParentPatient(parent_id=parent.id, patient_id=patient.id))
            if ended:
                from core.models import MedicalProfile
                from core.models.enums import TherapyEndReason

                session.add(
                    MedicalProfile(
                        patient_id=patient.id,
                        therapy_ended_on=datetime.now(UTC).date(),
                        therapy_end_reason=TherapyEndReason.COURSE_COMPLETED,
                    )
                )
            await session.flush()
            return parent

        going_on = await parent_of_child(ended=False)
        ended = await parent_of_child(ended=True)
        item = await repo.create(
            session,
            created_by=admin.id,
            text_ru="Семьям на терапии: не забудьте кетоны.",
            text_uz=None,
            button_url=None,
            button_label_ru=None,
            button_label_uz=None,
            target="on_therapy",
            recipients={},
        )
        await session.flush()

        def ids(body):
            return {row["id"] for row in body["items"]}

        seen_on = (await client.get(FAMILY_URL, headers=auth_headers(going_on))).json()
        seen_ended = (await client.get(FAMILY_URL, headers=auth_headers(ended))).json()
        assert str(item.id) in ids(seen_on)
        assert str(item.id) not in ids(seen_ended)
        assert seen_ended["unread"] == 0

    async def test_a_banner_shown_by_mistake_comes_down(
        self, client, session, admin, make_user, auth_headers, bot
    ) -> None:
        doctor = await make_user(UserRole.DOCTOR)
        headers = auth_headers(admin)
        shown = (await client.post(URL, json=_draft(audience="staff"), headers=headers)).json()
        withdrawn = await client.post(f"{URL}/{shown['id']}/stop", headers=headers)
        assert withdrawn.status_code == 200, withdrawn.text
        assert withdrawn.json()["status"] == "stopped"
        assert (await client.get(STAFF_URL, headers=auth_headers(doctor))).json() == {
            "banner": None
        }

    async def test_a_scheduled_banner_does_not_wait_for_families(
        self, client, session, admin, auth_headers, family, bot
    ) -> None:
        await _make_old(session)
        await family()
        headers = auth_headers(admin)
        banner = (
            await client.post(
                URL, json=_draft(audience="staff", scheduled_for=_tomorrow_at(10)), headers=headers
            )
        ).json()
        assert (await client.post(URL, json=_draft(), headers=headers)).status_code == 201
        await _make_due(session, banner["id"])
        started = await repo.start_due(session, datetime.now(UTC), TZ_NAME)
        assert started is not None and str(started.id) == banner["id"]
        assert started.status == "done"

    async def test_blank_text_is_not_sent_to_the_model(
        self, client, admin, auth_headers, translator
    ) -> None:
        response = await client.post(
            TRANSLATE_URL, json={"text_ru": "   "}, headers=auth_headers(admin)
        )
        assert response.status_code == 422
        assert response.json()["error"]["details"]["field"] == "text_ru"
        assert translator["calls"] == []

    async def test_a_lost_phone_is_flagged(self, client, admin, auth_headers, translator) -> None:
        translator["answer"] = {"status": "ok", "text_uz": "Qo‘ng‘iroq qiling.", "ai_job_id": None}
        response = await client.post(
            TRANSLATE_URL, json={"text_ru": "Звоните 123-45-67."}, headers=auth_headers(admin)
        )
        assert response.json()["warnings"] == ["links_differ"]
