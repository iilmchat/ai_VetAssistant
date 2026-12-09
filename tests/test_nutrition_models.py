"""Тесты ORM-моделей домена питания (T-192).

Проверяют на SQLite (aiosqlite, без PostgreSQL):
- создание всех 7 таблиц через ``Base.metadata.create_all``;
- сохранение JSON-полей, ``Numeric`` и строковых enum-полей;
- каскадное удаление профиля/планов/позиций/логов/веса вместе с питомцем;
- CHECK-ограничения BCS и положительного веса;
- соответствие SQL-миграции набору таблиц.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Connection, event, func, inspect, select
from sqlalchemy.exc import IntegrityError

from app.database import Database, Patient, create_user
from app.nutrition.models import (
    FeedingLog,
    FeedingPlan,
    FeedingPlanItem,
    Food,
    FoodAnalysis,
    NutritionProfile,
    WeightLog,
)
from configs.settings import PROJECT_ROOT

NUTRITION_TABLES = {
    "nutrition_profiles",
    "foods",
    "food_analyses",
    "feeding_plans",
    "feeding_plan_items",
    "feeding_logs",
    "weight_logs",
}


def _enable_sqlite_foreign_keys(database: Database) -> None:
    """Включить ``PRAGMA foreign_keys=ON`` до первого соединения.

    Без этого SQLite игнорирует ``ON DELETE CASCADE``, и тест каскада
    проверял бы не схему, а только приложение.
    """

    @event.listens_for(database.engine.sync_engine, "connect")
    def _on_connect(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def _table_names(connection: Connection) -> set[str]:
    return set(inspect(connection).get_table_names())


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    db = Database("sqlite+aiosqlite:///:memory:")
    _enable_sqlite_foreign_keys(db)
    await db.create_tables()
    yield db
    await db.dispose()


async def _create_patient_and_food(
    database: Database,
) -> tuple[int, int, Food]:
    """Пользователь, питомец и корм для тестов каскада и CHECK."""
    async with database.session() as session:
        user = await create_user(
            session,
            email="owner@example.com",
            hashed_password="hash",
        )
        patient = Patient(user_id=user.id, name="Бобик", species="dog")
        session.add(patient)
        await session.flush()
        food = Food(
            user_id=user.id,
            brand="Test Brand",
            product_name="Adult Chicken",
            species="dog",
            life_stage="adult",
            form="dry",
        )
        session.add(food)
        await session.commit()
        return user.id, patient.id, food


async def test_create_tables_registers_all_nutrition_tables(
    database: Database,
) -> None:
    async with database.engine.connect() as connection:
        names = await connection.run_sync(_table_names)

    assert names >= NUTRITION_TABLES


async def test_models_persist_json_and_numeric(database: Database) -> None:
    user_id, patient_id, food = await _create_patient_and_food(database)

    async with database.session() as session:
        profile = NutritionProfile(
            user_id=user_id,
            patient_id=patient_id,
            neutered=True,
            activity_level="high",
            bcs=5,
            mcs=None,
            target_weight_kg=Decimal("6.50"),
            current_food_id=food.id,
            diet_type="mixed",
            food_allergies="курица",
            medical_conditions=["ckd", "obesity"],
            notes="наблюдение",
        )
        session.add(profile)
        await session.flush()

        plan = FeedingPlan(
            user_id=user_id,
            patient_id=patient_id,
            version=1,
            status="active",
            rer_kcal=Decimal("393.60"),
            mer_kcal=Decimal("472.32"),
            mer_factor=Decimal("1.20"),
            kcal_target_min=Decimal("450.00"),
            kcal_target_max=Decimal("500.00"),
            water_ml_min=Decimal("200.00"),
            water_ml_max=Decimal("300.00"),
            bcs=5,
            target_weight_kg=Decimal("6.50"),
            vet_review_required=True,
            safety_flags=["weight_loss"],
            explanation="Тестовый план",
            sources=["WSAVA"],
        )
        session.add(plan)
        await session.flush()

        item = FeedingPlanItem(
            plan_id=plan.id,
            food_id=food.id,
            role="main",
            grams_per_day=Decimal("120.00"),
            kcal_per_day=Decimal("480.00"),
            meals_per_day=2,
            schedule=["08:00", "20:00"],
            notes="половина утром",
        )
        session.add(item)

        log = FeedingLog(
            user_id=user_id,
            patient_id=patient_id,
            plan_id=plan.id,
            food_id=food.id,
            amount_g=Decimal("60.00"),
            kcal=Decimal("240.00"),
            eaten_at=datetime(2026, 12, 9, 8, 0, tzinfo=UTC),
            note="съел всё",
        )
        session.add(log)

        weight = WeightLog(
            user_id=user_id,
            patient_id=patient_id,
            weight_kg=Decimal("10.00"),
            bcs=6,
            measured_at=datetime(2026, 12, 9, 9, 0, tzinfo=UTC),
        )
        session.add(weight)

        analysis = FoodAnalysis(
            user_id=user_id,
            food_id=None,
            status="needs_review",
            image_path="nutrition/private/photo.jpg",
            parsed={"kcal_me_per_kg": 3900},
            confidence=Decimal("0.75"),
            warnings=["low_confidence"],
        )
        session.add(analysis)
        await session.commit()
        profile_id, plan_id, item_id, log_id, weight_id, analysis_id = (
            profile.id,
            plan.id,
            item.id,
            log.id,
            weight.id,
            analysis.id,
        )

    async with database.session() as session:
        stored_profile = await session.get(NutritionProfile, profile_id)
        stored_plan = await session.get(FeedingPlan, plan_id)
        stored_item = await session.get(FeedingPlanItem, item_id)
        stored_log = await session.get(FeedingLog, log_id)
        stored_weight = await session.get(WeightLog, weight_id)
        stored_analysis = await session.get(FoodAnalysis, analysis_id)

    assert stored_profile is not None
    assert stored_profile.medical_conditions == ["ckd", "obesity"]
    assert stored_profile.target_weight_kg == Decimal("6.50")
    assert stored_profile.activity_level == "high"

    assert stored_plan is not None
    assert stored_plan.safety_flags == ["weight_loss"]
    assert stored_plan.sources == ["WSAVA"]
    assert stored_plan.rer_kcal == Decimal("393.60")

    assert stored_item is not None
    assert stored_item.schedule == ["08:00", "20:00"]
    assert stored_item.grams_per_day == Decimal("120.00")

    assert stored_log is not None
    assert stored_log.amount_g == Decimal("60.00")
    assert stored_log.kcal == Decimal("240.00")

    assert stored_weight is not None
    assert stored_weight.weight_kg == Decimal("10.00")

    assert stored_analysis is not None
    assert stored_analysis.parsed == {"kcal_me_per_kg": 3900}
    assert stored_analysis.warnings == ["low_confidence"]
    assert stored_analysis.confidence == Decimal("0.75")


async def test_food_catalog_provenance_and_unique_source_id(
    database: Database,
) -> None:
    user_id, _, _ = await _create_patient_and_food(database)
    verified_at = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

    async with database.session() as session:
        food = Food(
            user_id=user_id,
            brand="Open Brand",
            product_name="Catalog Food",
            species="dog",
            life_stage="adult",
            form="dry",
            source="open_pet_food_facts",
            source_id="1234567890123",
            source_url=(
                "https://world.openpetfoodfacts.org/product/1234567890123"
            ),
            license="ODbL-1.0",
            last_verified_at=verified_at,
        )
        session.add(food)
        await session.commit()
        food_id = food.id

    async with database.session() as session:
        stored = await session.get(Food, food_id)
        assert stored is not None
        assert stored.source == "open_pet_food_facts"
        assert stored.source_id == "1234567890123"
        assert stored.source_url == (
            "https://world.openpetfoodfacts.org/product/1234567890123"
        )
        assert stored.license == "ODbL-1.0"
        assert stored.last_verified_at is not None
        assert stored.last_verified_at.replace(tzinfo=UTC) == verified_at

        session.add(
            Food(
                user_id=user_id,
                brand="Duplicate Brand",
                product_name="Duplicate Food",
                species="dog",
                life_stage="adult",
                form="dry",
                source="open_pet_food_facts",
                source_id="1234567890123",
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

        # NULL в (source, source_id) не конфликтует: два корма без source_id.
        session.add_all(
            [
                Food(
                    brand="Curated A",
                    product_name="Food A",
                    species="cat",
                    life_stage="adult",
                    form="wet",
                    source="curated",
                ),
                Food(
                    brand="Curated B",
                    product_name="Food B",
                    species="cat",
                    life_stage="adult",
                    form="wet",
                    source="curated",
                ),
            ]
        )
        await session.commit()


async def test_deleting_patient_cascades_nutrition_rows(
    database: Database,
) -> None:
    user_id, patient_id, food = await _create_patient_and_food(database)

    async with database.session() as session:
        session.add(
            NutritionProfile(user_id=user_id, patient_id=patient_id)
        )
        plan = FeedingPlan(
            user_id=user_id,
            patient_id=patient_id,
            rer_kcal=Decimal("100.00"),
            mer_kcal=Decimal("120.00"),
            mer_factor=Decimal("1.20"),
            kcal_target_min=Decimal("110.00"),
            kcal_target_max=Decimal("130.00"),
            water_ml_min=Decimal("50.00"),
            water_ml_max=Decimal("80.00"),
        )
        session.add(plan)
        await session.flush()
        session.add(
            FeedingPlanItem(
                plan_id=plan.id,
                food_id=food.id,
                grams_per_day=Decimal("30.00"),
                kcal_per_day=Decimal("120.00"),
                meals_per_day=1,
            )
        )
        session.add(
            FeedingLog(
                user_id=user_id,
                patient_id=patient_id,
                plan_id=plan.id,
                food_id=food.id,
                amount_g=Decimal("30.00"),
                kcal=Decimal("120.00"),
            )
        )
        session.add(
            WeightLog(
                user_id=user_id,
                patient_id=patient_id,
                weight_kg=Decimal("5.00"),
            )
        )
        await session.commit()

    async with database.session() as session:
        patient = await session.get(Patient, patient_id)
        assert patient is not None
        await session.delete(patient)
        await session.commit()

    async with database.session() as session:
        for model in (
            NutritionProfile,
            FeedingPlan,
            FeedingPlanItem,
            FeedingLog,
            WeightLog,
        ):
            count = int(
                (
                    await session.execute(select(func.count()).select_from(model))
                ).scalar_one()
            )
            assert count == 0, model.__tablename__

        # Корм не принадлежит плану и должен пережить удаление питомца.
        food_count = int(
            (
                await session.execute(select(func.count()).select_from(Food))
            ).scalar_one()
        )
    assert food_count == 1


async def test_bcs_out_of_range_is_rejected(database: Database) -> None:
    user_id, patient_id, _ = await _create_patient_and_food(database)

    async with database.session() as session:
        session.add(
            WeightLog(
                user_id=user_id,
                patient_id=patient_id,
                weight_kg=Decimal("5.00"),
                bcs=10,
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()


async def test_non_positive_weight_is_rejected(database: Database) -> None:
    user_id, patient_id, _ = await _create_patient_and_food(database)

    async with database.session() as session:
        session.add(
            WeightLog(
                user_id=user_id,
                patient_id=patient_id,
                weight_kg=Decimal("0"),
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()


def test_migration_declares_all_nutrition_tables() -> None:
    script = (
        PROJECT_ROOT
        / "scripts"
        / "migrations"
        / "2026-12-09_nutrition.sql"
    ).read_text(encoding="utf-8")

    for table in NUTRITION_TABLES:
        assert f"CREATE TABLE IF NOT EXISTS {table} (" in script

    # foods должна создаваться раньше таблиц, которые на неё ссылаются.
    assert script.index("CREATE TABLE IF NOT EXISTS foods (") < script.index(
        "CREATE TABLE IF NOT EXISTS nutrition_profiles ("
    )
    assert "ON DELETE CASCADE" in script
    assert "ON DELETE RESTRICT" in script
    assert "DROP TABLE IF EXISTS foods;" in script
