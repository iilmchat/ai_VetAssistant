#!/usr/bin/env python
"""Валидация версии клинических правил питания (T-214).

Примеры::

    python scripts/validate_nutrition_rules.py
    python scripts/validate_nutrition_rules.py --json
    python scripts/validate_nutrition_rules.py --rules configs/nutrition/rules.yaml
    python scripts/validate_nutrition_rules.py --previous old_rules.yaml

Код возврата 1, если правила не загрузились или не прошли проверку. С
``--previous`` печатается diff версий: смена версии, статуса, версий файлов
токсинов/состояний и числовых порогов.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from loguru import logger

from app.nutrition.rules import (
    ClinicalRules,
    load_rules,
    rules_diff,
    validate_rules,
)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Разобрать аргументы командной строки."""
    parser = argparse.ArgumentParser(
        description="Проверить configs/nutrition/rules.yaml и показать diff версий.",
    )
    parser.add_argument(
        "--rules",
        default=None,
        metavar="PATH",
        help="путь к rules.yaml (по умолчанию configs/nutrition/rules.yaml)",
    )
    parser.add_argument(
        "--previous",
        default=None,
        metavar="PATH",
        help="путь к предыдущей версии rules.yaml для diff",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="вывести машинночитаемый JSON вместо текста",
    )
    return parser.parse_args(argv)


def _report(
    rules: ClinicalRules,
    *,
    errors: list[str],
    diff: list[str],
) -> dict[str, Any]:
    """Собрать стабильный JSON-отчёт для CI и клинического ревью."""
    return {
        "ok": not errors,
        "version": rules.version,
        "status": rules.status,
        "released_at": rules.released_at.isoformat(),
        "author": rules.author,
        "reviewed_by": rules.reviewed_by,
        "signed_off_at": (
            rules.signed_off_at.isoformat() if rules.signed_off_at is not None else None
        ),
        "toxic_foods_version": rules.toxic_foods_version,
        "conditions_version": rules.conditions_version,
        "changelog_entries": len(rules.changelog),
        "sources": len(rules.sources),
        "errors": errors,
        "diff": diff,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа CLI."""
    args = parse_args(argv)
    rules_path = Path(args.rules) if args.rules else None
    previous_path = Path(args.previous) if args.previous else None

    try:
        rules = load_rules(rules_path)
        previous = load_rules(previous_path) if previous_path is not None else None
    except (OSError, ValueError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            logger.error("Не удалось загрузить правила: {}", exc)
        return 1

    errors = validate_rules(rules)
    diff = rules_diff(previous, rules) if previous is not None else []

    if args.json:
        print(json.dumps(_report(rules, errors=errors, diff=diff), ensure_ascii=False))
        return 1 if errors else 0

    logger.info("Версия правил: {} (статус: {})", rules.version, rules.status)
    logger.info("Дата выпуска: {}; автор: {}", rules.released_at, rules.author)
    logger.info(
        "Файлы правил: toxic_foods={}, conditions={}",
        rules.toxic_foods_version,
        rules.conditions_version,
    )
    logger.info(
        "Changelog: {} записей; источников: {}",
        len(rules.changelog),
        len(rules.sources),
    )

    if previous is not None:
        logger.info("Предыдущая версия: {}", previous.version)
        if diff:
            logger.info("Изменения:")
            for change in diff:
                logger.info("  - {}", change)
        else:
            logger.info("Изменений относительно предыдущей версии нет")

    if errors:
        logger.error("Найдено ошибок: {}", len(errors))
        for error in errors:
            logger.error("  - {}", error)
        return 1

    logger.success("Правила валидны")
    return 0


if __name__ == "__main__":
    sys.exit(main())
