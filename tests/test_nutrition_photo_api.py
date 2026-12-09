"""Интеграционные тесты анализа фото этикетки и ингредиентов (T-202).

SQLite in-memory, JWT и ASGI-транспорт без сети. OCR подменяется мок-функцией,
поэтому Tesseract не нужен. Проверяются статусы ``done``/``needs_review``/
``failed``, загрузка JPEG, ошибки формата и размера, rate limit, изоляция
пользователей, идемпотентное подтверждение и read-only поиск ингредиентов.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy import event, select

from app.auth import hash_password
from app.database import Database, User, create_user, get_database
from app.main import app
from app.nutrition import api as nutrition_api
from app.nutrition import jobs
from app.nutrition.models import FoodAnalysis, Ingredient
from app.nutrition.ocr import OcrUnavailableError
from app.nutrition.repository import create_food_analysis
from app.nutrition.vision import OcrResult
from app.settings import AppSettings

OWNER_EMAIL = "photo-owner@example.com"
OWNER_PASSWORD = "secret-pass-1"
OTHER_EMAIL = "photo-other@example.com"
OTHER_PASSWORD = "secret-pass-2"

LABEL_TEXT = (
    "Acme Dog Adult Chicken\n"
    "Гарантированный анализ: белок 30%, жир 18%, клетчатка 4%, "
    "зола 8%, влажность 10%\n"
    "Энергетическая ценность: 3600 ккал/кг\n"
    "Состав: курица, рис\n"
    "Полнорационный корм для взрослых собак\n"
)

LOW_CONFIDENCE_TEXT = "Acme Chicken\nГарантированный анализ: белок 28%, жир 15%\n"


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


@pytest.fixture()
def photo_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppSettings:
    """Настройки с временной папкой загрузок и небольшим лимитом размера."""
    settings = AppSettings(
        _env_file=None,
        nutrition_upload_dir=tmp_path / "uploads" / "nutrition",
        nutrition_max_image_bytes=4096,
    )
    monkeypatch.setattr(nutrition_api, "get_app_settings", lambda: settings)
    return settings


# --- Помощники --------------------------------------------------------------


def _jpeg_bytes(size: tuple[int, int] = (120, 90)) -> bytes:
    """Сгенерировать валидный JPEG в памяти через Pillow."""
    image = Image.new("RGB", size, color=(180, 140, 90))
    buffer = BytesIO()
    image.save(buffer, format="JPEG")
    return buffer.getvalue()


def _patch_ocr(
    monkeypatch: pytest.MonkeyPatch,
    text: str = LABEL_TEXT,
) -> None:
    """Подменить OCR, чтобы тесты не требовали Tesseract."""

    async def fake_extract(_image: bytes) -> OcrResult:
        return OcrResult(text=text, confidence=0.95, provider="mock")

    monkeypatch.setattr(jobs, "extract_label_text", fake_extract)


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


async def _seed_analysis(
    database: Database,
    user_id: int,
    *,
    status: str = "pending",
    error: str | None = None,
) -> int:
    async with database.session() as session:
        analysis = await create_food_analysis(session, user_id)
        analysis.status = status
        analysis.error = error
        await session.commit()
        return analysis.id


async def _get_analysis(database: Database, analysis_id: int) -> FoodAnalysis:
    async with database.session() as session:
        analysis = await session.get(FoodAnalysis, analysis_id)
        assert analysis is not None
        return analysis


async def _run_process(
    database: Database,
    analysis_id: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    text: str = LABEL_TEXT,
) -> None:
    _patch_ocr(monkeypatch, text)
    image_path = tmp_path / f"label-{analysis_id}.jpg"
    image_path.write_bytes(b"fake-image-body")
    await jobs.process_food_analysis(database, analysis_id, image_path)


def _confirm_payload(**overrides: object) -> dict[str, object]:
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
            "moisture": 10.0,
        },
        "kcal_me_per_kg": 3600,
        "ingredients": "курица, рис",
        "aafco_statement": "Complete and balanced for adult dogs",
        "confidence": 0.9,
    }
    payload.update(overrides)
    return payload


async def _seed_ingredient(
    database: Database,
    *,
    name_ru: str,
    name_en: str,
    category: str = "meat",
    protein: float = 20.0,
) -> int:
    async with database.session() as session:
        ingredient = Ingredient(
            name_ru=name_ru,
            name_en=name_en,
            category=category,
            species="both",
            basis="per_100g_raw",
            protein=protein,
            kcal=200,
            confidence=0.9,
            source_ref="fdc:1",
        )
        session.add(ingredient)
        await session.commit()
        await session.refresh(ingredient)
        return ingredient.id


# --- Фоновый анализ ---------------------------------------------------------


async def test_process_sets_done_for_complete_label(
    database: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = await _user_id(database, OWNER_EMAIL)
    analysis_id = await _seed_analysis(database, user_id)

    await _run_process(database, analysis_id, tmp_path, monkeypatch)

    analysis = await _get_analysis(database, analysis_id)
    assert analysis.status == "done"
    assert analysis.error is None
    assert analysis.processed_at is not None
    assert analysis.ocr_text is not None
    assert "белок 30%" in analysis.ocr_text
    assert analysis.confidence is not None
    assert float(analysis.confidence) >= 0.75
    assert analysis.parsed["kcal_me_per_kg"] == 3600
    assert analysis.parsed["guaranteed_analysis"]["protein"] == 30
    assert analysis.parsed["species"] == "dog"
    assert "incomplete_analysis" not in analysis.warnings


async def test_process_sets_needs_review_for_low_confidence(
    database: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = await _user_id(database, OWNER_EMAIL)
    analysis_id = await _seed_analysis(database, user_id)

    await _run_process(database, analysis_id, tmp_path, monkeypatch, LOW_CONFIDENCE_TEXT)

    analysis = await _get_analysis(database, analysis_id)
    assert analysis.status == "needs_review"
    assert analysis.error is None
    assert analysis.processed_at is not None
    assert "low_confidence" in analysis.warnings
    assert analysis.parsed["kcal_me_per_kg"] is None


async def test_process_fails_when_ocr_unavailable(
    database: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = await _user_id(database, OWNER_EMAIL)
    analysis_id = await _seed_analysis(database, user_id)

    async def failing_extract(_image: bytes) -> OcrResult:
        raise OcrUnavailableError("tesseract_not_installed")

    monkeypatch.setattr(jobs, "extract_label_text", failing_extract)
    image_path = tmp_path / "broken.jpg"
    image_path.write_bytes(b"broken")

    await jobs.process_food_analysis(database, analysis_id, image_path)

    analysis = await _get_analysis(database, analysis_id)
    assert analysis.status == "failed"
    assert analysis.error == "ocr_unavailable"
    assert analysis.processed_at is not None
    assert analysis.ocr_text is None


async def test_process_fails_when_image_missing(
    database: Database,
    tmp_path: Path,
) -> None:
    user_id = await _user_id(database, OWNER_EMAIL)
    analysis_id = await _seed_analysis(database, user_id)

    await jobs.process_food_analysis(database, analysis_id, tmp_path / "missing.jpg")

    analysis = await _get_analysis(database, analysis_id)
    assert analysis.status == "failed"
    assert analysis.error == "image_unreadable"


async def test_process_ignores_unknown_analysis(database: Database, tmp_path: Path) -> None:
    await jobs.process_food_analysis(database, 999999, tmp_path / "missing.jpg")


# --- Загрузка фото ----------------------------------------------------------


async def test_upload_photo_returns_202_and_processes(
    client: AsyncClient,
    database: Database,
    photo_settings: AppSettings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = await _login(client)
    _patch_ocr(monkeypatch)

    response = await client.post(
        "/v1/nutrition/foods/analyze-photo",
        headers=headers,
        files={"file": ("label.jpg", _jpeg_bytes(), "image/jpeg")},
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "pending"
    assert body["parsed"] == {}
    assert "image_path" not in body
    analysis_id = body["id"]

    stored = await _get_analysis(database, analysis_id)
    assert stored.image_path is not None
    assert not Path(stored.image_path).is_absolute()
    assert (photo_settings.nutrition_upload_dir / stored.image_path).is_file()

    status_response = await client.get(
        f"/v1/nutrition/analyses/{analysis_id}",
        headers=headers,
    )
    assert status_response.status_code == 200
    assert status_response.json()["status"] == "done"
    assert "image_path" not in status_response.json()


async def test_upload_rejects_unsupported_format(
    client: AsyncClient,
    photo_settings: AppSettings,
) -> None:
    headers = await _login(client)

    response = await client.post(
        "/v1/nutrition/foods/analyze-photo",
        headers=headers,
        files={"file": ("notes.txt", b"definitely not an image", "text/plain")},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "unsupported_format"


async def test_upload_rejects_too_large_image(
    client: AsyncClient,
    photo_settings: AppSettings,
) -> None:
    headers = await _login(client)
    oversized = b"\xff\xd8\xff" + b"0" * 5000

    response = await client.post(
        "/v1/nutrition/foods/analyze-photo",
        headers=headers,
        files={"file": ("label.jpg", oversized, "image/jpeg")},
    )

    assert response.status_code == 413
    assert response.json()["detail"] == "image_too_large"


async def test_upload_rate_limit_after_ten_analyses(
    client: AsyncClient,
    database: Database,
    photo_settings: AppSettings,
) -> None:
    owner_id = await _user_id(database, OWNER_EMAIL)
    for _ in range(10):
        await _seed_analysis(database, owner_id)

    headers = await _login(client)
    response = await client.post(
        "/v1/nutrition/foods/analyze-photo",
        headers=headers,
        files={"file": ("label.jpg", _jpeg_bytes(), "image/jpeg")},
    )

    assert response.status_code == 429
    assert response.json()["detail"] == "rate_limited"


async def test_analyses_are_isolated_between_users(
    client: AsyncClient,
    database: Database,
) -> None:
    owner_id = await _user_id(database, OWNER_EMAIL)
    analysis_id = await _seed_analysis(database, owner_id, status="done")

    other_headers = await _login(client, OTHER_EMAIL, OTHER_PASSWORD)

    read_response = await client.get(
        f"/v1/nutrition/analyses/{analysis_id}",
        headers=other_headers,
    )
    assert read_response.status_code == 404

    confirm_response = await client.post(
        f"/v1/nutrition/analyses/{analysis_id}/confirm",
        headers=other_headers,
        json=_confirm_payload(),
    )
    assert confirm_response.status_code == 404


# --- Подтверждение ----------------------------------------------------------


async def test_confirm_creates_food_and_is_idempotent(
    client: AsyncClient,
    database: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner_id = await _user_id(database, OWNER_EMAIL)
    analysis_id = await _seed_analysis(database, owner_id)
    await _run_process(database, analysis_id, tmp_path, monkeypatch)
    headers = await _login(client)

    response = await client.post(
        f"/v1/nutrition/analyses/{analysis_id}/confirm",
        headers=headers,
        json=_confirm_payload(),
    )

    assert response.status_code == 201, response.text
    food = response.json()
    food_id = food["id"]
    assert food["source"] == "label_photo"
    assert food["source_url"] is None
    assert food["license"] == "user"
    assert food["kcal_me_per_kg"] == 3600
    assert food["confidence"] == 0.9
    assert food["last_verified_at"] is not None

    analysis = await _get_analysis(database, analysis_id)
    assert analysis.food_id == food_id
    assert analysis.status == "done"

    repeated = await client.post(
        f"/v1/nutrition/analyses/{analysis_id}/confirm",
        headers=headers,
        json=_confirm_payload(product_name="Renamed"),
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["id"] == food_id
    assert repeated.json()["product_name"] == "Chicken Adult"


async def test_confirm_failed_analysis_returns_409(
    client: AsyncClient,
    database: Database,
) -> None:
    owner_id = await _user_id(database, OWNER_EMAIL)
    analysis_id = await _seed_analysis(
        database,
        owner_id,
        status="failed",
        error="ocr_unavailable",
    )
    headers = await _login(client)

    response = await client.post(
        f"/v1/nutrition/analyses/{analysis_id}/confirm",
        headers=headers,
        json=_confirm_payload(),
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "analysis_failed"


# --- Список анализов --------------------------------------------------------


async def test_list_analyses_paginates_and_is_isolated(
    client: AsyncClient,
    database: Database,
) -> None:
    owner_id = await _user_id(database, OWNER_EMAIL)
    other_id = await _user_id(database, OTHER_EMAIL)
    owner_ids = [await _seed_analysis(database, owner_id) for _ in range(3)]
    await _seed_analysis(database, other_id)
    headers = await _login(client)

    first = await client.get(
        "/v1/nutrition/analyses",
        headers=headers,
        params={"limit": 2, "offset": 0},
    )
    assert first.status_code == 200
    first_body = first.json()
    assert first_body["total"] == 3
    assert len(first_body["items"]) == 2
    assert first_body["limit"] == 2
    assert first_body["offset"] == 0
    assert all("image_path" not in item for item in first_body["items"])

    second = await client.get(
        "/v1/nutrition/analyses",
        headers=headers,
        params={"limit": 2, "offset": 2},
    )
    assert second.status_code == 200
    assert len(second.json()["items"]) == 1

    returned = {
        item["id"] for item in first_body["items"] + second.json()["items"]
    }
    assert returned == set(owner_ids)


# --- Ингредиенты (read-only) ------------------------------------------------


async def test_ingredients_search_and_list(
    client: AsyncClient,
    database: Database,
) -> None:
    await _seed_ingredient(database, name_ru="Курица", name_en="Chicken", protein=31.0)
    await _seed_ingredient(database, name_ru="Рис", name_en="Rice", category="grain")
    await _seed_ingredient(database, name_ru="Говядина", name_en="Beef")

    headers = await _login(client)

    by_ru = await client.get(
        "/v1/nutrition/ingredients",
        headers=headers,
        params={"query": "Курица"},
    )
    assert by_ru.status_code == 200
    assert by_ru.json()["total"] == 1
    item = by_ru.json()["items"][0]
    assert item["name_ru"] == "Курица"
    assert item["nutrients"]["protein"] == 31.0

    by_en = await client.get(
        "/v1/nutrition/ingredients",
        headers=headers,
        params={"query": "chick"},
    )
    assert by_en.status_code == 200
    assert by_en.json()["items"][0]["name_en"] == "Chicken"

    all_items = await client.get("/v1/nutrition/ingredients", headers=headers)
    assert all_items.status_code == 200
    assert all_items.json()["total"] == 3

    page = await client.get(
        "/v1/nutrition/ingredients",
        headers=headers,
        params={"limit": 1, "offset": 1},
    )
    assert page.status_code == 200
    assert page.json()["total"] == 3
    assert len(page.json()["items"]) == 1
