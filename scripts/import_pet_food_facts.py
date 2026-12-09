#!/usr/bin/env python
"""Импорт каталога Open Pet Food Facts в ``foods`` (T-215).

Скрипт читает локальный дамп JSONL/JSON, нормализует продукты через
``app.nutrition.catalog`` и вставляет их в ``foods`` с провенансом:
``source='open_pet_food_facts'``, ``source_id`` (штрихкод), ``license='ODbL-1.0'``,
``source_url`` и ``last_verified_at``. Реестр источников ``catalog_sources``
обновляется upsert-ом по имени.

По умолчанию сеть не используется. ``--download-sample`` явно включает
загрузку небольшой выборки через API v3 OPFF.

Примеры::

    # Проверить локальный дамп без записи в БД
    python scripts/import_pet_food_facts.py --input data/opff.jsonl --dry-run

    # Импортировать первые 500 продуктов по России
    python scripts/import_pet_food_facts.py --input data/opff.jsonl \\
        --country russia --limit 500

    # Обновить ранее импортированные записи каталога
    python scripts/import_pet_food_facts.py --input data/opff.jsonl \\
        --update-existing --report reports/catalog_import.json

Коды выхода: 0 — успех, 1 — ошибка файла/БД, 2 — неверные аргументы.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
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
from app.nutrition.catalog import (
    OPEN_PET_FOOD_FACTS,
    CatalogProduct,
    iter_raw_records,
    parse_opff_product,
    product_skip_reason,
    to_food_values,
)
from app.nutrition.models import CatalogSource, Food
from app.settings import get_app_settings
from configs.settings import PROJECT_ROOT
from data_pipeline.cli import configure_logging

#: Источники, которые импортёр никогда не перезаписывает.
PROTECTED_SOURCES: frozenset[str] = frozenset(
    {"manual", "label_photo", "curated"}
)

#: Путь к реестру источников по умолчанию.
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "configs" / "nutrition" / "catalog_sources.yaml"

#: URL поиска API v3 для ``--download-sample``.
OPFF_API_SEARCH_URL = "https://world.openpetfoodfacts.org/api/v3/search"


@dataclass
class ImportStats:
    """Счётчики одного запуска импорта."""

    read: int = 0
    valid: int = 0
    inserted: int = 0
    updated: int = 0
    would_insert: int = 0
    would_update: int = 0
    missing_kcal: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    brands: dict[str, int] = field(default_factory=dict)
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
            "Импортировать Open Pet Food Facts (ODbL-1.0) в таблицу foods "
            "с провенансом и обновить реестр catalog_sources."
        ),
        epilog=(
            "Импорт не перезаписывает manual/label_photo/curated. "
            "Для повторного обновления каталога используйте --update-existing."
        ),
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=None,
        metavar="PATH",
        help="локальный дамп OPFF: JSONL или JSON-массив",
    )
    parser.add_argument(
        "--download-sample",
        action="store_true",
        help=(
            "явно скачать небольшую выборку через API v3 OPFF "
            "(по умолчанию сеть не используется)"
        ),
    )
    parser.add_argument(
        "--country",
        default="russia",
        metavar="COUNTRY",
        help="фильтр по стране (russia, all); записи без страны не отбрасываются",
    )
    parser.add_argument(
        "--limit",
        type=_non_negative_int,
        default=0,
        metavar="N",
        help="максимум прочитанных сырых записей (0 — без ограничения)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="только посчитать статистику, ничего не писать в БД",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        metavar="URL",
        help="SQLAlchemy async URL (по умолчанию VET_API_DATABASE_URL)",
    )
    parser.add_argument(
        "--source-url",
        default=None,
        metavar="URL",
        help="переопределить URL источника в catalog_sources",
    )
    parser.add_argument(
        "--update-existing",
        action="store_true",
        help=(
            "обновлять ранее импортированные записи OPFF; "
            "manual/label_photo/curated не трогаются"
        ),
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        metavar="PATH",
        help="записать JSON-отчёт о покрытии и качестве",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        metavar="PATH",
        help="реестр источников YAML (по умолчанию configs/nutrition/catalog_sources.yaml)",
    )
    return parser.parse_args(argv)


def load_source_config(path: Path, name: str) -> dict[str, str]:
    """Прочитать запись источника из YAML и проверить обязательные поля.

    Raises:
        ValueError: файл не найден, YAML некорректен или у источника нет
            обязательных url/license/license_url/attribution_text.
    """
    if not path.exists():
        raise ValueError(f"конфиг источников не найден: {path}")

    payload: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise ValueError(f"ожидался YAML-объект в {path}")

    sources = payload.get("sources")
    if not isinstance(sources, list):
        raise ValueError(f"в {path} нет списка sources")

    required = ("url", "license", "license_url", "attribution_text")
    for entry in sources:
        if not isinstance(entry, Mapping) or entry.get("name") != name:
            continue
        result: dict[str, str] = {"name": name}
        for key in required:
            value = entry.get(key)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"у источника {name!r} пустое поле {key}")
            result[key] = value.strip()
        notes = entry.get("notes")
        if isinstance(notes, str) and notes.strip():
            result["notes"] = notes.strip()
        return result

    raise ValueError(f"источник {name!r} не найден в {path}")


def _country_aliases(country: str) -> tuple[str, ...]:
    """Псевдонимы страны для сравнения с тегами OPFF."""
    normalized = country.strip().casefold()
    if normalized in {"russia", "russian", "ru", "рф", "россия"}:
        return ("russia", "russian", "росси", "рф")
    return (normalized,)


def _country_text(raw: Mapping[str, Any]) -> str:
    """Склеить страновые поля записи OPFF."""
    parts: list[str] = []
    for key in (
        "countries_tags",
        "countries",
        "countries_tags_en",
        "origins_tags",
        "manufacturing_places",
    ):
        value = raw.get(key)
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, (list, tuple)):
            parts.extend(item for item in value if isinstance(item, str))
    return " ".join(parts).casefold()


def _matches_country(raw: Mapping[str, Any], country: str) -> bool:
    """Проверить страну; запись без страновых данных считается подходящей.

    Так локальные тестовые дампы и старые выгрузки без ``countries_tags``
    не теряются из-за фильтра. ``all``/пустая строка отключают фильтр.
    """
    if not country.strip() or country.strip().casefold() in {"all", "any", "world"}:
        return True
    text = _country_text(raw)
    if not text:
        return True
    return any(alias in text for alias in _country_aliases(country))


def _download_sample(destination: Path, *, country: str, limit: int) -> int:
    """Скачать небольшую выборку OPFF через API v3 и сохранить в JSONL.

    Возвращает число записанных продуктов. Сеть используется только при
    явном ``--download-sample``.
    """
    import httpx

    page_size = limit if 0 < limit <= 100 else 20
    params: dict[str, Any] = {"page_size": page_size}
    normalized_country = country.strip().casefold()
    if normalized_country and normalized_country not in {"all", "any", "world"}:
        params["countries_tags"] = (
            country if ":" in country else f"en:{country}"
        )
    logger.info("Загрузка выборки OPFF: {} ({} шт.)", OPFF_API_SEARCH_URL, page_size)
    response = httpx.get(
        OPFF_API_SEARCH_URL,
        params=params,
        timeout=30.0,
        follow_redirects=True,
    )
    response.raise_for_status()

    payload: Any = response.json()
    products = payload.get("products") if isinstance(payload, Mapping) else None
    if not isinstance(products, list):
        products = []

    destination.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        json.dumps(item, ensure_ascii=False)
        for item in products
        if isinstance(item, Mapping)
    ]
    destination.write_text(
        "\n".join(lines) + ("\n" if lines else ""),
        encoding="utf-8",
    )
    logger.info("Сохранено записей выборки: {} → {}", len(lines), destination)
    return len(lines)


def _skip(stats: ImportStats, reason: str) -> None:
    stats.skipped[reason] = stats.skipped.get(reason, 0) + 1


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


def _record_quality(stats: ImportStats, product: CatalogProduct) -> None:
    """Учесть бренд, калорийность и качество валидного продукта."""
    stats.brands[product.brand] = stats.brands.get(product.brand, 0) + 1
    if product.kcal_me_per_kg is None:
        stats.missing_kcal += 1
    bucket = _quality_bucket(product.confidence)
    stats.quality[bucket] = stats.quality.get(bucket, 0) + 1


def _plan_action(
    candidates: Sequence[Food],
    *,
    update_existing: bool,
) -> str:
    """Решить, что делать с продуктом: insert/update или причина пропуска."""
    if any(
        food.source in PROTECTED_SOURCES or food.user_id is not None
        for food in candidates
    ):
        return "protected_source"

    opff = next((food for food in candidates if food.source == OPEN_PET_FOOD_FACTS), None)
    if opff is not None:
        return "update" if update_existing else "already_exists"
    if candidates:
        # Тот же штрихкод уже есть у другого справочного источника.
        return "source_conflict"
    return "insert"


def _apply_product(food: Food, product: CatalogProduct, verified_at: datetime) -> None:
    """Перезаписать поля каталога, не меняя пользовательскую привязку."""
    for key, value in to_food_values(product).items():
        setattr(food, key, value)
    food.user_id = None
    food.last_verified_at = verified_at


def _process_records(
    *,
    path: Path,
    stats: ImportStats,
    existing: Mapping[str, Sequence[Food]],
    dry_run: bool,
    update_existing: bool,
    country: str,
    limit: int,
    verified_at: datetime,
    session: AsyncSession | None,
) -> None:
    """Пройти по дампу, посчитать статистику и выполнить запись."""
    seen: set[str] = set()

    for index, raw in enumerate(iter_raw_records(path)):
        if limit > 0 and index >= limit:
            break
        stats.read += 1

        if not _matches_country(raw, country):
            _skip(stats, "country_filter")
            continue

        reason = product_skip_reason(raw)
        if reason is not None:
            _skip(stats, reason)
            continue

        product = parse_opff_product(raw)
        if product is None:  # pragma: no cover - защита от рассинхронизации
            _skip(stats, "unparseable")
            continue

        stats.valid += 1
        if product.source_id in seen:
            _skip(stats, "duplicate_in_input")
            continue
        seen.add(product.source_id)
        _record_quality(stats, product)

        candidates = existing.get(product.source_id, ())
        action = _plan_action(candidates, update_existing=update_existing)

        if action == "insert":
            if dry_run:
                stats.would_insert += 1
                continue
            if session is None:  # pragma: no cover - защита контракта
                raise RuntimeError("session обязательна для записи")
            session.add(
                Food(
                    user_id=None,
                    last_verified_at=verified_at,
                    **to_food_values(product),
                )
            )
            stats.inserted += 1
        elif action == "update":
            if dry_run:
                stats.would_update += 1
                continue
            if session is None:  # pragma: no cover - защита контракта
                raise RuntimeError("session обязательна для записи")
            opff = next(
                food
                for food in candidates
                if food.source == OPEN_PET_FOOD_FACTS
            )
            _apply_product(opff, product, verified_at)
            stats.updated += 1
        else:
            _skip(stats, action)


async def _existing_foods(session: AsyncSession) -> dict[str, list[Food]]:
    """Сгруппировать существующие корма по ``source_id``."""
    result = await session.execute(select(Food).where(Food.source_id.is_not(None)))
    grouped: dict[str, list[Food]] = {}
    for food in result.scalars().all():
        if food.source_id:
            grouped.setdefault(food.source_id, []).append(food)
    return grouped


async def _load_existing(database: Database) -> dict[str, list[Food]]:
    """Прочитать существующие корма для dry-run без изменения схемы."""
    try:
        async with database.session() as session:
            return await _existing_foods(session)
    except SQLAlchemyError as exc:
        logger.warning("Не удалось прочитать существующие корма: {}", exc)
        return {}


async def _upsert_source(
    session: AsyncSession,
    config: Mapping[str, str],
    *,
    source_url: str | None,
    synced_at: datetime,
) -> CatalogSource:
    """Создать или обновить запись реестра источников по имени."""
    result = await session.execute(
        select(CatalogSource).where(CatalogSource.name == OPEN_PET_FOOD_FACTS)
    )
    source = result.scalar_one_or_none()
    if source is None:
        source = CatalogSource(
            name=OPEN_PET_FOOD_FACTS,
            url=source_url or config["url"],
            license=config["license"],
            license_url=config["license_url"],
            attribution_text=config["attribution_text"],
            notes=config.get("notes"),
        )
        session.add(source)
    else:
        source.url = source_url or config["url"]
        source.license = config["license"]
        source.license_url = config["license_url"]
        source.attribution_text = config["attribution_text"]
        source.notes = config.get("notes")

    source.last_sync_at = synced_at
    await session.flush()
    return source


def _build_report(
    *,
    stats: ImportStats,
    input_path: Path,
    source_config: Mapping[str, str],
    dry_run: bool,
    country: str,
    limit: int,
    generated_at: datetime,
) -> dict[str, Any]:
    """Собрать JSON-отчёт о покрытии, качестве и лицензии."""
    top_brands = sorted(
        stats.brands.items(),
        key=lambda item: (-item[1], item[0].casefold()),
    )[:10]
    return {
        "generated_at": generated_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "dry_run": dry_run,
        "source": OPEN_PET_FOOD_FACTS,
        "input": str(input_path),
        "country": country,
        "limit": limit,
        "counts": {
            "read": stats.read,
            "valid": stats.valid,
            "inserted": stats.inserted,
            "updated": stats.updated,
            "would_insert": stats.would_insert,
            "would_update": stats.would_update,
            "missing_kcal": stats.missing_kcal,
        },
        "skipped_by_reason": dict(sorted(stats.skipped.items())),
        "top_brands": [
            {"brand": brand, "count": count} for brand, count in top_brands
        ],
        "quality_distribution": dict(sorted(stats.quality.items())),
        "license": {
            "name": source_config["license"],
            "url": source_config["license_url"],
            "attribution": source_config["attribution_text"],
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
        "Без kcal: {}; распределение качества: {}",
        stats.missing_kcal,
        dict(sorted(stats.quality.items())),
    )


async def _run(args: argparse.Namespace) -> int:
    """Асинхронная реализация импорта."""
    generated_at = datetime.now(UTC)
    database_url = args.database_url or get_app_settings().database_url

    try:
        source_config = load_source_config(args.config, OPEN_PET_FOOD_FACTS)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        logger.error("Ошибка конфига источников: {}", exc)
        return 2

    input_path: Path | None = args.input
    if args.download_sample:
        destination = input_path or (
            Path(tempfile.gettempdir()) / "opff_sample.jsonl"
        )
        try:
            downloaded = _download_sample(
                destination,
                country=args.country,
                limit=args.limit,
            )
        except Exception as exc:  # сеть/HTTP/JSON — внешняя ошибка
            logger.error("Не удалось скачать выборку OPFF: {}", exc)
            return 1
        if downloaded == 0:
            logger.warning("API вернул пустую выборку OPFF")
        input_path = destination

    if input_path is None:
        logger.error("Укажите --input PATH или явно включите --download-sample")
        return 2
    if not input_path.exists():
        logger.error("Входной файл не найден: {}", input_path)
        return 1

    stats = ImportStats()
    database = Database(database_url)
    try:
        if args.dry_run:
            existing = await _load_existing(database)
            _process_records(
                path=input_path,
                stats=stats,
                existing=existing,
                dry_run=True,
                update_existing=args.update_existing,
                country=args.country,
                limit=args.limit,
                verified_at=generated_at,
                session=None,
            )
        else:
            await database.create_tables()
            async with database.session() as session:
                await _upsert_source(
                    session,
                    source_config,
                    source_url=args.source_url,
                    synced_at=generated_at,
                )
                existing = await _existing_foods(session)
                _process_records(
                    path=input_path,
                    stats=stats,
                    existing=existing,
                    dry_run=False,
                    update_existing=args.update_existing,
                    country=args.country,
                    limit=args.limit,
                    verified_at=generated_at,
                    session=session,
                )
                await session.commit()
    except (OSError, ValueError, SQLAlchemyError) as exc:
        logger.error("Импорт каталога не выполнен: {}", exc)
        return 1
    finally:
        await database.dispose()

    report = _build_report(
        stats=stats,
        input_path=input_path,
        source_config=source_config,
        dry_run=bool(args.dry_run),
        country=str(args.country),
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
    try:
        return asyncio.run(_run(args))
    except Exception as exc:  # последняя защита CLI: не роняем процесс трейсом
        logger.exception("Непредвиденная ошибка импорта каталога: {}", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
