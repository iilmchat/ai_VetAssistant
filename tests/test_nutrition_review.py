"""Тесты клинического ревью планов (T-213).

Часть 1 — чистые правила ``app.nutrition.review``, репозиторий ревью и
мягкая миграция флага ревьюера. Интеграционные HTTP-сценарии — в
``tests/test_nutrition_review_api.py``.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import Database, Patient, User, create_user, get_user_by_email
from app.nutrition.models import FeedingPlan, NutritionReview
from app.nutrition.repository import (
    create_review_request,
    decide_review,
    ensure_plan_can_activate,
    get_plan_reviews,
    get_review,
    list_pending_reviews,
    user_is_reviewer,
)
from app.nutrition.review import (
    ReviewDecisionError,
    ReviewRequiredError,
    can_activate_plan,
    latest_review,
)
from configs.settings import PROJECT_ROOT
from scripts.set_nutrition_reviewer import main as cli_main
from scripts.set_nutrition_reviewer import set_reviewer_flag

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


# --- Фикстуры и помощники ---------------------------------------------------


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    """SQLite in-memory со всеми таблицами."""
    db = Database("sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    yield db
    await db.dispose()


def _plan(*, vet_review_required: bool, created_at: datetime = NOW) -> FeedingPlan:
    """Транзиентный план для unit-тестов правила активации."""
    return FeedingPlan(
        id=1,
        user_id=1,
        patient_id=1,
        version=1,
        status="draft",
        rer_kcal=Decimal("100"),
        mer_kcal=Decimal("150"),
        mer_factor=Decimal("1.5"),
        kcal_target_min=Decimal("140"),
        kcal_target_max=Decimal("160"),
        water_ml_min=Decimal("100"),
        water_ml_max=Decimal("200"),
        vet_review_required=vet_review_required,
        safety_flags=[],
        explanation="",
        sources=[],
        created_at=created_at,
    )


def _review(
    status: str,
    *,
    created_at: datetime,
    review_id: int = 1,
) -> NutritionReview:
    """Транзиентная запись ревью для unit-тестов."""
    return NutritionReview(
        id=review_id,
        user_id=1,
        patient_id=1,
        plan_id=1,
        status=status,
        created_at=created_at,
    )


async def _seed_user(session: AsyncSession, email: str) -> User:
    """Создать пользователя с заданным email."""
    return await create_user(session, email=email, hashed_password="hash")


async def _seed_patient(session: AsyncSession, user_id: int) -> Patient:
    patient = Patient(user_id=user_id, name="Бобик", species="dog")
    session.add(patient)
    await session.commit()
    await session.refresh(patient)
    return patient


async def _seed_plan(
    session: AsyncSession,
    *,
    user_id: int,
    patient_id: int,
    vet_review_required: bool,
) -> FeedingPlan:
    plan = FeedingPlan(
        user_id=user_id,
        patient_id=patient_id,
        version=1,
        status="draft",
        rer_kcal=Decimal("100"),
        mer_kcal=Decimal("150"),
        mer_factor=Decimal("1.5"),
        kcal_target_min=Decimal("140"),
        kcal_target_max=Decimal("160"),
        water_ml_min=Decimal("100"),
        water_ml_max=Decimal("200"),
        vet_review_required=vet_review_required,
        safety_flags=[],
        explanation="",
        sources=[],
    )
    session.add(plan)
    await session.commit()
    await session.refresh(plan)
    return plan


async def _approve(
    session: AsyncSession,
    *,
    user_id: int,
    patient_id: int,
    plan_id: int,
    reviewer_id: int | None = None,
) -> NutritionReview:
    review = NutritionReview(
        user_id=user_id,
        patient_id=patient_id,
        plan_id=plan_id,
        reviewer_id=reviewer_id,
        status="approved",
        created_at=datetime.now(UTC),
    )
    session.add(review)
    await session.commit()
    await session.refresh(review)
    return review


# --- Чистые правила ---------------------------------------------------------


def test_can_activate_without_review_requirement() -> None:
    assert can_activate_plan(_plan(vet_review_required=False), []) is True


def test_can_activate_with_fresh_approve() -> None:
    plan = _plan(vet_review_required=True, created_at=NOW)
    review = _review("approved", created_at=NOW + timedelta(minutes=5))
    assert can_activate_plan(plan, [review]) is True


def test_can_activate_rejects_approve_older_than_plan() -> None:
    plan = _plan(vet_review_required=True, created_at=NOW)
    review = _review("approved", created_at=NOW - timedelta(minutes=5))
    assert can_activate_plan(plan, [review]) is False


def test_can_activate_pending_is_false() -> None:
    plan = _plan(vet_review_required=True, created_at=NOW)
    review = _review("pending", created_at=NOW + timedelta(minutes=5))
    assert can_activate_plan(plan, [review]) is False


def test_can_activate_uses_latest_review_status() -> None:
    plan = _plan(vet_review_required=True, created_at=NOW)
    approved = _review("approved", created_at=NOW + timedelta(minutes=1), review_id=1)
    pending = _review("pending", created_at=NOW + timedelta(minutes=2), review_id=2)
    assert can_activate_plan(plan, [approved, pending]) is False


def test_can_activate_accepts_naive_datetimes() -> None:
    plan = _plan(vet_review_required=True, created_at=NOW.replace(tzinfo=None))
    review = _review("approved", created_at=NOW.replace(tzinfo=None))
    assert can_activate_plan(plan, [review]) is True


def test_latest_review_returns_newest() -> None:
    older = _review("approved", created_at=NOW, review_id=1)
    newer = _review("pending", created_at=NOW + timedelta(hours=1), review_id=2)
    assert latest_review([older, newer]) is newer
    assert latest_review([]) is None


def test_error_codes() -> None:
    assert ReviewRequiredError.code == "review_required"
    assert ReviewDecisionError.code == "invalid_review_state"
    assert str(ReviewRequiredError("review_required")) == "review_required"


# --- Флаг ревьюера и миграция ----------------------------------------------


async def test_existing_user_is_not_reviewer_by_default(database: Database) -> None:
    async with database.session() as session:
        user = await create_user(session, email="plain@example.com", hashed_password="h")
        assert user.is_nutrition_reviewer is False
        assert await user_is_reviewer(session, user.id) is False


async def test_migration_adds_reviewer_flag_to_legacy_users(tmp_path: Path) -> None:
    """Старая база получает флаг, существующие пользователи остаются FALSE."""
    path = tmp_path / "legacy_reviews.db"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE users ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "email VARCHAR(320) NOT NULL, "
            "hashed_password VARCHAR(255) NOT NULL, "
            "created_at DATETIME NOT NULL)"
        )
        connection.execute(
            "INSERT INTO users (email, hashed_password, created_at) "
            "VALUES ('old@example.com', 'hash', '2026-01-01 00:00:00')"
        )

    database = Database(f"sqlite+aiosqlite:///{path.as_posix()}")
    try:
        await database.create_tables()
        await database.create_tables()

        async with database.engine.connect() as connection:
            rows = await connection.execute(text("PRAGMA table_info(users)"))
            columns = {row[1] for row in rows}
        assert "is_nutrition_reviewer" in columns

        async with database.session() as session:
            user = await get_user_by_email(session, "old@example.com")
            assert user is not None
            assert user.is_nutrition_reviewer is False
    finally:
        await database.dispose()


def test_set_nutrition_reviewer_cli(tmp_path: Path) -> None:
    """CLI выдаёт и снимает флаг; --dry-run не пишет в БД."""
    path = tmp_path / "cli_reviews.db"
    url = f"sqlite+aiosqlite:///{path.as_posix()}"

    async def prepare() -> None:
        database = Database(url)
        try:
            await database.create_tables()
            async with database.session() as session:
                await create_user(
                    session,
                    email="vet@example.com",
                    hashed_password="hash",
                )
        finally:
            await database.dispose()

    async def flag() -> bool:
        database = Database(url)
        try:
            async with database.session() as session:
                user = await get_user_by_email(session, "vet@example.com")
                assert user is not None
                return user.is_nutrition_reviewer
        finally:
            await database.dispose()

    asyncio.run(prepare())

    assert cli_main(["--email", "vet@example.com", "--database-url", url, "--dry-run"]) == 0
    assert asyncio.run(flag()) is False

    assert cli_main(["--email", "vet@example.com", "--database-url", url]) == 0
    assert asyncio.run(flag()) is True

    assert cli_main(["--email", "vet@example.com", "--database-url", url, "--revoke"]) == 0
    assert asyncio.run(flag()) is False


async def test_set_reviewer_flag_unknown_user_raises() -> None:
    with pytest.raises(LookupError):
        await set_reviewer_flag(
            "sqlite+aiosqlite:///:memory:",
            email="missing@example.com",
        )


def test_review_migration_sql_matches_model() -> None:
    script = (
        PROJECT_ROOT
        / "scripts"
        / "migrations"
        / "2026-12-20_nutrition_reviews.sql"
    ).read_text(encoding="utf-8")

    assert "ADD COLUMN IF NOT EXISTS is_nutrition_reviewer BOOLEAN NOT NULL DEFAULT FALSE" in script
    assert "CREATE TABLE IF NOT EXISTS nutrition_reviews (" in script
    assert "ck_nutrition_reviews_status" in script
    assert "ck_nutrition_reviews_comment_length" in script
    assert "ix_nutrition_reviews_status_created" in script
    assert "ix_nutrition_reviews_plan_id" in script
    assert "ix_nutrition_reviews_patient_id" in script
    assert "ix_nutrition_reviews_reviewer_id" in script
    assert "ON DELETE CASCADE" in script
    assert "ON DELETE SET NULL" in script
    assert "UNIQUE" not in script

    for column in NutritionReview.__table__.columns:
        assert column.name in script, column.name


# --- Репозиторий ревью ------------------------------------------------------


async def test_create_review_request_creates_pending(database: Database) -> None:
    async with database.session() as session:
        owner = await create_user(session, email="owner@example.com", hashed_password="h")
        patient = await _seed_patient(session, owner.id)
        plan = await _seed_plan(
            session,
            user_id=owner.id,
            patient_id=patient.id,
            vet_review_required=True,
        )

        review = await create_review_request(session, user_id=owner.id, plan_id=plan.id)

        assert review.status == "pending"
        assert review.plan_id == plan.id
        assert review.patient_id == patient.id
        assert review.user_id == owner.id
        assert review.rules_version == "v1"
        assert review.reviewer_id is None
        assert review.resolved_at is None


async def test_create_review_request_is_idempotent(database: Database) -> None:
    async with database.session() as session:
        owner = await create_user(session, email="owner@example.com", hashed_password="h")
        patient = await _seed_patient(session, owner.id)
        plan = await _seed_plan(
            session,
            user_id=owner.id,
            patient_id=patient.id,
            vet_review_required=True,
        )

        first = await create_review_request(session, user_id=owner.id, plan_id=plan.id)
        second = await create_review_request(session, user_id=owner.id, plan_id=plan.id)

        assert first.id == second.id
        reviews = await get_plan_reviews(session, owner.id, plan.id)
        assert len(reviews) == 1


async def test_create_review_request_requires_vet_flag(database: Database) -> None:
    async with database.session() as session:
        owner = await create_user(session, email="owner@example.com", hashed_password="h")
        patient = await _seed_patient(session, owner.id)
        plan = await _seed_plan(
            session,
            user_id=owner.id,
            patient_id=patient.id,
            vet_review_required=False,
        )

        with pytest.raises(ValueError, match="review_not_required"):
            await create_review_request(session, user_id=owner.id, plan_id=plan.id)


async def test_create_review_request_rejects_foreign_plan(database: Database) -> None:
    async with database.session() as session:
        owner = await create_user(session, email="owner@example.com", hashed_password="h")
        other = await create_user(session, email="other@example.com", hashed_password="h")
        patient = await _seed_patient(session, owner.id)
        plan = await _seed_plan(
            session,
            user_id=owner.id,
            patient_id=patient.id,
            vet_review_required=True,
        )

        with pytest.raises(LookupError):
            await create_review_request(session, user_id=other.id, plan_id=plan.id)


async def test_decide_review_approves(database: Database) -> None:
    async with database.session() as session:
        owner = await create_user(session, email="owner@example.com", hashed_password="h")
        reviewer = await create_user(session, email="vet@example.com", hashed_password="h")
        reviewer.is_nutrition_reviewer = True
        patient = await _seed_patient(session, owner.id)
        plan = await _seed_plan(
            session,
            user_id=owner.id,
            patient_id=patient.id,
            vet_review_required=True,
        )
        request = await create_review_request(session, user_id=owner.id, plan_id=plan.id)
        await session.commit()

        decided = await decide_review(
            session,
            reviewer_id=reviewer.id,
            review_id=request.id,
            decision="approved",
            comment="  ок  ",
        )

        assert decided.status == "approved"
        assert decided.reviewer_id == reviewer.id
        assert decided.comment == "ок"
        assert decided.resolved_at is not None
        assert await get_review(session, owner.id, request.id) is not None


async def test_decide_review_requires_comment_for_rejection(database: Database) -> None:
    async with database.session() as session:
        owner = await create_user(session, email="owner@example.com", hashed_password="h")
        reviewer = await create_user(session, email="vet@example.com", hashed_password="h")
        reviewer.is_nutrition_reviewer = True
        patient = await _seed_patient(session, owner.id)
        plan = await _seed_plan(
            session,
            user_id=owner.id,
            patient_id=patient.id,
            vet_review_required=True,
        )
        request = await create_review_request(session, user_id=owner.id, plan_id=plan.id)
        await session.commit()

        with pytest.raises(ValueError, match="comment_required"):
            await decide_review(
                session,
                reviewer_id=reviewer.id,
                review_id=request.id,
                decision="rejected",
                comment="   ",
            )


async def test_decide_review_self_review_forbidden(database: Database) -> None:
    async with database.session() as session:
        reviewer = await create_user(session, email="vet@example.com", hashed_password="h")
        reviewer.is_nutrition_reviewer = True
        patient = await _seed_patient(session, reviewer.id)
        plan = await _seed_plan(
            session,
            user_id=reviewer.id,
            patient_id=patient.id,
            vet_review_required=True,
        )
        request = await create_review_request(
            session,
            user_id=reviewer.id,
            plan_id=plan.id,
        )
        await session.commit()

        with pytest.raises(ValueError, match="self_review_forbidden"):
            await decide_review(
                session,
                reviewer_id=reviewer.id,
                review_id=request.id,
                decision="approved",
                comment=None,
            )


async def test_decide_closed_review_raises_state_error(database: Database) -> None:
    async with database.session() as session:
        owner = await create_user(session, email="owner@example.com", hashed_password="h")
        reviewer = await create_user(session, email="vet@example.com", hashed_password="h")
        reviewer.is_nutrition_reviewer = True
        patient = await _seed_patient(session, owner.id)
        plan = await _seed_plan(
            session,
            user_id=owner.id,
            patient_id=patient.id,
            vet_review_required=True,
        )
        request = await create_review_request(session, user_id=owner.id, plan_id=plan.id)
        await session.commit()

        await decide_review(
            session,
            reviewer_id=reviewer.id,
            review_id=request.id,
            decision="approved",
            comment=None,
        )
        with pytest.raises(ReviewDecisionError) as exc_info:
            await decide_review(
                session,
                reviewer_id=reviewer.id,
                review_id=request.id,
                decision="rejected",
                comment="поздно",
            )
        assert exc_info.value.code == "invalid_review_state"


async def test_decide_requires_reviewer_role(database: Database) -> None:
    async with database.session() as session:
        owner = await create_user(session, email="owner@example.com", hashed_password="h")
        patient = await _seed_patient(session, owner.id)
        plan = await _seed_plan(
            session,
            user_id=owner.id,
            patient_id=patient.id,
            vet_review_required=True,
        )
        request = await create_review_request(session, user_id=owner.id, plan_id=plan.id)
        await session.commit()

        with pytest.raises(PermissionError, match="reviewer_required"):
            await decide_review(
                session,
                reviewer_id=owner.id,
                review_id=request.id,
                decision="approved",
                comment=None,
            )


async def test_list_pending_reviews_filters_queue(database: Database) -> None:
    async with database.session() as session:
        owner = await create_user(session, email="owner@example.com", hashed_password="h")
        reviewer = await create_user(session, email="vet@example.com", hashed_password="h")
        reviewer.is_nutrition_reviewer = True
        patient = await _seed_patient(session, owner.id)
        first = await _seed_plan(
            session,
            user_id=owner.id,
            patient_id=patient.id,
            vet_review_required=True,
        )
        second = await _seed_plan(
            session,
            user_id=owner.id,
            patient_id=patient.id,
            vet_review_required=True,
        )
        request = await create_review_request(session, user_id=owner.id, plan_id=first.id)
        await create_review_request(session, user_id=owner.id, plan_id=second.id)
        await session.commit()

        queue, total = await list_pending_reviews(session, limit=10, offset=0)
        assert total == 2
        assert {review.plan_id for review in queue} == {first.id, second.id}

        await decide_review(
            session,
            reviewer_id=reviewer.id,
            review_id=request.id,
            decision="approved",
            comment=None,
        )
        queue, total = await list_pending_reviews(session, limit=10, offset=0)
        assert total == 1
        assert queue[0].plan_id == second.id


async def test_ensure_plan_can_activate_raises_without_approve(
    database: Database,
) -> None:
    async with database.session() as session:
        owner = await create_user(session, email="owner@example.com", hashed_password="h")
        reviewer = await create_user(session, email="vet@example.com", hashed_password="h")
        patient = await _seed_patient(session, owner.id)
        plan = await _seed_plan(
            session,
            user_id=owner.id,
            patient_id=patient.id,
            vet_review_required=True,
        )

        with pytest.raises(ReviewRequiredError):
            await ensure_plan_can_activate(session, user_id=owner.id, plan=plan)

        await _approve(
            session,
            user_id=owner.id,
            patient_id=patient.id,
            plan_id=plan.id,
            reviewer_id=reviewer.id,
        )
        await ensure_plan_can_activate(session, user_id=owner.id, plan=plan)
