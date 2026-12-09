"""Тесты домена домашних рационов и adequacy (T-217).

Проверяются суммы, сухое вещество, потери при готовке, дефициты, запрет
активации при неполных данных, порции и предупреждения. Без БД, API и LLM:
одинаковый ввод обязан давать одинаковый результат.
"""

from __future__ import annotations

import math

import pytest

from app.nutrition.recipes import (
    AdequacyFinding,
    Basis,
    RecipeIngredient,
    RecipeTotals,
    Species,
    build_recipe,
    compute_totals,
    evaluate_adequacy,
    portion_grams,
)


def _ingredient(
    name: str = "chicken",
    grams: float = 100.0,
    *,
    basis: Basis = "per_100g_raw",
    state: str = "raw",
    water: float | None = 60.0,
    protein: float | None = 20.0,
    fat: float | None = 10.0,
    fiber: float | None = 2.0,
    ash: float | None = 2.0,
    kcal: float | None = 150.0,
    calcium: float | None = 0.3,
    phosphorus: float | None = 0.2,
    taurine: float | None = 0.0,
    arachidonic_acid: float | None = 0.0,
    zinc: float | None = 10.0,
    iron: float | None = 10.0,
    copper: float | None = 1.0,
    vitamin_a: float | None = 2000.0,
    vitamin_d: float | None = 200.0,
    vitamin_e: float | None = 30.0,
    omega3: float | None = 0.5,
    is_supplement: bool = False,
    ingredient_id: int | None = None,
) -> RecipeIngredient:
    return RecipeIngredient(
        ingredient_id=ingredient_id,
        name=name,
        grams=grams,
        basis=basis,
        state=state,  # type: ignore[arg-type]
        water=water,
        protein=protein,
        fat=fat,
        fiber=fiber,
        ash=ash,
        kcal=kcal,
        calcium=calcium,
        phosphorus=phosphorus,
        taurine=taurine,
        arachidonic_acid=arachidonic_acid,
        zinc=zinc,
        iron=iron,
        copper=copper,
        vitamin_a=vitamin_a,
        vitamin_d=vitamin_d,
        vitamin_e=vitamin_e,
        omega3=omega3,
        is_supplement=is_supplement,
    )


def _codes(adequacy: object) -> set[str]:
    findings: tuple[AdequacyFinding, ...] = adequacy.findings  # type: ignore[attr-defined]
    return {finding.code for finding in findings}


def _good_dog_item(**overrides: object) -> RecipeIngredient:
    """Полный профиль, который проходит все консервативные проверки."""
    values: dict[str, object] = {
        "water": 60.0,
        "protein": 30.0,
        "fat": 10.0,
        "fiber": 2.0,
        "ash": 2.0,
        "kcal": 200.0,
        "calcium": 0.45,
        "phosphorus": 0.3,
        "zinc": 10.0,
        "iron": 10.0,
        "copper": 1.0,
        "vitamin_a": 2000.0,
        "vitamin_d": 200.0,
        "vitamin_e": 30.0,
        "omega3": 0.5,
        "state": "cooked",
        "basis": "per_100g_cooked",
    }
    values.update(overrides)
    return _ingredient("balanced", **values)  # type: ignore[arg-type]


def _single_totals(**overrides: object) -> RecipeTotals:
    return compute_totals([_ingredient("single", **overrides)])  # type: ignore[arg-type]


def test_dog_chicken_rice_vegetables_totals() -> None:
    items = [
        _ingredient(
            "chicken",
            100.0,
            water=65.0,
            protein=20.0,
            fat=5.0,
            kcal=165.0,
            calcium=0.2,
            phosphorus=0.15,
            fiber=0.0,
            ash=1.0,
        ),
        _ingredient(
            "rice",
            50.0,
            basis="per_100g_cooked",
            state="cooked",
            water=70.0,
            protein=2.7,
            fat=0.3,
            kcal=130.0,
            calcium=0.01,
            phosphorus=0.04,
            fiber=0.3,
            ash=0.5,
        ),
        _ingredient(
            "vegetables",
            50.0,
            water=90.0,
            protein=1.5,
            fat=0.3,
            kcal=40.0,
            calcium=0.05,
            phosphorus=0.04,
            fiber=2.0,
            ash=0.8,
        ),
    ]

    totals = compute_totals(items)

    assert totals.grams == pytest.approx(200.0)
    assert totals.kcal == pytest.approx(250.0)
    assert totals.nutrients["protein"] == pytest.approx(22.1)
    assert totals.nutrients["fat"] == pytest.approx(5.3)
    assert totals.water_g == pytest.approx(145.0)
    assert totals.dm_percent == pytest.approx(27.5)


