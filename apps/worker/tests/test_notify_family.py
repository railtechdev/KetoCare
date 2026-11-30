"""Уведомление семьи о новом назначении (раздел 5.4 ТЗ).

Проверяется главным образом то, чего в тексте быть НЕ должно: раздел 7.5 ТЗ
запрещает боту показывать параметры назначения. Запрет не формальный — чат мог
быть привязан к групповому, и кетосоотношение с калорийностью ушли бы всем его
участникам.
"""

from __future__ import annotations

import re
from typing import Any

from worker.reminders.notify import NOTICE


async def _env_token(settings: Any) -> str:
    return str(settings.bot_token)


class TestNoticeText:
    def test_carries_no_numbers(self) -> None:
        """Ни кетосоотношения, ни калорийности, ни граммов (раздел 7.5 ТЗ)."""

        assert re.search(r"\d", NOTICE) is None

    def test_says_the_prescription_changed(self) -> None:
        # Формулировка раздела 5.4 ТЗ: «Врач обновил назначение».
        assert "назначение" in NOTICE.lower()

    def test_sends_the_family_to_the_app(self) -> None:
        """Без этого сообщение читается как справка, а не как повод действовать.

        В приложение, а не в кабинет: у взрослых из Telegram кабинета чаще
        всего нет, а план дня собирается в приложении (ADR-0041).
        """

        assert "приложени" in NOTICE.lower()
        assert "кабинет" not in NOTICE.lower()
        assert "меню" in NOTICE.lower()

    def test_covers_every_day_composed_ahead(self) -> None:
        """Не только «сегодня и завтра»: меню составляют на пять дней вперёд.

        Неделю собирает диетолог, и семья в приложении видит её всю (Р3 аудита
        Mini App). Дни после завтра, собранные под старые цели, сообщение
        оставляло бы без внимания.
        """

        assert "завтра" not in NOTICE.lower()
        assert "дни вперёд" in NOTICE.lower()

    def test_carries_no_names(self) -> None:
        """Чат привязан к одному ребёнку — называть его по имени незачем."""

        assert "ребён" not in NOTICE.lower()


class TestPrescriptionStartsLater:
    """Версия с датой начала позже сегодня (правило действующего назначения)."""

    def test_names_the_start_date_and_keeps_today(self) -> None:
        from datetime import date

        from worker.reminders.notify import prescription_notice

        text = prescription_notice("ru", date(2026, 11, 20))
        assert "20 ноября" in text
        assert "по прежнему" in text
        # Ни одного параметра назначения: единственные цифры — дата.
        assert re.findall(r"\d+", text) == ["20"]

    def test_immediate_version_keeps_the_old_text(self) -> None:
        from worker.reminders.notify import prescription_notice

        assert prescription_notice("ru", None) == NOTICE

    def test_uzbek(self) -> None:
        from datetime import date

        from worker.reminders.notify import prescription_notice

        assert "20-noyabrdan" in prescription_notice("uz", date(2026, 11, 20))


class TestFamilyJoined:
    """Уведомление о новом близком (ADR-0043)."""

    def test_names_the_newcomer_and_who_invited(self) -> None:
        from worker.reminders.notify import joined_notice

        text = joined_notice(newcomer_name="Мария", inviter_name="Анна")
        assert "Мария" in text and "Анна" in text

    def test_says_where_to_close_access(self) -> None:
        """Сообщение без следующего шага — тревога без выхода."""
        from worker.reminders.notify import joined_notice

        text = joined_notice(newcomer_name="Мария", inviter_name=None)
        assert "«Близкие»" in text
        assert "None" not in text

    def test_skips_the_newcomer_and_revoked_chats(self) -> None:
        import uuid
        from datetime import UTC, datetime
        from types import SimpleNamespace

        from worker.reminders.notify import joined_recipients

        mother, grandma = uuid.uuid4(), uuid.uuid4()
        links = [
            SimpleNamespace(parent_id=mother, chat_id=1, revoked_at=None),
            SimpleNamespace(parent_id=mother, chat_id=1, revoked_at=None),
            SimpleNamespace(parent_id=mother, chat_id=2, revoked_at=datetime.now(UTC)),
            SimpleNamespace(parent_id=grandma, chat_id=3, revoked_at=None),
        ]

        assert joined_recipients(links, newcomer_id=grandma) == [1]


