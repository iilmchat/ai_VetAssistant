"""Интеграционные тесты API клинического ревью (T-213).

SQLite in-memory, JWT и ASGI-транспорт без сети. Проверяют gate активации
``vet_review_required``-планов, очередь ревьюера, решения approve /
changes_requested / rejected, повторную отправку, self-review и изоляцию
пользователей.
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

OWNER_EMAIL = "review-owner@example.com"
OWNER_PASSWORD = "secret-pass-1"
OTHER_EMAIL = "review-other@example.com"
OTHER_PASSWORD = "secret-pass-2"
REVIEWER_EMAIL = "review-vet@example.com"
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


async def _prepare_pet(
    client: AsyncClient,
    headers: dict[str, str],
    **profile_overrides: object,
) -> tuple[int, int]:
    patient_id = await _create_patient(client, headers)
    await _set_profile(client, headers, patient_id, **profile_overrides)
    food_id = await _create_food(client, headers)
    return patient_id, food_id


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


async def _submit_review(
    client: AsyncClient,
    headers: dict[str, str],
    plan_id: int,
    *,
    expected: int = 201,
) -> dict[str, Any]:
    response = await client.post(
        f"/v1/nutrition/plans/{plan_id}/review",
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


# --- Основные сценарии ------------------------------------------------------


async def test_plain_plan_activates_without_review(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id, food_id = await _prepare_pet(client, owner)
    plan = await _create_plan(client, owner, patient_id, food_id)
    assert plan["vet_review_required"] is False

    response = await client.post(
        f"/v1/nutrition/plans/{plan['id']}/activate",
        headers=owner,
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "active"

    submit = await client.post(
        f"/v1/nutrition/plans/{plan['id']}/review",
        headers=owner,
    )
    assert submit.status_code == 422, submit.text
    assert submit.json()["detail"] == "review_not_required"


async def test_ckd_plan_review_gate_and_approval(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id, food_id = await _prepare_pet(client, owner)

    previous = await _create_plan(client, owner, patient_id, food_id)
    activated_previous = await client.post(
        f"/v1/nutrition/plans/{previous['id']}/activate",
        headers=owner,
    )
    assert activated_previous.status_code == 200, activated_previous.text

    await _set_profile(client, owner, patient_id, bcs=6, medical_conditions=["ckd"])
    plan = await _create_plan(client, owner, patient_id, food_id)
    assert plan["vet_review_required"] is True
    plan_id = int(plan["id"])

    blocked = await client.post(
        f"/v1/nutrition/plans/{plan_id}/activate",
        headers=owner,
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"] == "review_required"

    review = await _submit_review(client, owner, plan_id)
    assert review["status"] == "pending"
    assert review["plan_id"] == plan_id
    assert review["patient_id"] == patient_id
    assert review["reviewer_id"] is None

    owner_queue = await client.get("/v1/nutrition/reviews/queue", headers=owner)
    assert owner_queue.status_code == 403, owner_queue.text

    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)
    queue = await client.get("/v1/nutrition/reviews/queue", headers=reviewer)
    assert queue.status_code == 200, queue.text
    queue_body = queue.json()
    assert queue_body["total"] == 1
    assert queue_body["items"][0]["id"] == review["id"]

    decided = await _decide(
        client,
        reviewer,
        int(review["id"]),
        "approved",
        "рацион корректен",
    )
    assert decided["status"] == "approved"
    assert decided["reviewer_id"] is not None

    activated = await client.post(
        f"/v1/nutrition/plans/{plan_id}/activate",
        headers=owner,
    )
    assert activated.status_code == 200, activated.text
    assert activated.json()["status"] == "active"

    archived = await client.get(
        f"/v1/nutrition/plans/{previous['id']}",
        headers=owner,
    )
    assert archived.status_code == 200
    assert archived.json()["status"] == "archived"

    history = await client.get(
        f"/v1/nutrition/plans/{plan_id}/reviews",
        headers=owner,
    )
    assert history.status_code == 200, history.text
    assert history.json()["total"] == 1
    assert history.json()["items"][0]["status"] == "approved"

    queue_after = await client.get("/v1/nutrition/reviews/queue", headers=reviewer)
    assert queue_after.json()["total"] == 0


async def test_changes_requested_then_resubmit_creates_new_review(
    client: AsyncClient,
) -> None:
    owner = await _login(client)
    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)
    patient_id, food_id = await _prepare_pet(
        client,
        owner,
        medical_conditions=["ckd"],
    )
    plan = await _create_plan(client, owner, patient_id, food_id)
    plan_id = int(plan["id"])

    first = await _submit_review(client, owner, plan_id)
    decided = await _decide(
        client,
        reviewer,
        int(first["id"]),
        "changes_requested",
        "уточните калорийность",
    )
    assert decided["status"] == "changes_requested"

    blocked = await client.post(
        f"/v1/nutrition/plans/{plan_id}/activate",
        headers=owner,
    )
    assert blocked.status_code == 409, blocked.text

    second = await _submit_review(client, owner, plan_id)
    assert second["id"] != first["id"]
    assert second["status"] == "pending"

    history = await client.get(
        f"/v1/nutrition/plans/{plan_id}/reviews",
        headers=owner,
    )
    assert history.json()["total"] == 2

    rejected = await _decide(
        client,
        reviewer,
        int(second["id"]),
        "rejected",
        "рацион не подходит",
    )
    assert rejected["status"] == "rejected"
    blocked_again = await client.post(
        f"/v1/nutrition/plans/{plan_id}/activate",
        headers=owner,
    )
    assert blocked_again.status_code == 409, blocked_again.text


async def test_repeated_submission_is_idempotent(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id, food_id = await _prepare_pet(
        client,
        owner,
        medical_conditions=["ckd"],
    )
    plan = await _create_plan(client, owner, patient_id, food_id)
    plan_id = int(plan["id"])

    first = await _submit_review(client, owner, plan_id)
    second = await _submit_review(client, owner, plan_id, expected=200)

    assert first["id"] == second["id"]
    history = await client.get(
        f"/v1/nutrition/plans/{plan_id}/reviews",
        headers=owner,
    )
    assert history.json()["total"] == 1


async def test_review_decision_requires_comment_for_changes(
    client: AsyncClient,
) -> None:
    owner = await _login(client)
    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)
    patient_id, food_id = await _prepare_pet(
        client,
        owner,
        medical_conditions=["ckd"],
    )
    plan = await _create_plan(client, owner, patient_id, food_id)
    review = await _submit_review(client, owner, int(plan["id"]))

    response = await client.post(
        f"/v1/nutrition/reviews/{review['id']}/decide",
        headers=reviewer,
        json={"decision": "changes_requested", "comment": None},
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "comment_required"


async def test_closed_review_cannot_be_decided_again(client: AsyncClient) -> None:
    owner = await _login(client)
    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)
    patient_id, food_id = await _prepare_pet(
        client,
        owner,
        medical_conditions=["ckd"],
    )
    plan = await _create_plan(client, owner, patient_id, food_id)
    review = await _submit_review(client, owner, int(plan["id"]))
    await _decide(client, reviewer, int(review["id"]), "approved")

    response = await client.post(
        f"/v1/nutrition/reviews/{review['id']}/decide",
        headers=reviewer,
        json={"decision": "rejected", "comment": "передумал"},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "invalid_review_state"


# --- Права и изоляция -------------------------------------------------------


async def test_non_reviewer_cannot_decide(client: AsyncClient) -> None:
    owner = await _login(client)
    patient_id, food_id = await _prepare_pet(
        client,
        owner,
        medical_conditions=["ckd"],
    )
    plan = await _create_plan(client, owner, patient_id, food_id)
    review = await _submit_review(client, owner, int(plan["id"]))

    response = await client.post(
        f"/v1/nutrition/reviews/{review['id']}/decide",
        headers=owner,
        json={"decision": "approved"},
    )
    assert response.status_code == 403, response.text


async def test_self_review_is_forbidden(client: AsyncClient) -> None:
    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)
    patient_id, food_id = await _prepare_pet(
        client,
        reviewer,
        medical_conditions=["ckd"],
    )
    plan = await _create_plan(client, reviewer, patient_id, food_id)
    review = await _submit_review(client, reviewer, int(plan["id"]))

    response = await client.post(
        f"/v1/nutrition/reviews/{review['id']}/decide",
        headers=reviewer,
        json={"decision": "approved"},
    )
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "self_review_forbidden"


async def test_foreign_plan_and_review_return_404(client: AsyncClient) -> None:
    owner = await _login(client)
    other = await _login(client, OTHER_EMAIL, OTHER_PASSWORD)
    reviewer = await _login(client, REVIEWER_EMAIL, REVIEWER_PASSWORD)
    patient_id, food_id = await _prepare_pet(
        client,
        owner,
        medical_conditions=["ckd"],
    )
    plan = await _create_plan(client, owner, patient_id, food_id)
    plan_id = int(plan["id"])

    foreign_submit = await client.post(
        f"/v1/nutrition/plans/{plan_id}/review",
        headers=other,
    )
    assert foreign_submit.status_code == 404, foreign_submit.text

    foreign_history = await client.get(
        f"/v1/nutrition/plans/{plan_id}/reviews",
        headers=other,
    )
    assert foreign_history.status_code == 404, foreign_history.text

    missing_decide = await client.post(
        "/v1/nutrition/reviews/999999/decide",
        headers=reviewer,
        json={"decision": "approved"},
    )
    assert missing_decide.status_code == 404, missing_decide.text


async def test_review_isolation_between_owners(client: AsyncClient) -> None:
    owner = await _login(client)
    other = await _login(client, OTHER_EMAIL, OTHER_PASSWORD)
    patient_id, food_id = await _prepare_pet(
        client,
        owner,
        medical_conditions=["ckd"],
    )
    plan = await _create_plan(client, owner, patient_id, food_id)
    await _submit_review(client, owner, int(plan["id"]))

    other_patient, other_food = await _prepare_pet(client, other)
    other_plan = await _create_plan(client, other, other_patient, other_food)
    other_history = await client.get(
        f"/v1/nutrition/plans/{other_plan['id']}/reviews",
        headers=other,
    )
    assert other_history.status_code == 200
    assert other_history.json()["total"] == 0

    owner_history = await client.get(
        f"/v1/nutrition/plans/{plan['id']}/reviews",
        headers=owner,
    )
    assert owner_history.status_code == 200
    assert owner_history.json()["total"] == 1


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/v1/nutrition/plans/1/review"),
        ("GET", "/v1/nutrition/plans/1/reviews"),
        ("GET", "/v1/nutrition/reviews/queue"),
        ("POST", "/v1/nutrition/reviews/1/decide"),
    ],
)
async def test_review_routes_require_authentication(
    client: AsyncClient,
    method: str,
    path: str,
) -> None:
    response = await client.request(method, path, json={})
    assert response.status_code == 401, (method, path, response.text)
