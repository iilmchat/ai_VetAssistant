#!/usr/bin/env python
"""Экспорт адаптированного открытого каталога кормов (D-14, ODbL).

Скрипт выгружает только справочные (каталожные) корма:
``Food.user_id IS NULL`` и ``Food.source IN ('open_pet_food_facts', 'catalog')``.
Пользовательские, ручные (``manual``/``label_photo``/``curated``) и
непроверенные записи в выгрузку не попадают.

Форматы: JSONL (по умолчанию) и CSV. Рядом с файлом выгрузки создаётся
``<output>.meta.json`` с лицензией ODbL-1.0, ссылкой на лицензию, текстом
атрибуции, временем генерации в UTC, количеством строк и списком источников.
В JSONL-строках дополнительно присутствует поле ``_attribution``.

Примеры::

    # Посчитать строки без записи файлов
    python scripts/export_open_catalog.py --dry-run

    # Выгрузить каталог в JSONL вместе с meta-файлом
    python scripts/export_open_catalog.py --output data/nutrition_imports/open_catalog.jsonl

    # CSV, первые 500 записей, отдельный JSON-отчёт
    python scripts/export_open_catalog.py --format csv --limit 500 \\
        --output data/nutrition_imports/open_catalog.csv \\
        --report data/nutrition_imports/open_catalog_report.json

Коды выхода: 0 — успех, 1 — ошибка конфига/аргументов/БД/записи файла.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

# Скрипт должен работать и как `python scripts/export_open_catalog.py`,
# и как `python -m scripts.export_open_catalog`.
_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from app.database import Database  # noqa: E402
from app.nutrition.catalog import OPEN_PET_FOOD_FACTS  # noqa: E402
from app.nutrition.models import Food  # noqa: E402
from app.settings import get_app_settings  # noqa: E402
from configs.settings import PROJECT_ROOT  # noqa: E402
from data_pipeline.cli import configure_logging  # noqa: E402
from scripts.import_pet_food_facts import load_source_config  # noqa: E402

#: Источники, попадающие в открытый экспорт.
EXPORT_SOURCES: tuple[str, ...] = (OPEN_PET_FOOD_FACTS, "catalog")

#: Поддерживаемые форматы выгрузки.
EXPORT_FORMATS: tuple[str, ...] = ("jsonl", "csv")

#: Поля одной записи экспорта (в порядке колонок CSV).
EXPORT_FIELDS: tuple[str, ...] = (
    "source",
    "source_id",
    "brand",
    "product_name",
    "species",
    "life_stage",
    "form",
    "is_complete",
    "guaranteed_analysis",
    "kcal_me_per_kg",
    "ingredients",
    "aafco_statement",
    "source_url",
    "license",
    "last_verified_at",
    "confidence",
)

#: Колонки CSV: те же поля плюс обязательная атрибуция.
CSV_FIELDS: tuple[str, ...] = (*EXPORT_FIELDS, "_attribution")

#: Путь к реестру источников по умолчанию.
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "configs" / "nutrition" / "catalog_sources.yaml"

#: Размер батча при чтении из БД.
DEFAULT_BATCH_SIZE = 500


def _non_negative_int(value: str) -> int:
    """argparse-тип: целое число >= 0 (0 — без ограничения)."""
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"ожидалось целое число, получено {value!r}"
        ) from exc
    if parsed < 0:
        raise argparse.ArgumentTypeError("значение не может быть отрицательным")
    return parsed


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Разобрать аргументы командной строки."""
    parser = argparse.ArgumentParser(
        description=(
            "Экспортировать адаптированный открытый каталог кормов "
            "(open_pet_food_facts/catalog, user_id IS NULL) с ODbL-метаданными."
        ),
        epilog=(
            "Рядом с --output создаётся <output>.meta.json с лицензией, "
            "атрибуцией и количеством строк. Пользовательские и ручные корма "
            "не выгружаются."
        ),
    )
    parser.add_argument(
        "--database-url",
        default=None,
        metavar="URL",
        help="SQLAlchemy async URL (по умолчанию VET_API_DATABASE_URL)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        metavar="PATH",
        help="файл выгрузки; обязателен, если не указан --dry-run",
    )
    parser.add_argument(
        "--format",
        default="jsonl",
        metavar="{jsonl,csv}",
        help="формат выгрузки: jsonl (по умолчанию) или csv",
    )
    parser.add_argument(
        "--limit",
        type=_non_negative_int,
        default=0,
        metavar="N",
        help="максимум выгружаемых записей (0 — без ограничения)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="только посчитать количество записей, ничего не записывать",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        metavar="PATH",
        help="записать JSON-отчёт о запуске (counts, пути, лицензия)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        metavar="PATH",
        help=(
            "реестр источников YAML "
            "(по умолчанию configs/nutrition/catalog_sources.yaml)"
        ),
    )
    return parser.parse_args(argv)