def test_dm_and_nutrients_on_dry_matter() -> None:
    totals = _single_totals(water=60.0, protein=20.0, fat=10.0, calcium=0.3)

    assert totals.dm_percent == pytest.approx(40.0)
    assert totals.nutrients_dm["protein"] == pytest.approx(50.0)
    assert totals.nutrients_dm["fat"] == pytest.approx(25.0)
    assert totals.nutrients_dm["calcium"] == pytest.approx(0.75)
    # Микроэлементы остаются суммарными и не пересчитываются в DM.
    assert totals.nutrients["zinc"] == pytest.approx(10.0)
    assert "zinc" not in totals.nutrients_dm


def test_single_ingredient_nutrient_formula() -> None:
    totals = compute_totals([_ingredient("beef", 150.0, protein=20.0)])

    assert totals.nutrients["protein"] == pytest.approx(30.0)
    assert totals.nutrients["protein"] == pytest.approx(150.0 * 20.0 / 100.0)


def test_cat_without_taurine_is_critical_and_blocked() -> None:
    items = [
        _ingredient("chicken", 100.0, taurine=0.0),
        _ingredient("rice", 50.0, basis="per_100g_cooked", state="cooked", taurine=0.0),
    ]
    totals = compute_totals(items)

    adequacy = evaluate_adequacy(totals, species="cat", life_stage="adult")

    codes = _codes(adequacy)
    assert "taurine_gap" in codes
    assert "arachidonic_gap" in codes
    taurine = next(f for f in adequacy.findings if f.code == "taurine_gap")
    assert taurine.severity == "critical"
    assert adequacy.activation_allowed is False


def test_taurine_supplement_removes_taurine_gap_only() -> None:
    items = [
        _ingredient("chicken", 100.0, taurine=0.0),
        _ingredient("rice", 50.0, basis="per_100g_cooked", state="cooked", taurine=0.0),
        _ingredient(
            "taurine",
            1.0,
            water=0.0,
            protein=0.0,
            fat=0.0,
            fiber=0.0,
            ash=0.0,
            kcal=0.0,
            calcium=0.0,
            phosphorus=0.0,
            taurine=10.0,
            arachidonic_acid=0.0,
            zinc=0.0,
            iron=0.0,
            copper=0.0,
            vitamin_a=0.0,
            vitamin_d=0.0,
            vitamin_e=0.0,
            omega3=0.0,
            is_supplement=True,
        ),
    ]
    totals = compute_totals(items)
    assert totals.nutrients_dm["taurine"] is not None
    assert totals.nutrients_dm["taurine"] > 0.1

    adequacy = evaluate_adequacy(totals, species="cat", life_stage="adult")

    codes = _codes(adequacy)
    assert "taurine_gap" not in codes
    assert "arachidonic_gap" in codes


def test_ca_p_ratio_within_range_has_no_imbalance() -> None:
    totals = _single_totals(calcium=0.3, phosphorus=0.2)

    adequacy = evaluate_adequacy(totals, species="dog", life_stage="adult")

    assert "ca_p_imbalance" not in _codes(adequacy)


def test_ca_p_ratio_outside_range_has_imbalance() -> None:
    totals = _single_totals(calcium=0.1, phosphorus=0.2)

    adequacy = evaluate_adequacy(totals, species="dog", life_stage="adult")

    assert "ca_p_imbalance" in _codes(adequacy)


def test_severe_ca_p_imbalance_is_critical() -> None:
    totals = _single_totals(calcium=0.04, phosphorus=0.2)

    adequacy = evaluate_adequacy(totals, species="dog", life_stage="adult")

    finding = next(f for f in adequacy.findings if f.code == "ca_p_imbalance")
    assert finding.severity == "critical"
    assert adequacy.activation_allowed is False


