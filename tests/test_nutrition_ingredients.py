"""Тесты нутриентной базы ингредиентов USDA FDC (T-216).

Без сети: используются локальные фикстуры FDC и SQLite. Проверяются маппинг
nutrient number -> поле, единицы на 100 г, категории, базис, переводы,
confidence, dry-run, идемпотентный импорт, батчи и защита ручных записей.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.database import Database
from app.nutrition.ingredients import (
    iter_usda_foods,
    nutrient_number_map,
    parse_usda_food,
    quality_score,
    to_orm_values,
)
from app.nutrition.models import CatalogSource, Ingredient
from configs.settings import PROJECT_ROOT
from scripts.import_usda_ingredients import (
    USDA_FDC,
    USDA_FDC_ATTRIBUTION,
    USDA_FDC_LICENSE,
    main,
)

MAPPING_PATH = PROJECT_ROOT / "configs" / "nutrition" / "ingredient_mapping.yaml"


def _nested(number: str, name: str, amount: float | int) -> dict[str, Any]:
    return {"nutrient": {"number": number, "name": name}, "amount": amount}


CHICKEN_RAW: dict[str, Any] = {
    "fdcId": 171077,
    "description": "Chicken",
    "foodNutrients": [
        _nested("255", "Water", 65.0),
        _nested("203", "Protein", 31.02),
        _nested("204", "Total lipid (fat)", 3.57),
        _nested("207", "Ash", 1.0),
        _nested("208", "Energy", 165.0),
        _nested("301", "Calcium, Ca", 15.0),
        _nested("305", "Phosphorus, P", 220.0),
        _nested("309", "Zinc, Zn", 1.0),
        _nested("303", "Iron, Fe", 1.0),
        _nested("312", "Copper, Cu", 0.05),
        _nested("320", "Vitamin A, RAE", 9.0),
        _nested("328", "Vitamin D (D2 + D3)", 0.1),
        _nested("323", "Vitamin E (alpha-tocopherol)", 0.27),
    ],
}

RICE_COOKED: dict[str, Any] = {
    "fdcId": 168878,
    "description": "Rice, white, long-grain, regular, cooked",
    "foodNutrients": [
        _nested("255", "Water", 68.44),
        _nested("203", "Protein", 2.69),
        _nested("204", "Total lipid (fat)", 0.28),
        _nested("291", "Fiber, total dietary", 0.4),
        _nested("208", "Energy", 130.0),
    ],
}

SALMON: dict[str, Any] = {
    "fdcId": 175167,
    "description": "Salmon",
    "foodNutrients": [
        _nested("203", "Protein", 20.42),
        _nested("204", "Total lipid (fat)", 13.42),
        _nested("208", "Energy", 208.0),
        _nested("305", "Phosphorus, P", 200.0),
    ],
}

EGG: dict[str, Any] = {
    "fdcId": 748967,
    "description": "Egg",
    "foodNutrients": [
        _nested("255", "Water", 76.15),
        _nested("203", "Protein", 12.56),
        _nested("204", "Total lipid (fat)", 9.51),
        _nested("208", "Energy", 143.0),
        _nested("320", "Vitamin A, RAE", 160.0),
    ],
}

CALCIUM_CARBONATE: dict[str, Any] = {
    "fdcId": 328638,
    "description": "Calcium carbonate",
    "foodNutrients": [
        _nested("208", "Energy", 0.0),
        _nested("301", "Calcium, Ca", 40000.0),
    ],
}

FLAT_NUTRIENTS: dict[str, Any] = {
    "fdcId": 999001,
    "description": "Beef",
    "foodNutrients": [
        {"nutrientNumber": "208", "nutrientName": "Energy", "value": 250.0},
        {"nutrientNumber": "203", "nutrientName": "Protein", "value": 26.0},
        {"nutrientNumber": "204", "nutrientName": "Total lipid (fat)", "value": 15.0},
        # Явные нестандартные нутриенты без выдуманных номеров.
        {"nutrientNumber": "Taurine", "nutrientName": "Taurine", "value": 50.0},
    ],
}

NO_NUTRIENTS: dict[str, Any] = {"fdcId": 1, "description": "Water"}
NO_NAME: dict[str, Any] = {"fdcId": 2, "description": "   "}
ONLY_KCAL: dict[str, Any] = {
    "fdcId": 3,
    "description": "Mystery ingredient",
    "foodNutrients": [_nested("208", "Energy", 100.0)],
}


def _database_url(tmp_path: Path) -> str:
    return f"sqlite+aiosqlite:///{(tmp_path / 'ingredients.db').as_posix()}"


def _prepare_database(url: str) -> None:
    async def _create() -> None:
        database = Database(url)
        try:
            await database.create_tables()
        finally:
            await database.dispose()

    asyncio.run(_create())


async def _count(url: str, model: type[Ingredient] | type[CatalogSource]) -> int:
    database = Database(url)
    try:
        async with database.session() as session:
            result = await session.execute(select(func.count()).select_from(model))
            return int(result.scalar_one())
    finally:
        await database.dispose()


async def _all_ingredients(url: str) -> list[Ingredient]:
    database = Database(url)
    try:
        async with database.session() as session:
            result = await session.execute(select(Ingredient).order_by(Ingredient.id))
            return list(result.scalars().all())
    finally:
        await database.dispose()


async def _all_sources(url: str) -> list[CatalogSource]:
    database = Database(url)
    try:
        async with database.session() as session:
            result = await session.execute(
                select(CatalogSource).order_by(CatalogSource.id)
            )
            return list(result.scalars().all())
    finally:
        await database.dispose()


async def _add_ingredient(url: str, **values: Any) -> None:
    database = Database(url)
    try:
        async with database.session() as session:
            session.add(Ingredient(**values))
            await session.commit()
    finally:
        await database.dispose()


async def _insert_duplicates(url: str) -> None:
    database = Database(url)
    try:
        async with database.session() as session:
            session.add_all(
                [
                    Ingredient(
                        name_ru="Курица",
                        name_en="Chicken",
                        basis="per_100g_raw",
                        kcal=Decimal("165.00"),
                    ),
                    Ingredient(
                        name_ru="Курица 2",
                        name_en="Chicken",
                        basis="per_100g_raw",
                        kcal=Decimal("170.00"),
                    ),
                ]
            )
            await session.commit()
    finally:
        await database.dispose()


def _write_jsonl(path: Path, records: Sequence[Mapping[str, Any]]) -> Path:
    path.write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in records)
        + "\n",
        encoding="utf-8",
    )
    return path


# --- Парсинг FDC -------------------------------------------------------------


def test_parse_chicken_raw_fields_and_units() -> None:
    profile = parse_usda_food(CHICKEN_RAW)
    assert profile is not None

    assert profile.name_en == "Chicken"
    assert profile.name_ru == "Курица"
    assert profile.category == "meat"
    assert profile.species == "both"
    assert profile.basis == "per_100g_raw"
    assert profile.source_ref == "171077"
    assert profile.is_supplement is False
    assert profile.confidence == pytest.approx(1.0)

    assert profile.nutrients["water"] == pytest.approx(65.0)
    assert profile.nutrients["protein"] == pytest.approx(31.02)
    assert profile.nutrients["fat"] == pytest.approx(3.57)
    assert profile.nutrients["kcal"] == pytest.approx(165.0)
    assert profile.nutrients["calcium"] == pytest.approx(15.0)
    assert profile.nutrients["phosphorus"] == pytest.approx(220.0)
    assert profile.nutrients["zinc"] == pytest.approx(1.0)
    assert profile.nutrients["iron"] == pytest.approx(1.0)
    assert profile.nutrients["copper"] == pytest.approx(0.05)
    assert profile.nutrients["vitamin_a"] == pytest.approx(9.0)
    assert profile.nutrients["vitamin_d"] == pytest.approx(0.1)
    assert profile.nutrients["vitamin_e"] == pytest.approx(0.27)


def test_parse_rice_cooked_sets_cooked_basis_and_grain() -> None:
    profile = parse_usda_food(RICE_COOKED)
    assert profile is not None

    assert profile.category == "grain"
    assert profile.basis == "per_100g_cooked"
    assert profile.nutrients["fiber"] == pytest.approx(0.4)
    assert profile.nutrients["kcal"] == pytest.approx(130.0)
    # Точного перевода для длинного описания нет — fallback на name_en.
    assert profile.name_ru == profile.name_en


def test_parse_salmon_is_fish() -> None:
    profile = parse_usda_food(SALMON)
    assert profile is not None
    assert profile.name_ru == "Лосось"
    assert profile.category == "fish"
    assert profile.nutrients["omega3"] is None


def test_parse_egg_is_egg_category() -> None:
    profile = parse_usda_food(EGG)
    assert profile is not None
    assert profile.name_ru == "Яйцо"
    assert profile.category == "egg"
    assert profile.nutrients["vitamin_a"] == pytest.approx(160.0)


def test_parse_calcium_supplement() -> None:
    profile = parse_usda_food(CALCIUM_CARBONATE)
    assert profile is not None
    assert profile.name_ru == "Кальций карбонат"
    assert profile.category == "supplement"
    assert profile.is_supplement is True
    assert profile.nutrients["calcium"] == pytest.approx(40000.0)


def test_parse_flat_nutrient_variants_and_explicit_taurine() -> None:
    profile = parse_usda_food(FLAT_NUTRIENTS)
    assert profile is not None
    assert profile.name_ru == "Говядина"
    assert profile.nutrients["kcal"] == pytest.approx(250.0)
    assert profile.nutrients["protein"] == pytest.approx(26.0)
    assert profile.nutrients["fat"] == pytest.approx(15.0)
    assert profile.nutrients["taurine"] == pytest.approx(50.0)


def test_parse_returns_none_for_empty_record() -> None:
    assert parse_usda_food({}) is None
    assert parse_usda_food({"fdcId": 10}) is None


def test_parse_returns_none_without_name() -> None:
    assert parse_usda_food(NO_NAME) is None


def test_parse_returns_none_without_energy_or_macros() -> None:
    profile = parse_usda_food(
        {
            "fdcId": 4,
            "description": "Water",
            "foodNutrients": [_nested("255", "Water", 100.0)],
        }
    )
    assert profile is None
    assert parse_usda_food(NO_NUTRIENTS) is None


def test_nutrient_number_map_comes_from_yaml() -> None:
    numbers = nutrient_number_map()
    payload = yaml.safe_load(MAPPING_PATH.read_text(encoding="utf-8"))
    assert numbers["208"] == "kcal"
    assert numbers["301"] == "calcium"
    assert numbers["328"] == "vitamin_d"
    assert numbers["323"] == "vitamin_e"
    assert numbers["203"] == payload["nutrient_numbers"]["203"]
    # Номера таурина/арахидоновой кислоты не выдумываются.
    assert "taurine" not in numbers.values()
    assert "arachidonic_acid" not in numbers.values()


def test_translation_and_category_from_mapping() -> None:
    profile = parse_usda_food({"description": "Beef", "foodNutrients": []})
    # Нет нутриентов — запись пропускается, но категория проверяется отдельно.
    assert profile is None

    parts = yaml.safe_load(MAPPING_PATH.read_text(encoding="utf-8"))
    by_name = {entry["name_en"]: entry for entry in parts["translations"]}
    assert by_name["beef"]["name_ru"] == "Говядина"
    assert by_name["beef"]["category"] == "meat"

    with_food = parse_usda_food(
        {
            "description": "Beef",
            "foodNutrients": [_nested("208", "Energy", 250.0)],
        }
    )
    assert with_food is not None
    assert with_food.name_ru == "Говядина"
    assert with_food.category == "meat"


def test_quality_score_full_greater_than_incomplete() -> None:
    full = parse_usda_food(CHICKEN_RAW)
    incomplete = parse_usda_food(ONLY_KCAL)
    assert full is not None
    assert incomplete is not None
    assert quality_score(full) > quality_score(incomplete)
    assert quality_score(full) == pytest.approx(1.0)
    assert quality_score(incomplete) == pytest.approx(0.30)


def test_to_orm_values_contains_provenance() -> None:
    profile = parse_usda_food(CHICKEN_RAW)
    assert profile is not None

    values = to_orm_values(profile)
    assert values["name_ru"] == "Курица"
    assert values["name_en"] == "Chicken"
    assert values["category"] == "meat"
    assert values["species"] == "both"
    assert values["basis"] == "per_100g_raw"
    assert values["source_ref"] == "171077"
    assert values["confidence"] == pytest.approx(1.0)
    assert values["is_supplement"] is False
    assert values["safety_flags"] == []
    assert values["kcal"] == pytest.approx(165.0)
    assert values["protein"] == pytest.approx(31.02)
    assert "created_at" not in values
    assert "source_id" not in values


def test_iter_usda_foods_reads_jsonl_and_json(tmp_path: Path) -> None:
    jsonl = _write_jsonl(tmp_path / "fdc.jsonl", [CHICKEN_RAW, {}, EGG])
    records = list(iter_usda_foods(jsonl))
    assert len(records) == 3

    json_path = tmp_path / "fdc.json"
    json_path.write_text(
        json.dumps({"foods": [CHICKEN_RAW, EGG]}),
        encoding="utf-8",
    )
    assert len(list(iter_usda_foods(json_path))) == 2


# --- CLI и запись в SQLite ---------------------------------------------------


def test_dry_run_counts_without_writing(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    _prepare_database(url)
    input_path = _write_jsonl(
        tmp_path / "dump.jsonl",
        [CHICKEN_RAW, NO_NUTRIENTS, NO_NAME, CHICKEN_RAW],
    )
    report_path = tmp_path / "report.json"

    exit_code = main(
        [
            "--input",
            str(input_path),
            "--dry-run",
            "--database-url",
            url,
            "--report",
            str(report_path),
        ]
    )
    assert exit_code == 0

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["dry_run"] is True
    assert report["counts"]["read"] == 4
    assert report["counts"]["valid"] == 2
    assert report["counts"]["would_insert"] == 1
    assert report["counts"]["inserted"] == 0
    assert report["skipped_by_reason"]["missing_nutrients"] == 1
    assert report["skipped_by_reason"]["missing_name"] == 1
    assert report["skipped_by_reason"]["duplicate_in_input"] == 1
    assert report["categories"]["meat"] == 1
    assert report["license"]["name"] == USDA_FDC_LICENSE
    assert "FoodData Central" in report["license"]["attribution"]
    assert report["mapping"]["translations"] >= 40

    assert asyncio.run(_count(url, Ingredient)) == 0
    assert asyncio.run(_count(url, CatalogSource)) == 0


def test_import_creates_ingredient_and_usda_source(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    _prepare_database(url)
    input_path = _write_jsonl(tmp_path / "dump.jsonl", [CHICKEN_RAW, RICE_COOKED])

    assert main(["--input", str(input_path), "--database-url", url]) == 0

    ingredients = asyncio.run(_all_ingredients(url))
    assert len(ingredients) == 2
    chicken = next(row for row in ingredients if row.name_en == "Chicken")
    assert chicken.source_id is not None
    assert chicken.source_ref == "171077"
    assert chicken.basis == "per_100g_raw"
    assert chicken.category == "meat"
    assert chicken.confidence == Decimal("1.00")
    assert chicken.safety_flags == []

    sources = asyncio.run(_all_sources(url))
    assert len(sources) == 1
    assert sources[0].name == USDA_FDC
    assert sources[0].license == USDA_FDC_LICENSE
    assert sources[0].url == "https://fdc.nal.usda.gov/"
    assert sources[0].attribution_text == USDA_FDC_ATTRIBUTION
    assert sources[0].last_sync_at is not None


def test_reimport_does_not_duplicate(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    _prepare_database(url)
    input_path = _write_jsonl(tmp_path / "dump.jsonl", [CHICKEN_RAW, RICE_COOKED])

    assert main(["--input", str(input_path), "--database-url", url]) == 0
    assert main(["--input", str(input_path), "--database-url", url]) == 0

    assert asyncio.run(_count(url, Ingredient)) == 2
    assert asyncio.run(_count(url, CatalogSource)) == 1


def test_update_existing_refreshes_usda_row(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    _prepare_database(url)
    input_path = _write_jsonl(tmp_path / "dump.jsonl", [CHICKEN_RAW])
    assert main(["--input", str(input_path), "--database-url", url]) == 0

    updated = dict(CHICKEN_RAW)
    updated["foodNutrients"] = [
        _nested("208", "Energy", 200.0),
        _nested("203", "Protein", 30.0),
        _nested("204", "Total lipid (fat)", 4.0),
    ]
    updated_path = _write_jsonl(tmp_path / "updated.jsonl", [updated])
    assert (
        main(
            [
                "--input",
                str(updated_path),
                "--database-url",
                url,
                "--update-existing",
            ]
        )
        == 0
    )

    ingredients = asyncio.run(_all_ingredients(url))
    assert len(ingredients) == 1
    assert ingredients[0].kcal == Decimal("200.00")
    assert ingredients[0].protein == Decimal("30.0000")


def test_import_does_not_overwrite_manual_ingredient(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    _prepare_database(url)
    asyncio.run(
        _add_ingredient(
            url,
            name_ru="Ручная курица",
            name_en="Chicken",
            category="meat",
            basis="per_100g_raw",
            kcal=Decimal("100.00"),
            source_id=None,
            source_ref=None,
        )
    )
    input_path = _write_jsonl(tmp_path / "dump.jsonl", [CHICKEN_RAW])

    assert (
        main(
            [
                "--input",
                str(input_path),
                "--database-url",
                url,
                "--update-existing",
            ]
        )
        == 0
    )

    ingredients = asyncio.run(_all_ingredients(url))
    assert len(ingredients) == 1
    assert ingredients[0].name_ru == "Ручная курица"
    assert ingredients[0].source_id is None
    assert ingredients[0].kcal == Decimal("100.00")


def test_batch_import_120_minimal_records(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    _prepare_database(url)
    records = [
        {
            "fdcId": 10_000 + index,
            "description": f"Test ingredient {index}",
            "foodNutrients": [
                _nested("208", "Energy", 100.0 + index),
                _nested("203", "Protein", 10.0),
                _nested("204", "Total lipid (fat)", 5.0),
            ],
        }
        for index in range(120)
    ]
    input_path = _write_jsonl(tmp_path / "bulk.jsonl", records)
    report_path = tmp_path / "bulk_report.json"

    assert (
        main(
            [
                "--input",
                str(input_path),
                "--database-url",
                url,
                "--report",
                str(report_path),
            ]
        )
        == 0
    )

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["counts"]["inserted"] == 120
    assert asyncio.run(_count(url, Ingredient)) == 120


def test_unique_name_en_basis_rejects_duplicate(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    _prepare_database(url)

    with pytest.raises(IntegrityError):
        asyncio.run(_insert_duplicates(url))

    assert asyncio.run(_count(url, Ingredient)) == 0


# --- Конфиг маппинга --------------------------------------------------------


def test_mapping_yaml_is_valid_and_has_enough_translations() -> None:
    payload = yaml.safe_load(MAPPING_PATH.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)

    numbers = payload["nutrient_numbers"]
    assert numbers["208"] == "kcal"
    assert numbers["301"] == "calcium"
    assert numbers["205"] == "carbs"

    translations = payload["translations"]
    assert isinstance(translations, list)
    assert len(translations) >= 40

    names = [entry["name_en"] for entry in translations]
    assert len(names) == len(set(names))
    for entry in translations:
        assert entry["name_ru"].strip()
        assert entry["category"].strip()
