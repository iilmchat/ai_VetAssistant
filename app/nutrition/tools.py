"""Инструменты Function Calling домена питания (T-205).

Модуль отдаёт языковой модели OpenAI-совместимые JSON-схемы четырёх
инструментов и детерминированно исполняет их на сервере:

- ``calculate_energy_requirements`` — RER/MER, вода и ветфлаг;
- ``check_food_safety`` — опасные продукты и состояния без дозировок;
- ``create_feeding_plan`` — черновик плана по профилю и корму;
- ``analyze_food_label`` — разбор текста этикетки без создания корма.

Модель не считает числа сама: все значения приходят из ``energy``,
``safety``, ``planner`` и ``label_parser``. Аргументы модели не доверяем:
они проходят pydantic-валидацию с запретом лишних полей.

Ошибки исполнения — машинные коды (``patient_not_found``,
``patient_weight_required``, ``missing_calories``, ``invalid_arguments``),
а не сырые исключения: слой вызова превращает их в безопасное сообщение.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, Literal, TypeVar, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_patient
from app.nutrition.energy import (
    WARNING_VET_REVIEW,
    Activity,
    NutritionProfileInput,
    Species,
    compute_energy,
)
from app.nutrition.label_parser import parse_label_text
from app.nutrition.planner import PlanBuildError
from app.nutrition.requirements import condition_codes
from app.nutrition.safety import evaluate_safety
from app.nutrition.service import build_and_save_plan, get_plan_items

#: Имена инструментов питания (используются в реестре ``app.tools``).
CALCULATE_ENERGY_TOOL_NAME = "calculate_energy_requirements"
CHECK_FOOD_SAFETY_TOOL_NAME = "check_food_safety"
CREATE_FEEDING_PLAN_TOOL_NAME = "create_feeding_plan"
ANALYZE_FOOD_LABEL_TOOL_NAME = "analyze_food_label"

#: Допустимые коды состояний здоровья для аргумента ``conditions``.
CONDITION_CODES: tuple[str, ...] = condition_codes()

#: Максимальная длина текста этикетки (Design v2 §9.2).
MAX_LABEL_TEXT = 20000

_SPECIES_VALUES: tuple[str, ...] = ("dog", "cat")
_ACTIVITY_VALUES: tuple[str, ...] = ("low", "moderate", "high", "working")


# --- JSON-схемы инструментов ------------------------------------------------

CALCULATE_ENERGY_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": CALCULATE_ENERGY_TOOL_NAME,
        "description": (
            "Рассчитать ориентировочную суточную потребность в энергии и воде по "
            "карточке питомца. Все калории считает сервер: не подставляй числа "
            "самостоятельно. Верни пользователю диапазон ккал и предупреждения."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "patient_id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "ID карточки питомца пользователя.",
                },
                "weight_kg": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "description": "Текущая масса, кг. Если не передана — из карточки.",
                },
                "bcs": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 9,
                    "description": "Кондиция тела BCS по 9-балльной шкале.",
                },
                "target_weight_kg": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "description": "Целевая масса, кг, для снижения/набора веса.",
                },
                "activity_level": {
                    "type": "string",
                    "enum": list(_ACTIVITY_VALUES),
                    "description": "Уровень активности питомца.",
                },
                "neutered": {
                    "type": "boolean",
                    "description": "Стерилизован/кастрирован ли питомец.",
                },
                "conditions": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(CONDITION_CODES)},
                    "description": "Коды состояний здоровья из справочника.",
                },
                "pregnant": {
                    "type": "boolean",
                    "description": "Питомец беременна.",
                },
                "lactating": {
                    "type": "boolean",
                    "description": "Питомец кормит потомство.",
                },
            },
            "required": ["patient_id"],
            "additionalProperties": False,
        },
    },
}

CHECK_FOOD_SAFETY_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": CHECK_FOOD_SAFETY_TOOL_NAME,
        "description": (
            "Детерминированно проверить продукт или ингредиенты на опасность для "
            "собаки или кошки. Возвращает уровень риска и действие. Не содержит "
            "дозировок: сколько можно — решает только ветеринарный врач."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "species": {
                    "type": "string",
                    "enum": list(_SPECIES_VALUES),
                    "description": "Вид животного: dog или cat.",
                },
                "text": {
                    "type": "string",
                    "description": "Название продукта или вопрос пользователя.",
                },
                "ingredients": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Список ингредиентов, если известен.",
                },
            },
            "required": ["species", "text"],
            "additionalProperties": False,
        },
    },
}

CREATE_FEEDING_PLAN_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": CREATE_FEEDING_PLAN_TOOL_NAME,
        "description": (
            "Собрать и сохранить ЧЕРНОВИК плана кормления по профилю питомца и корму. "
            "План всегда создаётся в статусе draft и не активируется. Числа (ккал, "
            "граммы, график) считает сервер."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "patient_id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "ID карточки питомца пользователя.",
                },
                "food_id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "ID корма из библиотеки пользователя или каталога.",
                },
                "meals_per_day": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 6,
                    "default": 2,
                    "description": "Число приёмов пищи в сутки, от 1 до 6.",
                },
            },
            "required": ["patient_id", "food_id"],
            "additionalProperties": False,
        },
    },
}

ANALYZE_FOOD_LABEL_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": ANALYZE_FOOD_LABEL_TOOL_NAME,
        "description": (
            "Разобрать текст этикетки корма (гарантированный анализ, калорийность, "
            "вид, стадия, полнорационность). Не создаёт корм автоматически: вернуть "
            "пользователю поля и предупреждения для ручного подтверждения."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "maxLength": MAX_LABEL_TEXT,
                    "description": (
                        "Распознанный текст этикетки (до 20000 символов)."
                    ),
                },
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
}

#: Все инструменты питания в порядке реестра.
NUTRITION_TOOLS: tuple[dict[str, Any], ...] = (
    CALCULATE_ENERGY_TOOL,
    CHECK_FOOD_SAFETY_TOOL,
    CREATE_FEEDING_PLAN_TOOL,
    ANALYZE_FOOD_LABEL_TOOL,
)

#: Имена инструментов питания для маршрутизации исполнения.
NUTRITION_TOOL_NAMES: frozenset[str] = frozenset(
    str(tool["function"]["name"]) for tool in NUTRITION_TOOLS
)


# --- Валидация аргументов ----------------------------------------------------

_ModelT = TypeVar("_ModelT", bound=BaseModel)


class _CalculateEnergyArgs(BaseModel):
    """Аргументы ``calculate_energy_requirements``."""

    model_config = ConfigDict(extra="forbid")

    patient_id: int = Field(ge=1)
    weight_kg: float | None = Field(default=None, gt=0, lt=200)
    bcs: int | None = Field(default=None, ge=1, le=9)
    target_weight_kg: float | None = Field(default=None, gt=0, lt=200)
    activity_level: Activity | None = None
    neutered: bool | None = None
    conditions: list[str] = Field(default_factory=list)
    pregnant: bool = False
    lactating: bool = False

    @field_validator("conditions")
    @classmethod
    def _known_conditions(cls, value: list[str]) -> list[str]:
        known = set(CONDITION_CODES)
        cleaned: list[str] = []
        for raw in value:
            code = raw.strip().casefold()
            if code not in known:
                raise ValueError("unknown_condition")
            if code not in cleaned:
                cleaned.append(code)
        return cleaned


class _CheckSafetyArgs(BaseModel):
    """Аргументы ``check_food_safety``."""

    model_config = ConfigDict(extra="forbid")

    species: Literal["dog", "cat"]
    text: str = ""
    ingredients: list[str] = Field(default_factory=list)

    @field_validator("ingredients")
    @classmethod
    def _clean_ingredients(cls, value: list[str]) -> list[str]:
        return [item.strip() for item in value if item.strip()]


class _CreatePlanArgs(BaseModel):
    """Аргументы ``create_feeding_plan``."""

    model_config = ConfigDict(extra="forbid")

    patient_id: int = Field(ge=1)
    food_id: int = Field(ge=1)
    meals_per_day: int = Field(default=2, ge=1, le=6)


class _AnalyzeLabelArgs(BaseModel):
    """Аргументы ``analyze_food_label``."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(max_length=MAX_LABEL_TEXT)


