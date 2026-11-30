"""Announcements from the clinic to families (ADR-0097).

Consumers: the cabinet (`/admin/announcements`,
`apps/web/src/features/admin/AnnouncementsPanel.tsx`) and the worker, which
reads the delivery rows written here (`apps/worker/src/worker/announcements.py`).

The local database may hold demo chats, so audiences are compared with the
count before the test, not with zero.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import func, select, update

from api.services import announcements as service
from core import telegram_bot
from core.models import Announcement, AnnouncementDelivery, AuditLog, TelegramAccount
from core.models.enums import UserRole
from core.repositories import telegram as telegram_repo

URL = "/api/v1/admin/announcements"

_chat_seq = iter(range(7_000_000_001, 7_000_999_999))


@pytest_asyncio.fixture
async def admin(make_user):
    return await make_user(UserRole.ADMIN)


@pytest.fixture
def bot(monkeypatch):
    """A bot is connected unless the test says otherwise."""

    state = {"token": "123456789:" + "A" * 35}

    async def credentials(session, settings):
        return telegram_bot.BotCredentials(
            token=state["token"], username="ketocare_bot", source="admin", bot_id=123456789
        )

    monkeypatch.setattr(service.telegram_bot, "credentials", credentials)
    return state


@pytest.fixture
def family(session, make_user, make_patient):
    """A parent with a Telegram chat; returns the chat id."""

    async def _make(*, language: str | None = None, children: int = 1, active: bool = True):
        parent = await make_user(UserRole.PARENT, is_active=active)
        parent.language = language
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

    await session.execute(
        update(Announcement).values(
            created_at=datetime.now(UTC) - timedelta(hours=1), status="done"
        )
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
