"""HTTP API профиля питания и кормов (Design v2 §10; T-196).

Роутер ``/v1/nutrition`` требует JWT и скоупится по ``user_id``. Все чужие
объекты выглядят как ``404``; курируемые корма доступны только для чтения.
Логи содержат только идентификаторы, без имён питомцев и прочих ПДн.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from loguru import logger

from app.auth import get_current_user
from app.database import Database, Patient, User, get_database, get_patient
from app.nutrition.jobs import process_food_analysis
from app.nutrition.metrics import (
    record_feeding_log,
    record_recipe,
    record_vet_review,
    record_weight_entry,
)
from app.nutrition.models import (
    FeedingPlan,
    FeedingPlanItem,
    Food,
    Ingredient,
    NutritionProfile,
    Recipe,
    RecipeItem,
)
from app.nutrition.planner import PlanBuildError
from app.nutrition.recipe_service import (
    activate_recipe,
    build_and_save_recipe,
    get_recipe_item_rows,
    get_recipe_or_none,
    list_patient_recipes,
    submit_recipe,
    update_recipe,
)
from app.nutrition.report import DEFAULT_REPORT_DAYS, build_vet_report
from app.nutrition.repository import (
    FoodInUseError,
    confirm_food_analysis,
    count_recent_analyses,
    create_feeding_log,
    create_food,
    create_food_analysis,
    create_review_request,
    create_weight_log,
    decide_review,
    delete_feeding_log,
    delete_food,
    delete_food_analysis,
    delete_weight_log,
    get_food,
    get_food_analysis,
    get_patient_by_id,
    get_pending_review_for_plan,
    get_pending_review_for_recipe,
    get_plan_by_id,
    get_plan_items_with_foods,
    get_plan_reviews,
    get_profile,
    get_profile_by_patient_id,
    get_recipe_by_id,
    get_recipe_items_with_ingredients,
    get_recipe_reviews,
    get_review_by_id,
    list_feeding_logs,
    list_food_analyses,
    list_foods,
    list_ingredients,
    list_pending_reviews,
    list_reviews_for_plan,
    list_reviews_for_recipe,
    list_weight_logs,
    patch_profile,
    preview_energy,
    search_ingredients,
    update_food,
    upsert_profile,
)
from app.nutrition.review import ReviewDecisionError, ReviewRequiredError
from app.nutrition.schemas import (
    FOOD_REQUIRED_FIELDS,
    PROFILE_REQUIRED_FIELDS,
    DiaryList,
    EnergyPreviewRead,
    EnergyPreviewRequest,
    FeedingLogCreate,
    FeedingLogRead,
    FoodAnalysisConfirm,
    FoodAnalysisList,
    FoodAnalysisRead,
    FoodCreate,
    FoodLifeStage,
    FoodList,
    FoodPatch,
    FoodRead,
    FoodSpecies,
    IngredientList,
    IngredientRead,
    NutritionProfilePatch,
    NutritionProfileRead,
    NutritionProfileUpsert,
    PlanCreate,
    PlanItemRead,
    PlanList,
    PlanRead,
    RecipeCreate,
    RecipeItemRead,
    RecipeList,
    RecipePatch,
    RecipeRead,
    ReviewContextPatientRead,
    ReviewContextPlanItemRead,
    ReviewContextPlanRead,
    ReviewContextProfileRead,
    ReviewContextRead,
    ReviewContextRecipeItemRead,
    ReviewContextRecipeRead,
    ReviewCreate,
    ReviewDecision,
    ReviewHistoryItemRead,
    ReviewList,
    ReviewRead,
    VetReportRead,
    WeightList,
    WeightLogCreate,
    WeightLogRead,
)
from app.nutrition.service import (
    activate_plan,
    build_and_save_plan,
    get_plan,
    get_plan_items,
    list_plans,
)
from app.nutrition.storage import ImageValidationError, delete_image, store_image
from app.settings import get_app_settings

router = APIRouter(prefix="/v1/nutrition", tags=["nutrition"])

_PROFILE_NOT_FOUND = "Профиль питания не найден"
_FOOD_NOT_FOUND = "Корм не найден"
_CURATED_READ_ONLY = "Курируемый корм доступен только для чтения"
_PLAN_NOT_FOUND = "План кормления не найден"
_RECIPE_NOT_FOUND = "Рецепт не найден"
_REVIEW_NOT_FOUND = "Ревью не найдено"
_REVIEWER_REQUIRED = "Требуется роль ревьюера"
_ANALYSIS_NOT_FOUND = "Анализ этикетки не найден"
_ANALYSIS_FAILED = "analysis_failed"

#: Rate limit фото этикеток: не больше 10 анализов в час на пользователя.
_PHOTO_RATE_LIMIT = 10
_PHOTO_RATE_WINDOW = timedelta(hours=1)

#: Нутриентные колонки ингредиента, отдаваемые в ``IngredientRead.nutrients``.
_INGREDIENT_NUTRIENTS: tuple[str, ...] = (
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


def _reject_null_fields(
    changes: dict[str, object],
    required: frozenset[str],
) -> None:
    """Отклонить явный ``null`` для обязательных полей (PATCH)."""
    for field in sorted(required):
        if field in changes and changes[field] is None:
            raise HTTPException(
                status_code=422,
                detail=f"поле {field} не может быть пустым",
            )


def _ensure_aware(value: datetime) -> datetime:
    """Привести naive-datetime к UTC, чтобы сравнения периодов не падали."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _resolve_period(
    from_: datetime | None,
    to: datetime | None,
) -> tuple[datetime, datetime]:
    """Нормализовать период отчёта и отклонить перевёрнутые границы."""
    end = _ensure_aware(to) if to is not None else datetime.now(UTC)
    start = (
        _ensure_aware(from_)
        if from_ is not None
        else end - timedelta(days=DEFAULT_REPORT_DAYS)
    )
    if start > end:
        raise HTTPException(
            status_code=422,
            detail="from не может быть позже to",
        )
    return start, end


