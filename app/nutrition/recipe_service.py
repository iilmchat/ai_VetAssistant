"""Оркестрация домашних рационов: расчёт → сохранение → ревью (T-218).

Сервис соединяет нутриентную базу ингредиентов, детерминированное ядро
``recipes``, энергию питомца и клинический gate. API вызывает только этот
слой и превращает ошибки в HTTP-коды:

- ``LookupError`` → ``404`` (чужой/несуществующий питомец или рецепт);
- ``ReviewRequiredError`` → ``409 review_required``;
- ``ValueError`` → ``422`` (или ``409`` для известных кодов вроде
  ``nutrient_data_incomplete``/``recipe_approved_immutable``).

Домашний рацион существует как черновик сразу, но активируется только после
``approved`` ветеринара-нутрициолога и при полной нутриентной картине
(Design_v2_Nutrition.md §4.8, §7.5, §13.5).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict
from typing import Any, cast

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import Patient, get_patient
from app.nutrition.energy import Activity, NutritionProfileInput, Species, compute_energy
from app.nutrition.metrics import record_recipe
from app.nutrition.models import Ingredient, NutritionReview, Recipe, RecipeItem
from app.nutrition.recipes import (
    Basis,
    RecipeAdequacy,
    RecipeDraft,
    RecipeIngredient,
    build_recipe,
)
from app.nutrition.repository import (
    create_recipe_record,
    create_recipe_review_request,
    ensure_recipe_can_activate,
    get_profile,
    list_ingredients_by_ids,
    replace_recipe_items,
    update_recipe_record,
)
from app.nutrition.repository import (
    get_recipe as get_recipe_record,
)
from app.nutrition.repository import (
    get_recipe_items as get_recipe_item_rows_record,
)
from app.nutrition.repository import (
    list_recipes as list_recipe_records,
)
from app.nutrition.requirements import life_stage
from app.nutrition.review import ReviewRequiredError
from app.nutrition.rules import current_rules_version
from app.nutrition.schemas import RecipeItemInput

#: Статусы, в которых рецепт ещё можно редактировать.
_EDITABLE_STATUSES: frozenset[str] = frozenset({"draft", "changes_requested"})

#: Статусы, из которых рецепт можно отправить на ревью.
_SUBMITTABLE_STATUSES: frozenset[str] = frozenset(
    {"draft", "changes_requested", "submitted"}
)


def _as_float(value: Any) -> float | None:
    """Привести ``Decimal``/число из ORM к ``float`` без домыслов."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _ingredient_snapshot(
    ingredient: Ingredient,
    *,
    grams: float,
    state: str,
) -> RecipeIngredient:
    """Снимок ингредиента для детерминированного ядра.

    Единицы уже нормализованы импортёром ``ingredients``: макро-, Ca/P,
    таурин/арахидон/омега — граммы на 100 г, минералы — мг, витамины — IU.
    """
    return RecipeIngredient(
        ingredient_id=ingredient.id,
        name=ingredient.name_ru,
        grams=float(grams),
        basis=cast(Basis, ingredient.basis),
        state=cast(Any, state),
        water=_as_float(ingredient.water),
        protein=_as_float(ingredient.protein),
        fat=_as_float(ingredient.fat),
        fiber=_as_float(ingredient.fiber),
        ash=_as_float(ingredient.ash),
        kcal=_as_float(ingredient.kcal),
        calcium=_as_float(ingredient.calcium),
        phosphorus=_as_float(ingredient.phosphorus),
        taurine=_as_float(ingredient.taurine),
        arachidonic_acid=_as_float(ingredient.arachidonic_acid),
        zinc=_as_float(ingredient.zinc),
        iron=_as_float(ingredient.iron),
        copper=_as_float(ingredient.copper),
        vitamin_a=_as_float(ingredient.vitamin_a),
        vitamin_d=_as_float(ingredient.vitamin_d),
        vitamin_e=_as_float(ingredient.vitamin_e),
        omega3=_as_float(ingredient.omega3),
        is_supplement=bool(ingredient.is_supplement),
    )


