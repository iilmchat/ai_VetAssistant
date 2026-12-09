"""Prometheus-метрики домена питания (T-212).

Модуль не зависит от БД, OCR, FastAPI и внешних сервисов: его можно
импортировать в любом процессе, где установлен ``prometheus_client``.
Метрики отдаются на общем ``/metrics`` вместе с HTTP-метриками
instrumentator'а.

Приватность (152-ФЗ): в метки попадают только внутренние коды и статусы.
Идентификаторы пользователей, питомцев, тексты этикеток и пути к файлам в
метрики не пишутся. Неизвестное или подозрительное значение метки сводится
к ``other``, чтобы не раздувать кардинальность и не пропускать ПДн.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from prometheus_client import Counter, Histogram

__all__ = [
    "OCR_CONFIDENCE",
    "PHOTO_ANALYSES",
    "PLANS",
    "PLAN_CREATION_SECONDS",
    "RECIPES",
    "SAFETY_FLAGS",
    "VET_REVIEWS",
    "record_feeding_log",
    "record_ocr_confidence",
    "record_photo_analysis",
    "record_plan",
    "record_plan_creation",
    "record_recipe",
    "record_safety_flag",
    "record_safety_flags",
    "record_vet_review",
    "record_weight_entry",
]

#: Статусы планов: черновик создаётся сервисом, активация/архив — API.
_PLAN_STATUSES: frozenset[str] = frozenset({"draft", "active", "archived", "failed"})

#: Результаты фонового анализа фото этикетки.
_PHOTO_RESULTS: frozenset[str] = frozenset({"done", "needs_review", "failed"})

#: Решения клинического ревью.
_REVIEW_DECISIONS: frozenset[str] = frozenset(
    {"approved", "changes_requested", "rejected"}
)

#: Статусы домашнего рациона (Design_v2_Nutrition.md §6.8).
_RECIPE_STATUSES: frozenset[str] = frozenset(
    {"draft", "submitted", "approved", "changes_requested", "rejected", "archived"}
)

#: Допустимый код safety-флага: нижний регистр, цифры и подчёркивания.
_SAFETY_RULE_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

#: Сколько секунд занимает сборка и сохранение плана.
PLAN_CREATION_SECONDS = Histogram(
    "vet_nutrition_plan_creation_seconds",
    "Время сборки и сохранения плана кормления, секунды",
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0),
)

#: Планы по статусу: draft|active|archived|failed.
PLANS = Counter(
    "vet_nutrition_plans_total",
    "Планы кормления по статусу",
    ("status",),
)

#: Анализы фото этикеток по результату: done|needs_review|failed.
PHOTO_ANALYSES = Counter(
    "vet_nutrition_photo_analyses_total",
    "Анализы фото этикеток по результату",
    ("result",),
)

#: Уверенность OCR в диапазоне 0..1 (гистограмма).
OCR_CONFIDENCE = Histogram(
    "vet_nutrition_ocr_confidence",
    "Уверенность OCR этикетки в диапазоне 0..1",
    buckets=(0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.75, 0.8, 0.9, 0.95, 1.0),
)

#: Сработавшие safety-флаги по коду правила.
SAFETY_FLAGS = Counter(
    "vet_nutrition_safety_flags_total",
    "Сработавшие safety-флаги по коду правила",
    ("rule",),
)

#: Решения клинического ревью: approved|changes_requested|rejected.
VET_REVIEWS = Counter(
    "vet_nutrition_vet_review_total",
    "Решения клинического ревью по типу",
    ("decision",),
)

#: Записи дневника кормления.
LOGS = Counter(
    "vet_nutrition_logs_total",
    "Созданные записи дневника кормления",
)

#: Измерения веса/BCS.
WEIGHT_ENTRIES = Counter(
    "vet_nutrition_weight_entries_total",
    "Созданные измерения веса и BCS",
)

#: Домашние рационы по статусу.
RECIPES = Counter(
    "vet_nutrition_recipes_total",
    "Домашние рационы по статусу",
    ("status",),
)


def _safe_label(value: object, allowed: frozenset[str]) -> str:
    """Свести значение метки к известному коду или ``other``."""
    if not isinstance(value, str):
        return "other"
    normalized = value.strip().lower()
    return normalized if normalized in allowed else "other"


def _safe_rule(value: object) -> str:
    """Свести код safety-флага к безопасному ``snake_case`` или ``other``."""
    if not isinstance(value, str):
        return "other"
    normalized = value.strip().lower()
    return normalized if _SAFETY_RULE_RE.fullmatch(normalized) else "other"


def record_plan(status: str) -> None:
    """Учесть план кормления в заданном статусе."""
    PLANS.labels(status=_safe_label(status, _PLAN_STATUSES)).inc()


def record_plan_creation(duration_s: float) -> None:
    """Записать длительность сборки плана в секундах."""
    PLAN_CREATION_SECONDS.observe(max(float(duration_s), 0.0))


def record_photo_analysis(result: str) -> None:
    """Учесть результат анализа фото этикетки."""
    PHOTO_ANALYSES.labels(result=_safe_label(result, _PHOTO_RESULTS)).inc()


def record_ocr_confidence(confidence: float) -> None:
    """Записать уверенность OCR, ограничив значение диапазоном 0..1."""
    value = float(confidence)
    OCR_CONFIDENCE.observe(min(max(value, 0.0), 1.0))


def record_safety_flag(rule: str) -> None:
    """Учесть один сработавший safety-флаг."""
    SAFETY_FLAGS.labels(rule=_safe_rule(rule)).inc()


def record_safety_flags(rules: Iterable[str]) -> None:
    """Учесть все safety-флаги плана или рецепта."""
    for rule in rules:
        record_safety_flag(rule)


def record_vet_review(decision: str) -> None:
    """Учесть решение клинического ревью."""
    VET_REVIEWS.labels(decision=_safe_label(decision, _REVIEW_DECISIONS)).inc()


def record_feeding_log() -> None:
    """Учесть созданную запись дневника кормления."""
    LOGS.inc()


def record_weight_entry() -> None:
    """Учесть созданное измерение веса/BCS."""
    WEIGHT_ENTRIES.inc()


def record_recipe(status: str) -> None:
    """Учесть домашний рацион в заданном статусе."""
    RECIPES.labels(status=_safe_label(status, _RECIPE_STATUSES)).inc()
