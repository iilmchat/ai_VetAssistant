#!/usr/bin/env python
"""Retention-очистка фото этикеток питания (T-212).

Скрипт удаляет приватные изображения, у которых истёк срок хранения, и
обнуляет ``food_analyses.image_path``. Сама запись анализа, распознанный
``parsed`` и (по умолчанию) ``ocr_text`` сохраняются: история анализа нужна
пользователю и врачу, а фото — нет.

Правила (Design_v2_Nutrition.md §6.3, §9.2):

* берутся только записи с ``image_path IS NOT NULL``;
* запись истекает, если ``image_retention_until < now``; если срок не задан —
  по ``created_at + days`` (по умолчанию 30 дней);
* файл удаляется через ``storage.delete_image`` с защитой от path traversal;
  отсутствующий файл не считается ошибкой — путь всё равно обнуляется;
* ``--clear-ocr`` дополнительно удаляет ``ocr_text``;
* ``--dry-run`` только считает подходящие записи и ничего не меняет;
* ``--limit`` ограничивает число записей за запуск, работа идёт батчами;
* таблицы ``foods``, ``feeding_plans`` и ``recipes`` не затрагиваются.

В логи попадают только агрегированные счётчики: без путей, текстов этикеток
и идентификаторов пользователей.

Примеры::

    python scripts/purge_nutrition_media.py --dry-run
    python scripts/purge_nutrition_media.py --days 30 --limit 500
    python scripts/purge_nutrition_media.py --clear-ocr
    python scripts/purge_nutrition_media.py \\
        --database-url postgresql+asyncpg://user:pass@db/vetassistant
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from loguru import logger
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import Database
from app.nutrition.models import FoodAnalysis
from app.nutrition.storage import delete_image
from app.settings import get_app_settings

#: Срок хранения фото по умолчанию, дни.
DEFAULT_DAYS = 30

#: Максимум записей за один запуск.
DEFAULT_LIMIT = 500

#: Размер батча при выборке и коммите.
DEFAULT_BATCH_SIZE = 100


@dataclass(frozen=True)
class PurgeStats:
    """Итоги очистки без пользовательских данных."""

    matched: int = 0
    """Сколько записей подошло под retention-фильтр."""

    files_deleted: int = 0
    """Сколько файлов реально удалено."""

    files_missing: int = 0
    """Сколько файлов уже отсутствовало (или было вне хранилища)."""

    records_cleared: int = 0
    """Сколько записей получили ``image_path = NULL``."""

    ocr_cleared: int = 0
    """Сколько записей потеряли ``ocr_text`` при ``--clear-ocr``."""


def _positive_int(value: str) -> int:
    """Разобрать целое > 0 для аргументов CLI."""
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("ожидается целое число") from exc
    if parsed < 1:
        raise argparse.ArgumentTypeError("значение должно быть больше нуля")
    return parsed


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Разобрать аргументы командной строки."""
    parser = argparse.ArgumentParser(
        description=(
            "Удалить истёкшие фото этикеток питания и обнулить image_path, "
            "сохранив записи анализов."
        ),
    )
    parser.add_argument(
        "--database-url",
        default=None,
        metavar="URL",
        help="SQLAlchemy async URL (по умолчанию VET_API_DATABASE_URL)",
    )
    parser.add_argument(
        "--days",
        type=_positive_int,
        default=DEFAULT_DAYS,
        metavar="N",
        help=f"срок хранения для записей без retention, дни (по умолчанию {DEFAULT_DAYS})",
    )
    parser.add_argument(
        "--limit",
        type=_positive_int,
        default=DEFAULT_LIMIT,
        metavar="N",
        help=f"максимум записей за запуск (по умолчанию {DEFAULT_LIMIT})",
    )
    parser.add_argument(
        "--upload-dir",
        default=None,
        metavar="PATH",
        help="приватная папка фото (по умолчанию VET_API_NUTRITION_UPLOAD_DIR)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="только посчитать подходящие записи, ничего не удаляя",
    )
    parser.add_argument(
        "--clear-ocr",
        action="store_true",
        help="дополнительно удалить ocr_text у очищенных анализов",
    )
    return parser.parse_args(argv)


