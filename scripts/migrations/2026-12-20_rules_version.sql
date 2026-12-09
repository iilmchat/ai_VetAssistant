-- ============================================================================
-- VetAssistant v1.17.0 - версия клинических правил у планов питания (T-214)
--
-- Назначение: каждый план кормления хранит rules_version — версию
-- configs/nutrition/rules.yaml, по которой он собран. При выпуске новой
-- версии правил активные и черновые планы помечаются флагом
-- rules_version_changed (scripts/apply_nutrition_rules.py), но не
-- отключаются и не меняют статус автоматически (Design_v2_Nutrition.md §7.2,
-- §13.5).
--
-- ТРЕБОВАНИЕ: PostgreSQL 16. Таблица feeding_plans создана миграцией
-- 2026-12-09_nutrition.sql. Существующие планы получают NULL: это значит
-- «версия неизвестна», и при следующем применении правил они будут помечены.
--
-- Порядок применения (из корня /srv/vetassistant):
--   1) Бэкап БД.
--   2) docker compose -f docker-compose.edge.yml exec -T db \
--        sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
--               -v ON_ERROR_STOP=1' \
--        < scripts/migrations/2026-12-20_rules_version.sql
--   3) Проверить: \d feeding_plans.
--
-- Идемпотентность: ADD COLUMN IF NOT EXISTS — повторный запуск безопасен.
-- Блокировки ограничены lock_timeout; ALTER COLUMN ADD без DEFAULT не
-- переписывает таблицу.
--
-- Безопасный откат (удаляет только новую колонку, данные планов сохраняются):
--   ALTER TABLE feeding_plans DROP COLUMN IF EXISTS rules_version;
-- ============================================================================

BEGIN;

SET lock_timeout = '5s';

ALTER TABLE feeding_plans
    ADD COLUMN IF NOT EXISTS rules_version VARCHAR(50);

-- Проверка: явно падаем, если колонка не создалась.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_name = 'feeding_plans'
          AND column_name = 'rules_version'
    ) THEN
        RAISE EXCEPTION 'Не создана колонка feeding_plans.rules_version';
    END IF;
END
$$;

COMMIT;