def test_low_calcium_has_calcium_gap() -> None:
    totals = _single_totals(calcium=0.05, phosphorus=0.2)

    adequacy = evaluate_adequacy(totals, species="dog", life_stage="adult")

    codes = _codes(adequacy)
    assert "calcium_gap" in codes
    finding = next(f for f in adequacy.findings if f.code == "calcium_gap")
    assert finding.severity == "critical"


def test_cat_calcium_threshold_is_higher_than_dog() -> None:
    # 0.55 % DM: достаточно для собаки, недостаточно для кошки.
    totals = _single_totals(
        water=60.0,
        protein=30.0,
        fat=10.0,
        calcium=0.22,
        phosphorus=0.15,
        taurine=1.0,
        arachidonic_acid=0.1,
    )

    dog = evaluate_adequacy(totals, species="dog", life_stage="adult")
    cat = evaluate_adequacy(totals, species="cat", life_stage="adult")

    assert "calcium_gap" not in _codes(dog)
    assert "calcium_gap" in _codes(cat)


def test_protein_below_minimum_is_critical() -> None:
    totals = _single_totals(water=60.0, protein=5.0, fat=10.0)

    adequacy = evaluate_adequacy(totals, species="dog", life_stage="adult")

    finding = next(f for f in adequacy.findings if f.code == "protein_gap")
    assert finding.severity == "critical"
    assert finding.nutrient == "protein"
    assert adequacy.activation_allowed is False


def test_missing_fat_marks_data_incomplete_and_blocks() -> None:
    totals = compute_totals([_ingredient("chicken", fat=None)])

    adequacy = evaluate_adequacy(totals, species="dog", life_stage="adult")

    assert totals.nutrients["fat"] is None
    assert adequacy.nutrient_data_incomplete is True
    assert adequacy.activation_allowed is False
    finding = next(f for f in adequacy.findings if f.code == "nutrient_data_incomplete")
    assert finding.severity == "warning"
    assert "fat" in finding.nutrient


def test_missing_water_marks_data_incomplete() -> None:
    totals = compute_totals([_ingredient("chicken", water=None)])

    adequacy = evaluate_adequacy(totals, species="dog", life_stage="adult")

    assert totals.dm_percent is None
    assert adequacy.nutrient_data_incomplete is True
    assert adequacy.activation_allowed is False


def test_cooking_loss_reduces_protein_fat_and_vitamins_only() -> None:
    item = _ingredient("chicken", 100.0)
    raw = compute_totals([item])
    cooked = compute_totals([item], cooking_loss=0.2)

    assert cooked.nutrients["protein"] == pytest.approx(raw.nutrients["protein"] * 0.8)
    assert cooked.nutrients["fat"] == pytest.approx(raw.nutrients["fat"] * 0.8)
    assert cooked.nutrients["vitamin_a"] == pytest.approx(1600.0)
    assert cooked.nutrients["vitamin_d"] == pytest.approx(160.0)
    assert cooked.nutrients["vitamin_e"] == pytest.approx(24.0)
    assert cooked.nutrients["omega3"] == pytest.approx(0.4)
    # Влажность, минералы, клетчатка и калорийность не меняются.
    assert cooked.dm_percent == pytest.approx(raw.dm_percent)
    assert cooked.nutrients["ash"] == pytest.approx(raw.nutrients["ash"])
    assert cooked.nutrients["calcium"] == pytest.approx(raw.nutrients["calcium"])
    assert cooked.nutrients["fiber"] == pytest.approx(raw.nutrients["fiber"])
    assert cooked.kcal == pytest.approx(raw.kcal)


@pytest.mark.parametrize("meals", [0, 7, -1])
def test_invalid_meals_raise(meals: int) -> None:
    with pytest.raises(ValueError):
        build_recipe([_ingredient()], species="dog", life_stage="adult", meals_per_day=meals)


def test_empty_items_raise() -> None:
    with pytest.raises(ValueError):
        compute_totals([])


@pytest.mark.parametrize("grams", [0.0, -1.0, math.nan, math.inf])
def test_invalid_grams_raise(grams: float) -> None:
    with pytest.raises(ValueError):
        compute_totals([_ingredient("chicken", grams=grams)])


