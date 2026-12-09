#!/usr/bin/env python
"""Импорт нутриентной базы ингредиентов из USDA FDC (T-216).

Скрипт читает локальный дамп Foundation/SR Legacy (JSON-массив или JSONL),
нормализует записи через ``app.nutrition.ingredients`` и вставляет их в
``ingredients`` с провенансом: ``source_id`` реестра ``usda_fdc``,
``source_ref`` (fdcId), ``confidence`` и ``safety_flags``. Реестр источников
``catalog_sources`` обновляется upsert-ом по имени.

Сеть не используется: ``--input`` указывает на локальный файл.

Примеры::

    # Посчитать статистику без записи в БД
    python scripts/import_usda_ingredients.py --input data/fdc.json --dry-run

    # Импортировать первые 500 записей
    python scripts/import_usda_ingredients.py --input data/fdc.jsonl --limit 500

    # Обновить ранее импортированные записи USDA FDC
    python scripts/import_usda_ingredients.py --input data/fdc.json \\
        --update-existing --report reports/ingredients_import.json

Коды выхода: 0 — успех, 1 — ошибка файла/БД, 2 — неверные аргументы.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from loguru import logger
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import Database
from app.nutrition.ingredients import (
    DEFAULT_MAPPING_PATH,
    IngredientProfile,
    iter_usda_foods,
    parse_usda_food,
    quality_score,
    to_orm_values,
)
from app.nutrition.models import CatalogSource, Ingredient
from app.settings import get_app_settings
from data_pipeline.cli import configure_logging

#: Имя источника в ``catalog_sources``.
USDA_FDC = "usda_fdc"

#: Публичный адрес USDA FoodData Central.
USDA_FDC_URL = "https://fdc.nal.usda.gov/"

#: Лицензия FDC: public domain (CC0 1.0).
USDA_FDC_LICENSE = "CC0-1.0"

#: Ссылка на текст лицензии.
USDA_FDC_LICENSE_URL = "https://creativecommons.org/publicdomain/zero/1.0/"

#: Обязательная атрибуция USDA ARS.
USDA_FDC_ATTRIBUTION = (
    "U.S. Department of Agriculture, Agricultural Research Service. "
    "FoodData Central."
)

#: Нутриенты, отсутствие которых важно для отчёта.
KEY_NUTRIENTS: tuple[str, ...] = (
    "kcal",
    "protein",
    "fat",
    "calcium",
    "phosphorus",
    "taurine",
    "arachidonic_acid",
    "vitamin_a",
    "vitamin_d",
    "vitamin_e",
    "omega3",
)

#: Размер батча для периодического flush при потоковом импорте.
BATCH_SIZE = 100


@dataclass
class ImportStats:
    """Счётчики одного запуска импорта."""

    read: int = 0
    valid: int = 0
    inserted: int = 0
    updated: int = 0
    would_insert: int = 0
    would_update: int = 0
    translated: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    categories: dict[str, int] = field(default_factory=dict)
    missing: dict[str, int] = field(default_factory=dict)
    quality: dict[str, int] = field(default_factory=dict)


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
            "Импортировать USDA FoodData Central (CC0-1.0) в таблицу "
            "ingredients с провенансом и обновить реестр catalog_sources."
        ),
        epilog=(
            "Импорт не перезаписывает ручные/курируемые ингредиенты "
            "(source_id IS NULL). Для повторного обновления записей USDA "
            "используйте --update-existing."
        ),
    )
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        metavar="PATH",
        help="локальный дамп FDC: JSON-массив/объект или JSONL",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="только посчитать статистику, ничего не писать в БД",
    )
    parser.add_argument(
        "--limit",
        type=_non_negative_int,
        default=0,
        metavar="N",
        help="максимум прочитанных сырых записей (0 — без ограничения)",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        metavar="URL",
        help="SQLAlchemy async URL (по умолчанию VET_API_DATABASE_URL)",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        metavar="PATH",
        help="записать JSON-отчёт о покрытии и качестве",
    )
    parser.add_argument(
        "--mapping",
        type=Path,
        default=DEFAULT_MAPPING_PATH,
        metavar="PATH",
        help=(
            "YAML-маппинг nutrient number/категорий/переводов "
            "(по умолчанию configs/nutrition/ingredient_mapping.yaml)"
        ),
    )
    parser.add_argument(
        "--update-existing",
        action="store_true",
        help=(
            "обновлять ранее импортированные записи USDA FDC с тем же "
            "source_ref; ручные/курируемые записи не трогаются"
        ),
    )
    return parser.parse_args(argv)


def load_mapping(path: Path) -> Mapping[str, Any]:
    """Прочитать и проверить YAML-маппинг ингредиентов.

    Raises:
        ValueError: файл не найден, YAML некорректен или нет обязательных
            секций ``nutrient_numbers``/``translations``.
    """
    if not path.exists():
        raise ValueError(f"маппинг не найден: {path}")

    payload: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise ValueError(f"ожидался YAML-объект в {path}")

    mapping = dict(payload)
    numbers = mapping.get("nutrient_numbers")
    if not isinstance(numbers, Mapping) or not numbers:
        raise ValueError(f"в {path} нет непустой секции nutrient_numbers")
    translations = mapping.get("translations")
    if not isinstance(translations, list) or not translations:
        raise ValueError(f"в {path} нет непустого списка translations")
    return mapping


def translation_count(mapping: Mapping[str, Any]) -> int:
    """Сколько переводов описано в маппинге."""
    translations = mapping.get("translations")
    return len(translations) if isinstance(translations, list) else 0


def _skip(stats: ImportStats, reason: str) -> None:
    stats.skipped[reason] = stats.skipped.get(reason, 0) + 1


def _skip_reason(raw: Mapping[str, Any]) -> str:
    """Причина пропуска записи после ``parse_usda_food`` вернул ``None``."""
    description = raw.get("description")
    if not isinstance(description, str) or not description.strip():
        return "missing_name"
    return "missing_nutrients"


def _quality_bucket(score: float) -> str:
    """Корзина распределения confidence для отчёта."""
    if score >= 0.999:
        return "1.00"
    if score >= 0.75:
        return "0.75-0.99"
    if score >= 0.50:
        return "0.50-0.74"
    if score >= 0.25:
        return "0.25-0.49"
    return "0.00-0.24"


def _record_profile(stats: ImportStats, profile: IngredientProfile) -> None:
    """Учесть категорию, пропуски нутриентов, перевод и качество."""
    stats.categories[profile.category] = stats.categories.get(profile.category, 0) + 1
    for name in KEY_NUTRIENTS:
        if profile.nutrients.get(name) is None:
            stats.missing[name] = stats.missing.get(name, 0) + 1
    if profile.name_ru != profile.name_en:
        stats.translated += 1
    bucket = _quality_bucket(quality_score(profile))
    stats.quality[bucket] = stats.quality.get(bucket, 0) + 1


def _plan_action(
    candidates: Sequence[Ingredient],
    *,
    source_id: int | None,
    source_ref: str | None,
    update_existing: bool,
) -> str:
    """Решить, что делать с ингредиентом: insert/update или причина пропуска."""
    if any(ingredient.source_id is None for ingredient in candidates):
        return "protected_source"

    same_source = [
        ingredient
        for ingredient in candidates
        if ingredient.source_id == source_id
        and ingredient.source_ref == source_ref
    ]
    if same_source:
        return "update" if update_existing else "already_exists"
    if candidates:
        # Та же пара (name_en, basis) уже занята другим источником/записью.
        return "source_conflict"
    return "insert"


def _apply_profile(ingredient: Ingredient, profile: IngredientProfile) -> None:
    """Перезаписать нутриентные поля записи, сохранив ``source_id``."""
    for key, value in to_orm_values(profile).items():
        setattr(ingredient, key, value)


async def _process_records(
    *,
    path: Path,
    mapping: Mapping[str, Any],
    stats: ImportStats,
    existing: Mapping[tuple[str, str], Sequence[Ingredient]],
    dry_run: bool,
    update_existing: bool,
    limit: int,
    source_id: int | None,
    session: AsyncSession | None,
) -> None:
    """Пройти по дампу, посчитать статистику и выполнить запись батчами."""
    seen: set[tuple[str, str]] = set()

    for index, raw in enumerate(iter_usda_foods(path)):
        if limit > 0 and index >= limit:
            break
        stats.read += 1

        profile = parse_usda_food(raw, mapping=mapping)
        if profile is None:
            _skip(stats, _skip_reason(raw))
            continue

        stats.valid += 1
        key = (profile.name_en, profile.basis)
        if key in seen:
            _skip(stats, "duplicate_in_input")
            continue
        seen.add(key)
        _record_profile(stats, profile)

        candidates = existing.get(key, ())
        action = _plan_action(
            candidates,
            source_id=source_id,
            source_ref=profile.source_ref,
            update_existing=update_existing,
        )

        if action == "insert":
            if dry_run:
                stats.would_insert += 1
                continue
            if session is None:  # pragma: no cover - защита контракта
                raise RuntimeError("session обязательна для записи")
            session.add(
                Ingredient(
                    source_id=source_id,
                    **to_orm_values(profile),
                )
            )
            stats.inserted += 1
            if stats.inserted % BATCH_SIZE == 0:
                # Промежуточный flush ограничивает размер грязной сессии.
                await session.flush()
        elif action == "update":
            if dry_run:
                stats.would_update += 1
                continue
            if session is None:  # pragma: no cover - защита контракта
                raise RuntimeError("session обязательна для записи")
            target = next(
                ingredient
                for ingredient in candidates
                if ingredient.source_id == source_id
                and ingredient.source_ref == profile.source_ref
            )
            _apply_profile(target, profile)
            stats.updated += 1
        else:
            _skip(stats, action)


async def _existing_ingredients(
    session: AsyncSession,
) -> dict[tuple[str, str], list[Ingredient]]:
    """Сгруппировать существующие ингредиенты по ``(name_en, basis)``."""
    result = await session.execute(select(Ingredient))
    grouped: dict[tuple[str, str], list[Ingredient]] = {}
    for ingredient in result.scalars().all():
        grouped.setdefault((ingredient.name_en, ingredient.basis), []).append(
            ingredient
        )
    return grouped


async def _load_existing(
    database: Database,
) -> tuple[dict[tuple[str, str], list[Ingredient]], int | None]:
    """Прочитать существующие записи и id источника для dry-run."""
    try:
        async with database.session() as session:
            existing = await _existing_ingredients(session)
            result = await session.execute(
                select(CatalogSource).where(CatalogSource.name == USDA_FDC)
            )
            source = result.scalar_one_or_none()
            return existing, source.id if source is not None else None
    except SQLAlchemyError as exc:
        logger.warning("Не удалось прочитать существующие ингредиенты: {}", exc)
        return {}, None


async def _upsert_source(
    session: AsyncSession,
    *,
    synced_at: datetime,
) -> CatalogSource:
    """Создать или обновить запись ``catalog_sources`` для USDA FDC."""
    result = await session.execute(
        select(CatalogSource).where(CatalogSource.name == USDA_FDC)
    )
    source = result.scalar_one_or_none()
    if source is None:
        source = CatalogSource(
            name=USDA_FDC,
            url=USDA_FDC_URL,
            license=USDA_FDC_LICENSE,
            license_url=USDA_FDC_LICENSE_URL,
            attribution_text=USDA_FDC_ATTRIBUTION,
        )
        session.add(source)
    else:
        source.url = USDA_FDC_URL
        source.license = USDA_FDC_LICENSE
        source.license_url = USDA_FDC_LICENSE_URL
        source.attribution_text = USDA_FDC_ATTRIBUTION

    source.last_sync_at = synced_at
    await session.flush()
    return source


def _build_report(
    *,
    stats: ImportStats,
    input_path: Path,
    mapping: Mapping[str, Any],
    dry_run: bool,
    limit: int,
    generated_at: datetime,
) -> dict[str, Any]:
    """Собрать JSON-отчёт о покрытии, качестве и лицензии."""
    translations = translation_count(mapping)
    coverage = (
        round(stats.translated / stats.valid, 4) if stats.valid else 0.0
    )
    return {
        "generated_at": generated_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "dry_run": dry_run,
        "source": USDA_FDC,
        "input": str(input_path),
        "limit": limit,
        "counts": {
            "read": stats.read,
            "valid": stats.valid,
            "inserted": stats.inserted,
            "updated": stats.updated,
            "would_insert": stats.would_insert,
            "would_update": stats.would_update,
        },
        "skipped_by_reason": dict(sorted(stats.skipped.items())),
        "categories": dict(sorted(stats.categories.items())),
        "missing_key_nutrients": dict(sorted(stats.missing.items())),
        "quality_distribution": dict(sorted(stats.quality.items())),
        "mapping": {
            "translations": translations,
            "matched": stats.translated,
            "coverage": coverage,
        },
        "license": {
            "name": USDA_FDC_LICENSE,
            "url": USDA_FDC_LICENSE_URL,
            "attribution": USDA_FDC_ATTRIBUTION,
        },
    }


def _write_report(path: Path, report: Mapping[str, Any]) -> None:
    """Записать отчёт JSON, создав родительские каталоги."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _log_summary(stats: ImportStats, *, dry_run: bool) -> None:
    """Вывести итоговую статистику через loguru (без print)."""
    mode = "dry-run" if dry_run else "импорт"
    logger.info(
        "{}: прочитано {}, валидных {}, вставлено {}, обновлено {}",
        mode,
        stats.read,
        stats.valid,
        stats.inserted,
        stats.updated,
    )
    if dry_run:
        logger.info(
            "dry-run: будет вставлено {}, будет обновлено {}",
            stats.would_insert,
            stats.would_update,
        )
    if stats.skipped:
        reasons = ", ".join(
            f"{reason}={count}" for reason, count in sorted(stats.skipped.items())
        )
        logger.info("Пропущено: {}", reasons)
    logger.info(
        "Категории: {}; распределение качества: {}",
        dict(sorted(stats.categories.items())),
        dict(sorted(stats.quality.items())),
    )