def meta_path_for(output: Path) -> Path:
    """Путь к meta-файлу рядом с выгрузкой: ``<output>.meta.json``."""
    return output.with_name(f"{output.name}.meta.json")


def _isoformat_utc(value: datetime) -> str:
    """ISO-8601 в UTC с суффиксом ``Z`` (SQLite отдаёт naive datetime)."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _format_generated_at(value: datetime) -> str:
    """Время генерации в UTC с суффиксом ``Z``."""
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _decimal_to_float(value: Decimal | None) -> float | None:
    """Преобразовать Decimal из Numeric-колонок в JSON-число."""
    return float(value) if value is not None else None


def _record_from_food(
    food: Food,
    *,
    attribution: str,
    opff_license: str,
) -> dict[str, Any]:
    """Собрать словарь полей экспорта для одной строки ``Food``.

    Содержимое строк не логируется и используется только для записи файла.
    """
    license_value = food.license
    if license_value is None and food.source == OPEN_PET_FOOD_FACTS:
        license_value = opff_license
    record: dict[str, Any] = {
        "source": food.source,
        "source_id": food.source_id,
        "brand": food.brand,
        "product_name": food.product_name,
        "species": food.species,
        "life_stage": food.life_stage,
        "form": food.form,
        "is_complete": food.is_complete,
        "guaranteed_analysis": dict(food.guaranteed_analysis or {}),
        "kcal_me_per_kg": _decimal_to_float(food.kcal_me_per_kg),
        "ingredients": food.ingredients,
        "aafco_statement": food.aafco_statement,
        "source_url": food.source_url,
        "license": license_value,
        "last_verified_at": (
            _isoformat_utc(food.last_verified_at)
            if food.last_verified_at is not None
            else None
        ),
        "confidence": _decimal_to_float(food.confidence),
        "_attribution": attribution,
    }
    return record


def _csv_value(value: Any) -> str:
    """Сериализовать значение для CSV: JSON-поля — JSON-строкой."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return str(value)


def _export_filters() -> tuple[Any, ...]:
    """Условия отбора: пользовательские корма и protected-источники исключены."""
    return (
        Food.user_id.is_(None),
        Food.source.in_(EXPORT_SOURCES),
    )


async def count_catalog_foods(
    session: AsyncSession,
    *,
    limit: int = 0,
) -> int:
    """Посчитать количество записей в выгрузке с учётом ``limit``."""
    total_result = await session.execute(
        select(func.count()).select_from(Food).where(*_export_filters())
    )
    total = int(total_result.scalar_one())
    if limit > 0:
        return min(total, limit)
    return total


