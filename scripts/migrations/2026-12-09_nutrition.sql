-- ============================================================================
-- VetAssistant v1.15.0 - домен питания (T-192)
--
-- Назначение: создать таблицы питания по Design_v2_Nutrition.md §6:
--   foods, nutrition_profiles, food_analyses, feeding_plans,
--   feeding_plan_items, feeding_logs, weight_logs.
--
-- ТРЕБОВАНИЕ: PostgreSQL 16. Расширение pgvector не нужно: JSON-поля здесь
-- хранятся как JSONB, эмбеддингов в домене питания нет.
-- Таблицы users и patients должны существовать (миграции 2026-11-08 и
-- 2026-11-16).
--
-- Порядок применения:
--   1) Бэкап БД.
--   2) Применить файл (из корня /srv/vetassistant):
--        docker compose -f docker-compose.edge.yml exec -T db \
--          sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
--                 -v ON_ERROR_STOP=1' \
--          < scripts/migrations/2026-12-09_nutrition.sql
--   3) Проверить: \dt *food*  \dt *weight*  \dt *feeding*  \d nutrition_profiles
--
-- Порядок создания важен: foods создаётся ДО nutrition_profiles, потому что
-- nutrition_profiles.current_food_id ссылается на foods; feeding_plan_items
-- ссылается и на feeding_plans, и на foods.
--
-- Идемпотентность: повторный запуск не падает (CREATE TABLE/INDEX IF NOT
-- EXISTS). На живой БД блокировки ограничены lock_timeout.
--
-- Безопасный откат (только новые таблицы, в обратном порядке; users и
-- patients не трогаем). Удаляет все профили, корма и планы питания:
--   BEGIN;
--   DROP TABLE IF EXISTS weight_logs;
--   DROP TABLE IF EXISTS feeding_logs;
--   DROP TABLE IF EXISTS feeding_plan_items;
--   DROP TABLE IF EXISTS feeding_plans;
--   DROP TABLE IF EXISTS food_analyses;
--   DROP TABLE IF EXISTS nutrition_profiles;
--   DROP TABLE IF EXISTS foods;
--   COMMIT;
-- ============================================================================

BEGIN;

SET lock_timeout = '5s';

-- 1. foods --------------------------------------------------------------------
-- Корм: user_id = NULL означает курируемый/справочный корм, видимый всем.
-- Удаление пользователя не удаляет справочник (FK nullable + CASCADE
-- срабатывает только для строк с его user_id).
CREATE TABLE IF NOT EXISTS foods (
    id                   SERIAL PRIMARY KEY,
    user_id              INTEGER
                         REFERENCES users(id) ON DELETE CASCADE,
    brand                VARCHAR(120) NOT NULL,
    product_name         VARCHAR(200) NOT NULL,
    species              VARCHAR(16) NOT NULL,
    life_stage           VARCHAR(16) NOT NULL,
    form                 VARCHAR(16) NOT NULL,
    is_complete          BOOLEAN,
    guaranteed_analysis  JSONB NOT NULL DEFAULT '{}'::jsonb,
    kcal_me_per_kg       NUMERIC(8, 2),
    ingredients          TEXT,
    aafco_statement      TEXT,
    source               VARCHAR(32) NOT NULL DEFAULT 'manual',
    source_id            VARCHAR(200),
    source_url           VARCHAR(500),
    license              VARCHAR(50),
    last_verified_at     TIMESTAMP WITH TIME ZONE,
    confidence           NUMERIC(3, 2),
    created_at           TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_foods_species
        CHECK (species IN ('dog', 'cat', 'both')),
    CONSTRAINT ck_foods_life_stage
        CHECK (life_stage IN ('puppy', 'kitten', 'adult', 'senior', 'all')),
    CONSTRAINT ck_foods_form
        CHECK (form IN ('dry', 'wet', 'semi_moist', 'treat', 'complementary')),
    CONSTRAINT ck_foods_source
        CHECK (source IN ('manual', 'label_photo', 'curated',
                          'catalog', 'open_pet_food_facts')),
    CONSTRAINT ck_foods_kcal_me_positive
        CHECK (kcal_me_per_kg IS NULL OR kcal_me_per_kg > 0),
    CONSTRAINT ck_foods_confidence_range
        CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    CONSTRAINT uq_foods_source_source_id
        UNIQUE (source, source_id)
);

CREATE INDEX IF NOT EXISTS ix_foods_user_id
    ON foods (user_id);
CREATE INDEX IF NOT EXISTS ix_foods_user_created
    ON foods (user_id, created_at);
CREATE INDEX IF NOT EXISTS ix_foods_brand
    ON foods (brand);
CREATE INDEX IF NOT EXISTS ix_foods_species_life_stage
    ON foods (species, life_stage);

