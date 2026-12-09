"""Домашние и натуральные рационы: итоги, adequacy и порции (T-217).

Детерминированное ядро без БД, API и LLM. Пользователь собирает рецепт из
ингредиентов, модуль считает сумму калорий и нутриентов, переводит макро- и
минеральные показатели на сухое вещество, показывает дефициты и запрещает
активацию при неполных данных (Design_v2_Nutrition.md §4.8, §7.5).

Единицы на 100 г, которые обязан передать вызывающий код:

- ``water``, ``protein``, ``fat``, ``fiber``, ``ash``, ``calcium``,
  ``phosphorus``, ``taurine``, ``arachidonic_acid``, ``omega3`` — граммы;
- ``kcal`` — килокалории;
- ``zinc``, ``iron``, ``copper`` — миллиграммы;
- ``vitamin_a``, ``vitamin_d``, ``vitamin_e`` — IU.

Витамины сравниваются только в IU: если источник даёт мкг/мг, преобразование
в IU выполняет импортёр ингредиентов, а не этот модуль. Отсутствующее
значение никогда не считается нулём: итог по нутриенту становится ``None``,
рецепт получает ``nutrient_data_incomplete`` и не может быть активирован.

Модуль не назначает добавки, дозировки препаратов и лечебные диеты. Тексты
находок носят справочный характер и всегда отправляют к ветеринару-
нутрициологу.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.nutrition.requirements import minimum_dm

Species = Literal["dog", "cat"]
Basis = Literal["per_100g_raw", "per_100g_cooked", "per_100g_dry"]

_BASES: tuple[str, ...] = ("per_100g_raw", "per_100g_cooked", "per_100g_dry")
_STATES: tuple[str, ...] = ("raw", "cooked")
_LIFE_STAGES: tuple[str, ...] = ("puppy", "kitten", "adult", "senior", "all")

#: Все нутриентные поля, которые суммируются за рецепт.
_NUTRIENT_FIELDS: tuple[str, ...] = (
    "water",
    "protein",
    "fat",
    "fiber",
    "ash",
    "kcal",
    "calcium",
    "phosphorus",
    "taurine",
    "arachidonic_acid",
    "zinc",
    "iron",
    "copper",
    "vitamin_a",
    "vitamin_d",
    "vitamin_e",
    "omega3",
)

#: Поля, которые переводятся в проценты на сухое вещество.
_DM_FIELDS: tuple[str, ...] = (
    "protein",
    "fat",
    "fiber",
    "ash",
    "calcium",
    "phosphorus",
    "taurine",
    "arachidonic_acid",
)

#: Поля, которые консервативно теряются при готовке (Design §7.5).
_COOKING_LOSS_FIELDS: tuple[str, ...] = (
    "protein",
    "fat",
    "vitamin_a",
    "vitamin_d",
    "vitamin_e",
    "omega3",
)

#: Ключевые поля: без них дефицит не оценивается, активация запрещена.
_REQUIRED_FIELDS: tuple[str, ...] = (
    "water",
    "protein",
    "fat",
    "calcium",
    "phosphorus",
    "kcal",
)

_CA_P_MIN = 1.0
_CA_P_MAX = 2.0
_CA_P_CRITICAL_LOW = 0.5
_CA_P_CRITICAL_HIGH = 3.0

#: Минимальный кальций, % DM (Design §7.5, консервативно).
_CA_DM_MIN: dict[str, float] = {"dog": 0.5, "cat": 0.6}
_TAURINE_DM_MIN = 0.1
_ARACHIDONIC_DM_MIN = 0.02

#: Минералы, мг/кг DM.
_MINERAL_MIN_PER_KG_DM: dict[str, float] = {
    "zinc": 80.0,
    "iron": 80.0,
    "copper": 7.3,
}

#: Витамины, IU/кг DM.
_VITAMIN_MIN_PER_KG_DM: dict[str, float] = {
    "vitamin_a": 5000.0,
    "vitamin_d": 500.0,
    "vitamin_e": 50.0,
}

_FIELD_LABELS: dict[str, str] = {
    "water": "вода",
    "protein": "белок",
    "fat": "жир",
    "fiber": "клетчатка",
    "ash": "зола",
    "kcal": "калорийность",
    "calcium": "кальций",
    "phosphorus": "фосфор",
    "taurine": "таурин",
    "arachidonic_acid": "арахидоновая кислота",
    "zinc": "цинк",
    "iron": "железо",
    "copper": "медь",
    "vitamin_a": "витамин A",
    "vitamin_d": "витамин D",
    "vitamin_e": "витамин E",
    "omega3": "омега-3",
}

_DEFAULT_ACTION = (
    "Обсудите с ветеринаром-нутрициологом; это не является назначением."
)


@dataclass(frozen=True)
class RecipeIngredient:
    """Ингредиент рецепта: масса и нутриентный профиль на 100 г."""

    ingredient_id: int | None
    name: str
    grams: float
    basis: Basis
    state: Literal["raw", "cooked"]
    water: float | None = None
    protein: float | None = None
    fat: float | None = None
    fiber: float | None = None
    ash: float | None = None
    kcal: float | None = None
    calcium: float | None = None
    phosphorus: float | None = None
    taurine: float | None = None
    arachidonic_acid: float | None = None
    zinc: float | None = None
    iron: float | None = None
    copper: float | None = None
    vitamin_a: float | None = None
    vitamin_d: float | None = None
    vitamin_e: float | None = None
    omega3: float | None = None
    is_supplement: bool = False


@dataclass(frozen=True)
class RecipeTotals:
    """Суммы за рецепт и показатели на сухое вещество."""

    kcal: float
    grams: float
    water_g: float
    nutrients: dict[str, float | None]
    dm_percent: float | None
    nutrients_dm: dict[str, float | None]


@dataclass(frozen=True)
class AdequacyFinding:
    """Одна находка adequacy: код, важность и текст без назначений."""

    code: str
    severity: Literal["info", "warning", "critical"]
    nutrient: str
    message_ru: str
    action_ru: str


@dataclass(frozen=True)
class RecipeAdequacy:
    """Результат проверки рецепта."""

    findings: tuple[AdequacyFinding, ...]
    nutrient_data_incomplete: bool
    activation_allowed: bool
    vet_review_required: bool = True


@dataclass(frozen=True)
class RecipeDraft:
    """Черновик домашнего рациона с порциями."""

    totals: RecipeTotals
    adequacy: RecipeAdequacy
    kcal_per_day: float
    grams_per_day: float
    meals_per_day: int
    grams_per_meal: float
    warnings: tuple[str, ...]


def _field_value(item: RecipeIngredient, field: str) -> float | None:
    """Значение поля ингредиента; ``None``/NaN/inf/отрицательное — нет данных.

    Отрицательный нутриент — заведомо испорченный ввод. Считать его нулём
    нельзя: это занизило бы дефицит. Поэтому такое значение трактуется как
    отсутствующее, а рецепт помечается неполным.
    """
    value = getattr(item, field)
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _complete_total(
    items: Sequence[RecipeIngredient], field: str
) -> float | None:
    """Сумма ``grams * value / 100``; ``None``, если значение есть не у всех."""
    total = 0.0
    for item in items:
        value = _field_value(item, field)
        if value is None:
            return None
        total += item.grams * value / 100.0
    return total


def _partial_total(items: Sequence[RecipeIngredient], field: str) -> float:
    """Сумма только по известным значениям (для ``kcal`` и ``water_g``)."""
    total = 0.0
    for item in items:
        value = _field_value(item, field)
        if value is not None:
            total += item.grams * value / 100.0
    return total


def _validate_cooking_loss(cooking_loss: float) -> None:
    if not math.isfinite(cooking_loss) or not 0.0 <= cooking_loss <= 0.5:
        raise ValueError("Потери при готовке должны быть в диапазоне 0.0–0.5.")


def compute_totals(
    items: Sequence[RecipeIngredient], *, cooking_loss: float = 0.0
) -> RecipeTotals:
    """Суммировать нутриенты рецепта и перевести макронутриенты на DM.

    Если хотя бы у одного ингредиента поле отсутствует, итог по этому полю —
    ``None``: дефицит не занижается. ``cooking_loss`` применяется после
    суммирования к белку, жиру, витаминам A/D/E и омега-3; вода, минералы и
    клетчатка не меняются.

    Raises:
        ValueError: пустой список, неположительная/неконечная масса,
            неизвестный базис или состояние, потери вне ``[0, 0.5]``.
    """
    if not items:
        raise ValueError("Рецепт должен содержать хотя бы один ингредиент.")
    _validate_cooking_loss(cooking_loss)

    total_grams = 0.0
    for index, item in enumerate(items, start=1):
        if not math.isfinite(item.grams) or item.grams <= 0:
            raise ValueError(
                f"Ингредиент #{index} ({item.name}): масса должна быть "
                "положительным конечным числом."
            )
        if item.basis not in _BASES:
            raise ValueError(f"Ингредиент #{index}: неизвестный базис {item.basis!r}.")
        if item.state not in _STATES:
            raise ValueError(f"Ингредиент #{index}: неизвестное состояние {item.state!r}.")
        total_grams += item.grams

    nutrients: dict[str, float | None] = {}
    for field in _NUTRIENT_FIELDS:
        total = _complete_total(items, field)
        if total is not None and field in _COOKING_LOSS_FIELDS:
            total *= 1.0 - cooking_loss
        nutrients[field] = None if total is None else round(total, 6)

    water_g = _partial_total(items, "water")
    kcal = _partial_total(items, "kcal")

    dm_percent: float | None = None
    if nutrients["water"] is not None and total_grams > 0:
        water_percent = water_g / total_grams * 100.0
        if 0.0 <= water_percent <= 100.0:
            dm_percent = round(100.0 - water_percent, 2)

    nutrients_dm: dict[str, float | None] = {field: None for field in _DM_FIELDS}
    if dm_percent is not None and 0.0 < dm_percent <= 100.0:
        grams_dm = total_grams * dm_percent / 100.0
        if grams_dm > 0:
            for field in _DM_FIELDS:
                value = nutrients[field]
                if value is not None:
                    nutrients_dm[field] = round(value / grams_dm * 100.0, 4)

    return RecipeTotals(
        kcal=round(kcal, 2),
        grams=round(total_grams, 2),
        water_g=round(water_g, 2),
        nutrients=nutrients,
        dm_percent=dm_percent,
        nutrients_dm=nutrients_dm,
    )


def _missing_fields(totals: RecipeTotals, *, species: Species) -> list[str]:
    """Ключевые поля, без которых adequacy недостоверна.

    Для кошек таурин и арахидоновая кислота обязательны: если данных нет,
    это не «ноль», а неизвестность, и активация рецепта запрещена.
    """
    missing = [field for field in _REQUIRED_FIELDS if totals.nutrients.get(field) is None]
    if totals.dm_percent is None and "water" not in missing:
        missing.append("water")
    if species == "cat":
        for field in ("taurine", "arachidonic_acid"):
            if totals.nutrients.get(field) is None and field not in missing:
                missing.append(field)
    return missing


def _per_kg_dm(total: float, grams_dm: float) -> float:
    """Перевести суммарное значение (мг или IU) в единицы на кг DM."""
    return total / grams_dm * 1000.0


def evaluate_adequacy(
    totals: RecipeTotals,
    *,
    species: Species,
    life_stage: str,
    conditions: Sequence[str] = (),
) -> RecipeAdequacy:
    """Проверить рецепт по консервативным ориентирам.

    Проверки не являются назначением: при дефиците модуль называет нутриент и
    отправляет к ветеринару-нутрициологу. Активация разрешена только при
    полных ключевых данных и отсутствии ``critical`` находок.

    Raises:
        ValueError: неизвестный вид или life stage.
    """
    if species not in ("dog", "cat"):
        raise ValueError("Вид должен быть 'dog' или 'cat'.")
    if life_stage not in _LIFE_STAGES:
        raise ValueError(f"Неизвестный life stage: {life_stage!r}.")

    minimum = minimum_dm(species, life_stage)
    if minimum is None:
        raise ValueError(
            f"Нет ориентиров для комбинации species={species!r}, life_stage={life_stage!r}."
        )

    findings: list[AdequacyFinding] = []
    nutrients = totals.nutrients
    nutrients_dm = totals.nutrients_dm
    dm_percent = totals.dm_percent
    grams_dm = (
        totals.grams * dm_percent / 100.0
        if dm_percent is not None and 0.0 < dm_percent <= 100.0
        else None
    )

    protein_dm = nutrients_dm.get("protein")
    fat_dm = nutrients_dm.get("fat")
    if protein_dm is not None and protein_dm < minimum[0]:
        findings.append(
            AdequacyFinding(
                code="protein_gap",
                severity="critical",
                nutrient="protein",
                message_ru=(
                    f"Белок на сухое вещество ниже ориентировочного минимума: "
                    f"{protein_dm:.2f} % DM < {minimum[0]:.2f} % DM."
                ),
                action_ru=_DEFAULT_ACTION,
            )
        )
    if fat_dm is not None and fat_dm < minimum[1]:
        findings.append(
            AdequacyFinding(
                code="fat_gap",
                severity="critical",
                nutrient="fat",
                message_ru=(
                    f"Жир на сухое вещество ниже ориентировочного минимума: "
                    f"{fat_dm:.2f} % DM < {minimum[1]:.2f} % DM."
                ),
                action_ru=_DEFAULT_ACTION,
            )
        )

    calcium = nutrients.get("calcium")
    phosphorus = nutrients.get("phosphorus")
    if calcium is not None and phosphorus is not None:
        if phosphorus <= 0:
            findings.append(
                AdequacyFinding(
                    code="ca_p_imbalance",
                    severity="warning",
                    nutrient="calcium",
                    message_ru=(
                        "Соотношение кальция и фосфора проверить нельзя: "
                        "фосфор не определён или равен нулю."
                    ),
                    action_ru=_DEFAULT_ACTION,
                )
            )
        else:
            ratio = calcium / phosphorus
            if not _CA_P_MIN <= ratio <= _CA_P_MAX:
                severity: Literal["warning", "critical"] = (
                    "critical"
                    if ratio < _CA_P_CRITICAL_LOW or ratio > _CA_P_CRITICAL_HIGH
                    else "warning"
                )
                findings.append(
                    AdequacyFinding(
                        code="ca_p_imbalance",
                        severity=severity,
                        nutrient="calcium",
                        message_ru=(
                            "Соотношение кальция и фосфора вне ориентировочного "
                            f"диапазона 1.0–2.0: {ratio:.2f}."
                        ),
                        action_ru=_DEFAULT_ACTION,
                    )
                )

    calcium_dm = nutrients_dm.get("calcium")
    calcium_min = _CA_DM_MIN[species]
    if calcium_dm is not None and calcium_dm < calcium_min:
        findings.append(
            AdequacyFinding(
                code="calcium_gap",
                severity="critical",
                nutrient="calcium",
                message_ru=(
                    f"Кальций на сухое вещество ниже ориентировочного минимума: "
                    f"{calcium_dm:.2f} % DM < {calcium_min:.2f} % DM."
                ),
                action_ru=_DEFAULT_ACTION,
            )
        )

    if species == "cat":
        taurine_dm = nutrients_dm.get("taurine")
        if taurine_dm is not None and taurine_dm < _TAURINE_DM_MIN:
            findings.append(
                AdequacyFinding(
                    code="taurine_gap",
                    severity="critical",
                    nutrient="taurine",
                    message_ru=(
                        "Таурин на сухое вещество ниже ориентировочного минимума "
                        f"для кошек: {taurine_dm:.3f} % DM < {_TAURINE_DM_MIN:.2f} % DM."
                    ),
                    action_ru=_DEFAULT_ACTION,
                )
            )
        arachidonic_dm = nutrients_dm.get("arachidonic_acid")
        if arachidonic_dm is not None and arachidonic_dm < _ARACHIDONIC_DM_MIN:
            findings.append(
                AdequacyFinding(
                    code="arachidonic_gap",
                    severity="critical",
                    nutrient="arachidonic_acid",
                    message_ru=(
                        "Арахидоновая кислота на сухое вещество ниже "
                        "ориентировочного минимума для кошек: "
                        f"{arachidonic_dm:.3f} % DM < {_ARACHIDONIC_DM_MIN:.2f} % DM."
                    ),
                    action_ru=_DEFAULT_ACTION,
                )
            )

    if grams_dm is not None and grams_dm > 0:
        for field, threshold in _MINERAL_MIN_PER_KG_DM.items():
            value = nutrients.get(field)
            if value is None:
                continue
            per_kg = _per_kg_dm(value, grams_dm)
            if per_kg < threshold:
                findings.append(
                    AdequacyFinding(
                        code="mineral_gap",
                        severity="warning",
                        nutrient=field,
                        message_ru=(
                            f"{_FIELD_LABELS[field].capitalize()} ниже "
                            "ориентировочного минимума: "
                            f"{per_kg:.1f} мг/кг DM < {threshold:.1f} мг/кг DM."
                        ),
                        action_ru=_DEFAULT_ACTION,
                    )
                )

        for field, threshold in _VITAMIN_MIN_PER_KG_DM.items():
            value = nutrients.get(field)
            if value is None:
                continue
            per_kg = _per_kg_dm(value, grams_dm)
            if per_kg < threshold:
                findings.append(
                    AdequacyFinding(
                        code="vitamin_gap",
                        severity="warning",
                        nutrient=field,
                        message_ru=(
                            f"{_FIELD_LABELS[field]} ниже ориентировочного "
                            "минимума: "
                            f"{per_kg:.1f} IU/кг DM < {threshold:.1f} IU/кг DM."
                        ),
                        action_ru=_DEFAULT_ACTION,
                    )
                )

    if nutrients.get("omega3") is None:
        findings.append(
            AdequacyFinding(
                code="omega3_gap",
                severity="info",
                nutrient="omega3",
                message_ru=(
                    "Данных по омега-3 нет: показатель рекомендательный и "
                    "не блокирует черновик."
                ),
                action_ru=_DEFAULT_ACTION,
            )
        )

    missing = _missing_fields(totals, species=species)
    incomplete = bool(missing)
    if incomplete:
        missing_text = ", ".join(_FIELD_LABELS.get(field, field) for field in missing)
        findings.append(
            AdequacyFinding(
                code="nutrient_data_incomplete",
                severity="warning",
                nutrient=",".join(missing),
                message_ru=(
                    f"Не хватает данных: {missing_text}. Дефицит не оценивается, "
                    "активация рецепта запрещена."
                ),
                action_ru=_DEFAULT_ACTION,
            )
        )

    if conditions:
        findings.append(
            AdequacyFinding(
                code="condition_review",
                severity="info",
                nutrient="conditions",
                message_ru=(
                    "Указаны состояния: "
                    f"{', '.join(conditions)}. Рацион требует клинической оценки."
                ),
                action_ru=_DEFAULT_ACTION,
            )
        )

    activation_allowed = not incomplete and not any(
        finding.severity == "critical" for finding in findings
    )
    return RecipeAdequacy(
        findings=tuple(findings),
        nutrient_data_incomplete=incomplete,
        activation_allowed=activation_allowed,
        vet_review_required=True,
    )


def portion_grams(totals: RecipeTotals, *, kcal_target: float) -> float:
    """Сколько граммов рецепта нужно на целевую калорийность.

    Raises:
        ValueError: неположительная/неконечная цель, пустой или нулевой рецепт.
    """
    if not math.isfinite(kcal_target) or kcal_target <= 0:
        raise ValueError("Целевая калорийность должна быть положительным конечным числом.")
    if not math.isfinite(totals.grams) or totals.grams <= 0:
        raise ValueError("Масса рецепта должна быть положительным конечным числом.")
    if not math.isfinite(totals.kcal) or totals.kcal <= 0:
        raise ValueError("Калорийность рецепта должна быть положительным конечным числом.")

    kcal_per_gram = totals.kcal / totals.grams
    return round(kcal_target / kcal_per_gram, 2)


def build_recipe(
    items: Sequence[RecipeIngredient],
    *,
    species: Species,
    life_stage: str,
    kcal_target: float | None = None,
    meals_per_day: int = 2,
    conditions: Sequence[str] = (),
    cooking_loss: float = 0.0,
) -> RecipeDraft:
    """Собрать черновик домашнего рациона: итоги, adequacy и порции.

    Без ``kcal_target`` рецепт считается рационом на день: ``grams_per_day``
    равно массе всех ингредиентов. С ``kcal_target`` граммы пересчитываются
    через калорийность рецепта.

    Raises:
        ValueError: нарушения валидации ингредиентов, вида, life stage,
            кратности кормления или целевой калорийности.
    """
    if not isinstance(meals_per_day, int) or isinstance(meals_per_day, bool):
        raise ValueError("Число кормлений должно быть целым от 1 до 6.")
    if not 1 <= meals_per_day <= 6:
        raise ValueError("Число кормлений должно быть от 1 до 6.")
    if kcal_target is not None and (
        not math.isfinite(kcal_target) or kcal_target <= 0
    ):
        raise ValueError("Целевая калорийность должна быть положительным конечным числом.")

    totals = compute_totals(items, cooking_loss=cooking_loss)
    adequacy = evaluate_adequacy(
        totals,
        species=species,
        life_stage=life_stage,
        conditions=conditions,
    )

    if kcal_target is None:
        kcal_per_day = totals.kcal
        grams_per_day = totals.grams
    else:
        kcal_per_day = kcal_target
        grams_per_day = portion_grams(totals, kcal_target=kcal_target)

    warnings: list[str] = []
    if any(item.state == "raw" for item in items):
        warnings.append("raw_diet_risk")
    if cooking_loss > 0:
        warnings.append("cooking_loss_applied")

    return RecipeDraft(
        totals=totals,
        adequacy=adequacy,
        kcal_per_day=round(kcal_per_day, 2),
        grams_per_day=round(grams_per_day, 2),
        meals_per_day=meals_per_day,
        grams_per_meal=round(grams_per_day / meals_per_day, 2),
        warnings=tuple(warnings),
    )
