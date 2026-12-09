"""Детерминированный сборщик плана кормления (Design v2 §7, T-197).

Модуль не знает о БД, HTTP и LLM: на вход приходят профиль питания и карточка
корма, на выходе — черновик плана с калориями, граммами, графиком приёмов,
safety-находками и ветфлагами. Одинаковый ввод всегда даёт одинаковый
результат: числа считает только это ядро, а не языковая модель.

Зависимости: ``energy`` → ``requirements``; ``food_math``; ``safety``.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import cast

from app.nutrition.energy import (
    EnergyTarget,
    NutritionProfileInput,
    Species,
    compute_energy,
)
from app.nutrition.food_math import (
    GuaranteedAnalysis,
    estimate_kcal_per_100g,
    grams_per_day,
)
from app.nutrition.requirements import life_stage
from app.nutrition.safety import SafetyReport, evaluate_safety

#: Допустимое число приёмов пищи в сутки (Design v2 §6.5).
MIN_MEALS_PER_DAY = 1
MAX_MEALS_PER_DAY = 6

#: Окно кормлений по умолчанию: с 08:00 до 20:00 (в минутах от полуночи).
#: Примеры из ТЗ: 2 приёма → 08:00/20:00, 3 приёма → 08:00/14:00/20:00.
_FIRST_MEAL_MINUTES = 8 * 60
_LAST_MEAL_MINUTES = 20 * 60
_ROUND_STEP_MINUTES = 5

_TIME_PATTERN = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")

_SPECIES: frozenset[str] = frozenset({"dog", "cat"})
_FOOD_SPECIES: frozenset[str] = frozenset({"dog", "cat", "both"})
_GROWTH_STAGES: frozenset[str] = frozenset({"puppy", "kitten"})

#: Коды флагов плана, которые добавляет сборщик (коды safety/energy — их же).
FLAG_NOT_COMPLETE = "not_complete_food"
FLAG_COMPLETENESS_UNKNOWN = "completeness_unknown"
FLAG_LIFE_STAGE_MISMATCH = "life_stage_mismatch"

#: Источники методологии (Design v2 §4). В API к ним можно добавить URL.
SOURCES: tuple[str, ...] = (
    "WSAVA Global Nutrition Guidelines",
    "FEDIAF Nutritional Guidelines",
    "AAFCO Dog/Cat Food Nutrient Profiles",
)

_EXPLANATION_BASE = (
    "Ориентировочная потребность рассчитана по массе и состоянию. "
    "Это не ветеринарное назначение; при заболевании согласуйте с врачом."
)
_EXPLANATION_VET = "Нужно согласование с ветеринаром-нутрициологом."
_ESTIMATED_ME_NOTE = (
    "Калорийность оценена по гарантированному анализу — уточните по упаковке."
)


class PlanBuildError(ValueError):
    """Ошибка сборки плана с машиночитаемым кодом для API (``422``)."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message if message is not None else code)


@dataclass(frozen=True)
class PlanFood:
    """Снимок корма, необходимый сборщику плана (без ORM и ``user_id``)."""

    id: int
    brand: str
    product_name: str
    species: str  # dog/cat/both
    life_stage: str
    is_complete: bool | None
    kcal_me_per_kg: float | None
    guaranteed_analysis: Mapping[str, float | None]
    ingredients: str | None


@dataclass(frozen=True)
class PlanItemDraft:
    """Одна позиция черновика плана."""

    food_id: int
    role: str
    grams_per_day: float
    kcal_per_day: float
    meals_per_day: int
    schedule: tuple[str, ...]
    notes: str | None = None


@dataclass(frozen=True)
class PlanDraft:
    """Полный черновик плана: энергия, позиции, безопасность и объяснение."""

    energy: EnergyTarget
    items: tuple[PlanItemDraft, ...]
    safety: SafetyReport
    vet_review_required: bool
    safety_flags: tuple[str, ...]
    explanation: str
    sources: tuple[str, ...]


