"""Тесты версионирования клинических правил питания (T-214).

Проверяют:

* загрузку и валидацию ``configs/nutrition/rules.yaml``;
* diff версий и правило ``needs_review``;
* хранение ``FeedingPlan.rules_version`` и заполнение его сервисом;
* идемпотентную пометку планов ``rules_version_changed``;
* согласованность CHANGELOG и шаблона клинического sign-off.

SQLite in-memory, без PostgreSQL и сети. Миграция ``rules_version``
проверяется на ORM-модели: SQL-файл идемпотентен и проверяется на PostgreSQL
отдельно.
"""

from __future__ import annotations

import copy
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, select

from app.database import Database, Patient, User, create_user
from app.nutrition import rules as rules_module
from app.nutrition.models import FeedingPlan, Food, NutritionProfile
from app.nutrition.rules import (
    ClinicalRules,
    current_rules_version,
    load_rules,
    needs_review,
    rules_diff,
    validate_rules,
)
from app.nutrition.service import build_and_save_plan
from configs.settings import PROJECT_ROOT
from scripts.apply_nutrition_rules import (
    FLAG_RULES_VERSION_CHANGED,
    mark_plans_with_outdated_rules,
)
from scripts.validate_nutrition_rules import main as validate_cli_main

BASE_RULES = load_rules()
REPO_ROOT = PROJECT_ROOT


# --- Фикстуры и помощники ---------------------------------------------------


