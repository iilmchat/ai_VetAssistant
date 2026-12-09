"""Тесты детерминированного safety-движка питания (T-195)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.nutrition import safety
from app.nutrition.safety import (
    SafetyFinding,
    SafetyReport,
    check_conditions,
    check_ingredients,
    check_text,
    evaluate_safety,
)

EXPECTED_CONDITIONS = {
    "obesity",
    "ckd",
    "diabetes",
    "pancreatitis",
    "food_allergy",
    "gi",
    "urolithiasis",
    "heart",
    "liver",
    "hypothyroidism",
    "epilepsy",
    "pregnancy",
    "lactation",
    "growth",
}


def _rule_ids(report: SafetyReport) -> set[str]:
    return {finding.rule_id for finding in report.findings}


def test_check_text_empty_returns_empty_report() -> None:
    report = check_text("", species="dog")

    assert report.findings == ()
    assert report.vet_review_required is False
    assert report.emergency is False
    assert report.codes == ()
    assert report.has_critical is False


def test_dog_ate_chocolate_is_emergency() -> None:
    report = check_text("Собака съела шоколад", species="dog")

    assert _rule_ids(report) == {"chocolate"}
    assert report.findings[0].code == "toxic_food"
    assert report.findings[0].severity in {"warning", "critical"}
    assert report.vet_review_required is True
    assert report.emergency is True


def test_xylitol_russian_is_critical_and_emergency() -> None:
    report = check_text("Собака съела ксилит", species="dog")

    assert _rule_ids(report) == {"xylitol"}
    assert report.findings[0].severity == "critical"
    assert report.has_critical is True
    assert report.emergency is True


def test_xylitol_english_is_critical() -> None:
    report = check_text("xylitol", species="dog")

    assert _rule_ids(report) == {"xylitol"}
    assert report.findings[0].severity == "critical"
    assert report.emergency is True


def test_grape_russian_is_finding_for_dog() -> None:
    report = check_text("виноград", species="dog")

    assert _rule_ids(report) == {"grapes"}
    assert report.findings[0].severity == "critical"
    assert report.emergency is True


def test_grape_cat_is_warning_with_vet_review() -> None:
    report = check_text("виноград", species="cat")

    assert _rule_ids(report) == {"grapes"}
    assert report.findings[0].severity == "warning"
    assert report.vet_review_required is True
    assert report.emergency is False


def test_raisin_russian_is_finding() -> None:
    report = check_text("изюм", species="dog")

    assert _rule_ids(report) == {"raisins"}
    assert report.vet_review_required is True


def test_grapes_english_is_finding() -> None:
    report = check_text("grapes", species="dog")

    assert _rule_ids(report) == {"grapes"}


def test_onion_russian_is_finding() -> None:
    report = check_text("лук", species="dog")

    assert _rule_ids(report) == {"onion"}
    assert report.vet_review_required is True


def test_garlic_russian_is_finding() -> None:
    report = check_text("чеснок", species="dog")

    assert _rule_ids(report) == {"garlic"}


def test_leek_russian_is_finding() -> None:
    report = check_text("лук-порей", species="dog")

    assert "leek" in _rule_ids(report)
    assert "onion" in _rule_ids(report)


def test_macadamia_is_finding_for_dog() -> None:
    # По правилам T-195 макадамия относится к уровню high/warning.
    report = check_text("макадамия", species="dog")

    assert _rule_ids(report) == {"macadamia"}
    assert report.findings[0].severity in {"warning", "critical"}
    assert report.vet_review_required is True


def test_alcohol_is_critical() -> None:
    report = check_text("алкоголь", species="dog")

    assert _rule_ids(report) == {"alcohol"}
    assert report.findings[0].severity == "critical"
    assert report.emergency is True


def test_mold_is_critical() -> None:
    report = check_text("плесень", species="dog")

    assert _rule_ids(report) == {"mold"}
    assert report.findings[0].severity == "critical"
    assert report.emergency is True


def test_yeast_dough_is_critical() -> None:
    report = check_text("дрожжевое тесто", species="dog")

    assert _rule_ids(report) == {"yeast_dough"}
    assert report.findings[0].severity == "critical"
    assert report.emergency is True


def test_chocolate_english_is_finding() -> None:
    report = check_text("chocolate", species="cat")

    assert _rule_ids(report) == {"chocolate"}
    assert report.vet_review_required is True


def test_rodenticide_and_vitamin_d_are_critical() -> None:
    for text in ("крысиный яд", "витамин D3", "rodenticide"):
        report = check_text(text, species="dog")
        assert _rule_ids(report) == {"vitamin_d_poison"}
        assert report.has_critical is True
        assert report.emergency is True


def test_raw_fish_mentions_thiamine_for_cats() -> None:
    report = check_text("сырая рыба", species="cat")

    assert _rule_ids(report) == {"raw_fish"}
    assert "тиамин" in report.findings[0].message_ru.casefold()


def test_cooked_bones_are_warning() -> None:
    report = check_text("вареная кость", species="dog")

    assert _rule_ids(report) == {"cooked_bones"}
    assert report.findings[0].severity == "warning"
    assert report.emergency is False


def test_salt_requires_explicit_large_amount() -> None:
    assert check_text("соль", species="dog").findings == ()
    report = check_text("много соли", species="dog")
    assert _rule_ids(report) == {"salt"}
    assert report.emergency is False


def test_negative_foods_have_no_findings() -> None:
    for text in ("морковь", "рис", "курица", "корм для собак"):
        assert check_text(text, species="dog").findings == ()


def test_word_boundaries_avoid_false_positives() -> None:
    for text in ("печенье", "рисунок", "фасоль", "grapefruit", "чайная ложка"):
        assert check_text(text, species="dog").findings == ()


def test_check_ingredients_finds_onion() -> None:
    report = check_ingredients(["курица", "рис", "лук"], species="dog")

    assert _rule_ids(report) == {"onion"}
    assert report.vet_review_required is True


def test_check_ingredients_clean_list() -> None:
    report = check_ingredients(["курица", "рис", "морковь"], species="dog")

    assert report.findings == ()
    assert report.vet_review_required is False


def test_check_ingredients_empty_list() -> None:
    assert check_ingredients([], species="cat").findings == ()


def test_check_conditions_ckd_requires_vet() -> None:
    report = check_conditions(["ckd"], species="cat")

    assert len(report.findings) == 1
    finding = report.findings[0]
    assert finding.code == "high_risk_condition"
    assert finding.rule_id == "ckd"
    assert report.vet_review_required is True
    assert report.emergency is False


def test_check_conditions_two_conditions_two_findings() -> None:
    report = check_conditions(["obesity", "diabetes"], species="dog")

    assert {finding.rule_id for finding in report.findings} == {"obesity", "diabetes"}
    assert len(report.findings) == 2
    assert report.vet_review_required is True


def test_check_conditions_deduplicates_input() -> None:
    report = check_conditions(["obesity", "obesity"], species="dog")

    assert len(report.findings) == 1
    assert report.findings[0].rule_id == "obesity"


def test_check_conditions_unknown_is_ignored() -> None:
    report = check_conditions(["unknown_condition"], species="dog")

    assert report.findings == ()
    assert report.vet_review_required is False


def test_check_conditions_empty_list() -> None:
    assert check_conditions([], species="dog").findings == ()


def test_evaluate_combines_text_and_condition() -> None:
    report = evaluate_safety(
        text="Собака съела шоколад",
        conditions=["ckd"],
        species="dog",
    )

    assert {finding.rule_id for finding in report.findings} == {"chocolate", "ckd"}
    assert set(report.codes) == {"toxic_food", "high_risk_condition"}
    assert report.vet_review_required is True
    assert report.emergency is True


def test_evaluate_deduplicates_same_rule() -> None:
    report = evaluate_safety(
        text="шоколад",
        ingredients=["шоколад"],
        species="dog",
    )

    chocolate = [finding for finding in report.findings if finding.rule_id == "chocolate"]
    assert len(chocolate) == 1


def test_evaluate_condition_only_is_not_emergency() -> None:
    report = evaluate_safety(conditions=["diabetes"], species="cat")

    assert report.vet_review_required is True
    assert report.emergency is False
    assert report.has_critical is False


def test_evaluate_empty_input_is_empty() -> None:
    report = evaluate_safety(species="dog")

    assert report.findings == ()
    assert report.vet_review_required is False
    assert report.emergency is False


def test_unknown_species_raises_value_error() -> None:
    with pytest.raises(ValueError, match="Неизвестный вид"):
        check_text("шоколад", species="rabbit")  # type: ignore[arg-type]


def test_toxic_yaml_has_at_least_40_unique_rules() -> None:
    rules = safety._load_toxic_rules()

    assert len(rules) >= safety.MIN_TOXIC_RULES
    assert len({rule.id for rule in rules}) == len(rules)
    assert all(rule.sources for rule in rules)


def test_toxic_yaml_sources_are_urls() -> None:
    for rule in safety._load_toxic_rules():
        for source in rule.sources:
            assert source.startswith("https://")
            assert " " not in source


def test_toxic_yaml_has_no_dosage_language() -> None:
    pattern = re.compile(r"доз|мг\s*/\s*кг|таблет", re.IGNORECASE)
    for rule in safety._load_toxic_rules():
        assert not pattern.search(rule.message_ru), rule.id
        assert not pattern.search(rule.action_ru), rule.id


def test_conditions_yaml_has_14_required_entries() -> None:
    conditions = safety._load_conditions()

    assert len(conditions) == safety.MIN_CONDITIONS
    assert {condition.id for condition in conditions} == EXPECTED_CONDITIONS
    assert all(condition.vet_review_required for condition in conditions)
    assert all(2 <= len(condition.questions_for_vet) <= 4 for condition in conditions)


def test_conditions_yaml_has_no_dosage_language() -> None:
    pattern = re.compile(r"доз|мг\s*/\s*кг|таблет", re.IGNORECASE)
    for condition in safety._load_conditions():
        assert not pattern.search(condition.message_ru), condition.id
        assert not pattern.search(condition.focus_ru), condition.id
        for question in condition.questions_for_vet:
            assert not pattern.search(question), condition.id


def test_invalid_toxic_yaml_raises_value_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = tmp_path / "toxic_foods.yaml"
    broken.write_text("- id: broken\n", encoding="utf-8")
    safety._load_toxic_rules.cache_clear()
    monkeypatch.setattr(safety, "TOXIC_FOODS_PATH", broken)

    with pytest.raises(ValueError, match="severity"):
        safety._load_toxic_rules()

    safety._load_toxic_rules.cache_clear()


def test_safety_finding_is_frozen() -> None:
    finding = SafetyFinding(
        code="toxic_food",
        severity="warning",
        rule_id="test",
        title_ru="Тест",
        message_ru="Тестовое сообщение.",
        action_ru="Свяжитесь с врачом.",
    )

    with pytest.raises(AttributeError):
        finding.rule_id = "other"  # type: ignore[misc]
