"""Pydantic-контракты API питания (Design v2 §6, §10; T-196).

Схемы только описывают вход/выход HTTP-слоя. Доменные расчёты и проверки
безопасности живут в ``energy`` / ``requirements`` / ``safety`` и вызываются
через ``repository``. Входные модели запрещают лишние поля (``extra="forbid"``)
и нормализуют строки: обрезают пробелы, пустые необязательные тексты
превращают в ``None``.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.nutrition.requirements import condition_codes

ActivityLevel = Literal["low", "moderate", "high", "working"]
DietType = Literal["commercial", "mixed", "home_cooked", "raw", "unknown"]
FoodSpecies = Literal["dog", "cat", "both"]
FoodLifeStage = Literal["puppy", "kitten", "adult", "senior", "all"]
FoodForm = Literal["dry", "wet", "semi_moist", "treat", "complementary"]
FoodSource = Literal["manual", "label_photo", "curated"]
FoodSourceRead = Literal[
    "manual",
    "label_photo",
    "curated",
    "catalog",
    "open_pet_food_facts",
]
PlanStatus = Literal["draft", "active", "archived"]
PlanRole = Literal["main", "treat", "supplement"]
RecipeStatus = Literal[
    "draft",
    "submitted",
    "approved",
    "changes_requested",
    "rejected",
    "archived",
]
RecipeItemState = Literal["raw", "cooked"]
ReviewStatus = Literal["pending", "approved", "changes_requested", "rejected"]
ReviewDecisionValue = Literal["approved", "changes_requested", "rejected"]

#: Ключи гарантированного анализа, которые принимает API (Design v2 §6.2).
GUARANTEED_ANALYSIS_KEYS: frozenset[str] = frozenset(
    {
        "protein",
        "fat",
        "fiber",
        "ash",
        "moisture",
        "calcium",
        "phosphorus",
        "kcal_me_per_kg",
    }
)

#: Поля профиля, которые нельзя сбросить в ``None`` через PATCH.
PROFILE_REQUIRED_FIELDS: frozenset[str] = frozenset(
    {"neutered", "activity_level", "diet_type", "medical_conditions"}
)

#: Поля корма, которые нельзя сбросить в ``None`` через PATCH.
FOOD_REQUIRED_FIELDS: frozenset[str] = frozenset(
    {
        "brand",
        "product_name",
        "species",
        "life_stage",
        "form",
        "guaranteed_analysis",
        "source",
    }
)

#: Формат времени приёма пищи в графике плана.
_TIME_PATTERN = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def _strip_required(value: str) -> str:
    """Обрезать обязательную строку и отклонить пустую."""
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("поле не может быть пустым")
    return cleaned


def _strip_optional(value: str | None) -> str | None:
    """Обрезать необязательную строку; пустая строка превращается в ``None``."""
    if value is None:
        return None
    return value.strip() or None


def _validate_birth_date(value: date | None) -> date | None:
    """Дата рождения не может быть в будущем."""
    if value is not None and value > date.today():
        raise ValueError("дата рождения не может быть в будущем")
    return value


def _validate_conditions(value: list[str]) -> list[str]:
    """Проверить коды состояний по справочнику домена.

    Raises:
        ValueError: неизвестный или пустой код (FastAPI вернёт 422).
    """
    known = set(condition_codes())
    cleaned: list[str] = []
    for raw in value:
        code = raw.strip()
        if code not in known:
            raise ValueError(f"неизвестный код состояния: {raw!r}")
        if code not in cleaned:
            cleaned.append(code)
    return cleaned


def _validate_analysis(
    value: dict[str, float | None],
) -> dict[str, float | None]:
    """Разрешить только известные ключи гарантированного анализа."""
    unknown = set(value) - GUARANTEED_ANALYSIS_KEYS
    if unknown:
        raise ValueError(f"неизвестные показатели анализа: {', '.join(sorted(unknown))}")
    return value


class NutritionProfileUpsert(BaseModel):
    """Тело ``PUT /v1/nutrition/profiles/{patient_id}`` (создать/заменить)."""

    model_config = ConfigDict(extra="forbid")

    neutered: bool = False
    activity_level: ActivityLevel = "moderate"
    bcs: int | None = Field(default=None, ge=1, le=9)
    mcs: int | None = Field(default=None, ge=0, le=3)
    target_weight_kg: float | None = Field(default=None, gt=0, lt=200)
    current_food_id: int | None = Field(default=None, ge=1)
    diet_type: DietType = "unknown"
    food_allergies: str | None = Field(default=None, max_length=1000)
    medical_conditions: list[str] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("food_allergies", "notes")
    @classmethod
    def _clean_optional_text(cls, value: str | None) -> str | None:
        return _strip_optional(value)

    @field_validator("medical_conditions")
    @classmethod
    def _check_conditions(cls, value: list[str]) -> list[str]:
        return _validate_conditions(value)


class NutritionProfilePatch(BaseModel):
    """Тело ``PATCH /v1/nutrition/profiles/{patient_id}``.

    Отсутствующие поля не меняются (``exclude_unset``), явный ``null`` очищает
    необязательное поле. Обязательные поля профиля проверяются в API.
    """

    model_config = ConfigDict(extra="forbid")

    neutered: bool | None = None
    activity_level: ActivityLevel | None = None
    bcs: int | None = Field(default=None, ge=1, le=9)
    mcs: int | None = Field(default=None, ge=0, le=3)
    target_weight_kg: float | None = Field(default=None, gt=0, lt=200)
    current_food_id: int | None = Field(default=None, ge=1)
    diet_type: DietType | None = None
    food_allergies: str | None = Field(default=None, max_length=1000)
    medical_conditions: list[str] | None = None
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("food_allergies", "notes")
    @classmethod
    def _clean_optional_text(cls, value: str | None) -> str | None:
        return _strip_optional(value)

    @field_validator("medical_conditions")
    @classmethod
    def _check_conditions(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _validate_conditions(value)


class NutritionProfileRead(BaseModel):
    """Профиль питания в ответах API (без ``user_id``)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    patient_id: int
    neutered: bool
    activity_level: ActivityLevel
    bcs: int | None
    mcs: int | None
    target_weight_kg: float | None
    current_food_id: int | None
    diet_type: DietType
    food_allergies: str | None
    medical_conditions: list[str]
    notes: str | None
    created_at: datetime
    updated_at: datetime