-- 1a. Провенанс каталога (T-215) для уже существующей таблицы foods.
-- CREATE TABLE IF NOT EXISTS выше не меняет уже созданную таблицу, поэтому
-- недостающие колонки добавляем отдельно. Тип source расширяем до VARCHAR(32).
ALTER TABLE foods
    ALTER COLUMN source TYPE VARCHAR(32);

ALTER TABLE foods
    ADD COLUMN IF NOT EXISTS source_id VARCHAR(200);

ALTER TABLE foods
    ADD COLUMN IF NOT EXISTS source_url VARCHAR(500);

ALTER TABLE foods
    ADD COLUMN IF NOT EXISTS license VARCHAR(50);

ALTER TABLE foods
    ADD COLUMN IF NOT EXISTS last_verified_at TIMESTAMP WITH TIME ZONE;

CREATE INDEX IF NOT EXISTS ix_foods_source_id
    ON foods (source_id);

-- CHECK источника расширяем идемпотентно: старую версию (без catalog и
-- open_pet_food_facts) удаляем и создаём заново; актуальную не трогаем.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1
          FROM pg_constraint
         WHERE conrelid = 'public.foods'::regclass
           AND conname = 'ck_foods_source'
           AND pg_get_constraintdef(oid) NOT LIKE '%open_pet_food_facts%'
    ) THEN
        ALTER TABLE foods DROP CONSTRAINT ck_foods_source;
    END IF;

    IF NOT EXISTS (
        SELECT 1
          FROM pg_constraint
         WHERE conrelid = 'public.foods'::regclass
           AND conname = 'ck_foods_source'
    ) THEN
        ALTER TABLE foods
            ADD CONSTRAINT ck_foods_source
            CHECK (source IN ('manual', 'label_photo', 'curated',
                              'catalog', 'open_pet_food_facts'));
    END IF;
END
$$;

-- Уникальность (source, source_id): NULL в PostgreSQL не конфликтует с NULL.
-- Для свежей таблицы constraint уже создан в CREATE TABLE, поэтому
-- CREATE UNIQUE INDEX IF NOT EXISTS просто пропускается.
CREATE UNIQUE INDEX IF NOT EXISTS uq_foods_source_source_id
    ON foods (source, source_id);

-- 2. nutrition_profiles -------------------------------------------------------
-- Один профиль на питомца: UNIQUE(patient_id). BCS 1-9, MCS 0-3 (кошки).
CREATE TABLE IF NOT EXISTS nutrition_profiles (
    id                 SERIAL PRIMARY KEY,
    user_id            INTEGER NOT NULL
                       REFERENCES users(id) ON DELETE CASCADE,
    patient_id         INTEGER NOT NULL UNIQUE
                       REFERENCES patients(id) ON DELETE CASCADE,
    neutered           BOOLEAN NOT NULL DEFAULT FALSE,
    activity_level     VARCHAR(16) NOT NULL DEFAULT 'moderate',
    bcs                SMALLINT,
    mcs                SMALLINT,
    target_weight_kg   NUMERIC(6, 2),
    current_food_id    INTEGER
                       REFERENCES foods(id) ON DELETE SET NULL,
    diet_type          VARCHAR(16) NOT NULL DEFAULT 'unknown',
    food_allergies     TEXT,
    medical_conditions JSONB NOT NULL DEFAULT '[]'::jsonb,
    notes              TEXT,
    created_at         TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at         TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_nutrition_profiles_activity_level
        CHECK (activity_level IN ('low', 'moderate', 'high', 'working')),
    CONSTRAINT ck_nutrition_profiles_diet_type
        CHECK (diet_type IN ('commercial', 'mixed', 'home_cooked', 'raw', 'unknown')),
    CONSTRAINT ck_nutrition_profiles_bcs_range
        CHECK (bcs IS NULL OR bcs BETWEEN 1 AND 9),
    CONSTRAINT ck_nutrition_profiles_mcs_range
        CHECK (mcs IS NULL OR mcs BETWEEN 0 AND 3),
    CONSTRAINT ck_nutrition_profiles_target_weight_positive
        CHECK (target_weight_kg IS NULL OR target_weight_kg > 0)
);

CREATE INDEX IF NOT EXISTS ix_nutrition_profiles_user_id
    ON nutrition_profiles (user_id);
CREATE INDEX IF NOT EXISTS ix_nutrition_profiles_user_created
    ON nutrition_profiles (user_id, created_at);
CREATE INDEX IF NOT EXISTS ix_nutrition_profiles_patient_created
    ON nutrition_profiles (patient_id, created_at);