@pytest.fixture
async def database() -> AsyncIterator[Database]:
    """SQLite in-memory с включёнными внешними ключами."""
    db = Database("sqlite+aiosqlite:///:memory:")

    @event.listens_for(db.engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    await db.create_tables()
    yield db
    await db.dispose()


@pytest.fixture
def rules() -> ClinicalRules:
    """Глубокая копия валидных правил, которую можно безопасно мутировать."""
    return copy.deepcopy(BASE_RULES)


async def _seed_user(session: Any, email: str = "rules-owner@example.com") -> User:
    return await create_user(session, email=email, hashed_password="hash")


async def _seed_patient(
    session: Any,
    *,
    user_id: int,
    species: str = "dog",
    weight: Decimal = Decimal("10.00"),
) -> Patient:
    patient = Patient(user_id=user_id, name="Бобик", species=species, weight=weight)
    session.add(patient)
    await session.commit()
    await session.refresh(patient)
    return patient


async def _seed_plan(
    session: Any,
    *,
    user_id: int,
    patient_id: int,
    status: str = "draft",
    rules_version: str | None = None,
    version: int = 1,
) -> FeedingPlan:
    plan = FeedingPlan(
        user_id=user_id,
        patient_id=patient_id,
        version=version,
        status=status,
        rules_version=rules_version,
        rer_kcal=Decimal("100"),
        mer_kcal=Decimal("150"),
        mer_factor=Decimal("1.5"),
        kcal_target_min=Decimal("140"),
        kcal_target_max=Decimal("160"),
        water_ml_min=Decimal("100"),
        water_ml_max=Decimal("200"),
        vet_review_required=False,
        safety_flags=[],
        explanation="",
        sources=[],
    )
    session.add(plan)
    await session.commit()
    await session.refresh(plan)
    return plan


# --- Загрузка и базовая валидация -------------------------------------------


def test_load_rules_returns_valid_snapshot() -> None:
    assert BASE_RULES.version == "2026.12.1"
    assert BASE_RULES.status == "signed_off"
    assert BASE_RULES.released_at == date(2026, 12, 9)
    assert BASE_RULES.reviewed_by is not None
    assert BASE_RULES.signed_off_at == date(2026, 12, 14)
    assert BASE_RULES.thresholds["ca_p"] == {"min": 1.0, "max": 2.0}
    assert BASE_RULES.toxic_foods_version == "2026.12.1"
    assert BASE_RULES.conditions_version == "2026.12.1"


def test_load_rules_is_cached() -> None:
    assert load_rules() is load_rules()


def test_current_rules_version() -> None:
    assert current_rules_version() == BASE_RULES.version


def test_validate_rules_accepts_shipped_config() -> None:
    assert validate_rules(BASE_RULES) == []


def test_validate_rules_rejects_empty_changelog(rules: ClinicalRules) -> None:
    errors = validate_rules(replace(rules, changelog=()))
    assert any("changelog" in error for error in errors)


def test_validate_rules_rejects_signed_off_without_reviewer(
    rules: ClinicalRules,
) -> None:
    broken = replace(
        rules,
        status="signed_off",
        reviewed_by=None,
        signed_off_at=date(2026, 12, 9),
    )
    errors = validate_rules(broken)
    assert any("reviewed_by" in error for error in errors)


def test_validate_rules_rejects_signed_off_without_date(
    rules: ClinicalRules,
) -> None:
    broken = replace(
        rules,
        status="signed_off",
        reviewed_by="Иванова А. А., ветеринар-нутрициолог",
        signed_off_at=None,
    )
    errors = validate_rules(broken)
    assert any("signed_off_at" in error for error in errors)


def test_validate_rules_rejects_future_release_date(rules: ClinicalRules) -> None:
    broken = replace(rules, released_at=date.today() + timedelta(days=1))
    assert any("released_at" in error for error in validate_rules(broken))


def test_validate_rules_rejects_ca_p_min_not_less_than_max(
    rules: ClinicalRules,
) -> None:
    rules.thresholds["ca_p"]["min"] = 3.0
    errors = validate_rules(rules)
    assert any("ca_p" in error and "min" in error for error in errors)


def test_validate_rules_rejects_non_positive_taurine(rules: ClinicalRules) -> None:
    rules.thresholds["cats"]["taurine_dm_min_percent"] = 0.0
    errors = validate_rules(rules)
    assert any("taurine_dm_min_percent" in error for error in errors)


def test_validate_rules_rejects_bcs_out_of_range(rules: ClinicalRules) -> None:
    rules.thresholds["bcs"]["obesity_min"] = 10
    errors = validate_rules(rules)
    assert any("obesity_min" in error for error in errors)


def test_validate_rules_rejects_version_missing_from_changelog(
    rules: ClinicalRules,
) -> None:
    broken = replace(rules, version="2026.12.2")
    errors = validate_rules(broken)
    assert any("changelog" in error for error in errors)


def test_validate_rules_rejects_missing_toxic_file(
    rules: ClinicalRules,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        rules_module,
        "TOXIC_FOODS_PATH",
        tmp_path / "missing_toxic_foods.yaml",
    )
    errors = validate_rules(rules)
    assert any("toxic_foods_file" in error for error in errors)


# --- Diff и needs_review ----------------------------------------------------


def test_rules_diff_detects_version_and_threshold_changes(
    rules: ClinicalRules,
) -> None:
    updated = copy.deepcopy(rules)
    updated.thresholds["ca_p"]["max"] = 2.5
    updated = replace(updated, version="2026.12.2")

    diff = rules_diff(rules, updated)

    assert any(change.startswith("version:") for change in diff)
    assert any("thresholds.ca_p.max" in change for change in diff)


def test_rules_diff_is_empty_for_same_version(rules: ClinicalRules) -> None:
    assert rules_diff(rules, copy.deepcopy(rules)) == []


def test_needs_review_for_none_old_and_current_versions() -> None:
    assert needs_review(None, "2026.12.1") is True
    assert needs_review("", "2026.12.1") is True
    assert needs_review("2026.11.1", "2026.12.1") is True
    assert needs_review("2026.12.1", "2026.12.1") is False


# --- Модель и сервис --------------------------------------------------------


async def test_feeding_plan_persists_rules_version(database: Database) -> None:
    async with database.session() as session:
        user = await _seed_user(session)
        patient = await _seed_patient(session, user_id=user.id)
        await _seed_plan(
            session,
            user_id=user.id,
            patient_id=patient.id,
            rules_version=BASE_RULES.version,
        )

    async with database.session() as session:
        stored = (await session.execute(select(FeedingPlan))).scalar_one()
        assert stored.rules_version == "2026.12.1"


async def test_service_creates_plan_with_current_rules_version(
    database: Database,
) -> None:
    async with database.session() as session:
        user = await _seed_user(session)
        patient = await _seed_patient(session, user_id=user.id)
        session.add(
            NutritionProfile(
                user_id=user.id,
                patient_id=patient.id,
                neutered=True,
                activity_level="moderate",
                bcs=5,
                diet_type="commercial",
            )
        )
        food = Food(
            user_id=user.id,
            brand="Acme",
            product_name="Chicken Adult",
            species="dog",
            life_stage="adult",
            form="dry",
            is_complete=True,
            kcal_me_per_kg=Decimal("3500.00"),
        )
        session.add(food)
        await session.commit()
        await session.refresh(food)

        plan = await build_and_save_plan(
            session,
            user_id=user.id,
            patient_id=patient.id,
            food_id=food.id,
        )

        assert plan.rules_version == current_rules_version()


# --- Пометка планов при смене версии ----------------------------------------


async def test_apply_rules_dry_run_does_not_modify_plans(
    database: Database,
) -> None:
    async with database.session() as session:
        user = await _seed_user(session)
        patient = await _seed_patient(session, user_id=user.id)
        plan = await _seed_plan(
            session,
            user_id=user.id,
            patient_id=patient.id,
            status="active",
            rules_version="2026.11.1",
        )

        marks = await mark_plans_with_outdated_rules(
            session,
            current_version=BASE_RULES.version,
            dry_run=True,
        )

        assert len(marks) == 1
        mark = marks[0]
        assert mark.plan_id == plan.id
        assert mark.user_id == user.id
        assert mark.patient_id == patient.id
        assert mark.status == "active"
        assert mark.previous_version == "2026.11.1"
        assert mark.flag_added is True
        assert plan.safety_flags == []
        assert plan.status == "active"

    async with database.session() as session:
        stored = (await session.execute(select(FeedingPlan))).scalar_one()
        assert stored.safety_flags == []


async def test_apply_rules_adds_flag_without_duplicates(
    database: Database,
) -> None:
    async with database.session() as session:
        user = await _seed_user(session)
        patient = await _seed_patient(session, user_id=user.id)
        plan = await _seed_plan(
            session,
            user_id=user.id,
            patient_id=patient.id,
            status="active",
            rules_version=None,
        )

        first = await mark_plans_with_outdated_rules(
            session,
            current_version=BASE_RULES.version,
        )
        second = await mark_plans_with_outdated_rules(
            session,
            current_version=BASE_RULES.version,
        )

        assert first[0].flag_added is True
        assert second[0].flag_added is False
        assert plan.status == "active"

    async with database.session() as session:
        stored = (await session.execute(select(FeedingPlan))).scalar_one()
        assert stored.safety_flags == [FLAG_RULES_VERSION_CHANGED]
        assert stored.rules_version is None
        assert stored.status == "active"


async def test_apply_rules_skips_current_and_archived_plans(
    database: Database,
) -> None:
    async with database.session() as session:
        user = await _seed_user(session)
        patient = await _seed_patient(session, user_id=user.id)
        current = await _seed_plan(
            session,
            user_id=user.id,
            patient_id=patient.id,
            status="draft",
            rules_version=BASE_RULES.version,
        )
        archived = await _seed_plan(
            session,
            user_id=user.id,
            patient_id=patient.id,
            status="archived",
            rules_version="2026.11.1",
            version=2,
        )

        marks = await mark_plans_with_outdated_rules(
            session,
            current_version=BASE_RULES.version,
        )

        assert marks == []
        assert current.safety_flags == []
        assert archived.safety_flags == []


# --- CHANGELOG, sign-off и CLI ----------------------------------------------


def test_changelog_documents_current_version() -> None:
    changelog = (REPO_ROOT / "configs" / "nutrition" / "CHANGELOG.md").read_text(
        encoding="utf-8"
    )
    assert BASE_RULES.version in changelog
    assert "2026-12-09" in changelog
    assert "signed_off" in changelog
    assert "Подписал" in changelog


def test_signoff_template_has_required_fields() -> None:
    template = (
        REPO_ROOT
        / "docs"
        / "development"
        / "reports"
        / "CLINICAL_SIGNOFF_v1.17.0.md"
    ).read_text(encoding="utf-8")

    for expected in (
        "version",
        "status",
        "reviewed_by",
        "signed_off_at",
        "Подпись",
        BASE_RULES.version,
        "signed_off",
        "2026-12-14",
    ):
        assert expected in template


def test_validate_cli_json_reports_ok(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = validate_cli_main(["--json"])
    captured = capsys.readouterr()
    payload = json.loads(captured.out)

    assert exit_code == 0
    assert payload["ok"] is True
    assert payload["version"] == BASE_RULES.version
    assert payload["errors"] == []
