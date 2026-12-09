"""Тесты Prometheus-метрик питания и их интеграции (T-212).

Метрики проверяются через глобальный registry ``prometheus_client``:
счётчики читаются по имени и меткам, гистограмма — по ``_count``/``_sum``.
Интеграционные сценарии используют SQLite in-memory, JWT и ASGI-транспорт:
создание плана/рецепта, дневник, вес и фоновый анализ фото.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from prometheus_client import REGISTRY
from sqlalchemy import event, select

from app.auth import hash_password
from app.database import Database, User, create_user, get_database
from app.main import app
from app.nutrition import jobs, metrics
from app.nutrition.models import FoodAnalysis, Ingredient
from app.nutrition.ocr import OcrUnavailableError
from app.nutrition.repository import create_food_analysis
from app.nutrition.vision import OcrResult

OWNER_EMAIL = "metrics-owner@example.com"
OWNER_PASSWORD = "secret-pass-1"

LABEL_TEXT = (
    "Acme Dog Adult Chicken\n"
    "Гарантированный анализ: белок 30%, жир 18%, клетчатка 4%, "
    "зола 8%, влажность 10%\n"
    "Энергетическая ценность: 3600 ккал/кг\n"
    "Состав: курица, рис\n"
    "Полнорационный корм для взрослых собак\n"
)

LOW_CONFIDENCE_TEXT = "Acme Chicken\nГарантированный анализ: белок 28%, жир 15%\n"


# --- Помощники --------------------------------------------------------------


def _value(name: str, labels: dict[str, str] | None = None) -> float:
    """Текущее значение сэмпла registry; отсутствующий сэмпл — ноль."""
    sample = REGISTRY.get_sample_value(name, labels or {})
    return 0.0 if sample is None else float(sample)


# --- Юнит-тесты метрик ------------------------------------------------------


def test_counters_increment_and_sanitize_labels() -> None:
    before_draft = _value("vet_nutrition_plans_total", {"status": "draft"})
    before_other = _value("vet_nutrition_plans_total", {"status": "other"})
    metrics.record_plan("draft")
    metrics.record_plan(" DRAFT ")
    metrics.record_plan("пользователь 42")
    assert _value("vet_nutrition_plans_total", {"status": "draft"}) == before_draft + 2
    assert _value("vet_nutrition_plans_total", {"status": "other"}) == before_other + 1

    before_photo = _value(
        "vet_nutrition_photo_analyses_total",
        {"result": "needs_review"},
    )
    metrics.record_photo_analysis("needs_review")
    metrics.record_photo_analysis("unexpected")
    assert _value(
        "vet_nutrition_photo_analyses_total",
        {"result": "needs_review"},
    ) == before_photo + 1
    assert _value(
        "vet_nutrition_photo_analyses_total",
        {"result": "other"},
    ) >= 1

    before_review = _value(
        "vet_nutrition_vet_review_total",
        {"decision": "approved"},
    )
    metrics.record_vet_review("approved")
    metrics.record_vet_review("looks good")
    assert _value(
        "vet_nutrition_vet_review_total",
        {"decision": "approved"},
    ) == before_review + 1
    assert _value(
        "vet_nutrition_vet_review_total",
        {"decision": "other"},
    ) >= 1

    before_recipe = _value("vet_nutrition_recipes_total", {"status": "submitted"})
    metrics.record_recipe("submitted")
    metrics.record_recipe("unknown-status")
    assert _value(
        "vet_nutrition_recipes_total",
        {"status": "submitted"},
    ) == before_recipe + 1
    assert _value("vet_nutrition_recipes_total", {"status": "other"}) >= 1


def test_safety_flags_use_safe_snake_case_codes() -> None:
    before_toxic = _value(
        "vet_nutrition_safety_flags_total",
        {"rule": "toxic_food"},
    )
    before_other = _value(
        "vet_nutrition_safety_flags_total",
        {"rule": "other"},
    )
    metrics.record_safety_flags(
        ["toxic_food", "completeness_unknown", "Bad Rule!", "Виноград"]
    )
    assert _value(
        "vet_nutrition_safety_flags_total",
        {"rule": "toxic_food"},
    ) == before_toxic + 1
    assert _value(
        "vet_nutrition_safety_flags_total",
        {"rule": "completeness_unknown"},
    ) >= 1
    assert _value(
        "vet_nutrition_safety_flags_total",
        {"rule": "other"},
    ) == before_other + 2


def test_plain_counters_and_histograms() -> None:
    before_logs = _value("vet_nutrition_logs_total")
    before_weights = _value("vet_nutrition_weight_entries_total")
    metrics.record_feeding_log()
    metrics.record_weight_entry()
    assert _value("vet_nutrition_logs_total") == before_logs + 1
    assert _value("vet_nutrition_weight_entries_total") == before_weights + 1

    before_count = _value("vet_nutrition_ocr_confidence_count")
    before_sum = _value("vet_nutrition_ocr_confidence_sum")
    metrics.record_ocr_confidence(0.8)
    metrics.record_ocr_confidence(-1.0)
    metrics.record_ocr_confidence(2.0)
    assert _value("vet_nutrition_ocr_confidence_count") == before_count + 3
    assert _value("vet_nutrition_ocr_confidence_sum") == pytest.approx(
        before_sum + 1.8,
    )

    before_plan_count = _value("vet_nutrition_plan_creation_seconds_count")
    metrics.record_plan_creation(0.25)
    metrics.record_plan_creation(-0.5)
    assert _value("vet_nutrition_plan_creation_seconds_count") == before_plan_count + 2


# --- Интеграция: API и сервисы ----------------------------------------------


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    """SQLite in-memory с внешними ключами и одним пользователем."""
    db = Database("sqlite+aiosqlite:///:memory:")

    @event.listens_for(db.engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    await db.create_tables()
    async with db.session() as session:
        await create_user(
            session,
            email=OWNER_EMAIL,
            hashed_password=hash_password(OWNER_PASSWORD),
        )
    yield db
    await db.dispose()


@pytest.fixture
async def client(database: Database) -> AsyncIterator[AsyncClient]:
    """HTTP-клиент без lifespan: БД подменяется зависимостью."""
    app.dependency_overrides[get_database] = lambda: database
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as http_client:
            yield http_client
    finally:
        app.dependency_overrides.pop(get_database, None)


async def _login(client: AsyncClient) -> dict[str, str]:
    response = await client.post(
        "/v1/auth/login",
        json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _user_id(database: Database, email: str) -> int:
    async with database.session() as session:
        result = await session.execute(select(User.id).where(User.email == email))
        return int(result.scalar_one())


async def _create_patient(
    client: AsyncClient,
    headers: dict[str, str],
) -> int:
    response = await client.post(
        "/v1/patients",
        headers=headers,
        json={"name": "Бобик", "species": "dog", "weight": 10.0},
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def _set_profile(
    client: AsyncClient,
    headers: dict[str, str],
    patient_id: int,
) -> None:
    response = await client.put(
        f"/v1/nutrition/profiles/{patient_id}",
        headers=headers,
        json={
            "neutered": True,
            "activity_level": "moderate",
            "bcs": 5,
            "diet_type": "commercial",
            "medical_conditions": [],
        },
    )
    assert response.status_code in (200, 201), response.text


async def _create_food(
    client: AsyncClient,
    headers: dict[str, str],
) -> int:
    response = await client.post(
        "/v1/nutrition/foods",
        headers=headers,
        json={
            "brand": "Acme",
            "product_name": "Chicken Adult",
            "species": "dog",
            "life_stage": "adult",
            "form": "dry",
            "is_complete": True,
            "guaranteed_analysis": {
                "protein": 28.0,
                "fat": 15.0,
                "fiber": 3.0,
                "moisture": 10.0,
            },
            "kcal_me_per_kg": 3500,
            "ingredients": "курица, рис",
            "source": "manual",
        },
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def _seed_ingredient(database: Database) -> int:
    async with database.session() as session:
        ingredient = Ingredient(
            name_ru="Курица",
            name_en="Chicken",
            category="meat",
            species="dog",
            basis="per_100g_raw",
            water=65.0,
            protein=20.0,
            fat=8.0,
            fiber=0.5,
            ash=1.0,
            kcal=150.0,
            calcium=0.9,
            phosphorus=0.5,
            zinc=10.0,
            iron=10.0,
            copper=1.0,
            vitamin_a=3000.0,
            vitamin_d=300.0,
            vitamin_e=20.0,
            omega3=0.2,
            confidence=0.9,
            source_ref="fdc:1",
        )
        session.add(ingredient)
        await session.commit()
        await session.refresh(ingredient)
        return ingredient.id


async def test_plan_creation_records_counters_and_duration(
    client: AsyncClient,
) -> None:
    headers = await _login(client)
    patient_id = await _create_patient(client, headers)
    await _set_profile(client, headers, patient_id)
    food_id = await _create_food(client, headers)

    before_plans = _value("vet_nutrition_plans_total", {"status": "draft"})
    before_count = _value("vet_nutrition_plan_creation_seconds_count")

    response = await client.post(
        "/v1/nutrition/plans",
        headers=headers,
        json={"patient_id": patient_id, "food_id": food_id},
    )

    assert response.status_code == 201, response.text
    assert _value("vet_nutrition_plans_total", {"status": "draft"}) == before_plans + 1
    assert _value("vet_nutrition_plan_creation_seconds_count") == before_count + 1


async def test_recipe_creation_records_draft_and_submit(
    client: AsyncClient,
    database: Database,
) -> None:
    headers = await _login(client)
    patient_id = await _create_patient(client, headers)
    ingredient_id = await _seed_ingredient(database)

    before_draft = _value("vet_nutrition_recipes_total", {"status": "draft"})
    created = await client.post(
        "/v1/nutrition/recipes",
        headers=headers,
        json={
            "patient_id": patient_id,
            "name": "Домашний рацион",
            "items": [{"ingredient_id": ingredient_id, "grams": 150}],
        },
    )
    assert created.status_code == 201, created.text
    assert _value("vet_nutrition_recipes_total", {"status": "draft"}) == before_draft + 1

    before_submitted = _value(
        "vet_nutrition_recipes_total",
        {"status": "submitted"},
    )
    submitted = await client.post(
        f"/v1/nutrition/recipes/{created.json()['id']}/submit",
        headers=headers,
    )
    assert submitted.status_code == 201, submitted.text
    assert (
        _value("vet_nutrition_recipes_total", {"status": "submitted"})
        == before_submitted + 1
    )


async def test_logs_and_weights_record_counters(client: AsyncClient) -> None:
    headers = await _login(client)
    patient_id = await _create_patient(client, headers)
    food_id = await _create_food(client, headers)

    before_logs = _value("vet_nutrition_logs_total")
    log_response = await client.post(
        "/v1/nutrition/logs",
        headers=headers,
        json={"patient_id": patient_id, "food_id": food_id, "amount_g": 100},
    )
    assert log_response.status_code == 201, log_response.text
    assert _value("vet_nutrition_logs_total") == before_logs + 1

    before_weights = _value("vet_nutrition_weight_entries_total")
    weight_response = await client.post(
        "/v1/nutrition/weights",
        headers=headers,
        json={"patient_id": patient_id, "weight_kg": 9.8, "bcs": 5},
    )
    assert weight_response.status_code == 201, weight_response.text
    assert _value("vet_nutrition_weight_entries_total") == before_weights + 1


# --- Интеграция: фоновый анализ фото ----------------------------------------


async def _seed_analysis(database: Database, user_id: int) -> int:
    async with database.session() as session:
        analysis = await create_food_analysis(session, user_id)
        return analysis.id


async def _process(
    database: Database,
    analysis_id: int,
    image_path: Path,
) -> None:
    await jobs.process_food_analysis(database, analysis_id, image_path)


async def test_process_food_analysis_records_result_and_confidence(
    database: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = await _user_id(database, OWNER_EMAIL)
    image_path = tmp_path / "label.jpg"
    image_path.write_bytes(b"fake-image-body")

    before_done = _value(
        "vet_nutrition_photo_analyses_total",
        {"result": "done"},
    )
    before_review = _value(
        "vet_nutrition_photo_analyses_total",
        {"result": "needs_review"},
    )
    before_failed = _value(
        "vet_nutrition_photo_analyses_total",
        {"result": "failed"},
    )
    before_count = _value("vet_nutrition_ocr_confidence_count")
    before_sum = _value("vet_nutrition_ocr_confidence_sum")

    async def done_ocr(_image: bytes) -> OcrResult:
        return OcrResult(text=LABEL_TEXT, confidence=0.9, provider="mock")

    monkeypatch.setattr(jobs, "extract_label_text", done_ocr)
    done_id = await _seed_analysis(database, user_id)
    await _process(database, done_id, image_path)

    async def low_ocr(_image: bytes) -> OcrResult:
        return OcrResult(text=LOW_CONFIDENCE_TEXT, confidence=0.6, provider="mock")

    monkeypatch.setattr(jobs, "extract_label_text", low_ocr)
    review_id = await _seed_analysis(database, user_id)
    await _process(database, review_id, image_path)

    async def failing_ocr(_image: bytes) -> OcrResult:
        raise OcrUnavailableError("tesseract_not_installed")

    monkeypatch.setattr(jobs, "extract_label_text", failing_ocr)
    failed_id = await _seed_analysis(database, user_id)
    await _process(database, failed_id, image_path)

    assert _value(
        "vet_nutrition_photo_analyses_total",
        {"result": "done"},
    ) == before_done + 1
    assert _value(
        "vet_nutrition_photo_analyses_total",
        {"result": "needs_review"},
    ) == before_review + 1
    assert _value(
        "vet_nutrition_photo_analyses_total",
        {"result": "failed"},
    ) == before_failed + 1
    assert _value("vet_nutrition_ocr_confidence_count") == before_count + 2
    assert _value("vet_nutrition_ocr_confidence_sum") == pytest.approx(
        before_sum + 1.5,
    )

    async with database.session() as session:
        failed = await session.get(FoodAnalysis, failed_id)
        assert failed is not None
        assert failed.status == "failed"
