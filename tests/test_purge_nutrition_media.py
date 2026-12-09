"""Тесты retention-очистки фото питания (T-212).

SQLite in-memory, временная папка загрузок и фиксированное «сейчас».
Проверяются dry-run, удаление файла и обнуление пути, отсутствующий файл,
fallback по ``created_at + days``, батчи/лимит, идемпотентность и
``--clear-ocr``. Чужие таблицы (``foods`` и т.п.) не затрагиваются.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, func, select

from app.auth import hash_password
from app.database import Database, User, create_user
from app.nutrition.models import Food, FoodAnalysis
from scripts.purge_nutrition_media import (
    PurgeStats,
    parse_args,
    purge_expired_media,
)

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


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
            email="purge-owner@example.com",
            hashed_password=hash_password("secret-pass-1"),
        )
    yield db
    await db.dispose()


@pytest.fixture
def upload_dir(tmp_path: Path) -> Path:
    """Приватная папка загрузок, имитирующая настройку приложения."""
    directory = tmp_path / "uploads" / "nutrition"
    directory.mkdir(parents=True)
    return directory


async def _user_id(database: Database) -> int:
    async with database.session() as session:
        result = await session.execute(select(User.id))
        return int(result.scalar_one())


def _write_image(upload_dir: Path, relative_path: str) -> Path:
    path = upload_dir / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fake-jpeg")
    return path


async def _seed_analysis(
    database: Database,
    user_id: int,
    *,
    image_path: str | None,
    retention_until: datetime | None,
    created_at: datetime | None = None,
    ocr_text: str | None = "label text",
) -> int:
    async with database.session() as session:
        analysis = FoodAnalysis(
            user_id=user_id,
            status="done",
            image_path=image_path,
            image_retention_until=retention_until,
            ocr_text=ocr_text,
            parsed={"brand": "Acme"},
        )
        if created_at is not None:
            analysis.created_at = created_at
        session.add(analysis)
        await session.commit()
        await session.refresh(analysis)
        return analysis.id


async def _get_analysis(database: Database, analysis_id: int) -> FoodAnalysis:
    async with database.session() as session:
        analysis = await session.get(FoodAnalysis, analysis_id)
        assert analysis is not None
        return analysis


# --- Аргументы CLI ----------------------------------------------------------


def test_parse_args_defaults_and_flags() -> None:
    args = parse_args([])
    assert args.days == 30
    assert args.limit == 500
    assert args.dry_run is False
    assert args.clear_ocr is False
    assert args.database_url is None

    custom = parse_args(
        [
            "--days",
            "7",
            "--limit",
            "10",
            "--dry-run",
            "--clear-ocr",
            "--database-url",
            "sqlite+aiosqlite:///./local.db",
        ]
    )
    assert custom.days == 7
    assert custom.limit == 10
    assert custom.dry_run is True
    assert custom.clear_ocr is True
    assert custom.database_url == "sqlite+aiosqlite:///./local.db"


def test_parse_args_rejects_non_positive_limit() -> None:
    with pytest.raises(SystemExit):
        parse_args(["--limit", "0"])


# --- Основные сценарии ------------------------------------------------------


async def test_dry_run_counts_without_deleting(
    database: Database,
    upload_dir: Path,
) -> None:
    user_id = await _user_id(database)
    expired_file = _write_image(upload_dir, f"{user_id}/expired.jpg")
    fresh_file = _write_image(upload_dir, f"{user_id}/fresh.jpg")
    _write_image(upload_dir, f"{user_id}/fallback.jpg")
    _write_image(upload_dir, f"{user_id}/recent.jpg")

    expired_id = await _seed_analysis(
        database,
        user_id,
        image_path=f"{user_id}/expired.jpg",
        retention_until=NOW - timedelta(days=1),
    )
    fresh_id = await _seed_analysis(
        database,
        user_id,
        image_path=f"{user_id}/fresh.jpg",
        retention_until=NOW + timedelta(days=10),
    )
    fallback_id = await _seed_analysis(
        database,
        user_id,
        image_path=f"{user_id}/fallback.jpg",
        retention_until=None,
        created_at=NOW - timedelta(days=40),
    )
    recent_id = await _seed_analysis(
        database,
        user_id,
        image_path=f"{user_id}/recent.jpg",
        retention_until=None,
        created_at=NOW - timedelta(days=10),
    )

    async with database.session() as session:
        stats = await purge_expired_media(
            session,
            upload_dir=upload_dir,
            now=NOW,
            days=30,
            limit=500,
            dry_run=True,
        )

    assert stats == PurgeStats(matched=2)
    assert expired_file.is_file()
    assert fresh_file.is_file()
    assert (upload_dir / f"{user_id}/fallback.jpg").is_file()
    assert (upload_dir / f"{user_id}/recent.jpg").is_file()
    for analysis_id in (expired_id, fresh_id, fallback_id, recent_id):
        assert (await _get_analysis(database, analysis_id)).image_path is not None


async def test_real_purge_deletes_files_and_clears_paths(
    database: Database,
    upload_dir: Path,
) -> None:
    user_id = await _user_id(database)
    expired_file = _write_image(upload_dir, f"{user_id}/expired.jpg")
    fresh_file = _write_image(upload_dir, f"{user_id}/fresh.jpg")

    expired_id = await _seed_analysis(
        database,
        user_id,
        image_path=f"{user_id}/expired.jpg",
        retention_until=NOW - timedelta(days=2),
        ocr_text="белок 30%",
    )
    fresh_id = await _seed_analysis(
        database,
        user_id,
        image_path=f"{user_id}/fresh.jpg",
        retention_until=NOW + timedelta(days=30),
    )
    missing_id = await _seed_analysis(
        database,
        user_id,
        image_path=f"{user_id}/missing.jpg",
        retention_until=NOW - timedelta(days=5),
    )
    fallback_id = await _seed_analysis(
        database,
        user_id,
        image_path=f"{user_id}/fallback.jpg",
        retention_until=None,
        created_at=NOW - timedelta(days=31),
    )
    _write_image(upload_dir, f"{user_id}/fallback.jpg")

    async with database.session() as session:
        stats = await purge_expired_media(
            session,
            upload_dir=upload_dir,
            now=NOW,
            days=30,
            limit=500,
        )

    assert stats.matched == 3
    assert stats.files_deleted == 2
    assert stats.files_missing == 1
    assert stats.records_cleared == 3
    assert stats.ocr_cleared == 0

    assert not expired_file.exists()
    assert fresh_file.is_file()

    expired = await _get_analysis(database, expired_id)
    assert expired.image_path is None
    assert expired.ocr_text == "белок 30%"
    assert expired.parsed == {"brand": "Acme"}
    assert (await _get_analysis(database, fresh_id)).image_path == f"{user_id}/fresh.jpg"
    assert (await _get_analysis(database, missing_id)).image_path is None
    assert (await _get_analysis(database, fallback_id)).image_path is None


async def test_purge_is_idempotent_and_respects_limit(
    database: Database,
    upload_dir: Path,
) -> None:
    user_id = await _user_id(database)
    ids: list[int] = []
    for index in range(5):
        relative = f"{user_id}/batch-{index}.jpg"
        _write_image(upload_dir, relative)
        ids.append(
            await _seed_analysis(
                database,
                user_id,
                image_path=relative,
                retention_until=NOW - timedelta(days=1),
            )
        )

    async def run_once(limit: int) -> PurgeStats:
        async with database.session() as session:
            return await purge_expired_media(
                session,
                upload_dir=upload_dir,
                now=NOW,
                limit=limit,
                batch_size=1,
            )

    first = await run_once(2)
    second = await run_once(2)
    third = await run_once(10)
    fourth = await run_once(10)

    assert [first.matched, second.matched, third.matched, fourth.matched] == [2, 2, 1, 0]
    assert first.files_deleted + second.files_deleted + third.files_deleted == 5
    for index, analysis_id in enumerate(ids):
        assert (await _get_analysis(database, analysis_id)).image_path is None
        assert not (upload_dir / f"{user_id}/batch-{index}.jpg").exists()


async def test_clear_ocr_removes_text_only_on_request(
    database: Database,
    upload_dir: Path,
) -> None:
    user_id = await _user_id(database)
    relative = f"{user_id}/ocr.jpg"
    _write_image(upload_dir, relative)
    analysis_id = await _seed_analysis(
        database,
        user_id,
        image_path=relative,
        retention_until=NOW - timedelta(days=1),
        ocr_text="секретный текст этикетки",
    )

    async with database.session() as session:
        stats = await purge_expired_media(
            session,
            upload_dir=upload_dir,
            now=NOW,
            clear_ocr=True,
        )

    assert stats.ocr_cleared == 1
    analysis = await _get_analysis(database, analysis_id)
    assert analysis.image_path is None
    assert analysis.ocr_text is None
    assert analysis.parsed == {"brand": "Acme"}
    assert not (upload_dir / relative).exists()


async def test_purge_does_not_touch_foods(
    database: Database,
    upload_dir: Path,
) -> None:
    user_id = await _user_id(database)
    async with database.session() as session:
        food = Food(
            user_id=user_id,
            brand="Acme",
            product_name="Chicken Adult",
            species="dog",
            life_stage="adult",
            form="dry",
        )
        session.add(food)
        await session.commit()

    relative = f"{user_id}/old.jpg"
    _write_image(upload_dir, relative)
    await _seed_analysis(
        database,
        user_id,
        image_path=relative,
        retention_until=NOW - timedelta(days=1),
    )

    async with database.session() as session:
        await purge_expired_media(session, upload_dir=upload_dir, now=NOW)

    async with database.session() as session:
        result = await session.execute(select(func.count()).select_from(Food))
        assert int(result.scalar_one()) == 1
