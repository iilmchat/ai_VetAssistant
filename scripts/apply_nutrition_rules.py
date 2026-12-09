#!/usr/bin/env python
"""Пометить планы питания после смены клинических правил (T-214).

Скрипт находит черновые и активные планы, у которых ``rules_version``
отличается от текущей версии ``configs/nutrition/rules.yaml`` (или не задан),
и добавляет в ``safety_flags`` код ``rules_version_changed`` без дублей.

Важно (Design_v2_Nutrition.md §13.5):

* статус плана не меняется, активный план не отключается автоматически;
* флаг означает «пересмотрите план по новой версии правил»;
* ``--dry-run`` только считает планы и ничего не пишет в БД.

Примеры::

    python scripts/apply_nutrition_rules.py --dry-run
    python scripts/apply_nutrition_rules.py
    python scripts/apply_nutrition_rules.py --database-url sqlite+aiosqlite:///./local.db
    python scripts/apply_nutrition_rules.py --rules configs/nutrition/rules.yaml
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from loguru import logger
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import Database
from app.nutrition.models import FeedingPlan
from app.nutrition.rules import load_rules
from app.settings import get_app_settings

#: Код safety-флага для устаревшей версии клинических правил.
FLAG_RULES_VERSION_CHANGED = "rules_version_changed"

#: Планы каких статусов пересматриваются (архив не трогаем).
MARKABLE_STATUSES: tuple[str, ...] = ("draft", "active")


@dataclass(frozen=True)
class PlanMark:
    """Результат обработки одного плана."""

    plan_id: int
    user_id: int
    patient_id: int
    status: str
    previous_version: str | None
    flag_added: bool


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Разобрать аргументы командной строки."""
    parser = argparse.ArgumentParser(
        description=(
            "Пометить черновые и активные планы флагом rules_version_changed, "
            "если они собраны по устаревшей версии клинических правил."
        ),
    )
    parser.add_argument(
        "--rules",
        default=None,
        metavar="PATH",
        help="путь к rules.yaml (по умолчанию configs/nutrition/rules.yaml)",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        metavar="URL",
        help="SQLAlchemy async URL (по умолчанию VET_API_DATABASE_URL)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="только посчитать планы, не записывая флаги в БД",
    )
    return parser.parse_args(argv)


async def mark_plans_with_outdated_rules(
    session: AsyncSession,
    *,
    current_version: str,
    dry_run: bool = False,
) -> list[PlanMark]:
    """Пометить планы с устаревшей версией правил.

    Идемпотентно: повторный запуск не дублирует ``rules_version_changed``.
    В ``dry_run`` возвращает те же отметки, но не меняет и не коммитит БД.
    """
    query = (
        select(FeedingPlan)
        .where(
            and_(
                FeedingPlan.status.in_(MARKABLE_STATUSES),
                or_(
                    FeedingPlan.rules_version.is_(None),
                    FeedingPlan.rules_version != current_version,
                ),
            )
        )
        .order_by(FeedingPlan.id)
    )
    result = await session.execute(query)
    plans = list(result.scalars().all())

    marks: list[PlanMark] = []
    dirty = False
    for plan in plans:
        flags = list(plan.safety_flags or [])
        added = FLAG_RULES_VERSION_CHANGED not in flags
        if added and not dry_run:
            flags.append(FLAG_RULES_VERSION_CHANGED)
            plan.safety_flags = flags
            dirty = True
        marks.append(
            PlanMark(
                plan_id=plan.id,
                user_id=plan.user_id,
                patient_id=plan.patient_id,
                status=plan.status,
                previous_version=plan.rules_version,
                flag_added=added,
            )
        )

    if dirty:
        await session.commit()
    return marks


async def apply_rules_version(
    database_url: str,
    *,
    current_version: str,
    dry_run: bool = False,
) -> list[PlanMark]:
    """Открыть БД, пометить устаревшие планы и закрыть соединение."""
    database = Database(database_url)
    try:
        await database.create_tables()
        async with database.session() as session:
            return await mark_plans_with_outdated_rules(
                session,
                current_version=current_version,
                dry_run=dry_run,
            )
    finally:
        await database.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа CLI."""
    args = parse_args(argv)
    database_url = args.database_url or get_app_settings().database_url
    rules_path = Path(args.rules) if args.rules else None

    try:
        current_version = load_rules(rules_path).version
    except (OSError, ValueError) as exc:
        logger.error("Не удалось загрузить правила: {}", exc)
        return 1

    try:
        marks = asyncio.run(
            apply_rules_version(
                database_url,
                current_version=current_version,
                dry_run=bool(args.dry_run),
            )
        )
    except Exception as exc:
        logger.error("Ошибка БД: {}", exc)
        return 1

    prefix = "dry-run: " if args.dry_run else ""
    for mark in marks:
        action = "будет помечен" if mark.flag_added and args.dry_run else (
            "помечен" if mark.flag_added else "уже помечен"
        )
        logger.info(
            "{}план id={} (пациент {}, статус {}, правила {} -> {}): {}",
            prefix,
            mark.plan_id,
            mark.patient_id,
            mark.status,
            mark.previous_version or "неизвестно",
            current_version,
            action,
        )

    to_flag = sum(1 for mark in marks if mark.flag_added)
    logger.info(
        "{}Планов с устаревшей версией: {}; новых отметок: {}; уже помечено: {}",
        prefix,
        len(marks),
        to_flag,
        len(marks) - to_flag,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
