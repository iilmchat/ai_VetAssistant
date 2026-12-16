"""Тесты ODbL-экспорта открытого каталога кормов (D-14).

Используется SQLite в tmp_path; сеть не нужна. Проверяются фильтр по
каталожным источникам, форматы JSONL/CSV, meta-файл, dry-run, limit,
пустой каталог и понятные ошибки CLI.
"""

from __future__ import annotations

import asyncio
import csv
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.database import Database, User
from app.nutrition.models import Food
from scripts.export_open_catalog import (
    CSV_FIELDS,
    EXPORT_FIELDS,
    main,
    meta_path_for,
)

ATTRIBUTION_PHRASE = "Open Pet Food Facts"


def _database_url(tmp_path: Path) -> str:
    return f"sqlite+aiosqlite:///{(tmp_path / 'catalog.db').as_posix()}"


def _food(brand: str, product_name: str, **overrides: Any) -> Food:
    values: dict[str, Any] = {
        "user_id": None,
        "brand": brand,
        "product_name": product_name,
        "species": "dog",
        "life_stage": "adult",
        "form": "dry",
        "is_complete": True,
        "guaranteed_analysis": {"protein": 25.0, "fat": 12.0},
        "kcal_me_per_kg": Decimal("3600.00"),
        "ingredients": "Chicken, rice",
        "aafco_statement": "Complete and balanced",
        "source": "open_pet_food_facts",
        "source_id": f"code-{brand}-{product_name}",
        "source_url": "https://world.openpetfoodfacts.org/product/code",
        "license": "ODbL-1.0",
        "last_verified_at": datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
        "confidence": Decimal("1.00"),
    }
    values.update(overrides)
    return Food(**values)


async def _prepare_with_seed(url: str) -> None:
    database = Database(url)
    try:
        await database.create_tables()
        async with database.session() as session:
            user = User(email="user@example.com", hashed_password="hash")
            session.add(user)
            await session.flush()
            session.add_all(
                [
                    _food(
                        "Acme Pet",
                        "Adult Chicken",
                        source_id="4600000000001",
                        species="dog",
                        life_stage="adult",
                        form="dry",
                        is_complete=True,
                        guaranteed_analysis={"protein": 25.0, "fat": 12.0},
                        kcal_me_per_kg=Decimal("3600.00"),
                        confidence=Decimal("1.00"),
                    ),
                    _food(
                        "Whiskas",
                        "Kitten Wet",
                        source_id="4600000000002",
                        species="cat",
                        life_stage="kitten",
                        form="wet",
                        is_complete=None,
                        guaranteed_analysis={"protein": 10.5},
                        kcal_me_per_kg=Decimal("950.00"),
                        confidence=Decimal("0.75"),
                    ),
                    _food(
                        "Local Brand",
                        "Catalog Food",
                        source="catalog",
                        source_id="catalog-1",
                        source_url="https://example.com/catalog-1",
                        license="ODbL-1.0",
                    ),
                    _food(
                        "Manual Brand",
                        "Manual Food",
                        source="manual",
                        source_id="manual-1",
                        license="project",
                    ),
                    _food(
                        "Photo Brand",
                        "Photo Food",
                        source="label_photo",
                        source_id="photo-1",
                        license="user",
                    ),
                    _food(
                        "User Brand",
                        "User Food",
                        source="manual",
                        source_id="user-1",
                        user_id=user.id,
                        license="user",
                    ),
                ]
            )
            await session.commit()
    finally:
        await database.dispose()


