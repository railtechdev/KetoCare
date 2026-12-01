"""ARQ-воркер KetoCare.

Задачи раздела 10.1 ТЗ подключаются по мере готовности этапов: сейчас здесь
`render_report` (раздел 15 п. 14), уборка файлов, напоминания, `parse_free_text`
(п. 19 этапа 4), `assistant_reply`, `doctor_summary` и `content_draft` (п. 21) —
то есть все задачи раздела 10.1.

Адрес Redis берётся из `core.config.Settings` — того же места, откуда его берёт
API. Своя `BaseSettings` у воркера читала только переменные процесса и не видела
`.env`: воркер молча слушал `localhost:6379`, пока API ставил задачи в Redis из
`.env`, и очередь никогда не сходилась. Один адрес — один источник.
"""

from typing import Any

from arq import cron, func
from arq.connections import RedisSettings

from core.config import Settings
from core.observability import init_sentry

from .ai.announcement import translate_announcement
from .ai.assistant import assistant_reply
from .ai.budget_watch import watch_ai_budgets
from .ai.content import content_draft
from .ai.parse import parse_free_text
from .ai.recipe_import import parse_recipe_file
from .ai.summary import doctor_summary
from .announcements import resume_announcements, send_announcement
from .maintenance import close_stuck_ai_jobs, purge_files, purge_idempotency_keys
from .reminders.notify import (
    notify_account_security,
    notify_family,
    notify_family_joined,
    notify_family_menu_composed,
    notify_family_nudge,
    notify_password_changed,
)
from .reminders.task import reminders_cron
from .reports.task import render_report

_settings = Settings()  # type: ignore[call-arg]

# Воркер падает молча: у него нет ни ответа клиенту, ни экрана. Отчёт, который
# не собрался ночью, обнаруживался утром по пустой ссылке. Ничего не делает,
# пока SENTRY_DSN пуст.
init_sentry("worker")


class WorkerSettingsARQ:
    functions: list[Any] = [
        render_report,
        notify_family,
        notify_family_joined,
        notify_family_nudge,
        notify_password_changed,
        notify_account_security,
        notify_family_menu_composed,
        parse_free_text,
        assistant_reply,
        doctor_summary,
        content_draft,
        parse_recipe_file,
        translate_announcement,
        # Hundreds of chats at 20 a second plus Telegram's pauses: longer than
        # the default five minutes; a cut-off run is resumed by the cron.
        func(send_announcement, timeout=1800),
    ]
    # Уборка файлов — ночью и раз в сутки: работа дисковая, торопиться некуда,
    # а днём том занят выдачей отчётов и вложений.
    cron_jobs: list[Any] = [
        cron(purge_files, hour=3, minute=30),
        # Раз в час, а не ночью: в сохранённом ответе данные ребёнка, и при
        # ночной уборке ключ, выданный после неё, пролежал бы почти двое суток
        # вместо обещанных (ADR-0035) — не дольше 25 часов.
        cron(purge_idempotency_keys, minute={45}),
        # Раз в час, а не ночью: пока строка висит в `RUNNING`, её бронь
        # занимает дневной бюджет — к вечеру помощник замолчал бы «по лимиту»
        # из-за вызова, оборвавшегося утром.
        cron(close_stuck_ai_jobs, minute={7}),
        # Каждые пять минут (раздел 10.1 ТЗ): напоминание в 07:30 должно уйти
        # в 07:30, а не в ближайший час.
        cron(reminders_cron, minute={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55}),
        # Every five minutes, offset from the reminders: a daily budget can go
        # from 80 % to empty within an hour of a large recipe file (ADR-0081).
        # Picks up an announcement a lost job left half-sent (ADR-0097).
        # Every minute: a scheduled announcement starts on time, not up to five late.
        cron(resume_announcements, second=30),
        cron(watch_ai_budgets, minute={2, 7, 12, 17, 22, 27, 32, 37, 42, 47, 52, 57}),
    ]
    redis_settings = RedisSettings.from_dsn(_settings.redis_url)
