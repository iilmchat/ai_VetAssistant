"""Интеграционные тесты API домашних рационов и gate ревью (T-218).

SQLite in-memory, JWT и ASGI-транспорт без сети. Проверяют расчёт рецепта,
CRUD, изоляцию пользователей, неполные нутриентные данные, отправку на
ревью, approve ревьюером, активацию только после approve, архивирование
предыдущего активного рациона и неизменяемость утверждённого рецепта.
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

OWNER_EMAIL = "recipes-owner@example.com"
OWNER_PASSWORD = "secret-pass-1"
OTHER_EMAIL = "recipes-other@example.com"
OTHER_PASSWORD = "secret-pass-2"
REVIEWER_EMAIL = "recipes-vet@example.com"
REVIEWER_PASSWORD = "secret-pass-3"


# --- Фикстуры ---------------------------------------------------------------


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
    name: str = "Бобик",
    species: str = "dog",
    weight: float | None = 10.0,
) -> int:
    payload: dict[str, object] = {"name": name, "species": species}
    if weight is not None:
        payload["weight"] = weight
    response = await client.post("/v1/patients", headers=headers, json=payload)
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


async def _seed_ingredient(
    database: Database,
    *,
    name_ru: str,
    name_en: str,
    **overrides: object,
) -> int:
    values: dict[str, object] = {
        "category": "meat",
        "species": "dog",
        "basis": "per_100g_raw",
        "water": 65.0,
        "protein": 20.0,
        "fat": 8.0,
        "fiber": 0.5,
        "ash": 1.0,
        "kcal": 150.0,
        "calcium": 0.9,
        "phosphorus": 0.5,
        "zinc": 10.0,
        "iron": 10.0,
        "copper": 1.0,
        "vitamin_a": 3000.0,
        "vitamin_d": 300.0,
        "vitamin_e": 40.0,
        "omega3": 0.5,
    }
    values.update(overrides)
    async with database.session() as session:
        ingredient = Ingredient(name_ru=name_ru, name_en=name_en, **values)
        session.add(ingredient)
        await session.commit()
        await session.refresh(ingredient)
        return ingredient.id


async def _seed_ingredients(database: Database) -> dict[str, int]:
    chicken = await _seed_ingredient(
        database,
        name_ru="Курица",
        name_en="Chicken",
    )
    rice = await _seed_ingredient(
        database,
        name_ru="Рис",
        name_en="Rice",
        category="grain",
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
    taurine = await _seed_ingredient(
        database,
        name_ru="Таурин",
        name_en="Taurine",
        category="supplement",
        is_supplement=True,
        water=0.0,
        protein=0.0,
        fat=0.0,
        fiber=0.0,
        ash=0.0,
        kcal=0.0,
        calcium=0.0,
        phosphorus=0.0,
        taurine=99.0,
        zinc=0.0,
        iron=0.0,
        copper=0.0,
        vitamin_a=0.0,
        vitamin_d=0.0,
        vitamin_e=0.0,
        omega3=0.0,
    )
    return {"chicken": chicken, "rice": rice, "taurine": taurine}


def _good_items(ids: dict[str, int]) -> list[dict[str, object]]:
    return [
        {
            "ingredient_id": ids["chicken"],
            "grams": 150,
            "state": "cooked",
        },
        {
            "ingredient_id": ids["rice"],
            "grams": 100,
            "state": "cooked",
        },
    ]


async def _create_recipe(
    client: AsyncClient,
    headers: dict[str, str],
    patient_id: int,
    items: list[dict[str, object]],
    *,
    name: str = "Домашний рацион",
    meals_per_day: int = 2,
    cooking_loss: float = 0.0,
    expected: int = 201,
) -> dict[str, Any]:
    response = await client.post(
        "/v1/nutrition/recipes",
        headers=headers,
        json={
            "patient_id": patient_id,
            "name": name,
            "items": items,
            "meals_per_day": meals_per_day,
            "cooking_loss": cooking_loss,
        },
    )
    assert response.status_code == expected, response.text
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


async def _approve(
    client: AsyncClient,
    headers: dict[str, str],
    review_id: int,
) -> dict[str, Any]:
    response = await client.post(
        f"/v1/nutrition/reviews/{review_id}/decide",
        headers=headers,
        json={"decision": "approved", "comment": "рацион сбалансирован"},
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _prepare_pet_and_ingredients(
    client: AsyncClient,
    database: Database,
    headers: dict[str, str],
) -> tuple[int, dict[str, int]]:
    patient_id = await _create_patient(client, headers)
    await _set_profile(client, headers, patient_id)
    ids = await _seed_ingredients(database)
    return patient_id, ids


# --- CRUD и расчёт ----------------------------------------------------------


async def test_create_list_get_and_patch_recipe(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    patient_id, ids = await _prepare_pet_and_ingredients(
        client,
        database,
        owner,
    )

    created = await _create_recipe(
        client,
        owner,
        patient_id,
        _good_items(ids),
    )
    assert created["status"] == "draft"
    assert created["is_active"] is False
    assert created["patient_id"] == patient_id
    assert created["total_kcal"] > 0
    assert created["total_grams"] == 250
    assert created["kcal_per_day"] is not None
    assert created["grams_per_day"] is not None
    assert created["meals_per_day"] == 2
    assert created["rules_version"]
    assert len(created["items"]) == 2
    assert {item["ingredient_id"] for item in created["items"]} == {
        ids["chicken"],
        ids["rice"],
    }
    assert created["adequacy"]["activation_allowed"] is True
    assert created["adequacy"]["nutrient_data_incomplete"] is False

    listed = await client.get(
        f"/v1/nutrition/recipes?patient_id={patient_id}",
        headers=owner,
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == created["id"]

    fetched = await client.get(
        f"/v1/nutrition/recipes/{created['id']}",
        headers=owner,
    )
    assert fetched.status_code == 200
    assert fetched.json()["name"] == created["name"]

    patched = await client.patch(
        f"/v1/nutrition/recipes/{created['id']}",
        headers=owner,
        json={
            "name": "Обновлённый рацион",
            "meals_per_day": 3,
            "cooking_loss": 0.1,
            "items": [
                {
                    "ingredient_id": ids["chicken"],
                    "grams": 180,
                    "state": "cooked",
                },
                {
                    "ingredient_id": ids["rice"],
                    "grams": 120,
                    "state": "cooked",
                },
            ],
        },
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["name"] == "Обновлённый рацион"
    assert body["meals_per_day"] == 3
    assert body["total_grams"] == 300
    assert len(body["items"]) == 2
    assert body["status"] == "draft"


async def test_foreign_recipe_and_patient_return_404(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    other = await _login(client, OTHER_EMAIL, OTHER_PASSWORD)
    patient_id, ids = await _prepare_pet_and_ingredients(
        client,
        database,
        owner,
    )
    recipe = await _create_recipe(client, owner, patient_id, _good_items(ids))

    assert (
        await client.get(
            f"/v1/nutrition/recipes/{recipe['id']}",
            headers=other,
        )
    ).status_code == 404
    assert (
        await client.patch(
            f"/v1/nutrition/recipes/{recipe['id']}",
            headers=other,
            json={"name": "Чужой"},
        )
    ).status_code == 404
    assert (
        await client.post(
            f"/v1/nutrition/recipes/{recipe['id']}/submit",
            headers=other,
        )
    ).status_code == 404
    assert (
        await client.get(
            f"/v1/nutrition/recipes?patient_id={patient_id}",
            headers=other,
        )
    ).status_code == 404


@pytest.mark.parametrize(
    "overrides",
    [
        {"meals_per_day": 0},
        {"meals_per_day": 7},
        {"cooking_loss": 0.6},
        {"items": []},
        {"name": ""},
    ],
)
async def test_recipe_payload_validation(
    client: AsyncClient,
    database: Database,
    overrides: dict[str, object],
) -> None:
    owner = await _login(client)
    patient_id, ids = await _prepare_pet_and_ingredients(
        client,
        database,
        owner,
    )
    payload: dict[str, object] = {
        "patient_id": patient_id,
        "name": "Рацион",
        "items": _good_items(ids),
        "meals_per_day": 2,
        "cooking_loss": 0.0,
    }
    payload.update(overrides)
    response = await client.post(
        "/v1/nutrition/recipes",
        headers=owner,
        json=payload,
    )
    assert response.status_code == 422, response.text


async def test_recipe_can_be_created_without_nutrition_profile(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    ids = await _seed_ingredients(database)

    recipe = await _create_recipe(
        client,
        owner,
        patient_id,
        _good_items(ids),
    )
    assert recipe["status"] == "draft"
    assert recipe["kcal_per_day"] is not None


# --- Неполные данные и gate активации --------------------------------------


async def test_incomplete_ingredient_blocks_submit_and_activation(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    await _set_profile(client, owner, patient_id)
    mystery = await _seed_ingredient(
        database,
        name_ru="Неизвестный ингредиент",
        name_en="Mystery meat",
        water=None,
        protein=None,
        fat=None,
        fiber=None,
        ash=None,
        calcium=None,
        phosphorus=None,
        zinc=None,
        iron=None,
        copper=None,
        vitamin_a=None,
        vitamin_d=None,
        vitamin_e=None,
        omega3=None,
    )

    recipe = await _create_recipe(
        client,
        owner,
        patient_id,
        [{"ingredient_id": mystery, "grams": 100, "state": "raw"}],
    )
    adequacy = recipe["adequacy"]
    assert adequacy["activation_allowed"] is False
    assert adequacy["nutrient_data_incomplete"] is True

    submit = await client.post(
        f"/v1/nutrition/recipes/{recipe['id']}/submit",
        headers=owner,
    )
    assert submit.status_code == 422, submit.text
    assert submit.json()["detail"] == "nutrient_data_incomplete"

    activate = await client.post(
        f"/v1/nutrition/recipes/{recipe['id']}/activate",
        headers=owner,
    )
    assert activate.status_code == 409, activate.text
    assert activate.json()["detail"] == "nutrient_data_incomplete"


async def test_activation_requires_approval(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    patient_id, ids = await _prepare_pet_and_ingredients(
        client,
        database,
        owner,
    )
    recipe = await _create_recipe(client, owner, patient_id, _good_items(ids))

    blocked = await client.post(
        f"/v1/nutrition/recipes/{recipe['id']}/activate",
        headers=owner,
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"] == "review_required"

    review = await _submit(client, owner, int(recipe["id"]))
    assert review["status"] == "pending"
    assert review["recipe_id"] == recipe["id"]
    assert review["plan_id"] is None

    still_blocked = await client.post(
        f"/v1/nutrition/recipes/{recipe['id']}/activate",
        headers=owner,
    )
    assert still_blocked.status_code == 409


async def test_reviewer_approval_allows_activation_and_archives_previous(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)
    patient_id, ids = await _prepare_pet_and_ingredients(
        client,
        database,
        owner,
    )

    first = await _create_recipe(
        client,
        owner,
        patient_id,
        _good_items(ids),
        name="Первый рацион",
    )
    first_review = await _submit(client, owner, int(first["id"]))
    await _approve(client, reviewer, int(first_review["id"]))
    first_activated = await client.post(
        f"/v1/nutrition/recipes/{first['id']}/activate",
        headers=owner,
    )
    assert first_activated.status_code == 200, first_activated.text
    assert first_activated.json()["is_active"] is True

    second = await _create_recipe(
        client,
        owner,
        patient_id,
        _good_items(ids),
        name="Второй рацион",
    )
    second_review = await _submit(client, owner, int(second["id"]))
    approved = await _approve(client, reviewer, int(second_review["id"]))
    assert approved["status"] == "approved"

    second_activated = await client.post(
        f"/v1/nutrition/recipes/{second['id']}/activate",
        headers=owner,
    )
    assert second_activated.status_code == 200, second_activated.text
    assert second_activated.json()["is_active"] is True

    archived = await client.get(
        f"/v1/nutrition/recipes/{first['id']}",
        headers=owner,
    )
    assert archived.status_code == 200
    assert archived.json()["is_active"] is False
    assert archived.json()["status"] == "archived"


async def test_approved_recipe_is_immutable(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)
    patient_id, ids = await _prepare_pet_and_ingredients(
        client,
        database,
        owner,
    )
    recipe = await _create_recipe(client, owner, patient_id, _good_items(ids))
    review = await _submit(client, owner, int(recipe["id"]))
    await _approve(client, reviewer, int(review["id"]))

    fetched = await client.get(
        f"/v1/nutrition/recipes/{recipe['id']}",
        headers=owner,
    )
    assert fetched.json()["status"] == "approved"
    assert fetched.json()["reviewer_id"] is not None
    assert fetched.json()["reviewed_at"] is not None
    assert fetched.json()["review_comment"]

    blocked = await client.patch(
        f"/v1/nutrition/recipes/{recipe['id']}",
        headers=owner,
        json={"name": "Новая версия"},
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"] == "recipe_approved_immutable"
