"""Тесты импорта каталога Open Pet Food Facts (T-215).

Без сети: используются локальные JSONL/JSON-фикстуры и SQLite. Проверяются
маппинг полей, нормализация вида/стадии/формы, оценка качества, dry-run,
идемпотентный импорт, защита пользовательских кормов и реестр источников.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import func, select

from app.database import Database
from app.nutrition.catalog import (
    OPEN_PET_FOOD_FACTS,
    OPFF_LICENSE,
    iter_products,
    normalize_form,
    normalize_life_stage,
    normalize_species,
    parse_opff_product,
    quality_score,
    to_food_values,
)
from app.nutrition.models import CatalogSource, Food
from configs.settings import PROJECT_ROOT
from scripts.import_pet_food_facts import load_source_config, main

DOG_DRY: dict[str, Any] = {
    "code": "4600000000001",
    "brands": "Acme Pet, Second Brand",
    "product_name": "Adult Chicken Dry Dog Food",
    "categories_tags": [
        "en:dog-food",
        "en:dry-dog-food",
        "en:adult-dog-food",
    ],
    "labels_tags": ["en:complete"],
    "ingredients_text": "Chicken, rice, vitamins and minerals",
    "nutriments": {
        "proteins_100g": 25.0,
        "fat_100g": 12.0,
        "fiber_100g": 3.0,
        "ash_100g": 7.0,
        "moisture_100g": 10.0,
        "energy-kcal_100g": 360.0,
    },
    "aafco_statement": "Complete and balanced for adult dogs",
}

CAT_WET: dict[str, Any] = {
    "code": "4600000000002",
    "brands": "Whiskas",
    "product_name": "Kitten Wet Cat Food",
    "categories_tags": [
        "en:cat-food",
        "en:wet-cat-food",
        "en:kitten-food",
    ],
    "ingredients_text": "Meat and animal derivatives",
    "nutriments": {
        # Верхнеуровневые проценты — второй поддерживаемый вариант OPFF.
        "proteins": 10.5,
        "fat": 5.0,
        "moisture": 80.0,
        "energy-kcal_100g": 95.0,
    },
}

UNKNOWN_SPECIES: dict[str, Any] = {
    "code": "4600000000003",
    "brands": "Mystery Food",
    "product_name": "Pet food",
    "categories_tags": ["en:pet-food"],
    "nutriments": {"proteins": 10.0, "fat": 5.0},
}

MISSING_BRAND: dict[str, Any] = {
    "code": "4600000000004",
    "brands": "",
    "product_name": "Dog Food",
    "categories_tags": ["en:dog-food"],
}

MISSING_KCAL: dict[str, Any] = {
    **DOG_DRY,
    "code": "4600000000005",
    "brands": "Acme Pet",
    "nutriments": {
        "proteins_100g": 25.0,
        "fat_100g": 12.0,
        "fiber_100g": 3.0,
        "ash_100g": 7.0,
        "moisture_100g": 10.0,
    },
}


def _database_url(tmp_path: Path) -> str:
    return f"sqlite+aiosqlite:///{(tmp_path / 'catalog.db').as_posix()}"


def _prepare_database(url: str) -> None:
    async def _create() -> None:
        database = Database(url)
        try:
            await database.create_tables()
        finally:
            await database.dispose()

    asyncio.run(_create())


async def _count(url: str, model: type[Food] | type[CatalogSource]) -> int:
    database = Database(url)
    try:
        async with database.session() as session:
            result = await session.execute(select(func.count()).select_from(model))
            return int(result.scalar_one())
    finally:
        await database.dispose()


async def _all_foods(url: str) -> list[Food]:
    database = Database(url)
    try:
        async with database.session() as session:
            result = await session.execute(select(Food).order_by(Food.id))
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


async def _add_food(url: str, **values: Any) -> None:
    database = Database(url)
    try:
        async with database.session() as session:
            session.add(Food(**values))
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


# --- Парсинг и нормализация -------------------------------------------------


def test_parse_dog_dry_complete_product() -> None:
    product = parse_opff_product(DOG_DRY)
    assert product is not None

    assert product.source == OPEN_PET_FOOD_FACTS
    assert product.source_id == "4600000000001"
    assert product.brand == "Acme Pet"
    assert product.product_name == "Adult Chicken Dry Dog Food"
    assert product.species == "dog"
    assert product.life_stage == "adult"
    assert product.form == "dry"
    assert product.guaranteed_analysis["protein"] == 25.0
    assert product.guaranteed_analysis["fat"] == 12.0
    assert product.guaranteed_analysis["fiber"] == 3.0
    assert product.guaranteed_analysis["ash"] == 7.0
    assert product.guaranteed_analysis["moisture"] == 10.0
    assert product.kcal_me_per_kg == 3600.0
    assert product.is_complete is True
    assert product.license == OPFF_LICENSE
    assert product.source_url == (
        "https://world.openpetfoodfacts.org/product/4600000000001"
    )
    assert product.confidence == pytest.approx(1.0)


def test_parse_cat_wet_product_with_percent_fields() -> None:
    product = parse_opff_product(CAT_WET)
    assert product is not None

    assert product.species == "cat"
    assert product.life_stage == "kitten"
    assert product.form == "wet"
    assert product.guaranteed_analysis["protein"] == 10.5
    assert product.guaranteed_analysis["fat"] == 5.0
    assert product.guaranteed_analysis["moisture"] == 80.0
    assert product.kcal_me_per_kg == 950.0
    assert product.is_complete is None


def test_parse_skips_unknown_species() -> None:
    assert parse_opff_product(UNKNOWN_SPECIES) is None


def test_parse_skips_missing_brand() -> None:
    assert parse_opff_product(MISSING_BRAND) is None


def test_parse_missing_kcal_has_lower_quality() -> None:
    full = parse_opff_product(DOG_DRY)
    without_kcal = parse_opff_product(MISSING_KCAL)
    assert full is not None
    assert without_kcal is not None

    assert without_kcal.kcal_me_per_kg is None
    assert quality_score(without_kcal) < quality_score(full)
    assert without_kcal.confidence == pytest.approx(0.75)


def test_normalize_species_explicit_only() -> None:
    assert normalize_species("en:dog-food") == "dog"
    assert normalize_species({"categories_tags": ["en:cat-food"]}) == "cat"
    assert normalize_species(
        {"categories_tags": ["en:dog-food", "en:cat-food"]}
    ) == "both"
    assert normalize_species("food for dogs and cats") == "both"
    assert normalize_species("Корм для кошек") == "cat"
    assert normalize_species({"categories_tags": ["en:pet-food"]}) is None
    assert normalize_species("") is None


def test_normalize_life_stage() -> None:
    assert normalize_life_stage({"categories_tags": ["en:puppy-food"]}) == "puppy"
    assert normalize_life_stage({"product_name": "Корм для котят"}) == "kitten"
    assert normalize_life_stage({"categories_tags": ["en:senior-food"]}) == "senior"
    assert normalize_life_stage({"categories_tags": ["en:adult-food"]}) == "adult"
    assert normalize_life_stage({"labels_tags": ["en:all-life-stages"]}) == "all"
    assert normalize_life_stage({"product_name": "Корм"}) == "all"


def test_normalize_form() -> None:
    assert normalize_form({"categories_tags": ["en:dry-dog-food"]}) == "dry"
    assert normalize_form({"categories_tags": ["en:canned-cat-food"]}) == "wet"
    assert normalize_form({"categories_tags": ["en:semi-moist-food"]}) == "semi_moist"
    assert normalize_form("semi_moist") == "semi_moist"
    assert normalize_form({"categories_tags": ["en:treats"]}) == "treat"
    assert normalize_form({"categories_tags": ["en:complementary-food"]}) == (
        "complementary"
    )
    assert normalize_form({"product_name": "Something"}) == "dry"


def test_quality_score_weights_fields() -> None:
    full = parse_opff_product(DOG_DRY)
    assert full is not None
    assert quality_score(full) == pytest.approx(1.0)

    no_species = parse_opff_product(CAT_WET)
    assert no_species is not None
    # У CAT_WET нет aafco/complete, но все остальные поля заполнены.
    assert quality_score(no_species) == pytest.approx(1.0)


def test_to_food_values_contains_provenance() -> None:
    product = parse_opff_product(DOG_DRY)
    assert product is not None

    values = to_food_values(product)
    assert values["source"] == OPEN_PET_FOOD_FACTS
    assert values["source_id"] == "4600000000001"
    assert values["license"] == OPFF_LICENSE
    assert values["source_url"].endswith("/4600000000001")
    assert values["is_complete"] is True
    assert values["confidence"] == pytest.approx(1.0)
    assert "user_id" not in values
    assert "last_verified_at" not in values


def test_iter_products_reads_jsonl_and_json(tmp_path: Path) -> None:
    jsonl_path = _write_jsonl(
        tmp_path / "products.jsonl",
        [DOG_DRY, UNKNOWN_SPECIES, CAT_WET],
    )
    products = list(iter_products(jsonl_path))
    assert [product.source_id for product in products] == [
        "4600000000001",
        "4600000000002",
    ]

    # limit ограничивает сырые записи: первая валидна, вторая — нет.
    assert [product.source_id for product in iter_products(jsonl_path, limit=2)] == [
        "4600000000001"
    ]

    json_path = tmp_path / "products.json"
    json_path.write_text(
        json.dumps([DOG_DRY, CAT_WET], ensure_ascii=False),
        encoding="utf-8",
    )
    assert len(list(iter_products(json_path))) == 2


# --- CLI и импорт в SQLite --------------------------------------------------


def test_dry_run_counts_without_writing(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    _prepare_database(url)
    input_path = _write_jsonl(
        tmp_path / "dump.jsonl",
        [DOG_DRY, UNKNOWN_SPECIES, MISSING_BRAND, DOG_DRY],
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
    assert report["skipped_by_reason"]["unknown_species"] == 1
    assert report["skipped_by_reason"]["missing_brand"] == 1
    assert report["skipped_by_reason"]["duplicate_in_input"] == 1
    assert report["license"]["name"] == OPFF_LICENSE
    assert "Open Pet Food Facts" in report["license"]["attribution"]

    assert asyncio.run(_count(url, Food)) == 0
    assert asyncio.run(_count(url, CatalogSource)) == 0


def test_import_creates_food_and_catalog_source(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    _prepare_database(url)
    input_path = _write_jsonl(tmp_path / "dump.jsonl", [DOG_DRY, CAT_WET])

    exit_code = main(
        ["--input", str(input_path), "--database-url", url, "--country", "all"]
    )
    assert exit_code == 0

    foods = asyncio.run(_all_foods(url))
    assert len(foods) == 2
    dog = next(food for food in foods if food.source_id == "4600000000001")
    assert dog.source == OPEN_PET_FOOD_FACTS
    assert dog.user_id is None
    assert dog.license == OPFF_LICENSE
    assert dog.last_verified_at is not None
    assert dog.source_url is not None
    assert dog.source_url.endswith("/4600000000001")
    assert dog.species == "dog"
    assert dog.life_stage == "adult"
    assert dog.form == "dry"

    sources = asyncio.run(_all_sources(url))
    assert len(sources) == 1
    assert sources[0].name == OPEN_PET_FOOD_FACTS
    assert sources[0].license == OPFF_LICENSE
    assert sources[0].last_sync_at is not None


def test_reimport_does_not_duplicate_and_preserves_label_photo(
    tmp_path: Path,
) -> None:
    url = _database_url(tmp_path)
    _prepare_database(url)

    protected_code = "4600000000009"
    asyncio.run(
        _add_food(
            url,
            user_id=None,
            brand="User Brand",
            product_name="User Dog Food",
            species="dog",
            life_stage="adult",
            form="dry",
            source="label_photo",
            source_id=protected_code,
            license="user",
        )
    )

    protected_raw = {
        **DOG_DRY,
        "code": protected_code,
        "brands": "Open Catalog Brand",
        "product_name": "Open Catalog Food",
    }
    input_path = _write_jsonl(
        tmp_path / "dump.jsonl",
        [DOG_DRY, CAT_WET, protected_raw],
    )

    # --update-existing не должен трогать label_photo.
    assert (
        main(
            [
                "--input",
                str(input_path),
                "--database-url",
                url,
                "--country",
                "all",
                "--update-existing",
            ]
        )
        == 0
    )
    assert asyncio.run(_count(url, Food)) == 3
    assert asyncio.run(_count(url, CatalogSource)) == 1

    # Повторный импорт без --update-existing не создаёт дублей.
    assert (
        main(
            [
                "--input",
                str(input_path),
                "--database-url",
                url,
                "--country",
                "all",
            ]
        )
        == 0
    )
    foods = asyncio.run(_all_foods(url))
    assert len(foods) == 3
    assert sum(food.source == OPEN_PET_FOOD_FACTS for food in foods) == 2

    protected = next(food for food in foods if food.source_id == protected_code)
    assert protected.source == "label_photo"
    assert protected.brand == "User Brand"
    assert protected.product_name == "User Dog Food"


def test_update_existing_refreshes_catalog_row(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    _prepare_database(url)
    input_path = _write_jsonl(tmp_path / "dump.jsonl", [DOG_DRY])
    assert main(["--input", str(input_path), "--database-url", url]) == 0

    updated_raw = {
        **DOG_DRY,
        "product_name": "Adult Chicken Dry Dog Food (new formula)",
    }
    updated_path = _write_jsonl(tmp_path / "updated.jsonl", [updated_raw])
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

    foods = asyncio.run(_all_foods(url))
    assert len(foods) == 1
    assert foods[0].product_name == "Adult Chicken Dry Dog Food (new formula)"


# --- Конфиг источников ------------------------------------------------------


def test_catalog_sources_config_has_odbl_and_cc0() -> None:
    path = PROJECT_ROOT / "configs" / "nutrition" / "catalog_sources.yaml"
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)

    sources = payload["sources"]
    by_name = {entry["name"]: entry for entry in sources}
    assert by_name[OPEN_PET_FOOD_FACTS]["license"] == "ODbL-1.0"
    assert "opendatacommons.org/licenses/odbl" in by_name[OPEN_PET_FOOD_FACTS][
        "license_url"
    ]
    assert by_name["usda_fooddata_central"]["license"] == "CC0-1.0"

    loaded = load_source_config(path, OPEN_PET_FOOD_FACTS)
    assert loaded["license"] == "ODbL-1.0"
    assert loaded["attribution_text"]


def test_is_complete_false_for_complementary_and_not_complete() -> None:
    raw = {
        **DOG_DRY,
        "aafco_statement": "Not complete and balanced; complementary food",
        "labels_tags": ["en:complementary-food"],
    }
    product = parse_opff_product(raw)
    assert product is not None
    assert product.is_complete is False
