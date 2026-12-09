"""Тесты парсера текста этикетки корма (T-201).

Проверяем RU/EN-термины, единицы (%, г/100 г, г/кг, ккал/кг, ккал/100 г,
кДж), состав, заявление о полнорационности, confidence и предупреждения.
Тексты синтетические, без реальных пользовательских данных.
"""

from __future__ import annotations

import pytest

from app.nutrition.label_parser import (
    GA_KEYS,
    FieldValue,
    normalize_label_text,
    parse_label_text,
    parse_numeric,
)

RU_DRY_LABEL = """Acana Adult Dog
Бренд: Acana
Полнорационный сухой корм для взрослых собак
Гарантированный анализ:
Белок 30 %
Жир 18 %
Клетчатка 4 %
Зола 8 %
Влажность 10 %
Кальций 1,4 %
Фосфор 1,0 %
Энергетическая ценность: 3800 ккал/кг
Состав: курица, рис, ячмень, витамины.
"""

EN_LABEL = """Brand: Royal Canin
Royal Canin Adult Dog
Complete dry food for adult dogs
Guaranteed Analysis:
Crude Protein 27%
Crude Fat 14%
Crude Fiber 3%
Crude Ash 7%
Moisture 9%
ME: 370 kcal/100g
"""

WET_LABEL = """Кошачий паштет
Влажный корм для кошек
Гарантированный анализ: белок 10%, жир 5%, влажность 78%
Энергетическая ценность: 95 ккал/100 г
"""


# --- Основные сценарии ------------------------------------------------------


def test_ru_dry_complete_label() -> None:
    parsed = parse_label_text(RU_DRY_LABEL)

    assert parsed.brand == "acana"
    assert parsed.product_name == "acana adult dog"
    assert parsed.species == "dog"
    assert parsed.life_stage == "adult"
    assert parsed.form == "dry"
    assert parsed.is_complete is True
    assert parsed.guaranteed_analysis["protein"] == pytest.approx(30.0)
    assert parsed.guaranteed_analysis["fat"] == pytest.approx(18.0)
    assert parsed.guaranteed_analysis["fiber"] == pytest.approx(4.0)
    assert parsed.guaranteed_analysis["ash"] == pytest.approx(8.0)
    assert parsed.guaranteed_analysis["moisture"] == pytest.approx(10.0)
    assert parsed.guaranteed_analysis["calcium"] == pytest.approx(1.4)
    assert parsed.guaranteed_analysis["phosphorus"] == pytest.approx(1.0)
    assert parsed.kcal_me_per_kg == pytest.approx(3800.0)
    assert parsed.confidence == pytest.approx(1.0)
    assert parsed.warnings == ()
    assert parsed.text_length == len(normalize_label_text(RU_DRY_LABEL))


def test_en_label() -> None:
    parsed = parse_label_text(EN_LABEL)

    assert parsed.brand == "royal canin"
    assert parsed.product_name == "royal canin adult dog"
    assert parsed.species == "dog"
    assert parsed.life_stage == "adult"
    assert parsed.guaranteed_analysis["protein"] == pytest.approx(27.0)
    assert parsed.guaranteed_analysis["fat"] == pytest.approx(14.0)
    assert parsed.guaranteed_analysis["fiber"] == pytest.approx(3.0)
    assert parsed.guaranteed_analysis["ash"] == pytest.approx(7.0)
    assert parsed.guaranteed_analysis["moisture"] == pytest.approx(9.0)
    # ME 370 ккал/100 г → 3700 ккал/кг.
    assert parsed.kcal_me_per_kg == pytest.approx(3700.0)
    assert parsed.is_complete is True


def test_wet_food_moisture_and_kcal_per_100g() -> None:
    parsed = parse_label_text(WET_LABEL)

    assert parsed.species == "cat"
    assert parsed.form == "wet"
    assert parsed.guaranteed_analysis["moisture"] == pytest.approx(78.0)
    assert parsed.guaranteed_analysis["protein"] == pytest.approx(10.0)
    assert parsed.guaranteed_analysis["fat"] == pytest.approx(5.0)
    # 95 ккал/100 г → 950 ккал/кг.
    assert parsed.kcal_me_per_kg == pytest.approx(950.0)
    assert parsed.is_complete is None


def test_kj_per_100g_is_converted_to_kcal_per_kg() -> None:
    text = """Корм для собак
Белок 25 %
Жир 10 %
Влажность 10 %
Энергетическая ценность: 1500 кДж/100 г
"""
    parsed = parse_label_text(text)

    # 1500 / 4.184 * 10 = 3585.09 ккал/кг.
    assert parsed.kcal_me_per_kg == pytest.approx(3585.09, abs=0.01)


def test_kj_per_kg_is_converted() -> None:
    text = """Корм для кошек
Энергетическая ценность: 16000 kJ/kg
"""
    parsed = parse_label_text(text)

    assert parsed.kcal_me_per_kg == pytest.approx(16000 / 4.184, abs=0.01)


def test_decimal_comma_and_grams_per_100g() -> None:
    text = """Корм для собак
Белок 25,5 г/100 г
Жир 12,5 %
"""
    parsed = parse_label_text(text)

    assert parsed.guaranteed_analysis["protein"] == pytest.approx(25.5)
    assert parsed.guaranteed_analysis["fat"] == pytest.approx(12.5)
    assert parsed.fields["protein"].raw == "25.5"


def test_minerals_per_kg_are_divided_by_ten() -> None:
    text = """Корм для кошек
Кальций 12 г/кг
Фосфор 9 г/кг
"""
    parsed = parse_label_text(text)

    assert parsed.guaranteed_analysis["calcium"] == pytest.approx(1.2)
    assert parsed.guaranteed_analysis["phosphorus"] == pytest.approx(0.9)


