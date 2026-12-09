"""Тесты детерминированного ядра энергии, BCS и life stage (T-193)."""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from app.nutrition.body_condition import (
    classify_bcs,
    safe_weight_loss_rate_kg_per_week,
    weeks_to_target,
)
from app.nutrition.energy import (
    NutritionProfileInput,
    age_in_months,
    compute_energy,
    rer_kcal,
)
from app.nutrition.requirements import condition_codes, life_stage, minimum_dm


def _months_ago(months: int) -> date:
    """Дата примерно N месяцев назад; для тестов life stage этого достаточно."""
    return date.today() - timedelta(days=months * 30)


# --- RER -------------------------------------------------------------------


def test_rer_10kg() -> None:
    assert rer_kcal(10.0) == pytest.approx(393.6, abs=0.1)


def test_rer_4kg_cat() -> None:
    assert rer_kcal(4.0) == pytest.approx(198.0, abs=0.1)


def test_rer_20kg() -> None:
    assert rer_kcal(20.0) == pytest.approx(662.0, abs=0.1)


def test_rer_validation() -> None:
    with pytest.raises(ValueError):
        rer_kcal(0.0)
    with pytest.raises(ValueError):
        rer_kcal(-1.0)
    with pytest.raises(ValueError):
        rer_kcal(float("inf"))


# --- Возраст и life stage --------------------------------------------------


def test_age_in_months_full_months() -> None:
    today = date(2026, 12, 9)
    assert age_in_months(date(2026, 9, 9), today=today) == 3
    assert age_in_months(date(2026, 9, 10), today=today) == 2
    assert age_in_months(date(2027, 1, 1), today=today) is None


def test_life_stage_dog() -> None:
    puppy = NutritionProfileInput("dog", 8.0, birth_date=_months_ago(3))
    senior = NutritionProfileInput("dog", 25.0, birth_date=_months_ago(9 * 12))
    adult = NutritionProfileInput("dog", 25.0, birth_date=_months_ago(5 * 12))
    assert life_stage(puppy) == "puppy"
    assert life_stage(senior) == "senior"
    assert life_stage(adult) == "adult"


def test_life_stage_cat_and_unknown_birth_date() -> None:
    kitten = NutritionProfileInput("cat", 3.0, birth_date=_months_ago(5))
    senior = NutritionProfileInput("cat", 4.0, birth_date=_months_ago(11 * 12))
    unknown = NutritionProfileInput("cat", 4.0)
    future = NutritionProfileInput("cat", 4.0, birth_date=date(2099, 1, 1))
    assert life_stage(kitten) == "kitten"
    assert life_stage(senior) == "senior"
    assert life_stage(unknown) == "adult"
    assert life_stage(future) == "adult"


def test_minimum_dm_and_condition_codes() -> None:
    assert minimum_dm("dog", "adult") == (18.0, 5.5)
    assert minimum_dm("dog", "puppy") == (22.5, 8.5)
    assert minimum_dm("cat", "adult") == (26.0, 9.0)
    assert minimum_dm("cat", "kitten") == (30.0, 9.0)
    assert minimum_dm("dog", "senior") == (18.0, 5.5)
    assert minimum_dm("dog", "unknown") is None

    codes = condition_codes()
    assert "ckd" in codes
    assert "pregnancy" in codes
    assert len(codes) >= 12


# --- MER: взрослые ---------------------------------------------------------


def test_adult_neutered_dog_factor_and_range() -> None:
    result = compute_energy(NutritionProfileInput("dog", 10.0, neutered=True))
    assert 1.4 <= result.mer_factor <= 1.6
    assert result.kcal_min == pytest.approx(551.0, abs=0.1)
    assert result.kcal_max == pytest.approx(629.8, abs=0.1)
    assert result.kcal_min <= result.mer_kcal <= result.kcal_max
    assert result.water_ml_min == pytest.approx(500.0, abs=0.1)
    assert result.water_ml_max == pytest.approx(600.0, abs=0.1)


