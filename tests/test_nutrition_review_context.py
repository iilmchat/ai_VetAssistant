"""Интеграционные тесты контекста ревью для нутрициолога (U-06).

Проверяют ``GET /v1/nutrition/reviews/{review_id}/context``: доступ по роли
ревьюера (не по владельцу), план с позициями и кормами, домашний рацион с
ингредиентами и adequacy, историю ревью (новые сверху) и отсутствие email
владельца в ответе.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event

from app.auth import hash_password
from app.database import Database, create_user, get_database
from app.main import app
from app.nutrition.models import Ingredient

OWNER_EMAIL = "context-owner@example.com"
OWNER_PASSWORD = "secret-pass-1"
OTHER_EMAIL = "context-other@example.com"
OTHER_PASSWORD = "secret-pass-2"
REVIEWER_EMAIL = "context-vet@example.com"
REVIEWER_PASSWORD = "secret-pass-3"
REVIEWER2_EMAIL = "context-vet-2@example.com"
REVIEWER2_PASSWORD = "secret-pass-4"


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    """SQLite in-memory с владельцем и двумя пользователями-ревьюерами."""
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
        await create_user(
            session,
            email=OTHER_EMAIL,
            hashed_password=hash_password(OTHER_PASSWORD),
        )
        reviewer = await create_user(
            session,
            email=REVIEWER_EMAIL,
            hashed_password=hash_password(REVIEWER_PASSWORD),
        )
        reviewer.is_nutrition_reviewer = True
        reviewer2 = await create_user(
            session,
            email=REVIEWER2_EMAIL,
            hashed_password=hash_password(REVIEWER2_PASSWORD),
        )
        reviewer2.is_nutrition_reviewer = True
        await session.commit()
    yield db
    await db.dispose()


@pytest.fixture
async def client(database: Database) -> AsyncIterator[AsyncClient]:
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


async def _login(
    client: AsyncClient,
    email: str = OWNER_EMAIL,
    password: str = OWNER_PASSWORD,
) -> dict[str, str]:
    response = await client.post(
        "/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _create_patient(
    client: AsyncClient,
    headers: dict[str, str],
) -> int:
    response = await client.post(
        "/v1/patients",
        headers=headers,
        json={
            "name": "Бобик",
            "species": "dog",
            "breed": "Лабрадор",
            "weight": 10.0,
            "known_allergies": "курица",
            "chronic_conditions": "ХБП",
        },
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def _set_profile(
    client: AsyncClient,
    headers: dict[str, str],
    patient_id: int,
    **overrides: object,
) -> None:
    payload: dict[str, object] = {
        "neutered": True,
        "activity_level": "moderate",
        "bcs": 5,
        "diet_type": "commercial",
        "food_allergies": "курица",
        "medical_conditions": ["ckd"],
        "notes": "наблюдение",
    }
    payload.update(overrides)
    response = await client.put(
        f"/v1/nutrition/profiles/{patient_id}",
        headers=headers,
        json=payload,
    )
    assert response.status_code in (200, 201), response.text


async def _create_food(client: AsyncClient, headers: dict[str, str]) -> int:
    response = await client.post(
        "/v1/nutrition/foods",
        headers=headers,
        json={
            "brand": "Acme",
            "product_name": "Renal Adult",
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
            "source": "manual",
        },
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def _create_plan(
    client: AsyncClient,
    headers: dict[str, str],
    patient_id: int,
    food_id: int,
) -> dict[str, Any]:
    response = await client.post(
        "/v1/nutrition/plans",
        headers=headers,
        json={"patient_id": patient_id, "food_id": food_id, "meals_per_day": 2},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def _submit_plan_review(
    client: AsyncClient,
    headers: dict[str, str],
    plan_id: int,
) -> dict[str, Any]:
    response = await client.post(
        f"/v1/nutrition/plans/{plan_id}/review",
        headers=headers,
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def _decide(
    client: AsyncClient,
    headers: dict[str, str],
    review_id: int,
    decision: str,
    comment: str | None = None,
) -> dict[str, Any]:
    response = await client.post(
        f"/v1/nutrition/reviews/{review_id}/decide",
        headers=headers,
        json={"decision": decision, "comment": comment},
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _seed_ingredients(database: Database) -> dict[str, int]:
    async with database.session() as session:
        chicken = Ingredient(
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
            vitamin_e=40.0,
            omega3=0.5,
        )
        rice = Ingredient(
            name_ru="Рис",
            name_en="Rice",
            category="grain",
            species="dog",
            basis="per_100g_cooked",
            water=70.0,
            protein=2.5,
            fat=0.3,
            fiber=0.4,
            ash=0.2,
            kcal=110.0,
            calcium=0.01,
            phosphorus=0.04,
            zinc=0.5,
            iron=0.2,
            copper=0.05,
            vitamin_a=0.0,
            vitamin_d=0.0,
            vitamin_e=0.1,
            omega3=0.01,
        )
        session.add_all((chicken, rice))
        await session.commit()
        await session.refresh(chicken)
        await session.refresh(rice)
        return {"chicken": chicken.id, "rice": rice.id}


async def _prepare_plan_review(
    client: AsyncClient,
    database: Database,
) -> tuple[dict[str, str], int, dict[str, Any]]:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    await _set_profile(client, owner, patient_id)
    food_id = await _create_food(client, owner)
    plan = await _create_plan(client, owner, patient_id, food_id)
    assert plan["vet_review_required"] is True
    review = await _submit_plan_review(client, owner, int(plan["id"]))
    return owner, patient_id, review


async def test_plan_review_context_contains_patient_profile_plan_and_food(
    client: AsyncClient,
    database: Database,
) -> None:
    _owner, patient_id, review = await _prepare_plan_review(client, database)
    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)

    response = await client.get(
        f"/v1/nutrition/reviews/{review['id']}/context",
        headers=reviewer,
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["review"]["id"] == review["id"]
    assert body["review"]["plan_id"] == review["plan_id"]
    assert body["review"]["recipe_id"] is None
    assert body["review"]["status"] == "pending"
    assert body["recipe"] is None

    assert len(body["history"]) == 1
    assert body["history"][0]["id"] == review["id"]
    assert body["history"][0]["status"] == "pending"

    patient = body["patient"]
    assert patient["id"] == patient_id
    assert patient["name"] == "Бобик"
    assert patient["species"] == "dog"
    assert patient["breed"] == "Лабрадор"
    assert patient["weight"] == 10.0
    assert patient["known_allergies"] == "курица"
    assert patient["chronic_conditions"] == "ХБП"

    profile = body["profile"]
    assert profile["neutered"] is True
    assert profile["activity_level"] == "moderate"
    assert profile["bcs"] == 5
    assert profile["diet_type"] == "commercial"
    assert profile["food_allergies"] == "курица"
    assert profile["medical_conditions"] == ["ckd"]
    assert profile["notes"] == "наблюдение"

    plan = body["plan"]
    assert plan["id"] == review["plan_id"]
    assert plan["patient_id"] == patient_id
    assert plan["vet_review_required"] is True
    assert plan["items"], "в плане должна быть хотя бы одна позиция"
    item = plan["items"][0]
    assert item["food_brand"] == "Acme"
    assert item["food_name"] == "Renal Adult"
    assert item["role"] == "main"
    assert item["grams_per_day"] > 0
    assert item["meals_per_day"] == 2

    # Email владельца не должен раскрываться в контексте.
    assert OWNER_EMAIL not in response.text
    assert "email" not in body["patient"]


async def test_recipe_review_context_contains_adequacy_and_ingredients(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)
    patient_id = await _create_patient(client, owner)
    await _set_profile(client, owner, patient_id, diet_type="home_cooked")
    ids = await _seed_ingredients(database)

    created = await client.post(
        "/v1/nutrition/recipes",
        headers=owner,
        json={
            "patient_id": patient_id,
            "name": "Домашний рацион",
            "items": [
                {"ingredient_id": ids["chicken"], "grams": 150, "state": "cooked"},
                {"ingredient_id": ids["rice"], "grams": 100, "state": "cooked"},
            ],
            "meals_per_day": 2,
        },
    )
    assert created.status_code == 201, created.text
    recipe = created.json()
    submitted = await client.post(
        f"/v1/nutrition/recipes/{recipe['id']}/submit",
        headers=owner,
    )
    assert submitted.status_code == 201, submitted.text
    review = submitted.json()

    response = await client.get(
        f"/v1/nutrition/reviews/{review['id']}/context",
        headers=reviewer,
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["plan"] is None
    assert body["review"]["recipe_id"] == recipe["id"]
    assert body["review"]["plan_id"] is None
    assert body["patient"]["id"] == patient_id
    assert body["profile"] is not None
    assert len(body["history"]) == 1

    context_recipe = body["recipe"]
    assert context_recipe["id"] == recipe["id"]
    assert context_recipe["name"] == "Домашний рацион"
    assert isinstance(context_recipe["adequacy"], dict)
    assert isinstance(context_recipe["nutrients"], dict)
    assert len(context_recipe["items"]) == 2
    names = {
        (item["ingredient_name_ru"], item["ingredient_name_en"])
        for item in context_recipe["items"]
    }
    assert names == {("Курица", "Chicken"), ("Рис", "Rice")}
    assert all(item["grams"] > 0 for item in context_recipe["items"])


async def test_context_history_orders_newest_first(
    client: AsyncClient,
    database: Database,
) -> None:
    owner, _patient_id, first = await _prepare_plan_review(client, database)
    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)
    plan_id = int(first["plan_id"])

    await _decide(client, reviewer, int(first["id"]), "approved", "ок")
    second = await _submit_plan_review(client, owner, plan_id)
    assert second["status"] == "pending"

    response = await client.get(
        f"/v1/nutrition/reviews/{second['id']}/context",
        headers=reviewer,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    history = body["history"]
    assert [item["id"] for item in history] == [second["id"], first["id"]]
    assert [item["status"] for item in history] == ["pending", "approved"]
    assert history[1]["comment"] == "ок"
    assert history[1]["resolved_at"] is not None


async def test_context_is_available_to_any_reviewer_role(
    client: AsyncClient,
    database: Database,
) -> None:
    _owner, _patient_id, review = await _prepare_plan_review(client, database)
    second_reviewer = await _login(client, REVIEWER2_EMAIL, REVIEWER2_PASSWORD)

    response = await client.get(
        f"/v1/nutrition/reviews/{review['id']}/context",
        headers=second_reviewer,
    )
    assert response.status_code == 200, response.text
    assert response.json()["review"]["id"] == review["id"]


async def test_context_forbidden_for_non_reviewer(
    client: AsyncClient,
    database: Database,
) -> None:
    owner, _patient_id, review = await _prepare_plan_review(client, database)

    response = await client.get(
        f"/v1/nutrition/reviews/{review['id']}/context",
        headers=owner,
    )
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "Требуется роль ревьюера"


async def test_context_requires_authentication(client: AsyncClient) -> None:
    response = await client.get("/v1/nutrition/reviews/1/context")
    assert response.status_code == 401, response.text


async def test_context_missing_review_returns_404(client: AsyncClient) -> None:
    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)
    response = await client.get(
        "/v1/nutrition/reviews/999999/context",
        headers=reviewer,
    )
    assert response.status_code == 404, response.text