class FoodCreate(BaseModel):
    """Тело ``POST /v1/nutrition/foods``.

    Пользователь не может создать запись каталога: ``source`` ограничен
    ``manual`` / ``label_photo`` / ``curated``.
    """

    model_config = ConfigDict(extra="forbid")

    brand: str = Field(min_length=1, max_length=120)
    product_name: str = Field(min_length=1, max_length=200)
    species: FoodSpecies
    life_stage: FoodLifeStage
    form: FoodForm
    is_complete: bool | None = None
    guaranteed_analysis: dict[str, float | None] = Field(default_factory=dict)
    kcal_me_per_kg: float | None = Field(default=None, gt=0)
    ingredients: str | None = Field(default=None, max_length=4000)
    aafco_statement: str | None = Field(default=None, max_length=1000)
    source: FoodSource = "manual"
    confidence: float | None = Field(default=None, ge=0, le=1)

    @field_validator("brand", "product_name")
    @classmethod
    def _strip_required_text(cls, value: str) -> str:
        return _strip_required(value)

    @field_validator("ingredients", "aafco_statement")
    @classmethod
    def _clean_optional_text(cls, value: str | None) -> str | None:
        return _strip_optional(value)

    @field_validator("guaranteed_analysis")
    @classmethod
    def _check_analysis(cls, value: dict[str, float | None]) -> dict[str, float | None]:
        return _validate_analysis(value)