def _plan_read(plan: FeedingPlan, items: Sequence[FeedingPlanItem]) -> PlanRead:
    """Собрать ``PlanRead`` из ORM-плана и его позиций."""
    return PlanRead.model_validate(
        {
            "id": plan.id,
            "patient_id": plan.patient_id,
            "version": plan.version,
            "status": plan.status,
            "rer_kcal": float(plan.rer_kcal),
            "mer_kcal": float(plan.mer_kcal),
            "mer_factor": float(plan.mer_factor),
            "kcal_target_min": float(plan.kcal_target_min),
            "kcal_target_max": float(plan.kcal_target_max),
            "water_ml_min": float(plan.water_ml_min),
            "water_ml_max": float(plan.water_ml_max),
            "bcs": plan.bcs,
            "target_weight_kg": (
                float(plan.target_weight_kg)
                if plan.target_weight_kg is not None
                else None
            ),
            "vet_review_required": plan.vet_review_required,
            "safety_flags": list(plan.safety_flags),
            "explanation": plan.explanation,
            "sources": list(plan.sources),
            "created_at": plan.created_at,
            "valid_until": plan.valid_until,
            "items": [PlanItemRead.model_validate(item) for item in items],
        }
    )


def _ingredient_read(ingredient: Ingredient) -> IngredientRead:
    """Собрать ``IngredientRead`` с плоским словарём нутриентов."""
    nutrients: dict[str, float | None] = {}
    for field in _INGREDIENT_NUTRIENTS:
        value = getattr(ingredient, field)
        nutrients[field] = float(value) if value is not None else None

    return IngredientRead(
        id=ingredient.id,
        name_ru=ingredient.name_ru,
        name_en=ingredient.name_en,
        category=ingredient.category,
        species=ingredient.species,  # type: ignore[arg-type]
        basis=ingredient.basis,  # type: ignore[arg-type]
        nutrients=nutrients,
        is_supplement=ingredient.is_supplement,
        confidence=(
            float(ingredient.confidence)
            if ingredient.confidence is not None
            else None
        ),
        source_ref=ingredient.source_ref,
    )


def _recipe_read(recipe: Recipe, items: Sequence[RecipeItem]) -> RecipeRead:
    """Собрать ``RecipeRead`` из ORM-рецепта и его позиций."""
    return RecipeRead(
        id=recipe.id,
        patient_id=recipe.patient_id,
        name=recipe.name,
        status=recipe.status,  # type: ignore[arg-type]
        is_active=recipe.is_active,
        total_kcal=float(recipe.total_kcal),
        total_grams=float(recipe.total_grams),
        nutrients=dict(recipe.nutrients or {}),
        adequacy=dict(recipe.adequacy or {}),
        kcal_per_day=(
            float(recipe.kcal_per_day)
            if recipe.kcal_per_day is not None
            else None
        ),
        grams_per_day=(
            float(recipe.grams_per_day)
            if recipe.grams_per_day is not None
            else None
        ),
        meals_per_day=recipe.meals_per_day,
        cooking_loss=float(recipe.cooking_loss),
        rules_version=recipe.rules_version,
        reviewer_id=recipe.reviewer_id,
        reviewed_at=recipe.reviewed_at,
        review_comment=recipe.review_comment,
        created_at=recipe.created_at,
        updated_at=recipe.updated_at,
        items=[RecipeItemRead.model_validate(item) for item in items],
    )


def _review_context_patient(patient: Patient) -> ReviewContextPatientRead:
    """Собрать карточку питомца для контекста ревью без контактов владельца."""
    return ReviewContextPatientRead(
        id=patient.id,
        name=patient.name,
        species=patient.species,  # type: ignore[arg-type]
        breed=patient.breed,
        birth_date=patient.birth_date,
        weight=float(patient.weight) if patient.weight is not None else None,
        known_allergies=patient.known_allergies,
        chronic_conditions=patient.chronic_conditions,
    )


def _review_context_profile(profile: NutritionProfile) -> ReviewContextProfileRead:
    """Собрать профиль питания питомца для контекста ревью."""
    return ReviewContextProfileRead(
        neutered=profile.neutered,
        activity_level=profile.activity_level,  # type: ignore[arg-type]
        bcs=profile.bcs,
        mcs=profile.mcs,
        target_weight_kg=(
            float(profile.target_weight_kg)
            if profile.target_weight_kg is not None
            else None
        ),
        diet_type=profile.diet_type,  # type: ignore[arg-type]
        food_allergies=profile.food_allergies,
        medical_conditions=list(profile.medical_conditions or []),
        notes=profile.notes,
        current_food_id=profile.current_food_id,
    )