def _append_once(items: list[str], code: str) -> None:
    """Добавить код, не нарушая порядок появления и без дублей."""
    if code not in items:
        items.append(code)


def _validate_species(species: str) -> Species:
    if species not in _SPECIES:
        raise ValueError(f"Неизвестный вид {species!r}: допустимо 'dog' или 'cat'")
    return cast(Species, species)


def _as_float(value: float | None) -> float | None:
    """Привести значение анализа к конечному ``float`` или ``None``."""
    if value is None:
        return None
    numeric = float(value)
    if not math.isfinite(numeric):
        return None
    return numeric


def _guaranteed_analysis(values: Mapping[str, float | None]) -> GuaranteedAnalysis:
    """Собрать ``GuaranteedAnalysis`` только из известных полей."""
    return GuaranteedAnalysis(
        protein=_as_float(values.get("protein")),
        fat=_as_float(values.get("fat")),
        fiber=_as_float(values.get("fiber")),
        ash=_as_float(values.get("ash")),
        moisture=_as_float(values.get("moisture")),
        calcium=_as_float(values.get("calcium")),
        phosphorus=_as_float(values.get("phosphorus")),
        kcal_me_per_kg=_as_float(values.get("kcal_me_per_kg")),
    )


def _kcal_per_100g(food: PlanFood) -> tuple[float, bool]:
    """Калорийность на 100 г и признак оценки по гарантированному анализу.

    Raises:
        PlanBuildError: если калорийность не задана и её нельзя оценить.
    """
    direct = food.kcal_me_per_kg
    if direct is not None:
        numeric = float(direct)
        if math.isfinite(numeric) and numeric > 0:
            return (round(numeric / 10.0, 1), False)

    estimated, is_estimate = estimate_kcal_per_100g(
        _guaranteed_analysis(food.guaranteed_analysis)
    )
    if estimated is None or not math.isfinite(estimated) or estimated <= 0:
        raise PlanBuildError(
            "missing_calories",
            "Не удалось определить калорийность корма.",
        )
    return (estimated, is_estimate)


def _target_kcal(energy: EnergyTarget) -> float:
    """Целевая калорийность: середина диапазона (или ``mer_kcal``)."""
    if math.isfinite(energy.mer_kcal) and energy.mer_kcal > 0:
        return energy.mer_kcal
    middle = (energy.kcal_min + energy.kcal_max) / 2.0
    if not math.isfinite(middle) or middle <= 0:
        raise ValueError("Не удалось рассчитать целевую калорийность плана.")
    return middle


def _round_to_step(minutes: float) -> int:
    return int(round(minutes / _ROUND_STEP_MINUTES) * _ROUND_STEP_MINUTES)


