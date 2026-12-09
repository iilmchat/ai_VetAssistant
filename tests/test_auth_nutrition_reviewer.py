"""Флаг ``is_nutrition_reviewer`` в auth-контрактах (T-213b).

``UserRead`` должен отдавать флаг роли клинического ревьюера и в ответе
``/v1/auth/login``, и в ``/v1/auth/me``. По умолчанию флаг выключен, чтобы
обычный пользователь не получал доступ к админ-вкладке «Нутрициология».
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event

from app.auth import UserRead, hash_password
from app.database import Database, create_user, get_database, get_user_by_email
from app.main import app

OWNER_EMAIL = "auth-owner@example.com"
OWNER_PASSWORD = "secret-pass-1"
REVIEWER_EMAIL = "auth-reviewer@example.com"
REVIEWER_PASSWORD = "secret-pass-2"


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    """SQLite in-memory с обычным пользователем и ревьюером."""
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


async def _login(
    client: AsyncClient,
    email: str = OWNER_EMAIL,
    password: str = OWNER_PASSWORD,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Войти и вернуть тело ответа и auth-заголовки."""
    response = await client.post(
        "/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    return body, {"Authorization": f"Bearer {body['access_token']}"}


def test_user_read_has_reviewer_flag_with_default() -> None:
    """``UserRead`` содержит флаг; по умолчанию он выключен."""
    field = UserRead.model_fields["is_nutrition_reviewer"]
    assert field.default is False
    assert field.annotation is bool


async def test_login_and_me_return_reviewer_flag(client: AsyncClient) -> None:
    """Login и ``/auth/me`` отдают флаг ревьюера из ORM."""
    login_body, headers = await _login(
        client,
        REVIEWER_EMAIL,
        REVIEWER_PASSWORD,
    )
    assert login_body["user"]["is_nutrition_reviewer"] is True

    me = await client.get("/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["is_nutrition_reviewer"] is True


async def test_login_and_me_default_flag_false(client: AsyncClient) -> None:
    """Обычный пользователь получает ``is_nutrition_reviewer = False``."""
    login_body, headers = await _login(client)
    assert login_body["user"]["is_nutrition_reviewer"] is False

    me = await client.get("/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["is_nutrition_reviewer"] is False


async def test_user_read_validates_from_orm(database: Database) -> None:
    """ORM-объект ``User`` конвертируется в ``UserRead`` с флагом."""
    async with database.session() as session:
        user = await get_user_by_email(session, REVIEWER_EMAIL)
        assert user is not None
        read = UserRead.model_validate(user)
        assert read.is_nutrition_reviewer is True
