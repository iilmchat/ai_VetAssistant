"""Golden-набор и инвариантные тесты детерминированного ядра питания (T-198).

Тесты фиксируют ожидаемые диапазоны RER/MER, предупреждения, разбор корма,
сборку плана и safety-находки для 30 эталонных кейсов
(``tests/fixtures/nutrition/golden_cases.json``).

Возраст в ядре считается от ``date.today()``, поэтому тест подменяет
``date`` в ``energy``/``requirements`` на замороженную дату 2026-12-09:
эталонные даты рождения и ожидания не «плывут» со временем.
"""

from __future__ import annotations

import json
import math
import random
import re
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.nutrition import energy as energy_module
from app.nutrition import requirements as requirements_module
from app.nutrition.energy import NutritionProfileInput, compute_energy, rer_kcal
from app.nutrition.food_math import (
    GuaranteedAnalysis,
    analyze_food,
    to_dry_matter,
)
from app.nutrition.planner import (
    PlanBuildError,
    PlanDraft,
    PlanFood,
    build_plan,
)
from app.nutrition.requirements import life_stage, minimum_dm
from app.nutrition.safety import evaluate_safety

FIXTURES_PATH = Path(__file__).parent / "fixtures" / "nutrition" / "golden_cases.json"
TODAY = date(2026, 12, 9)
TIME_PATTERN = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")

JsonCase = dict[str, Any]


def _load_cases() -> list[JsonCase]:
    data = json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, list)
    return data


CASES: list[JsonCase] = _load_cases()
CASE_IDS = [case["id"] for case in CASES]
FOOD_CASES = [case for case in CASES if case["food"] is not None]
SAFETY_CASES = [case for case in CASES if case.get("safety_text")]


class _FrozenDate(date):
    """``date``, у которого ``today()`` всегда возвращает 2026-12-09."""

    @classmethod
    def today(cls) -> date:
        return TODAY