def test_adult_intact_dog_factor() -> None:
    result = compute_energy(NutritionProfileInput("dog", 10.0, neutered=False))
    assert 1.6 <= result.mer_factor <= 1.8


def test_low_activity_dog() -> None:
    result = compute_energy(
        NutritionProfileInput("dog", 10.0, neutered=True, activity_level="low")
    )
    assert 1.2 <= result.mer_factor <= 1.4


def test_adult_cat_factor_and_water() -> None:
    result = compute_energy(NutritionProfileInput("cat", 4.0, neutered=True))
    assert result.rer_kcal == pytest.approx(198.0, abs=0.1)
    assert 1.1 <= result.mer_factor <= 1.3
    assert result.water_ml_min == pytest.approx(160.0, abs=0.1)
    assert result.water_ml_max == pytest.approx(240.0, abs=0.1)


def test_low_activity_cat() -> None:
    result = compute_energy(
        NutritionProfileInput("cat", 4.0, neutered=True, activity_level="low")
    )
    assert 1.0 <= result.mer_factor <= 1.2


def test_high_and_working_activity() -> None:
    high = compute_energy(NutritionProfileInput("dog", 10.0, activity_level="high"))
    working = compute_energy(
        NutritionProfileInput("dog", 10.0, neutered=True, activity_level="working")
    )
    assert 1.6 <= high.mer_factor <= 2.0
    assert 2.0 <= working.mer_factor <= 5.0


# --- MER: рост, беременность, лактация ------------------------------------


def test_puppy_young_and_older() -> None:
    young = compute_energy(NutritionProfileInput("dog", 10.0, birth_date=_months_ago(3)))
    older = compute_energy(NutritionProfileInput("dog", 10.0, birth_date=_months_ago(8)))
    assert 2.5 <= young.mer_factor <= 3.0
    assert 1.8 <= older.mer_factor <= 2.0


def test_future_birth_date_does_not_apply_growth() -> None:
    future = date.today() + timedelta(days=30)
    result = compute_energy(
        NutritionProfileInput("dog", 10.0, neutered=True, birth_date=future)
    )
    assert 1.4 <= result.mer_factor <= 1.8
    assert "invalid_birth_date" in result.warnings
    assert result.target_weight_kg is None


def test_pregnancy_factor() -> None:
    result = compute_energy(NutritionProfileInput("cat", 4.0, pregnant=True, neutered=True))
    assert 1.6 <= result.mer_factor <= 2.0
    assert "vet_review_required" in result.warnings


def test_lactation_depends_on_litter_size() -> None:
    small = compute_energy(
        NutritionProfileInput("dog", 10.0, lactating=True, litter_size=1)
    )
    large = compute_energy(
        NutritionProfileInput("dog", 10.0, lactating=True, litter_size=5)
    )
    assert 2.0 <= small.mer_factor <= 3.0
    assert 4.0 <= large.mer_factor <= 5.0
    assert large.mer_kcal > small.mer_kcal


# --- Снижение и набор веса -------------------------------------------------


def test_cat_weight_loss_floor_and_warnings() -> None:
    result = compute_energy(
        NutritionProfileInput(
            "cat",
            5.0,
            neutered=True,
            bcs=8,
            target_weight_kg=3.5,
        )
    )
    assert result.rer_kcal == pytest.approx(rer_kcal(3.5), abs=0.1)
    assert result.kcal_min >= rer_kcal(3.5)
    assert result.mer_kcal >= rer_kcal(3.5)
    assert "cat_weight_loss_risk" in result.warnings
    assert "high_risk_condition" in result.warnings
    assert "vet_review_required" in result.warnings
    assert result.target_weight_kg == 3.5


def test_dog_weight_loss_uses_target_weight() -> None:
    result = compute_energy(
        NutritionProfileInput(
            "dog",
            30.0,
            neutered=True,
            bcs=7,
            target_weight_kg=25.0,
        )
    )
    assert result.rer_kcal == pytest.approx(rer_kcal(25.0), abs=0.1)
    assert result.kcal_min >= rer_kcal(25.0)
    assert 1.0 <= result.mer_factor <= 1.2