async def _build_recipe_ingredients(
    session: AsyncSession,
    items: Sequence[RecipeItemInput],
) -> list[RecipeIngredient]:
    """Загрузить ингредиенты по id и собрать снимки для ядра.

    Raises:
        ValueError: повторяющийся ингредиент (``duplicate_ingredient``) или
            хотя бы один id не найден (``ingredient_not_found``).
    """
    ids = [item.ingredient_id for item in items]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate_ingredient")

    loaded = await list_ingredients_by_ids(session, ids)
    by_id = {ingredient.id: ingredient for ingredient in loaded}
    missing = [ingredient_id for ingredient_id in ids if ingredient_id not in by_id]
    if missing:
        raise ValueError("ingredient_not_found")

    return [
        _ingredient_snapshot(
            by_id[item.ingredient_id],
            grams=item.grams,
            state=item.state,
        )
        for item in items
    ]


def _profile_input(
    patient: Patient,
    profile: Any | None,
) -> NutritionProfileInput:
    """Собрать вход энергии: профиль питания, если есть, иначе дефолты."""
    conditions: tuple[str, ...] = ()
    neutered = False
    activity: Activity = "moderate"
    bcs: int | None = None
    target_weight: float | None = None

    if profile is not None:
        conditions = tuple(str(code) for code in (profile.medical_conditions or []))
        neutered = bool(profile.neutered)
        activity = cast(Activity, profile.activity_level)
        bcs = profile.bcs
        target_weight = _as_float(profile.target_weight_kg)

    weight = _as_float(patient.weight)
    if weight is None or weight <= 0:
        raise ValueError("patient_weight_required")

    return NutritionProfileInput(
        species=cast(Species, patient.species),
        weight_kg=weight,
        birth_date=patient.birth_date,
        neutered=neutered,
        activity_level=activity,
        bcs=bcs,
        target_weight_kg=target_weight,
        conditions=conditions,
        pregnant="pregnancy" in conditions,
        lactating="lactation" in conditions,
    )


def _kcal_target(profile_input: NutritionProfileInput) -> float | None:
    """MER питомца; ``None``, если энергии посчитать нельзя.

    Рецепт без цели всё равно сохраняется: ядро считает его рационом на день.
    """
    try:
        energy = compute_energy(profile_input)
    except ValueError:
        return None
    if energy.mer_kcal <= 0:
        return None
    return energy.mer_kcal


def _adequacy_payload(adequacy: RecipeAdequacy) -> dict[str, Any]:
    """Сериализуемый снимок adequacy для JSON-колонки."""
    return {
        "findings": [asdict(finding) for finding in adequacy.findings],
        "nutrient_data_incomplete": adequacy.nutrient_data_incomplete,
        "activation_allowed": adequacy.activation_allowed,
        "vet_review_required": adequacy.vet_review_required,
    }


def _build_draft(
    ingredients: Sequence[RecipeIngredient],
    *,
    profile_input: NutritionProfileInput,
    meals_per_day: int,
    cooking_loss: float,
) -> RecipeDraft:
    """Посчитать рецепт с life stage питомца и MER как целью."""
    return build_recipe(
        ingredients,
        species=profile_input.species,
        life_stage=life_stage(profile_input),
        kcal_target=_kcal_target(profile_input),
        meals_per_day=meals_per_day,
        conditions=profile_input.conditions,
        cooking_loss=cooking_loss,
    )


def _item_rows(items: Sequence[RecipeItemInput]) -> list[dict[str, Any]]:
    """Позиции для репозитория в виде простых словарей."""
    return [
        {
            "ingredient_id": item.ingredient_id,
            "grams": item.grams,
            "state": item.state,
            "note": item.note,
        }
        for item in items
    ]


def _existing_item_inputs(rows: Sequence[RecipeItem]) -> list[RecipeItemInput]:
    """Превратить сохранённые позиции обратно во входы для пересчёта."""
    return [
        RecipeItemInput(
            ingredient_id=row.ingredient_id,
            grams=float(row.grams),
            state=cast(Any, row.state),
            note=row.note,
        )
        for row in rows
    ]