@pytest.fixture(autouse=True)
def _freeze_today(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Заморозить «сегодня» для возраста и life stage."""
    monkeypatch.setattr(energy_module, "date", _FrozenDate)
    monkeypatch.setattr(requirements_module, "date", _FrozenDate)
    yield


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


# --- Golden: энергия --------------------------------------------------------


@pytest.mark.parametrize("case", CASES, ids=CASE_IDS)
def test_golden_energy(case: JsonCase) -> None:
    expect = case["expect"]
    target = compute_energy(_profile(case))

    assert target.rer_kcal == pytest.approx(expect["rer_kcal"], abs=0.2)
    assert expect["mer_factor_min"] <= target.mer_factor <= expect["mer_factor_max"]
    assert target.kcal_min == pytest.approx(expect["kcal_min_min"], abs=0.2)
    assert target.kcal_max == pytest.approx(expect["kcal_max_max"], abs=0.2)
    assert target.kcal_min <= target.mer_kcal <= target.kcal_max

    for warning in expect["warnings_contains"]:
        assert warning in target.warnings

    numeric = (
        target.rer_kcal,
        target.mer_kcal,
        target.mer_factor,
        target.kcal_min,
        target.kcal_max,
        target.water_ml_min,
        target.water_ml_max,
    )
    assert all(math.isfinite(value) for value in numeric)
    assert target.rer_kcal > 0
    assert target.water_ml_min > 0
    assert target.water_ml_max >= target.water_ml_min


# --- Golden: разбор корма ---------------------------------------------------


@pytest.mark.parametrize("case", FOOD_CASES, ids=[c["id"] for c in FOOD_CASES])
def test_golden_food_analysis(case: JsonCase) -> None:
    raw = case["food"]
    stage = life_stage(_profile(case))
    result = analyze_food(_analysis(case), species=case["species"], life_stage=stage)

    if raw["kcal_me_per_kg"] is not None:
        assert result.kcal_per_100g == pytest.approx(raw["kcal_me_per_kg"] / 10.0, abs=0.05)
        assert result.estimated_me is False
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
        assert result.kcal_per_100g == pytest.approx(expected, abs=0.1)
        assert result.estimated_me is True
    else:
        assert result.kcal_per_100g is None
        assert "missing_calories" in result.errors

    if result.kcal_per_100g is not None:
        assert math.isfinite(result.kcal_per_100g)
        assert result.kcal_per_100g >= 0

    for value in result.dry_matter.values():
        assert math.isfinite(value)
        assert 0.0 <= value <= 100.0
    if raw["protein"] is not None:
        assert result.dry_matter.get("protein") == pytest.approx(
            to_dry_matter(raw["protein"], raw["moisture"]), abs=0.01
        )
    if result.carbs_dm_percent is not None:
        assert result.carbs_dm_percent >= -0.1

    minimum = minimum_dm(case["species"], stage)
    protein_dm = result.dry_matter.get("protein")
    fat_dm = result.dry_matter.get("fat")
    if protein_dm is None or fat_dm is None or minimum is None:
        assert result.is_complete_hint is None
    else:
        assert result.is_complete_hint is (
            protein_dm >= minimum[0] and fat_dm >= minimum[1]
        )


# --- Golden: сборка плана ---------------------------------------------------


@pytest.mark.parametrize("case", FOOD_CASES, ids=[c["id"] for c in FOOD_CASES])
def test_golden_plan(case: JsonCase) -> None:
    expect = case["expect"]

    if expect["plan_error"] is not None:
        with pytest.raises(PlanBuildError) as error:
            _plan(case)
        assert error.value.code == expect["plan_error"]
        return

    draft = _plan(case)
    assert draft.items
    for item in draft.items:
        assert math.isfinite(item.grams_per_day)
        assert item.grams_per_day > 0
        assert math.isfinite(item.kcal_per_day)
        assert item.kcal_per_day > 0
        assert item.meals_per_day == case["meals_per_day"]
        assert len(item.schedule) == case["meals_per_day"]
        assert len(set(item.schedule)) == len(item.schedule)
        assert all(TIME_PATTERN.match(value) for value in item.schedule)

    total_kcal = sum(item.kcal_per_day for item in draft.items)
    assert total_kcal == pytest.approx(draft.energy.mer_kcal, rel=0.05)
    for flag in expect["plan_flags_contains"]:
        assert flag in draft.safety_flags
    assert len(set(draft.safety_flags)) == len(draft.safety_flags)

    if expect["plan_vet_review_required"] is not None:
        assert draft.vet_review_required is expect["plan_vet_review_required"]

    if case["food"]["is_complete"] is False:
        assert "not_complete_food" in draft.safety_flags
    if case["food"]["kcal_me_per_kg"] is None:
        assert draft.items[0].notes is not None

    assert draft.explanation
    assert draft.sources
    assert draft == _plan(case)


# --- Golden: safety ---------------------------------------------------------


@pytest.mark.parametrize("case", SAFETY_CASES, ids=[c["id"] for c in SAFETY_CASES])
def test_golden_safety(case: JsonCase) -> None:
    expect = case["expect"]
    report = evaluate_safety(text=case["safety_text"], species=case["species"])

    assert report.emergency is expect["safety_emergency"]
    assert report.vet_review_required is True
    for code in expect["safety_codes_contains"]:
        assert code in report.codes
    rule_ids = {finding.rule_id for finding in report.findings}
    for rule_id in expect["safety_rule_ids_contains"]:
        assert rule_id in rule_ids

    for finding in report.findings:
        text = f"{finding.title_ru} {finding.message_ru} {finding.action_ru}"
        assert not any(character.isdigit() for character in text)


# --- Property: случайные профили -------------------------------------------


def _random_profile(rng: random.Random) -> NutritionProfileInput:
    species = rng.choice(["dog", "cat"])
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
        activity_level=rng.choice(["low", "moderate", "high"]),
        bcs=bcs,
        target_weight_kg=target,
        conditions=tuple(rng.sample(["ckd", "diabetes", "growth"], k=rng.randint(0, 2))),
        pregnant=pregnant,
        lactating=lactating,
        litter_size=rng.randint(1, 8) if lactating else None,
    )


def test_random_profiles_invariants() -> None:
    rng = random.Random(42)
    for _ in range(100):
        profile = _random_profile(rng)
        target = compute_energy(profile)
        assert target.rer_kcal > 0
        assert target.kcal_min <= target.kcal_max
        assert target.water_ml_min > 0
        assert math.isfinite(target.mer_kcal)

        food_species = profile.species
        draft = build_plan(
            profile=profile,
            patient_species=profile.species,
            food=PlanFood(
                id=1,
                brand="Property",
                product_name="Balanced",
                species=food_species,
                life_stage="all",
                is_complete=True,
                kcal_me_per_kg=3500.0,
                guaranteed_analysis={},
                ingredients="курица, рис",
            ),
        )
        assert draft.items
        grams = sum(item.grams_per_day for item in draft.items)
        assert grams > 0
        assert math.isfinite(grams)
        total_kcal = sum(item.kcal_per_day for item in draft.items)
        assert total_kcal == pytest.approx(draft.energy.mer_kcal, rel=0.05)
        assert len(draft.items[0].schedule) == draft.items[0].meals_per_day


# --- Property: случайные корма ----------------------------------------------


def test_random_foods_invariants() -> None:
    rng = random.Random(42)
    for _ in range(50):
        moisture = round(rng.uniform(5.0, 50.0), 1)
        remaining = 100.0 - moisture
        protein = round(rng.uniform(2.0, remaining * 0.4), 1)
        fat = round(rng.uniform(1.0, remaining * 0.3), 1)
        fiber = round(rng.uniform(0.0, remaining * 0.15), 1)
        ash = round(rng.uniform(0.0, remaining * 0.15), 1)
        analysis = GuaranteedAnalysis(
            protein=protein,
            fat=fat,
            fiber=fiber,
            ash=ash,
            moisture=moisture,
        )
        species = rng.choice(["dog", "cat"])
        stage = "puppy" if species == "dog" else "kitten"
        result = analyze_food(analysis, species=species, life_stage=stage)

        assert result.kcal_per_100g is not None
        assert math.isfinite(result.kcal_per_100g)
        assert result.kcal_per_100g >= 0
        for value in result.dry_matter.values():
            assert math.isfinite(value)
            assert 0.0 <= value <= 100.0
        if result.carbs_dm_percent is not None:
            assert result.carbs_dm_percent >= -0.1


# --- Негативные сценарии ----------------------------------------------------


@pytest.mark.parametrize("weight", [0.0, -1.0, 200.0, float("inf"), float("nan")])
def test_invalid_weight_raises(weight: float) -> None:
    with pytest.raises(ValueError):
        compute_energy(NutritionProfileInput("dog", weight))
    with pytest.raises(ValueError):
        rer_kcal(weight)


@pytest.mark.parametrize("bcs", [0, 10])
def test_invalid_bcs_raises(bcs: int) -> None:
    with pytest.raises(ValueError):
        compute_energy(NutritionProfileInput("dog", 10.0, bcs=bcs))


@pytest.mark.parametrize("target", [0.0, -3.0, 200.0])
def test_invalid_target_weight_raises(target: float) -> None:
    with pytest.raises(ValueError):
        compute_energy(NutritionProfileInput("dog", 10.0, target_weight_kg=target))


@pytest.mark.parametrize("meals", [0, 7])
def test_invalid_meals_raise(meals: int) -> None:
    case = CASES[0]
    with pytest.raises(ValueError):
        build_plan(
            profile=_profile(case),
            patient_species=case["species"],
            food=_food(case),
            meals_per_day=meals,
        )


def test_fixture_shape() -> None:
    assert len(CASES) == 30
    assert len(CASE_IDS) == len(set(CASE_IDS))
    assert SAFETY_CASES
    assert any(case["food"] is None for case in CASES)
    assert {case["species"] for case in CASES} == {"dog", "cat"}