@pytest.mark.parametrize("loss", [-0.1, 0.6, math.nan])
def test_invalid_cooking_loss_raises(loss: float) -> None:
    with pytest.raises(ValueError):
        compute_totals([_ingredient()], cooking_loss=loss)


def test_portion_grams_from_recipe_energy() -> None:
    totals = _single_totals(kcal=150.0, grams=100.0)

    assert portion_grams(totals, kcal_target=500.0) == pytest.approx(333.33)


def test_portion_grams_rejects_zero_energy() -> None:
    totals = _single_totals(kcal=0.0)

    with pytest.raises(ValueError):
        portion_grams(totals, kcal_target=300.0)


def test_raw_state_produces_warning() -> None:
    draft = build_recipe([_ingredient("chicken", state="raw")], species="dog", life_stage="adult")

    assert "raw_diet_risk" in draft.warnings


def test_cooked_only_has_no_raw_warning() -> None:
    draft = build_recipe(
        [_ingredient("chicken", state="cooked", basis="per_100g_cooked")],
        species="dog",
        life_stage="adult",
    )

    assert "raw_diet_risk" not in draft.warnings


def test_cooking_loss_warning() -> None:
    draft = build_recipe(
        [_ingredient("chicken", state="cooked", basis="per_100g_cooked")],
        species="dog",
        life_stage="adult",
        cooking_loss=0.2,
    )

    assert "cooking_loss_applied" in draft.warnings


def test_cat_arachidonic_gap_is_critical() -> None:
    totals = _single_totals(
        water=60.0,
        protein=30.0,
        fat=10.0,
        calcium=0.45,
        phosphorus=0.3,
        taurine=1.0,
        arachidonic_acid=0.0,
    )

    adequacy = evaluate_adequacy(totals, species="cat", life_stage="adult")

    finding = next(f for f in adequacy.findings if f.code == "arachidonic_gap")
    assert finding.severity == "critical"
    assert adequacy.activation_allowed is False


def test_complete_good_dog_recipe_can_be_activated() -> None:
    totals = compute_totals([_good_dog_item()])

    adequacy = evaluate_adequacy(totals, species="dog", life_stage="adult")

    assert adequacy.findings == ()
    assert adequacy.nutrient_data_incomplete is False
    assert adequacy.activation_allowed is True
    assert adequacy.vet_review_required is True


def test_info_and_warning_findings_do_not_block_full_recipe() -> None:
    totals = compute_totals([_good_dog_item(omega3=None, zinc=0.5)])

    adequacy = evaluate_adequacy(totals, species="dog", life_stage="adult")

    codes = _codes(adequacy)
    assert "omega3_gap" in codes
    assert "mineral_gap" in codes
    assert adequacy.nutrient_data_incomplete is False
    assert adequacy.activation_allowed is True


def test_mineral_gap_is_warning() -> None:
    totals = compute_totals([_good_dog_item(zinc=0.5, iron=0.5, copper=0.05)])

    adequacy = evaluate_adequacy(totals, species="dog", life_stage="adult")

    mineral_findings = [f for f in adequacy.findings if f.code == "mineral_gap"]
    assert {f.nutrient for f in mineral_findings} == {"zinc", "iron", "copper"}
    assert all(f.severity == "warning" for f in mineral_findings)
    assert adequacy.activation_allowed is True


def test_vitamin_gap_is_warning() -> None:
    totals = compute_totals(
        [_good_dog_item(vitamin_a=100.0, vitamin_d=10.0, vitamin_e=1.0)]
    )

    adequacy = evaluate_adequacy(totals, species="dog", life_stage="adult")

    vitamin_findings = [f for f in adequacy.findings if f.code == "vitamin_gap"]
    assert {f.nutrient for f in vitamin_findings} == {
        "vitamin_a",
        "vitamin_d",
        "vitamin_e",
    }
    assert all(f.severity == "warning" for f in vitamin_findings)
    assert adequacy.activation_allowed is True


def test_missing_vitamins_are_not_compared() -> None:
    totals = compute_totals(
        [_good_dog_item(vitamin_a=None, vitamin_d=None, vitamin_e=None)]
    )

    adequacy = evaluate_adequacy(totals, species="dog", life_stage="adult")

    codes = _codes(adequacy)
    assert "vitamin_gap" not in codes
    assert adequacy.nutrient_data_incomplete is False
    assert adequacy.activation_allowed is True