class FoodPatch(BaseModel):
    """Тело ``PATCH /v1/nutrition/foods/{food_id}`` (PATCH-семантика)."""

    model_config = ConfigDict(extra="forbid")

    brand: str | None = Field(default=None, min_length=1, max_length=120)
    product_name: str | None = Field(default=None, min_length=1, max_length=200)
    species: FoodSpecies | None = None
    life_stage: FoodLifeStage | None = None
    form: FoodForm | None = None
    is_complete: bool | None = None
    guaranteed_analysis: dict[str, float | None] | None = None
    kcal_me_per_kg: float | None = Field(default=None, gt=0)
    ingredients: str | None = Field(default=None, max_length=4000)
    aafco_statement: str | None = Field(default=None, max_length=1000)
    source: FoodSource | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)

    @field_validator("brand", "product_name")
    @classmethod
    def _strip_optional_required_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _strip_required(value)

    @field_validator("ingredients", "aafco_statement")
    @classmethod
    def _clean_optional_text(cls, value: str | None) -> str | None:
        return _strip_optional(value)

    @field_validator("guaranteed_analysis")
    @classmethod
    def _check_analysis(
        cls, value: dict[str, float | None] | None
    ) -> dict[str, float | None] | None:
        if value is None:
            return None
        return _validate_analysis(value)


class FoodRead(BaseModel):
    """Корм в ответах API, включая provenance (Design v2 §4.7)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    brand: str
    product_name: str
    species: FoodSpecies
    life_stage: FoodLifeStage
    form: FoodForm
    is_complete: bool | None
    guaranteed_analysis: dict[str, float | None]
    kcal_me_per_kg: float | None
    ingredients: str | None
    aafco_statement: str | None
    source: FoodSourceRead
    source_id: str | None
    source_url: str | None
    license: str | None
    last_verified_at: datetime | None
    confidence: float | None
    created_at: datetime


class FoodList(BaseModel):
    """Страница списка кормов."""

    items: list[FoodRead]
    total: int
    limit: int
    offset: int


class EnergyPreviewRequest(BaseModel):
    """Тело ``POST /v1/nutrition/energy/preview`` (без сохранения)."""

    model_config = ConfigDict(extra="forbid")

    patient_id: int | None = Field(default=None, ge=1)
    species: Literal["dog", "cat"]
    weight_kg: float = Field(gt=0, lt=200)
    birth_date: date | None = None
    neutered: bool = False
    activity_level: ActivityLevel = "moderate"
    bcs: int | None = Field(default=None, ge=1, le=9)
    target_weight_kg: float | None = Field(default=None, gt=0, lt=200)
    conditions: list[str] = Field(default_factory=list)
    pregnant: bool = False
    lactating: bool = False
    litter_size: int | None = Field(default=None, ge=1)

    @field_validator("birth_date")
    @classmethod
    def _check_birth_date(cls, value: date | None) -> date | None:
        return _validate_birth_date(value)

    @field_validator("conditions")
    @classmethod
    def _check_conditions(cls, value: list[str]) -> list[str]:
        return _validate_conditions(value)


class EnergyPreviewRead(BaseModel):
    """Результат детерминированного расчёта энергии и воды."""

    rer_kcal: float
    mer_kcal: float
    mer_factor: float
    kcal_min: float
    kcal_max: float
    water_ml_min: float
    water_ml_max: float
    target_weight_kg: float | None
    warnings: list[str]


class MessageRead(BaseModel):
    """Короткое сообщение об успехе."""

    message: str


class ErrorRead(BaseModel):
    """Ошибка в едином формате FastAPI."""

    detail: str


class PlanCreate(BaseModel):
    """Тело ``POST /v1/nutrition/plans``: собрать и сохранить черновик."""

    model_config = ConfigDict(extra="forbid")

    patient_id: int = Field(ge=1)
    food_id: int = Field(ge=1)
    meals_per_day: int = Field(default=2, ge=1, le=6)
    schedule: list[str] | None = None

    @field_validator("schedule")
    @classmethod
    def _check_schedule_times(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned: list[str] = []
        for item in value:
            time_value = item.strip()
            if not _TIME_PATTERN.match(time_value):
                raise ValueError("время приёма должно быть в формате HH:MM")
            cleaned.append(time_value)
        return cleaned

    @model_validator(mode="after")
    def _check_schedule_length(self) -> PlanCreate:
        if self.schedule is not None and len(self.schedule) != self.meals_per_day:
            raise ValueError("длина schedule должна совпадать с meals_per_day")
        return self


class PlanItemRead(BaseModel):
    """Позиция плана в ответах API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    food_id: int
    role: PlanRole
    grams_per_day: float
    kcal_per_day: float
    meals_per_day: int
    schedule: list[str]
    notes: str | None


