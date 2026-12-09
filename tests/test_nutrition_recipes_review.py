"""Тесты доменных правил и API ревью домашних рационов (T-218).

Чистые правила ``can_activate_recipe`` проверяются без БД. Интеграционная
часть использует SQLite in-memory и ASGI-клиент: очередь ревьюера содержит и
планы, и рецепты; решение по рецепту обновляет его статус; self-review и
не-ревьюер получают 403; повторная отправка идемпотентна, а после
``changes_requested`` рецепт можно исправить и отправить снова.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event

from app.auth import hash_password
from app.database import Database, create_user, get_database
from app.main import app
from app.nutrition.models import Ingredient, NutritionReview, Recipe
from app.nutrition.review import can_activate_recipe

OWNER_EMAIL = "recipe-review-owner@example.com"
OWNER_PASSWORD = "secret-pass-1"
OTHER_EMAIL = "recipe-review-other@example.com"
OTHER_PASSWORD = "secret-pass-2"
REVIEWER_EMAIL = "recipe-review-vet@example.com"
REVIEWER_PASSWORD = "secret-pass-3"

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


# --- Чистые правила ---------------------------------------------------------


def _recipe(
    created_at: datetime = NOW,
    *,
    activation_allowed: bool = True,
    incomplete: bool = False,
) -> Recipe:
    return Recipe(
        id=1,
        user_id=1,
        patient_id=1,
        name="Рацион",
        status="approved",
        is_active=False,
        total_kcal=100,
        total_grams=200,
        nutrients={},
        adequacy={
            "activation_allowed": activation_allowed,
            "nutrient_data_incomplete": incomplete,
        },
        meals_per_day=2,
        cooking_loss=0,
        created_at=created_at,
    )


def _review(
    status: str,
    *,
    created_at: datetime = NOW,
    review_id: int = 1,
) -> NutritionReview:
    return NutritionReview(
        id=review_id,
        user_id=1,
        patient_id=1,
        recipe_id=1,
        status=status,
        created_at=created_at,
    )


def test_can_activate_recipe_requires_fresh_approval() -> None:
    recipe = _recipe()
    older = _review("approved", created_at=NOW - timedelta(minutes=5))
    newer = _review("approved", created_at=NOW + timedelta(minutes=5))

    assert can_activate_recipe(recipe, [older]) is False
    assert can_activate_recipe(recipe, [newer]) is True
    assert can_activate_recipe(recipe, []) is False
    assert can_activate_recipe(recipe, [_review("pending", created_at=NOW)]) is False


def test_can_activate_recipe_respects_adequacy_and_completeness() -> None:
    approvals = [_review("approved", created_at=NOW + timedelta(minutes=1))]

    blocked_by_adequacy = _recipe(activation_allowed=False)
    assert can_activate_recipe(blocked_by_adequacy, approvals) is False

    incomplete = _recipe(incomplete=True)
    assert can_activate_recipe(incomplete, approvals) is False


# --- Фикстуры API -----------------------------------------------------------


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    """SQLite in-memory с внешними ключами и тремя пользователями."""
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


# --- Помощники --------------------------------------------------------------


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
    *,
    species: str = "dog",
) -> int:
    response = await client.post(
        "/v1/patients",
        headers=headers,
        json={"name": "Бобик", "species": species, "weight": 10.0},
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
        "diet_type": "home_cooked",
        "medical_conditions": [],
    }
    payload.update(overrides)
    response = await client.put(
        f"/v1/nutrition/profiles/{patient_id}",
        headers=headers,
        json=payload,
    )
    assert response.status_code in (200, 201), response.text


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


def _good_items(ids: dict[str, int]) -> list[dict[str, object]]:
    return [
        {"ingredient_id": ids["chicken"], "grams": 150, "state": "cooked"},
        {"ingredient_id": ids["rice"], "grams": 100, "state": "cooked"},
    ]


async def _create_recipe(
    client: AsyncClient,
    headers: dict[str, str],
    patient_id: int,
    ids: dict[str, int],
) -> dict[str, Any]:
    response = await client.post(
        "/v1/nutrition/recipes",
        headers=headers,
        json={
            "patient_id": patient_id,
            "name": "Домашний рацион",
            "items": _good_items(ids),
            "meals_per_day": 2,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def _submit(
    client: AsyncClient,
    headers: dict[str, str],
    recipe_id: int,
    *,
    expected: int = 201,
) -> dict[str, Any]:
    response = await client.post(
        f"/v1/nutrition/recipes/{recipe_id}/submit",
        headers=headers,
    )
    assert response.status_code == expected, response.text
    body: dict[str, Any] = response.json()
    return body


async def _decide(
    client: AsyncClient,
    headers: dict[str, str],
    review_id: int,
    decision: str,
    comment: str | None = None,
    *,
    expected: int = 200,
) -> dict[str, Any]:
    response = await client.post(
        f"/v1/nutrition/reviews/{review_id}/decide",
        headers=headers,
        json={"decision": decision, "comment": comment},
    )
    assert response.status_code == expected, response.text
    body: dict[str, Any] = response.json()
    return body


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


# --- Очередь и решения ------------------------------------------------------


async def test_queue_contains_plan_and_recipe(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)
    patient_id = await _create_patient(client, owner)
    await _set_profile(client, owner, patient_id, medical_conditions=["ckd"])
    ids = await _seed_ingredients(database)
    food_id = await _create_food(client, owner)

    plan_response = await client.post(
        "/v1/nutrition/plans",
        headers=owner,
        json={"patient_id": patient_id, "food_id": food_id},
    )
    assert plan_response.status_code == 201, plan_response.text
    plan_id = int(plan_response.json()["id"])
    plan_review = await client.post(
        f"/v1/nutrition/plans/{plan_id}/review",
        headers=owner,
    )
    assert plan_review.status_code == 201, plan_review.text

    recipe = await _create_recipe(client, owner, patient_id, ids)
    recipe_review = await _submit(client, owner, int(recipe["id"]))

    queue = await client.get("/v1/nutrition/reviews/queue", headers=reviewer)
    assert queue.status_code == 200, queue.text
    body = queue.json()
    assert body["total"] == 2
    assert {item["id"] for item in body["items"]} == {
        plan_review.json()["id"],
        recipe_review["id"],
    }
    by_id = {item["id"]: item for item in body["items"]}
    assert by_id[plan_review.json()["id"]]["plan_id"] == plan_id
    assert by_id[plan_review.json()["id"]]["recipe_id"] is None
    assert by_id[recipe_review["id"]]["recipe_id"] == recipe["id"]
    assert by_id[recipe_review["id"]]["plan_id"] is None


async def test_decide_recipe_review_updates_recipe(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)
    patient_id = await _create_patient(client, owner)
    await _set_profile(client, owner, patient_id)
    ids = await _seed_ingredients(database)
    recipe = await _create_recipe(client, owner, patient_id, ids)
    review = await _submit(client, owner, int(recipe["id"]))

    decided = await _decide(
        client,
        reviewer,
        int(review["id"]),
        "approved",
        "рацион сбалансирован",
    )
    assert decided["status"] == "approved"
    assert decided["recipe_id"] == recipe["id"]

    fetched = await client.get(
        f"/v1/nutrition/recipes/{recipe['id']}",
        headers=owner,
    )
    assert fetched.status_code == 200, fetched.text
    body = fetched.json()
    assert body["status"] == "approved"
    assert body["reviewer_id"] is not None
    assert body["reviewed_at"] is not None
    assert body["review_comment"] == "рацион сбалансирован"

    history = await client.get(
        f"/v1/nutrition/recipes/{recipe['id']}/reviews",
        headers=owner,
    )
    assert history.status_code == 200, history.text
    assert history.json()["total"] == 1
    assert history.json()["items"][0]["status"] == "approved"


async def test_self_review_and_non_reviewer_are_forbidden(
    client: AsyncClient,
    database: Database,
) -> None:
    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)
    patient_id = await _create_patient(client, reviewer)
    await _set_profile(client, reviewer, patient_id)
    ids = await _seed_ingredients(database)
    own_recipe = await _create_recipe(client, reviewer, patient_id, ids)
    own_review = await _submit(client, reviewer, int(own_recipe["id"]))

    self_review = await client.post(
        f"/v1/nutrition/reviews/{own_review['id']}/decide",
        headers=reviewer,
        json={"decision": "approved"},
    )
    assert self_review.status_code == 403, self_review.text
    assert self_review.json()["detail"] == "self_review_forbidden"

    owner = await _login(client)
    owner_patient = await _create_patient(client, owner)
    await _set_profile(client, owner, owner_patient)
    owner_recipe = await _create_recipe(client, owner, owner_patient, ids)
    owner_review = await _submit(client, owner, int(owner_recipe["id"]))

    non_reviewer = await client.post(
        f"/v1/nutrition/reviews/{owner_review['id']}/decide",
        headers=owner,
        json={"decision": "approved"},
    )
    assert non_reviewer.status_code == 403, non_reviewer.text


async def test_resubmit_is_idempotent_and_changes_can_be_resubmitted(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)
    patient_id = await _create_patient(client, owner)
    await _set_profile(client, owner, patient_id)
    ids = await _seed_ingredients(database)
    recipe = await _create_recipe(client, owner, patient_id, ids)
    recipe_id = int(recipe["id"])

    first = await _submit(client, owner, recipe_id)
    repeated = await _submit(client, owner, recipe_id, expected=200)
    assert repeated["id"] == first["id"]

    changes = await _decide(
        client,
        reviewer,
        int(first["id"]),
        "changes_requested",
        "уточните порцию",
    )
    assert changes["status"] == "changes_requested"

    fetched = await client.get(
        f"/v1/nutrition/recipes/{recipe_id}",
        headers=owner,
    )
    assert fetched.json()["status"] == "changes_requested"

    patched = await client.patch(
        f"/v1/nutrition/recipes/{recipe_id}",
        headers=owner,
        json={"name": "Исправленный рацион"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["status"] == "changes_requested"

    second = await _submit(client, owner, recipe_id)
    assert second["id"] != first["id"]
    assert second["status"] == "pending"

    history = await client.get(
        f"/v1/nutrition/recipes/{recipe_id}/reviews",
        headers=owner,
    )
    assert history.json()["total"] == 2

    approved = await _decide(
        client,
        reviewer,
        int(second["id"]),
        "approved",
        "теперь корректно",
    )
    assert approved["status"] == "approved"

    activated = await client.post(
        f"/v1/nutrition/recipes/{recipe_id}/activate",
        headers=owner,
    )
    assert activated.status_code == 200, activated.text
    assert activated.json()["is_active"] is True
