"""Оркестрация планов кормления: профиль → план → БД (T-197).

Сервис соединяет репозиторий, детерминированный сборщик плана и доменные
правила. API вызывает только этот слой и превращает ошибки в HTTP-коды:

- ``PlanBuildError`` → ``422`` с кодом в ``detail``;
- ``LookupError`` → ``404`` (чужой/несуществующий питомец, профиль или корм);
- ``ValueError`` → ``422`` с человекочитаемым сообщением.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import cast

from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_patient
from app.nutrition.energy import Activity, NutritionProfileInput, Species
from app.nutrition.metrics import (
    record_plan,
    record_plan_creation,
    record_safety_flags,
)
from app.nutrition.models import FeedingPlan, FeedingPlanItem, Food
from app.nutrition.planner import PlanFood, build_plan, life_stage_conflict
from app.nutrition.repository import (
    activate_plan_record,
    create_plan_item,
    create_plan_record,
    ensure_plan_can_activate,
    get_food,
    get_profile,
    next_plan_version,
)
from app.nutrition.repository import (
    get_plan as get_plan_record,
)
from app.nutrition.repository import (
    get_plan_items as get_plan_item_rows,
)
from app.nutrition.repository import (
    list_plans as list_plan_records,
)
from app.nutrition.requirements import life_stage
from app.nutrition.rules import current_rules_version

#: Через сколько дней активный план стоит пересмотреть (Design v2 §4.1).
PLAN_VALID_DAYS = 30

#: Коды состояний, которые поднимают энергию как беременность/лактация.
_PREGNANCY_CODE = "pregnancy"
_LACTATION_CODE = "lactation"


def _plan_food(food: Food) -> PlanFood:
    """Превратить ORM-корм в неизменяемый снимок для сборщика."""
    analysis: dict[str, float | None] = {}
    for key, value in (food.guaranteed_analysis or {}).items():
        if value is None:
            analysis[key] = None
        elif isinstance(value, int | float):
            analysis[key] = float(value)

    return PlanFood(
        id=food.id,
        brand=food.brand,
        product_name=food.product_name,
        species=food.species,
        life_stage=food.life_stage,
        is_complete=food.is_complete,
        kcal_me_per_kg=(
            float(food.kcal_me_per_kg) if food.kcal_me_per_kg is not None else None
        ),
        guaranteed_analysis=analysis,
        ingredients=food.ingredients,
    )


async def build_and_save_plan(
    session: AsyncSession,
    *,
    user_id: int,
    patient_id: int,
    food_id: int,
    meals_per_day: int = 2,
    schedule: Sequence[str] | None = None,
) -> FeedingPlan:
    """Собрать план по профилю и корму, сохранить черновик и позицию.

    Raises:
        LookupError: питомец, профиль или корм не найдены.
        ValueError: у питомца нет массы (``patient_weight_required``).
        PlanBuildError: корм несовместим по виду или у него нет калорийности.
    """
    started_at = time.perf_counter()
    patient = await get_patient(session, user_id=user_id, patient_id=patient_id)
    if patient is None:
        raise LookupError("питомец не найден")

    profile = await get_profile(session, user_id, patient_id)
    if profile is None:
        raise LookupError("профиль питания не найден")

    food = await get_food(session, user_id, food_id)
    if food is None:
        raise LookupError("корм не найден")

    if patient.weight is None or patient.weight <= 0:
        raise ValueError("patient_weight_required")

    conditions = tuple(str(code) for code in (profile.medical_conditions or []))
    profile_input = NutritionProfileInput(
        species=cast(Species, patient.species),
        weight_kg=float(patient.weight),
        birth_date=patient.birth_date,
        neutered=profile.neutered,
        activity_level=cast(Activity, profile.activity_level),
        bcs=profile.bcs,
        target_weight_kg=(
            float(profile.target_weight_kg)
            if profile.target_weight_kg is not None
            else None
        ),
        conditions=conditions,
        pregnant=_PREGNANCY_CODE in conditions,
        lactating=_LACTATION_CODE in conditions,
    )

    mismatch = life_stage_conflict(
        food_life_stage=food.life_stage,
        patient_life_stage=life_stage(profile_input),
    )

    draft = build_plan(
        profile=profile_input,
        patient_species=patient.species,
        food=_plan_food(food),
        meals_per_day=meals_per_day,
        schedule=schedule,
        life_stage_mismatch=mismatch,
    )

    version = await next_plan_version(
        session,
        user_id=user_id,
        patient_id=patient_id,
    )
    # Версию правил фиксируем до создания записи: план не должен появиться в БД
    # без известной версии клинических правил (T-214).
    rules_version = current_rules_version()
    plan = await create_plan_record(
        session,
        user_id=user_id,
        patient_id=patient_id,
        version=version,
        status="draft",
        energy=draft.energy,
        bcs=profile.bcs,
        target_weight_kg=(
            float(profile.target_weight_kg)
            if profile.target_weight_kg is not None
            else None
        ),
        vet_review_required=draft.vet_review_required,
        safety_flags=draft.safety_flags,
        explanation=draft.explanation,
        sources=draft.sources,
        valid_until=datetime.now(UTC) + timedelta(days=PLAN_VALID_DAYS),
    )
    plan.rules_version = rules_version
    await session.commit()
    await session.refresh(plan)

    for item in draft.items:
        await create_plan_item(
            session,
            plan_id=plan.id,
            food_id=food.id,
            role=item.role,
            grams_per_day=item.grams_per_day,
            kcal_per_day=item.kcal_per_day,
            meals_per_day=item.meals_per_day,
            schedule=item.schedule,
            notes=item.notes,
        )

    record_plan("draft")
    record_plan_creation(time.perf_counter() - started_at)
    record_safety_flags(draft.safety_flags)

    return plan


async def activate_plan(
    session: AsyncSession,
    *,
    user_id: int,
    patient_id: int,
    plan_id: int,
) -> FeedingPlan | None:
    """Активировать план питомца, архивировав предыдущий активный.

    Для ``vet_review_required``-плана сначала проверяется клинический gate:
    без свежего ``approved``-ревью активация запрещена.

    Returns:
        Активный план или ``None``, если план чужой/не найден/другого питомца.

    Raises:
        ReviewRequiredError: план требует ветревью, но approve нет.
    """
    plan = await get_plan_record(session, user_id=user_id, plan_id=plan_id)
    if plan is None or plan.patient_id != patient_id:
        return None
    await ensure_plan_can_activate(session, user_id=user_id, plan=plan)
    return await activate_plan_record(session, user_id=user_id, plan_id=plan_id)


async def list_plans(
    session: AsyncSession,
    *,
    user_id: int,
    patient_id: int,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[FeedingPlan], int]:
    """Страница планов питомца пользователя.

    Raises:
        LookupError: карточка не найдена или принадлежит другому пользователю.
    """
    patient = await get_patient(session, user_id=user_id, patient_id=patient_id)
    if patient is None:
        raise LookupError("питомец не найден")
    return await list_plan_records(
        session,
        user_id=user_id,
        patient_id=patient_id,
        limit=limit,
        offset=offset,
    )


async def get_plan(
    session: AsyncSession,
    *,
    user_id: int,
    plan_id: int,
) -> FeedingPlan | None:
    """План пользователя или ``None`` (чужой выглядит как несуществующий)."""
    return await get_plan_record(session, user_id=user_id, plan_id=plan_id)


async def get_plan_items(
    session: AsyncSession,
    plan_id: int,
) -> list[FeedingPlanItem]:
    """Позиции плана в стабильном порядке."""
    return await get_plan_item_rows(session, plan_id)