def _parse_arguments(arguments: str | Mapping[str, Any] | None) -> dict[str, Any]:
    """Разобрать аргументы из JSON-строки или словаря.

    Raises:
        ValueError: аргументы не являются JSON-объектом (``invalid_arguments``).
    """
    if arguments is None:
        return {}
    if isinstance(arguments, str):
        stripped = arguments.strip()
        if not stripped:
            return {}
        try:
            parsed: Any = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError("invalid_arguments") from exc
    elif isinstance(arguments, Mapping):
        parsed = dict(arguments)
    else:
        raise ValueError("invalid_arguments")

    if not isinstance(parsed, dict):
        raise ValueError("invalid_arguments")
    return cast(dict[str, Any], parsed)


def _validate(model: type[_ModelT], arguments: Mapping[str, Any]) -> _ModelT:
    """Провалидировать аргументы модели, не раскрывая детали pydantic.

    Raises:
        ValueError: неверные или лишние аргументы (``invalid_arguments``).
    """
    try:
        return model.model_validate(dict(arguments))
    except ValidationError as exc:
        raise ValueError("invalid_arguments") from exc


# --- Исполнение --------------------------------------------------------------


async def _calculate_energy(
    session: AsyncSession,
    user_id: int,
    args: _CalculateEnergyArgs,
) -> dict[str, Any]:
    """Посчитать энергию по карточке и переопределениям из аргументов."""
    patient = await get_patient(
        session,
        user_id=user_id,
        patient_id=args.patient_id,
    )
    if patient is None:
        raise LookupError("patient_not_found")

    weight = args.weight_kg
    if weight is None and patient.weight is not None:
        weight = float(patient.weight)
    if weight is None or weight <= 0:
        raise ValueError("patient_weight_required")

    profile = NutritionProfileInput(
        species=cast(Species, patient.species),
        weight_kg=weight,
        birth_date=patient.birth_date,
        neutered=args.neutered if args.neutered is not None else False,
        activity_level=args.activity_level or "moderate",
        bcs=args.bcs,
        target_weight_kg=args.target_weight_kg,
        conditions=tuple(args.conditions),
        pregnant=args.pregnant,
        lactating=args.lactating,
    )
    energy = compute_energy(profile)

    return {
        "patient_id": patient.id,
        "rer_kcal": energy.rer_kcal,
        "mer_kcal": energy.mer_kcal,
        "mer_factor": energy.mer_factor,
        "kcal_min": energy.kcal_min,
        "kcal_max": energy.kcal_max,
        "water": {
            "ml_min": energy.water_ml_min,
            "ml_max": energy.water_ml_max,
        },
        "warnings": list(energy.warnings),
        "vet_review_required": WARNING_VET_REVIEW in energy.warnings,
    }


