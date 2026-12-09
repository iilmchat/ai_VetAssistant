-- ============================================================================
-- VetAssistant v1.15.0 - реестр источников каталога (T-215)
--
-- Назначение: создать таблицу catalog_sources по Design_v2_Nutrition.md §6.8.
-- Хранит происхождение справочных данных (Open Pet Food Facts, USDA FDC,
-- manual), лицензию, ссылку на лицензию и текст атрибуции. Для ODbL важно
-- сохранять attribution рядом с импортированными продуктами.
--
-- ТРЕБОВАНИЕ: PostgreSQL 16. Таблица foods уже создана миграцией
-- 2026-12-09_nutrition.sql; здесь она не меняется.
--
-- Порядок применения (из корня /srv/vetassistant):
--   1) Бэкап БД.
--   2) docker compose -f docker-compose.edge.yml exec -T db \
--        sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
--               -v ON_ERROR_STOP=1' \
--        < scripts/migrations/2026-12-15_catalog.sql
--   3) Проверить: \d catalog_sources
--
-- Идемпотентность: повторный запуск не падает (CREATE TABLE/INDEX IF NOT
-- EXISTS). На живой БД блокировки ограничены lock_timeout.
--
-- Безопасный откат (удаляет только реестр источников; foods и остальные
-- таблицы питания не трогает):
--   DROP TABLE IF EXISTS catalog_sources;
-- ============================================================================

BEGIN;

SET lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS catalog_sources (
    id                SERIAL PRIMARY KEY,
    name              VARCHAR(100) NOT NULL UNIQUE,
    url               VARCHAR(500) NOT NULL,
    license           VARCHAR(50) NOT NULL,
    license_url       VARCHAR(500) NOT NULL,
    attribution_text  TEXT NOT NULL,
    last_sync_at      TIMESTAMP WITH TIME ZONE,
    etag              VARCHAR(200),
    notes             TEXT,
    created_at        TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
);

-- name уже уникален; отдельный индекс ускоряет поиск источника импортёром
-- и остаётся совместимым со старыми базами, где UNIQUE мог быть создан
-- вручную.
CREATE INDEX IF NOT EXISTS ix_catalog_sources_name
    ON catalog_sources (name);

-- Лицензия часто фильтруется в отчётах и юридических проверках.
CREATE INDEX IF NOT EXISTS ix_catalog_sources_license
    ON catalog_sources (license);

-- Проверка: явно падаем, если таблица не создалась.
DO $$
BEGIN
    IF to_regclass('public.catalog_sources') IS NULL THEN
        RAISE EXCEPTION 'Не создана таблица catalog_sources';
    END IF;
END
$$;

COMMIT;
