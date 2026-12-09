"""Life stage и минимальные уровни нутриентов (Design v2, T-193).

Ориентиры минимальных уровней на сухое вещество — по AAFCO Dog/Cat Food
Nutrient Profiles (взрослые и рост). Значения используются только как
подсказка «полнорационности» по гарантированному анализу, а не как диагноз.

Модуль не дублирует safety-движок: здесь нет правил опасных продуктов и
ветфлагов, только life stage и справочник минимальных уровней.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from app.nutrition.energy import NutritionProfileInput, age_in_months

LifeStage = Literal["puppy", "kitten", "adult", "senior"]

# Минимальные уровни на сухое вещество (%), AAFCO-ориентиры:
# (белок, жир). Ключ — (species, life_stage).
MINIMUM_DM: dict[tuple[str, str], tuple[float, float]] = {
    ("dog", "adult"): (18.0, 5.5),
    ("dog", "puppy"): (22.5, 8.5),
    ("cat", "adult"): (26.0, 9.0),
    ("cat", "kitten"): (30.0, 9.0),
}

# Коды известных состояний (Design v2 §6.1). safety.py может расширять их,
# но этот кортеж — единый словарь домена для planner/API.
_CONDITION_CODES: tuple[str, ...] = (
    "ckd",
    "diabetes",
    "obesity",
    "pancreatitis",
    "food_allergy",
    "gi",
    "urolithiasis",
    "heart",
    "liver",
    "hypothyroidism",
    "epilepsy",
    "pregnancy",
    "lactation",
    "growth",
)

_DOG_SENIOR_MONTHS = 8 * 12
_CAT_SENIOR_MONTHS = 10 * 12
_GROWTH_MONTHS = 12


def life_stage(profile: NutritionProfileInput) -> LifeStage:
    """Определить life stage по возрасту.

    Без ``birth_date`` считаем взрослым: это самый безопасный дефолт, он не
    завышает энергию роста. Собака: <12 мес — puppy, >=8 лет — senior.
    Кошка: <12 мес — kitten, >=10 лет — senior.
    """
    if profile.birth_date is None:
        return "adult"

    months = age_in_months(profile.birth_date, today=date.today())
    if months is None:
        # Будущая дата рождения — некорректный ввод. Не применяем growth-
        # коэффициенты: безопаснее считать взрослым, а warning выставит
        # energy.compute_energy (invalid_birth_date).
        return "adult"
    if profile.species == "dog":
        if months < _GROWTH_MONTHS:
            return "puppy"
        if months >= _DOG_SENIOR_MONTHS:
            return "senior"
        return "adult"

    if months < _GROWTH_MONTHS:
        return "kitten"
    if months >= _CAT_SENIOR_MONTHS:
        return "senior"
    return "adult"


def minimum_dm(species: str, life_stage: str) -> tuple[float, float] | None:
    """Минимальные (белок, жир) на сухое вещество или ``None``.

    ``senior`` трактуется как взрослая норма, ``all`` — тоже. Неизвестные
    комбинации возвращают ``None``: вызывающий код не должен угадывать.
    """
    stage = "adult" if life_stage in {"senior", "all"} else life_stage
    return MINIMUM_DM.get((species, stage))


def condition_codes() -> tuple[str, ...]:
    """Кортеж известных кодов состояний домена питания."""
    return _CONDITION_CODES
