"""Тесты numeric guard домена питания (T-206)."""

from __future__ import annotations

from app.nutrition.guard import (
    GUARD_WARNING,
    GuardViolation,
    apply_guard,
    check_numbers,
    collect_tool_numbers,
)


def _units(violations: tuple[GuardViolation, ...]) -> list[str]:
    return [violation.unit for violation in violations]


def test_collect_tool_numbers_walks_nested_structures() -> None:
    results = [
        {
            "mer_kcal": 400.0,
            "water": {"ml_min": 200, "ml_max": 300},
            "items": [{"grams_per_day": 85.5, "meals_per_day": 2}],
        }
    ]

    numbers = collect_tool_numbers(results)

    assert set(numbers) == {400.0, 200.0, 300.0, 85.5, 2.0}


def test_collect_tool_numbers_skips_ids_version_status_and_bools() -> None:
    results = [
        {
            "id": 10,
            "plan_id": 11,
            "patient_id": 12,
            "version": 3,
            "status": 1,
            "vet_review_required": True,
            "kcal_min": 300.0,
        }
    ]

    assert collect_tool_numbers(results) == (300.0,)


def test_number_from_tool_result_passes() -> None:
    violations = check_numbers("Собаке нужно 400 ккал в сутки.", [400.0])

    assert violations == ()


def test_invented_number_is_flagged() -> None:
    violations = check_numbers("Собаке нужно 1200 ккал в сутки.", [400.0])

    assert len(violations) == 1
    assert violations[0].value == 1200.0
    assert violations[0].unit == "ккал"
    assert violations[0].reason == "unsupported_number"


def test_number_within_tolerance_passes() -> None:
    assert check_numbers("Ориентир 850 ккал.", [849.7]) == ()
    assert check_numbers("Ориентир 850 ккал.", [800.0]) != ()


def test_comma_decimal_is_supported() -> None:
    assert check_numbers("Порция 120,5 г.", [120.5]) == ()


def test_thousand_separator_with_space_is_supported() -> None:
    assert check_numbers("Норма 1 200 ккал.", [1200.0]) == ()


def test_grams_milliliters_and_kilograms() -> None:
    assert check_numbers("85 г, 200 мл, 5 кг.", [85.0, 200.0, 5.0]) == ()


def test_small_integer_meals_are_ignored() -> None:
    assert check_numbers("Кормите 3 раза в день, 4 приёма максимум.", []) == ()


def test_calcium_phosphorus_ratio_is_ignored() -> None:
    # Число 1,5 с единицей попадает в разрешённый диапазон Ca:P 1.0–2.0.
    assert check_numbers("Соотношение около 1,5 г на порцию.", []) == ()


def test_percent_values_are_ignored() -> None:
    assert check_numbers("Белок 26 %, жир 12,5 %.", []) == ()


def test_numbers_without_units_are_not_checked() -> None:
    assert check_numbers("Собаке 10 лет, BCS 6, кормите 2 раза.", []) == ()


def test_no_tool_results_marks_number_as_unsupported() -> None:
    violations = check_numbers("Нужно 900 ккал.", [])

    assert _units(violations) == ["ккал"]


def test_empty_text_has_no_violations() -> None:
    assert check_numbers("", []) == ()


def test_apply_guard_appends_warning_when_number_is_unsupported() -> None:
    result = apply_guard("Собаке нужно 1200 ккал.", [{"mer_kcal": 400.0}])

    assert result.applied is True
    assert result.text.endswith(GUARD_WARNING)
    assert "1200 ккал" in result.text
    assert len(result.violations) == 1


def test_apply_guard_keeps_supported_answer_unchanged() -> None:
    text = "Собаке нужно 400 ккал."
    result = apply_guard(text, [{"mer_kcal": 400.0}])

    assert result.text == text
    assert result.violations == ()
    assert result.applied is False


def test_apply_guard_without_tool_results_does_not_modify_text() -> None:
    text = "Собаке нужно 900 ккал."
    result = apply_guard(text, [])

    assert result.text == text
    assert result.applied is False
    assert len(result.violations) == 1


def test_apply_guard_is_idempotent() -> None:
    first = apply_guard("Нужно 900 ккал.", [{"mer_kcal": 400.0}])
    second = apply_guard(first.text, [{"mer_kcal": 400.0}])

    assert second.text == first.text
    assert second.text.count(GUARD_WARNING) == 1
    assert second.applied is False


def test_empty_text_with_tool_results_is_unchanged() -> None:
    result = apply_guard("", [{"mer_kcal": 400.0}])

    assert result.text == ""
    assert result.violations == ()
    assert result.applied is False


def test_multiple_unsupported_numbers_are_collected() -> None:
    text = "Нужно 900 ккал и 300 г корма."
    violations = check_numbers(text, collect_tool_numbers([{"mer_kcal": 400.0}]))

    assert [item.value for item in violations] == [900.0, 300.0]
    assert _units(violations) == ["ккал", "г"]


def test_uppercase_units_are_recognized() -> None:
    violations = check_numbers("Нужно 900 ККАЛ.", [400.0])

    assert len(violations) == 1
    assert violations[0].unit == "ккал"
