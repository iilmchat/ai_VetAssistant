"""Тесты детерминированного сборщика плана кормления (T-197).

Проверяют чистый слой без БД и сети: энергию, порции, график приёмов,
проверку вида корма, флаги полнорационности/life stage, ветфлаги и инварианты
чисел. Одинаковый ввод обязан давать одинаковый результат.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from app.nutrition.energy import NutritionProfileInput
from app.nutrition.planner import (
    PlanBuildError,
    PlanDraft,
    PlanFood,
    build_plan,
)


def _profile(**overrides: object) -> NutritionProfileInput:
    """Профиль взрослой стерилизованной собаки 10 кг по умолчанию."""
    defaults: dict[str, object] = {
        "species": "dog",
        "weight_kg": 10.0,
        "neutered": True,
        "activity_level": "moderate",
    }
    defaults.update(overrides)
    return NutritionProfileInput(**defaults)  # type: ignore[arg-type]


def _food(**overrides: object) -> PlanFood:
    """Полнорационный сухой корм 3500 ккал/кг по умолчанию."""
    defaults: dict[str, object] = {
        "id": 1,
        "brand": "Acme",
        "product_name": "Adult Chicken",
        "species": "dog",
        "life_stage": "adult",
        "is_complete": True,
        "kcal_me_per_kg": 3500.0,
        "guaranteed_analysis": {},
        "ingredients": "курица, рис",
    }
    defaults.update(overrides)
    return PlanFood(**defaults)  # type: ignore[arg-type]


def _puppy_birth_date() -> date:
    return date.today() - timedelta(days=90)


# --- Энергия и порция -------------------------------------------------------


def test_adult_neutered_dog_energy_and_grams() -> None:
    draft = build_plan(profile=_profile(), patient_species="dog", food=_food())

    assert draft.energy.rer_kcal == pytest.approx(393.6, abs=0.1)
    assert draft.energy.kcal_min == pytest.approx(551.0, abs=0.1)
    assert draft.energy.kcal_max == pytest.approx(629.8, abs=0.1)
    assert draft.energy.mer_kcal == pytest.approx(590.4, abs=0.1)

    assert len(draft.items) == 1
    item = draft.items[0]
    assert item.role == "main"
    assert item.food_id == 1
    assert item.grams_per_day == pytest.approx(168.69, abs=0.05)


def test_item_calories_match_target_within_one_percent() -> None:
    draft = build_plan(profile=_profile(), patient_species="dog", food=_food())
    item = draft.items[0]

    assert item.kcal_per_day == pytest.approx(draft.energy.mer_kcal, rel=0.01)
    total = sum(entry.kcal_per_day for entry in draft.items)
    assert total == pytest.approx(draft.energy.mer_kcal, rel=0.01)


def test_grams_are_positive_and_finite() -> None:
    draft = build_plan(profile=_profile(), patient_species="dog", food=_food())

    for item in draft.items:
        assert item.grams_per_day > 0
        assert math.isfinite(item.grams_per_day)
        assert math.isfinite(item.kcal_per_day)
        assert item.kcal_per_day >= 0
    assert math.isfinite(draft.energy.rer_kcal)
    assert math.isfinite(draft.energy.mer_kcal)


def test_estimated_calories_from_guaranteed_analysis() -> None:
    food = _food(
        kcal_me_per_kg=None,
        guaranteed_analysis={
            "protein": 28.0,
            "fat": 15.0,
            "fiber": 3.0,
            "moisture": 10.0,
        },
    )
    draft = build_plan(profile=_profile(), patient_species="dog", food=food)
    item = draft.items[0]

    assert item.grams_per_day > 0
    assert item.notes is not None
    assert "оценена" in item.notes


# --- Калорийность и вид -----------------------------------------------------


def test_missing_calories_raises_plan_build_error() -> None:
    food = _food(kcal_me_per_kg=None, guaranteed_analysis={})

    with pytest.raises(PlanBuildError) as error:
        build_plan(profile=_profile(), patient_species="dog", food=food)
    assert error.value.code == "missing_calories"


def test_species_mismatch_raises_plan_build_error() -> None:
    with pytest.raises(PlanBuildError) as error:
        build_plan(
            profile=_profile(species="cat", neutered=False, activity_level="low"),
            patient_species="cat",
            food=_food(species="dog"),
        )
    assert error.value.code == "species_mismatch"


def test_food_for_both_species_is_accepted() -> None:
    draft = build_plan(
        profile=_profile(species="cat", neutered=True, activity_level="low"),
        patient_species="cat",
        food=_food(species="both"),
    )
    assert draft.items[0].grams_per_day > 0


# --- График приёмов ---------------------------------------------------------


def test_default_schedule_two_meals() -> None:
    draft = build_plan(
        profile=_profile(),
        patient_species="dog",
        food=_food(),
        meals_per_day=2,
    )
    assert draft.items[0].schedule == ("08:00", "20:00")


def test_default_schedule_three_meals() -> None:
    draft = build_plan(
        profile=_profile(),
        patient_species="dog",
        food=_food(),
        meals_per_day=3,
    )
    schedule = draft.items[0].schedule
    assert len(schedule) == 3
    assert schedule[0] == "08:00"
    assert schedule[-1] == "20:00"
    assert len(set(schedule)) == 3


def test_custom_schedule_is_preserved() -> None:
    draft = build_plan(
        profile=_profile(),
        patient_species="dog",
        food=_food(),
        meals_per_day=2,
        schedule=["09:00", "18:30"],
    )
    assert draft.items[0].schedule == ("09:00", "18:30")


def test_schedule_length_mismatch_raises() -> None:
    with pytest.raises(ValueError):
        build_plan(
            profile=_profile(),
            patient_species="dog",
            food=_food(),
            meals_per_day=2,
            schedule=["08:00"],
        )


def test_invalid_schedule_time_raises() -> None:
    with pytest.raises(ValueError):
        build_plan(
            profile=_profile(),
            patient_species="dog",
            food=_food(),
            meals_per_day=1,
            schedule=["8:00"],
        )


@pytest.mark.parametrize("meals", [0, 7])
def test_meals_out_of_range_raises(meals: int) -> None:
    with pytest.raises(ValueError):
        build_plan(
            profile=_profile(),
            patient_species="dog",
            food=_food(),
            meals_per_day=meals,
        )


# --- Полнорационность и life stage -----------------------------------------


def test_not_complete_food_adds_flag_and_vet_review() -> None:
    draft = build_plan(
        profile=_profile(),
        patient_species="dog",
        food=_food(is_complete=False),
    )

    assert "not_complete_food" in draft.safety_flags
    assert draft.vet_review_required is True
    assert "согласование" in draft.explanation


def test_completeness_unknown_adds_flag() -> None:
    draft = build_plan(
        profile=_profile(),
        patient_species="dog",
        food=_food(is_complete=None),
    )

    assert "completeness_unknown" in draft.safety_flags
    assert "not_complete_food" not in draft.safety_flags


def test_puppy_with_adult_food_is_mismatch() -> None:
    draft = build_plan(
        profile=_profile(birth_date=_puppy_birth_date()),
        patient_species="dog",
        food=_food(life_stage="adult"),
    )

    assert "life_stage_mismatch" in draft.safety_flags
    assert draft.vet_review_required is True


def test_puppy_with_growth_food_has_no_mismatch() -> None:
    draft = build_plan(
        profile=_profile(birth_date=_puppy_birth_date()),
        patient_species="dog",
        food=_food(life_stage="puppy"),
    )

    assert "life_stage_mismatch" not in draft.safety_flags


def test_explicit_life_stage_mismatch_is_honoured() -> None:
    draft = build_plan(
        profile=_profile(),
        patient_species="dog",
        food=_food(),
        life_stage_mismatch=True,
    )

    assert "life_stage_mismatch" in draft.safety_flags
    assert draft.vet_review_required is True


# --- Ветфлаги и safety ------------------------------------------------------


def test_bcs_eight_requires_vet_review() -> None:
    draft = build_plan(
        profile=_profile(bcs=8),
        patient_species="dog",
        food=_food(),
    )

    assert draft.vet_review_required is True
    assert "high_risk_condition" in draft.safety_flags


def test_ckd_condition_requires_vet_review_and_finding() -> None:
    draft = build_plan(
        profile=_profile(conditions=("ckd",)),
        patient_species="dog",
        food=_food(),
    )

    assert draft.vet_review_required is True
    assert "high_risk_condition" in draft.safety_flags
    assert draft.safety.findings
    assert "high_risk_condition" in draft.safety.codes


def test_flags_are_unique_and_ordered() -> None:
    draft = build_plan(
        profile=_profile(bcs=8, conditions=("ckd",)),
        patient_species="dog",
        food=_food(is_complete=False),
    )

    assert len(set(draft.safety_flags)) == len(draft.safety_flags)
    # Порядок стабилен: предупреждения энергии идут первыми.
    assert draft.safety_flags[0] == "high_risk_condition"


# --- Объяснение и источники -------------------------------------------------


def test_sources_and_explanation_present() -> None:
    draft: PlanDraft = build_plan(
        profile=_profile(),
        patient_species="dog",
        food=_food(),
    )

    assert any("WSAVA" in source for source in draft.sources)
    assert any("FEDIAF" in source for source in draft.sources)
    assert any("AAFCO" in source for source in draft.sources)
    assert "не ветеринарное назначение" in draft.explanation
    assert "согласование" not in draft.explanation


def test_deterministic_result_for_same_input() -> None:
    first = build_plan(profile=_profile(), patient_species="dog", food=_food())
    second = build_plan(profile=_profile(), patient_species="dog", food=_food())

    assert first == second
