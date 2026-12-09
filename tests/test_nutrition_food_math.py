"""Тесты математики корма: DM, углеводы, Atwater, Ca:P, порции (T-194)."""

from __future__ import annotations

import math

import pytest

from app.nutrition.food_math import (
    GuaranteedAnalysis,
    analyze_food,
    carbs_by_difference_dm,
    estimate_kcal_per_100g,
    grams_per_day,
    to_dry_matter,
)

# --- Сухое вещество --------------------------------------------------------


def test_dry_matter_wet_food() -> None:
    assert to_dry_matter(10.0, 78.0) == pytest.approx(45.45, abs=0.01)


def test_dry_matter_dry_food() -> None:
    assert to_dry_matter(25.0, 10.0) == pytest.approx(27.78, abs=0.01)


def test_dry_matter_missing_or_invalid_moisture() -> None:
    assert to_dry_matter(None, 10.0) is None
    assert to_dry_matter(10.0, None) is None
    assert to_dry_matter(10.0, 100.0) is None
    assert to_dry_matter(10.0, -1.0) is None
    assert to_dry_matter(0.0, 10.0) == 0.0


# --- Углеводы и Atwater ----------------------------------------------------


def test_carbs_by_difference_on_dry_matter() -> None:
    analysis = GuaranteedAnalysis(protein=25, fat=15, fiber=3, ash=7, moisture=10)
    # 100 - 27.78 - 16.67 - 3.33 - 7.78 = 44.44 % DM
    assert carbs_by_difference_dm(analysis) == pytest.approx(44.4, abs=0.05)


def test_carbs_missing_component_returns_none() -> None:
    assert carbs_by_difference_dm(GuaranteedAnalysis(protein=25, fat=15)) is None


def test_carbs_can_be_negative_for_conflicting_label() -> None:
    analysis = GuaranteedAnalysis(protein=30, fat=20, fiber=10, ash=10, moisture=40)
    carbs = carbs_by_difference_dm(analysis)
    assert carbs is not None
    assert carbs < 0


def test_estimate_kcal_modified_atwater() -> None:
    # as-fed углеводы: 100 - 25 - 15 - 3 - 7 - 10 = 40
    # 3.5*25 + 8.5*15 + 3.5*40 = 355.0 ккал/100 г
    analysis = GuaranteedAnalysis(protein=25, fat=15, fiber=3, ash=7, moisture=10)
    kcal, estimated = estimate_kcal_per_100g(analysis)
    assert kcal == pytest.approx(355.0, abs=0.1)
    assert estimated is True


def test_estimate_kcal_prefers_declared_me() -> None:
    analysis = GuaranteedAnalysis(
        protein=25, fat=15, fiber=3, ash=7, moisture=10, kcal_me_per_kg=3500
    )
    kcal, estimated = estimate_kcal_per_100g(analysis)
    assert kcal == pytest.approx(350.0, abs=0.1)
    assert estimated is False


def test_estimate_kcal_missing_protein() -> None:
    assert estimate_kcal_per_100g(GuaranteedAnalysis(fat=10)) == (None, False)


# --- analyze_food ----------------------------------------------------------


def test_analyze_wet_food_is_complete() -> None:
    analysis = GuaranteedAnalysis(protein=10, fat=5, fiber=1, ash=2, moisture=78)
    result = analyze_food(analysis, species="cat", life_stage="adult")
    assert result.dry_matter["protein"] == pytest.approx(45.45, abs=0.01)
    assert result.dry_matter["fat"] == pytest.approx(22.73, abs=0.01)
    assert result.carbs_dm_percent is not None
    assert result.kcal_per_100g == pytest.approx(91.5, abs=0.1)
    assert result.estimated_me is True
    assert result.is_complete_hint is True
    assert result.warnings == ()
    assert result.errors == ()


def test_analyze_dry_food_complete_hint() -> None:
    analysis = GuaranteedAnalysis(protein=25, fat=15, fiber=3, ash=7, moisture=10)
    result = analyze_food(analysis, species="dog", life_stage="adult")
    assert result.is_complete_hint is True
    assert result.carbs_dm_percent == pytest.approx(44.4, abs=0.05)
    # Сумма пяти компонентов = 60 % < 70 %, поэтому этикетка неполная.
    assert "incomplete_analysis" in result.warnings


