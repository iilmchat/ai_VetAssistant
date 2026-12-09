-- ============================================================================
-- VetAssistant v1.16.0 - нутриентная база ингредиентов (T-216)
--
-- Назначение: создать таблицу ingredients по Design_v2_Nutrition.md §6.8.
-- Хранит состав ингредиентов домашних рационов на 100 г в базисе
-- raw/cooked/dry, провенанс USDA FoodData Central (source_id) и confidence.
--
-- ТРЕБОВАНИЕ: PostgreSQL 16. Таблица catalog_sources создаётся миграцией
-- 2026-12-15_catalog.sql и должна существовать до этой миграции.
--
-- Порядок применения (из корня /srv/vetassistant):
--   1) Бэкап БД.
--   2) docker compose -f docker-compose.edge.yml exec -T db \
--        sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
--               -v ON_ERROR_STOP=1' \
--        < scripts/migrations/2026-12-15_ingredients.sql
--   3) Проверить: \d ingredients
--
-- Идемпотентность: повторный запуск не падает (CREATE TABLE/INDEX IF NOT
-- EXISTS, ADD CONSTRAINT через DO-блок с проверкой). На живой БД блокировки
-- ограничены lock_timeout.
--
-- Безопасный откат (удаляет только ingredients; catalog_sources, foods и
-- остальные таблицы питания не трогает):
--   DROP TABLE IF EXISTS ingredients;
-- ============================================================================

BEGIN;

SET lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS ingredients (
    id                SERIAL PRIMARY KEY,
    name_ru           VARCHAR(200) NOT NULL,
    name_en           VARCHAR(200) NOT NULL,
    category          VARCHAR(50) NOT NULL DEFAULT 'other',
    species           VARCHAR(16) NOT NULL DEFAULT 'both',
    basis             VARCHAR(20) NOT NULL DEFAULT 'per_100g_raw',
    water             NUMERIC(10, 4),
    protein           NUMERIC(10, 4),
    fat               NUMERIC(10, 4),
    fiber             NUMERIC(10, 4),
    ash               NUMERIC(10, 4),
    kcal              NUMERIC(8, 2),
    calcium           NUMERIC(10, 4),
    phosphorus        NUMERIC(10, 4),
    taurine           NUMERIC(10, 4),
    arachidonic_acid  NUMERIC(10, 4),
    zinc              NUMERIC(10, 4),
    iron              NUMERIC(10, 4),
    copper            NUMERIC(10, 4),
    vitamin_a         NUMERIC(10, 4),
    vitamin_d         NUMERIC(10, 4),
    vitamin_e         NUMERIC(10, 4),
    omega3            NUMERIC(10, 4),
    is_supplement     BOOLEAN NOT NULL DEFAULT FALSE,
    source_id         INTEGER REFERENCES catalog_sources(id) ON DELETE SET NULL,
    source_ref        VARCHAR(100),
    confidence        NUMERIC(3, 2),
    safety_flags      JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at        TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_ingredients_species
        CHECK (species IN ('dog', 'cat', 'both')),
    CONSTRAINT ck_ingredients_basis
        CHECK (basis IN ('per_100g_raw', 'per_100g_cooked', 'per_100g_dry')),
    CONSTRAINT ck_ingredients_confidence_range
        CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
    CONSTRAINT ck_ingredients_water_non_negative
        CHECK (water IS NULL OR water >= 0),
    CONSTRAINT ck_ingredients_protein_non_negative
        CHECK (protein IS NULL OR protein >= 0),
    CONSTRAINT ck_ingredients_fat_non_negative
        CHECK (fat IS NULL OR fat >= 0),
    CONSTRAINT ck_ingredients_fiber_non_negative
        CHECK (fiber IS NULL OR fiber >= 0),
    CONSTRAINT ck_ingredients_ash_non_negative
        CHECK (ash IS NULL OR ash >= 0),
    CONSTRAINT ck_ingredients_kcal_non_negative
        CHECK (kcal IS NULL OR kcal >= 0),
    CONSTRAINT ck_ingredients_calcium_non_negative
        CHECK (calcium IS NULL OR calcium >= 0),
    CONSTRAINT ck_ingredients_phosphorus_non_negative
        CHECK (phosphorus IS NULL OR phosphorus >= 0),
    CONSTRAINT ck_ingredients_taurine_non_negative
        CHECK (taurine IS NULL OR taurine >= 0),
    CONSTRAINT ck_ingredients_arachidonic_acid_non_negative
        CHECK (arachidonic_acid IS NULL OR arachidonic_acid >= 0),
    CONSTRAINT ck_ingredients_zinc_non_negative
        CHECK (zinc IS NULL OR zinc >= 0),
    CONSTRAINT ck_ingredients_iron_non_negative
        CHECK (iron IS NULL OR iron >= 0),
    CONSTRAINT ck_ingredients_copper_non_negative
        CHECK (copper IS NULL OR copper >= 0),
    CONSTRAINT ck_ingredients_vitamin_a_non_negative
        CHECK (vitamin_a IS NULL OR vitamin_a >= 0),
    CONSTRAINT ck_ingredients_vitamin_d_non_negative
        CHECK (vitamin_d IS NULL OR vitamin_d >= 0),
    CONSTRAINT ck_ingredients_vitamin_e_non_negative
        CHECK (vitamin_e IS NULL OR vitamin_e >= 0),
    CONSTRAINT ck_ingredients_omega3_non_negative
        CHECK (omega3 IS NULL OR omega3 >= 0),
    CONSTRAINT uq_ingredients_name_en_basis UNIQUE (name_en, basis)
);

-- Поиск по русскому названию и категории в UI/рецептах.
CREATE INDEX IF NOT EXISTS ix_ingredients_name_ru
    ON ingredients (name_ru);
CREATE INDEX IF NOT EXISTS ix_ingredients_category
    ON ingredients (category);
CREATE INDEX IF NOT EXISTS ix_ingredients_source_id
    ON ingredients (source_id);
CREATE INDEX IF NOT EXISTS ix_ingredients_name_ru_basis
    ON ingredients (name_ru, basis);

-- Проверка: явно падаем, если таблица не создалась.
DO $$
BEGIN
    IF to_regclass('public.ingredients') IS NULL THEN
        RAISE EXCEPTION 'Не создана таблица ingredients';
    END IF;
END
$$;

COMMIT;