class PlanRead(BaseModel):
    """План кормления с энергией, флагами и позициями."""

    id: int
    patient_id: int
    version: int
    status: PlanStatus
    rer_kcal: float
    mer_kcal: float
    mer_factor: float
    kcal_target_min: float
    kcal_target_max: float
    water_ml_min: float
    water_ml_max: float
    bcs: int | None
    target_weight_kg: float | None
    vet_review_required: bool
    safety_flags: list[str]
    explanation: str
    sources: list[str]
    created_at: datetime
    valid_until: datetime | None
    items: list[PlanItemRead]


class PlanList(BaseModel):
    """Страница списка планов."""

    items: list[PlanRead]
    total: int
    limit: int
    offset: int


class RecipeItemInput(BaseModel):
    """Ингредиент, который пользователь добавляет в рецепт.

    ``grams`` — масса на весь рецепт в граммах, ``state`` — сырое/варёное
    состояние (влияет только на предупреждения, не на пересчёт).
    """

    model_config = ConfigDict(extra="forbid")

    ingredient_id: int = Field(ge=1)
    grams: float = Field(gt=0, le=100000)
    state: RecipeItemState = "raw"
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note")
    @classmethod
    def _clean_note(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class RecipeCreate(BaseModel):
    """Тело ``POST /v1/nutrition/recipes``: черновик домашнего рациона."""

    model_config = ConfigDict(extra="forbid")

    patient_id: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=200)
    items: list[RecipeItemInput] = Field(min_length=1)
    meals_per_day: int = Field(default=2, ge=1, le=6)
    cooking_loss: float = Field(default=0.0, ge=0, le=0.5)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        return _strip_required(value)


class RecipePatch(BaseModel):
    """Тело ``PATCH /v1/nutrition/recipes/{recipe_id}``.

    Менять можно только черновик и рацион, возвращённый на правки. Полный
    набор ингредиентов заменяет прежний состав; частичный merge не делается,
    чтобы суммы и adequacy всегда соответствовали сохранённому рецепту.
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    items: list[RecipeItemInput] | None = Field(default=None, min_length=1)
    meals_per_day: int | None = Field(default=None, ge=1, le=6)
    cooking_loss: float | None = Field(default=None, ge=0, le=0.5)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _strip_required(value)


class RecipeItemRead(BaseModel):
    """Позиция рецепта в ответах API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    ingredient_id: int
    grams: float
    state: RecipeItemState
    note: str | None


class RecipeRead(BaseModel):
    """Рецепт с итогами, adequacy и позициями."""

    id: int
    patient_id: int
    name: str
    status: RecipeStatus
    is_active: bool
    total_kcal: float
    total_grams: float
    nutrients: dict[str, Any]
    adequacy: dict[str, Any]
    kcal_per_day: float | None
    grams_per_day: float | None
    meals_per_day: int
    cooking_loss: float
    rules_version: str | None
    reviewer_id: int | None
    reviewed_at: datetime | None
    review_comment: str | None
    created_at: datetime
    updated_at: datetime
    items: list[RecipeItemRead]


class RecipeList(BaseModel):
    """Страница списка домашних рационов."""

    items: list[RecipeRead]
    total: int
    limit: int
    offset: int


class ReviewCreate(BaseModel):
    """Тело ``POST /v1/nutrition/plans/{plan_id}/review``.

    ``plan_id`` дублирует путь для клиентов, которые формируют тело заранее;
    при расхождении API возвращает ``422``.
    """

    model_config = ConfigDict(extra="forbid")

    plan_id: int = Field(ge=1)


class ReviewRead(BaseModel):
    """Запись клинического ревью в ответах API (без владельца).

    ``plan_id`` и ``recipe_id`` взаимоисключающие: для плана заполнен первый,
    для домашнего рациона — второй.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    plan_id: int | None
    recipe_id: int | None
    patient_id: int
    status: ReviewStatus
    comment: str | None
    reviewer_id: int | None
    rules_version: str
    created_at: datetime
    resolved_at: datetime | None


class ReviewDecision(BaseModel):
    """Тело ``POST /v1/nutrition/reviews/{review_id}/decide``."""

    model_config = ConfigDict(extra="forbid")

    decision: ReviewDecisionValue
    comment: str | None = Field(default=None, max_length=2000)

    @field_validator("comment")
    @classmethod
    def _clean_comment(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class ReviewList(BaseModel):
    """Страница очереди или истории ревью."""

    items: list[ReviewRead]
    total: int


class ReviewHistoryItemRead(BaseModel):
    """Краткая запись истории ревью для контекста ревьюера."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    status: ReviewStatus
    comment: str | None
    reviewer_id: int | None
    created_at: datetime
    resolved_at: datetime | None