-- 3. food_analyses ------------------------------------------------------------
-- Анализ фото этикетки; food_id заполняется только после подтверждения.
CREATE TABLE IF NOT EXISTS food_analyses (
    id                     SERIAL PRIMARY KEY,
    user_id                INTEGER NOT NULL
                           REFERENCES users(id) ON DELETE CASCADE,
    food_id                INTEGER
                           REFERENCES foods(id) ON DELETE SET NULL,
    status                 VARCHAR(20) NOT NULL DEFAULT 'pending',
    image_path             VARCHAR(500),
    image_retention_until  TIMESTAMP WITH TIME ZONE,
    ocr_text               TEXT,
    parsed                 JSONB NOT NULL DEFAULT '{}'::jsonb,
    confidence             NUMERIC(3, 2),
    warnings               JSONB NOT NULL DEFAULT '[]'::jsonb,
    error                  TEXT,
    created_at             TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    processed_at           TIMESTAMP WITH TIME ZONE,
    CONSTRAINT ck_food_analyses_status
        CHECK (status IN ('pending', 'processing', 'needs_review', 'done', 'failed')),
    CONSTRAINT ck_food_analyses_confidence_range
        CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1)
);

CREATE INDEX IF NOT EXISTS ix_food_analyses_user_id
    ON food_analyses (user_id);
CREATE INDEX IF NOT EXISTS ix_food_analyses_user_created
    ON food_analyses (user_id, created_at);
CREATE INDEX IF NOT EXISTS ix_food_analyses_food_id
    ON food_analyses (food_id);

-- 4. feeding_plans ------------------------------------------------------------
-- Версия плана кормления; архивные версии сохраняются.
CREATE TABLE IF NOT EXISTS feeding_plans (
    id                   SERIAL PRIMARY KEY,
    user_id              INTEGER NOT NULL
                         REFERENCES users(id) ON DELETE CASCADE,
    patient_id           INTEGER NOT NULL
                         REFERENCES patients(id) ON DELETE CASCADE,
    version              INTEGER NOT NULL DEFAULT 1,
    status               VARCHAR(16) NOT NULL DEFAULT 'draft',
    rer_kcal             NUMERIC(8, 2) NOT NULL,
    mer_kcal             NUMERIC(8, 2) NOT NULL,
    mer_factor           NUMERIC(4, 2) NOT NULL,
    kcal_target_min      NUMERIC(8, 2) NOT NULL,
    kcal_target_max      NUMERIC(8, 2) NOT NULL,
    water_ml_min         NUMERIC(8, 2) NOT NULL,
    water_ml_max         NUMERIC(8, 2) NOT NULL,
    bcs                  SMALLINT,
    target_weight_kg     NUMERIC(6, 2),
    vet_review_required  BOOLEAN NOT NULL DEFAULT FALSE,
    safety_flags         JSONB NOT NULL DEFAULT '[]'::jsonb,
    explanation          TEXT NOT NULL DEFAULT '',
    sources              JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at           TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    valid_until          TIMESTAMP WITH TIME ZONE,
    CONSTRAINT ck_feeding_plans_status
        CHECK (status IN ('draft', 'active', 'archived')),
    CONSTRAINT ck_feeding_plans_bcs_range
        CHECK (bcs IS NULL OR bcs BETWEEN 1 AND 9),
    CONSTRAINT ck_feeding_plans_target_weight_positive
        CHECK (target_weight_kg IS NULL OR target_weight_kg > 0)
);

CREATE INDEX IF NOT EXISTS ix_feeding_plans_user_id
    ON feeding_plans (user_id);
CREATE INDEX IF NOT EXISTS ix_feeding_plans_patient_id
    ON feeding_plans (patient_id);
CREATE INDEX IF NOT EXISTS ix_feeding_plans_user_created
    ON feeding_plans (user_id, created_at);
CREATE INDEX IF NOT EXISTS ix_feeding_plans_patient_created
    ON feeding_plans (patient_id, created_at);
CREATE INDEX IF NOT EXISTS ix_feeding_plans_patient_status
    ON feeding_plans (patient_id, status);

-- 5. feeding_plan_items -------------------------------------------------------
-- FOOD RESTRICT: используемый в плане корм нельзя удалить, пока план жив.
CREATE TABLE IF NOT EXISTS feeding_plan_items (
    id             SERIAL PRIMARY KEY,
    plan_id        INTEGER NOT NULL
                   REFERENCES feeding_plans(id) ON DELETE CASCADE,
    food_id        INTEGER NOT NULL
                   REFERENCES foods(id) ON DELETE RESTRICT,
    role           VARCHAR(16) NOT NULL DEFAULT 'main',
    grams_per_day  NUMERIC(8, 2) NOT NULL,
    kcal_per_day   NUMERIC(8, 2) NOT NULL,
    meals_per_day  SMALLINT NOT NULL,
    schedule       JSONB NOT NULL DEFAULT '[]'::jsonb,
    notes          TEXT,
    CONSTRAINT ck_feeding_plan_items_role
        CHECK (role IN ('main', 'treat', 'supplement')),
    CONSTRAINT ck_feeding_plan_items_grams_positive
        CHECK (grams_per_day > 0),
    CONSTRAINT ck_feeding_plan_items_kcal_non_negative
        CHECK (kcal_per_day >= 0),
    CONSTRAINT ck_feeding_plan_items_meals_range
        CHECK (meals_per_day BETWEEN 1 AND 6)
);