def test_underweight_dog_gain() -> None:
    result = compute_energy(
        NutritionProfileInput(
            "dog",
            10.0,
            neutered=True,
            bcs=2,
            target_weight_kg=12.0,
        )
    )
    assert result.rer_kcal == pytest.approx(rer_kcal(12.0), abs=0.1)
    assert 1.2 <= result.mer_factor <= 1.8


# --- Валидация и инварианты ------------------------------------------------


def test_compute_energy_validation() -> None:
    with pytest.raises(ValueError):
        compute_energy(NutritionProfileInput("dog", 0.0))
    with pytest.raises(ValueError):
        compute_energy(NutritionProfileInput("dog", 10.0, bcs=10))
    with pytest.raises(ValueError):
        compute_energy(NutritionProfileInput("dog", 10.0, bcs=0))
    with pytest.raises(ValueError):
        compute_energy(NutritionProfileInput("dog", 10.0, target_weight_kg=0.0))
    with pytest.raises(ValueError):
        compute_energy(NutritionProfileInput("dog", 200.0))


def test_energy_values_are_finite_and_rounded() -> None:
    profiles = (
        NutritionProfileInput("dog", 10.0, neutered=True),
        NutritionProfileInput("cat", 4.0, neutered=True, activity_level="low"),
        NutritionProfileInput(
            "cat", 5.0, bcs=8, target_weight_kg=3.5, neutered=True
        ),
        NutritionProfileInput("dog", 10.0, lactating=True, litter_size=6),
    )
    for profile in profiles:
        result = compute_energy(profile)
        values = (
            result.rer_kcal,
            result.mer_kcal,
            result.mer_factor,
            result.kcal_min,
            result.kcal_max,
            result.water_ml_min,
            result.water_ml_max,
        )
        assert all(math.isfinite(value) for value in values)
        assert result.kcal_min <= result.mer_kcal <= result.kcal_max
        assert round(result.rer_kcal, 1) == result.rer_kcal
        assert round(result.mer_factor, 2) == result.mer_factor


def test_conditions_add_vet_review_warning() -> None:
    result = compute_energy(
        NutritionProfileInput("dog", 10.0, conditions=("ckd",), neutered=True)
    )
    assert "vet_review_required" in result.warnings


# --- BCS и динамика веса ---------------------------------------------------


def test_classify_bcs() -> None:
    assert classify_bcs(1) == "underweight"
    assert classify_bcs(3) == "underweight"
    assert classify_bcs(4) == "ideal"
    assert classify_bcs(5) == "ideal"
    assert classify_bcs(6) == "overweight"
    assert classify_bcs(7) == "overweight"
    assert classify_bcs(8) == "obese"
    assert classify_bcs(9) == "obese"


def test_classify_bcs_validation() -> None:
    with pytest.raises(ValueError):
        classify_bcs(0)
    with pytest.raises(ValueError):
        classify_bcs(10)


def test_safe_weight_loss_rate() -> None:
    dog = safe_weight_loss_rate_kg_per_week(10.0, "dog")
    cat = safe_weight_loss_rate_kg_per_week(4.0, "cat")
    assert dog == pytest.approx((0.1, 0.2), abs=0.01)
    assert cat == pytest.approx((0.02, 0.04), abs=0.005)
    with pytest.raises(ValueError):
        safe_weight_loss_rate_kg_per_week(0.0, "dog")


def test_weeks_to_target() -> None:
    assert weeks_to_target(10.0, 8.0, "dog") == 10
    assert weeks_to_target(5.0, 4.0, "cat") == 20
    assert weeks_to_target(8.0, 8.0, "dog") == 0
    assert weeks_to_target(8.0, 9.0, "dog") == 0
    assert weeks_to_target(0.0, 2.0, "dog") is None
    assert weeks_to_target(5.0, -1.0, "cat") is None
    assert weeks_to_target(float("inf"), 2.0, "dog") is None
