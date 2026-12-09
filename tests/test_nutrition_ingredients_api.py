"""Интеграционные тесты read-only API ингредиентов (T-202).

SQLite in-memory и ASGI-транспорт без сети. Проверяются поиск по русскому и
английскому названию, список без запроса, сортировка, пагинация и валидация
``limit``/``offset``. Ингредиенты — курируемый справочник, поэтому изоляции по
пользователю нет: все авторизованные видят одинаковый набор.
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

OWNER_EMAIL = "ingredients-owner@example.com"
OWNER_PASSWORD = "secret-pass-1"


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


async def _seed_ingredient(
    database: Database,
    *,
    name_ru: str,
    name_en: str,
    category: str = "meat",
    species: str = "both",
    protein: float = 20.0,
    is_supplement: bool = False,
) -> int:
    async with database.session() as session:
        ingredient = Ingredient(
            name_ru=name_ru,
            name_en=name_en,
            category=category,
            species=species,
            basis="per_100g_raw",
            protein=protein,
            fat=8.0,
            kcal=200,
            is_supplement=is_supplement,
            confidence=0.9,
            source_ref="fdc:1",
        )
        session.add(ingredient)
        await session.commit()
        await session.refresh(ingredient)
        return ingredient.id


async def _seed_three(database: Database) -> None:
    await _seed_ingredient(database, name_ru="Курица", name_en="Chicken", protein=31.0)
    await _seed_ingredient(
        database,
        name_ru="Говядина",
        name_en="Beef",
        protein=26.0,
    )
    await _seed_ingredient(
        database,
        name_ru="Рис",
        name_en="Rice",
        category="grain",
        protein=2.7,
    )


async def test_search_by_russian_name(client: AsyncClient, database: Database) -> None:
    await _seed_three(database)
    headers = await _login(client)

    response = await client.get(
        "/v1/nutrition/ingredients",
        headers=headers,
        params={"query": "Говяд"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["name_ru"] == "Говядина"
    assert body["items"][0]["name_en"] == "Beef"


async def test_search_by_english_name_is_case_insensitive(
    client: AsyncClient,
    database: Database,
) -> None:
    await _seed_three(database)
    headers = await _login(client)

    response = await client.get(
        "/v1/nutrition/ingredients",
        headers=headers,
        params={"query": "CHICK"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["name_ru"] == "Курица"
    assert item["nutrients"]["protein"] == 31.0
    assert set(item["nutrients"]) == {
        "water",
        "protein",
        "fat",
        "fiber",
        "ash",
        "kcal",
        "calcium",
        "phosphorus",
        "taurine",
        "arachidonic_acid",
        "zinc",
        "iron",
        "copper",
        "vitamin_a",
        "vitamin_d",
        "vitamin_e",
        "omega3",
    }


async def test_list_without_query_is_sorted_and_paginated(
    client: AsyncClient,
    database: Database,
) -> None:
    await _seed_three(database)
    headers = await _login(client)

    response = await client.get("/v1/nutrition/ingredients", headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert [item["name_ru"] for item in body["items"]] == [
        "Говядина",
        "Курица",
        "Рис",
    ]

    page = await client.get(
        "/v1/nutrition/ingredients",
        headers=headers,
        params={"limit": 1, "offset": 2},
    )

    assert page.status_code == 200
    page_body = page.json()
    assert page_body["total"] == 3
    assert page_body["limit"] == 1
    assert page_body["offset"] == 2
    assert [item["name_ru"] for item in page_body["items"]] == ["Рис"]


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"query": "x" * 201},
    ],
)
async def test_invalid_query_parameters_return_422(
    client: AsyncClient,
    database: Database,
    params: dict[str, object],
) -> None:
    await _seed_three(database)
    headers = await _login(client)

    response = await client.get(
        "/v1/nutrition/ingredients",
        headers=headers,
        params=params,
    )

    assert response.status_code == 422


async def test_search_without_matches_returns_empty_page(
    client: AsyncClient,
    database: Database,
) -> None:
    await _seed_three(database)
    headers = await _login(client)

    response = await client.get(
        "/v1/nutrition/ingredients",
        headers=headers,
        params={"query": "Индейка"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "items": [],
        "total": 0,
        "limit": 20,
        "offset": 0,
    }
