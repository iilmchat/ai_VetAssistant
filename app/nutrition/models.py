"""ORM-модели домена питания (T-192).

Таблицы повторяют дизайн ``Design_v2_Nutrition.md`` §6: профиль питомца,
корма, анализы этикеток, планы кормления, их позиции, дневник кормлений и
вес. Все пользовательские данные изолированы через ``user_id`` и удаляются
каскадно вместе с пользователем или карточкой питомца.

Строковые enum-поля объявлены как ``String`` + ``CHECK`` — как ``species``
в ``patients``: это одинаково работает в PostgreSQL 16 и SQLite и не требует
нативных ENUM-типов при локальных тестах. JSON-поля используют ``JSON`` из
SQLAlchemy (в PostgreSQL миграция создаёт ``JSONB``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

#: Допустимые уровни активности (T-192).
ACTIVITY_LEVELS: frozenset[str] = frozenset({"low", "moderate", "high", "working"})

#: Допустимые типы рациона.
DIET_TYPES: frozenset[str] = frozenset(
    {"commercial", "mixed", "home_cooked", "raw", "unknown"}
)

#: Допустимые виды животных для корма.
FOOD_SPECIES: frozenset[str] = frozenset({"dog", "cat", "both"})

#: Допустимые возрастные стадии корма.
FOOD_LIFE_STAGES: frozenset[str] = frozenset(
    {"puppy", "kitten", "adult", "senior", "all"}
)

#: Допустимые формы выпуска корма.
FOOD_FORMS: frozenset[str] = frozenset(
    {"dry", "wet", "semi_moist", "treat", "complementary"}
)

#: Допустимые источники корма.
FOOD_SOURCES: frozenset[str] = frozenset({"manual", "label_photo", "curated"})

#: Допустимые статусы анализа этикетки.
ANALYSIS_STATUSES: frozenset[str] = frozenset(
    {"pending", "processing", "needs_review", "done", "failed"}
)

#: Допустимые статусы плана кормления.
PLAN_STATUSES: frozenset[str] = frozenset({"draft", "active", "archived"})

#: Допустимые роли позиции плана.
PLAN_ITEM_ROLES: frozenset[str] = frozenset({"main", "treat", "supplement"})

#: Допустимые статусы домашнего рациона (T-218).
RECIPE_STATUSES: frozenset[str] = frozenset(
    {"draft", "submitted", "approved", "changes_requested", "rejected", "archived"}
)

#: Допустимые состояния ингредиента рецепта.
RECIPE_ITEM_STATES: frozenset[str] = frozenset({"raw", "cooked"})

#: Значения ``Numeric``, используемые в моделях.
_MONEY = Numeric(8, 2)


def _utcnow() -> datetime:
    """Текущее время в UTC (единый источник для ``default``)."""
    return datetime.now(UTC)


class Food(Base):
    """Корм: пользовательский или курируемый справочный (T-192).

    ``user_id`` равен ``NULL`` для курируемых кормов: они видны всем, но не
    принадлежат пользователю. Удаление пользователя не трогает справочник.
    """

    __tablename__ = "foods"
    __table_args__ = (
        CheckConstraint(
            "species IN ('dog', 'cat', 'both')",
            name="ck_foods_species",
        ),
        CheckConstraint(
            "life_stage IN ('puppy', 'kitten', 'adult', 'senior', 'all')",
            name="ck_foods_life_stage",
        ),
        CheckConstraint(
            "form IN ('dry', 'wet', 'semi_moist', 'treat', 'complementary')",
            name="ck_foods_form",
        ),
        CheckConstraint(
            "source IN ('manual', 'label_photo', 'curated', "
            "'catalog', 'open_pet_food_facts')",
            name="ck_foods_source",
        ),
        CheckConstraint(
            "kcal_me_per_kg IS NULL OR kcal_me_per_kg > 0",
            name="ck_foods_kcal_me_positive",
        ),
        CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="ck_foods_confidence_range",
        ),
        Index("ix_foods_user_created", "user_id", "created_at"),
        Index("ix_foods_brand", "brand"),
        Index("ix_foods_species_life_stage", "species", "life_stage"),
        UniqueConstraint(
            "source",
            "source_id",
            name="uq_foods_source_source_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    brand: Mapped[str] = mapped_column(String(120), nullable=False)
    product_name: Mapped[str] = mapped_column(String(200), nullable=False)
    species: Mapped[str] = mapped_column(String(16), nullable=False)
    life_stage: Mapped[str] = mapped_column(String(16), nullable=False)
    form: Mapped[str] = mapped_column(String(16), nullable=False)
    is_complete: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    guaranteed_analysis: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )
    kcal_me_per_kg: Mapped[Decimal | None] = mapped_column(
        _MONEY,
        nullable=True,
    )
    ingredients: Mapped[str | None] = mapped_column(Text, nullable=True)
    aafco_statement: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(
        String(32),
        default="manual",
        nullable=False,
    )
    source_id: Mapped[str | None] = mapped_column(
        String(200),
        index=True,
        nullable=True,
    )
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    license: Mapped[str | None] = mapped_column(String(50), nullable=True)
    last_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    confidence: Mapped[Decimal | None] = mapped_column(
        Numeric(3, 2),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        nullable=False,
    )


class NutritionProfile(Base):
    """Профиль питания питомца: один на карточку (T-192)."""

    __tablename__ = "nutrition_profiles"
    __table_args__ = (
        CheckConstraint(
            "activity_level IN ('low', 'moderate', 'high', 'working')",
            name="ck_nutrition_profiles_activity_level",
        ),
        CheckConstraint(
            "diet_type IN ('commercial', 'mixed', 'home_cooked', 'raw', 'unknown')",
            name="ck_nutrition_profiles_diet_type",
        ),
        CheckConstraint(
            "bcs IS NULL OR bcs BETWEEN 1 AND 9",
            name="ck_nutrition_profiles_bcs_range",
        ),
        CheckConstraint(
            "mcs IS NULL OR mcs BETWEEN 0 AND 3",
            name="ck_nutrition_profiles_mcs_range",
        ),
        CheckConstraint(
            "target_weight_kg IS NULL OR target_weight_kg > 0",
            name="ck_nutrition_profiles_target_weight_positive",
        ),
        Index("ix_nutrition_profiles_user_created", "user_id", "created_at"),
        Index("ix_nutrition_profiles_patient_created", "patient_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    patient_id: Mapped[int] = mapped_column(
        ForeignKey("patients.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    neutered: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )
    activity_level: Mapped[str] = mapped_column(
        String(16),
        default="moderate",
        nullable=False,
    )
    bcs: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    mcs: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    target_weight_kg: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 2),
        nullable=True,
    )
    current_food_id: Mapped[int | None] = mapped_column(
        ForeignKey("foods.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    diet_type: Mapped[str] = mapped_column(
        String(16),
        default="unknown",
        nullable=False,
    )
    food_allergies: Mapped[str | None] = mapped_column(Text, nullable=True)
    medical_conditions: Mapped[list[str]] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        onupdate=_utcnow,
        nullable=False,
    )


class FoodAnalysis(Base):
    """Асинхронный анализ фото этикетки корма (T-192)."""

    __tablename__ = "food_analyses"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'processing', 'needs_review', 'done', 'failed')",
            name="ck_food_analyses_status",
        ),
        CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="ck_food_analyses_confidence_range",
        ),
        Index("ix_food_analyses_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    food_id: Mapped[int | None] = mapped_column(
        ForeignKey("foods.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default="pending",
        nullable=False,
    )
    image_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    image_retention_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    ocr_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    parsed: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )
    confidence: Mapped[Decimal | None] = mapped_column(
        Numeric(3, 2),
        nullable=True,
    )
    warnings: Mapped[list[str]] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        nullable=False,
    )
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


class FeedingPlan(Base):
    """Версия плана кормления питомца (T-192)."""

    __tablename__ = "feeding_plans"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'active', 'archived')",
            name="ck_feeding_plans_status",
        ),
        CheckConstraint(
            "bcs IS NULL OR bcs BETWEEN 1 AND 9",
            name="ck_feeding_plans_bcs_range",
        ),
        CheckConstraint(
            "target_weight_kg IS NULL OR target_weight_kg > 0",
            name="ck_feeding_plans_target_weight_positive",
        ),
        Index("ix_feeding_plans_user_created", "user_id", "created_at"),
        Index("ix_feeding_plans_patient_created", "patient_id", "created_at"),
        Index("ix_feeding_plans_patient_status", "patient_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    patient_id: Mapped[int] = mapped_column(
        ForeignKey("patients.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    #: Версия клинических правил, по которой собран план (T-214).
    rules_version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16),
        default="draft",
        nullable=False,
    )
    rer_kcal: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    mer_kcal: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    mer_factor: Mapped[Decimal] = mapped_column(Numeric(4, 2), nullable=False)
    kcal_target_min: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    kcal_target_max: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    water_ml_min: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    water_ml_max: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    bcs: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    target_weight_kg: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 2),
        nullable=True,
    )
    vet_review_required: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )
    safety_flags: Mapped[list[str]] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )
    explanation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    sources: Mapped[list[str]] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        nullable=False,
    )
    valid_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


class FeedingPlanItem(Base):
    """Позиция плана: корм, граммы, калории и график (T-192)."""

    __tablename__ = "feeding_plan_items"
    __table_args__ = (
        CheckConstraint(
            "role IN ('main', 'treat', 'supplement')",
            name="ck_feeding_plan_items_role",
        ),
        CheckConstraint(
            "grams_per_day > 0",
            name="ck_feeding_plan_items_grams_positive",
        ),
        CheckConstraint(
            "kcal_per_day >= 0",
            name="ck_feeding_plan_items_kcal_non_negative",
        ),
        CheckConstraint(
            "meals_per_day BETWEEN 1 AND 6",
            name="ck_feeding_plan_items_meals_range",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(
        ForeignKey("feeding_plans.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    food_id: Mapped[int] = mapped_column(
        ForeignKey("foods.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(16), default="main", nullable=False)
    grams_per_day: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    kcal_per_day: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    meals_per_day: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    schedule: Mapped[list[str]] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class FeedingLog(Base):
    """Запись дневника кормления (T-192)."""

    __tablename__ = "feeding_logs"
    __table_args__ = (
        CheckConstraint(
            "amount_g > 0",
            name="ck_feeding_logs_amount_positive",
        ),
        Index("ix_feeding_logs_user_eaten", "user_id", "eaten_at"),
        Index("ix_feeding_logs_patient_eaten", "patient_id", "eaten_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    patient_id: Mapped[int] = mapped_column(
        ForeignKey("patients.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    plan_id: Mapped[int | None] = mapped_column(
        ForeignKey("feeding_plans.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    food_id: Mapped[int | None] = mapped_column(
        ForeignKey("foods.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    amount_g: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    kcal: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    eaten_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        nullable=False,
    )
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)


class CatalogSource(Base):
    """Реестр источников каталога кормов (T-215).

    Хранит происхождение справочных данных (Open Pet Food Facts, USDA FDC,
    manual), лицензию и текст атрибуции. Для ODbL важно сохранять ссылку на
    лицензию и attribution рядом с импортированными продуктами.
    """

    __tablename__ = "catalog_sources"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    license: Mapped[str] = mapped_column(String(50), nullable=False)
    license_url: Mapped[str] = mapped_column(String(500), nullable=False)
    attribution_text: Mapped[str] = mapped_column(Text, nullable=False)
    last_sync_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    etag: Mapped[str | None] = mapped_column(String(200), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        nullable=False,
    )


def _ingredient_non_negative_checks() -> tuple[CheckConstraint, ...]:
    """CHECK «значение NULL или >= 0» для всех нутриентов ингредиента (T-216)."""
    columns = (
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
    return tuple(
        CheckConstraint(
            f"{column} IS NULL OR {column} >= 0",
            name=f"ck_ingredients_{column}_non_negative",
        )
        for column in columns
    )


class Ingredient(Base):
    """Нутриентный профиль ингредиента домашнего рациона (T-216).

    Значения хранятся на 100 г в выбранном ``basis``: сырое, варёное или
    сухое. ``source_id`` ссылается на ``catalog_sources`` (например,
    ``usda_fdc``); ``source_ref`` — идентификатор записи источника (fdcId).
    Записи без ``source_id`` считаются ручными/курируемыми: импортёр их не
    перезаписывает.
    """

    __tablename__ = "ingredients"
    __table_args__ = (
        CheckConstraint(
            "species IN ('dog', 'cat', 'both')",
            name="ck_ingredients_species",
        ),
        CheckConstraint(
            "basis IN ('per_100g_raw', 'per_100g_cooked', 'per_100g_dry')",
            name="ck_ingredients_basis",
        ),
        CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="ck_ingredients_confidence_range",
        ),
        *_ingredient_non_negative_checks(),
        UniqueConstraint("name_en", "basis", name="uq_ingredients_name_en_basis"),
        Index("ix_ingredients_name_ru", "name_ru"),
        Index("ix_ingredients_category", "category"),
        Index("ix_ingredients_source_id", "source_id"),
        Index("ix_ingredients_name_ru_basis", "name_ru", "basis"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name_ru: Mapped[str] = mapped_column(String(200), nullable=False)
    name_en: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(
        String(50),
        default="other",
        nullable=False,
    )
    species: Mapped[str] = mapped_column(
        String(16),
        default="both",
        nullable=False,
    )
    basis: Mapped[str] = mapped_column(
        String(20),
        default="per_100g_raw",
        nullable=False,
    )
    water: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    protein: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    fat: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    fiber: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    ash: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    kcal: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    calcium: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    phosphorus: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    taurine: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    arachidonic_acid: Mapped[Decimal | None] = mapped_column(
        Numeric(10, 4),
        nullable=True,
    )
    zinc: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    iron: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    copper: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    vitamin_a: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    vitamin_d: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    vitamin_e: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    omega3: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    is_supplement: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("catalog_sources.id", ondelete="SET NULL"),
        nullable=True,
    )
    source_ref: Mapped[str | None] = mapped_column(String(100), nullable=True)
    confidence: Mapped[Decimal | None] = mapped_column(
        Numeric(3, 2),
        nullable=True,
    )
    safety_flags: Mapped[list[str]] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        nullable=False,
    )


class Recipe(Base):
    """Домашний/натуральный рацион питомца (T-218).

    Черновик доступен сразу, но активировать рецепт как основной рацион можно
    только после ``approved`` клинического ревью и при полном нутриентном
    профиле (Design_v2_Nutrition.md §4.8). ``total_kcal``/``total_grams``
    описывают весь рецепт, ``kcal_per_day``/``grams_per_day`` — дневную
    порцию, пересчитанную под MER питомца. ``nutrients`` и ``adequacy`` —
    снимки детерминированного расчёта на момент сохранения.
    """

    __tablename__ = "recipes"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'submitted', 'approved', "
            "'changes_requested', 'rejected', 'archived')",
            name="ck_recipes_status",
        ),
        CheckConstraint(
            "meals_per_day BETWEEN 1 AND 6",
            name="ck_recipes_meals_range",
        ),
        CheckConstraint(
            "cooking_loss BETWEEN 0 AND 0.5",
            name="ck_recipes_cooking_loss_range",
        ),
        Index("ix_recipes_user_created", "user_id", "created_at"),
        Index("ix_recipes_patient_status", "patient_id", "status"),
        Index("ix_recipes_is_active", "is_active"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    patient_id: Mapped[int] = mapped_column(
        ForeignKey("patients.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        default="draft",
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )
    total_kcal: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    total_grams: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    nutrients: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )
    adequacy: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )
    kcal_per_day: Mapped[Decimal | None] = mapped_column(_MONEY, nullable=True)
    grams_per_day: Mapped[Decimal | None] = mapped_column(_MONEY, nullable=True)
    meals_per_day: Mapped[int] = mapped_column(
        SmallInteger,
        default=2,
        nullable=False,
    )
    cooking_loss: Mapped[Decimal] = mapped_column(
        Numeric(4, 2),
        default=0,
        nullable=False,
    )
    rules_version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    reviewer_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    review_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        onupdate=_utcnow,
        nullable=False,
    )


class RecipeItem(Base):
    """Позиция домашнего рациона: ингредиент, масса и состояние (T-218)."""

    __tablename__ = "recipe_items"
    __table_args__ = (
        CheckConstraint("grams > 0", name="ck_recipe_items_grams_positive"),
        CheckConstraint(
            "state IN ('raw', 'cooked')",
            name="ck_recipe_items_state",
        ),
        UniqueConstraint(
            "recipe_id",
            "ingredient_id",
            name="uq_recipe_items_recipe_ingredient",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    recipe_id: Mapped[int] = mapped_column(
        ForeignKey("recipes.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    ingredient_id: Mapped[int] = mapped_column(
        ForeignKey("ingredients.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    grams: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    state: Mapped[str] = mapped_column(
        String(16),
        default="raw",
        nullable=False,
    )
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)


class NutritionReview(Base):
    """Клиническое ревью плана кормления или домашнего рациона (T-213/T-218).

    Иммутабельный аудит: записи не редактируются, а решение фиксируется один
    раз (``pending`` → один из финальных статусов). Повторная отправка плана
    или рецепта после ``changes_requested`` создаёт новую запись, поэтому
    ``plan_id``/``recipe_id`` не уникальны; отсутствие второго ``pending``
    проверяется в репозитории.

    Ровно одно из полей ``plan_id``/``recipe_id`` заполнено (CHECK). При
    удалении рецепта его история ревью удаляется каскадно, как и у плана.
    ``reviewer_id`` объявлен с ``ON DELETE SET NULL``: решение ревьюера
    переживает удаление его аккаунта. ``user_id`` — владелец сущности, по
    нему API изолирует историю ревью.
    """

    __tablename__ = "nutrition_reviews"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'changes_requested', 'rejected')",
            name="ck_nutrition_reviews_status",
        ),
        CheckConstraint(
            "comment IS NULL OR length(comment) <= 2000",
            name="ck_nutrition_reviews_comment_length",
        ),
        CheckConstraint(
            "(plan_id IS NOT NULL AND recipe_id IS NULL) OR "
            "(plan_id IS NULL AND recipe_id IS NOT NULL)",
            name="ck_nutrition_reviews_entity",
        ),
        Index("ix_nutrition_reviews_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    patient_id: Mapped[int] = mapped_column(
        ForeignKey("patients.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    plan_id: Mapped[int | None] = mapped_column(
        ForeignKey("feeding_plans.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    recipe_id: Mapped[int | None] = mapped_column(
        ForeignKey("recipes.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    reviewer_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default="pending",
        nullable=False,
    )
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    rules_version: Mapped[str] = mapped_column(
        String(50),
        default="v1",
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        nullable=False,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


class WeightLog(Base):
    """Измерение веса и BCS питомца (T-192)."""

    __tablename__ = "weight_logs"
    __table_args__ = (
        CheckConstraint("weight_kg > 0", name="ck_weight_logs_weight_positive"),
        CheckConstraint(
            "bcs IS NULL OR bcs BETWEEN 1 AND 9",
            name="ck_weight_logs_bcs_range",
        ),
        Index("ix_weight_logs_user_measured", "user_id", "measured_at"),
        Index("ix_weight_logs_patient_measured", "patient_id", "measured_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    patient_id: Mapped[int] = mapped_column(
        ForeignKey("patients.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    weight_kg: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    bcs: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    measured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        nullable=False,
    )
