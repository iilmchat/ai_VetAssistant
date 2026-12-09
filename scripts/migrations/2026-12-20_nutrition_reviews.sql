-- ============================================================================
-- VetAssistant v1.17.0 - клиническое ревью планов питания (T-213)
--
-- Назначение: роль ревьюера и иммутабельный аудит клинических ревью по
-- Design_v2_Nutrition.md §6.8/§13.5. Таблица nutrition_reviews хранит
-- запросы владельцев планов и решения ревьюеров; записи не редактируются,
-- а повторная отправка после changes_requested создаёт новую строку, поэтому
-- plan_id намеренно НЕ уникален.
--
-- ТРЕБОВАНИЕ: PostgreSQL 16. Таблицы users, patients и feeding_plans уже
-- созданы миграциями 2026-11-08_user_management.sql и
-- 2026-12-09_nutrition.sql; здесь они не меняются, кроме нового флага.
--
-- Порядок применения (из корня /srv/vetassistant):
--   1) Бэкап БД.
--   2) docker compose -f docker-compose.edge.yml exec -T db \
--        sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
--               -v ON_ERROR_STOP=1' \
--        < scripts/migrations/2026-12-20_nutrition_reviews.sql
--   3) Проверить: \d nutrition_reviews и \d users.
--
-- Идемпотентность: повторный запуск не падает (ADD COLUMN IF NOT EXISTS,
-- CREATE TABLE/INDEX IF NOT EXISTS). На живой БД блокировки ограничены
-- lock_timeout. Существующие пользователи получают флаг FALSE.
--
-- T-218: колонка recipe_id и CHECK «ровно одна сущность» добавляются
-- миграцией 2026-12-20_recipes.sql; здесь nutrition_reviews создаётся для
-- планов, как в v1.17.0.
--
-- Безопасный откат (удаляет только новые объекты; users и питание не
-- трогаем, но флаг ревьюера снимается):
--   DROP TABLE IF EXISTS nutrition_reviews;
--   ALTER TABLE users DROP COLUMN IF EXISTS is_nutrition_reviewer;
-- ============================================================================

BEGIN;

SET lock_timeout = '5s';

-- Роль клинического ревьюера. Отдельная таблица ролей не нужна на текущем
-- масштабе: флаг проверяется в API и в CLI set_nutrition_reviewer.py.
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS is_nutrition_reviewer BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS nutrition_reviews (
    id             SERIAL PRIMARY KEY,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    patient_id     INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    plan_id        INTEGER NOT NULL REFERENCES feeding_plans(id) ON DELETE CASCADE,
    reviewer_id    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    status         VARCHAR(20) NOT NULL DEFAULT 'pending',
    comment        TEXT,
    rules_version  VARCHAR(50) NOT NULL DEFAULT 'v1',
    created_at     TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    resolved_at    TIMESTAMP WITH TIME ZONE,
    CONSTRAINT ck_nutrition_reviews_status CHECK (
        status IN ('pending', 'approved', 'changes_requested', 'rejected')
    ),
    CONSTRAINT ck_nutrition_reviews_comment_length CHECK (
        comment IS NULL OR length(comment) <= 2000
    )
);

-- Очередь ревьюера: pending + FIFO по времени поступления (SLA 48 ч).
CREATE INDEX IF NOT EXISTS ix_nutrition_reviews_status_created
    ON nutrition_reviews (status, created_at);

-- История по плану, пациенту и ревьюеру, плюс изоляция по владельцу.
CREATE INDEX IF NOT EXISTS ix_nutrition_reviews_plan_id
    ON nutrition_reviews (plan_id);
CREATE INDEX IF NOT EXISTS ix_nutrition_reviews_patient_id
    ON nutrition_reviews (patient_id);
CREATE INDEX IF NOT EXISTS ix_nutrition_reviews_reviewer_id
    ON nutrition_reviews (reviewer_id);
CREATE INDEX IF NOT EXISTS ix_nutrition_reviews_user_id
    ON nutrition_reviews (user_id);

-- Проверка: явно падаем, если таблица или колонка не создались.
DO $$
BEGIN
    IF to_regclass('public.nutrition_reviews') IS NULL THEN
        RAISE EXCEPTION 'Не создана таблица nutrition_reviews';
    END IF;
    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_name = 'users'
          AND column_name = 'is_nutrition_reviewer'
    ) THEN
        RAISE EXCEPTION 'Не создана колонка users.is_nutrition_reviewer';
    END IF;
END
$$;

COMMIT;
