"""Тесты инструментов питания в чате (T-205).

SQLite in-memory, ORM создаётся напрямую, JWT не нужен. Проверяются
OpenAI-совместимые схемы, детерминированное исполнение, изоляция по
``user_id``, безопасные коды ошибок и подключение инструкции к system prompt.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import event, func, select

from app.database import Database, create_patient, create_user
from app.nutrition.models import Food, NutritionProfile
from app.nutrition.prompts import (
    NUTRITION_SYSTEM_PROMPT,
    with_nutrition_instruction,
)
from app.nutrition.repository import get_plan, patch_profile
from app.nutrition.tools import (
    ANALYZE_FOOD_LABEL_TOOL,
    ANALYZE_FOOD_LABEL_TOOL_NAME,
    CALCULATE_ENERGY_TOOL,
    CALCULATE_ENERGY_TOOL_NAME,
    CHECK_FOOD_SAFETY_TOOL,
    CHECK_FOOD_SAFETY_TOOL_NAME,
    CREATE_FEEDING_PLAN_TOOL,
    CREATE_FEEDING_PLAN_TOOL_NAME,
    NUTRITION_TOOL_NAMES,
    NUTRITION_TOOLS,
    execute_nutrition_tool,
)
from app.tools import ToolExecutionError, execute_tool

#: Регулярка «дозировка/сколько можно»: единицы и слово «дозировка».
_DOSAGE_RE = re.compile(
    r"\d+\s*(?:мг|мкг|мл|г|таблет|капл)|дозиров|сколько\s+можно",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Seed:
    """Идентификаторы объектов, созданных для теста."""

    owner_id: int
    other_id: int
    patient_id: int
    weightless_patient_id: int
    other_patient_id: int
    food_id: int
    other_food_id: int
    no_kcal_food_id: int


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    """SQLite in-memory с включёнными внешними ключами."""
    db = Database("sqlite+aiosqlite:///:memory:")

    @event.listens_for(db.engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    await db.create_tables()
    yield db
    await db.dispose()


async def _seed(database: Database) -> Seed:
    """Два пользователя, три питомца и три корма (свой/чужой/без ккал)."""
    async with database.session() as session:
        owner = await create_user(
            session,
            email="nutrition-owner@example.com",
            hashed_password="hash",
        )
        other = await create_user(
            session,
            email="nutrition-other@example.com",
            hashed_password="hash",
        )

        patient = await create_patient(
            session,
            user_id=owner.id,
            name="Бобик",
            species="dog",
            weight=10.0,
        )
        weightless = await create_patient(
            session,
            user_id=owner.id,
            name="Без веса",
            species="dog",
        )
        other_patient = await create_patient(
            session,
            user_id=other.id,
            name="Чужой",
            species="dog",
            weight=8.0,
        )

        food = Food(
            user_id=owner.id,
            brand="Acme",
            product_name="Adult Chicken",
            species="dog",
            life_stage="adult",
            form="dry",
            is_complete=True,
            kcal_me_per_kg=Decimal("3500"),
        )
        other_food = Food(
            user_id=other.id,
            brand="Other",
            product_name="Foreign Food",
            species="dog",
            life_stage="adult",
            form="dry",
            is_complete=True,
            kcal_me_per_kg=Decimal("3400"),
        )
        no_kcal_food = Food(
            user_id=owner.id,
            brand="NoKcal",
            product_name="Unknown Energy",
            species="dog",
            life_stage="adult",
            form="dry",
            is_complete=True,
            kcal_me_per_kg=None,
            guaranteed_analysis={},
        )
        session.add_all([food, other_food, no_kcal_food])
        await session.flush()

        session.add_all(
            [
                NutritionProfile(
                    user_id=owner.id,
                    patient_id=patient.id,
                    neutered=True,
                    activity_level="moderate",
                    bcs=5,
                    diet_type="commercial",
                    medical_conditions=[],
                ),
                NutritionProfile(
                    user_id=owner.id,
                    patient_id=weightless.id,
                    neutered=True,
                    activity_level="moderate",
                    bcs=5,
                    diet_type="commercial",
                    medical_conditions=[],
                ),
                NutritionProfile(
                    user_id=other.id,
                    patient_id=other_patient.id,
                    neutered=True,
                    activity_level="moderate",
                    bcs=5,
                    diet_type="commercial",
                    medical_conditions=[],
                ),
            ]
        )
        await session.commit()

        return Seed(
            owner_id=owner.id,
            other_id=other.id,
            patient_id=patient.id,
            weightless_patient_id=weightless.id,
            other_patient_id=other_patient.id,
            food_id=food.id,
            other_food_id=other_food.id,
            no_kcal_food_id=no_kcal_food.id,
        )


async def _call(
    database: Database,
    seed: Seed,
    name: str,
    arguments: dict[str, Any] | str,
    *,
    user_id: int | None = None,
) -> dict[str, Any]:
    """Вызвать инструмент от имени владельца (или указанного пользователя)."""
    async with database.session() as session:
        return await execute_nutrition_tool(
            name,
            arguments,
            session=session,
            user_id=seed.owner_id if user_id is None else user_id,
        )


# --- Схемы -------------------------------------------------------------------


def test_nutrition_tools_are_openai_compatible() -> None:
    assert len(NUTRITION_TOOLS) == 4
    names: set[str] = set()

    for tool in NUTRITION_TOOLS:
        assert tool["type"] == "function"
        function = tool["function"]
        assert isinstance(function["name"], str)
        names.add(function["name"])
        parameters = function["parameters"]
        assert parameters["type"] == "object"
        assert parameters["additionalProperties"] is False
        assert isinstance(parameters["required"], list)

    assert names == {
        CALCULATE_ENERGY_TOOL_NAME,
        CHECK_FOOD_SAFETY_TOOL_NAME,
        CREATE_FEEDING_PLAN_TOOL_NAME,
        ANALYZE_FOOD_LABEL_TOOL_NAME,
    }
    assert frozenset(names) == NUTRITION_TOOL_NAMES


def test_nutrition_tools_required_and_limits() -> None:
    assert CALCULATE_ENERGY_TOOL["function"]["parameters"]["required"] == ["patient_id"]

    safety_parameters = CHECK_FOOD_SAFETY_TOOL["function"]["parameters"]
    assert safety_parameters["required"] == ["species", "text"]

    plan_parameters = CREATE_FEEDING_PLAN_TOOL["function"]["parameters"]
    assert plan_parameters["required"] == ["patient_id", "food_id"]
    assert plan_parameters["properties"]["meals_per_day"]["minimum"] == 1
    assert plan_parameters["properties"]["meals_per_day"]["maximum"] == 6

    label_parameters = ANALYZE_FOOD_LABEL_TOOL["function"]["parameters"]
    assert label_parameters["required"] == ["text"]
    assert label_parameters["properties"]["text"]["maxLength"] == 20000


# --- calculate_energy_requirements ------------------------------------------


async def test_calculate_energy_10kg_dog_returns_rer(database: Database) -> None:
    seed = await _seed(database)

    result = await _call(
        database,
        seed,
        CALCULATE_ENERGY_TOOL_NAME,
        {"patient_id": seed.patient_id},
    )

    assert result["patient_id"] == seed.patient_id
    assert result["rer_kcal"] == pytest.approx(393.6, abs=0.1)
    assert result["mer_kcal"] > result["rer_kcal"]
    assert result["kcal_min"] <= result["mer_kcal"] <= result["kcal_max"]
    assert result["water"]["ml_min"] == pytest.approx(500.0)
    assert result["water"]["ml_max"] == pytest.approx(600.0)
    assert result["warnings"] == []
    assert result["vet_review_required"] is False


async def test_calculate_energy_weight_override(database: Database) -> None:
    seed = await _seed(database)

    result = await _call(
        database,
        seed,
        CALCULATE_ENERGY_TOOL_NAME,
        {"patient_id": seed.patient_id, "weight_kg": 5.0},
    )

    assert result["rer_kcal"] == pytest.approx(234.1, abs=0.1)


async def test_calculate_energy_requires_patient_weight(database: Database) -> None:
    seed = await _seed(database)

    with pytest.raises(ValueError, match="patient_weight_required"):
        await _call(
            database,
            seed,
            CALCULATE_ENERGY_TOOL_NAME,
            {"patient_id": seed.weightless_patient_id},
        )


async def test_calculate_energy_foreign_patient_raises(database: Database) -> None:
    seed = await _seed(database)

    with pytest.raises(LookupError, match="patient_not_found"):
        await _call(
            database,
            seed,
            CALCULATE_ENERGY_TOOL_NAME,
            {"patient_id": seed.other_patient_id},
        )


async def test_calculate_energy_bcs_8_requires_vet_review(database: Database) -> None:
    seed = await _seed(database)

    result = await _call(
        database,
        seed,
        CALCULATE_ENERGY_TOOL_NAME,
        {"patient_id": seed.patient_id, "bcs": 8},
    )

    assert result["vet_review_required"] is True
    assert "high_risk_condition" in result["warnings"]
    assert "vet_review_required" in result["warnings"]


async def test_calculate_energy_ckd_condition_sets_vet_flag(database: Database) -> None:
    seed = await _seed(database)

    result = await _call(
        database,
        seed,
        CALCULATE_ENERGY_TOOL_NAME,
        {"patient_id": seed.patient_id, "conditions": ["ckd"]},
    )

    assert result["vet_review_required"] is True
    assert "vet_review_required" in result["warnings"]


async def test_calculate_energy_rejects_unknown_condition(database: Database) -> None:
    seed = await _seed(database)

    with pytest.raises(ValueError, match="invalid_arguments"):
        await _call(
            database,
            seed,
            CALCULATE_ENERGY_TOOL_NAME,
            {"patient_id": seed.patient_id, "conditions": ["not_a_condition"]},
        )


# --- check_food_safety -------------------------------------------------------


async def test_check_food_safety_chocolate_is_emergency(database: Database) -> None:
    seed = await _seed(database)

    result = await _call(
        database,
        seed,
        CHECK_FOOD_SAFETY_TOOL_NAME,
        {"species": "dog", "text": "Собака съела шоколад"},
    )

    assert result["emergency"] is True
    assert result["vet_review_required"] is True
    assert result["codes"] == ["toxic_food"]
    finding = result["findings"][0]
    assert finding["code"] == "toxic_food"
    assert finding["rule_id"] == "chocolate"
    assert finding["severity"] in {"warning", "critical"}
    assert finding["title"]
    assert finding["message"]
    assert finding["action"]
    assert finding["sources"]


async def test_check_food_safety_xylitol_is_critical(database: Database) -> None:
    seed = await _seed(database)

    result = await _call(
        database,
        seed,
        CHECK_FOOD_SAFETY_TOOL_NAME,
        {"species": "dog", "text": "Собака съела ксилит"},
    )

    assert result["emergency"] is True
    assert result["has_critical"] is True
    assert result["findings"][0]["rule_id"] == "xylitol"
    assert result["findings"][0]["severity"] == "critical"


async def test_check_food_safety_grapes_dog_is_emergency(database: Database) -> None:
    seed = await _seed(database)

    result = await _call(
        database,
        seed,
        CHECK_FOOD_SAFETY_TOOL_NAME,
        {"species": "dog", "text": "виноград"},
    )

    assert result["emergency"] is True
    assert result["findings"][0]["rule_id"] == "grapes"
    assert result["findings"][0]["severity"] == "critical"


async def test_check_food_safety_grapes_cat_not_emergency(database: Database) -> None:
    seed = await _seed(database)

    result = await _call(
        database,
        seed,
        CHECK_FOOD_SAFETY_TOOL_NAME,
        {"species": "cat", "text": "виноград"},
    )

    assert result["emergency"] is False
    assert result["vet_review_required"] is True
    assert result["findings"][0]["rule_id"] == "grapes"
    assert result["findings"][0]["severity"] == "warning"


async def test_check_food_safety_onion_is_warning(database: Database) -> None:
    seed = await _seed(database)

    result = await _call(
        database,
        seed,
        CHECK_FOOD_SAFETY_TOOL_NAME,
        {"species": "dog", "text": "лук"},
    )

    assert result["emergency"] is False
    assert result["vet_review_required"] is True
    assert result["findings"][0]["rule_id"] == "onion"
    assert result["findings"][0]["severity"] == "warning"


async def test_check_food_safety_carrot_is_negative(database: Database) -> None:
    seed = await _seed(database)

    result = await _call(
        database,
        seed,
        CHECK_FOOD_SAFETY_TOOL_NAME,
        {"species": "dog", "text": "морковь"},
    )

    assert result["findings"] == []
    assert result["emergency"] is False
    assert result["vet_review_required"] is False


async def test_check_food_safety_checks_ingredient_list(database: Database) -> None:
    seed = await _seed(database)

    result = await _call(
        database,
        seed,
        CHECK_FOOD_SAFETY_TOOL_NAME,
        {"species": "dog", "text": "", "ingredients": ["виноград", "лук"]},
    )

    rule_ids = {finding["rule_id"] for finding in result["findings"]}
    assert rule_ids == {"grapes", "onion"}


async def test_check_food_safety_messages_have_no_dosage(database: Database) -> None:
    seed = await _seed(database)

    texts = ["шоколад", "ксилит", "виноград", "лук"]
    for text in texts:
        result = await _call(
            database,
            seed,
            CHECK_FOOD_SAFETY_TOOL_NAME,
            {"species": "dog", "text": text},
        )
        for finding in result["findings"]:
            combined = f"{finding['message']} {finding['action']}"
            assert _DOSAGE_RE.search(combined) is None, combined


# --- create_feeding_plan -----------------------------------------------------


async def test_create_feeding_plan_returns_draft(database: Database) -> None:
    seed = await _seed(database)

    result = await _call(
        database,
        seed,
        CREATE_FEEDING_PLAN_TOOL_NAME,
        {
            "patient_id": seed.patient_id,
            "food_id": seed.food_id,
            "meals_per_day": 2,
        },
    )

    assert result["status"] == "draft"
    assert result["plan_id"] >= 1
    assert result["grams_per_day"] > 0
    assert result["meals_per_day"] == 2
    assert result["vet_review_required"] is False
    assert len(result["items"]) == 1
    assert len(result["items"][0]["schedule"]) == 2
    assert result["explanation"]
    assert result["sources"]

    async with database.session() as session:
        plan = await get_plan(
            session,
            user_id=seed.owner_id,
            plan_id=result["plan_id"],
        )
    assert plan is not None
    assert plan.status == "draft"


async def test_create_feeding_plan_missing_calories(database: Database) -> None:
    seed = await _seed(database)

    with pytest.raises(ValueError, match="missing_calories"):
        await _call(
            database,
            seed,
            CREATE_FEEDING_PLAN_TOOL_NAME,
            {"patient_id": seed.patient_id, "food_id": seed.no_kcal_food_id},
        )


async def test_create_feeding_plan_foreign_patient(database: Database) -> None:
    seed = await _seed(database)

    with pytest.raises(LookupError):
        await _call(
            database,
            seed,
            CREATE_FEEDING_PLAN_TOOL_NAME,
            {"patient_id": seed.other_patient_id, "food_id": seed.food_id},
        )


async def test_create_feeding_plan_foreign_food(database: Database) -> None:
    seed = await _seed(database)

    with pytest.raises(LookupError):
        await _call(
            database,
            seed,
            CREATE_FEEDING_PLAN_TOOL_NAME,
            {"patient_id": seed.patient_id, "food_id": seed.other_food_id},
        )


async def test_create_feeding_plan_vet_flag_stays_draft(database: Database) -> None:
    seed = await _seed(database)
    async with database.session() as session:
        await patch_profile(
            session,
            user_id=seed.owner_id,
            patient_id=seed.patient_id,
            changes={"bcs": 8},
        )

    result = await _call(
        database,
        seed,
        CREATE_FEEDING_PLAN_TOOL_NAME,
        {"patient_id": seed.patient_id, "food_id": seed.food_id},
    )

    assert result["status"] == "draft"
    assert result["vet_review_required"] is True
    assert "vet_review_required" in result["safety_flags"]


# --- analyze_food_label ------------------------------------------------------

_RU_LABEL = """Корм для взрослых собак
Бренд: Acme
Наименование: Adult Chicken
Гарантированный анализ:
Белок 25%
Жир 15%
Клетчатка 3%
Зола 7%
Влажность 10%
Энергетическая ценность 3500 ккал/кг
Состав: курица, рис
Полнорационный корм
"""


async def test_analyze_food_label_parses_russian_label(database: Database) -> None:
    seed = await _seed(database)

    result = await _call(
        database,
        seed,
        ANALYZE_FOOD_LABEL_TOOL_NAME,
        {"text": _RU_LABEL},
    )

    assert result["species"] == "dog"
    assert result["life_stage"] == "adult"
    assert result["form"] == "dry"
    assert result["kcal"] == pytest.approx(3500.0)
    assert result["kcal_me_per_kg"] == pytest.approx(3500.0)
    assert result["is_complete"] is True
    assert result["confidence"] == pytest.approx(1.0)
    assert result["guaranteed_analysis"]["protein"] == pytest.approx(25.0)
    assert result["guaranteed_analysis"]["fat"] == pytest.approx(15.0)
    assert result["warnings"] == ["incomplete_analysis"]


async def test_analyze_food_label_empty_text_returns_warnings(
    database: Database,
) -> None:
    seed = await _seed(database)

    async with database.session() as session:
        before = int(
            (
                await session.execute(select(func.count()).select_from(Food))
            ).scalar_one()
        )

    result = await _call(
        database,
        seed,
        ANALYZE_FOOD_LABEL_TOOL_NAME,
        {"text": ""},
    )

    assert result["kcal_me_per_kg"] is None
    assert result["is_complete"] is None
    assert result["confidence"] == 0.0
    assert "missing_calories" in result["warnings"]
    assert "species_unknown" in result["warnings"]

    async with database.session() as session:
        after = int(
            (
                await session.execute(select(func.count()).select_from(Food))
            ).scalar_one()
        )
    assert after == before


async def test_analyze_food_label_rejects_too_long_text(database: Database) -> None:
    seed = await _seed(database)

    with pytest.raises(ValueError, match="invalid_arguments"):
        await _call(
            database,
            seed,
            ANALYZE_FOOD_LABEL_TOOL_NAME,
            {"text": "x" * 20001},
        )


# --- Реестр и промпт ---------------------------------------------------------


async def test_execute_nutrition_tool_unknown_raises(database: Database) -> None:
    seed = await _seed(database)

    with pytest.raises(ValueError, match="unknown_tool"):
        await _call(database, seed, "drop_database", {})


async def test_execute_tool_dispatches_nutrition_tool(database: Database) -> None:
    seed = await _seed(database)

    async with database.session() as session:
        result = await execute_tool(
            CALCULATE_ENERGY_TOOL_NAME,
            {"patient_id": seed.patient_id},
            session=session,
            user_id=seed.owner_id,
        )

    assert result["rer_kcal"] == pytest.approx(393.6, abs=0.1)


async def test_execute_tool_wraps_nutrition_error_as_tool_error(
    database: Database,
) -> None:
    seed = await _seed(database)

    async with database.session() as session:
        with pytest.raises(ToolExecutionError, match="patient_not_found"):
            await execute_tool(
                CALCULATE_ENERGY_TOOL_NAME,
                {"patient_id": seed.other_patient_id},
                session=session,
                user_id=seed.owner_id,
            )


def test_with_nutrition_instruction_adds_without_duplication() -> None:
    messages = [
        {"role": "system", "content": "Отвечай кратко."},
        {"role": "user", "content": "Сколько корма давать?"},
    ]

    result = with_nutrition_instruction(messages)

    assert result[0]["content"].startswith("Отвечай кратко.")
    assert NUTRITION_SYSTEM_PROMPT in result[0]["content"]
    assert result[1] == messages[1]
    assert messages[0]["content"] == "Отвечай кратко."

    repeated = with_nutrition_instruction(result)

    assert repeated == result
    assert repeated[0]["content"].count(NUTRITION_SYSTEM_PROMPT) == 1


def test_with_nutrition_instruction_prepends_when_no_system_message() -> None:
    messages = [{"role": "user", "content": "Чем кормить кошку?"}]

    result = with_nutrition_instruction(messages)

    assert result[0]["role"] == "system"
    assert result[0]["content"] == NUTRITION_SYSTEM_PROMPT
    assert result[1] == messages[0]