CREATE INDEX IF NOT EXISTS ix_feeding_plan_items_plan_id
    ON feeding_plan_items (plan_id);
CREATE INDEX IF NOT EXISTS ix_feeding_plan_items_food_id
    ON feeding_plan_items (food_id);

-- 6. feeding_logs -------------------------------------------------------------
-- Дневник кормлений. plan_id/food_id обнуляются при удалении источника,
-- сама запись остаётся историей. created_at нет: время приёма — eaten_at.
CREATE TABLE IF NOT EXISTS feeding_logs (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL
                REFERENCES users(id) ON DELETE CASCADE,
    patient_id  INTEGER NOT NULL
                REFERENCES patients(id) ON DELETE CASCADE,
    plan_id     INTEGER
                REFERENCES feeding_plans(id) ON DELETE SET NULL,
    food_id     INTEGER
                REFERENCES foods(id) ON DELETE SET NULL,
    amount_g    NUMERIC(8, 2) NOT NULL,
    kcal        NUMERIC(8, 2) NOT NULL,
    eaten_at    TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    note        VARCHAR(500),
    CONSTRAINT ck_feeding_logs_amount_positive
        CHECK (amount_g > 0)
);

CREATE INDEX IF NOT EXISTS ix_feeding_logs_user_id
    ON feeding_logs (user_id);
CREATE INDEX IF NOT EXISTS ix_feeding_logs_patient_id
    ON feeding_logs (patient_id);
CREATE INDEX IF NOT EXISTS ix_feeding_logs_plan_id
    ON feeding_logs (plan_id);
CREATE INDEX IF NOT EXISTS ix_feeding_logs_food_id
    ON feeding_logs (food_id);
CREATE INDEX IF NOT EXISTS ix_feeding_logs_user_eaten
    ON feeding_logs (user_id, eaten_at);
CREATE INDEX IF NOT EXISTS ix_feeding_logs_patient_eaten
    ON feeding_logs (patient_id, eaten_at);

-- 7. weight_logs --------------------------------------------------------------
-- Динамика веса и BCS; created_at нет: время измерения — measured_at.
CREATE TABLE IF NOT EXISTS weight_logs (
    id           SERIAL PRIMARY KEY,
    user_id      INTEGER NOT NULL
                 REFERENCES users(id) ON DELETE CASCADE,
    patient_id   INTEGER NOT NULL
                 REFERENCES patients(id) ON DELETE CASCADE,
    weight_kg    NUMERIC(6, 2) NOT NULL,
    bcs          SMALLINT,
    measured_at  TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_weight_logs_weight_positive
        CHECK (weight_kg > 0),
    CONSTRAINT ck_weight_logs_bcs_range
        CHECK (bcs IS NULL OR bcs BETWEEN 1 AND 9)
);

CREATE INDEX IF NOT EXISTS ix_weight_logs_user_id
    ON weight_logs (user_id);
CREATE INDEX IF NOT EXISTS ix_weight_logs_patient_id
    ON weight_logs (patient_id);
CREATE INDEX IF NOT EXISTS ix_weight_logs_user_measured
    ON weight_logs (user_id, measured_at);
CREATE INDEX IF NOT EXISTS ix_weight_logs_patient_measured
    ON weight_logs (patient_id, measured_at);

-- 8. Проверка ----------------------------------------------------------------
-- Явно падаем, если какая-то таблица не создалась, чтобы миграция не
-- завершилась «успешно» в неполном состоянии.
DO $$
DECLARE
    missing_tables TEXT;
BEGIN
    SELECT string_agg(t.name, ', ')
      INTO missing_tables
      FROM unnest(ARRAY[
          'foods',
          'nutrition_profiles',
          'food_analyses',
          'feeding_plans',
          'feeding_plan_items',
          'feeding_logs',
          'weight_logs'
      ]) AS t(name)
     WHERE to_regclass('public.' || t.name) IS NULL;

    IF missing_tables IS NOT NULL THEN
        RAISE EXCEPTION 'Не созданы таблицы питания: %', missing_tables;
    END IF;
END
$$;

COMMIT;
