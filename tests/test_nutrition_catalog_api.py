"""Интеграционные тесты API каталога кормов (T-221).

SQLite in-memory и ASGI-транспорт без сети. Проверяются:
- поиск только по курируемому каталогу (Open Pet Food Facts / catalog);
- пользовательские корма не попадают в выдачу и не находятся по штрихкоду;
- точное совпадение штрихкода, сортировка и пагинация;
- валидация ``limit``;
- обязательный JWT.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, select

from app.auth import hash_password
from app.database import Database, User, create_user, get_database
from app.main import app
from app.nutrition.models import Food

OWNER_EMAIL = "catalog-owner@example.com"
OWNER_PASSWORD = "secret-pass-1"
OTHER_EMAIL = "catalog-other@example.com"
OTHER_PASSWORD = "secret-pass-2"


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


async def _owner_id(database: Database, email: str = OWNER_EMAIL) -> int:
    async with database.session() as session:
        result = await session.execute(
            select(User).where(User.email == email)
        )
        user = result.scalar_one()
        return user.id


async def _seed_food(
    database: Database,
    *,
    user_id: int | None,
    brand: str,
    product_name: str,
    source: str,
    source_id: str | None = None,
    species: str = "dog",
    life_stage: str = "adult",
) -> int:
    """Создать корм (каталожный при ``user_id=None``) и вернуть его id."""
    async with database.session() as session:
        food = Food(
            user_id=user_id,
            brand=brand,
            product_name=product_name,
            species=species,
            life_stage=life_stage,
            form="dry",
            is_complete=True,
            guaranteed_analysis={"protein": 25.0, "fat": 12.0},
            kcal_me_per_kg=Decimal("3600.00"),
            ingredients="Chicken, rice",
            aafco_statement="Complete and balanced",
            source=source,
            source_id=source_id,
            source_url=(
                f"https://world.openpetfoodfacts.org/product/{source_id}"
                if source_id is not None
                else None
            ),
            license="ODbL-1.0" if source == "open_pet_food_facts" else None,
        )
        session.add(food)
        await session.commit()
        await session.refresh(food)
        return food.id


async def test_search_returns_only_catalog_foods(
    client: AsyncClient,
    database: Database,
) -> None:
    """Поиск видит каталог и не видит личный корм пользователя."""
    owner_id = await _owner_id(database)
    await _seed_food(
        database,
        user_id=None,
        brand="Acme",
        product_name="Adult Chicken",
        source="open_pet_food_facts",
        source_id="4600000000001",
    )
    await _seed_food(
        database,
        user_id=owner_id,
        brand="Acme Personal",
        product_name="My Dog Food",
        source="manual",
    )
    headers = await _login(client)

    response = await client.get(
        "/v1/nutrition/catalog/search",
        headers=headers,
        params={"query": "Acme"},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total"] == 1
    assert payload["limit"] == 20
    assert payload["offset"] == 0
    assert len(payload["items"]) == 1
    item = payload["items"][0]
    assert item["brand"] == "Acme"
    assert item["source"] == "open_pet_food_facts"
    assert item["source_id"] == "4600000000001"
    assert item["license"] == "ODbL-1.0"


async def test_search_without_query_excludes_personal_foods(
    client: AsyncClient,
    database: Database,
) -> None:
    """Пустой запрос возвращает только каталог, без личных кормов."""
    owner_id = await _owner_id(database)
    await _seed_food(
        database,
        user_id=None,
        brand="Brand A",
        product_name="Catalog Dry",
        source="catalog",
        source_id="111",
    )
    await _seed_food(
        database,
        user_id=None,
        brand="Brand B",
        product_name="Catalog Wet",
        source="open_pet_food_facts",
        source_id="222",
        species="cat",
        life_stage="kitten",
    )
    await _seed_food(
        database,
        user_id=owner_id,
        brand="Brand C",
        product_name="Private Food",
        source="manual",
    )
    headers = await _login(client)

    response = await client.get("/v1/nutrition/catalog/search", headers=headers)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total"] == 2
    assert {item["source"] for item in payload["items"]} == {
        "catalog",
        "open_pet_food_facts",
    }


async def test_search_matches_barcode_and_applies_filters(
    client: AsyncClient,
    database: Database,
) -> None:
    """Поиск идёт по source_id, а вид/стадия фильтруются с учётом both/all."""
    await _seed_food(
        database,
        user_id=None,
        brand="Acme",
        product_name="Dog Adult",
        source="open_pet_food_facts",
        source_id="4600000000101",
    )
    await _seed_food(
        database,
        user_id=None,
        brand="Whiskas",
        product_name="Cat Kitten",
        source="open_pet_food_facts",
        source_id="4600000000102",
        species="both",
        life_stage="all",
    )
    headers = await _login(client)

    by_code = await client.get(
        "/v1/nutrition/catalog/search",
        headers=headers,
        params={"query": "4600000000102"},
    )
    assert by_code.status_code == 200, by_code.text
    assert [item["product_name"] for item in by_code.json()["items"]] == [
        "Cat Kitten"
    ]

    cats = await client.get(
        "/v1/nutrition/catalog/search",
        headers=headers,
        params={"species": "cat"},
    )
    assert cats.status_code == 200, cats.text
    names = [item["product_name"] for item in cats.json()["items"]]
    assert "Cat Kitten" in names
    assert "Dog Adult" not in names


async def test_barcode_exact_match(
    client: AsyncClient,
    database: Database,
) -> None:
    """Штрихкод находит ровно один каталожный продукт."""
    await _seed_food(
        database,
        user_id=None,
        brand="Acme",
        product_name="Adult Chicken",
        source="open_pet_food_facts",
        source_id="4600000000001",
    )
    headers = await _login(client)

    response = await client.get(
        "/v1/nutrition/catalog/4600000000001",
        headers=headers,
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["brand"] == "Acme"
    assert payload["product_name"] == "Adult Chicken"
    assert payload["source_id"] == "4600000000001"


async def test_barcode_not_found(
    client: AsyncClient,
    database: Database,
) -> None:
    """Неизвестный штрихкод — 404."""
    headers = await _login(client)

    response = await client.get(
        "/v1/nutrition/catalog/missing-code",
        headers=headers,
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Продукт каталога не найден"


async def test_barcode_does_not_expose_user_food(
    client: AsyncClient,
    database: Database,
) -> None:
    """Личный корм с тем же source_id не виден даже как catalog."""
    owner_id = await _owner_id(database)
    await _seed_food(
        database,
        user_id=owner_id,
        brand="Private",
        product_name="My Food",
        source="catalog",
        source_id="7700000000001",
    )
    headers = await _login(client)

    response = await client.get(
        "/v1/nutrition/catalog/7700000000001",
        headers=headers,
    )

    assert response.status_code == 404


async def test_search_excludes_other_users_food(
    client: AsyncClient,
    database: Database,
) -> None:
    """Корм другого пользователя не виден в поиске каталога."""
    other_id = await _owner_id(database, OTHER_EMAIL)
    await _seed_food(
        database,
        user_id=other_id,
        brand="Secret",
        product_name="Other User Food",
        source="manual",
    )
    headers = await _login(client)

    response = await client.get(
        "/v1/nutrition/catalog/search",
        headers=headers,
        params={"query": "Secret"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["total"] == 0


@pytest.mark.parametrize("limit", [0, 101])
async def test_limit_validation(
    client: AsyncClient,
    database: Database,
    limit: int,
) -> None:
    """``limit`` вне 1..100 отклоняется с 422."""
    headers = await _login(client)

    response = await client.get(
        "/v1/nutrition/catalog/search",
        headers=headers,
        params={"limit": limit},
    )

    assert response.status_code == 422


async def test_auth_required(client: AsyncClient, database: Database) -> None:
    """Каталог доступен только авторизованным пользователям."""
    search = await client.get("/v1/nutrition/catalog/search")
    barcode = await client.get("/v1/nutrition/catalog/4600000000001")

    assert search.status_code == 401
    assert barcode.status_code == 401