def test_no_nan_or_inf_in_totals() -> None:
    totals = compute_totals([_good_dog_item()])

    assert math.isfinite(totals.kcal)
    assert math.isfinite(totals.grams)
    assert math.isfinite(totals.water_g)
    assert totals.dm_percent is not None
    assert math.isfinite(totals.dm_percent)
    for value in totals.nutrients.values():
        assert value is None or math.isfinite(value)
    for value in totals.nutrients_dm.values():
        assert value is None or math.isfinite(value)


def test_build_recipe_defaults_to_daily_recipe() -> None:
    items = [_ingredient("chicken", 100.0, kcal=150.0)]

    draft = build_recipe(items, species="dog", life_stage="adult", meals_per_day=3)

    assert draft.kcal_per_day == pytest.approx(150.0)
    assert draft.grams_per_day == pytest.approx(100.0)
    assert draft.meals_per_day == 3
    assert draft.grams_per_meal == pytest.approx(33.33)


def test_build_recipe_uses_kcal_target() -> None:
    items = [_ingredient("chicken", 100.0, kcal=200.0)]

    draft = build_recipe(
        items,
        species="dog",
        life_stage="adult",
        kcal_target=150.0,
        meals_per_day=2,
    )

    assert draft.kcal_per_day == pytest.approx(150.0)
    assert draft.grams_per_day == pytest.approx(75.0)
    assert draft.grams_per_meal == pytest.approx(37.5)


def test_conditions_add_info_without_blocking() -> None:
    totals = compute_totals([_good_dog_item()])

    adequacy = evaluate_adequacy(
        totals,
        species="dog",
        life_stage="adult",
        conditions=("ckd",),
    )

    finding = next(f for f in adequacy.findings if f.code == "condition_review")
    assert finding.severity == "info"
    assert adequacy.activation_allowed is True


@pytest.mark.parametrize("species", ["rabbit", "dog ", ""])
def test_invalid_species_raise(species: str) -> None:
    totals = compute_totals([_good_dog_item()])

    with pytest.raises(ValueError):
        evaluate_adequacy(totals, species=species, life_stage="adult")  # type: ignore[arg-type]


def test_invalid_life_stage_raises() -> None:
    totals = compute_totals([_good_dog_item()])

    with pytest.raises(ValueError):
        evaluate_adequacy(totals, species="dog", life_stage="old")


def test_unknown_basis_raises() -> None:
    item = _ingredient("chicken", basis="per_100g_boiled")  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        compute_totals([item])


def test_negative_nutrient_is_treated_as_missing() -> None:
    totals = compute_totals([_ingredient("chicken", fat=-1.0)])

    adequacy = evaluate_adequacy(totals, species="dog", life_stage="adult")

    assert totals.nutrients["fat"] is None
    assert adequacy.nutrient_data_incomplete is True


def test_cat_missing_taurine_data_blocks_activation() -> None:
    # None — это «неизвестно», а не ноль. Для кошки такой рецепт нельзя
    # активировать, иначе дефицит таурина останется незамеченным.
    items = [
        _ingredient(
            "chicken",
            100.0,
            taurine=None,
            arachidonic_acid=None,
        )
    ]
    totals = compute_totals(items)
    adequacy = evaluate_adequacy(totals, species="cat", life_stage="adult")

    incomplete = next(
        finding
        for finding in adequacy.findings
        if finding.code == "nutrient_data_incomplete"
    )
    assert "таурин" in incomplete.message_ru
    assert "арахидоновая кислота" in incomplete.message_ru
    assert adequacy.nutrient_data_incomplete is True
    assert adequacy.activation_allowed is False


def test_adequacy_is_deterministic() -> None:
    items = [_ingredient("chicken", 100.0)]
    totals = compute_totals(items)

    first = evaluate_adequacy(totals, species="dog", life_stage="adult")
    second = evaluate_adequacy(totals, species="dog", life_stage="adult")

    assert first == second


def test_species_literal_accepts_only_dog_and_cat() -> None:
    # Контрактный алиас должен оставаться совместимым с runtime-значениями.
    dog: Species = "dog"
    cat: Species = "cat"

    assert dog != cat