class TestFamilyNudge:
    """Просьба специалиста отметить дневник (ADR-0046, аудит блокеров C5)."""

    def test_names_who_asks_and_nothing_else(self) -> None:
        from worker.reminders.notify import nudge_notice

        text = nudge_notice(specialist_name="Иванова Мария Петровна", specialist_role="doctor")

        assert text.startswith("Врач Иванова Мария Петровна просит")
        assert "дневник" in text
        # Ни чисел (раздел 7.5 ТЗ), ни упоминания ребёнка.
        assert re.search(r"\d", text) is None
        assert "ребён" not in text.lower()

    def test_role_in_words(self) -> None:
        from worker.reminders.notify import nudge_notice

        assert nudge_notice(specialist_name="А", specialist_role="dietitian").startswith(
            "Диетолог А "
        )
        assert nudge_notice(specialist_name="А", specialist_role="other").startswith(
            "Специалист А "
        )

    def test_recipients_are_live_chats_once(self) -> None:
        from datetime import UTC, datetime
        from types import SimpleNamespace

        from worker.reminders.notify import nudge_recipients

        links = [
            SimpleNamespace(chat_id=1, revoked_at=None),
            SimpleNamespace(chat_id=1, revoked_at=None),
            SimpleNamespace(chat_id=2, revoked_at=datetime.now(UTC)),
            SimpleNamespace(chat_id=3, revoked_at=None),
        ]

        assert nudge_recipients(links) == [1, 3]

    async def test_sends_to_every_live_chat_without_the_child_name(self, monkeypatch) -> None:
        import uuid
        from contextlib import asynccontextmanager
        from types import SimpleNamespace

        from worker.reminders import notify

        monkeypatch.setenv("BOT_TOKEN", "000000:test")

        @asynccontextmanager
        async def fake_session():
            yield object()

        monkeypatch.setattr(notify, "get_sessionmaker", lambda: fake_session)
        # The token is read from the cabinet through the database (ADR-0096).
        monkeypatch.setattr(notify, "effective_bot_token", _env_token)

        async def links(session, patient_id):
            return [
                SimpleNamespace(chat_id=10, revoked_at=None),
                SimpleNamespace(chat_id=20, revoked_at=None),
            ]

        monkeypatch.setattr(notify.telegram_repo, "list_links_for_patient", links)

        async def one_child_each(session, chat_ids):
            return dict.fromkeys(chat_ids, 1)

        monkeypatch.setattr(notify.telegram_repo, "children_per_chat", one_child_each)
        sent: list[tuple[int, str]] = []

        async def send(client, *, token, chat_id, text, **_):
            sent.append((chat_id, text))

        monkeypatch.setattr(notify, "send_message", send)

        delivered = await notify.notify_family_nudge(
            {}, str(uuid.uuid4()), "Петров Пётр", "dietitian"
        )

        assert delivered == 2
        assert [chat for chat, _ in sent] == [10, 20]
        assert all(text.startswith("Диетолог Петров Пётр") for _, text in sent)

    async def test_names_the_child_only_in_a_chat_of_several(self, monkeypatch) -> None:
        """ADR-0048: чат двоих детей получает имя ребёнка над текстом, остальные — нет."""

        import uuid
        from contextlib import asynccontextmanager
        from types import SimpleNamespace

        from worker.reminders import notify

        monkeypatch.setenv("BOT_TOKEN", "000000:test")

        @asynccontextmanager
        async def fake_session():
            yield object()

        monkeypatch.setattr(notify, "get_sessionmaker", lambda: fake_session)
        # The token is read from the cabinet through the database (ADR-0096).
        monkeypatch.setattr(notify, "effective_bot_token", _env_token)

        async def links(session, patient_id):
            return [
                SimpleNamespace(chat_id=10, revoked_at=None),
                SimpleNamespace(chat_id=20, revoked_at=None),
            ]

        async def counts(session, chat_ids):
            return {10: 2, 20: 1}

        async def patient(session, patient_id):
            return SimpleNamespace(full_name="Аня Иванова")

        monkeypatch.setattr(notify.telegram_repo, "list_links_for_patient", links)
        monkeypatch.setattr(notify.telegram_repo, "children_per_chat", counts)
        from worker.reminders import children

        monkeypatch.setattr(children.patients_repo, "get", patient)
        sent: dict[int, str] = {}

        async def send(client, *, token, chat_id, text, **_):
            sent[chat_id] = text

        monkeypatch.setattr(notify, "send_message", send)

        await notify.notify_family_nudge({}, str(uuid.uuid4()), "Петров Пётр", "dietitian")

        # Только имя, без фамилии — и только там, где детей двое.
        assert sent[10].startswith("👶 Аня\nДиетолог Петров Пётр")
        assert "Иванова" not in sent[10]
        assert sent[20].startswith("Диетолог Петров Пётр")


class TestMenuComposed:
    """Уведомление о плане дня от специалиста (ADR-0047)."""

    def test_names_the_specialist_role_and_date(self) -> None:
        from datetime import date

        from worker.reminders.notify import menu_composed_notice

        text = menu_composed_notice(
            composer_name="Анна Петровна", composer_role="dietitian", menu_date=date(2026, 10, 6)
        )
        assert text == (
            # Вкладки «Меню» нет с 12.11.2026: кнопка под сообщением ведёт
            # прямо в меню (аудит 26.11.2026, 4.4).
            "Анна Петровна, диетолог, составил(а) меню на 06.10. Откройте его кнопкой ниже."
        )

    def test_doctor_and_unknown_role(self) -> None:
        from datetime import date

        from worker.reminders.notify import menu_composed_notice

        day = date(2026, 10, 6)
        doctor = menu_composed_notice(composer_name="И", composer_role="doctor", menu_date=day)
        other = menu_composed_notice(composer_name="И", composer_role="admin", menu_date=day)
        assert ", врач," in doctor
        assert ", специалист," in other

    def test_carries_no_grams_ratio_or_child(self) -> None:
        """Только дата — никаких граммов и соотношения (раздел 7.5 ТЗ)."""
        from datetime import date

        from worker.reminders.notify import menu_composed_notice

        text = menu_composed_notice(
            composer_name="Анна", composer_role="doctor", menu_date=date(2026, 10, 6)
        )
        assert re.findall(r"\d+", text) == ["06", "10"]
        assert " г " not in text and ":" not in text
        assert "ребён" not in text.lower()

    def test_goes_to_live_chats_once(self) -> None:
        import uuid
        from datetime import UTC, datetime
        from types import SimpleNamespace

        from worker.reminders.notify import live_chats

        links = [
            SimpleNamespace(parent_id=uuid.uuid4(), chat_id=1, revoked_at=None),
            SimpleNamespace(parent_id=uuid.uuid4(), chat_id=1, revoked_at=None),
            SimpleNamespace(parent_id=uuid.uuid4(), chat_id=2, revoked_at=datetime.now(UTC)),
            SimpleNamespace(parent_id=uuid.uuid4(), chat_id=3, revoked_at=None),
        ]
        assert live_chats(links) == [1, 3]