def test_analyze_low_protein_is_not_complete() -> None:
    analysis = GuaranteedAnalysis(protein=10, fat=5, moisture=10)
    result = analyze_food(analysis, species="dog", life_stage="adult")
    assert result.is_complete_hint is False


def test_analyze_unknown_life_stage_gives_no_hint() -> None:
    analysis = GuaranteedAnalysis(protein=25, fat=15, fiber=3, ash=7, moisture=10)
    result = analyze_food(analysis, species="dog", life_stage="unknown")
    assert result.is_complete_hint is None


def test_analyze_conflicting_label_sum() -> None:
    analysis = GuaranteedAnalysis(protein=30, fat=20, fiber=10, ash=10, moisture=40)
    result = analyze_food(analysis, species="dog", life_stage="adult")
    assert "conflicting_label" in result.warnings
    assert "conflicting_label" in result.errors
    assert result.carbs_dm_percent is None
    # Углеводы as-fed не могут быть отрицательными — зажимаем в 0.
    assert result.kcal_per_100g == pytest.approx(275.0, abs=0.1)


def test_analyze_incomplete_analysis() -> None:
    analysis = GuaranteedAnalysis(protein=5, fat=2, moisture=10)
    result = analyze_food(analysis, species="dog", life_stage="adult")
    assert "incomplete_analysis" in result.warnings
    assert result.is_complete_hint is False


def test_analyze_ca_p_ratio_warning() -> None:
    analysis = GuaranteedAnalysis(
        protein=25, fat=15, fiber=3, ash=7, moisture=10, calcium=3, phosphorus=1
    )
    result = analyze_food(analysis, species="dog", life_stage="adult")
    assert "ca_p_ratio" in result.warnings


def test_analyze_ca_p_ratio_ok() -> None:
    analysis = GuaranteedAnalysis(
        protein=25, fat=15, fiber=3, ash=7, moisture=10, calcium=1.2, phosphorus=1
    )
    result = analyze_food(analysis, species="dog", life_stage="adult")
    assert "ca_p_ratio" not in result.warnings


def test_analyze_invalid_moisture() -> None:
    analysis = GuaranteedAnalysis(protein=10, fat=5, moisture=100)
    result = analyze_food(analysis, species="cat", life_stage="adult")
    assert "invalid_moisture" in result.errors
    assert result.dry_matter == {}


def test_analyze_missing_calories_error() -> None:
    analysis = GuaranteedAnalysis(fat=10)
    result = analyze_food(analysis, species="dog", life_stage="adult")
    assert result.kcal_per_100g is None
    assert "missing_calories" in result.errors


def test_analyze_declared_me_not_estimated() -> None:
    analysis = GuaranteedAnalysis(
        protein=25, fat=15, fiber=3, ash=7, moisture=10, kcal_me_per_kg=3500
    )
    result = analyze_food(analysis, species="dog", life_stage="adult")
    assert result.kcal_per_100g == pytest.approx(350.0, abs=0.1)
    assert result.estimated_me is False


# --- Порции ----------------------------------------------------------------


def test_grams_per_day() -> None:
    assert grams_per_day(350.0, 350.0) == pytest.approx(100.0, abs=0.01)
    assert grams_per_day(100.0, 500.0) == pytest.approx(20.0, abs=0.01)


def test_grams_per_day_validation() -> None:
    with pytest.raises(ValueError):
        grams_per_day(0.0, 350.0)
    with pytest.raises(ValueError):
        grams_per_day(350.0, 0.0)
    with pytest.raises(ValueError):
        grams_per_day(-10.0, 350.0)
    with pytest.raises(ValueError):
        grams_per_day(350.0, -1.0)
    with pytest.raises(ValueError):
        grams_per_day(float("inf"), 350.0)


def test_analyze_result_has_no_nan_or_inf() -> None:
    analysis = GuaranteedAnalysis(
        protein=25,
        fat=15,
        fiber=3,
        ash=7,
        moisture=10,
        calcium=1.2,
        phosphorus=1.0,
        kcal_me_per_kg=3500,
    )
    result = analyze_food(analysis, species="dog", life_stage="adult")
    assert all(math.isfinite(value) for value in result.dry_matter.values())
    assert result.kcal_per_100g is not None
    assert math.isfinite(result.kcal_per_100g)
    assert result.carbs_dm_percent is not None
    assert math.isfinite(result.carbs_dm_percent)
