"""Интеграционные тесты API планов кормления (T-197).

SQLite in-memory, JWT и ASGI-транспорт без сети. Проверяют полный сценарий
«профиль → план → активация», версии, архивирование предыдущего активного
плана, изоляцию пользователей и коды ошибок:
``422`` с кодом для проблем плана, ``404`` для чужих объектов.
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

OWNER_EMAIL = "plans-owner@example.com"
OWNER_PASSWORD = "secret-pass-1"
OTHER_EMAIL = "plans-other@example.com"
OTHER_PASSWORD = "secret-pass-2"


# --- Фикстуры ---------------------------------------------------------------


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    """SQLite in-memory с внешними ключами и двумя пользователями."""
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
        "diet_type": "commercial",
        "medical_conditions": [],
    }
    payload.update(overrides)
    response = await client.put(
        f"/v1/nutrition/profiles/{patient_id}",
        headers=headers,
        json=payload,
    )
    assert response.status_code in (200, 201), response.text


async def _create_food(
    client: AsyncClient,
    headers: dict[str, str],
    **overrides: object,
) -> int:
    payload: dict[str, object] = {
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
    }
    payload.update(overrides)
    response = await client.post(
        "/v1/nutrition/foods",
        headers=headers,
        json=payload,
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def _prepare_pet(
    client: AsyncClient,
    headers: dict[str, str],
    **profile_overrides: object,
) -> tuple[int, int]:
    """Создать питомца 10 кг, профиль и корм; вернуть ``(patient, food)``."""
    patient_id = await _create_patient(client, headers)
    await _set_profile(client, headers, patient_id, **profile_overrides)
    food_id = await _create_food(client, headers)
    return patient_id, food_id


async def _create_plan(
    client: AsyncClient,
    headers: dict[str, str],
    patient_id: int,
    food_id: int,
    **overrides: object,
) -> dict[str, Any]:
    payload: dict[str, object] = {
        "patient_id": patient_id,
        "food_id": food_id,
        "meals_per_day": 2,
    }
    payload.update(overrides)
    response = await client.post(
        "/v1/nutrition/plans",
        headers=headers,
        json=payload,
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


# --- Авторизация ------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("POST", "/v1/nutrition/plans", {"patient_id": 1, "food_id": 1}),
        ("GET", "/v1/nutrition/plans?patient_id=1", None),
        ("GET", "/v1/nutrition/plans/1", None),
        ("POST", "/v1/nutrition/plans/1/activate", None),
    ],
)
async def test_plan_routes_require_authentication(
    client: AsyncClient,
    method: str,
    path: str,
    payload: dict[str, object] | None,
) -> None:
    response = await client.request(method, path, json=payload)
    assert response.status_code == 401, (method, path, response.text)


# --- Основной сценарий ------------------------------------------------------


async def test_plan_create_list_get_and_activate(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id, food_id = await _prepare_pet(client, owner)

    created = await _create_plan(client, owner, patient_id, food_id)
    plan_id = int(created["id"])

    assert created["patient_id"] == patient_id
    assert created["version"] == 1
    assert created["status"] == "draft"
    assert created["rer_kcal"] == pytest.approx(393.6, abs=0.1)
    assert created["mer_kcal"] >= created["rer_kcal"]
    assert created["kcal_target_min"] <= created["kcal_target_max"]
    assert created["vet_review_required"] is False
    assert created["explanation"]
    assert created["sources"]
    assert created["valid_until"] is not None
    assert "user_id" not in created

    assert len(created["items"]) == 1
    item = created["items"][0]
    assert item["food_id"] == food_id
    assert item["role"] == "main"
    assert item["grams_per_day"] > 0
    assert item["kcal_per_day"] == pytest.approx(created["mer_kcal"], rel=0.01)
    assert item["meals_per_day"] == 2
    assert item["schedule"] == ["08:00", "20:00"]

    listing = await client.get(
        "/v1/nutrition/plans",
        headers=owner,
        params={"patient_id": patient_id},
    )
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert body["total"] == 1
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert [entry["id"] for entry in body["items"]] == [plan_id]
    assert body["items"][0]["items"]

    fetched = await client.get(f"/v1/nutrition/plans/{plan_id}", headers=owner)
    assert fetched.status_code == 200
    assert fetched.json()["items"][0]["food_id"] == food_id

    # Вторая версия плана; активация архивирует предыдущий активный.
    second = await _create_plan(client, owner, patient_id, food_id)
    second_id = int(second["id"])
    assert second["version"] == 2

    activated = await client.post(
        f"/v1/nutrition/plans/{second_id}/activate",
        headers=owner,
    )
    assert activated.status_code == 200, activated.text
    assert activated.json()["status"] == "active"

    still_draft = await client.get(f"/v1/nutrition/plans/{plan_id}", headers=owner)
    assert still_draft.json()["status"] == "draft"

    reactivated = await client.post(
        f"/v1/nutrition/plans/{plan_id}/activate",
        headers=owner,
    )
    assert reactivated.status_code == 200
    assert reactivated.json()["status"] == "active"

    archived = await client.get(f"/v1/nutrition/plans/{second_id}", headers=owner)
    assert archived.json()["status"] == "archived"

    listing_all = await client.get(
        "/v1/nutrition/plans",
        headers=owner,
        params={"patient_id": patient_id},
    )
    assert listing_all.json()["total"] == 2
    assert listing_all.json()["items"][0]["version"] == 2


async def test_plan_custom_schedule_and_meals(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id, food_id = await _prepare_pet(client, owner)

    created = await _create_plan(
        client,
        owner,
        patient_id,
        food_id,
        meals_per_day=3,
        schedule=["09:00", "14:00", "19:00"],
    )

    item = created["items"][0]
    assert item["meals_per_day"] == 3
    assert item["schedule"] == ["09:00", "14:00", "19:00"]


# --- Ошибки валидации -------------------------------------------------------


async def test_plan_without_calories_returns_422(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    await _set_profile(client, owner, patient_id)
    food_id = await _create_food(
        client,
        owner,
        kcal_me_per_kg=None,
        guaranteed_analysis={},
    )

    response = await client.post(
        "/v1/nutrition/plans",
        headers=owner,
        json={"patient_id": patient_id, "food_id": food_id},
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "missing_calories"


async def test_plan_without_patient_weight_returns_422(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner, weight=None)
    await _set_profile(client, owner, patient_id)
    food_id = await _create_food(client, owner)

    response = await client.post(
        "/v1/nutrition/plans",
        headers=owner,
        json={"patient_id": patient_id, "food_id": food_id},
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "patient_weight_required"


async def test_plan_with_species_mismatch_returns_422(client: AsyncClient) -> None:
    owner = await _login(client)
    cat_id = await _create_patient(client, owner, name="Мурка", species="cat")
    await _set_profile(client, owner, cat_id, neutered=True, activity_level="low")
    dog_food = await _create_food(client, owner, species="dog")

    response = await client.post(
        "/v1/nutrition/plans",
        headers=owner,
        json={"patient_id": cat_id, "food_id": dog_food},
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "species_mismatch"


async def test_plan_without_profile_returns_404(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    food_id = await _create_food(client, owner)

    response = await client.post(
        "/v1/nutrition/plans",
        headers=owner,
        json={"patient_id": patient_id, "food_id": food_id},
    )
    assert response.status_code == 404, response.text


async def test_plan_payload_validation(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id, food_id = await _prepare_pet(client, owner)

    for meals in (0, 7):
        response = await client.post(
            "/v1/nutrition/plans",
            headers=owner,
            json={
                "patient_id": patient_id,
                "food_id": food_id,
                "meals_per_day": meals,
            },
        )
        assert response.status_code == 422, response.text

    bad_schedule = await client.post(
        "/v1/nutrition/plans",
        headers=owner,
        json={
            "patient_id": patient_id,
            "food_id": food_id,
            "meals_per_day": 2,
            "schedule": ["08:00"],
        },
    )
    assert bad_schedule.status_code == 422

    bad_time = await client.post(
        "/v1/nutrition/plans",
        headers=owner,
        json={
            "patient_id": patient_id,
            "food_id": food_id,
            "meals_per_day": 1,
            "schedule": ["8:00"],
        },
    )
    assert bad_time.status_code == 422

    bad_patient = await client.post(
        "/v1/nutrition/plans",
        headers=owner,
        json={"patient_id": 0, "food_id": food_id},
    )
    assert bad_patient.status_code == 422


# --- Безопасность и ветфлаги ------------------------------------------------


async def test_plan_with_ckd_requires_vet_review(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id, food_id = await _prepare_pet(
        client,
        owner,
        bcs=6,
        medical_conditions=["ckd"],
    )

    created = await _create_plan(client, owner, patient_id, food_id)

    assert created["vet_review_required"] is True
    assert "high_risk_condition" in created["safety_flags"]
    assert created["bcs"] == 6
    assert "согласование" in created["explanation"]


async def test_plan_with_incomplete_food_requires_vet_review(
    client: AsyncClient,
) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    await _set_profile(client, owner, patient_id)
    food_id = await _create_food(client, owner, is_complete=False)

    created = await _create_plan(client, owner, patient_id, food_id)

    assert created["vet_review_required"] is True
    assert "not_complete_food" in created["safety_flags"]


# --- Изоляция пользователей -------------------------------------------------


async def test_plans_are_isolated_between_users(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id, food_id = await _prepare_pet(client, owner)
    plan = await _create_plan(client, owner, patient_id, food_id)
    plan_id = int(plan["id"])

    other = await _login(client, OTHER_EMAIL, OTHER_PASSWORD)

    assert (
        await client.get(f"/v1/nutrition/plans/{plan_id}", headers=other)
    ).status_code == 404
    assert (
        await client.post(f"/v1/nutrition/plans/{plan_id}/activate", headers=other)
    ).status_code == 404
    assert (
        await client.get(
            "/v1/nutrition/plans",
            headers=other,
            params={"patient_id": patient_id},
        )
    ).status_code == 404
    assert (
        await client.post(
            "/v1/nutrition/plans",
            headers=other,
            json={"patient_id": patient_id, "food_id": food_id},
        )
    ).status_code == 404

    # Чужой корм недоступен даже для своего питомца.
    other_patient = await _create_patient(
        client,
        other,
        name="Рекс",
        weight=12.0,
    )
    await _set_profile(client, other, other_patient)
    assert (
        await client.post(
            "/v1/nutrition/plans",
            headers=other,
            json={"patient_id": other_patient, "food_id": food_id},
        )
    ).status_code == 404

    # Свой питомец второго пользователя пока без планов.
    other_list = await client.get(
        "/v1/nutrition/plans",
        headers=other,
        params={"patient_id": other_patient},
    )
    assert other_list.status_code == 200
    assert other_list.json()["total"] == 0