def _check_food_safety(args: _CheckSafetyArgs) -> dict[str, Any]:
    """Проверить текст и ингредиенты; вернуть находки без дозировок."""
    report = evaluate_safety(
        text=args.text,
        ingredients=tuple(args.ingredients),
        species=args.species,
    )
    findings: list[dict[str, Any]] = [
        {
            "code": finding.code,
            "severity": finding.severity,
            "rule_id": finding.rule_id,
            "title": finding.title_ru,
            "message": finding.message_ru,
            "action": finding.action_ru,
            "sources": list(finding.sources),
        }
        for finding in report.findings
    ]
    return {
        "species": args.species,
        "findings": findings,
        "codes": list(report.codes),
        "emergency": report.emergency,
        "vet_review_required": report.vet_review_required,
        "has_critical": report.has_critical,
    }


async def _create_feeding_plan(
    session: AsyncSession,
    user_id: int,
    args: _CreatePlanArgs,
) -> dict[str, Any]:
    """Собрать черновик плана, сохранить и вернуть структуру для модели."""
    try:
        plan = await build_and_save_plan(
            session,
            user_id=user_id,
            patient_id=args.patient_id,
            food_id=args.food_id,
            meals_per_day=args.meals_per_day,
        )
    except PlanBuildError as exc:
        # Стабильный код для LLM вместо сырого текста исключения.
        raise ValueError(exc.code) from exc

    items = await get_plan_items(session, plan.id)
    payload_items = [
        {
            "food_id": item.food_id,
            "role": item.role,
            "grams_per_day": float(item.grams_per_day),
            "kcal_per_day": float(item.kcal_per_day),
            "meals_per_day": item.meals_per_day,
            "schedule": list(item.schedule),
        }
        for item in items
    ]
    grams_per_day = round(sum(float(item.grams_per_day) for item in items), 2)
    meals_per_day = items[0].meals_per_day if items else args.meals_per_day

    return {
        "plan_id": plan.id,
        "status": plan.status,
        "mer_kcal": float(plan.mer_kcal),
        "kcal_target_min": float(plan.kcal_target_min),
        "kcal_target_max": float(plan.kcal_target_max),
        "grams_per_day": grams_per_day,
        "meals_per_day": meals_per_day,
        "vet_review_required": plan.vet_review_required,
        "safety_flags": list(plan.safety_flags),
        "items": payload_items,
        "explanation": plan.explanation,
        "sources": list(plan.sources),
    }


