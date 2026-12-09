"""Интеграционные тесты дневника, веса и отчёта врачу (T-211).

SQLite in-memory, JWT и ASGI-транспорт без сети. Проверяют серверный расчёт
калорий по корму, изоляцию пользователей, валидацию BCS/веса, фильтр по
периоду и Markdown-отчёт для врача с дисклеймером.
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

OWNER_EMAIL = "diary-owner@example.com"
OWNER_PASSWORD = "secret-pass-1"
OTHER_EMAIL = "diary-other@example.com"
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


async def _create_active_plan(
    client: AsyncClient,
    headers: dict[str, str],
    patient_id: int,
    food_id: int,
) -> dict[str, Any]:
    created = await client.post(
        "/v1/nutrition/plans",
        headers=headers,
        json={"patient_id": patient_id, "food_id": food_id},
    )
    assert created.status_code == 201, created.text
    plan: dict[str, Any] = created.json()
    activated = await client.post(
        f"/v1/nutrition/plans/{plan['id']}/activate",
        headers=headers,
    )
    assert activated.status_code == 200, activated.text
    return plan


async def _add_log(
    client: AsyncClient,
    headers: dict[str, str],
    patient_id: int,
    food_id: int,
    *,
    amount_g: float = 100.0,
    eaten_at: datetime | None = None,
) -> dict[str, Any]:
    payload: dict[str, object] = {
        "patient_id": patient_id,
        "food_id": food_id,
        "amount_g": amount_g,
    }
    if eaten_at is not None:
        payload["eaten_at"] = eaten_at.isoformat()
    response = await client.post("/v1/nutrition/logs", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


# --- Авторизация ------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("POST", "/v1/nutrition/logs", {"patient_id": 1, "food_id": 1, "amount_g": 10}),
        ("GET", "/v1/nutrition/logs?patient_id=1", None),
        ("POST", "/v1/nutrition/weights", {"patient_id": 1, "weight_kg": 10}),
        ("GET", "/v1/nutrition/weights?patient_id=1", None),
        ("GET", "/v1/nutrition/report/1", None),
    ],
)
async def test_diary_routes_require_authentication(
    client: AsyncClient,
    method: str,
    path: str,
    payload: dict[str, object] | None,
) -> None:
    response = await client.request(method, path, json=payload)
    assert response.status_code == 401, (method, path, response.text)


# --- Дневник кормления ------------------------------------------------------


async def test_feeding_log_kcal_and_list(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    food_id = await _create_food(client, owner)

    created = await _add_log(client, owner, patient_id, food_id, amount_g=100.0)

    assert created["patient_id"] == patient_id
    assert created["food_id"] == food_id
    assert created["amount_g"] == pytest.approx(100.0)
    # 3500 ккал/кг × 100 г / 1000 = 350 ккал.
    assert created["kcal"] == pytest.approx(350.0, abs=0.01)
    assert created["note"] is None
    assert "user_id" not in created

    listing = await client.get(
        "/v1/nutrition/logs",
        headers=owner,
        params={"patient_id": patient_id},
    )
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert body["total"] == 1
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert body["items"][0]["kcal"] == pytest.approx(350.0, abs=0.01)


async def test_feeding_log_period_filter(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    food_id = await _create_food(client, owner)
    now = datetime.now(UTC)

    await _add_log(client, owner, patient_id, food_id, eaten_at=now - timedelta(days=10))

    recent = await client.get(
        "/v1/nutrition/logs",
        headers=owner,
        params={
            "patient_id": patient_id,
            "from": (now - timedelta(days=5)).isoformat(),
            "to": now.isoformat(),
        },
    )
    assert recent.status_code == 200, recent.text
    assert recent.json()["total"] == 0

    wide = await client.get(
        "/v1/nutrition/logs",
        headers=owner,
        params={
            "patient_id": patient_id,
            "from": (now - timedelta(days=15)).isoformat(),
            "to": now.isoformat(),
        },
    )
    assert wide.status_code == 200, wide.text
    assert wide.json()["total"] == 1


async def test_feeding_log_missing_calories_returns_422(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    food_id = await _create_food(
        client,
        owner,
        kcal_me_per_kg=None,
        guaranteed_analysis={},
    )

    response = await client.post(
        "/v1/nutrition/logs",
        headers=owner,
        json={"patient_id": patient_id, "food_id": food_id, "amount_g": 100},
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "food_missing_calories"


async def test_feeding_log_foreign_food_returns_422(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    other = await _login(client, OTHER_EMAIL, OTHER_PASSWORD)
    foreign_food = await _create_food(client, other)

    response = await client.post(
        "/v1/nutrition/logs",
        headers=owner,
        json={"patient_id": patient_id, "food_id": foreign_food, "amount_g": 100},
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "food_not_found"


async def test_feeding_log_payload_validation(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    food_id = await _create_food(client, owner)

    for payload in (
        {"patient_id": patient_id, "amount_g": 100},
        {"patient_id": patient_id, "food_id": food_id, "amount_g": 0},
        {"patient_id": patient_id, "food_id": food_id, "amount_g": 100, "note": "x" * 501},
        {"patient_id": 0, "food_id": food_id, "amount_g": 100},
    ):
        response = await client.post(
            "/v1/nutrition/logs",
            headers=owner,
            json=payload,
        )
        assert response.status_code == 422, (payload, response.text)


async def test_feeding_log_foreign_patient_returns_404(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    food_id = await _create_food(client, owner)
    other = await _login(client, OTHER_EMAIL, OTHER_PASSWORD)

    created = await client.post(
        "/v1/nutrition/logs",
        headers=other,
        json={"patient_id": patient_id, "food_id": food_id, "amount_g": 100},
    )
    assert created.status_code == 404, created.text

    listing = await client.get(
        "/v1/nutrition/logs",
        headers=other,
        params={"patient_id": patient_id},
    )
    assert listing.status_code == 404, listing.text


# --- Вес и BCS --------------------------------------------------------------


async def test_weight_create_and_list(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)

    first = await client.post(
        "/v1/nutrition/weights",
        headers=owner,
        json={"patient_id": patient_id, "weight_kg": 10.5, "bcs": 5},
    )
    assert first.status_code == 201, first.text
    assert first.json()["weight_kg"] == pytest.approx(10.5)
    assert first.json()["bcs"] == 5

    second = await client.post(
        "/v1/nutrition/weights",
        headers=owner,
        json={"patient_id": patient_id, "weight_kg": 10.2},
    )
    assert second.status_code == 201, second.text
    assert second.json()["bcs"] is None

    listing = await client.get(
        "/v1/nutrition/weights",
        headers=owner,
        params={"patient_id": patient_id},
    )
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert body["total"] == 2
    assert [item["weight_kg"] for item in body["items"]] == pytest.approx([10.2, 10.5])


async def test_weight_validation(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)

    invalid_payloads = (
        {"patient_id": patient_id, "weight_kg": 0},
        {"patient_id": patient_id, "weight_kg": 200},
        {"patient_id": patient_id, "weight_kg": 10, "bcs": 0},
        {"patient_id": patient_id, "weight_kg": 10, "bcs": 10},
    )
    for payload in invalid_payloads:
        response = await client.post(
            "/v1/nutrition/weights",
            headers=owner,
            json=payload,
        )
        assert response.status_code == 422, (payload, response.text)


async def test_weight_foreign_patient_returns_404(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    other = await _login(client, OTHER_EMAIL, OTHER_PASSWORD)

    created = await client.post(
        "/v1/nutrition/weights",
        headers=other,
        json={"patient_id": patient_id, "weight_kg": 11.0},
    )
    assert created.status_code == 404, created.text

    listing = await client.get(
        "/v1/nutrition/weights",
        headers=other,
        params={"patient_id": patient_id},
    )
    assert listing.status_code == 404, listing.text


# --- Отчёт врачу ------------------------------------------------------------


async def test_report_contains_pet_plan_and_disclaimer(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    await _set_profile(client, owner, patient_id)
    food_id = await _create_food(client, owner)
    await _create_active_plan(client, owner, patient_id, food_id)
    await _add_log(client, owner, patient_id, food_id, amount_g=100.0)
    await client.post(
        "/v1/nutrition/weights",
        headers=owner,
        json={"patient_id": patient_id, "weight_kg": 10.4, "bcs": 5},
    )

    response = await client.get(
        f"/v1/nutrition/report/{patient_id}",
        headers=owner,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["patient_id"] == patient_id
    assert body["generated_at"]

    markdown = body["markdown"]
    assert "Бобик" in markdown
    assert "Активный план кормления" in markdown
    assert "MER" in markdown
    assert "ккал" in markdown
    assert "Дневник кормления" in markdown
    assert "10.40" in markdown
    assert "не является ветеринарным назначением" in markdown.lower()


async def test_report_without_history_still_returns_markdown(
    client: AsyncClient,
) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner, name="Пустой")

    response = await client.get(
        f"/v1/nutrition/report/{patient_id}",
        headers=owner,
    )
    assert response.status_code == 200, response.text
    markdown = response.json()["markdown"]
    assert "Пустой" in markdown
    assert "Активный план кормления не найден" in markdown
    assert "Измерений веса за период нет" in markdown
    assert "не является ветеринарным назначением" in markdown.lower()


async def test_report_foreign_patient_returns_404(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    other = await _login(client, OTHER_EMAIL, OTHER_PASSWORD)

    response = await client.get(
        f"/v1/nutrition/report/{patient_id}",
        headers=other,
    )
    assert response.status_code == 404, response.text


async def test_report_invalid_period_returns_422(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    now = datetime.now(UTC)

    response = await client.get(
        f"/v1/nutrition/report/{patient_id}",
        headers=owner,
        params={
            "from": now.isoformat(),
            "to": (now - timedelta(days=1)).isoformat(),
        },
    )
    assert response.status_code == 422, response.text