async def _prepare_empty(url: str) -> None:
    database = Database(url)
    try:
        await database.create_tables()
    finally:
        await database.dispose()


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_jsonl_export_filters_catalog_and_writes_meta(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    asyncio.run(_prepare_with_seed(url))
    output = tmp_path / "out" / "open_catalog.jsonl"

    exit_code = main(["--database-url", url, "--output", str(output)])
    assert exit_code == 0

    records = _read_jsonl(output)
    assert len(records) == 3
    # Сортировка по brand/product_name.
    assert [record["brand"] for record in records] == [
        "Acme Pet",
        "Local Brand",
        "Whiskas",
    ]
    brands = {record["brand"] for record in records}
    assert "Manual Brand" not in brands
    assert "Photo Brand" not in brands
    assert "User Brand" not in brands

    assert set(EXPORT_FIELDS).issubset(records[0].keys())
    for record in records:
        assert record["license"] == "ODbL-1.0"
        assert ATTRIBUTION_PHRASE in record["_attribution"]
        assert "Open Database License" in record["_attribution"]

    acme = records[0]
    assert acme["source"] == "open_pet_food_facts"
    assert acme["source_id"] == "4600000000001"
    assert acme["product_name"] == "Adult Chicken"
    assert acme["species"] == "dog"
    assert acme["life_stage"] == "adult"
    assert acme["form"] == "dry"
    assert acme["is_complete"] is True
    assert acme["guaranteed_analysis"] == {"protein": 25.0, "fat": 12.0}
    assert acme["kcal_me_per_kg"] == 3600.0
    assert acme["ingredients"] == "Chicken, rice"
    assert acme["aafco_statement"] == "Complete and balanced"
    assert acme["source_url"] == (
        "https://world.openpetfoodfacts.org/product/code"
    )
    assert acme["last_verified_at"] == "2026-01-02T03:04:05Z"
    assert acme["confidence"] == 1.0

    # Каталожный корм тоже попал в экспорт.
    assert any(record["source"] == "catalog" for record in records)

    meta_file = meta_path_for(output)
    assert meta_file.exists()
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    assert meta["count"] == 3
    assert meta["license"] == "ODbL-1.0"
    assert "opendatacommons.org/licenses/odbl" in meta["license_url"]
    assert ATTRIBUTION_PHRASE in meta["attribution_text"]
    assert meta["generated_at"].endswith("Z")
    assert meta["sources"] == ["catalog", "open_pet_food_facts"]


def test_csv_export_headers_rows_and_json_fields(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    asyncio.run(_prepare_with_seed(url))
    output = tmp_path / "open_catalog.csv"

    exit_code = main(
        [
            "--database-url",
            url,
            "--output",
            str(output),
            "--format",
            "csv",
        ]
    )
    assert exit_code == 0

    with output.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == list(CSV_FIELDS)
        rows = list(reader)

    assert len(rows) == 3
    assert [row["brand"] for row in rows] == [
        "Acme Pet",
        "Local Brand",
        "Whiskas",
    ]

    acme = rows[0]
    assert acme["source"] == "open_pet_food_facts"
    assert acme["source_id"] == "4600000000001"
    assert acme["license"] == "ODbL-1.0"
    assert ATTRIBUTION_PHRASE in acme["_attribution"]
    assert json.loads(acme["guaranteed_analysis"]) == {
        "protein": 25.0,
        "fat": 12.0,
    }
    assert acme["is_complete"] == "true"
    assert acme["kcal_me_per_kg"] == "3600.0"
    assert acme["last_verified_at"] == "2026-01-02T03:04:05Z"
    assert acme["confidence"] == "1.0"

    whiskas = rows[2]
    assert whiskas["is_complete"] == ""
    assert json.loads(whiskas["guaranteed_analysis"]) == {"protein": 10.5}

    meta_file = meta_path_for(output)
    assert meta_file.exists()
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    assert meta["count"] == 3
    assert meta["license"] == "ODbL-1.0"


def test_dry_run_counts_without_creating_files(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    asyncio.run(_prepare_with_seed(url))
    output = tmp_path / "open_catalog.jsonl"
    report_path = tmp_path / "report.json"

    exit_code = main(
        [
            "--database-url",
            url,
            "--output",
            str(output),
            "--report",
            str(report_path),
            "--dry-run",
        ]
    )
    assert exit_code == 0
    assert not output.exists()
    assert not meta_path_for(output).exists()

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["dry_run"] is True
    assert report["count"] == 3
    assert report["output"] == str(output)
    assert report["meta"] is None
    assert report["license"]["name"] == "ODbL-1.0"

    # Без --output dry-run тоже допустим.
    assert main(["--database-url", url, "--dry-run"]) == 0


def test_limit_restricts_records_and_meta_count(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    asyncio.run(_prepare_with_seed(url))
    output = tmp_path / "limited.jsonl"
    report_path = tmp_path / "limited_report.json"

    exit_code = main(
        [
            "--database-url",
            url,
            "--output",
            str(output),
            "--limit",
            "2",
            "--report",
            str(report_path),
        ]
    )
    assert exit_code == 0

    records = _read_jsonl(output)
    assert len(records) == 2
    assert [record["brand"] for record in records] == ["Acme Pet", "Local Brand"]

    meta = json.loads(meta_path_for(output).read_text(encoding="utf-8"))
    assert meta["count"] == 2
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["count"] == 2


def test_empty_catalog_writes_empty_file_and_zero_meta(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    asyncio.run(_prepare_empty(url))

    output_jsonl = tmp_path / "empty.jsonl"
    assert (
        main(["--database-url", url, "--output", str(output_jsonl)]) == 0
    )
    assert output_jsonl.exists()
    assert output_jsonl.read_text(encoding="utf-8") == ""
    meta = json.loads(meta_path_for(output_jsonl).read_text(encoding="utf-8"))
    assert meta["count"] == 0
    assert meta["sources"] == []
    assert meta["license"] == "ODbL-1.0"
    assert ATTRIBUTION_PHRASE in meta["attribution_text"]

    output_csv = tmp_path / "empty.csv"
    assert (
        main(
            [
                "--database-url",
                url,
                "--output",
                str(output_csv),
                "--format",
                "csv",
            ]
        )
        == 0
    )
    with output_csv.open(encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        assert header == list(CSV_FIELDS)
        assert list(reader) == []
    csv_meta = json.loads(meta_path_for(output_csv).read_text(encoding="utf-8"))
    assert csv_meta["count"] == 0


def test_cli_errors_return_exit_code_1(tmp_path: Path) -> None:
    url = _database_url(tmp_path)
    asyncio.run(_prepare_with_seed(url))

    # Неизвестный формат.
    bad_format_output = tmp_path / "bad.txt"
    assert (
        main(
            [
                "--database-url",
                url,
                "--output",
                str(bad_format_output),
                "--format",
                "xml",
            ]
        )
        == 1
    )
    assert not bad_format_output.exists()

    # Нет --output без --dry-run.
    assert main(["--database-url", url]) == 1

    # Нет файла конфига.
    missing_config = tmp_path / "missing_sources.yaml"
    output = tmp_path / "config_error.jsonl"
    assert (
        main(
            [
                "--database-url",
                url,
                "--output",
                str(output),
                "--config",
                str(missing_config),
            ]
        )
        == 1
    )
    assert not output.exists()
    assert not meta_path_for(output).exists()