def _analyze_food_label(args: _AnalyzeLabelArgs) -> dict[str, Any]:
    """Разобрать этикетку и вернуть поля без создания ``Food``."""
    parsed = parse_label_text(args.text)
    return {
        "species": parsed.species,
        "life_stage": parsed.life_stage,
        "form": parsed.form,
        "brand": parsed.brand,
        "product_name": parsed.product_name,
        "guaranteed_analysis": parsed.guaranteed_analysis,
        "kcal": parsed.kcal_me_per_kg,
        "kcal_me_per_kg": parsed.kcal_me_per_kg,
        "is_complete": parsed.is_complete,
        "confidence": parsed.confidence,
        "warnings": list(parsed.warnings),
    }


async def execute_nutrition_tool(
    name: str,
    arguments: str | Mapping[str, Any] | None = None,
    *,
    session: AsyncSession,
    user_id: int,
) -> dict[str, Any]:
    """Выполнить инструмент питания и вернуть структурированный результат.

    ``user_id`` берётся из JWT, а не из аргументов модели: доступ к питомцам и
    кормам всегда ограничен владельцем.

    Raises:
        ValueError: неизвестный инструмент, неверные аргументы, нет массы
            питомца (``patient_weight_required``) или калорийности корма
            (``missing_calories``).
        LookupError: питомец, профиль или корм не найдены/чужие.
    """
    if name not in NUTRITION_TOOL_NAMES:
        raise ValueError(f"unknown_tool:{name}")

    parsed = _parse_arguments(arguments)

    if name == CALCULATE_ENERGY_TOOL_NAME:
        return await _calculate_energy(
            session,
            user_id,
            _validate(_CalculateEnergyArgs, parsed),
        )
    if name == CHECK_FOOD_SAFETY_TOOL_NAME:
        return _check_food_safety(_validate(_CheckSafetyArgs, parsed))
    if name == CREATE_FEEDING_PLAN_TOOL_NAME:
        return await _create_feeding_plan(
            session,
            user_id,
            _validate(_CreatePlanArgs, parsed),
        )
    if name == ANALYZE_FOOD_LABEL_TOOL_NAME:
        return _analyze_food_label(_validate(_AnalyzeLabelArgs, parsed))

    raise ValueError(f"unknown_tool:{name}")


__all__: Sequence[str] = (
    "ANALYZE_FOOD_LABEL_TOOL",
    "ANALYZE_FOOD_LABEL_TOOL_NAME",
    "CALCULATE_ENERGY_TOOL",
    "CALCULATE_ENERGY_TOOL_NAME",
    "CHECK_FOOD_SAFETY_TOOL",
    "CHECK_FOOD_SAFETY_TOOL_NAME",
    "CONDITION_CODES",
    "CREATE_FEEDING_PLAN_TOOL",
    "CREATE_FEEDING_PLAN_TOOL_NAME",
    "MAX_LABEL_TEXT",
    "NUTRITION_TOOLS",
    "NUTRITION_TOOL_NAMES",
    "execute_nutrition_tool",
)
