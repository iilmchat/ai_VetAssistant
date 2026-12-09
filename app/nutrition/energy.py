"""Энергия, вода и целевой вес (Design v2, T-193).

Детерминированное ядро: одинаковый профиль всегда даёт одинаковый результат.
Без БД, API и LLM. Коэффициенты заданы диапазонами, потому что это стартовые
ориентиры, а не «истина в последней инстанции» (WSAVA / NRC 2006 / FEDIAF).

Основные формулы::

    RER = 70 * weight_kg ** 0.75
    MER = RER * factor, factor берётся из диапазона состояния

Источники коэффициентов: Design_v2_Nutrition.md §4.1.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Literal

Species = Literal["dog", "cat"]
Activity = Literal["low", "moderate", "high", "working"]

# Границы разумного ввода: защита от опечаток и деления на ноль.
_MAX_WEIGHT_KG = 200.0
_RER_EXPONENT = 0.75

# --- Коэффициенты MER (Design v2 §4.1) -------------------------------------
# Взрослая стерилизованная собака: склонность к набору веса.
_ADULT_DOG_NEUTERED = (1.4, 1.6)
# Взрослая нестерилизованная собака.
_ADULT_DOG_INTACT = (1.6, 1.8)
# Взрослая кошка (комнатная).
_ADULT_CAT = (1.1, 1.3)
# Малоактивные / склонные к ожирению.
_LOW_DOG = (1.2, 1.4)
_LOW_CAT = (1.0, 1.2)
# Повышенная активность: в Design отдельной строки нет, берём консервативный
# диапазон между «moderate» и «working».
_HIGH_DOG = (1.6, 2.0)
_HIGH_CAT = (1.2, 1.4)
# Рабочие / спортивные собаки: зависит от нагрузки.
_WORKING = (2.0, 5.0)
# Рост: щенок 0–4 мес и 4 мес — взрослый (котята — по тем же диапазонам).
_GROWTH_YOUNG = (2.5, 3.0)
_GROWTH_OLDER = (1.8, 2.0)
# Беременность (последняя треть) и лактация (зависит от помёта).
_PREGNANCY = (1.6, 2.0)
# Снижение веса: от RER целевой массы, не ниже RER(target).
_LOSS_DOG = (1.0, 1.2)
_LOSS_CAT = (0.8, 1.0)
# Набор веса: от RER целевой массы.
_GAIN = (1.2, 1.8)

# Вода: мл/кг/день (Design v2 §4.2).
_WATER_DOG = (50.0, 60.0)
_WATER_CAT = (40.0, 60.0)

# Коды предупреждений. Тексты для UI живут в локалях, здесь только коды.
WARNING_HIGH_RISK = "high_risk_condition"
WARNING_VET_REVIEW = "vet_review_required"
WARNING_CAT_WEIGHT_LOSS = "cat_weight_loss_risk"
WARNING_INVALID_BIRTH_DATE = "invalid_birth_date"


@dataclass(frozen=True)
class NutritionProfileInput:
    """Минимальный вход ядра: всё, что нужно для энергии и воды."""

    species: Species
    weight_kg: float
    birth_date: date | None = None
    neutered: bool = False
    activity_level: Activity = "moderate"
    bcs: int | None = None
    target_weight_kg: float | None = None
    conditions: tuple[str, ...] = ()
    pregnant: bool = False
    lactating: bool = False
    litter_size: int | None = None


@dataclass(frozen=True)
class EnergyTarget:
    """Результат расчёта энергии и воды."""

    rer_kcal: float
    mer_kcal: float
    mer_factor: float
    kcal_min: float
    kcal_max: float
    water_ml_min: float
    water_ml_max: float
    target_weight_kg: float | None
    warnings: tuple[str, ...] = ()


def _round1(value: float) -> float:
    """Округлить до одного знака, не возвращая ``-0.0``."""
    rounded = round(value, 1)
    return 0.0 if rounded == 0 else rounded


def _round2(value: float) -> float:
    """Округлить до двух знаков, не возвращая ``-0.0``."""
    rounded = round(value, 2)
    return 0.0 if rounded == 0 else rounded


def _validate_weight(weight_kg: float) -> None:
    if not math.isfinite(weight_kg) or weight_kg <= 0:
        raise ValueError("Масса тела должна быть положительным конечным числом.")
    if weight_kg >= _MAX_WEIGHT_KG:
        raise ValueError("Масса тела должна быть меньше 200 кг.")


def _validate_bcs(bcs: int) -> None:
    if not 1 <= bcs <= 9:
        raise ValueError("BCS должен быть целым числом от 1 до 9.")


def _validate_target(target_kg: float) -> None:
    if not math.isfinite(target_kg) or target_kg <= 0:
        raise ValueError("Целевая масса должна быть положительным конечным числом.")
    if target_kg >= _MAX_WEIGHT_KG:
        raise ValueError("Целевая масса должна быть меньше 200 кг.")


def age_in_months(birth_date: date, *, today: date | None = None) -> int | None:
    """Полное число месяцев от ``birth_date`` до ``today`` (по умолчанию сегодня).

    Возвращает ``None``, если дата рождения находится в будущем: это признак
    ошибочного ввода. Такой результат нельзя трактовать как «0 месяцев», иначе
    взрослый питомец получил бы опасные коэффициенты роста.
    """
    current = today if today is not None else date.today()
    if birth_date > current:
        return None
    months = (current.year - birth_date.year) * 12 + (current.month - birth_date.month)
    if current.day < birth_date.day:
        months -= 1
    return max(months, 0)


def rer_kcal(weight_kg: float) -> float:
    """Resting Energy Requirement: ``70 * weight_kg ** 0.75``."""
    _validate_weight(weight_kg)
    return _round1(70.0 * weight_kg**_RER_EXPONENT)


def _lactation_factors(litter_size: int | None) -> tuple[float, float]:
    """Диапазон MER при лактации: чем больше помёт, тем выше расход.

    Источник — Design v2 §4.1 (2.0–6.0). Границы помёта подобраны
    консервативно и являются стартовой точкой, а не назначением.
    """
    if litter_size is None or litter_size <= 2:
        return (2.0, 3.0)
    if litter_size <= 4:
        return (3.0, 4.0)
    if litter_size <= 6:
        return (4.0, 5.0)
    return (5.0, 6.0)


def _append_once(items: list[str], code: str) -> None:
    if code not in items:
        items.append(code)


def compute_energy(profile: NutritionProfileInput) -> EnergyTarget:
    """Посчитать RER/MER, диапазон ккал и воду для профиля.

    Приоритет состояний: лактация → беременность → рост → снижение/набор веса
    → активность → взрослая норма. Это осознанно: рост и репродукция важнее
    косметической коррекции веса.

    Если ``birth_date`` задана, но находится в будущем, growth-коэффициенты
    не применяются: питомец считается взрослым по активности/стерилизации, а в
    ``warnings`` добавляется ``invalid_birth_date``. ``birth_date=None``
    по-прежнему означает взрослого без предупреждения.

    Raises:
        ValueError: при некорректной массе, BCS, целевой массе или помёте.
    """
    _validate_weight(profile.weight_kg)
    if profile.bcs is not None:
        _validate_bcs(profile.bcs)
    if profile.target_weight_kg is not None:
        _validate_target(profile.target_weight_kg)
    if profile.lactating and profile.litter_size is not None and profile.litter_size <= 0:
        raise ValueError("Размер помёта должен быть положительным целым числом.")

    warnings: list[str] = []
    target = profile.target_weight_kg
    months: int | None = None
    if profile.birth_date is not None:
        months = age_in_months(profile.birth_date)
        if months is None:
            _append_once(warnings, WARNING_INVALID_BIRTH_DATE)

    losing = (
        profile.bcs is not None
        and profile.bcs >= 6
        and target is not None
        and target < profile.weight_kg
    )
    gaining = (
        profile.bcs is not None
        and profile.bcs <= 3
        and target is not None
        and target > profile.weight_kg
    )

    rer_weight = profile.weight_kg
    if profile.lactating:
        low, high = _lactation_factors(profile.litter_size)
    elif profile.pregnant:
        low, high = _PREGNANCY
    elif months is not None and months < 12:
        low, high = _GROWTH_YOUNG if months < 4 else _GROWTH_OLDER
    elif losing:
        low, high = _LOSS_CAT if profile.species == "cat" else _LOSS_DOG
        assert target is not None  # гарантировано условием losing
        rer_weight = target
    elif gaining:
        low, high = _GAIN
        assert target is not None  # гарантировано условием gaining
        rer_weight = target
    elif profile.activity_level == "working":
        low, high = _WORKING
    elif profile.activity_level == "low":
        low, high = _LOW_CAT if profile.species == "cat" else _LOW_DOG
    elif profile.activity_level == "high":
        low, high = _HIGH_CAT if profile.species == "cat" else _HIGH_DOG
    elif profile.species == "cat":
        low, high = _ADULT_CAT
    elif profile.neutered:
        low, high = _ADULT_DOG_NEUTERED
    else:
        low, high = _ADULT_DOG_INTACT

    rer = rer_kcal(rer_weight)
    kcal_min_raw = rer * low
    kcal_max_raw = rer * high
    if losing:
        # Инвариант Design v2 §7.2: не опускаться ниже RER целевой массы.
        kcal_min_raw = max(kcal_min_raw, rer)
        kcal_max_raw = max(kcal_max_raw, rer)

    kcal_min = _round1(kcal_min_raw)
    kcal_max = _round1(kcal_max_raw)
    mer = _round1((kcal_min + kcal_max) / 2.0)
    mer_factor = _round2(mer / rer) if rer > 0 else 0.0

    water_low, water_high = _WATER_CAT if profile.species == "cat" else _WATER_DOG
    water_ml_min = _round1(water_low * profile.weight_kg)
    water_ml_max = _round1(water_high * profile.weight_kg)

    if profile.bcs is not None and profile.bcs >= 8:
        _append_once(warnings, WARNING_HIGH_RISK)
        _append_once(warnings, WARNING_VET_REVIEW)
    if profile.pregnant or profile.lactating or profile.conditions:
        _append_once(warnings, WARNING_VET_REVIEW)
    if losing and profile.species == "cat":
        _append_once(warnings, WARNING_CAT_WEIGHT_LOSS)

    return EnergyTarget(
        rer_kcal=rer,
        mer_kcal=mer,
        mer_factor=mer_factor,
        kcal_min=kcal_min,
        kcal_max=kcal_max,
        water_ml_min=water_ml_min,
        water_ml_max=water_ml_max,
        target_weight_kg=target,
        warnings=tuple(warnings),
    )
