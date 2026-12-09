#!/usr/bin/env python
"""Выдать или снять роль клинического ревьюера питания (T-213).

Примеры:

    python scripts/set_nutrition_reviewer.py --email vet@example.com
    python scripts/set_nutrition_reviewer.py --email vet@example.com --revoke
    python scripts/set_nutrition_reviewer.py --email vet@example.com --dry-run

Скрипт меняет только ``users.is_nutrition_reviewer``, пароли не читает и не
печатает. ``--dry-run`` показывает, что изменилось бы, но не пишет в БД.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence

from loguru import logger
from pydantic import EmailStr, TypeAdapter, ValidationError

from app.database import Database, User, get_user_by_email
from app.settings import get_app_settings

_email_adapter = TypeAdapter(EmailStr)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Разобрать аргументы командной строки."""
    parser = argparse.ArgumentParser(
        description="Выдать или снять флаг nutrition_reviewer у пользователя.",
    )
    parser.add_argument(
        "--email",
        required=True,
        metavar="EMAIL",
        help="email существующего пользователя",
    )
    parser.add_argument(
        "--revoke",
        action="store_true",
        help="снять роль ревьюера вместо выдачи",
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
        help="показать изменение без записи в БД",
    )
    return parser.parse_args(argv)


def _normalize_email(value: str) -> str:
    """Проверить email и привести к нижнему регистру."""
    try:
        return str(_email_adapter.validate_python(value.strip())).lower()
    except ValidationError as exc:
        raise ValueError("некорректный email") from exc


async def set_reviewer_flag(
    database_url: str,
    *,
    email: str,
    revoke: bool = False,
    dry_run: bool = False,
) -> User:
    """Изменить флаг ревьюера и вернуть пользователя.

    Raises:
        LookupError: пользователь с таким email не найден.
    """
    target = not revoke
    database = Database(database_url)
    try:
        await database.create_tables()
        async with database.session() as session:
            user = await get_user_by_email(session, email)
            if user is None:
                raise LookupError(f"пользователь {email} не найден")

            if user.is_nutrition_reviewer == target:
                logger.info(
                    "Роль ревьюера уже {} у {} (id={})",
                    "выдана" if target else "снята",
                    user.email,
                    user.id,
                )
                return user

            if dry_run:
                logger.info(
                    "dry-run: роль ревьюера была бы {} у {} (id={})",
                    "выдана" if target else "снята",
                    user.email,
                    user.id,
                )
                return user

            user.is_nutrition_reviewer = target
            await session.commit()
            await session.refresh(user)
            logger.info(
                "Роль ревьюера {} у {} (id={})",
                "выдана" if target else "снята",
                user.email,
                user.id,
            )
            return user
    finally:
        await database.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа CLI."""
    args = parse_args(argv)
    database_url = args.database_url or get_app_settings().database_url

    try:
        email = _normalize_email(args.email)
    except ValueError as exc:
        logger.error("Ошибка: {}", exc)
        return 1

    try:
        asyncio.run(
            set_reviewer_flag(
                database_url,
                email=email,
                revoke=bool(args.revoke),
                dry_run=bool(args.dry_run),
            )
        )
    except LookupError as exc:
        logger.error("Ошибка: {}", exc)
        return 1
    except Exception as exc:
        logger.error("Ошибка БД: {}", exc)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
