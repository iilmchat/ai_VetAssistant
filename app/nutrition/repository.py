"""Репозиторий домена питания: CRUD и изоляция по ``user_id`` (T-196).

Все запросы идут через ORM и явно ограничены владельцем. Курируемые корма
(``foods.user_id IS NULL``) видны всем, но доступны только для чтения.
Чужие профили, питомцы и пользовательские корма возвращаются как ``None``:
API превращает это в ``404``, не раскрывая существование объекта.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.database import Patient, get_patient, get_user_by_id
from app.nutrition.energy import (
    EnergyTarget,
    NutritionProfileInput,
    compute_energy,
)
from app.nutrition.models import (
    FOOD_SOURCES,
    FeedingLog,
    FeedingPlan,
    FeedingPlanItem,
    Food,
    FoodAnalysis,
    Ingredient,
    NutritionProfile,
    NutritionReview,
    Recipe,
    RecipeItem,
    WeightLog,
)
from app.nutrition.review import (
    ReviewDecisionError,
    ReviewRequiredError,
    can_activate_plan,
    can_activate_recipe,
)
from app.nutrition.rules import current_rules_version
from app.nutrition.schemas import (
    EnergyPreviewRequest,
    FeedingLogCreate,
    FoodAnalysisConfirm,
    WeightLogCreate,
)

#: Поля профиля, которые разрешено записывать через API.
_PROFILE_FIELDS: frozenset[str] = frozenset(
    {
        "neutered",
        "activity_level",
        "bcs",
        "mcs",
        "target_weight_kg",
        "current_food_id",
        "diet_type",
        "food_allergies",
        "medical_conditions",
        "notes",
    }
)

#: Поля корма, которые разрешено записывать через API.
_FOOD_FIELDS: frozenset[str] = frozenset(
    {
        "brand",
        "product_name",
        "species",
        "life_stage",
        "form",
        "is_complete",
        "guaranteed_analysis",
        "kcal_me_per_kg",
        "ingredients",
        "aafco_statement",
        "source",
        "confidence",
    }
)

_FOOD_IN_USE_MESSAGE = "корм используется в плане кормления"


class FoodInUseError(Exception):
    """Пользовательский корм нельзя удалить: на него ссылается план."""


def _select_fields(
    fields: Mapping[str, Any],
    allowed: frozenset[str],
) -> dict[str, Any]:
    """Оставить только разрешённые поля, отклонив неизвестные.

    Схемы API уже запрещают лишние поля, но репозиторий остаётся безопасным
    и при прямом вызове из кода/тестов.

    Raises:
        ValueError: передан ключ вне разрешённого набора.
    """
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"неизвестные поля: {sorted(unknown)}")
    return {key: value for key, value in fields.items() if key in allowed}


async def _ensure_current_food(
    session: AsyncSession,
    user_id: int,
    food_id: int | None,
) -> None:
    """Проверить, что текущий корм существует и доступен пользователю.

    Raises:
        ValueError: корм чужой или не существует (API вернёт 422).
    """
    if food_id is None:
        return
    if await get_food(session, user_id, food_id) is None:
        raise ValueError("корм не найден")


async def get_profile(
    session: AsyncSession,
    user_id: int,
    patient_id: int,
) -> NutritionProfile | None:
    """Профиль питания питомца пользователя или ``None``.

    Сначала проверяется карточка: чужой ``patient_id`` неотличим от
    несуществующего.
    """
    patient = await get_patient(session, user_id=user_id, patient_id=patient_id)
    if patient is None:
        return None

    result = await session.execute(
        select(NutritionProfile).where(
            NutritionProfile.user_id == user_id,
            NutritionProfile.patient_id == patient_id,
        )
    )
    return result.scalar_one_or_none()


async def upsert_profile(
    session: AsyncSession,
    user_id: int,
    patient_id: int,
    data: Mapping[str, Any],
) -> NutritionProfile:
    """Создать или заменить профиль питания питомца.

    ``data`` — полный набор полей PUT-запроса. ``updated_at`` при обновлении
    выставляется явно, не полагаясь только на ``onupdate``.

    Raises:
        LookupError: карточка не найдена или принадлежит другому пользователю.
        ValueError: неизвестные поля или недоступный ``current_food_id``.
    """
    patient = await get_patient(session, user_id=user_id, patient_id=patient_id)
    if patient is None:
        raise LookupError("питомец не найден")

    fields = _select_fields(data, _PROFILE_FIELDS)
    await _ensure_current_food(
        session,
        user_id,
        cast(int | None, fields.get("current_food_id")),
    )

    result = await session.execute(
        select(NutritionProfile).where(
            NutritionProfile.user_id == user_id,
            NutritionProfile.patient_id == patient_id,
        )
    )
    profile = result.scalar_one_or_none()

    if profile is None:
        profile = NutritionProfile(
            user_id=user_id,
            patient_id=patient_id,
            **fields,
        )
        session.add(profile)
    else:
        for key, value in fields.items():
            setattr(profile, key, value)
        profile.updated_at = datetime.now(UTC)

    await session.commit()
    await session.refresh(profile)
    return profile


async def patch_profile(
    session: AsyncSession,
    user_id: int,
    patient_id: int,
    changes: Mapping[str, Any],
) -> NutritionProfile | None:
    """Частично обновить профиль питания (PATCH-семантика).

    Returns:
        Профиль или ``None``, если он/карточка не найдены.

    Raises:
        ValueError: неизвестные поля или недоступный ``current_food_id``.
    """
    profile = await get_profile(session, user_id, patient_id)
    if profile is None:
        return None

    fields = _select_fields(changes, _PROFILE_FIELDS)
    await _ensure_current_food(
        session,
        user_id,
        cast(int | None, fields.get("current_food_id")),
    )

    for key, value in fields.items():
        setattr(profile, key, value)
    profile.updated_at = datetime.now(UTC)

    await session.commit()
    await session.refresh(profile)
    return profile


def _food_scope(user_id: int) -> ColumnElement[bool]:
    """Свои корма плюс курируемые (``user_id IS NULL``)."""
    return or_(Food.user_id == user_id, Food.user_id.is_(None))


async def list_foods(
    session: AsyncSession,
    user_id: int,
    *,
    query: str | None = None,
    species: str | None = None,
    life_stage: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Food], int]:
    """Вернуть страницу доступных кормов и общее число.

    Поиск регистронезависимый по ``brand`` и ``product_name``. Сортировка —
    по бренду и названию, чтобы ответ был стабильным.
    """
    filters: list[ColumnElement[bool]] = [_food_scope(user_id)]

    if query is not None:
        term = query.strip()
        if term:
            filters.append(
                or_(
                    Food.brand.icontains(term, autoescape=True),
                    Food.product_name.icontains(term, autoescape=True),
                )
            )

    if species is not None:
        # Корм «both» подходит и собаке, и кошке.
        if species == "both":
            filters.append(Food.species == "both")
        else:
            filters.append(Food.species.in_((species, "both")))

    if life_stage is not None:
        # Стадия «all» подходит любому возрасту.
        if life_stage == "all":
            filters.append(Food.life_stage == "all")
        else:
            filters.append(Food.life_stage.in_((life_stage, "all")))

    total_result = await session.execute(select(func.count()).select_from(Food).where(*filters))
    total = int(total_result.scalar_one())

    result = await session.execute(
        select(Food)
        .where(*filters)
        .order_by(Food.brand, Food.product_name, Food.id)
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), total


async def get_food(
    session: AsyncSession,
    user_id: int,
    food_id: int,
) -> Food | None:
    """Свой или курируемый корм или ``None`` (чужой неотличим от missing)."""
    result = await session.execute(select(Food).where(Food.id == food_id, _food_scope(user_id)))
    return result.scalar_one_or_none()


async def _get_owned_food(
    session: AsyncSession,
    user_id: int,
    food_id: int,
) -> Food | None:
    """Только собственный корм пользователя (курируемые не возвращаются)."""
    result = await session.execute(select(Food).where(Food.id == food_id, Food.user_id == user_id))
    return result.scalar_one_or_none()


async def create_food(
    session: AsyncSession,
    user_id: int,
    data: Mapping[str, Any],
) -> Food:
    """Добавить пользовательский корм.

    Raises:
        ValueError: неизвестные поля или недопустимый ``source``.
    """
    fields = _select_fields(data, _FOOD_FIELDS)
    source = str(fields.get("source", "manual"))
    if source not in FOOD_SOURCES:
        raise ValueError("источник корма должен быть manual, label_photo или curated")
    fields["source"] = source

    food = Food(user_id=user_id, **fields)
    session.add(food)
    await session.commit()
    await session.refresh(food)
    return food


async def update_food(
    session: AsyncSession,
    user_id: int,
    food_id: int,
    changes: Mapping[str, Any],
) -> Food | None:
    """Изменить собственный корм.

    Курируемые и чужие корма возвращают ``None``; API отдельно различает
    ``403`` (курируемый) и ``404`` (чужой/несуществующий).
    """
    food = await _get_owned_food(session, user_id, food_id)
    if food is None:
        return None

    fields = _select_fields(changes, _FOOD_FIELDS)
    if "source" in fields:
        source = str(fields["source"])
        if source not in FOOD_SOURCES:
            raise ValueError("источник корма должен быть manual, label_photo или curated")
        fields["source"] = source

    for key, value in fields.items():
        setattr(food, key, value)

    await session.commit()
    await session.refresh(food)
    return food


async def delete_food(
    session: AsyncSession,
    user_id: int,
    food_id: int,
) -> bool:
    """Удалить собственный корм.

    Returns:
        ``True``, если корм удалён; ``False``, если не найден или чужой.

    Raises:
        FoodInUseError: корм используется в плане кормления (FK RESTRICT).
    """
    food = await _get_owned_food(session, user_id, food_id)
    if food is None:
        return False

    # Проверяем заранее: SQLite без PRAGMA foreign_keys не применит RESTRICT,
    # а 409 должен быть одинаковым в тестах и PostgreSQL.
    in_use = await session.execute(
        select(FeedingPlanItem.id).where(FeedingPlanItem.food_id == food_id).limit(1)
    )
    if in_use.scalar_one_or_none() is not None:
        raise FoodInUseError(_FOOD_IN_USE_MESSAGE)

    try:
        await session.delete(food)
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise FoodInUseError(_FOOD_IN_USE_MESSAGE) from exc
    return True


def preview_energy(payload: EnergyPreviewRequest) -> EnergyTarget:
    """Посчитать энергию и воду без сохранения профиля.

    Raises:
        ValueError: некорректные масса/BCS/целевая масса/помёт.
    """
    profile = NutritionProfileInput(
        species=payload.species,
        weight_kg=payload.weight_kg,
        birth_date=payload.birth_date,
        neutered=payload.neutered,
        activity_level=payload.activity_level,
        bcs=payload.bcs,
        target_weight_kg=payload.target_weight_kg,
        conditions=tuple(payload.conditions),
        pregnant=payload.pregnant,
        lactating=payload.lactating,
        litter_size=payload.litter_size,
    )
    return compute_energy(profile)


# --- Планы кормления (T-197) ------------------------------------------------


def _to_decimal(value: float) -> Decimal:
    """Перевести число в ``Decimal`` через строку, без двоичных артефактов."""
    return Decimal(str(value))


async def next_plan_version(
    session: AsyncSession,
    *,
    user_id: int,
    patient_id: int,
) -> int:
    """Следующая версия плана питомца (``max(version) + 1``)."""
    result = await session.execute(
        select(func.max(FeedingPlan.version)).where(
            FeedingPlan.user_id == user_id,
            FeedingPlan.patient_id == patient_id,
        )
    )
    current = result.scalar_one_or_none()
    return int(current or 0) + 1


async def get_plan(
    session: AsyncSession,
    *,
    user_id: int,
    plan_id: int,
) -> FeedingPlan | None:
    """План пользователя или ``None`` (чужой неотличим от несуществующего)."""
    result = await session.execute(
        select(FeedingPlan).where(
            FeedingPlan.id == plan_id,
            FeedingPlan.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def list_plans(
    session: AsyncSession,
    *,
    user_id: int,
    patient_id: int,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[FeedingPlan], int]:
    """Страница планов питомца и общее число, новые версии первыми."""
    filters = (
        FeedingPlan.user_id == user_id,
        FeedingPlan.patient_id == patient_id,
    )
    total_result = await session.execute(
        select(func.count()).select_from(FeedingPlan).where(*filters)
    )
    total = int(total_result.scalar_one())

    result = await session.execute(
        select(FeedingPlan)
        .where(*filters)
        .order_by(FeedingPlan.version.desc(), FeedingPlan.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), total


async def create_plan_record(
    session: AsyncSession,
    *,
    user_id: int,
    patient_id: int,
    version: int,
    status: str,
    energy: EnergyTarget,
    bcs: int | None,
    target_weight_kg: float | None,
    vet_review_required: bool,
    safety_flags: Sequence[str],
    explanation: str,
    sources: Sequence[str],
    valid_until: datetime | None = None,
) -> FeedingPlan:
    """Сохранить заголовок плана и вернуть его с заполненным ``id``."""
    plan = FeedingPlan(
        user_id=user_id,
        patient_id=patient_id,
        version=version,
        status=status,
        rer_kcal=_to_decimal(energy.rer_kcal),
        mer_kcal=_to_decimal(energy.mer_kcal),
        mer_factor=_to_decimal(energy.mer_factor),
        kcal_target_min=_to_decimal(energy.kcal_min),
        kcal_target_max=_to_decimal(energy.kcal_max),
        water_ml_min=_to_decimal(energy.water_ml_min),
        water_ml_max=_to_decimal(energy.water_ml_max),
        bcs=bcs,
        target_weight_kg=(
            _to_decimal(target_weight_kg) if target_weight_kg is not None else None
        ),
        vet_review_required=vet_review_required,
        safety_flags=list(safety_flags),
        explanation=explanation,
        sources=list(sources),
        valid_until=valid_until,
    )
    session.add(plan)
    await session.commit()
    await session.refresh(plan)
    return plan


async def create_plan_item(
    session: AsyncSession,
    *,
    plan_id: int,
    food_id: int,
    role: str,
    grams_per_day: float,
    kcal_per_day: float,
    meals_per_day: int,
    schedule: Sequence[str],
    notes: str | None = None,
) -> FeedingPlanItem:
    """Сохранить позицию плана (корм, граммы, калории, график)."""
    item = FeedingPlanItem(
        plan_id=plan_id,
        food_id=food_id,
        role=role,
        grams_per_day=_to_decimal(grams_per_day),
        kcal_per_day=_to_decimal(kcal_per_day),
        meals_per_day=meals_per_day,
        schedule=list(schedule),
        notes=notes,
    )
    session.add(item)
    await session.commit()
    await session.refresh(item)
    return item


async def get_plan_items(
    session: AsyncSession,
    plan_id: int,
) -> list[FeedingPlanItem]:
    """Позиции плана в стабильном порядке."""
    result = await session.execute(
        select(FeedingPlanItem)
        .where(FeedingPlanItem.plan_id == plan_id)
        .order_by(FeedingPlanItem.id)
    )
    return list(result.scalars().all())


async def activate_plan_record(
    session: AsyncSession,
    *,
    user_id: int,
    plan_id: int,
) -> FeedingPlan | None:
    """Сделать план активным, архивировав предыдущий активный план питомца."""
    plan = await get_plan(session, user_id=user_id, plan_id=plan_id)
    if plan is None:
        return None

    await session.execute(
        update(FeedingPlan)
        .where(
            FeedingPlan.user_id == user_id,
            FeedingPlan.patient_id == plan.patient_id,
            FeedingPlan.status == "active",
            FeedingPlan.id != plan.id,
        )
        .values(status="archived")
    )
    plan.status = "active"
    await session.commit()
    await session.refresh(plan)
    return plan


# --- Домашние рационы (T-218) -----------------------------------------------

#: Поля рецепта, которые разрешено менять через сервис/API.
_RECIPE_UPDATE_FIELDS: frozenset[str] = frozenset(
    {
        "name",
        "total_kcal",
        "total_grams",
        "nutrients",
        "adequacy",
        "kcal_per_day",
        "grams_per_day",
        "meals_per_day",
        "cooking_loss",
        "rules_version",
        "status",
    }
)

_RECIPE_ITEM_FIELDS: frozenset[str] = frozenset(
    {"ingredient_id", "grams", "state", "note"}
)


async def list_ingredients_by_ids(
    session: AsyncSession,
    ingredient_ids: Sequence[int],
) -> list[Ingredient]:
    """Ингредиенты по идентификаторам; отсутствующие просто не попадают в ответ."""
    unique_ids = list(dict.fromkeys(ingredient_ids))
    if not unique_ids:
        return []
    result = await session.execute(
        select(Ingredient).where(Ingredient.id.in_(unique_ids)).order_by(Ingredient.id)
    )
    return list(result.scalars().all())


async def get_recipe(
    session: AsyncSession,
    *,
    user_id: int,
    recipe_id: int,
) -> Recipe | None:
    """Рецепт пользователя или ``None`` (чужой неотличим от несуществующего)."""
    result = await session.execute(
        select(Recipe).where(Recipe.id == recipe_id, Recipe.user_id == user_id)
    )
    return result.scalar_one_or_none()


async def list_recipes(
    session: AsyncSession,
    *,
    user_id: int,
    patient_id: int,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Recipe], int]:
    """Страница рецептов питомца и общее число, новые записи первыми."""
    filters = (Recipe.user_id == user_id, Recipe.patient_id == patient_id)
    total_result = await session.execute(
        select(func.count()).select_from(Recipe).where(*filters)
    )
    total = int(total_result.scalar_one())

    result = await session.execute(
        select(Recipe)
        .where(*filters)
        .order_by(Recipe.created_at.desc(), Recipe.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), total


async def create_recipe_record(
    session: AsyncSession,
    *,
    user_id: int,
    patient_id: int,
    name: str,
    status: str,
    total_kcal: float,
    total_grams: float,
    nutrients: Mapping[str, Any],
    adequacy: Mapping[str, Any],
    kcal_per_day: float | None,
    grams_per_day: float | None,
    meals_per_day: int,
    cooking_loss: float,
    rules_version: str | None,
) -> Recipe:
    """Сохранить заголовок рецепта и вернуть его с заполненным ``id``."""
    recipe = Recipe(
        user_id=user_id,
        patient_id=patient_id,
        name=name,
        status=status,
        is_active=False,
        total_kcal=_to_decimal(total_kcal),
        total_grams=_to_decimal(total_grams),
        nutrients=dict(nutrients),
        adequacy=dict(adequacy),
        kcal_per_day=(
            _to_decimal(kcal_per_day) if kcal_per_day is not None else None
        ),
        grams_per_day=(
            _to_decimal(grams_per_day) if grams_per_day is not None else None
        ),
        meals_per_day=meals_per_day,
        cooking_loss=_to_decimal(cooking_loss),
        rules_version=rules_version,
    )
    session.add(recipe)
    await session.commit()
    await session.refresh(recipe)
    return recipe


async def create_recipe_item(
    session: AsyncSession,
    *,
    recipe_id: int,
    ingredient_id: int,
    grams: float,
    state: str,
    note: str | None = None,
) -> RecipeItem:
    """Добавить позицию рецепта."""
    item = RecipeItem(
        recipe_id=recipe_id,
        ingredient_id=ingredient_id,
        grams=_to_decimal(grams),
        state=state,
        note=note,
    )
    session.add(item)
    await session.commit()
    await session.refresh(item)
    return item


async def replace_recipe_items(
    session: AsyncSession,
    *,
    recipe_id: int,
    items: Sequence[Mapping[str, Any]],
) -> list[RecipeItem]:
    """Заменить весь состав рецепта (PATCH с ``items``).

    Полная замена, а не merge: иначе уникальность ``(recipe_id,
    ingredient_id)`` и согласованность сумм зависели бы от порядка запросов.

    Raises:
        ValueError: в позиции неизвестное поле.
    """
    await session.execute(delete(RecipeItem).where(RecipeItem.recipe_id == recipe_id))
    created: list[RecipeItem] = []
    for raw in items:
        unknown = set(raw) - _RECIPE_ITEM_FIELDS
        if unknown:
            raise ValueError(f"неизвестные поля позиции: {sorted(unknown)}")
        item = RecipeItem(
            recipe_id=recipe_id,
            ingredient_id=int(raw["ingredient_id"]),
            grams=_to_decimal(float(raw["grams"])),
            state=str(raw["state"]),
            note=raw.get("note"),
        )
        session.add(item)
        created.append(item)
    await session.commit()
    for item in created:
        await session.refresh(item)
    return created


async def update_recipe_record(
    session: AsyncSession,
    *,
    recipe: Recipe,
    changes: Mapping[str, Any],
) -> Recipe:
    """Применить уже пересчитанные изменения к рецепту.

    Raises:
        ValueError: передан ключ вне разрешённого набора.
    """
    unknown = set(changes) - _RECIPE_UPDATE_FIELDS
    if unknown:
        raise ValueError(f"неизвестные поля рецепта: {sorted(unknown)}")

    for key, value in changes.items():
        if key in {"total_kcal", "total_grams", "kcal_per_day", "grams_per_day"}:
            value = _to_decimal(float(value)) if value is not None else None
        elif key == "cooking_loss":
            value = _to_decimal(float(value))
        setattr(recipe, key, value)
    recipe.updated_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(recipe)
    return recipe


async def get_recipe_items(
    session: AsyncSession,
    recipe_id: int,
) -> list[RecipeItem]:
    """Позиции рецепта в стабильном порядке."""
    result = await session.execute(
        select(RecipeItem)
        .where(RecipeItem.recipe_id == recipe_id)
        .order_by(RecipeItem.id)
    )
    return list(result.scalars().all())


# --- Клиническое ревью планов (T-213) ---------------------------------------

#: Статусы, которые ревьюер может выставить одним решением.
REVIEW_DECISIONS: frozenset[str] = frozenset(
    {"approved", "changes_requested", "rejected"}
)

#: Статусы, для которых комментарий обязателен.
REVIEW_COMMENT_REQUIRED: frozenset[str] = frozenset(
    {"changes_requested", "rejected"}
)


async def get_pending_review_for_plan(
    session: AsyncSession,
    plan_id: int,
) -> NutritionReview | None:
    """Текущий ``pending``-запрос ревью плана или ``None``."""
    result = await session.execute(
        select(NutritionReview)
        .where(
            NutritionReview.plan_id == plan_id,
            NutritionReview.status == "pending",
        )
        .order_by(NutritionReview.id.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def create_review_request(
    session: AsyncSession,
    *,
    user_id: int,
    plan_id: int,
) -> NutritionReview:
    """Отправить план на клиническое ревью (идемпотентно).

    Если у плана уже есть ``pending``-запрос, возвращается он: повторная
    отправка не плодит записи. После ``changes_requested``/``rejected``
    создаётся новый запрос — это новая запись иммутабельного аудита.

    Raises:
        LookupError: план не найден или принадлежит другому пользователю.
        ValueError: план не требует ветревью (``review_not_required``).
    """
    plan = await get_plan(session, user_id=user_id, plan_id=plan_id)
    if plan is None:
        raise LookupError("план кормления не найден")
    if not plan.vet_review_required:
        raise ValueError("review_not_required")

    existing = await get_pending_review_for_plan(session, plan.id)
    if existing is not None:
        return existing

    review = NutritionReview(
        user_id=user_id,
        patient_id=plan.patient_id,
        plan_id=plan.id,
        status="pending",
        rules_version="v1",
    )
    session.add(review)
    await session.commit()
    await session.refresh(review)
    return review


async def get_review(
    session: AsyncSession,
    user_id: int,
    review_id: int,
) -> NutritionReview | None:
    """Ревью, принадлежащее плану пользователя (чужое неотличимо от missing)."""
    result = await session.execute(
        select(NutritionReview).where(
            NutritionReview.id == review_id,
            NutritionReview.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def get_plan_reviews(
    session: AsyncSession,
    user_id: int,
    plan_id: int,
) -> list[NutritionReview]:
    """История ревью плана пользователя, новые записи первыми."""
    result = await session.execute(
        select(NutritionReview)
        .where(
            NutritionReview.user_id == user_id,
            NutritionReview.plan_id == plan_id,
        )
        .order_by(NutritionReview.created_at.desc(), NutritionReview.id.desc())
    )
    return list(result.scalars().all())


async def get_pending_review_for_recipe(
    session: AsyncSession,
    recipe_id: int,
) -> NutritionReview | None:
    """Текущий ``pending``-запрос ревью рецепта или ``None``."""
    result = await session.execute(
        select(NutritionReview)
        .where(
            NutritionReview.recipe_id == recipe_id,
            NutritionReview.status == "pending",
        )
        .order_by(NutritionReview.id.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def create_recipe_review_request(
    session: AsyncSession,
    *,
    user_id: int,
    recipe_id: int,
) -> NutritionReview:
    """Отправить домашний рацион на клиническое ревью (идемпотентно).

    Повторная отправка возвращает существующий ``pending``. После
    ``changes_requested``/``rejected`` создаётся новая запись аудита.

    Raises:
        LookupError: рецепт не найден или принадлежит другому пользователю.
    """
    recipe = await get_recipe(session, user_id=user_id, recipe_id=recipe_id)
    if recipe is None:
        raise LookupError("рецепт не найден")

    existing = await get_pending_review_for_recipe(session, recipe.id)
    if existing is not None:
        return existing

    review = NutritionReview(
        user_id=user_id,
        patient_id=recipe.patient_id,
        plan_id=None,
        recipe_id=recipe.id,
        status="pending",
        rules_version=current_rules_version(),
    )
    session.add(review)
    await session.commit()
    await session.refresh(review)
    return review


async def get_recipe_reviews(
    session: AsyncSession,
    user_id: int,
    recipe_id: int,
) -> list[NutritionReview]:
    """История ревью рецепта пользователя, новые записи первыми."""
    result = await session.execute(
        select(NutritionReview)
        .where(
            NutritionReview.user_id == user_id,
            NutritionReview.recipe_id == recipe_id,
        )
        .order_by(NutritionReview.created_at.desc(), NutritionReview.id.desc())
    )
    return list(result.scalars().all())


# --- Контекст ревью для ревьюера (U-06) ------------------------------------
#
# Функции ниже намеренно не ограничены владельцем: доступ к ним проверяет
# API по роли ``is_nutrition_reviewer``. Использовать только из эндпоинта
# контекста ревью.


async def get_review_by_id(
    session: AsyncSession,
    review_id: int,
) -> NutritionReview | None:
    """Найти ревью по id без owner-скоупа (только для ревьюера)."""
    result = await session.execute(
        select(NutritionReview).where(NutritionReview.id == review_id)
    )
    return result.scalar_one_or_none()


async def get_patient_by_id(
    session: AsyncSession,
    patient_id: int,
) -> Patient | None:
    """Найти карточку питомца по id без owner-скоупа (только для ревьюера)."""
    result = await session.execute(select(Patient).where(Patient.id == patient_id))
    return result.scalar_one_or_none()


async def get_profile_by_patient_id(
    session: AsyncSession,
    patient_id: int,
) -> NutritionProfile | None:
    """Профиль питания питомца без owner-скоупа (только для ревьюера)."""
    result = await session.execute(
        select(NutritionProfile).where(NutritionProfile.patient_id == patient_id)
    )
    return result.scalar_one_or_none()


async def get_plan_by_id(
    session: AsyncSession,
    plan_id: int,
) -> FeedingPlan | None:
    """Найти план по id без owner-скоупа (только для ревьюера)."""
    result = await session.execute(
        select(FeedingPlan).where(FeedingPlan.id == plan_id)
    )
    return result.scalar_one_or_none()


async def get_recipe_by_id(
    session: AsyncSession,
    recipe_id: int,
) -> Recipe | None:
    """Найти рецепт по id без owner-скоупа (только для ревьюера)."""
    result = await session.execute(select(Recipe).where(Recipe.id == recipe_id))
    return result.scalar_one_or_none()


async def get_plan_items_with_foods(
    session: AsyncSession,
    plan_id: int,
) -> list[tuple[FeedingPlanItem, Food]]:
    """Позиции плана с кормами одним JOIN-запросом (без N+1)."""
    result = await session.execute(
        select(FeedingPlanItem, Food)
        .join(Food, Food.id == FeedingPlanItem.food_id)
        .where(FeedingPlanItem.plan_id == plan_id)
        .order_by(FeedingPlanItem.id)
    )
    rows = result.all()
    return [(row[0], row[1]) for row in rows]


async def get_recipe_items_with_ingredients(
    session: AsyncSession,
    recipe_id: int,
) -> list[tuple[RecipeItem, Ingredient]]:
    """Позиции рецепта с ингредиентами одним JOIN-запросом (без N+1)."""
    result = await session.execute(
        select(RecipeItem, Ingredient)
        .join(Ingredient, Ingredient.id == RecipeItem.ingredient_id)
        .where(RecipeItem.recipe_id == recipe_id)
        .order_by(RecipeItem.id)
    )
    rows = result.all()
    return [(row[0], row[1]) for row in rows]


async def list_reviews_for_plan(
    session: AsyncSession,
    plan_id: int,
) -> list[NutritionReview]:
    """Вся история ревью плана без owner-скоупа, новые записи первыми."""
    result = await session.execute(
        select(NutritionReview)
        .where(NutritionReview.plan_id == plan_id)
        .order_by(NutritionReview.created_at.desc(), NutritionReview.id.desc())
    )
    return list(result.scalars().all())


async def list_reviews_for_recipe(
    session: AsyncSession,
    recipe_id: int,
) -> list[NutritionReview]:
    """Вся история ревью рецепта без owner-скоупа, новые записи первыми."""
    result = await session.execute(
        select(NutritionReview)
        .where(NutritionReview.recipe_id == recipe_id)
        .order_by(NutritionReview.created_at.desc(), NutritionReview.id.desc())
    )
    return list(result.scalars().all())


async def list_pending_reviews(
    session: AsyncSession,
    *,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[NutritionReview], int]:
    """Очередь всех ``pending``-ревью для ревьюера и общее число.

    Сортировка — по времени поступления (FIFO), чтобы SLA 48 ч считался
    от самой старой заявки.
    """
    filters = (NutritionReview.status == "pending",)
    total_result = await session.execute(
        select(func.count()).select_from(NutritionReview).where(*filters)
    )
    total = int(total_result.scalar_one())

    result = await session.execute(
        select(NutritionReview)
        .where(*filters)
        .order_by(NutritionReview.created_at, NutritionReview.id)
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), total


async def user_is_reviewer(session: AsyncSession, user_id: int) -> bool:
    """Есть ли у пользователя роль ``nutrition_reviewer``."""
    user = await get_user_by_id(session, user_id)
    return bool(user is not None and user.is_nutrition_reviewer)


async def decide_review(
    session: AsyncSession,
    *,
    reviewer_id: int,
    review_id: int,
    decision: str,
    comment: str | None,
) -> NutritionReview:
    """Закрыть ``pending``-ревью решением ревьюера.

    Raises:
        PermissionError: пользователь не ревьюер (``reviewer_required``).
        LookupError: ревью не существует.
        ReviewDecisionError: ревью уже закрыто (``review_not_pending``).
        ValueError: неверное решение, пустой обязательный комментарий или
            попытка ревьюером решить собственный план.
    """
    reviewer = await get_user_by_id(session, reviewer_id)
    if reviewer is None or not reviewer.is_nutrition_reviewer:
        raise PermissionError("reviewer_required")

    result = await session.execute(
        select(NutritionReview).where(NutritionReview.id == review_id)
    )
    review = result.scalar_one_or_none()
    if review is None:
        raise LookupError("ревью не найдено")

    if review.status != "pending":
        raise ReviewDecisionError("review_not_pending")
    if decision not in REVIEW_DECISIONS:
        raise ValueError("invalid_decision")
    if review.user_id == reviewer_id:
        raise ValueError("self_review_forbidden")

    cleaned = comment.strip() if comment is not None else None
    cleaned = cleaned or None
    if decision in REVIEW_COMMENT_REQUIRED and cleaned is None:
        raise ValueError("comment_required")

    review.status = decision
    review.comment = cleaned
    review.reviewer_id = reviewer_id
    review.resolved_at = datetime.now(UTC)

    if review.recipe_id is not None:
        recipe = await session.get(Recipe, review.recipe_id)
        if recipe is not None:
            recipe.status = decision
            recipe.reviewer_id = reviewer_id
            recipe.reviewed_at = review.resolved_at
            recipe.review_comment = cleaned

    await session.commit()
    await session.refresh(review)
    return review


async def ensure_plan_can_activate(
    session: AsyncSession,
    *,
    user_id: int,
    plan: FeedingPlan,
) -> None:
    """Проверить gate активации плана.

    Raises:
        ReviewRequiredError: для ``vet_review_required``-плана нет свежего
            ``approved``-ревью.
    """
    reviews = await get_plan_reviews(session, user_id, plan.id)
    if not can_activate_plan(plan, reviews):
        raise ReviewRequiredError("review_required")


async def ensure_recipe_can_activate(
    session: AsyncSession,
    *,
    user_id: int,
    recipe: Recipe,
) -> None:
    """Проверить gate активации домашнего рациона.

    Raises:
        ReviewRequiredError: рецепт не ``approved``, adequacy запрещает
            активацию или нет свежего ``approved``-ревью.
    """
    if recipe.status != "approved":
        raise ReviewRequiredError("review_required")
    reviews = await get_recipe_reviews(session, user_id, recipe.id)
    if not can_activate_recipe(recipe, reviews):
        raise ReviewRequiredError("review_required")


# --- Анализ фото этикетки (T-202) -------------------------------------------


async def create_food_analysis(
    session: AsyncSession,
    user_id: int,
) -> FoodAnalysis:
    """Создать запись анализа в статусе ``pending``."""
    analysis = FoodAnalysis(user_id=user_id, status="pending")
    session.add(analysis)
    await session.commit()
    await session.refresh(analysis)
    return analysis


async def get_food_analysis(
    session: AsyncSession,
    user_id: int,
    analysis_id: int,
) -> FoodAnalysis | None:
    """Анализ пользователя или ``None`` (чужой неотличим от несуществующего)."""
    result = await session.execute(
        select(FoodAnalysis).where(
            FoodAnalysis.id == analysis_id,
            FoodAnalysis.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def delete_food_analysis(
    session: AsyncSession,
    user_id: int,
    analysis_id: int,
) -> bool:
    """Удалить анализ пользователя.

    Связанный ``Food`` не удаляется: ``food_analyses.food_id`` объявлен с
    ``ON DELETE SET NULL``. Файл изображения удаляет API после успешного
    коммита.

    Returns:
        ``True``, если анализ удалён; ``False``, если не найден или чужой.
    """
    analysis = await get_food_analysis(session, user_id, analysis_id)
    if analysis is None:
        return False
    await session.delete(analysis)
    await session.commit()
    return True


async def list_food_analyses(
    session: AsyncSession,
    user_id: int,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[FoodAnalysis], int]:
    """Страница анализов пользователя и общее число, новые записи первыми."""
    filters = (FoodAnalysis.user_id == user_id,)
    total_result = await session.execute(
        select(func.count()).select_from(FoodAnalysis).where(*filters)
    )
    total = int(total_result.scalar_one())

    result = await session.execute(
        select(FoodAnalysis)
        .where(*filters)
        .order_by(FoodAnalysis.created_at.desc(), FoodAnalysis.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), total


async def count_recent_analyses(
    session: AsyncSession,
    user_id: int,
    since: datetime,
) -> int:
    """Сколько анализов создано пользователем начиная с ``since`` (rate limit)."""
    result = await session.execute(
        select(func.count())
        .select_from(FoodAnalysis)
        .where(
            FoodAnalysis.user_id == user_id,
            FoodAnalysis.created_at >= since,
        )
    )
    return int(result.scalar_one())


async def confirm_food_analysis(
    session: AsyncSession,
    user_id: int,
    analysis: FoodAnalysis,
    values: FoodAnalysisConfirm,
) -> Food:
    """Подтвердить анализ и создать корм ``label_photo`` (идемпотентно).

    Если анализ уже привязан к корму, возвращается он: повторное подтверждение
    не создаёт дубликат и не перезаписывает данные.
    """
    if analysis.food_id is not None:
        existing = await _get_owned_food(session, user_id, analysis.food_id)
        if existing is not None:
            return existing

    food = Food(
        user_id=user_id,
        brand=values.brand,
        product_name=values.product_name,
        species=values.species,
        life_stage=values.life_stage,
        form=values.form,
        is_complete=values.is_complete,
        guaranteed_analysis=dict(values.guaranteed_analysis),
        kcal_me_per_kg=(
            _to_decimal(values.kcal_me_per_kg)
            if values.kcal_me_per_kg is not None
            else None
        ),
        ingredients=values.ingredients,
        aafco_statement=values.aafco_statement,
        source="label_photo",
        source_id=None,
        source_url=None,
        license="user",
        last_verified_at=datetime.now(UTC),
        confidence=(
            _to_decimal(values.confidence) if values.confidence is not None else None
        ),
    )
    session.add(food)
    await session.flush()

    analysis.food_id = food.id
    analysis.status = "done"
    await session.commit()
    await session.refresh(food)
    return food


# --- Ингредиенты (T-202, read-only) -----------------------------------------


async def search_ingredients(
    session: AsyncSession,
    query: str | None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Ingredient], int]:
    """Найти ингредиенты по ``name_ru``/``name_en`` и вернуть страницу.

    Поиск регистронезависимый; пустой запрос возвращает всю курируемую базу.
    """
    filters: list[ColumnElement[bool]] = []
    term = query.strip() if query is not None else ""
    if term:
        filters.append(
            or_(
                Ingredient.name_ru.icontains(term, autoescape=True),
                Ingredient.name_en.icontains(term, autoescape=True),
            )
        )

    total_result = await session.execute(
        select(func.count()).select_from(Ingredient).where(*filters)
    )
    total = int(total_result.scalar_one())

    result = await session.execute(
        select(Ingredient)
        .where(*filters)
        .order_by(Ingredient.name_ru, Ingredient.id)
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), total


async def list_ingredients(
    session: AsyncSession,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Ingredient], int]:
    """Вся курируемая база ингредиентов без фильтра по запросу."""
    return await search_ingredients(session, None, limit=limit, offset=offset)


# --- Дневник кормления и вес (T-211) ----------------------------------------


async def create_feeding_log(
    session: AsyncSession,
    user_id: int,
    data: FeedingLogCreate,
) -> FeedingLog:
    """Добавить запись дневника кормления с серверным расчётом калорий.

    Калории считаются по ``kcal_me_per_kg`` доступного корма (своего или
    курируемого): ``kcal = amount_g * kcal_me_per_kg / 1000``. Ручная запись
    без корма не поддерживается, чтобы не придумывать значения.

    Raises:
        LookupError: карточка не найдена или принадлежит другому пользователю.
        ValueError: корм недоступен (``food_not_found``) или у него нет
            калорийности (``food_missing_calories``). API вернёт ``422``.
    """
    patient = await get_patient(session, user_id=user_id, patient_id=data.patient_id)
    if patient is None:
        raise LookupError("питомец не найден")

    food = await get_food(session, user_id, data.food_id)
    if food is None:
        raise ValueError("food_not_found")

    kcal_per_kg = food.kcal_me_per_kg
    if kcal_per_kg is None or kcal_per_kg <= 0:
        raise ValueError("food_missing_calories")

    amount_g = _to_decimal(data.amount_g)
    kcal = (amount_g * kcal_per_kg / Decimal(1000)).quantize(Decimal("0.01"))

    log = FeedingLog(
        user_id=user_id,
        patient_id=data.patient_id,
        plan_id=None,
        food_id=food.id,
        amount_g=amount_g,
        kcal=kcal,
        eaten_at=data.eaten_at or datetime.now(UTC),
        note=data.note,
    )
    session.add(log)
    await session.commit()
    await session.refresh(log)
    return log


async def list_feeding_logs(
    session: AsyncSession,
    user_id: int,
    patient_id: int,
    *,
    from_: datetime | None = None,
    to: datetime | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[FeedingLog], int]:
    """Страница дневника кормления питомца, новые записи первыми.

    Raises:
        LookupError: карточка не найдена или принадлежит другому пользователю.
    """
    patient = await get_patient(session, user_id=user_id, patient_id=patient_id)
    if patient is None:
        raise LookupError("питомец не найден")

    filters: list[ColumnElement[bool]] = [
        FeedingLog.user_id == user_id,
        FeedingLog.patient_id == patient_id,
    ]
    if from_ is not None:
        filters.append(FeedingLog.eaten_at >= from_)
    if to is not None:
        filters.append(FeedingLog.eaten_at <= to)

    total_result = await session.execute(
        select(func.count()).select_from(FeedingLog).where(*filters)
    )
    total = int(total_result.scalar_one())

    result = await session.execute(
        select(FeedingLog)
        .where(*filters)
        .order_by(FeedingLog.eaten_at.desc(), FeedingLog.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), total


async def delete_feeding_log(
    session: AsyncSession,
    user_id: int,
    log_id: int,
) -> bool:
    """Удалить запись дневника кормления пользователя.

    Returns:
        ``True``, если запись удалена; ``False``, если не найдена или чужая.
    """
    result = await session.execute(
        select(FeedingLog).where(
            FeedingLog.id == log_id,
            FeedingLog.user_id == user_id,
        )
    )
    log = result.scalar_one_or_none()
    if log is None:
        return False
    await session.delete(log)
    await session.commit()
    return True


async def create_weight_log(
    session: AsyncSession,
    user_id: int,
    data: WeightLogCreate,
) -> WeightLog:
    """Добавить измерение веса и BCS питомца.

    Raises:
        LookupError: карточка не найдена или принадлежит другому пользователю.
    """
    patient = await get_patient(session, user_id=user_id, patient_id=data.patient_id)
    if patient is None:
        raise LookupError("питомец не найден")

    log = WeightLog(
        user_id=user_id,
        patient_id=data.patient_id,
        weight_kg=_to_decimal(data.weight_kg),
        bcs=data.bcs,
        measured_at=data.measured_at or datetime.now(UTC),
    )
    session.add(log)
    await session.commit()
    await session.refresh(log)
    return log


async def delete_weight_log(
    session: AsyncSession,
    user_id: int,
    weight_id: int,
) -> bool:
    """Удалить измерение веса пользователя.

    Returns:
        ``True``, если измерение удалено; ``False``, если не найдено или чужое.
    """
    result = await session.execute(
        select(WeightLog).where(
            WeightLog.id == weight_id,
            WeightLog.user_id == user_id,
        )
    )
    log = result.scalar_one_or_none()
    if log is None:
        return False
    await session.delete(log)
    await session.commit()
    return True


async def list_weight_logs(
    session: AsyncSession,
    user_id: int,
    patient_id: int,
    *,
    from_: datetime | None = None,
    to: datetime | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[WeightLog], int]:
    """Страница измерений веса питомца, новые записи первыми.

    Raises:
        LookupError: карточка не найдена или принадлежит другому пользователю.
    """
    patient = await get_patient(session, user_id=user_id, patient_id=patient_id)
    if patient is None:
        raise LookupError("питомец не найден")

    filters: list[ColumnElement[bool]] = [
        WeightLog.user_id == user_id,
        WeightLog.patient_id == patient_id,
    ]
    if from_ is not None:
        filters.append(WeightLog.measured_at >= from_)
    if to is not None:
        filters.append(WeightLog.measured_at <= to)

    total_result = await session.execute(
        select(func.count()).select_from(WeightLog).where(*filters)
    )
    total = int(total_result.scalar_one())

    result = await session.execute(
        select(WeightLog)
        .where(*filters)
        .order_by(WeightLog.measured_at.desc(), WeightLog.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), total


async def get_active_plan_for_patient(
    session: AsyncSession,
    user_id: int,
    patient_id: int,
) -> FeedingPlan | None:
    """Активный план питомца (последняя версия) или ``None``."""
    result = await session.execute(
        select(FeedingPlan)
        .where(
            FeedingPlan.user_id == user_id,
            FeedingPlan.patient_id == patient_id,
            FeedingPlan.status == "active",
        )
        .order_by(FeedingPlan.version.desc(), FeedingPlan.id.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def get_active_recipe_for_patient(
    session: AsyncSession,
    user_id: int,
    patient_id: int,
) -> Recipe | None:
    """Активный домашний рацион питомца (последний) или ``None``."""
    result = await session.execute(
        select(Recipe)
        .where(
            Recipe.user_id == user_id,
            Recipe.patient_id == patient_id,
            Recipe.is_active.is_(True),
        )
        .order_by(Recipe.updated_at.desc(), Recipe.id.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()