class ReviewContextPatientRead(BaseModel):
    """Карточка питомца в контексте ревью (без контактов владельца)."""

    id: int
    name: str
    species: Literal["dog", "cat"]
    breed: str | None
    birth_date: date | None
    weight: float | None
    known_allergies: str | None
    chronic_conditions: str | None


class ReviewContextProfileRead(BaseModel):
    """Профиль питания питомца в контексте ревью."""

    neutered: bool
    activity_level: ActivityLevel
    bcs: int | None
    mcs: int | None
    target_weight_kg: float | None
    diet_type: DietType
    food_allergies: str | None
    medical_conditions: list[str]
    notes: str | None
    current_food_id: int | None


class ReviewContextPlanItemRead(BaseModel):
    """Позиция плана с названием корма для контекста ревью."""

    food_id: int
    food_brand: str
    food_name: str
    role: PlanRole
    grams_per_day: float
    kcal_per_day: float
    meals_per_day: int
    schedule: list[str]
    notes: str | None


class ReviewContextPlanRead(BaseModel):
    """План кормления в контексте ревью."""

    id: int
    patient_id: int
    version: int
    status: PlanStatus
    rer_kcal: float
    mer_kcal: float
    mer_factor: float
    kcal_target_min: float
    kcal_target_max: float
    water_ml_min: float
    water_ml_max: float
    bcs: int | None
    target_weight_kg: float | None
    vet_review_required: bool
    safety_flags: list[str]
    explanation: str
    sources: list[str]
    rules_version: str | None
    created_at: datetime
    valid_until: datetime | None
    items: list[ReviewContextPlanItemRead]


class ReviewContextRecipeItemRead(BaseModel):
    """Позиция рецепта с названием ингредиента для контекста ревью."""

    ingredient_id: int
    ingredient_name_ru: str
    ingredient_name_en: str
    grams: float
    state: RecipeItemState
    note: str | None


class ReviewContextRecipeRead(BaseModel):
    """Домашний рацион в контексте ревью."""

    id: int
    patient_id: int
    name: str
    status: RecipeStatus
    is_active: bool
    total_kcal: float
    total_grams: float
    nutrients: dict[str, Any]
    adequacy: dict[str, Any]
    kcal_per_day: float | None
    grams_per_day: float | None
    meals_per_day: int
    cooking_loss: float
    rules_version: str | None
    reviewer_id: int | None
    reviewed_at: datetime | None
    review_comment: str | None
    created_at: datetime
    updated_at: datetime
    items: list[ReviewContextRecipeItemRead]


class ReviewContextRead(BaseModel):
    """Полный контекст ревью для ветеринара-нутрициолога."""

    review: ReviewRead
    history: list[ReviewHistoryItemRead]
    patient: ReviewContextPatientRead
    profile: ReviewContextProfileRead | None
    plan: ReviewContextPlanRead | None
    recipe: ReviewContextRecipeRead | None


# --- Фото этикетки и ингредиенты (T-202) ------------------------------------

FoodAnalysisStatus = Literal[
    "pending",
    "processing",
    "needs_review",
    "done",
    "failed",
]
IngredientSpecies = Literal["dog", "cat", "both"]
IngredientBasis = Literal["per_100g_raw", "per_100g_cooked", "per_100g_dry"]


