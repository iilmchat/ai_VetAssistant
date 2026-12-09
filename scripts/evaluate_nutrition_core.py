#!/usr/bin/env python
"""Офлайн-оценка детерминированного ядра питания без pytest (T-198).

Скрипт прогоняет те же проверки, что и ``tests/test_nutrition_golden.py``:

* 30 golden-кейсов из ``tests/fixtures/nutrition/golden_cases.json`` —
  энергия, разбор корма, сборка плана и safety;
* 100 случайных профилей и 50 случайных кормов (seed 42);
* негативные сценарии валидации.

Возраст в ядре считается от ``date.today()``, поэтому на время прогона
``date`` в ``energy``/``requirements`` подменяется на 2026-12-09: отчёт
воспроизводим независимо от даты запуска.

Примеры::

    python scripts/evaluate_nutrition_core.py
    python scripts/evaluate_nutrition_core.py --verbose \\
        --report data/nutrition_core_report.json
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from loguru import logger

from app.nutrition import energy as energy_module
from app.nutrition import requirements as requirements_module
from app.nutrition.energy import (
    Activity,
    NutritionProfileInput,
    Species,
    compute_energy,
    rer_kcal,
)
from app.nutrition.food_math import GuaranteedAnalysis, analyze_food, to_dry_matter
from app.nutrition.planner import PlanBuildError, PlanDraft, PlanFood, build_plan
from app.nutrition.requirements import life_stage, minimum_dm
from app.nutrition.safety import evaluate_safety

_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURES = _REPO_ROOT / "tests" / "fixtures" / "nutrition" / "golden_cases.json"
DEFAULT_REPORT = _REPO_ROOT / "data" / "nutrition_core_report.json"
TODAY = date(2026, 12, 9)
_TIME_PATTERN = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")

JsonCase = dict[str, Any]


class _FrozenDate(date):
    """``date`` с фиксированным ``today()`` для воспроизводимых отчётов."""

    @classmethod
    def today(cls) -> _FrozenDate:
        return cls(TODAY.year, TODAY.month, TODAY.day)


@contextmanager
def _frozen_today() -> Iterator[None]:
    """Заморозить «сегодня» в модулях, которые считают возраст."""
    with (
        patch.object(energy_module, "date", _FrozenDate),
        patch.object(requirements_module, "date", _FrozenDate),
    ):
        yield


@dataclass(frozen=True)
class Check:
    """Результат одной проверки."""

    case_id: str
    check: str
    ok: bool
    detail: str = ""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _approx(actual: float, expected: float, tolerance: float) -> None:
    _require(
        math.isfinite(actual) and abs(actual - expected) <= tolerance,
        f"{actual!r} != {expected!r} (tolerance {tolerance})",
    )


def _load_cases(path: Path) -> list[JsonCase]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    _require(isinstance(raw, list), f"{path}: ожидается JSON-массив кейсов")
    return cast(list[JsonCase], raw)


def _profile(case: JsonCase) -> NutritionProfileInput:
    birth_raw = case["birth_date"]
    return NutritionProfileInput(
        species=case["species"],
        weight_kg=float(case["weight_kg"]),
        birth_date=date.fromisoformat(birth_raw) if birth_raw is not None else None,
        neutered=bool(case["neutered"]),
        activity_level=case["activity_level"],
        bcs=case["bcs"],
        target_weight_kg=case["target_weight_kg"],
        conditions=tuple(case["conditions"]),
        pregnant=bool(case["pregnant"]),
        lactating=bool(case["lactating"]),
        litter_size=case["litter_size"],
    )


def _food(case: JsonCase, *, food_id: int = 1) -> PlanFood:
    raw = case["food"]
    return PlanFood(
        id=food_id,
        brand="Golden",
        product_name=case["id"],
        species=raw["species"],
        life_stage=raw["life_stage"],
        is_complete=raw["is_complete"],
        kcal_me_per_kg=raw["kcal_me_per_kg"],
        guaranteed_analysis={
            key: raw[key]
            for key in (
                "protein",
                "fat",
                "fiber",
                "ash",
                "moisture",
                "calcium",
                "phosphorus",
            )
        },
        ingredients="курица, рис",
    )


def _analysis(case: JsonCase) -> GuaranteedAnalysis:
    raw = case["food"]
    return GuaranteedAnalysis(
        protein=raw["protein"],
        fat=raw["fat"],
        fiber=raw["fiber"],
        ash=raw["ash"],
        moisture=raw["moisture"],
        calcium=raw["calcium"],
        phosphorus=raw["phosphorus"],
        kcal_me_per_kg=raw["kcal_me_per_kg"],
    )


def _plan(case: JsonCase) -> PlanDraft:
    return build_plan(
        profile=_profile(case),
        patient_species=case["species"],
        food=_food(case),
        meals_per_day=case["meals_per_day"],
    )


def _check_energy(case: JsonCase) -> None:
    expect = case["expect"]
    target = compute_energy(_profile(case))
    _approx(target.rer_kcal, float(expect["rer_kcal"]), 0.2)
    _require(
        expect["mer_factor_min"] <= target.mer_factor <= expect["mer_factor_max"],
        f"mer_factor {target.mer_factor} вне диапазона",
    )
    _approx(target.kcal_min, float(expect["kcal_min_min"]), 0.2)
    _approx(target.kcal_max, float(expect["kcal_max_max"]), 0.2)
    _require(target.kcal_min <= target.mer_kcal <= target.kcal_max, "MER вне диапазона")
    for warning in expect["warnings_contains"]:
        _require(warning in target.warnings, f"нет предупреждения {warning!r}")
    numeric = (
        target.rer_kcal,
        target.mer_kcal,
        target.mer_factor,
        target.kcal_min,
        target.kcal_max,
        target.water_ml_min,
        target.water_ml_max,
    )
    _require(all(math.isfinite(value) for value in numeric), "NaN/inf в энергии")
    _require(target.rer_kcal > 0, "RER должен быть > 0")
    _require(target.water_ml_min > 0, "вода должна быть > 0")
    _require(target.water_ml_max >= target.water_ml_min, "вода min > max")


def _check_food(case: JsonCase) -> None:
    raw = case["food"]
    stage = life_stage(_profile(case))
    result = analyze_food(_analysis(case), species=case["species"], life_stage=stage)

    if raw["kcal_me_per_kg"] is not None:
        _approx(
            cast(float, result.kcal_per_100g),
            float(raw["kcal_me_per_kg"]) / 10.0,
            0.05,
        )
        _require(result.estimated_me is False, "калорийность с упаковки не должна быть оценкой")
    elif raw["protein"] is not None and raw["fat"] is not None:
        carbs = max(
            100.0
            - raw["protein"]
            - raw["fat"]
            - (raw["fiber"] or 0.0)
            - (raw["ash"] or 0.0)
            - (raw["moisture"] or 0.0),
            0.0,
        )
        expected = 3.5 * raw["protein"] + 8.5 * raw["fat"] + 3.5 * carbs
        _approx(cast(float, result.kcal_per_100g), expected, 0.1)
        _require(result.estimated_me is True, "Atwater-оценка должна быть помечена")
    else:
        _require(result.kcal_per_100g is None, "ожидалась невозможность оценки ккал")
        _require("missing_calories" in result.errors, "нет ошибки missing_calories")

    if result.kcal_per_100g is not None:
        _require(math.isfinite(result.kcal_per_100g), "NaN/inf ккал")
        _require(result.kcal_per_100g >= 0, "отрицательная ккал")
    for value in result.dry_matter.values():
        _require(math.isfinite(value), "NaN/inf DM")
        _require(0.0 <= value <= 100.0, f"DM вне 0..100: {value}")
    if raw["protein"] is not None:
        _approx(
            cast(float, result.dry_matter.get("protein")),
            cast(float, to_dry_matter(raw["protein"], raw["moisture"])),
            0.01,
        )
    if result.carbs_dm_percent is not None:
        _require(result.carbs_dm_percent >= -0.1, "углеводы ниже -0.1")

    minimum = minimum_dm(case["species"], stage)
    protein_dm = result.dry_matter.get("protein")
    fat_dm = result.dry_matter.get("fat")
    if protein_dm is None or fat_dm is None or minimum is None:
        _require(result.is_complete_hint is None, "is_complete_hint должен быть None")
    else:
        expected_hint = protein_dm >= minimum[0] and fat_dm >= minimum[1]
        _require(result.is_complete_hint is expected_hint, "is_complete_hint не совпал")


def _check_plan(case: JsonCase) -> None:
    expect = case["expect"]
    if expect["plan_error"] is not None:
        try:
            _plan(case)
        except PlanBuildError as exc:
            _require(exc.code == expect["plan_error"], f"код ошибки {exc.code!r}")
            return
        raise AssertionError(f"ожидалась PlanBuildError {expect['plan_error']!r}")

    draft = _plan(case)
    _require(bool(draft.items), "план без позиций")
    for item in draft.items:
        _require(math.isfinite(item.grams_per_day) and item.grams_per_day > 0, "граммы <= 0")
        _require(math.isfinite(item.kcal_per_day) and item.kcal_per_day > 0, "ккал <= 0")
        _require(item.meals_per_day == case["meals_per_day"], "число приёмов не совпало")
        _require(len(item.schedule) == case["meals_per_day"], "длина графика не совпала")
        _require(len(set(item.schedule)) == len(item.schedule), "дубли времени")
        _require(
            all(_TIME_PATTERN.match(value) for value in item.schedule),
            "время не в формате HH:MM",
        )
    total = sum(item.kcal_per_day for item in draft.items)
    _require(
        abs(total - draft.energy.mer_kcal) <= draft.energy.mer_kcal * 0.05,
        f"сумма плана {total} отличается от {draft.energy.mer_kcal} более чем на 5 %",
    )
    for flag in expect["plan_flags_contains"]:
        _require(flag in draft.safety_flags, f"нет флага {flag!r}")
    _require(len(set(draft.safety_flags)) == len(draft.safety_flags), "дубли флагов")
    if expect["plan_vet_review_required"] is not None:
        _require(
            draft.vet_review_required is expect["plan_vet_review_required"],
            "vet_review_required не совпал",
        )
    if case["food"]["is_complete"] is False:
        _require("not_complete_food" in draft.safety_flags, "нет not_complete_food")
    if case["food"]["kcal_me_per_kg"] is None:
        _require(draft.items[0].notes is not None, "нет пометки об оценке ккал")
    _require(bool(draft.explanation), "пустое объяснение")
    _require(bool(draft.sources), "пустые источники")
    _require(draft == _plan(case), "результат недетерминирован")


def _check_safety(case: JsonCase) -> None:
    expect = case["expect"]
    report = evaluate_safety(text=case["safety_text"], species=case["species"])
    _require(report.emergency is expect["safety_emergency"], "emergency не совпал")
    _require(report.vet_review_required is True, "ожидался vet_review_required")
    for code in expect["safety_codes_contains"]:
        _require(code in report.codes, f"нет safety-кода {code!r}")
    rule_ids = {finding.rule_id for finding in report.findings}
    for rule_id in expect["safety_rule_ids_contains"]:
        _require(rule_id in rule_ids, f"нет правила {rule_id!r}")
    for finding in report.findings:
        text = f"{finding.title_ru} {finding.message_ru} {finding.action_ru}"
        _require(
            not any(character.isdigit() for character in text),
            f"в safety-тексте есть числа: {finding.rule_id}",
        )


def _run(
    results: list[Check],
    case_id: str,
    check: str,
    function: Any,
    *args: object,
) -> None:
    """Выполнить проверку и записать результат, не прерывая прогон."""
    try:
        function(*args)
    except Exception as exc:  # отчёт должен пережить любую ошибку кейса
        detail = f"{type(exc).__name__}: {exc}"
        results.append(Check(case_id=case_id, check=check, ok=False, detail=detail))
        logger.error("{}/{}: {}", case_id, check, detail)
    else:
        results.append(Check(case_id=case_id, check=check, ok=True))
        logger.debug("{}/{}: OK", case_id, check)


def _check_random_profiles(results: list[Check], count: int = 100) -> None:
    rng = random.Random(42)
    for index in range(count):
        case_id = f"property-profile-{index}"
        try:
            profile = _random_profile(rng)
            target = compute_energy(profile)
            _require(target.rer_kcal > 0, "RER <= 0")
            _require(target.kcal_min <= target.kcal_max, "kcal_min > kcal_max")
            _require(target.water_ml_min > 0, "вода <= 0")
            _require(math.isfinite(target.mer_kcal), "MER не конечен")
            draft = build_plan(
                profile=profile,
                patient_species=profile.species,
                food=PlanFood(
                    id=1,
                    brand="Property",
                    product_name="Balanced",
                    species=profile.species,
                    life_stage="all",
                    is_complete=True,
                    kcal_me_per_kg=3500.0,
                    guaranteed_analysis={},
                    ingredients="курица, рис",
                ),
            )
            grams = sum(item.grams_per_day for item in draft.items)
            _require(math.isfinite(grams) and grams > 0, "граммы <= 0")
            total = sum(item.kcal_per_day for item in draft.items)
            _require(
                abs(total - draft.energy.mer_kcal) <= draft.energy.mer_kcal * 0.05,
                "сумма плана отличается более чем на 5 %",
            )
            _require(
                len(draft.items[0].schedule) == draft.items[0].meals_per_day,
                "длина графика не совпала",
            )
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            results.append(Check(case_id, "property-profile", False, detail))
            logger.error("{}: {}", case_id, detail)
        else:
            results.append(Check(case_id, "property-profile", True))


def _random_profile(rng: random.Random) -> NutritionProfileInput:
    species = cast(Species, rng.choice(["dog", "cat"]))
    weight = round(rng.uniform(0.8, 60.0), 2)
    months = rng.randint(1, 180)
    birth = TODAY - timedelta(days=months * 30 + rng.randint(0, 29))
    bcs = rng.choice([None, 1, 2, 3, 4, 5, 6, 7, 8, 9])
    target: float | None = None
    if rng.random() < 0.5:
        target = round(weight * rng.uniform(0.6, 1.2), 2)
        if target >= 200:
            target = 199.0
    lactating = rng.random() < 0.1
    pregnant = not lactating and rng.random() < 0.1
    return NutritionProfileInput(
        species=species,
        weight_kg=weight,
        birth_date=birth,
        neutered=rng.random() < 0.6,
        activity_level=cast(Activity, rng.choice(["low", "moderate", "high"])),
        bcs=bcs,
        target_weight_kg=target,
        conditions=tuple(rng.sample(["ckd", "diabetes", "growth"], k=rng.randint(0, 2))),
        pregnant=pregnant,
        lactating=lactating,
        litter_size=rng.randint(1, 8) if lactating else None,
    )


def _check_random_foods(results: list[Check], count: int = 50) -> None:
    rng = random.Random(42)
    for index in range(count):
        case_id = f"property-food-{index}"
        try:
            moisture = round(rng.uniform(5.0, 50.0), 1)
            remaining = 100.0 - moisture
            analysis = GuaranteedAnalysis(
                protein=round(rng.uniform(2.0, remaining * 0.4), 1),
                fat=round(rng.uniform(1.0, remaining * 0.3), 1),
                fiber=round(rng.uniform(0.0, remaining * 0.15), 1),
                ash=round(rng.uniform(0.0, remaining * 0.15), 1),
                moisture=moisture,
            )
            species = rng.choice(["dog", "cat"])
            stage = "puppy" if species == "dog" else "kitten"
            result = analyze_food(analysis, species=species, life_stage=stage)
            _require(result.kcal_per_100g is not None, "ккал не рассчитана")
            assert result.kcal_per_100g is not None  # для mypy
            _require(math.isfinite(result.kcal_per_100g), "NaN/inf ккал")
            _require(result.kcal_per_100g >= 0, "отрицательная ккал")
            for value in result.dry_matter.values():
                _require(0.0 <= value <= 100.0, f"DM вне 0..100: {value}")
            if result.carbs_dm_percent is not None:
                _require(result.carbs_dm_percent >= -0.1, "углеводы ниже -0.1")
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            results.append(Check(case_id, "property-food", False, detail))
            logger.error("{}: {}", case_id, detail)
        else:
            results.append(Check(case_id, "property-food", True))


def _check_negative(results: list[Check]) -> None:
    valid_case: JsonCase = {
        "id": "negative",
        "species": "dog",
        "weight_kg": 10.0,
        "birth_date": "2021-01-01",
        "neutered": True,
        "activity_level": "moderate",
        "bcs": 5,
        "target_weight_kg": None,
        "conditions": [],
        "pregnant": False,
        "lactating": False,
        "litter_size": None,
        "meals_per_day": 2,
        "food": {
            "kcal_me_per_kg": 3500.0,
            "protein": 25.0,
            "fat": 15.0,
            "fiber": 3.0,
            "ash": 7.0,
            "moisture": 10.0,
            "calcium": 1.2,
            "phosphorus": 0.9,
            "species": "dog",
            "life_stage": "adult",
            "is_complete": True,
        },
    }

    def expect_value_error(call: Any) -> None:
        try:
            call()
        except ValueError:
            return
        raise AssertionError("ожидалась ValueError")

    checks: tuple[tuple[str, Any], ...] = (
        (
            "negative-weight-0",
            lambda: expect_value_error(
                lambda: compute_energy(NutritionProfileInput("dog", 0.0))
            ),
        ),
        (
            "negative-weight-200",
            lambda: expect_value_error(
                lambda: compute_energy(NutritionProfileInput("dog", 200.0))
            ),
        ),
        (
            "negative-bcs-0",
            lambda: expect_value_error(
                lambda: compute_energy(NutritionProfileInput("dog", 10.0, bcs=0))
            ),
        ),
        (
            "negative-bcs-10",
            lambda: expect_value_error(
                lambda: compute_energy(NutritionProfileInput("dog", 10.0, bcs=10))
            ),
        ),
        (
            "negative-target-0",
            lambda: expect_value_error(
                lambda: compute_energy(
                    NutritionProfileInput("dog", 10.0, target_weight_kg=0.0)
                )
            ),
        ),
        ("negative-rer-0", lambda: expect_value_error(lambda: rer_kcal(0.0))),
        (
            "negative-meals-0",
            lambda: expect_value_error(
                lambda: build_plan(
                    profile=_profile(valid_case),
                    patient_species="dog",
                    food=_food(valid_case),
                    meals_per_day=0,
                )
            ),
        ),
        (
            "negative-meals-7",
            lambda: expect_value_error(
                lambda: build_plan(
                    profile=_profile(valid_case),
                    patient_species="dog",
                    food=_food(valid_case),
                    meals_per_day=7,
                )
            ),
        ),
        (
            "negative-missing-calories",
            lambda: _expect_plan_error(valid_case, "missing_calories"),
        ),
        (
            "negative-species-mismatch",
            lambda: _expect_plan_error(valid_case, "species_mismatch", food_species="cat"),
        ),
    )
    for case_id, call in checks:
        _run(results, case_id, "negative", call)


def _expect_plan_error(case: JsonCase, code: str, *, food_species: str | None = None) -> None:
    food = _food(case)
    if food_species is not None:
        food = PlanFood(
            id=food.id,
            brand=food.brand,
            product_name=food.product_name,
            species=food_species,
            life_stage=food.life_stage,
            is_complete=food.is_complete,
            kcal_me_per_kg=food.kcal_me_per_kg,
            guaranteed_analysis=food.guaranteed_analysis,
            ingredients=food.ingredients,
        )
    elif code == "missing_calories":
        food = PlanFood(
            id=food.id,
            brand=food.brand,
            product_name=food.product_name,
            species=food.species,
            life_stage=food.life_stage,
            is_complete=food.is_complete,
            kcal_me_per_kg=None,
            guaranteed_analysis={},
            ingredients=food.ingredients,
        )
    try:
        build_plan(
            profile=_profile(case),
            patient_species=case["species"],
            food=food,
            meals_per_day=case["meals_per_day"],
        )
    except PlanBuildError as exc:
        _require(exc.code == code, f"код {exc.code!r} != {code!r}")
    else:
        raise AssertionError(f"ожидалась PlanBuildError {code!r}")


def _coverage(cases: list[JsonCase]) -> dict[str, Any]:
    conditions = sorted({condition for case in cases for condition in case["conditions"]})
    return {
        "total_cases": len(cases),
        "dog_cases": sum(1 for case in cases if case["species"] == "dog"),
        "cat_cases": sum(1 for case in cases if case["species"] == "cat"),
        "with_food": sum(1 for case in cases if case["food"] is not None),
        "without_food": sum(1 for case in cases if case["food"] is None),
        "with_safety_text": sum(1 for case in cases if case.get("safety_text")),
        "plan_errors": sum(
            1 for case in cases if case["expect"]["plan_error"] is not None
        ),
        "conditions": conditions,
        "activities": sorted({case["activity_level"] for case in cases}),
        "life_stages": sorted(
            {life_stage(_profile(case)) for case in cases}
        ),
        "emergency_cases": sum(
            1 for case in cases if case["expect"]["safety_emergency"]
        ),
    }


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Офлайн-оценка детерминированного ядра питания (T-198).",
    )
    parser.add_argument(
        "--fixtures",
        type=Path,
        default=DEFAULT_FIXTURES,
        help=f"путь к golden-кейсам (по умолчанию {DEFAULT_FIXTURES})",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=DEFAULT_REPORT,
        help=f"путь к JSON-отчёту (по умолчанию {DEFAULT_REPORT})",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="логировать каждую пройденную проверку",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    logger.remove()
    logger.add(sys.stderr, level="DEBUG" if args.verbose else "INFO")

    fixtures: Path = args.fixtures
    report_path: Path = args.report
    if not fixtures.is_file():
        logger.error("Файл кейсов не найден: {}", fixtures)
        return 1

    with _frozen_today():
        cases = _load_cases(fixtures)
        results: list[Check] = []
        for case in cases:
            case_id = case["id"]
            _run(results, case_id, "energy", _check_energy, case)
            if case["food"] is not None:
                _run(results, case_id, "food", _check_food, case)
                _run(results, case_id, "plan", _check_plan, case)
            if case.get("safety_text"):
                _run(results, case_id, "safety", _check_safety, case)
        _check_random_profiles(results)
        _check_random_foods(results)
        _check_negative(results)
        coverage = _coverage(cases)

    passed = sum(1 for result in results if result.ok)
    failed = len(results) - passed
    summary = {"total": len(results), "passed": passed, "failed": failed}
    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "fixtures": str(fixtures),
        "frozen_today": TODAY.isoformat(),
        "coverage": coverage,
        "summary": summary,
        "checks": [asdict(result) for result in results],
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    logger.info(
        "Golden cases: {}; checks: {} passed, {} failed; report: {}",
        coverage["total_cases"],
        passed,
        failed,
        report_path,
    )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
