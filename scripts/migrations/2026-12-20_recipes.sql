-- ============================================================================
-- VetAssistant v1.19.0 - домашние рационы и gate ревью (T-218)
--
-- Назначение: таблицы recipes/recipe_items по Design_v2_Nutrition.md §4.8,
-- §6.8 и расширение nutrition_reviews на рецепты. Рецепт хранит снимок
-- расчёта (ккал, нутриенты, adequacy, версию правил), позиции ссылаются на
-- нутриентную базу ingredients. Чужой доступ изолируется по user_id.
--
-- ТРЕБОВАНИЕ: PostgreSQL 16. Таблицы users, patients, ingredients и
-- nutrition_reviews создаются миграциями 2026-11-08_user_management.sql,
-- 2026-12-09_nutrition.sql, 2026-12-15_ingredients.sql и
-- 2026-12-20_nutrition_reviews.sql и должны существовать до этой миграции.
--
-- Порядок применения (из корня /srv/vetassistant):
--   1) Бэкап БД.
--   2) docker compose -f docker-compose.edge.yml exec -T db \
--        sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
--               -v ON_ERROR_STOP=1' \
--        < scripts/migrations/2026-12-20_recipes.sql
--   3) Проверить: \d recipes, \d recipe_items, \d nutrition_reviews.
--
-- Идемпотентность: повторный запуск не падает (CREATE TABLE/INDEX IF NOT
-- EXISTS, ADD COLUMN IF NOT EXISTS, константы через DO-блок с проверкой).
-- На живой БД блокировки ограничены lock_timeout.
--
-- Безопасный откат (удаляет только новые объекты и колонку recipe_id;
-- планы, ингредиенты и решения ревью по планам не трогает):
--   ALTER TABLE nutrition_reviews DROP CONSTRAINT IF EXISTS ck_nutrition_reviews_entity;
--   ALTER TABLE nutrition_reviews DROP CONSTRAINT IF EXISTS fk_nutrition_reviews_recipe_id;
--   DROP INDEX IF EXISTS ix_nutrition_reviews_recipe_id;
--   ALTER TABLE nutrition_reviews DROP COLUMN IF EXISTS recipe_id;
--   DROP TABLE IF EXISTS recipe_items;
--   DROP TABLE IF EXISTS recipes;
--   -- plan_id обратно NOT NULL можно вернуть только после удаления ревью
--   -- рецептов (у них plan_id IS NULL):
--   DELETE FROM nutrition_reviews WHERE plan_id IS NULL;
--   ALTER TABLE nutrition_reviews ALTER COLUMN plan_id SET NOT NULL;
-- ============================================================================

BEGIN;

SET lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS recipes (
    id              SERIAL PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    patient_id      INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    name            VARCHAR(200) NOT NULL,
    status          VARCHAR(20) NOT NULL DEFAULT 'draft',
    is_active       BOOLEAN NOT NULL DEFAULT FALSE,
    total_kcal      NUMERIC(8, 2) NOT NULL DEFAULT 0,
    total_grams     NUMERIC(8, 2) NOT NULL DEFAULT 0,
    nutrients       JSONB NOT NULL DEFAULT '{}'::jsonb,
    adequacy        JSONB NOT NULL DEFAULT '{}'::jsonb,
    kcal_per_day    NUMERIC(8, 2),
    grams_per_day   NUMERIC(8, 2),
    meals_per_day   SMALLINT NOT NULL DEFAULT 2,
    cooking_loss    NUMERIC(4, 2) NOT NULL DEFAULT 0,
    rules_version   VARCHAR(50),
    reviewer_id     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at     TIMESTAMP WITH TIME ZONE,
    review_comment  TEXT,
    created_at      TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_recipes_status CHECK (
        status IN ('draft', 'submitted', 'approved',
                   'changes_requested', 'rejected', 'archived')
    ),
    CONSTRAINT ck_recipes_meals_range CHECK (meals_per_day BETWEEN 1 AND 6),
    CONSTRAINT ck_recipes_cooking_loss_range CHECK (cooking_loss BETWEEN 0 AND 0.5)
);

CREATE TABLE IF NOT EXISTS recipe_items (
    id             SERIAL PRIMARY KEY,
    recipe_id      INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    ingredient_id  INTEGER NOT NULL REFERENCES ingredients(id) ON DELETE RESTRICT,
    grams          NUMERIC(8, 2) NOT NULL,
    state          VARCHAR(16) NOT NULL DEFAULT 'raw',
    note           VARCHAR(500),
    CONSTRAINT ck_recipe_items_grams_positive CHECK (grams > 0),
    CONSTRAINT ck_recipe_items_state CHECK (state IN ('raw', 'cooked')),
    CONSTRAINT uq_recipe_items_recipe_ingredient UNIQUE (recipe_id, ingredient_id)
);

-- Список рецептов пользователя/питомца и активный рацион.
CREATE INDEX IF NOT EXISTS ix_recipes_user_created
    ON recipes (user_id, created_at);
CREATE INDEX IF NOT EXISTS ix_recipes_patient_status
    ON recipes (patient_id, status);
CREATE INDEX IF NOT EXISTS ix_recipes_is_active
    ON recipes (is_active);
CREATE INDEX IF NOT EXISTS ix_recipes_reviewer_id
    ON recipes (reviewer_id);
CREATE INDEX IF NOT EXISTS ix_recipe_items_recipe_id
    ON recipe_items (recipe_id);
CREATE INDEX IF NOT EXISTS ix_recipe_items_ingredient_id
    ON recipe_items (ingredient_id);

-- Ревью теперь может относиться либо к плану, либо к рецепту.
ALTER TABLE nutrition_reviews
    ALTER COLUMN plan_id DROP NOT NULL;

ALTER TABLE nutrition_reviews
    ADD COLUMN IF NOT EXISTS recipe_id INTEGER;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'fk_nutrition_reviews_recipe_id'
    ) THEN
        ALTER TABLE nutrition_reviews
            ADD CONSTRAINT fk_nutrition_reviews_recipe_id
            FOREIGN KEY (recipe_id) REFERENCES recipes(id) ON DELETE CASCADE;
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'ck_nutrition_reviews_entity'
    ) THEN
        ALTER TABLE nutrition_reviews
            ADD CONSTRAINT ck_nutrition_reviews_entity CHECK (
                (plan_id IS NOT NULL AND recipe_id IS NULL)
                OR (plan_id IS NULL AND recipe_id IS NOT NULL)
            );
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS ix_nutrition_reviews_recipe_id
    ON nutrition_reviews (recipe_id);

-- Проверка: явно падаем, если таблицы или колонка не создались.
DO $$
BEGIN
    IF to_regclass('public.recipes') IS NULL THEN
        RAISE EXCEPTION 'Не создана таблица recipes';
    END IF;
    IF to_regclass('public.recipe_items') IS NULL THEN
        RAISE EXCEPTION 'Не создана таблица recipe_items';
    END IF;
    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_name = 'nutrition_reviews'
          AND column_name = 'recipe_id'
    ) THEN
        RAISE EXCEPTION 'Не создана колонка nutrition_reviews.recipe_id';
    END IF;
END
$$;

COMMIT;