async def build_and_save_recipe(
    session: AsyncSession,
    *,
    user_id: int,
    patient_id: int,
    name: str,
    items: Sequence[RecipeItemInput],
    meals_per_day: int = 2,
    cooking_loss: float = 0.0,
) -> Recipe:
    """Собрать и сохранить черновик домашнего рациона.

    Raises:
        LookupError: питомец не найден или принадлежит другому пользователю.
        ValueError: у питомца нет массы (``patient_weight_required``),
            ингредиент не найден (``ingredient_not_found``), дубликат
            (``duplicate_ingredient``) или ядро отклонило ввод.
    """
    patient = await get_patient(session, user_id=user_id, patient_id=patient_id)
    if patient is None:
        raise LookupError("питомец не найден")

    profile = await get_profile(session, user_id, patient_id)
    profile_input = _profile_input(patient, profile)
    recipe_ingredients = await _build_recipe_ingredients(session, items)
    draft = _build_draft(
        ingredients=recipe_ingredients,
        profile_input=profile_input,
        meals_per_day=meals_per_day,
        cooking_loss=cooking_loss,
    )

    recipe = await create_recipe_record(
        session,
        user_id=user_id,
        patient_id=patient_id,
        name=name,
        status="draft",
        total_kcal=draft.totals.kcal,
        total_grams=draft.totals.grams,
        nutrients=draft.totals.nutrients,
        adequacy=_adequacy_payload(draft.adequacy),
        kcal_per_day=draft.kcal_per_day,
        grams_per_day=draft.grams_per_day,
        meals_per_day=meals_per_day,
        cooking_loss=cooking_loss,
        rules_version=current_rules_version(),
    )
    await replace_recipe_items(
        session,
        recipe_id=recipe.id,
        items=_item_rows(items),
    )
    await session.refresh(recipe)
    record_recipe("draft")
    return recipe


async def update_recipe(
    session: AsyncSession,
    user_id: int,
    recipe_id: int,
    changes: Mapping[str, Any],
) -> Recipe:
    """Изменить черновик/рацион на правках и пересчитать итоги.

    Утверждённый рецепт неизменяем: для изменений нужна новая версия, которой
    в MVP ещё нет, поэтому возвращается ``recipe_approved_immutable``.

    Raises:
        LookupError: рецепт/питомец не найдены.
        ValueError: статус не позволяет правку, ингредиент не найден или
            ядро отклонило ввод.
    """
    recipe = await get_recipe_record(
        session,
        user_id=user_id,
        recipe_id=recipe_id,
    )
    if recipe is None:
        raise LookupError("рецепт не найден")
    if recipe.status == "approved":
        raise ValueError("recipe_approved_immutable")
    if recipe.status not in _EDITABLE_STATUSES:
        raise ValueError("recipe_not_editable")

    patient = await get_patient(
        session,
        user_id=user_id,
        patient_id=recipe.patient_id,
    )
    if patient is None:
        raise LookupError("питомец не найден")
    profile = await get_profile(session, user_id, recipe.patient_id)
    profile_input = _profile_input(patient, profile)

    raw_items = changes.get("items")
    if raw_items is None:
        existing = await get_recipe_item_rows_record(session, recipe.id)
        items = _existing_item_inputs(existing)
    else:
        items = list(raw_items)

    name = str(changes.get("name", recipe.name))
    meals_per_day = int(changes.get("meals_per_day", recipe.meals_per_day))
    cooking_loss = float(
        changes.get("cooking_loss", float(recipe.cooking_loss))
    )

    recipe_ingredients = await _build_recipe_ingredients(session, items)
    draft = _build_draft(
        ingredients=recipe_ingredients,
        profile_input=profile_input,
        meals_per_day=meals_per_day,
        cooking_loss=cooking_loss,
    )

    if "items" in changes:
        await replace_recipe_items(
            session,
            recipe_id=recipe.id,
            items=_item_rows(items),
        )

    return await update_recipe_record(
        session,
        recipe=recipe,
        changes={
            "name": name,
            "total_kcal": draft.totals.kcal,
            "total_grams": draft.totals.grams,
            "nutrients": draft.totals.nutrients,
            "adequacy": _adequacy_payload(draft.adequacy),
            "kcal_per_day": draft.kcal_per_day,
            "grams_per_day": draft.grams_per_day,
            "meals_per_day": meals_per_day,
            "cooking_loss": cooking_loss,
        },
    )