def _review_context_plan(
    plan: FeedingPlan,
    items: Sequence[tuple[FeedingPlanItem, Food]],
) -> ReviewContextPlanRead:
    """Собрать план с позициями и названиями кормов для контекста ревью."""
    return ReviewContextPlanRead(
        id=plan.id,
        patient_id=plan.patient_id,
        version=plan.version,
        status=plan.status,  # type: ignore[arg-type]
        rer_kcal=float(plan.rer_kcal),
        mer_kcal=float(plan.mer_kcal),
        mer_factor=float(plan.mer_factor),
        kcal_target_min=float(plan.kcal_target_min),
        kcal_target_max=float(plan.kcal_target_max),
        water_ml_min=float(plan.water_ml_min),
        water_ml_max=float(plan.water_ml_max),
        bcs=plan.bcs,
        target_weight_kg=(
            float(plan.target_weight_kg)
            if plan.target_weight_kg is not None
            else None
        ),
        vet_review_required=plan.vet_review_required,
        safety_flags=list(plan.safety_flags or []),
        explanation=plan.explanation,
        sources=list(plan.sources or []),
        rules_version=plan.rules_version,
        created_at=plan.created_at,
        valid_until=plan.valid_until,
        items=[
            ReviewContextPlanItemRead(
                food_id=item.food_id,
                food_brand=food.brand,
                food_name=food.product_name,
                role=item.role,  # type: ignore[arg-type]
                grams_per_day=float(item.grams_per_day),
                kcal_per_day=float(item.kcal_per_day),
                meals_per_day=item.meals_per_day,
                schedule=list(item.schedule or []),
                notes=item.notes,
            )
            for item, food in items
        ],
    )


def _review_context_recipe(
    recipe: Recipe,
    items: Sequence[tuple[RecipeItem, Ingredient]],
) -> ReviewContextRecipeRead:
    """Собрать рецепт с позициями и ингредиентами для контекста ревью."""
    return ReviewContextRecipeRead(
        id=recipe.id,
        patient_id=recipe.patient_id,
        name=recipe.name,
        status=recipe.status,  # type: ignore[arg-type]
        is_active=recipe.is_active,
        total_kcal=float(recipe.total_kcal),
        total_grams=float(recipe.total_grams),
        nutrients=dict(recipe.nutrients or {}),
        adequacy=dict(recipe.adequacy or {}),
        kcal_per_day=(
            float(recipe.kcal_per_day)
            if recipe.kcal_per_day is not None
            else None
        ),
        grams_per_day=(
            float(recipe.grams_per_day)
            if recipe.grams_per_day is not None
            else None
        ),
        meals_per_day=recipe.meals_per_day,
        cooking_loss=float(recipe.cooking_loss),
        rules_version=recipe.rules_version,
        reviewer_id=recipe.reviewer_id,
        reviewed_at=recipe.reviewed_at,
        review_comment=recipe.review_comment,
        created_at=recipe.created_at,
        updated_at=recipe.updated_at,
        items=[
            ReviewContextRecipeItemRead(
                ingredient_id=item.ingredient_id,
                ingredient_name_ru=ingredient.name_ru,
                ingredient_name_en=ingredient.name_en,
                grams=float(item.grams),
                state=item.state,  # type: ignore[arg-type]
                note=item.note,
            )
            for item, ingredient in items
        ],
    )


@router.get(
    "/profiles/{patient_id}",
    response_model=NutritionProfileRead,
)
async def read_nutrition_profile(
    patient_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> NutritionProfileRead:
    """Вернуть профиль питания питомца текущего пользователя."""
    async with database.session() as session:
        profile = await get_profile(session, current_user.id, patient_id)

    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=_PROFILE_NOT_FOUND,
        )

    logger.info(
        "Nutrition: пользователь {} читает профиль питомца {}",
        current_user.id,
        patient_id,
    )
    return NutritionProfileRead.model_validate(profile)


