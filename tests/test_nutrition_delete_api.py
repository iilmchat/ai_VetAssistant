"""Интеграционные тесты удаления приватных данных питания (U-10).

SQLite in-memory, JWT и ASGI-транспорт без сети. Проверяются ``204``/``404``,
изоляция пользователей, удаление файла фото-анализа (включая отсутствующий
файл), сохранение связанного ``Food`` и требование аутентификации.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, select

from app.auth import hash_password
from app.database import Database, User, create_user, get_database
from app.main import app
from app.nutrition import api as nutrition_api
from app.nutrition.models import FeedingLog, FoodAnalysis, WeightLog
from app.nutrition.repository import create_food_analysis
from app.settings import AppSettings

OWNER_EMAIL = "delete-owner@example.com"
OWNER_PASSWORD = "secret-pass-1"
OTHER_EMAIL = "delete-other@example.com"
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


@pytest.fixture()
def delete_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppSettings:
    """Настройки с временной папкой загрузок."""
    settings = AppSettings(
        _env_file=None,
        nutrition_upload_dir=tmp_path / "uploads" / "nutrition",
    )
    monkeypatch.setattr(nutrition_api, "get_app_settings", lambda: settings)
    return settings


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


async def _user_id(database: Database, email: str) -> int:
    async with database.session() as session:
        result = await session.execute(select(User.id).where(User.email == email))
        return int(result.scalar_one())


async def _create_patient(client: AsyncClient, headers: dict[str, str]) -> int:
    response = await client.post(
        "/v1/patients",
        headers=headers,
        json={"name": "Бобик", "species": "dog", "weight": 10.0},
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def _create_food(client: AsyncClient, headers: dict[str, str]) -> int:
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
            "guaranteed_analysis": {"protein": 28.0, "fat": 15.0},
            "kcal_me_per_kg": 3500,
            "source": "manual",
        },
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def _create_log(
    client: AsyncClient,
    headers: dict[str, str],
    patient_id: int,
    food_id: int,
) -> int:
    response = await client.post(
        "/v1/nutrition/logs",
        headers=headers,
        json={"patient_id": patient_id, "food_id": food_id, "amount_g": 100.0},
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def _create_weight(
    client: AsyncClient,
    headers: dict[str, str],
    patient_id: int,
) -> int:
    response = await client.post(
        "/v1/nutrition/weights",
        headers=headers,
        json={"patient_id": patient_id, "weight_kg": 10.5, "bcs": 5},
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def _seed_analysis(
    database: Database,
    *,
    user_id: int,
    food_id: int | None = None,
    image_path: str | None = None,
) -> int:
    async with database.session() as session:
        analysis = await create_food_analysis(session, user_id)
        analysis.status = "done"
        analysis.food_id = food_id
        analysis.image_path = image_path
        await session.commit()
        return analysis.id


async def _get_analysis(database: Database, analysis_id: int) -> FoodAnalysis | None:
    async with database.session() as session:
        return await session.get(FoodAnalysis, analysis_id)


async def _get_feeding_log(database: Database, log_id: int) -> FeedingLog | None:
    async with database.session() as session:
        return await session.get(FeedingLog, log_id)


async def _get_weight_log(database: Database, weight_id: int) -> WeightLog | None:
    async with database.session() as session:
        return await session.get(WeightLog, weight_id)


# --- Аутентификация ---------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/v1/nutrition/analyses/1",
        "/v1/nutrition/logs/1",
        "/v1/nutrition/weights/1",
    ],
)
async def test_delete_routes_require_authentication(
    client: AsyncClient,
    path: str,
) -> None:
    response = await client.delete(path)
    assert response.status_code == 401, response.text


# --- Фото-анализ ------------------------------------------------------------


async def test_delete_analysis_removes_record_and_file_keeps_food(
    client: AsyncClient,
    database: Database,
    delete_settings: AppSettings,
) -> None:
    owner = await _login(client)
    owner_id = await _user_id(database, OWNER_EMAIL)
    food_id = await _create_food(client, owner)

    relative_path = f"{owner_id}/label.jpg"
    image_file = delete_settings.nutrition_upload_dir / relative_path
    image_file.parent.mkdir(parents=True, exist_ok=True)
    image_file.write_bytes(b"jpeg-bytes")
    analysis_id = await _seed_analysis(
        database,
        user_id=owner_id,
        food_id=food_id,
        image_path=relative_path,
    )

    response = await client.delete(
        f"/v1/nutrition/analyses/{analysis_id}",
        headers=owner,
    )

    assert response.status_code == 204, response.text
    assert response.content == b""
    assert await _get_analysis(database, analysis_id) is None
    assert not image_file.exists()

    food_response = await client.get(f"/v1/nutrition/foods/{food_id}", headers=owner)
    assert food_response.status_code == 200, food_response.text
    assert food_response.json()["id"] == food_id


async def test_delete_analysis_missing_file_still_returns_204(
    client: AsyncClient,
    database: Database,
    delete_settings: AppSettings,
) -> None:
    owner = await _login(client)
    owner_id = await _user_id(database, OWNER_EMAIL)
    analysis_id = await _seed_analysis(
        database,
        user_id=owner_id,
        image_path=f"{owner_id}/missing.jpg",
    )

    response = await client.delete(
        f"/v1/nutrition/analyses/{analysis_id}",
        headers=owner,
    )

    assert response.status_code == 204, response.text
    assert await _get_analysis(database, analysis_id) is None


async def test_delete_analysis_without_image_path(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    owner_id = await _user_id(database, OWNER_EMAIL)
    analysis_id = await _seed_analysis(database, user_id=owner_id, image_path=None)

    response = await client.delete(
        f"/v1/nutrition/analyses/{analysis_id}",
        headers=owner,
    )

    assert response.status_code == 204, response.text
    assert await _get_analysis(database, analysis_id) is None


async def test_delete_analysis_foreign_user_returns_404_and_keeps_data(
    client: AsyncClient,
    database: Database,
    delete_settings: AppSettings,
) -> None:
    owner_id = await _user_id(database, OWNER_EMAIL)
    relative_path = f"{owner_id}/label.jpg"
    image_file = delete_settings.nutrition_upload_dir / relative_path
    image_file.parent.mkdir(parents=True, exist_ok=True)
    image_file.write_bytes(b"jpeg-bytes")
    analysis_id = await _seed_analysis(
        database,
        user_id=owner_id,
        image_path=relative_path,
    )
    other = await _login(client, OTHER_EMAIL, OTHER_PASSWORD)

    response = await client.delete(
        f"/v1/nutrition/analyses/{analysis_id}",
        headers=other,
    )

    assert response.status_code == 404, response.text
    assert await _get_analysis(database, analysis_id) is not None
    assert image_file.exists()


async def test_delete_analysis_not_found_returns_404(
    client: AsyncClient,
    delete_settings: AppSettings,
) -> None:
    owner = await _login(client)

    response = await client.delete(
        "/v1/nutrition/analyses/999999",
        headers=owner,
    )

    assert response.status_code == 404, response.text


# --- Дневник кормления ------------------------------------------------------


async def test_delete_feeding_log_removes_record(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    food_id = await _create_food(client, owner)
    log_id = await _create_log(client, owner, patient_id, food_id)

    response = await client.delete(
        f"/v1/nutrition/logs/{log_id}",
        headers=owner,
    )

    assert response.status_code == 204, response.text
    assert response.content == b""
    assert await _get_feeding_log(database, log_id) is None

    listing = await client.get(
        "/v1/nutrition/logs",
        headers=owner,
        params={"patient_id": patient_id},
    )
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == 0


async def test_delete_feeding_log_foreign_user_returns_404_and_keeps_data(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    food_id = await _create_food(client, owner)
    log_id = await _create_log(client, owner, patient_id, food_id)
    other = await _login(client, OTHER_EMAIL, OTHER_PASSWORD)

    response = await client.delete(
        f"/v1/nutrition/logs/{log_id}",
        headers=other,
    )

    assert response.status_code == 404, response.text
    assert await _get_feeding_log(database, log_id) is not None


async def test_delete_feeding_log_not_found_returns_404(client: AsyncClient) -> None:
    owner = await _login(client)

    response = await client.delete(
        "/v1/nutrition/logs/999999",
        headers=owner,
    )

    assert response.status_code == 404, response.text


# --- Вес и BCS --------------------------------------------------------------


async def test_delete_weight_log_removes_record(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    weight_id = await _create_weight(client, owner, patient_id)

    response = await client.delete(
        f"/v1/nutrition/weights/{weight_id}",
        headers=owner,
    )

    assert response.status_code == 204, response.text
    assert response.content == b""
    assert await _get_weight_log(database, weight_id) is None

    listing = await client.get(
        "/v1/nutrition/weights",
        headers=owner,
        params={"patient_id": patient_id},
    )
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == 0


async def test_delete_weight_log_foreign_user_returns_404_and_keeps_data(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)
    weight_id = await _create_weight(client, owner, patient_id)
    other = await _login(client, OTHER_EMAIL, OTHER_PASSWORD)

    response = await client.delete(
        f"/v1/nutrition/weights/{weight_id}",
        headers=other,
    )

    assert response.status_code == 404, response.text
    assert await _get_weight_log(database, weight_id) is not None


async def test_delete_weight_log_not_found_returns_404(client: AsyncClient) -> None:
    owner = await _login(client)

    response = await client.delete(
        "/v1/nutrition/weights/999999",
        headers=owner,
    )

    assert response.status_code == 404, response.text


# --- OpenAPI ----------------------------------------------------------------


async def test_openapi_contains_delete_routes(client: AsyncClient) -> None:
    response = await client.get("/openapi.json")
    assert response.status_code == 200, response.text
    paths = response.json()["paths"]
    assert "delete" in paths["/v1/nutrition/analyses/{analysis_id}"]
    assert "delete" in paths["/v1/nutrition/logs/{log_id}"]
    assert "delete" in paths["/v1/nutrition/weights/{weight_id}"]
