"""Фоновый анализ фото этикетки корма (T-202).

Пайплайн Design_v2_Nutrition.md §9.2: приватный файл → OCR → детерминированный
парсер → заполнение ``food_analyses``. Функция запускается через
``BackgroundTasks`` и никогда не поднимает исключение наружу: недоступный OCR
или битое фото переводят анализ в ``failed`` с машинным кодом ошибки, а не в
HTTP 500.

Текст этикетки может содержать пользовательские данные, поэтому в логи
попадают только ``analysis_id``, статус и код ошибки.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import Database
from app.nutrition.label_parser import ParsedLabel, parse_label_text
from app.nutrition.metrics import record_ocr_confidence, record_photo_analysis
from app.nutrition.models import FoodAnalysis
from app.nutrition.ocr import OcrUnavailableError, extract_label_text

__all__ = ["CONFIDENCE_THRESHOLD", "process_food_analysis"]

#: Минимальная уверенность этикетки для автоматического статуса ``done``.
CONFIDENCE_THRESHOLD = 0.75

#: Ключевые поля: без них корм нельзя создавать без ручной проверки.
REQUIRED_FIELDS: tuple[str, ...] = ("protein", "fat", "moisture")

#: Максимальная длина ``ocr_text`` в БД (Design v2 §6.3).
MAX_OCR_TEXT = 20000


def _needs_review(label: ParsedLabel) -> bool:
    """Нужна ли ручная проверка распознанных полей."""
    if label.confidence < CONFIDENCE_THRESHOLD:
        return True
    if label.kcal_me_per_kg is None:
        return True
    analysis = label.guaranteed_analysis
    return any(analysis.get(key) is None for key in REQUIRED_FIELDS)


async def _fail(session: AsyncSession, analysis: FoodAnalysis, code: str) -> None:
    """Перевести анализ в ``failed`` с машинным кодом и временем обработки."""
    analysis.status = "failed"
    analysis.error = code
    analysis.processed_at = datetime.now(UTC)
    await session.commit()
    record_photo_analysis("failed")
    logger.warning(
        "Nutrition: анализ {} завершён со статусом failed ({})",
        analysis.id,
        code,
    )


async def process_food_analysis(
    database: Database,
    analysis_id: int,
    image_path: Path,
) -> None:
    """Распознать этикетку и обновить ``FoodAnalysis``.

    Args:
        database: Фабрика сессий приложения.
        analysis_id: Идентификатор записи ``food_analyses``.
        image_path: Абсолютный путь к приватному изображению.

    Статусы: ``pending`` → ``processing`` → ``done``/``needs_review``/
    ``failed``. Если записи нет (например, пользователь удалил аккаунт),
    функция молча выходит.
    """
    async with database.session() as session:
        analysis = await session.get(FoodAnalysis, analysis_id)
        if analysis is None:
            return

        analysis.status = "processing"
        analysis.error = None
        await session.commit()

        try:
            image = await asyncio.to_thread(image_path.read_bytes)
        except OSError:
            await _fail(session, analysis, "image_unreadable")
            return

        try:
            ocr = await extract_label_text(image)
        except OcrUnavailableError as exc:
            await _fail(session, analysis, exc.code)
            return
        except Exception:
            # Неожиданная ошибка провайдера не должна превращаться в 500.
            await _fail(session, analysis, "ocr_failed")
            return

        record_ocr_confidence(ocr.confidence)

        try:
            label = parse_label_text(ocr.text)
        except Exception:
            await _fail(session, analysis, "parse_failed")
            return

        parsed: dict[str, Any] = asdict(label)
        analysis.ocr_text = (ocr.text or "")[:MAX_OCR_TEXT] or None
        analysis.parsed = parsed
        analysis.confidence = Decimal(str(label.confidence))
        analysis.warnings = list(label.warnings)
        analysis.status = "needs_review" if _needs_review(label) else "done"
        analysis.processed_at = datetime.now(UTC)
        await session.commit()
        record_photo_analysis(analysis.status)

        logger.info(
            "Nutrition: анализ {} завершён со статусом {}",
            analysis.id,
            analysis.status,
        )