async def purge_expired_media(
    session: AsyncSession,
    *,
    upload_dir: Path,
    now: datetime | None = None,
    days: int = DEFAULT_DAYS,
    limit: int = DEFAULT_LIMIT,
    dry_run: bool = False,
    clear_ocr: bool = False,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> PurgeStats:
    """Удалить истёкшие файлы и обнулить пути в ``food_analyses``.

    Идемпотентно: после успешного запуска у обработанных записей
    ``image_path`` равен ``NULL``, поэтому повторный запуск их не выберет.

    Args:
        session: Async-сессия SQLAlchemy.
        upload_dir: Приватная папка фото; файлы вне её не удаляются.
        now: Текущий момент UTC (для тестов); по умолчанию — системное время.
        days: Срок хранения для записей без ``image_retention_until``.
        limit: Максимум записей за запуск.
        dry_run: Только подсчёт, без изменений в БД и на диске.
        clear_ocr: Удалять ли ``ocr_text`` вместе с фото.
        batch_size: Размер батча выборки и коммита.

    Returns:
        Агрегированные счётчики без пользовательских данных.

    Raises:
        ValueError: Некорректные ``days``/``limit``/``batch_size``.
    """
    if days < 1:
        raise ValueError("days must be >= 1")
    if limit < 1:
        raise ValueError("limit must be >= 1")
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")

    moment = now if now is not None else datetime.now(UTC)
    fallback_cutoff = moment - timedelta(days=days)
    expired = or_(
        and_(
            FoodAnalysis.image_retention_until.is_not(None),
            FoodAnalysis.image_retention_until < moment,
        ),
        and_(
            FoodAnalysis.image_retention_until.is_(None),
            FoodAnalysis.created_at < fallback_cutoff,
        ),
    )

    matched = 0
    files_deleted = 0
    files_missing = 0
    records_cleared = 0
    ocr_cleared = 0
    last_id = 0

    while matched < limit:
        current_batch = min(batch_size, limit - matched)
        result = await session.execute(
            select(FoodAnalysis)
            .where(
                FoodAnalysis.id > last_id,
                FoodAnalysis.image_path.is_not(None),
                expired,
            )
            .order_by(FoodAnalysis.id)
            .limit(current_batch)
        )
        analyses = list(result.scalars().all())
        if not analyses:
            break

        for analysis in analyses:
            last_id = analysis.id
            matched += 1
            relative_path = analysis.image_path
            if relative_path is None:  # pragma: no cover - гарантировано фильтром
                continue
            if dry_run:
                continue

            if delete_image(relative_path, upload_dir=upload_dir):
                files_deleted += 1
            else:
                files_missing += 1

            analysis.image_path = None
            records_cleared += 1
            if clear_ocr and analysis.ocr_text is not None:
                analysis.ocr_text = None
                ocr_cleared += 1

        if not dry_run:
            await session.commit()

    return PurgeStats(
        matched=matched,
        files_deleted=files_deleted,
        files_missing=files_missing,
        records_cleared=records_cleared,
        ocr_cleared=ocr_cleared,
    )


async def run_purge(
    database_url: str,
    *,
    upload_dir: Path,
    days: int = DEFAULT_DAYS,
    limit: int = DEFAULT_LIMIT,
    dry_run: bool = False,
    clear_ocr: bool = False,
) -> PurgeStats:
    """Открыть БД, выполнить очистку и закрыть соединение."""
    database = Database(database_url)
    try:
        async with database.session() as session:
            return await purge_expired_media(
                session,
                upload_dir=upload_dir,
                days=days,
                limit=limit,
                dry_run=dry_run,
                clear_ocr=clear_ocr,
            )
    finally:
        await database.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа CLI."""
    args = parse_args(argv)
    settings = get_app_settings()
    database_url = args.database_url or settings.database_url
    upload_dir = (
        Path(args.upload_dir) if args.upload_dir else settings.nutrition_upload_dir
    )

    try:
        stats = asyncio.run(
            run_purge(
                database_url,
                upload_dir=upload_dir,
                days=int(args.days),
                limit=int(args.limit),
                dry_run=bool(args.dry_run),
                clear_ocr=bool(args.clear_ocr),
            )
        )
    except Exception as exc:
        logger.error("Ошибка retention-очистки питания: {}", exc)
        return 1

    prefix = "dry-run: " if args.dry_run else ""
    logger.info(
        "{}подходящих записей: {}; удалено файлов: {}; файлов не найдено: {}; "
        "очищено путей: {}; очищено OCR-текстов: {}",
        prefix,
        stats.matched,
        stats.files_deleted,
        stats.files_missing,
        stats.records_cleared,
        stats.ocr_cleared,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
