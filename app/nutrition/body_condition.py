"""Кондиция тела (BCS) и безопасная динамика веса (Design v2, T-193).

Девятибалльная шкала BCS и ограничения скорости снижения веса. Это
ориентиры для плана, а не медицинское назначение: при ожирении решение о
темпе принимает ветеринарный врач.
"""

from __future__ import annotations

import math

from app.nutrition.energy import Species

# Безопасная скорость снижения веса, доля массы тела в неделю.
_DOG_LOSS_RATE = (0.01, 0.02)  # 1–2 %/нед
_CAT_LOSS_RATE = (0.005, 0.01)  # 0.5–1 %/нед (риск hepatic lipidosis)


def classify_bcs(bcs: int) -> str:
    """Классифицировать BCS 1–9.

    Raises:
        ValueError: если BCS вне диапазона 1–9.
    """
    if not 1 <= bcs <= 9:
        raise ValueError("BCS должен быть целым числом от 1 до 9.")
    if bcs <= 3:
        return "underweight"
    if bcs <= 5:
        return "ideal"
    if bcs <= 7:
        return "overweight"
    return "obese"


def safe_weight_loss_rate_kg_per_week(
    current_kg: float, species: Species
) -> tuple[float, float]:
    """Диапазон безопасной скорости снижения веса, кг/нед.

    Собаки: 1–2 % массы в неделю; кошки: 0.5–1 %. При ожирении под
    ветконтролем допустимо быстрее, но функция намеренно возвращает
    консервативный диапазон.

    Raises:
        ValueError: при неположительной или неконечной массе.
    """
    if not math.isfinite(current_kg) or current_kg <= 0:
        raise ValueError("Масса тела должна быть положительным конечным числом.")

    low_rate, high_rate = _CAT_LOSS_RATE if species == "cat" else _DOG_LOSS_RATE
    return (
        round(current_kg * low_rate, 3),
        round(current_kg * high_rate, 3),
    )


def weeks_to_target(current_kg: float, target_kg: float, species: Species) -> int | None:
    """Сколько недель до целевой массы при верхней безопасной скорости.

    Возвращает ``0``, если цель уже достигнута или выше текущей массы.
    ``None`` — при некорректных данных или недостижимой цели.
    """
    if not math.isfinite(current_kg) or current_kg <= 0:
        return None
    if not math.isfinite(target_kg) or target_kg <= 0:
        return None
    if target_kg >= current_kg:
        return 0

    _low_rate, high_rate = _CAT_LOSS_RATE if species == "cat" else _DOG_LOSS_RATE
    # Верхняя граница скорости (high_rate) — самый быстрый безопасный темп.
    weekly_kg = current_kg * high_rate
    if weekly_kg <= 0:
        return None

    weeks = math.ceil((current_kg - target_kg) / weekly_kg)
    return max(weeks, 1)