async def _run(args: argparse.Namespace) -> int:
    """Асинхронная реализация импорта."""
    generated_at = datetime.now(UTC)
    database_url = args.database_url or get_app_settings().database_url

    try:
        mapping = load_mapping(args.mapping)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        logger.error("Ошибка маппинга ингредиентов: {}", exc)
        return 2

    input_path: Path = args.input

    stats = ImportStats()
    database = Database(database_url)
    try:
        if args.dry_run:
            existing, source_id = await _load_existing(database)
            await _process_records(
                path=input_path,
                mapping=mapping,
                stats=stats,
                existing=existing,
                dry_run=True,
                update_existing=args.update_existing,
                limit=args.limit,
                source_id=source_id,
                session=None,
            )
        else:
            await database.create_tables()
            async with database.session() as session:
                source = await _upsert_source(session, synced_at=generated_at)
                existing = await _existing_ingredients(session)
                await _process_records(
                    path=input_path,
                    mapping=mapping,
                    stats=stats,
                    existing=existing,
                    dry_run=False,
                    update_existing=args.update_existing,
                    limit=args.limit,
                    source_id=source.id,
                    session=session,
                )
                await session.commit()
    except (OSError, ValueError, SQLAlchemyError) as exc:
        logger.error("Импорт ингредиентов не выполнен: {}", exc)
        return 1
    finally:
        await database.dispose()

    report = _build_report(
        stats=stats,
        input_path=input_path,
        mapping=mapping,
        dry_run=bool(args.dry_run),
        limit=int(args.limit),
        generated_at=generated_at,
    )
    if args.report is not None:
        try:
            _write_report(args.report, report)
        except OSError as exc:
            logger.error("Не удалось записать отчёт {}: {}", args.report, exc)
            return 1
        logger.info("Отчёт записан: {}", args.report)

    _log_summary(stats, dry_run=bool(args.dry_run))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа CLI."""
    args = parse_args(argv)
    configure_logging()
    if not args.input.exists():
        logger.error("Входной файл не найден: {}", args.input)
        return 1
    try:
        return asyncio.run(_run(args))
    except Exception as exc:  # последняя защита CLI: не роняем процесс трейсом
        logger.exception("Непредвиденная ошибка импорта ингредиентов: {}", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
