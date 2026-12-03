"""A fictional clinic for the user-manual screenshots (`docs/manuals`).

Run by `make manuals-screens` through the Playwright config
`apps/e2e/playwright.manuals.config.ts`; not meant to be called by hand.

The script owns its database: it DROPS and recreates `<name>_manuals` next to
the local development database, applies the migrations and fills it. The
working local database (full of e2e leftovers) is never touched, so the
screenshots show a tidy clinic, and repeated runs give the same picture.

Everything here is invented: names, birth dates, diary values. Real patients
live only on the production server, and screenshots are never taken there.

Environment:
    MANUALS_PASSWORD      password of every account (required)
    MANUALS_TOTP_SECRET   base32 second-factor secret of every staff account (required)
    DATABASE_URL          the local development database; the `_manuals` twin is derived from it
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import uuid
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from core.config import get_settings
from core.models import Patient, Product, ProductCategory, SeizureType, User
from core.models.enums import AccessCodePurpose, DiarySource, KetoneMethod, Sex, UserRole
from core.repositories import access_codes as access_codes_repo
from core.repositories import diary as diary_repo
from core.repositories import patients as patients_repo
from core.repositories import prescriptions as prescriptions_repo
from core.repositories import products as products_repo
from core.repositories import users as users_repo
from core.tools.db_guard import refuse_foreign_database

ROOT = Path(__file__).resolve().parents[2]
SUFFIX = "_manuals"

_ALLOW_HOST = "MANUALS_SEED_ALLOW"
_DANGER = (
    "The manuals seed DROPS its database and creates staff accounts with a\n"
    "known password and second-factor secret. It is meant for a local\n"
    "Postgres only."
)

ADMIN_EMAIL = "admin@clinic.example"
DOCTOR_EMAIL = "doctor@clinic.example"
DIETITIAN_EMAIL = "dietitian@clinic.example"
PARENT_EMAIL = "parent@clinic.example"

# Per 100 g, USDA FoodData Central (SR Legacy) — the same list as the demo seed.
PRODUCTS = [
    ("Масло сливочное", 717, 81.1, 0.9, 0.1, 0.0),
    ("Масло оливковое", 884, 100.0, 0.0, 0.0, 0.0),
    ("Сливки 33%", 337, 33.0, 2.5, 3.6, 0.0),
    ("Куриная грудка", 165, 3.6, 31.0, 0.0, 0.0),
    ("Яйцо куриное", 155, 10.6, 12.6, 1.1, 0.0),
    ("Лосось", 208, 13.4, 20.4, 0.0, 0.0),
    ("Авокадо", 160, 14.7, 2.0, 8.5, 6.7),
    ("Брокколи", 34, 0.4, 2.8, 6.6, 2.6),
    ("Шпинат", 23, 0.4, 2.9, 3.6, 2.2),
    ("Сыр чеддер", 402, 33.1, 24.9, 1.3, 0.0),
    ("Миндаль", 579, 49.9, 21.2, 21.6, 12.5),
    ("Кокосовое масло", 862, 99.1, 0.0, 0.0, 0.0),
]


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"{name} is not set (the Playwright config passes it).")
    return value


def manuals_url(database_url: str) -> str:
    """The `_manuals` twin of the development database URL."""
    url = make_url(database_url)
    name = url.database or "ketocare"
    if not name.endswith(SUFFIX):
        name += SUFFIX
    return url.set(database=name).render_as_string(hide_password=False)


async def recreate_database(url: str) -> None:
    target = make_url(url)
    assert target.database and target.database.endswith(SUFFIX), target.database
    admin = create_async_engine(target.set(database="postgres"), isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f'DROP DATABASE IF EXISTS "{target.database}" WITH (FORCE)'))
        await conn.execute(text(f'CREATE DATABASE "{target.database}"'))
    await admin.dispose()


def migrate(url: str) -> None:
    subprocess.run(
        ["uv", "run", "--project", str(ROOT), "alembic", "upgrade", "head"],
        cwd=ROOT / "packages" / "core",
        env={**os.environ, "DATABASE_URL": url},
        check=True,
        stdout=subprocess.DEVNULL,
    )


async def seed(url: str, password: str, totp_secret: str) -> None:
    from api.security import hash_password

    engine = create_async_engine(url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    password_hash = hash_password(password)

    async with maker() as session:

        async def user(role: UserRole, full_name: str, email: str) -> User:
            created = await users_repo.create(
                session, role=role, full_name=full_name, email=email, password_hash=password_hash
            )
            if role != UserRole.PARENT:
                created.totp_secret = totp_secret
            return created

        await user(UserRole.ADMIN, "Администратор клиники", ADMIN_EMAIL)
        doctor = await user(UserRole.DOCTOR, "Елена Петрова", DOCTOR_EMAIL)
        dietitian = await user(UserRole.DIETITIAN, "Нигора Алиева", DIETITIAN_EMAIL)
        parent = await user(UserRole.PARENT, "Мария Иванова", PARENT_EMAIL)
        await user(UserRole.DOCTOR, "Рустам Каримов", "neuro2@clinic.example")

        await _products(session, changed_by=dietitian.id)
        types = await _seizure_types(session)

        today = date.today()
        children = [
            # name, birth date, sex, height, prescription, days on therapy, last record (days ago)
            ("Аня Иванова", date(2019, 4, 12), Sex.F, 118.0, (3.0, 1200, 22.0, 16.0, 4), 45, 0),
            ("Тимур Рахимов", date(2021, 2, 3), Sex.M, 96.0, (4.0, 1000, 18.0, 8.0, 4), 30, 6),
            ("Амина Каримова", date(2017, 9, 21), Sex.F, 128.0, (3.5, 1400, 26.0, 12.0, 5), 60, 0),
            ("Лейла Юсупова", date(2018, 6, 30), Sex.F, 121.0, (3.0, 1300, 24.0, 14.0, 4), 90, 0),
            ("Саша Ким", date(2020, 11, 8), Sex.M, 104.0, None, 0, None),
        ]
        for index, (name, born, sex, height, rx, days, last) in enumerate(children):
            patient = await patients_repo.create(
                session, full_name=name, birth_date=born, sex=sex, height_cm=height, allergies=[]
            )
            await patients_repo.link_doctor(session, doctor_id=doctor.id, patient_id=patient.id)
            if rx is not None:
                await patients_repo.link_doctor(
                    session, doctor_id=dietitian.id, patient_id=patient.id
                )
                ratio, kcal, protein, carbs, meals = rx
                await prescriptions_repo.create(
                    session,
                    patient_id=patient.id,
                    ratio=ratio,
                    kcal_per_day=kcal,
                    protein_g=protein,
                    carbs_limit_g=carbs,
                    meals_per_day=meals,
                    author_id=doctor.id,
                    effective_from=today - timedelta(days=days),
                )
            if index == 0:
                await _family(session, patient=patient, doctor=doctor, parent=parent)
            if last is not None:
                await _diary(
                    session,
                    patient=patient,
                    author=parent if index == 0 else doctor,
                    days=min(days, 30),
                    skip_last=last,
                    seizure_types=types,
                    prolonged=index == 2,
                    seed=index,
                )

        await session.commit()
    await engine.dispose()


async def _products(session: AsyncSession, *, changed_by: uuid.UUID) -> None:
    category = await session.scalar(
        select(ProductCategory).where(ProductCategory.name_ru == "Основные")
    )
    if category is None:
        category = ProductCategory(name_ru="Основные", sort=100)
        session.add(category)
        await session.flush()
    for name, kcal, fat, protein, carbs, fiber in PRODUCTS:
        if await session.scalar(select(Product).where(Product.name_ru == name)) is not None:
            continue
        await products_repo.create(
            session,
            changed_by=changed_by,
            name_ru=name,
            category_id=category.id,
            kcal_100g=kcal,
            fat_100g=fat,
            protein_100g=protein,
            carbs_100g=carbs,
            fiber_100g=fiber,
            source="USDA FoodData Central",
            source_version="SR Legacy",
            verified_at=date(2026, 1, 1),
        )


async def _seizure_types(session: AsyncSession) -> list[SeizureType]:
    rows = await session.scalars(
        select(SeizureType)
        .where(SeizureType.retired.is_(False), SeizureType.code.in_(["ГТКП", "TA", "ГМП"]))
        .order_by(SeizureType.sort)
    )
    found = list(rows)
    if not found:
        raise SystemExit("No active seizure types — did the migrations seed the dictionary?")
    return found


async def _family(session: AsyncSession, *, patient: Patient, doctor: User, parent: User) -> None:
    """The family gets access the product way: a code from the card, redeemed."""
    code = await access_codes_repo.create(
        session, patient_id=patient.id, issued_by=doctor.id, purpose=AccessCodePurpose.FAMILY_MEMBER
    )
    assert await access_codes_repo.claim(session, code.code) is not None
    await patients_repo.link_parent(session, parent_id=parent.id, patient_id=patient.id)
    await access_codes_repo.mark_used_by(session, code=code.code, user_id=parent.id)


async def _diary(
    session: AsyncSession,
    *,
    patient: Patient,
    author: User,
    days: int,
    skip_last: int,
    seizure_types: list[SeizureType],
    prolonged: bool,
    seed: int,
) -> None:
    """Ketones climbing to a plateau, slowly falling weight, fewer seizures over time."""
    from core.models import KetoneLog, SeizureLog, WeightLog

    now = datetime.now(UTC)
    for back in range(days, skip_last - 1, -1):
        day = days - back
        # 08:00 in Tashkent (UTC+5).
        morning = datetime.combine(date.today() - timedelta(days=back), time(3), tzinfo=UTC)
        if morning > now:
            continue
        ketone = min(1.0 + day * 0.15, 3.4 + (seed % 3) * 0.2) - (0.3 if back % 5 == 0 else 0.0)
        await diary_repo.create(
            session,
            KetoneLog,
            patient_id=patient.id,
            occurred_at=morning,
            source=DiarySource.WEB,
            created_by=author.id,
            fields={"value": round(ketone, 1), "method": KetoneMethod.BLOOD},
        )
        if back % 3 == 0:
            await diary_repo.create(
                session,
                WeightLog,
                patient_id=patient.id,
                occurred_at=morning + timedelta(minutes=10),
                source=DiarySource.WEB,
                created_by=author.id,
                fields={"weight_kg": round(21.0 + seed * 2.5 - day * 0.02, 2)},
            )
        per_day = 3 if day < 7 else (1 if day < 20 else 0)
        if back % 4 == 1:
            per_day = max(per_day, 1)
        for n in range(per_day):
            moment = morning + timedelta(hours=4 + n * 5)
            if moment > now:
                break
            await diary_repo.create(
                session,
                SeizureLog,
                patient_id=patient.id,
                occurred_at=moment,
                source=DiarySource.WEB,
                created_by=author.id,
                fields={
                    "seizure_type_id": seizure_types[(day + n) % len(seizure_types)].id,
                    "duration_sec": 45 + 15 * n,
                    "count": 1,
                },
            )
    if prolonged:
        await diary_repo.create(
            session,
            SeizureLog,
            patient_id=patient.id,
            occurred_at=now - timedelta(days=2, hours=5),
            source=DiarySource.WEB,
            created_by=author.id,
            fields={"seizure_type_id": seizure_types[0].id, "duration_sec": 1920, "count": 1},
        )


def main() -> int:
    password = _required("MANUALS_PASSWORD")
    totp_secret = _required("MANUALS_TOTP_SECRET")
    url = manuals_url(get_settings().database_url)
    refuse_foreign_database(
        url, allow_var=_ALLOW_HOST, danger=_DANGER, command="make manuals-screens"
    )
    asyncio.run(recreate_database(url))
    migrate(url)
    asyncio.run(seed(url, password, totp_secret))
    print(f"Manuals database ready: {make_url(url).database}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