class FoodAnalysisRead(BaseModel):
    """Статус и результат анализа этикетки (без приватного пути к фото)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    status: FoodAnalysisStatus
    parsed: dict[str, Any]
    confidence: float | None
    warnings: list[str]
    ocr_text: str | None
    error: str | None
    created_at: datetime
    processed_at: datetime | None


class FoodAnalysisConfirm(BaseModel):
    """Тело ``POST /v1/nutrition/analyses/{id}/confirm``.

    Пользователь проверяет и при необходимости исправляет поля, после чего
    создаётся его собственный корм с ``source=label_photo``.
    """

    model_config = ConfigDict(extra="forbid")

    brand: str = Field(min_length=1, max_length=120)
    product_name: str = Field(min_length=1, max_length=200)
    species: FoodSpecies
    life_stage: FoodLifeStage
    form: FoodForm
    is_complete: bool | None = None
    guaranteed_analysis: dict[str, float | None] = Field(default_factory=dict)
    kcal_me_per_kg: float | None = Field(default=None, gt=0)
    ingredients: str | None = Field(default=None, max_length=4000)
    aafco_statement: str | None = Field(default=None, max_length=1000)
    confidence: float | None = Field(default=None, ge=0, le=1)

    @field_validator("brand", "product_name")
    @classmethod
    def _strip_required_text(cls, value: str) -> str:
        return _strip_required(value)

    @field_validator("ingredients", "aafco_statement")
    @classmethod
    def _clean_optional_text(cls, value: str | None) -> str | None:
        return _strip_optional(value)

    @field_validator("guaranteed_analysis")
    @classmethod
    def _check_analysis(cls, value: dict[str, float | None]) -> dict[str, float | None]:
        return _validate_analysis(value)


class FoodAnalysisList(BaseModel):
    """Страница истории анализов этикеток."""

    items: list[FoodAnalysisRead]
    total: int
    limit: int
    offset: int


class IngredientRead(BaseModel):
    """Ингредиент курируемой нутриентной базы (значения на 100 г)."""

    id: int
    name_ru: str
    name_en: str
    category: str
    species: IngredientSpecies
    basis: IngredientBasis
    nutrients: dict[str, float | None]
    is_supplement: bool
    confidence: float | None
    source_ref: str | None


class IngredientList(BaseModel):
    """Страница поиска ингредиентов."""

    items: list[IngredientRead]
    total: int
    limit: int
    offset: int


# --- Дневник кормления, вес/BCS и отчёт врачу (T-211) ------------------------

class FeedingLogCreate(BaseModel):
    """Тело ``POST /v1/nutrition/logs``: одна запись дневника кормления.

    Корм обязателен: калории считает сервер по ``kcal_me_per_kg`` корма, а
    ручная запись без корма позволяла бы придумывать значения. Домашний
    рацион пока логируется через ``note`` (у модели ``FeedingLog`` нет
    ``recipe_id``).
    """

    model_config = ConfigDict(extra="forbid")

    patient_id: int = Field(ge=1)
    food_id: int = Field(ge=1)
    amount_g: float = Field(gt=0, le=100000)
    eaten_at: datetime | None = None
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note")
    @classmethod
    def _clean_note(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class FeedingLogRead(BaseModel):
    """Запись дневника кормления в ответах API.

    ``kcal`` всегда пересчитан сервером по калорийности корма. Поля
    ``recipe_id`` нет: модель лога его не хранит.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    patient_id: int
    food_id: int | None
    amount_g: float
    kcal: float
    eaten_at: datetime
    note: str | None


class DiaryList(BaseModel):
    """Страница дневника кормления."""

    items: list[FeedingLogRead]
    total: int
    limit: int
    offset: int


class WeightLogCreate(BaseModel):
    """Тело ``POST /v1/nutrition/weights``: вес и, опционально, BCS."""

    model_config = ConfigDict(extra="forbid")

    patient_id: int = Field(ge=1)
    weight_kg: float = Field(gt=0, lt=200)
    bcs: int | None = Field(default=None, ge=1, le=9)
    measured_at: datetime | None = None


class WeightLogRead(BaseModel):
    """Измерение веса и BCS в ответах API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    patient_id: int
    weight_kg: float
    bcs: int | None
    measured_at: datetime


class WeightList(BaseModel):
    """Страница измерений веса."""

    items: list[WeightLogRead]
    total: int
    limit: int
    offset: int


class VetReportRead(BaseModel):
    """Markdown-отчёт для ветеринарного врача."""

    patient_id: int
    markdown: str
    generated_at: datetime
