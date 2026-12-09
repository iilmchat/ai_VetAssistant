"""Интеграционные тесты CRUD API питания (T-196).

Проверяют на SQLite in-memory, без PostgreSQL и сети:
- JWT на всех роутах;
- профиль: PUT (201/200), GET, PATCH, изоляция пользователей;
- валидацию BCS, веса и кодов состояний;
- детерминированный preview энергии и предупреждения при BCS 8;
- корма: CRUD, курируемые только для чтения, поиск и пагинацию;
- изоляцию кормов между пользователями;
- ``409`` при удалении корма, использованного в плане.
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
from app.nutrition.models import FeedingPlan, FeedingPlanItem, Food

OWNER_EMAIL = "nutrition-owner@example.com"
OWNER_PASSWORD = "secret-pass-1"
OTHER_EMAIL = "nutrition-other@example.com"
OTHER_PASSWORD = "secret-pass-2"


# --- Фикстуры ---------------------------------------------------------------


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    """SQLite in-memory с включёнными внешними ключами и двумя пользователями."""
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
) -> int:
    response = await client.post(
        "/v1/patients",
        headers=headers,
        json={"name": name, "species": species},
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


def _profile_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "neutered": True,
        "activity_level": "moderate",
        "bcs": 5,
        "mcs": None,
        "target_weight_kg": None,
        "current_food_id": None,
        "diet_type": "commercial",
        "food_allergies": None,
        "medical_conditions": [],
        "notes": None,
    }
    payload.update(overrides)
    return payload


def _food_payload(**overrides: object) -> dict[str, object]:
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
        "kcal_me_per_kg": 3600,
        "ingredients": "курица, рис",
        "aafco_statement": "Complete and balanced for adult dogs",
        "source": "manual",
        "confidence": 0.9,
    }
    payload.update(overrides)
    return payload


async def _seed_curated_food(database: Database) -> int:
    async with database.session() as session:
        food = Food(
            user_id=None,
            brand="Curated Brand",
            product_name="Adult Beef",
            species="dog",
            life_stage="adult",
            form="dry",
            source="curated",
            kcal_me_per_kg=Decimal("3500"),
        )
        session.add(food)
        await session.commit()
        await session.refresh(food)
        return food.id


# --- Авторизация ------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("GET", "/v1/nutrition/profiles/1", None),
        ("PUT", "/v1/nutrition/profiles/1", {"activity_level": "moderate"}),
        ("PATCH", "/v1/nutrition/profiles/1", {"bcs": 5}),
        ("POST", "/v1/nutrition/energy/preview", {"species": "dog", "weight_kg": 10}),
        ("GET", "/v1/nutrition/foods", None),
        ("POST", "/v1/nutrition/foods", {"brand": "A"}),
        ("GET", "/v1/nutrition/foods/1", None),
        ("PATCH", "/v1/nutrition/foods/1", {"brand": "B"}),
        ("DELETE", "/v1/nutrition/foods/1", None),
    ],
)
async def test_nutrition_routes_require_authentication(
    client: AsyncClient,
    method: str,
    path: str,
    payload: dict[str, object] | None,
) -> None:
    response = await client.request(method, path, json=payload)
    assert response.status_code == 401, (method, path, response.text)


# --- Профиль питания --------------------------------------------------------


async def test_profile_put_get_patch_and_isolation(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)

    created = await client.put(
        f"/v1/nutrition/profiles/{patient_id}",
        headers=owner,
        json=_profile_payload(),
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["patient_id"] == patient_id
    assert body["neutered"] is True
    assert body["activity_level"] == "moderate"
    assert body["bcs"] == 5
    assert body["medical_conditions"] == []
    assert "user_id" not in body

    replaced = await client.put(
        f"/v1/nutrition/profiles/{patient_id}",
        headers=owner,
        json=_profile_payload(bcs=6, notes="  контроль веса  "),
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["bcs"] == 6
    assert replaced.json()["notes"] == "контроль веса"

    fetched = await client.get(
        f"/v1/nutrition/profiles/{patient_id}",
        headers=owner,
    )
    assert fetched.status_code == 200
    assert fetched.json()["bcs"] == 6

    patched = await client.patch(
        f"/v1/nutrition/profiles/{patient_id}",
        headers=owner,
        json={"bcs": 7, "notes": None},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["bcs"] == 7
    assert patched.json()["notes"] is None

    empty_patch = await client.patch(
        f"/v1/nutrition/profiles/{patient_id}",
        headers=owner,
        json={},
    )
    assert empty_patch.status_code == 200

    other = await _login(client, OTHER_EMAIL, OTHER_PASSWORD)
    other_patient_id = await _create_patient(client, other, name="Рекс")

    # Чужой профиль не виден и не меняется.
    assert (
        await client.get(f"/v1/nutrition/profiles/{patient_id}", headers=other)
    ).status_code == 404
    assert (
        await client.put(
            f"/v1/nutrition/profiles/{patient_id}",
            headers=other,
            json=_profile_payload(),
        )
    ).status_code == 404
    assert (
        await client.patch(
            f"/v1/nutrition/profiles/{patient_id}",
            headers=other,
            json={"bcs": 4},
        )
    ).status_code == 404

    # Свой профиль второго пользователя создаётся отдельно.
    other_profile = await client.put(
        f"/v1/nutrition/profiles/{other_patient_id}",
        headers=other,
        json=_profile_payload(bcs=4),
    )
    assert other_profile.status_code == 201

    assert (await client.get("/v1/nutrition/profiles/999", headers=owner)).status_code == 404
    assert (
        await client.put(
            "/v1/nutrition/profiles/999",
            headers=owner,
            json=_profile_payload(),
        )
    ).status_code == 404


async def test_profile_validation(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)

    assert (
        await client.put(
            f"/v1/nutrition/profiles/{patient_id}",
            headers=owner,
            json=_profile_payload(bcs=10),
        )
    ).status_code == 422
    assert (
        await client.put(
            f"/v1/nutrition/profiles/{patient_id}",
            headers=owner,
            json=_profile_payload(target_weight_kg=0),
        )
    ).status_code == 422
    assert (
        await client.put(
            f"/v1/nutrition/profiles/{patient_id}",
            headers=owner,
            json=_profile_payload(mcs=4),
        )
    ).status_code == 422
    assert (
        await client.put(
            f"/v1/nutrition/profiles/{patient_id}",
            headers=owner,
            json=_profile_payload(unknown_field=True),
        )
    ).status_code == 422

    created = await client.put(
        f"/v1/nutrition/profiles/{patient_id}",
        headers=owner,
        json=_profile_payload(medical_conditions=["ckd", "diabetes"]),
    )
    assert created.status_code == 201
    assert created.json()["medical_conditions"] == ["ckd", "diabetes"]

    assert (
        await client.patch(
            f"/v1/nutrition/profiles/{patient_id}",
            headers=owner,
            json={"diet_type": None},
        )
    ).status_code == 422
    assert (
        await client.patch(
            f"/v1/nutrition/profiles/{patient_id}",
            headers=owner,
            json={"medical_conditions": ["unknown_condition"]},
        )
    ).status_code == 422


async def test_unknown_condition_code_is_rejected(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)

    response = await client.put(
        f"/v1/nutrition/profiles/{patient_id}",
        headers=owner,
        json=_profile_payload(medical_conditions=["ckd", "not_a_condition"]),
    )
    assert response.status_code == 422, response.text


# --- Энергия ----------------------------------------------------------------


async def test_energy_preview_dog_and_bcs_warnings(client: AsyncClient) -> None:
    owner = await _login(client)

    response = await client.post(
        "/v1/nutrition/energy/preview",
        headers=owner,
        json={
            "species": "dog",
            "weight_kg": 10.0,
            "neutered": True,
            "activity_level": "moderate",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rer_kcal"] == pytest.approx(393.6, abs=0.1)
    assert body["mer_kcal"] >= body["rer_kcal"]
    assert body["kcal_min"] <= body["mer_kcal"] <= body["kcal_max"]
    assert body["water_ml_min"] == pytest.approx(500.0, abs=0.1)
    assert body["water_ml_max"] == pytest.approx(600.0, abs=0.1)
    assert body["warnings"] == []

    obese = await client.post(
        "/v1/nutrition/energy/preview",
        headers=owner,
        json={
            "species": "dog",
            "weight_kg": 10.0,
            "neutered": True,
            "bcs": 8,
        },
    )
    assert obese.status_code == 200
    warnings = obese.json()["warnings"]
    assert "high_risk_condition" in warnings
    assert "vet_review_required" in warnings


async def test_energy_preview_validates_patient_and_conditions(
    client: AsyncClient,
) -> None:
    owner = await _login(client)
    other = await _login(client, OTHER_EMAIL, OTHER_PASSWORD)
    other_patient_id = await _create_patient(client, other, name="Чужой")

    foreign = await client.post(
        "/v1/nutrition/energy/preview",
        headers=owner,
        json={
            "patient_id": other_patient_id,
            "species": "dog",
            "weight_kg": 10.0,
        },
    )
    assert foreign.status_code == 404

    unknown_condition = await client.post(
        "/v1/nutrition/energy/preview",
        headers=owner,
        json={
            "species": "dog",
            "weight_kg": 10.0,
            "conditions": ["not_a_condition"],
        },
    )
    assert unknown_condition.status_code == 422

    bad_weight = await client.post(
        "/v1/nutrition/energy/preview",
        headers=owner,
        json={"species": "dog", "weight_kg": 0},
    )
    assert bad_weight.status_code == 422


# --- Корма ------------------------------------------------------------------


async def test_foods_crud_search_pagination_and_isolation(
    client: AsyncClient,
    database: Database,
) -> None:
    curated_id = await _seed_curated_food(database)
    owner = await _login(client)

    created = await client.post(
        "/v1/nutrition/foods",
        headers=owner,
        json=_food_payload(brand="  Acme  ", product_name="  Chicken Adult  "),
    )
    assert created.status_code == 201, created.text
    food = created.json()
    food_id = int(food["id"])
    assert food["brand"] == "Acme"
    assert food["product_name"] == "Chicken Adult"
    assert food["source"] == "manual"
    assert food["source_id"] is None
    assert food["license"] is None
    assert food["guaranteed_analysis"]["protein"] == 28.0

    # Свой + курируемый, стабильная сортировка по бренду.
    listing = await client.get("/v1/nutrition/foods", headers=owner)
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 2
    assert [item["id"] for item in body["items"]] == [food_id, curated_id]
    assert body["limit"] == 20
    assert body["offset"] == 0

    searched = await client.get(
        "/v1/nutrition/foods",
        headers=owner,
        params={"query": "chick"},
    )
    assert searched.json()["total"] == 1
    assert searched.json()["items"][0]["id"] == food_id

    filtered = await client.get(
        "/v1/nutrition/foods",
        headers=owner,
        params={"species": "dog", "life_stage": "adult"},
    )
    assert filtered.json()["total"] == 2

    page = await client.get(
        "/v1/nutrition/foods",
        headers=owner,
        params={"limit": 1, "offset": 1},
    )
    assert page.json()["total"] == 2
    assert len(page.json()["items"]) == 1
    assert page.json()["items"][0]["id"] == curated_id

    fetched = await client.get(f"/v1/nutrition/foods/{food_id}", headers=owner)
    assert fetched.status_code == 200

    patched = await client.patch(
        f"/v1/nutrition/foods/{food_id}",
        headers=owner,
        json={"product_name": "Chicken Adult 2", "kcal_me_per_kg": 3700},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["product_name"] == "Chicken Adult 2"
    assert patched.json()["kcal_me_per_kg"] == 3700

    # Курируемый корм виден, но только для чтения.
    assert (
        await client.patch(
            f"/v1/nutrition/foods/{curated_id}",
            headers=owner,
            json={"product_name": "Изменённый"},
        )
    ).status_code == 403

    other = await _login(client, OTHER_EMAIL, OTHER_PASSWORD)
    other_list = await client.get("/v1/nutrition/foods", headers=other)
    assert other_list.status_code == 200
    assert other_list.json()["total"] == 1
    assert [item["id"] for item in other_list.json()["items"]] == [curated_id]

    # Чужой пользовательский корм неотличим от несуществующего.
    assert (await client.get(f"/v1/nutrition/foods/{food_id}", headers=other)).status_code == 404
    assert (
        await client.patch(
            f"/v1/nutrition/foods/{food_id}",
            headers=other,
            json={"product_name": "Чужой"},
        )
    ).status_code == 404
    assert (await client.delete(f"/v1/nutrition/foods/{food_id}", headers=other)).status_code == 404

    deleted = await client.delete(f"/v1/nutrition/foods/{food_id}", headers=owner)
    assert deleted.status_code == 204
    assert (await client.get(f"/v1/nutrition/foods/{food_id}", headers=owner)).status_code == 404
    assert (await client.delete(f"/v1/nutrition/foods/{food_id}", headers=owner)).status_code == 404


async def test_food_validation(client: AsyncClient) -> None:
    owner = await _login(client)

    assert (
        await client.post(
            "/v1/nutrition/foods",
            headers=owner,
            json=_food_payload(source="catalog"),
        )
    ).status_code == 422
    assert (
        await client.post(
            "/v1/nutrition/foods",
            headers=owner,
            json=_food_payload(guaranteed_analysis={"sugar": 1.0}),
        )
    ).status_code == 422
    assert (
        await client.post(
            "/v1/nutrition/foods",
            headers=owner,
            json=_food_payload(brand="   "),
        )
    ).status_code == 422
    assert (
        await client.post(
            "/v1/nutrition/foods",
            headers=owner,
            json=_food_payload(confidence=1.5),
        )
    ).status_code == 422

    created = await client.post(
        "/v1/nutrition/foods",
        headers=owner,
        json=_food_payload(),
    )
    assert created.status_code == 201
    food_id = int(created.json()["id"])

    assert (
        await client.patch(
            f"/v1/nutrition/foods/{food_id}",
            headers=owner,
            json={"brand": None},
        )
    ).status_code == 422
    assert (
        await client.patch(
            f"/v1/nutrition/foods/{food_id}",
            headers=owner,
            json={"guaranteed_analysis": None},
        )
    ).status_code == 422
    assert (
        await client.patch(
            f"/v1/nutrition/foods/{food_id}",
            headers=owner,
            json={"source": "catalog"},
        )
    ).status_code == 422


async def test_delete_food_used_in_plan_returns_409(
    client: AsyncClient,
    database: Database,
) -> None:
    owner = await _login(client)
    patient_id = await _create_patient(client, owner)

    created = await client.post(
        "/v1/nutrition/foods",
        headers=owner,
        json=_food_payload(),
    )
    assert created.status_code == 201
    food_id = int(created.json()["id"])

    async with database.session() as session:
        user = (await session.execute(select(User).where(User.email == OWNER_EMAIL))).scalar_one()
        plan = FeedingPlan(
            user_id=user.id,
            patient_id=patient_id,
            version=1,
            status="draft",
            rer_kcal=Decimal("393.6"),
            mer_kcal=Decimal("590.4"),
            mer_factor=Decimal("1.50"),
            kcal_target_min=Decimal("551.0"),
            kcal_target_max=Decimal("629.8"),
            water_ml_min=Decimal("500.0"),
            water_ml_max=Decimal("600.0"),
        )
        session.add(plan)
        await session.flush()
        session.add(
            FeedingPlanItem(
                plan_id=plan.id,
                food_id=food_id,
                role="main",
                grams_per_day=Decimal("100.0"),
                kcal_per_day=Decimal("360.0"),
                meals_per_day=2,
                schedule=["08:00", "20:00"],
            )
        )
        await session.commit()

    response = await client.delete(f"/v1/nutrition/foods/{food_id}", headers=owner)
    assert response.status_code == 409, response.text
    assert "план" in response.json()["detail"]

    # Корм остался доступен.
    assert (await client.get(f"/v1/nutrition/foods/{food_id}", headers=owner)).status_code == 200
