"""Точка входа FastAPI (раздел 5.1 ТЗ). Базовый префикс `/api/v1`."""

from __future__ import annotations

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from core.config import get_settings
from core.observability import init_sentry

from .errors import register_exception_handlers, register_unhandled_error_middleware
from .ratelimit import register_rate_limiting
from .routers import (
    access_codes,
    admin,
    admin_ai,
    admin_announcements,
    admin_telegram,
    ai,
    ai_conversations,
    attachments,
    auth,
    calc,
    clinical,
    custom_dishes,
    dictionaries,
    dish_fit,
    family_announcements,
    food_standards,
    intake,
    kb_articles,
    knowledge_base,
    leads,
    letterhead,
    logs,
    menus,
    overview,
    patients,
    prescriptions,
    products,
    recipe_imports,
    recipes,
    reports,
    staff,
    summaries,
    telegram,
    therapy_course,
)
from .routers.health import router as monitor_health_router

API_PREFIX = "/api/v1"


def create_app() -> FastAPI:
    settings = get_settings()

    # До создания приложения: иначе ошибки, возникшие при подключении роутеров,
    # никуда не уйдут. Ничего не делает, пока SENTRY_DSN пуст.
    init_sentry("api")

    app = FastAPI(
        title="KetoCare API",
        version="0.1.0",
        description="API платформы сопровождения кетогенной диетотерапии.",
        # На стенде документация выключается (`API_DOCS=false`): перечень
        # маршрутов, схемы тел и коды ошибок, открытые кому угодно, — бесплатная
        # карта целей. В разработке она нужна, поэтому умолчание обратное.
        # Спецификацию для генерации клиента снимает `scripts/export_openapi.py`,
        # а не работающий сервер, — выключение ничего не ломает.
        openapi_url=f"{API_PREFIX}/openapi.json" if settings.api_docs else None,
        docs_url=f"{API_PREFIX}/docs" if settings.api_docs else None,
        redoc_url=None,
    )

    # Порядок важен: add_middleware добавляет слой снаружи предыдущих, поэтому
    # CORS регистрируется ПОСЛЕДНИМ и оказывается самым внешним — только так его
    # заголовки попадают в ответы, сформированные обработчиком 500 и лимитером.
    register_exception_handlers(app)
    register_unhandled_error_middleware(app)
    register_rate_limiting(app)

    # CORS — только кабинету. Раздел 11 ТЗ называет ещё Mini App, но Mini App
    # ходит в API своим же хостом (`tma.…/api`, относительный адрес в
    # `apps/miniapp/src/lib/api.ts`, прокси vite при разработке), и разрешение
    # ему ничего не давало, кроме риска: `tma.` и `app.` — один сайт, cookie
    # `lax` уходят и туда, и скрипт, внедрённый в Mini App, читал бы данные
    # кабинета того же браузера (Н18, SECURITY_REVIEW; TZ_RECONCILIATION, §11).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.web_origin],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    v1 = APIRouter(prefix=API_PREFIX)
    v1.include_router(auth.router)
    v1.include_router(ai.router)
    v1.include_router(ai_conversations.router)
    v1.include_router(patients.router)
    v1.include_router(access_codes.router)
    v1.include_router(attachments.router)
    v1.include_router(prescriptions.router)
    v1.include_router(products.router)
    v1.include_router(food_standards.router)
    v1.include_router(custom_dishes.router)
    v1.include_router(dish_fit.router)
    v1.include_router(calc.router)
    v1.include_router(leads.router)
    v1.include_router(logs.router)
    v1.include_router(menus.router)
    v1.include_router(overview.router)
    v1.include_router(recipe_imports.router)
    v1.include_router(recipes.router)
    v1.include_router(reports.router)
    v1.include_router(reports.jobs_router)
    v1.include_router(summaries.router)
    v1.include_router(clinical.router)
    v1.include_router(therapy_course.router)
    v1.include_router(intake.router)
    v1.include_router(dictionaries.router)
    v1.include_router(family_announcements.router)
    v1.include_router(family_announcements.staff_router)
    v1.include_router(staff.router)
    v1.include_router(admin.router)
    v1.include_router(admin_ai.router)
    v1.include_router(admin_telegram.router)
    v1.include_router(admin_announcements.router)
    v1.include_router(letterhead.router)
    v1.include_router(letterhead.admin_router)
    v1.include_router(knowledge_base.router)
    v1.include_router(kb_articles.clinical_router)
    v1.include_router(kb_articles.text_router)
    v1.include_router(kb_articles.admin_router)
    v1.include_router(telegram.router)
    v1.include_router(telegram.bot_router)
    v1.include_router(monitor_health_router)
    app.include_router(v1)

    @app.get("/health", tags=["service"], summary="Проверка живости")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