@router.put(
    "/profiles/{patient_id}",
    response_model=NutritionProfileRead,
    status_code=status.HTTP_200_OK,
)
async def replace_nutrition_profile(
    patient_id: int,
    payload: NutritionProfileUpsert,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> NutritionProfileRead:
    """Создать или заменить профиль питания (``201`` при создании)."""
    async with database.session() as session:
        existing = await get_profile(session, current_user.id, patient_id)
        try:
            profile = await upsert_profile(
                session,
                current_user.id,
                patient_id,
                payload.model_dump(),
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Питомец не найден",
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=str(exc),
            ) from exc

    if existing is None:
        response.status_code = status.HTTP_201_CREATED
    logger.info(
        "Nutrition: пользователь {} сохранил профиль питомца {}",
        current_user.id,
        patient_id,
    )
    return NutritionProfileRead.model_validate(profile)


@router.patch(
    "/profiles/{patient_id}",
    response_model=NutritionProfileRead,
)
async def update_nutrition_profile(
    patient_id: int,
    payload: NutritionProfilePatch,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> NutritionProfileRead:
    """Частично обновить профиль питания питомца."""
    changes = payload.model_dump(exclude_unset=True)
    _reject_null_fields(changes, PROFILE_REQUIRED_FIELDS)

    async with database.session() as session:
        try:
            profile = await patch_profile(
                session,
                current_user.id,
                patient_id,
                changes,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=str(exc),
            ) from exc

    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=_PROFILE_NOT_FOUND,
        )

    logger.info(
        "Nutrition: пользователь {} обновил профиль питомца {}",
        current_user.id,
        patient_id,
    )
    return NutritionProfileRead.model_validate(profile)


@router.post("/energy/preview", response_model=EnergyPreviewRead)
async def preview_energy_endpoint(
    payload: EnergyPreviewRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> EnergyPreviewRead:
    """Посчитать RER/MER и воду без сохранения профиля."""
    async with database.session() as session:
        if payload.patient_id is not None:
            patient = await get_patient(
                session,
                user_id=current_user.id,
                patient_id=payload.patient_id,
            )
            if patient is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Питомец не найден",
                )

    try:
        target = preview_energy(payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc

    logger.info(
        "Nutrition: пользователь {} запросил расчёт энергии",
        current_user.id,
    )
    return EnergyPreviewRead(
        rer_kcal=target.rer_kcal,
        mer_kcal=target.mer_kcal,
        mer_factor=target.mer_factor,
        kcal_min=target.kcal_min,
        kcal_max=target.kcal_max,
        water_ml_min=target.water_ml_min,
        water_ml_max=target.water_ml_max,
        target_weight_kg=target.target_weight_kg,
        warnings=list(target.warnings),
    )


@router.get("/foods", response_model=FoodList)
async def list_foods_endpoint(
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
    query: Annotated[str | None, Query(max_length=200)] = None,
    species: Annotated[FoodSpecies | None, Query()] = None,
    life_stage: Annotated[FoodLifeStage | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FoodList:
    """Список доступных кормов: свои плюс курируемые."""
    async with database.session() as session:
        foods, total = await list_foods(
            session,
            current_user.id,
            query=query,
            species=species,
            life_stage=life_stage,
            limit=limit,
            offset=offset,
        )

    return FoodList(
        items=[FoodRead.model_validate(food) for food in foods],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/foods",
    response_model=FoodRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_food_endpoint(
    payload: FoodCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> FoodRead:
    """Добавить пользовательский корм."""
    async with database.session() as session:
        try:
            food = await create_food(
                session,
                current_user.id,
                payload.model_dump(),
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=str(exc),
            ) from exc

    logger.info(
        "Nutrition: пользователь {} добавил корм {}",
        current_user.id,
        food.id,
    )
    return FoodRead.model_validate(food)


@router.get("/foods/{food_id}", response_model=FoodRead)
async def read_food_endpoint(
    food_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> FoodRead:
    """Вернуть свой или курируемый корм."""
    async with database.session() as session:
        food = await get_food(session, current_user.id, food_id)

    if food is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=_FOOD_NOT_FOUND,
        )
    return FoodRead.model_validate(food)


@router.patch("/foods/{food_id}", response_model=FoodRead)
async def update_food_endpoint(
    food_id: int,
    payload: FoodPatch,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> FoodRead:
    """Изменить собственный корм; курируемый — только чтение."""
    changes = payload.model_dump(exclude_unset=True)
    _reject_null_fields(changes, FOOD_REQUIRED_FIELDS)

    async with database.session() as session:
        existing = await get_food(session, current_user.id, food_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_FOOD_NOT_FOUND,
            )
        if existing.user_id is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=_CURATED_READ_ONLY,
            )

        if not changes:
            return FoodRead.model_validate(existing)

        try:
            food = await update_food(
                session,
                current_user.id,
                food_id,
                changes,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=str(exc),
            ) from exc

    if food is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=_FOOD_NOT_FOUND,
        )

    logger.info(
        "Nutrition: пользователь {} обновил корм {}",
        current_user.id,
        food_id,
    )
    return FoodRead.model_validate(food)


@router.delete("/foods/{food_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_food_endpoint(
    food_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> Response:
    """Удалить собственный корм, не используемый в планах."""
    async with database.session() as session:
        existing = await get_food(session, current_user.id, food_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_FOOD_NOT_FOUND,
            )
        if existing.user_id is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Курируемый корм нельзя удалить",
            )

        try:
            deleted = await delete_food(session, current_user.id, food_id)
        except FoodInUseError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Корм используется в плане кормления",
            ) from exc

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=_FOOD_NOT_FOUND,
        )

    logger.info(
        "Nutrition: пользователь {} удалил корм {}",
        current_user.id,
        food_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Анализ фото этикетки (T-202) -------------------------------------------


@router.post(
    "/foods/analyze-photo",
    response_model=FoodAnalysisRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def analyze_food_photo_endpoint(
    background: BackgroundTasks,
    file: Annotated[UploadFile, File()],
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> FoodAnalysisRead:
    """Загрузить фото этикетки и запустить фоновое распознавание (202)."""
    settings = get_app_settings()

    async with database.session() as session:
        since = datetime.now(UTC) - _PHOTO_RATE_WINDOW
        recent = await count_recent_analyses(session, current_user.id, since)
        if recent >= _PHOTO_RATE_LIMIT:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="rate_limited",
            )

    data = await file.read(settings.nutrition_max_image_bytes + 1)
    try:
        stored = store_image(
            data,
            user_id=current_user.id,
            upload_dir=settings.nutrition_upload_dir,
            retention_days=settings.nutrition_image_retention_days,
            max_bytes=settings.nutrition_max_image_bytes,
        )
    except ImageValidationError as exc:
        http_status = (
            status.HTTP_413_CONTENT_TOO_LARGE
            if exc.code == "image_too_large"
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(status_code=http_status, detail=exc.code) from exc

    async with database.session() as session:
        analysis = await create_food_analysis(session, current_user.id)
        analysis.image_path = stored.relative_path
        analysis.image_retention_until = stored.retention_until
        await session.commit()
        await session.refresh(analysis)

        analysis_id = analysis.id
        result = FoodAnalysisRead.model_validate(analysis)

    background.add_task(process_food_analysis, database, analysis_id, stored.path)

    logger.info(
        "Nutrition: пользователь {} запустил анализ этикетки {}",
        current_user.id,
        analysis_id,
    )
    return result


@router.get("/analyses", response_model=FoodAnalysisList)
async def list_food_analyses_endpoint(
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FoodAnalysisList:
    """История анализов этикеток пользователя, новые записи первыми."""
    async with database.session() as session:
        analyses, total = await list_food_analyses(
            session,
            current_user.id,
            limit=limit,
            offset=offset,
        )

    return FoodAnalysisList(
        items=[FoodAnalysisRead.model_validate(analysis) for analysis in analyses],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/analyses/{analysis_id}", response_model=FoodAnalysisRead)
async def read_food_analysis_endpoint(
    analysis_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> FoodAnalysisRead:
    """Статус и результат анализа; чужой id выглядит как ``404``."""
    async with database.session() as session:
        analysis = await get_food_analysis(session, current_user.id, analysis_id)
        if analysis is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_ANALYSIS_NOT_FOUND,
            )
        result = FoodAnalysisRead.model_validate(analysis)

    return result


@router.delete(
    "/analyses/{analysis_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_food_analysis_endpoint(
    analysis_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> Response:
    """Удалить анализ этикетки и его приватный файл (чужой id — ``404``)."""
    async with database.session() as session:
        analysis = await get_food_analysis(session, current_user.id, analysis_id)
        if analysis is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_ANALYSIS_NOT_FOUND,
            )
        image_path = analysis.image_path
        deleted = await delete_food_analysis(session, current_user.id, analysis_id)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=_ANALYSIS_NOT_FOUND,
        )

    if image_path is not None:
        settings = get_app_settings()
        if not delete_image(image_path, upload_dir=settings.nutrition_upload_dir):
            logger.warning(
                "Nutrition: не удалось удалить файл анализа {} (возможно, отсутствует)",
                analysis_id,
            )

    logger.info(
        "Nutrition: пользователь {} удалил анализ {}",
        current_user.id,
        analysis_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/analyses/{analysis_id}/confirm",
    response_model=FoodRead,
    status_code=status.HTTP_201_CREATED,
)
async def confirm_food_analysis_endpoint(
    analysis_id: int,
    payload: FoodAnalysisConfirm,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> FoodRead:
    """Подтвердить поля анализа и создать корм ``label_photo``.

    Повторное подтверждение идемпотентно (``200``) и возвращает тот же корм.
    """
    async with database.session() as session:
        analysis = await get_food_analysis(session, current_user.id, analysis_id)
        if analysis is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_ANALYSIS_NOT_FOUND,
            )
        if analysis.status == "failed":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=_ANALYSIS_FAILED,
            )

        already_confirmed = analysis.food_id is not None
        food = await confirm_food_analysis(
            session,
            current_user.id,
            analysis,
            payload,
        )
        result = FoodRead.model_validate(food)

    if already_confirmed:
        response.status_code = status.HTTP_200_OK

    logger.info(
        "Nutrition: пользователь {} подтвердил анализ {} (корм {})",
        current_user.id,
        analysis_id,
        food.id,
    )
    return result


@router.get("/ingredients", response_model=IngredientList)
async def list_ingredients_endpoint(
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
    query: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> IngredientList:
    """Read-only поиск по курируемой нутриентной базе ингредиентов."""
    async with database.session() as session:
        if query is None:
            ingredients, total = await list_ingredients(
                session,
                limit=limit,
                offset=offset,
            )
        else:
            ingredients, total = await search_ingredients(
                session,
                query,
                limit=limit,
                offset=offset,
            )

    return IngredientList(
        items=[_ingredient_read(ingredient) for ingredient in ingredients],
        total=total,
        limit=limit,
        offset=offset,
    )


# --- Планы кормления (T-197) ------------------------------------------------


@router.post(
    "/plans",
    response_model=PlanRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_plan_endpoint(
    payload: PlanCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> PlanRead:
    """Собрать детерминированный план по профилю и корму (черновик)."""
    async with database.session() as session:
        try:
            plan = await build_and_save_plan(
                session,
                user_id=current_user.id,
                patient_id=payload.patient_id,
                food_id=payload.food_id,
                meals_per_day=payload.meals_per_day,
                schedule=payload.schedule,
            )
        except PlanBuildError as exc:
            raise HTTPException(status_code=422, detail=exc.code) from exc
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        items = await get_plan_items(session, plan.id)
        result = _plan_read(plan, items)

    logger.info(
        "Nutrition: пользователь {} создал план {} для питомца {}",
        current_user.id,
        plan.id,
        plan.patient_id,
    )
    return result


@router.get("/plans", response_model=PlanList)
async def list_plans_endpoint(
    patient_id: Annotated[int, Query(ge=1)],
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PlanList:
    """Список планов питомца, новые версии первыми."""
    async with database.session() as session:
        try:
            plans, total = await list_plans(
                session,
                user_id=current_user.id,
                patient_id=patient_id,
                limit=limit,
                offset=offset,
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc

        result = PlanList(
            items=[
                _plan_read(plan, await get_plan_items(session, plan.id))
                for plan in plans
            ],
            total=total,
            limit=limit,
            offset=offset,
        )

    return result


@router.get("/plans/{plan_id}", response_model=PlanRead)
async def read_plan_endpoint(
    plan_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> PlanRead:
    """Вернуть план пользователя с позициями."""
    async with database.session() as session:
        plan = await get_plan(
            session,
            user_id=current_user.id,
            plan_id=plan_id,
        )
        if plan is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_PLAN_NOT_FOUND,
            )
        items = await get_plan_items(session, plan.id)
        result = _plan_read(plan, items)

    return result


@router.post("/plans/{plan_id}/activate", response_model=PlanRead)
async def activate_plan_endpoint(
    plan_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> PlanRead:
    """Сделать план активным; предыдущий активный план архивируется."""
    async with database.session() as session:
        plan = await get_plan(
            session,
            user_id=current_user.id,
            plan_id=plan_id,
        )
        if plan is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_PLAN_NOT_FOUND,
            )

        try:
            activated = await activate_plan(
                session,
                user_id=current_user.id,
                patient_id=plan.patient_id,
                plan_id=plan_id,
            )
        except ReviewRequiredError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=exc.code,
            ) from exc
        if activated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_PLAN_NOT_FOUND,
            )

        items = await get_plan_items(session, activated.id)
        result = _plan_read(activated, items)

    logger.info(
        "Nutrition: пользователь {} активировал план {}",
        current_user.id,
        plan_id,
    )
    return result


# --- Клиническое ревью планов (T-213) ---------------------------------------


@router.post(
    "/plans/{plan_id}/review",
    response_model=ReviewRead,
    status_code=status.HTTP_201_CREATED,
)
async def submit_plan_review(
    plan_id: int,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
    payload: ReviewCreate | None = None,
) -> ReviewRead:
    """Отправить план на клиническое ревью.

    Повторная отправка идемпотентна: возвращается существующий ``pending``
    (``200``), новая запись создаётся только после закрытого ревью (``201``).
    """
    if payload is not None and payload.plan_id != plan_id:
        raise HTTPException(
            status_code=422,
            detail="plan_id в теле не совпадает с путём",
        )

    async with database.session() as session:
        plan = await get_plan(
            session,
            user_id=current_user.id,
            plan_id=plan_id,
        )
        if plan is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_PLAN_NOT_FOUND,
            )

        existing = await get_pending_review_for_plan(session, plan_id)
        try:
            review = await create_review_request(
                session,
                user_id=current_user.id,
                plan_id=plan_id,
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_PLAN_NOT_FOUND,
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        result = ReviewRead.model_validate(review)

    if existing is not None:
        response.status_code = status.HTTP_200_OK

    logger.info(
        "Nutrition: пользователь {} отправил план {} на ревью (review {})",
        current_user.id,
        plan_id,
        review.id,
    )
    return result


@router.get(
    "/plans/{plan_id}/reviews",
    response_model=ReviewList,
)
async def list_plan_reviews(
    plan_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> ReviewList:
    """История клинического ревью плана глазами владельца."""
    async with database.session() as session:
        plan = await get_plan(
            session,
            user_id=current_user.id,
            plan_id=plan_id,
        )
        if plan is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_PLAN_NOT_FOUND,
            )
        reviews = await get_plan_reviews(session, current_user.id, plan_id)

    return ReviewList(
        items=[ReviewRead.model_validate(review) for review in reviews],
        total=len(reviews),
    )


# --- Домашние рационы (T-218) -----------------------------------------------


@router.post(
    "/recipes",
    response_model=RecipeRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_recipe_endpoint(
    payload: RecipeCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> RecipeRead:
    """Собрать и сохранить черновик домашнего рациона."""
    async with database.session() as session:
        try:
            recipe = await build_and_save_recipe(
                session,
                user_id=current_user.id,
                patient_id=payload.patient_id,
                name=payload.name,
                items=payload.items,
                meals_per_day=payload.meals_per_day,
                cooking_loss=payload.cooking_loss,
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        items = await get_recipe_item_rows(session, recipe.id)
        result = _recipe_read(recipe, items)

    logger.info(
        "Nutrition: пользователь {} создал рецепт {} для питомца {}",
        current_user.id,
        recipe.id,
        recipe.patient_id,
    )
    return result


@router.get("/recipes", response_model=RecipeList)
async def list_recipes_endpoint(
    patient_id: Annotated[int, Query(ge=1)],
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RecipeList:
    """Список домашних рационов питомца, новые записи первыми."""
    async with database.session() as session:
        try:
            recipes, total = await list_patient_recipes(
                session,
                user_id=current_user.id,
                patient_id=patient_id,
                limit=limit,
                offset=offset,
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc

        result = RecipeList(
            items=[
                _recipe_read(
                    recipe,
                    await get_recipe_item_rows(session, recipe.id),
                )
                for recipe in recipes
            ],
            total=total,
            limit=limit,
            offset=offset,
        )

    return result


@router.get("/recipes/{recipe_id}", response_model=RecipeRead)
async def read_recipe_endpoint(
    recipe_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> RecipeRead:
    """Вернуть рецепт пользователя с позициями."""
    async with database.session() as session:
        recipe = await get_recipe_or_none(
            session,
            user_id=current_user.id,
            recipe_id=recipe_id,
        )
        if recipe is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_RECIPE_NOT_FOUND,
            )
        items = await get_recipe_item_rows(session, recipe.id)
        result = _recipe_read(recipe, items)

    return result


@router.patch("/recipes/{recipe_id}", response_model=RecipeRead)
async def update_recipe_endpoint(
    recipe_id: int,
    payload: RecipePatch,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> RecipeRead:
    """Изменить черновик/рацион на правках и пересчитать итоги."""
    changes = payload.model_dump(exclude_unset=True)
    if "items" in changes and payload.items is not None:
        changes["items"] = payload.items
    _reject_null_fields(
        changes,
        frozenset({"name", "items", "meals_per_day", "cooking_loss"}),
    )

    async with database.session() as session:
        try:
            recipe = await update_recipe(
                session,
                user_id=current_user.id,
                recipe_id=recipe_id,
                changes=changes,
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except ValueError as exc:
            code = str(exc)
            http_status = (
                status.HTTP_409_CONFLICT
                if code in {"recipe_approved_immutable", "recipe_not_editable"}
                else 422
            )
            raise HTTPException(status_code=http_status, detail=code) from exc

        items = await get_recipe_item_rows(session, recipe.id)
        result = _recipe_read(recipe, items)

    logger.info(
        "Nutrition: пользователь {} обновил рецепт {}",
        current_user.id,
        recipe_id,
    )
    return result


@router.post(
    "/recipes/{recipe_id}/submit",
    response_model=ReviewRead,
    status_code=status.HTTP_201_CREATED,
)
async def submit_recipe_endpoint(
    recipe_id: int,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> ReviewRead:
    """Отправить рецепт на клиническое ревью (идемпотентно)."""
    async with database.session() as session:
        recipe = await get_recipe_or_none(
            session,
            user_id=current_user.id,
            recipe_id=recipe_id,
        )
        if recipe is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_RECIPE_NOT_FOUND,
            )
        existing = await get_pending_review_for_recipe(session, recipe.id)
        try:
            review = await submit_recipe(
                session,
                user_id=current_user.id,
                recipe_id=recipe_id,
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_RECIPE_NOT_FOUND,
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        result = ReviewRead.model_validate(review)

    if existing is not None:
        response.status_code = status.HTTP_200_OK

    logger.info(
        "Nutrition: пользователь {} отправил рецепт {} на ревью (review {})",
        current_user.id,
        recipe_id,
        review.id,
    )
    return result


@router.post("/recipes/{recipe_id}/activate", response_model=RecipeRead)
async def activate_recipe_endpoint(
    recipe_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> RecipeRead:
    """Активировать одобренный рецепт; предыдущий активный архивируется."""
    async with database.session() as session:
        try:
            recipe = await activate_recipe(
                session,
                user_id=current_user.id,
                recipe_id=recipe_id,
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_RECIPE_NOT_FOUND,
            ) from exc
        except ReviewRequiredError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=exc.code,
            ) from exc
        except ValueError as exc:
            code = str(exc)
            http_status = (
                status.HTTP_409_CONFLICT
                if code == "nutrient_data_incomplete"
                else 422
            )
            raise HTTPException(status_code=http_status, detail=code) from exc

        items = await get_recipe_item_rows(session, recipe.id)
        result = _recipe_read(recipe, items)

    logger.info(
        "Nutrition: пользователь {} активировал рецепт {}",
        current_user.id,
        recipe_id,
    )
    return result


@router.get("/recipes/{recipe_id}/reviews", response_model=ReviewList)
async def list_recipe_reviews_endpoint(
    recipe_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> ReviewList:
    """История клинического ревью рецепта глазами владельца."""
    async with database.session() as session:
        recipe = await get_recipe_or_none(
            session,
            user_id=current_user.id,
            recipe_id=recipe_id,
        )
        if recipe is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_RECIPE_NOT_FOUND,
            )
        reviews = await get_recipe_reviews(session, current_user.id, recipe_id)

    return ReviewList(
        items=[ReviewRead.model_validate(review) for review in reviews],
        total=len(reviews),
    )


@router.get(
    "/reviews/queue",
    response_model=ReviewList,
)
async def list_review_queue(
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ReviewList:
    """Очередь ``pending``-ревью; доступна только роли ревьюера."""
    if not current_user.is_nutrition_reviewer:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_REVIEWER_REQUIRED,
        )

    async with database.session() as session:
        reviews, total = await list_pending_reviews(
            session,
            limit=limit,
            offset=offset,
        )

    return ReviewList(
        items=[ReviewRead.model_validate(review) for review in reviews],
        total=total,
    )


@router.post(
    "/reviews/{review_id}/decide",
    response_model=ReviewRead,
)
async def decide_review_endpoint(
    review_id: int,
    payload: ReviewDecision,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> ReviewRead:
    """Закрыть ревью решением ревьюера (approve/changes/reject)."""
    if not current_user.is_nutrition_reviewer:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_REVIEWER_REQUIRED,
        )

    async with database.session() as session:
        try:
            review = await decide_review(
                session,
                reviewer_id=current_user.id,
                review_id=review_id,
                decision=payload.decision,
                comment=payload.comment,
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_REVIEW_NOT_FOUND,
            ) from exc
        except ReviewDecisionError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=exc.code,
            ) from exc
        except PermissionError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=_REVIEWER_REQUIRED,
            ) from exc
        except ValueError as exc:
            status_code = (
                status.HTTP_403_FORBIDDEN
                if str(exc) == "self_review_forbidden"
                else 422
            )
            raise HTTPException(
                status_code=status_code,
                detail=str(exc),
            ) from exc

        result = ReviewRead.model_validate(review)

    record_vet_review(review.status)
    if review.recipe_id is not None:
        record_recipe(review.status)

    logger.info(
        "Nutrition: ревьюер {} закрыл ревью {} статусом {}",
        current_user.id,
        review_id,
        review.status,
    )
    return result


@router.get(
    "/reviews/{review_id}/context",
    response_model=ReviewContextRead,
)
async def read_review_context_endpoint(
    review_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> ReviewContextRead:
    """Полный контекст ревью (питомец, профиль, план или рецепт, история).

    Доступен только роли ревьюера и не ограничен владельцем заявки: решение
    принимает нутрициолог. Контакты и email владельца не раскрываются.
    """
    if not current_user.is_nutrition_reviewer:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_REVIEWER_REQUIRED,
        )

    async with database.session() as session:
        review = await get_review_by_id(session, review_id)
        if review is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=_REVIEW_NOT_FOUND,
            )

        if review.plan_id is not None:
            history_rows = await list_reviews_for_plan(session, review.plan_id)
        elif review.recipe_id is not None:
            history_rows = await list_reviews_for_recipe(session, review.recipe_id)
        else:
            history_rows = []

        patient = await get_patient_by_id(session, review.patient_id)
        if patient is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Питомец не найден",
            )

        profile = await get_profile_by_patient_id(session, review.patient_id)

        plan_read: ReviewContextPlanRead | None = None
        if review.plan_id is not None:
            plan = await get_plan_by_id(session, review.plan_id)
            if plan is not None:
                plan_items = await get_plan_items_with_foods(session, plan.id)
                plan_read = _review_context_plan(plan, plan_items)

        recipe_read: ReviewContextRecipeRead | None = None
        if review.recipe_id is not None:
            recipe = await get_recipe_by_id(session, review.recipe_id)
            if recipe is not None:
                recipe_items = await get_recipe_items_with_ingredients(
                    session,
                    recipe.id,
                )
                recipe_read = _review_context_recipe(recipe, recipe_items)

        result = ReviewContextRead(
            review=ReviewRead.model_validate(review),
            history=[
                ReviewHistoryItemRead.model_validate(item)
                for item in history_rows
            ],
            patient=_review_context_patient(patient),
            profile=(
                _review_context_profile(profile) if profile is not None else None
            ),
            plan=plan_read,
            recipe=recipe_read,
        )

    logger.info(
        "Nutrition: ревьюер {} открыл контекст ревью {}",
        current_user.id,
        review_id,
    )
    return result


# --- Дневник, вес/BCS и отчёт врачу (T-211) ---------------------------------


@router.post(
    "/logs",
    response_model=FeedingLogRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_feeding_log_endpoint(
    payload: FeedingLogCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> FeedingLogRead:
    """Добавить запись дневника; калории пересчитывает сервер."""
    async with database.session() as session:
        try:
            log = await create_feeding_log(session, current_user.id, payload)
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Питомец не найден",
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        result = FeedingLogRead.model_validate(log)

    record_feeding_log()
    logger.info(
        "Nutrition: пользователь {} добавил запись дневника для питомца {}",
        current_user.id,
        payload.patient_id,
    )
    return result


@router.get("/logs", response_model=DiaryList)
async def list_feeding_logs_endpoint(
    patient_id: Annotated[int, Query(ge=1)],
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: Annotated[datetime | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DiaryList:
    """Дневник кормления питомца за период, новые записи первыми."""
    period_from, period_to = _resolve_period(from_, to)

    async with database.session() as session:
        try:
            logs, total = await list_feeding_logs(
                session,
                current_user.id,
                patient_id,
                from_=period_from,
                to=period_to,
                limit=limit,
                offset=offset,
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Питомец не найден",
            ) from exc

    return DiaryList(
        items=[FeedingLogRead.model_validate(log) for log in logs],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.delete(
    "/logs/{log_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_feeding_log_endpoint(
    log_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> Response:
    """Удалить запись дневника кормления (чужой id — ``404``)."""
    async with database.session() as session:
        deleted = await delete_feeding_log(session, current_user.id, log_id)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Запись дневника не найдена",
        )

    logger.info(
        "Nutrition: пользователь {} удалил запись дневника {}",
        current_user.id,
        log_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/weights",
    response_model=WeightLogRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_weight_log_endpoint(
    payload: WeightLogCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> WeightLogRead:
    """Добавить измерение веса и BCS."""
    async with database.session() as session:
        try:
            log = await create_weight_log(session, current_user.id, payload)
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Питомец не найден",
            ) from exc

        result = WeightLogRead.model_validate(log)

    record_weight_entry()
    logger.info(
        "Nutrition: пользователь {} добавил вес для питомца {}",
        current_user.id,
        payload.patient_id,
    )
    return result


@router.get("/weights", response_model=WeightList)
async def list_weight_logs_endpoint(
    patient_id: Annotated[int, Query(ge=1)],
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: Annotated[datetime | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> WeightList:
    """Динамика веса/BCS питомца за период, новые записи первыми."""
    period_from, period_to = _resolve_period(from_, to)

    async with database.session() as session:
        try:
            logs, total = await list_weight_logs(
                session,
                current_user.id,
                patient_id,
                from_=period_from,
                to=period_to,
                limit=limit,
                offset=offset,
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Питомец не найден",
            ) from exc

    return WeightList(
        items=[WeightLogRead.model_validate(log) for log in logs],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.delete(
    "/weights/{weight_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_weight_log_endpoint(
    weight_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> Response:
    """Удалить измерение веса и BCS (чужой id — ``404``)."""
    async with database.session() as session:
        deleted = await delete_weight_log(session, current_user.id, weight_id)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Измерение веса не найдено",
        )

    logger.info(
        "Nutrition: пользователь {} удалил измерение веса {}",
        current_user.id,
        weight_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/report/{patient_id}", response_model=VetReportRead)
async def read_vet_report_endpoint(
    patient_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: Annotated[datetime | None, Query()] = None,
) -> VetReportRead:
    """Markdown-отчёт для ветеринарного врача по питомцу."""
    period_from, period_to = _resolve_period(from_, to)
    generated_at = datetime.now(UTC)

    async with database.session() as session:
        try:
            markdown = await build_vet_report(
                session,
                current_user.id,
                patient_id,
                from_=period_from,
                to=period_to,
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Питомец не найден",
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    logger.info(
        "Nutrition: пользователь {} сформировал отчёт для питомца {}",
        current_user.id,
        patient_id,
    )
    return VetReportRead(
        patient_id=patient_id,
        markdown=markdown,
        generated_at=generated_at,
    )
