"""Draft of the Uzbek text of an announcement (ADR-0097, stage 3).

Contacts and links never reach the model and come back unchanged; the answer
is an envelope the API reads.
"""

from __future__ import annotations

import json
import uuid

from sqlalchemy.ext.asyncio import async_sessionmaker

from core.models.enums import AiJobKind
from core.repositories import ai_jobs as jobs_repo
from worker.ai.announcement import draft_translation, translate_announcement

from .test_ai_client import FakeBlock, FakeMessages, FakeResponse, FakeUsage, client_for

TEXT_RU = (
    "Мы сменили бота: https://t.me/ketocare_new_bot. "
    "Вопросы — @ketocare_help или по телефону +998 71 123-45-67."
)


def says(text: str) -> FakeMessages:
    return FakeMessages(
        FakeResponse(content=[FakeBlock(type="text", text=text)], usage=FakeUsage(200, 120))
    )


def answer(text_uz: str, label: str | None = "Yangi bot") -> str:
    return json.dumps({"text_uz": text_uz, "button_label_uz": label}, ensure_ascii=False)


class TestDraft:
    async def test_contacts_are_hidden_from_the_model_and_restored(
        self, sessionmaker: async_sessionmaker, user_id: uuid.UUID
    ) -> None:
        messages = says(answer("Botni almashtirdik: ⟦1⟧. Savollar — ⟦2⟧ yoki telefon orqali ⟦3⟧."))
        draft = await draft_translation(
            client_for(sessionmaker, messages),
            requested_by=user_id,
            text_ru=TEXT_RU,
            button_label_ru="Новый бот",
        )

        sent = json.dumps(messages.calls[0], ensure_ascii=False, default=str)
        for contact in ("ketocare_new_bot", "ketocare_help", "123-45-67"):
            assert contact not in sent
        assert draft["text_uz"] == (
            "Botni almashtirdik: https://t.me/ketocare_new_bot. "
            "Savollar — @ketocare_help yoki telefon orqali +998 71 123-45-67."
        )
        assert draft["button_label_uz"] == "Yangi bot"

        async with sessionmaker() as session:
            job = await jobs_repo.get(session, uuid.UUID(draft["ai_job_id"]))
        assert job is not None and job.kind == AiJobKind.ANNOUNCEMENT_TRANSLATION
        assert job.patient_id is None
        logged = json.dumps(job.input, ensure_ascii=False, default=str)
        for contact in ("ketocare_new_bot", "ketocare_help", "123-45-67"):
            assert contact not in logged

    async def test_no_label_asked_none_returned(
        self, sessionmaker: async_sessionmaker, user_id: uuid.UUID
    ) -> None:
        draft = await draft_translation(
            client_for(sessionmaker, says(answer("Klinika yopiq.", "Ochish"))),
            requested_by=user_id,
            text_ru="Клиника закрыта.",
            button_label_ru=None,
        )
        assert draft["button_label_uz"] is None

    async def test_an_invented_placeholder_is_dropped(
        self, sessionmaker: async_sessionmaker, user_id: uuid.UUID
    ) -> None:
        draft = await draft_translation(
            client_for(sessionmaker, says(answer("Klinika yopiq ⟦9⟧."))),
            requested_by=user_id,
            text_ru="Клиника закрыта.",
            button_label_ru=None,
        )
        assert draft["text_uz"] == "Klinika yopiq ."


class TestTask:
    async def test_envelope(self, monkeypatch, sessionmaker, user_id) -> None:
        monkeypatch.setattr(
            "worker.ai.announcement.build_ai_client",
            lambda: client_for(
                sessionmaker, says("```json\n" + answer("Klinika yopiq.") + "\n```")
            ),
        )
        result = await translate_announcement(
            {}, str(user_id), {"text_ru": "Клиника закрыта.", "button_label_ru": "Открыть"}
        )
        assert result["status"] == "ok"
        assert result["text_uz"] == "Klinika yopiq."

    async def test_not_json_is_unavailable(self, monkeypatch, sessionmaker, user_id) -> None:
        monkeypatch.setattr(
            "worker.ai.announcement.build_ai_client",
            lambda: client_for(sessionmaker, says("Вот перевод: Klinika yopiq.")),
        )
        result = await translate_announcement({}, str(user_id), {"text_ru": "Клиника закрыта."})
        assert result == {"status": "unavailable"}


class TestMarks:
    def test_a_city_number_is_protected_and_a_literal_mark_is_not_a_mark(self) -> None:
        from core.announcements import protect_marks, restore_marks

        text, marks = protect_marks("Звоните 123-45-67, пишите ⟦1⟧.")
        assert "123-45-67" not in text
        assert restore_marks(text, marks) == "Звоните 123-45-67, пишите [1]."