async def iter_catalog_foods(
    session: AsyncSession,
    *,
    limit: int = 0,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> AsyncIterator[Food]:
    """Потоково читать каталожные корма батчами в стабильном порядке.

    Сортировка: ``brand, product_name, id``. ``limit > 0`` ограничивает
    общее число возвращаемых строк.
    """
    if batch_size <= 0:
        raise ValueError("batch_size должен быть > 0")
    base = select(Food).where(*_export_filters()).order_by(
        Food.brand,
        Food.product_name,
        Food.id,
    )
    offset = 0
    remaining = limit if limit > 0 else None

    while True:
        if remaining is not None:
            if remaining <= 0:
                break
            current_batch = min(batch_size, remaining)
        else:
            current_batch = batch_size

        statement = base.limit(current_batch).offset(offset)
        result = await session.execute(statement)
        rows = list(result.scalars().all())
        if not rows:
            break
        for food in rows:
            yield food
        offset += len(rows)
        if remaining is not None:
            remaining -= len(rows)
        if len(rows) < current_batch:
            break


def _write_jsonl_record(
    writer: Any,
    record: Mapping[str, Any],
) -> None:
    """Записать одну JSONL-строку."""
    writer.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


async def export_catalog(
    session: AsyncSession,
    *,
    output: Path,
    export_format: str,
    attribution: str,
    opff_license: str,
    limit: int = 0,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> tuple[int, list[str]]:
    """Записать выгрузку в ``output`` и вернуть ``(count, sources)``.

    Файл пишется потоково: в памяти держится только текущий батч.
    """
    output.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    seen_sources: set[str] = set()

    if export_format == "jsonl":
        with output.open("w", encoding="utf-8", newline="\n") as handle:
            async for food in iter_catalog_foods(
                session,
                limit=limit,
                batch_size=batch_size,
            ):
                record = _record_from_food(
                    food,
                    attribution=attribution,
                    opff_license=opff_license,
                )
                _write_jsonl_record(handle, record)
                count += 1
                seen_sources.add(food.source)
    elif export_format == "csv":
        with output.open("w", encoding="utf-8", newline="") as handle:
            csv_writer = csv.writer(handle)
            csv_writer.writerow(CSV_FIELDS)
            async for food in iter_catalog_foods(
                session,
                limit=limit,
                batch_size=batch_size,
            ):
                record = _record_from_food(
                    food,
                    attribution=attribution,
                    opff_license=opff_license,
                )
                csv_writer.writerow(
                    [_csv_value(record.get(field)) for field in CSV_FIELDS]
                )
                count += 1
                seen_sources.add(food.source)
    else:  # pragma: no cover - защита от вызова в обход валидации
        raise ValueError(f"неизвестный формат экспорта: {export_format!r}")

    return count, sorted(seen_sources)


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    """Записать JSON-файл, создав родительские каталоги."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _build_meta(
    *,
    source_config: Mapping[str, str],
    generated_at: datetime,
    count: int,
    sources: Sequence[str],
    export_format: str,
    limit: int,
) -> dict[str, Any]:
    """Собрать содержимое ``<output>.meta.json``."""
    return {
        "license": source_config["license"],
        "license_url": source_config["license_url"],
        "attribution_text": source_config["attribution_text"],
        "generated_at": _format_generated_at(generated_at),
        "format": export_format,
        "limit": limit,
        "count": count,
        "sources": list(sources),
    }


def _build_report(
    *,
    source_config: Mapping[str, str],
    generated_at: datetime,
    count: int,
    sources: Sequence[str],
    export_format: str,
    limit: int,
    dry_run: bool,
    output: Path | None,
    meta_path: Path | None,
) -> dict[str, Any]:
    """Собрать JSON-отчёт о запуске экспорта (без содержимого строк)."""
    return {
        "generated_at": _format_generated_at(generated_at),
        "dry_run": dry_run,
        "format": export_format,
        "limit": limit,
        "count": count,
        "sources": list(sources),
        "output": str(output) if output is not None else None,
        "meta": str(meta_path) if meta_path is not None else None,
        "license": {
            "name": source_config["license"],
            "url": source_config["license_url"],
            "attribution": source_config["attribution_text"],
        },
    }


async def _run(args: argparse.Namespace) -> int:
    """Асинхронная реализация экспорта."""
    generated_at = datetime.now(UTC)
    export_format = str(args.format).strip().lower()
    limit = int(args.limit)
    dry_run = bool(args.dry_run)
    output: Path | None = args.output
    report_path: Path | None = args.report

    if export_format not in EXPORT_FORMATS:
        logger.error(
            "Неизвестный формат экспорта {!r}; поддерживаются: {}",
            args.format,
            ", ".join(EXPORT_FORMATS),
        )
        return 1
    if not dry_run and output is None:
        logger.error("Укажите --output PATH или запустите с --dry-run")
        return 1

    try:
        source_config = load_source_config(args.config, OPEN_PET_FOOD_FACTS)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        logger.error("Ошибка конфига источников: {}", exc)
        return 1

    database_url = args.database_url or get_app_settings().database_url
    database = Database(database_url)
    count = 0
    sources: list[str] = []
    meta_written: Path | None = None

    try:
        async with database.session() as session:
            if dry_run:
                count = await count_catalog_foods(session, limit=limit)
            else:
                assert output is not None  # проверено выше
                count, sources = await export_catalog(
                    session,
                    output=output,
                    export_format=export_format,
                    attribution=source_config["attribution_text"],
                    opff_license=source_config["license"],
                    limit=limit,
                )
    except (OSError, ValueError, SQLAlchemyError) as exc:
        logger.error("Экспорт каталога не выполнен: {}", exc)
        return 1
    finally:
        await database.dispose()

    if not dry_run:
        assert output is not None
        meta_written = meta_path_for(output)
        meta = _build_meta(
            source_config=source_config,
            generated_at=generated_at,
            count=count,
            sources=sources,
            export_format=export_format,
            limit=limit,
        )
        try:
            _write_json(meta_written, meta)
        except OSError as exc:
            logger.error("Не удалось записать meta-файл {}: {}", meta_written, exc)
            return 1

    if report_path is not None:
        report = _build_report(
            source_config=source_config,
            generated_at=generated_at,
            count=count,
            sources=sources,
            export_format=export_format,
            limit=limit,
            dry_run=dry_run,
            output=output,
            meta_path=meta_written,
        )
        try:
            _write_json(report_path, report)
        except OSError as exc:
            logger.error("Не удалось записать отчёт {}: {}", report_path, exc)
            return 1
        logger.info("Отчёт записан: {}", report_path)

    if dry_run:
        logger.info("dry-run: записей к экспорту: {}", count)
    else:
        logger.info(
            "Экспортировано записей: {} → {}",
            count,
            output,
        )
        logger.info("Meta-файл: {}", meta_written)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа CLI."""
    args = parse_args(argv)
    configure_logging()
    try:
        return asyncio.run(_run(args))
    except Exception as exc:  # последняя защита CLI: не роняем процесс трейсом
        logger.exception("Непредвиденная ошибка экспорта каталога: {}", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