def _format_minutes(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _default_schedule(meals_per_day: int) -> tuple[str, ...]:
    """Равномерный график между 08:00 и 20:00 с округлением до 5 минут."""
    if meals_per_day == 1:
        return (_format_minutes(_FIRST_MEAL_MINUTES),)

    step = (_LAST_MEAL_MINUTES - _FIRST_MEAL_MINUTES) / (meals_per_day - 1)
    return tuple(
        _format_minutes(_round_to_step(_FIRST_MEAL_MINUTES + step * index))
        for index in range(meals_per_day)
    )


def _normalise_schedule(
    schedule: Sequence[str],
    meals_per_day: int,
) -> tuple[str, ...]:
    """Проверить пользовательский график: длина и формат ``HH:MM``."""
    times = tuple(item.strip() for item in schedule)
    if len(times) != meals_per_day:
        raise ValueError("Длина графика приёмов должна совпадать с числом приёмов пищи.")
    for value in times:
        if not _TIME_PATTERN.match(value):
            raise ValueError("Время приёма пищи должно быть в формате HH:MM.")
    return times


def life_stage_conflict(*, food_life_stage: str, patient_life_stage: str) -> bool:
    """Несовместим ли life stage корма с возрастом питомца (MVP-правило).

    Блокирующим считается только рост: взрослый/пожилой корм для щенка или
    котёнка. Корм для роста у взрослого питомца — не блок, а вопрос врачу.
    """
    if patient_life_stage not in _GROWTH_STAGES:
        return False
    return food_life_stage not in {"all", patient_life_stage}


def build_plan(
    *,
    profile: NutritionProfileInput,
    patient_species: str,
    food: PlanFood,
    meals_per_day: int = 2,
    schedule: Sequence[str] | None = None,
    life_stage_mismatch: bool = False,
) -> PlanDraft:
    """Собрать детерминированный черновик плана кормления.

    Args:
        profile: вход энергии/воды и состояний здоровья.
        patient_species: ``dog`` или ``cat``.
        food: снимок корма с калорийностью и гарантированным анализом.
        meals_per_day: число приёмов пищи, 1–6.
        schedule: явный график ``HH:MM`` длиной ``meals_per_day``.
        life_stage_mismatch: внешний признак несовместимости стадии.

    Raises:
        PlanBuildError: несовместимый вид корма или нет калорийности.
        ValueError: некорректные приёмы пищи, график или профиль.
    """
    species = _validate_species(patient_species)
    if not MIN_MEALS_PER_DAY <= meals_per_day <= MAX_MEALS_PER_DAY:
        raise ValueError("Количество приёмов пищи должно быть от 1 до 6.")
    if food.species not in _FOOD_SPECIES:
        raise ValueError(
            f"Неизвестный вид корма {food.species!r}: допустимо dog, cat или both"
        )
    if food.species != "both" and food.species != species:
        raise PlanBuildError(
            "species_mismatch",
            "Корм не предназначен для этого вида животного.",
        )

    energy = compute_energy(profile)
    target_kcal = _target_kcal(energy)
    kcal_per_100g, estimated_me = _kcal_per_100g(food)

    grams = grams_per_day(target_kcal, kcal_per_100g)
    if not math.isfinite(grams) or grams <= 0:
        raise ValueError("Не удалось рассчитать положительную суточную порцию корма.")
    kcal_per_day = round(grams * kcal_per_100g / 100.0, 2)
    if not math.isfinite(kcal_per_day) or kcal_per_day <= 0:
        raise ValueError("Не удалось рассчитать калорийность позиции плана.")

    times = (
        _normalise_schedule(schedule, meals_per_day)
        if schedule is not None
        else _default_schedule(meals_per_day)
    )

    safety = evaluate_safety(
        text=food.ingredients or "",
        conditions=profile.conditions,
        species=species,
    )

    stage = life_stage(profile)
    mismatch = life_stage_mismatch or life_stage_conflict(
        food_life_stage=food.life_stage,
        patient_life_stage=stage,
    )

    flags: list[str] = []
    for code in (*energy.warnings, *safety.codes):
        _append_once(flags, code)
    if food.is_complete is False:
        _append_once(flags, FLAG_NOT_COMPLETE)
    elif food.is_complete is None:
        _append_once(flags, FLAG_COMPLETENESS_UNKNOWN)
    if mismatch:
        _append_once(flags, FLAG_LIFE_STAGE_MISMATCH)

    vet_review_required = bool(
        safety.vet_review_required
        or profile.conditions
        or (profile.bcs is not None and profile.bcs >= 8)
        or profile.pregnant
        or profile.lactating
        or mismatch
        or food.is_complete is False
    )

    explanation = _EXPLANATION_BASE
    if vet_review_required:
        explanation = f"{explanation} {_EXPLANATION_VET}"

    item = PlanItemDraft(
        food_id=food.id,
        role="main",
        grams_per_day=grams,
        kcal_per_day=kcal_per_day,
        meals_per_day=meals_per_day,
        schedule=times,
        notes=_ESTIMATED_ME_NOTE if estimated_me else None,
    )

    return PlanDraft(
        energy=energy,
        items=(item,),
        safety=safety,
        vet_review_required=vet_review_required,
        safety_flags=tuple(flags),
        explanation=explanation,
        sources=SOURCES,
    )