async def submit_recipe(
    session: AsyncSession,
    user_id: int,
    recipe_id: int,
) -> NutritionReview:
    """Отправить рецепт на клиническое ревью.

    Повторная отправка идемпотентна: возвращается существующий ``pending``.
    Рецепт с неполными нутриентными данными не отправляется.

    Raises:
        LookupError: рецепт не найден.
        ValueError: статус не позволяет отправку или данные неполны
            (``nutrient_data_incomplete``).
    """
    recipe = await get_recipe_record(
        session,
        user_id=user_id,
        recipe_id=recipe_id,
    )
    if recipe is None:
        raise LookupError("рецепт не найден")
    if recipe.status not in _SUBMITTABLE_STATUSES:
        raise ValueError("recipe_not_submittable")

    adequacy = recipe.adequacy or {}
    if bool(adequacy.get("nutrient_data_incomplete")):
        raise ValueError("nutrient_data_incomplete")

    review = await create_recipe_review_request(
        session,
        user_id=user_id,
        recipe_id=recipe.id,
    )

    if recipe.status != "submitted":
        recipe.status = "submitted"
        await session.commit()
        await session.refresh(recipe)
        record_recipe("submitted")
    return review


async def activate_recipe(
    session: AsyncSession,
    user_id: int,
    recipe_id: int,
) -> Recipe:
    """Сделать рецепт активным, архивировав предыдущий активный рацион.

    Raises:
        LookupError: рецепт не найден.
        ReviewRequiredError: нет ``approved``-ревью или adequacy запрещает.
        ValueError: нутриентные данные неполны (``nutrient_data_incomplete``).
    """
    recipe = await get_recipe_record(
        session,
        user_id=user_id,
        recipe_id=recipe_id,
    )
    if recipe is None:
        raise LookupError("рецепт не найден")

    adequacy = recipe.adequacy or {}
    if bool(adequacy.get("nutrient_data_incomplete")):
        raise ValueError("nutrient_data_incomplete")
    if not bool(adequacy.get("activation_allowed")):
        raise ReviewRequiredError("review_required")

    await ensure_recipe_can_activate(session, user_id=user_id, recipe=recipe)

    await session.execute(
        update(Recipe)
        .where(
            Recipe.user_id == user_id,
            Recipe.patient_id == recipe.patient_id,
            Recipe.is_active.is_(True),
            Recipe.id != recipe.id,
        )
        .values(is_active=False, status="archived")
    )
    recipe.is_active = True
    await session.commit()
    await session.refresh(recipe)
    return recipe


async def get_recipe(
    session: AsyncSession,
    user_id: int,
    recipe_id: int,
) -> Recipe | None:
    """Рецепт пользователя или ``None`` (чужой выглядит как несуществующий)."""
    return await get_recipe_record(
        session,
        user_id=user_id,
        recipe_id=recipe_id,
    )


async def list_recipes(
    session: AsyncSession,
    user_id: int,
    patient_id: int,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Recipe], int]:
    """Страница рецептов питомца.

    Raises:
        LookupError: карточка не найдена или принадлежит другому пользователю.
    """
    patient = await get_patient(session, user_id=user_id, patient_id=patient_id)
    if patient is None:
        raise LookupError("питомец не найден")
    return await list_recipe_records(
        session,
        user_id=user_id,
        patient_id=patient_id,
        limit=limit,
        offset=offset,
    )


async def get_recipe_items(
    session: AsyncSession,
    recipe_id: int,
) -> list[RecipeItem]:
    """Позиции рецепта в стабильном порядке."""
    return await get_recipe_item_rows_record(session, recipe_id)


#: Совместимые имена для API-слоя, читающие вызовы как «записи рецепта».
get_recipe_or_none = get_recipe
list_patient_recipes = list_recipes
get_recipe_item_rows = get_recipe_items
