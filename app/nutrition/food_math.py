"""Математика корма (Design v2, T-194).

Пересчёт гарантированного анализа на сухое вещество, углеводы по разности,
оценка метаболической энергии по модифицированному Atwater, Ca:P и проверка
непротиворечивости этикетки. Без БД, API и LLM.

Все предупреждения и ошибки — строковые коды; тексты для пользователя живут
в локалях UI.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from app.nutrition.requirements import minimum_dm

# Сумма компонентов этикетки, выше которой данные считаем противоречивыми.
_LABEL_SUM_LIMIT = 100.5
# Ниже этой суммы гарантированный анализ неполон.
_INCOMPLETE_LABEL_SUM = 70.0
# Модифицированный Atwater, ккал/г: белок, жир, углеводы.
_ATWATER_PROTEIN = 3.5
_ATWATER_FAT = 8.5
_ATWATER_CARB = 3.5
# Приемлемое отношение Ca:P.
_CA_P_MIN = 1.0
_CA_P_MAX = 2.0

_DRY_MATTER_KEYS = ("protein", "fat", "fiber", "ash", "calcium", "phosphorus")


@dataclass(frozen=True)
class GuaranteedAnalysis:
    """Гарантированный анализ корма, % as-fed."""

    protein: float | None = None
    fat: float | None = None
    fiber: float | None = None
    ash: float | None = None
    moisture: float | None = None
    calcium: float | None = None
    phosphorus: float | None = None
    kcal_me_per_kg: float | None = None


@dataclass(frozen=True)
class FoodMathResult:
    """Результат анализа корма."""

    dry_matter: dict[str, float]
    carbs_dm_percent: float | None
    kcal_per_100g: float | None
    estimated_me: bool
    is_complete_hint: bool | None
    warnings: tuple[str, ...] = field(default_factory=tuple)
    errors: tuple[str, ...] = field(default_factory=tuple)


def _is_number(value: float | None) -> bool:
    return value is not None and math.isfinite(value)


def _dry_matter_raw(value: float | None, moisture: float | None) -> float | None:
    """Перевести компонент на сухое вещество без округления."""
    if not _is_number(value) or not _is_number(moisture):
        return None
    assert value is not None and moisture is not None  # для mypy
    if moisture < 0 or moisture >= 100:
        return None
    return value / (100.0 - moisture) * 100.0


def to_dry_matter(value: float | None, moisture: float | None) -> float | None:
    """``value / (100 - moisture) * 100``, округлённое до 0.01.

    ``None`` — если данных нет или влажность вне диапазона ``[0, 100)``.
    """
    raw = _dry_matter_raw(value, moisture)
    if raw is None:
        return None
    rounded = round(raw, 2)
    return 0.0 if rounded == 0 else rounded


def carbs_by_difference_dm(a: GuaranteedAnalysis) -> float | None:
    """Углеводы на сухое вещество по разности.

    ``100 - protein - fat - fiber - ash`` после перевода каждого компонента
    на DM. Если какого-то компонента или влажности нет — ``None``.
    Отрицательный результат возвращается как есть: вызывающий код помечает
    этикетку противоречивой.
    """
    if (
        a.protein is None
        or a.fat is None
        or a.fiber is None
        or a.ash is None
        or a.moisture is None
    ):
        return None

    values = [
        _dry_matter_raw(a.protein, a.moisture),
        _dry_matter_raw(a.fat, a.moisture),
        _dry_matter_raw(a.fiber, a.moisture),
        _dry_matter_raw(a.ash, a.moisture),
    ]
    if any(value is None for value in values):
        return None

    total = 0.0
    for value in values:
        assert value is not None
        total += value
    carbs = 100.0 - total
    if abs(carbs) < 0.05:
        return 0.0
    return round(carbs, 1)


def _as_fed_component(value: float | None) -> float:
    """Значение as-fed для Atwater; отсутствующий компонент считаем нулём."""
    if not _is_number(value):
        return 0.0
    assert value is not None
    return max(value, 0.0)


def estimate_kcal_per_100g(a: GuaranteedAnalysis) -> tuple[float | None, bool]:
    """Оценить калорийность на 100 г.

    Если задана валидная ``kcal_me_per_kg`` — берём её (``estimated_me=False``).
    Иначе считаем по модифицированному Atwater:
    ``3.5*protein + 8.5*fat + 3.5*carb``, где carb — as-fed по разности.
    Без белка или жира оценка невозможна — ``(None, False)``.
    """
    if _is_number(a.kcal_me_per_kg):
        assert a.kcal_me_per_kg is not None
        if a.kcal_me_per_kg > 0:
            return (round(a.kcal_me_per_kg / 10.0, 1), False)

    if not _is_number(a.protein) or not _is_number(a.fat):
        return (None, False)
    assert a.protein is not None and a.fat is not None
    if a.protein < 0 or a.fat < 0:
        return (None, False)

    protein = a.protein
    fat = a.fat
    fiber = _as_fed_component(a.fiber)
    ash = _as_fed_component(a.ash)
    moisture = _as_fed_component(a.moisture)
    carbs = max(100.0 - protein - fat - fiber - ash - moisture, 0.0)

    kcal = _ATWATER_PROTEIN * protein + _ATWATER_FAT * fat + _ATWATER_CARB * carbs
    return (round(kcal, 1), True)


def _append_once(items: list[str], code: str) -> None:
    if code not in items:
        items.append(code)


def analyze_food(
    a: GuaranteedAnalysis, *, species: str, life_stage: str
) -> FoodMathResult:
    """Полный детерминированный разбор гарантированного анализа."""
    warnings: list[str] = []
    errors: list[str] = []

    moisture = a.moisture
    moisture_valid = moisture is None or (_is_number(moisture) and 0 <= moisture < 100)
    if not moisture_valid:
        _append_once(errors, "invalid_moisture")

    raw_components: dict[str, float] = {}
    for name, value in (
        ("protein", a.protein),
        ("fat", a.fat),
        ("fiber", a.fiber),
        ("ash", a.ash),
        ("moisture", a.moisture),
    ):
        if value is None:
            continue
        if not math.isfinite(value) or value < 0:
            _append_once(errors, "invalid_value")
            continue
        raw_components[name] = value

    dry_matter: dict[str, float] = {}
    if moisture_valid:
        for name, value in (
            ("protein", a.protein),
            ("fat", a.fat),
            ("fiber", a.fiber),
            ("ash", a.ash),
            ("calcium", a.calcium),
            ("phosphorus", a.phosphorus),
        ):
            dm = to_dry_matter(value, moisture)
            if dm is not None:
                dry_matter[name] = dm

    label_sum = sum(raw_components.values())
    if label_sum > _LABEL_SUM_LIMIT:
        _append_once(warnings, "conflicting_label")
    if label_sum < _INCOMPLETE_LABEL_SUM:
        _append_once(warnings, "incomplete_analysis")

    carbs = carbs_by_difference_dm(a) if moisture_valid else None
    if carbs is not None and carbs < 0:
        _append_once(warnings, "conflicting_label")
        _append_once(errors, "conflicting_label")
        carbs = None

    kcal_per_100g, estimated_me = estimate_kcal_per_100g(a)
    if kcal_per_100g is None:
        _append_once(errors, "missing_calories")

    protein_dm = dry_matter.get("protein")
    fat_dm = dry_matter.get("fat")
    minimum = minimum_dm(species, life_stage)
    if protein_dm is None or fat_dm is None or minimum is None:
        is_complete_hint: bool | None = None
    else:
        is_complete_hint = protein_dm >= minimum[0] and fat_dm >= minimum[1]

    calcium = a.calcium
    phosphorus = a.phosphorus
    if _is_number(calcium) and _is_number(phosphorus):
        assert calcium is not None and phosphorus is not None
        if phosphorus <= 0:
            _append_once(warnings, "ca_p_ratio")
        else:
            ratio = calcium / phosphorus
            if not _CA_P_MIN <= ratio <= _CA_P_MAX:
                _append_once(warnings, "ca_p_ratio")

    return FoodMathResult(
        dry_matter=dry_matter,
        carbs_dm_percent=carbs,
        kcal_per_100g=kcal_per_100g,
        estimated_me=estimated_me,
        is_complete_hint=is_complete_hint,
        warnings=tuple(warnings),
        errors=tuple(errors),
    )


def grams_per_day(kcal_target: float, kcal_per_100g: float) -> float:
    """Сколько граммов корма в день нужно для целевой калорийности.

    Raises:
        ValueError: при неположительных или неконечных аргументах.
    """
    if not math.isfinite(kcal_target) or kcal_target <= 0:
        raise ValueError("Целевая калорийность должна быть положительным конечным числом.")
    if not math.isfinite(kcal_per_100g) or kcal_per_100g <= 0:
        raise ValueError("Калорийность корма должна быть положительным конечным числом.")

    grams = kcal_target / kcal_per_100g * 100.0
    return round(grams, 2)