def test_ca_and_p_on_separate_lines() -> None:
    text = """Корм для собак
Ca
1.2 %
P
0.9 %
"""
    parsed = parse_label_text(text)

    assert parsed.guaranteed_analysis["calcium"] == pytest.approx(1.2)
    assert parsed.guaranteed_analysis["phosphorus"] == pytest.approx(0.9)


# --- Состав, бренд, название ------------------------------------------------


def test_ingredients_are_extracted_until_next_block() -> None:
    parsed = parse_label_text(RU_DRY_LABEL)

    assert parsed.ingredients == "курица, рис, ячмень, витамины."


def test_brand_and_product_name_do_not_break_parsing() -> None:
    parsed = parse_label_text(RU_DRY_LABEL)

    assert parsed.brand == "acana"
    assert parsed.product_name == "acana adult dog"
    assert parsed.guaranteed_analysis["protein"] == pytest.approx(30.0)
    assert parsed.kcal_me_per_kg == pytest.approx(3800.0)


# --- Полнорационность и форма ------------------------------------------------


def test_treat_is_not_complete_and_form_treat() -> None:
    text = """Лакомство для собак
Состав: курица, рис
"""
    parsed = parse_label_text(text)

    assert parsed.form == "treat"
    assert parsed.is_complete is False
    assert "incomplete_analysis" in parsed.warnings
    assert "missing_calories" in parsed.warnings


def test_not_complete_statement() -> None:
    text = """Complementary food for dogs
Not complete food
"""
    parsed = parse_label_text(text)

    assert parsed.is_complete is False
    assert parsed.form == "complementary"
    assert parsed.species == "dog"


# --- Пробелы в данных, предупреждения ---------------------------------------


def test_missing_protein_and_fat_gives_none_and_warnings() -> None:
    text = """Корм для кошек
Влажность 60 %
"""
    parsed = parse_label_text(text)

    assert parsed.guaranteed_analysis["protein"] is None
    assert parsed.guaranteed_analysis["fat"] is None
    assert "incomplete_analysis" in parsed.warnings
    assert "low_confidence" in parsed.warnings


def test_conflicting_component_sum() -> None:
    text = """Корм для собак
Белок 50 %
Жир 30 %
Влажность 30 %
"""
    parsed = parse_label_text(text)

    assert "conflicting_label" in parsed.warnings


def test_missing_calories_warning() -> None:
    text = """Корм для собак
Белок 30 %
Жир 18 %
"""
    parsed = parse_label_text(text)

    assert parsed.kcal_me_per_kg is None
    assert "missing_calories" in parsed.warnings


def test_unknown_species_warning() -> None:
    text = """Полнорационный сухой корм
Белок 30 %
Жир 18 %
Клетчатка 4 %
Зола 8 %
Влажность 10 %
Энергетическая ценность: 3800 ккал/кг
"""
    parsed = parse_label_text(text)

    assert parsed.species is None
    assert "species_unknown" in parsed.warnings
    assert parsed.is_complete is True


def test_both_species_are_not_guessed() -> None:
    text = """Корм для собак и кошек
Белок 30 %
"""
    parsed = parse_label_text(text)

    assert parsed.species is None
    assert "species_unknown" in parsed.warnings


def test_kcal_out_of_range_is_kept_with_warning() -> None:
    text = """Корм для собак
Энергетическая ценность: 7000 ккал/кг
"""
    parsed = parse_label_text(text)

    assert parsed.kcal_me_per_kg == pytest.approx(7000.0)
    assert "kcal_out_of_range" in parsed.warnings


def test_empty_text() -> None:
    parsed = parse_label_text("")

    assert parsed.brand is None
    assert parsed.product_name is None
    assert parsed.species is None
    assert parsed.life_stage == "all"
    assert parsed.form == "dry"
    assert parsed.kcal_me_per_kg is None
    assert parsed.ingredients is None
    assert parsed.is_complete is None
    assert parsed.confidence == 0.0
    assert parsed.text_length == 0
    assert all(value is None for value in parsed.guaranteed_analysis.values())
    assert set(parsed.warnings) == {
        "incomplete_analysis",
        "missing_calories",
        "species_unknown",
        "low_confidence",
    }


def test_fields_contain_all_contract_keys() -> None:
    parsed = parse_label_text(RU_DRY_LABEL)

    expected = {
        *GA_KEYS,
        "kcal",
        "species",
        "life_stage",
        "form",
        "is_complete",
    }
    assert set(parsed.fields) == expected
    assert all(isinstance(field, FieldValue) for field in parsed.fields.values())
    assert parsed.fields["species"].raw == "dog"
    assert parsed.fields["is_complete"].value == 1.0


# --- Нормализация, числа, детерминированность --------------------------------


def test_normalize_label_text() -> None:
    normalized = normalize_label_text("  БЕЛОК   25,5 %  \n\n  Жир\t10 %  \nСостав:  Ёлка  ")

    assert "белок 25.5 %" in normalized
    assert "жир 10 %" in normalized
    assert "елка" in normalized
    assert "\n\n" not in normalized


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("25,5 %", 25.5),
        ("3.5g/100g", 3.5),
        ("1 200 ккал/кг", 1200.0),
        ("<0.1%", 0.1),
        ("≥ 4,0 %", 4.0),
        ("нет данных", None),
        ("", None),
    ],
)
def test_parse_numeric(raw: str, expected: float | None) -> None:
    result = parse_numeric(raw)
    if expected is None:
        assert result is None
    else:
        assert result == pytest.approx(expected)


def test_parse_is_deterministic() -> None:
    first = parse_label_text(RU_DRY_LABEL)
    second = parse_label_text(RU_DRY_LABEL)

    assert first == second
    assert first.fields == second.fields
    assert first.warnings == second.warnings
