"""Unit-тесты Markdown-отчёта для ветврача (T-211).

Сидят данные напрямую в SQLite in-memory через репозиторий и проверяют, что
отчёт содержит профиль, активный план, динамику веса и дневник, не содержит
дозировок и чужих данных.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import event

from app.auth import hash_password
from app.database import Database, Patient, create_patient, create_user
from app.nutrition.report import build_vet_report
from app.nutrition.repository import (
    create_feeding_log,
    create_food,
    create_recipe_record,
    create_weight_log,
    upsert_profile,
)
from app.nutrition.schemas import FeedingLogCreate, WeightLogCreate
from app.nutrition.service import build_and_save_plan

OWNER_EMAIL = "report-owner@example.com"
OTHER_EMAIL = "report-other@example.com"

#: Слова, которых не должно быть в отчёте: дозировки и назначения лекарств.
_FORBIDDEN_DOSAGE_WORDS = (
    "дозиров",
    "мг/кг",
    "мг/день",
    "таблет",
    "назначьте",
)


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    """Пустая SQLite in-memory с включёнными внешними ключами."""
    db = Database("sqlite+aiosqlite:///:memory:")

    @event.listens_for(db.engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    await db.create_tables()
    yield db
    await db.dispose()


async def _create_food(
    session: Any,
    user_id: int,
    *,
    brand: str = "Acme",
    product_name: str = "Chicken Adult",
    species: str = "dog",
) -> Any:
    return await create_food(
        session,
        user_id,
        {
            "brand": brand,
            "product_name": product_name,
            "species": species,
            "life_stage": "adult",
            "form": "dry",
            "is_complete": True,
            "guaranteed_analysis": {"protein": 28.0, "fat": 15.0},
            "kcal_me_per_kg": 3500,
            "source": "manual",
        },
    )


async def _set_profile(
    session: Any,
    user_id: int,
    patient_id: int,
    **overrides: object,
) -> None:
    data: dict[str, object] = {
        "neutered": True,
        "activity_level": "moderate",
        "bcs": 5,
        "diet_type": "commercial",
        "medical_conditions": [],
    }
    data.update(overrides)
    await upsert_profile(session, user_id, patient_id, data)


def _assert_no_dosages(markdown: str) -> None:
    lowered = markdown.lower()
    for word in _FORBIDDEN_DOSAGE_WORDS:
        assert word not in lowered, word


async def test_report_contains_profile_plan_dynamics_and_diary(
    database: Database,
) -> None:
    now = datetime.now(UTC)

    async with database.session() as session:
        owner = await create_user(
            session,
            email=OWNER_EMAIL,
            hashed_password=hash_password("secret-pass-1"),
        )
        other = await create_user(
            session,
            email=OTHER_EMAIL,
            hashed_password=hash_password("secret-pass-2"),
        )

        patient: Patient = await create_patient(
            session,
            user_id=owner.id,
            name="Бобик",
            species="dog",
            breed="Лабрадор",
            weight=10.0,
            known_allergies="курица",
            chronic_conditions="нет",
        )
        await _set_profile(session, owner.id, patient.id)
        food = await _create_food(session, owner.id)
        plan = await build_and_save_plan(
            session,
            user_id=owner.id,
            patient_id=patient.id,
            food_id=food.id,
        )
        plan.status = "active"
        await session.commit()

        await create_weight_log(
            session,
            owner.id,
            WeightLogCreate(
                patient_id=patient.id,
                weight_kg=10.5,
                bcs=5,
                measured_at=now - timedelta(days=2),
            ),
        )
        await create_feeding_log(
            session,
            owner.id,
            FeedingLogCreate(
                patient_id=patient.id,
                food_id=food.id,
                amount_g=100.0,
                eaten_at=now - timedelta(days=1),
                note="утреннее кормление",
            ),
        )

        # Чужие данные не должны попасть в отчёт владельца.
        other_patient = await create_patient(
            session,
            user_id=other.id,
            name="ЧужойПёс",
            species="cat",
        )
        other_food = await _create_food(
            session,
            other.id,
            brand="SecretBrand",
            product_name="SecretFood",
        )
        await create_feeding_log(
            session,
            other.id,
            FeedingLogCreate(
                patient_id=other_patient.id,
                food_id=other_food.id,
                amount_g=50.0,
            ),
        )
        await create_weight_log(
            session,
            other.id,
            WeightLogCreate(patient_id=other_patient.id, weight_kg=4.0),
        )

        markdown = await build_vet_report(
            session,
            owner.id,
            patient.id,
            from_=now - timedelta(days=7),
            to=now,
        )

    assert "Бобик" in markdown
    assert "Лабрадор" in markdown
    assert "курица" in markdown
    assert "Активный план кормления" in markdown
    assert "MER" in markdown
    assert "Динамика веса и BCS" in markdown
    assert "10.50" in markdown
    assert "Дневник кормления" in markdown
    assert "350.0" in markdown
    assert "утреннее кормление" not in markdown
    assert "не является ветеринарным назначением" in markdown.lower()

    assert "ЧужойПёс" not in markdown
    assert "SecretFood" not in markdown
    assert "SecretBrand" not in markdown

    _assert_no_dosages(markdown)


async def test_report_includes_safety_flags_and_questions(
    database: Database,
) -> None:
    now = datetime.now(UTC)

    async with database.session() as session:
        owner = await create_user(
            session,
            email=OWNER_EMAIL,
            hashed_password=hash_password("secret-pass-1"),
        )
        patient = await create_patient(
            session,
            user_id=owner.id,
            name="Мурка",
            species="cat",
            weight=4.0,
        )
        await _set_profile(
            session,
            owner.id,
            patient.id,
            bcs=8,
            medical_conditions=["ckd"],
        )
        food = await _create_food(
            session,
            owner.id,
            product_name="Cat Adult",
            species="cat",
        )
        plan = await build_and_save_plan(
            session,
            user_id=owner.id,
            patient_id=patient.id,
            food_id=food.id,
        )
        assert plan.vet_review_required is True
        plan.status = "active"
        await session.commit()

        markdown = await build_vet_report(
            session,
            owner.id,
            patient.id,
            from_=now - timedelta(days=7),
            to=now,
        )

    assert "**Ветфлаг:** да." in markdown
    assert "high_risk_condition" in markdown
    assert "vet_review_required" in markdown
    assert "Вопросы ветеринарному врачу" in markdown
    assert "хроническая болезнь почек" in markdown
    _assert_no_dosages(markdown)


async def test_report_includes_active_recipe(database: Database) -> None:
    now = datetime.now(UTC)

    async with database.session() as session:
        owner = await create_user(
            session,
            email=OWNER_EMAIL,
            hashed_password=hash_password("secret-pass-1"),
        )
        patient = await create_patient(
            session,
            user_id=owner.id,
            name="Рекс",
            species="dog",
            weight=12.0,
        )
        recipe = await create_recipe_record(
            session,
            user_id=owner.id,
            patient_id=patient.id,
            name="Домашний рацион Рекса",
            status="approved",
            total_kcal=1000.0,
            total_grams=400.0,
            nutrients={},
            adequacy={},
            kcal_per_day=500.0,
            grams_per_day=200.0,
            meals_per_day=2,
            cooking_loss=0.0,
            rules_version="v1",
        )
        recipe.is_active = True
        await session.commit()

        markdown = await build_vet_report(
            session,
            owner.id,
            patient.id,
            from_=now - timedelta(days=7),
            to=now,
        )

    assert "Активный домашний рацион" in markdown
    assert "Домашний рацион Рекса" in markdown
    assert "500.0" in markdown


async def test_report_without_data_has_disclaimer(database: Database) -> None:
    async with database.session() as session:
        owner = await create_user(
            session,
            email=OWNER_EMAIL,
            hashed_password=hash_password("secret-pass-1"),
        )
        patient = await create_patient(
            session,
            user_id=owner.id,
            name="Пустой",
            species="dog",
        )

        markdown = await build_vet_report(session, owner.id, patient.id)

    assert "Пустой" in markdown
    assert "Профиль питания не заполнен" in markdown
    assert "Активный план кормления не найден" in markdown
    assert "Измерений веса за период нет" in markdown
    assert "не является ветеринарным назначением" in markdown.lower()
    _assert_no_dosages(markdown)
