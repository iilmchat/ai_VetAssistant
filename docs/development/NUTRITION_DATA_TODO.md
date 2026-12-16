# TODO: загрузка и импорт данных для модуля питания

**Дата:** 2026-12-16
**Статус:** план к выполнению. Код и скрипты импорта готовы; реальные данные
в production/staging ещё не загружены.
**Связанные документы:**
[Design_v2_Nutrition.md](Design_v2_Nutrition.md),
[NUTRITION_ROADMAP.md](NUTRITION_ROADMAP.md),
[DEPLOYMENT.md](../../DEPLOYMENT.md) §«Модуль питания»,
[CATALOG_IMPORT.md](reports/CATALOG_IMPORT.md),
[INGREDIENTS_IMPORT.md](reports/INGREDIENTS_IMPORT.md),
[NUTRITION_CORPUS.md](reports/NUTRITION_CORPUS.md),
[NUTRITION_METRICS.md](reports/NUTRITION_METRICS.md),
[NUTRITION_OCR_EVAL.md](reports/NUTRITION_OCR_EVAL.md).

**Легенда:** `[ ]` — не сделано, `[~]` — в работе, `[x]` — сделано.

---

## 1. Что нужно загрузить

| Поток | Источник | Куда | Скрипт / файл | Лицензия | Статус |
|---|---|---|---|---|---|
| Схема БД | миграции v1.17.0 | PostgreSQL | `scripts/migrations/2026-12-*.sql` | проект | `[ ]` |
| Каталог кормов | Open Pet Food Facts | `foods`, `catalog_sources` | `scripts/import_pet_food_facts.py` | ODbL 1.0 + DbCL | `[ ]` |
| Ингредиенты | USDA FoodData Central | `ingredients`, `catalog_sources` | `scripts/import_usda_ingredients.py` | CC0 1.0 | `[ ]` |
| RAG-корпус | `data/knowledge/nutrition/*.md` | ChromaDB `nutrition_guidelines` | `scripts/ingest_nutrition.py` | собственные конспекты + ссылки | `[ ]` |
| Курируемые добавки | ручной ввод | `ingredients` | через JSON + `import_usda_ingredients.py` / SQL | проект | `[ ]` |
| Клинические правила | `configs/nutrition/rules.yaml` | код + `feeding_plans.rules_version` | `validate_nutrition_rules.py`, `apply_nutrition_rules.py` | проект | `[~]` |
| Ревьюер | пользователь-нутрициолог | `users.is_nutrition_reviewer` | `scripts/set_nutrition_reviewer.py` | — | `[ ]` |
| OCR-языки | Tesseract `rus` + `eng` | контейнер `api` | Dockerfile / apt | Apache 2.0 / системные пакеты | `[ ]` |
| Retention | `food_analyses.image_retention_until` | cron/systemd | `scripts/purge_nutrition_media.py` | проект | `[ ]` |
| Метрики | Prometheus | scrape + Grafana | `app/nutrition/metrics.py` | проект | `[ ]` |

**Не импортируем:** изображения OPFF, пользовательские диалоги, полные
тексты чужих справочников, брендовые сайты без разрешения, данные ритейлеров.

---

## 2. Перед стартом (Stage D0 — подготовка)

### 2.1. Доступы и окружение

- [ ] Есть SSH-доступ к серверу и доступ к Docker Compose edge-стека.
- [ ] Известны `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`.
- [ ] Проверено свободное место: **≥ 15 ГБ** на диске (сырые дампы OPFF +
      USDA + распакованный JSONL + ChromaDB + бэкапы).
- [ ] Сделан бэкап PostgreSQL перед любыми изменениями:
      `pg_dump` или штатный скрипт бэкапа проекта.
- [ ] Сделан бэкап `data/chroma_db` (если уже существует).
- [ ] Создан staging-контур или согласовано окно на production.

### 2.2. Защита от попадания дампов в Git

- [ ] Проверить, что каталоги `data/opff/`, `data/fdc/`,
      `data/nutrition_imports/` игнорируются Git (см. `.gitignore`).
- [ ] Сырые дампы и отчёты импорта не коммитятся; в Git — только скрипты,
      конфиги, конспекты RAG и этот документ.
- [ ] Для каждого скачанного файла сохранить checksum/дату скачивания в
      `data/nutrition_imports/manifest.txt` (или в внутреннем хранилище).

### 2.3. Конфигурация API

- [ ] В `.env`/`.env.production` заданы настройки питания (см. `.env.example`):
  - `VET_API_NUTRITION_UPLOAD_DIR=/app/data/uploads/nutrition`
  - `VET_API_NUTRITION_IMAGE_RETENTION_DAYS=30`
  - `VET_API_NUTRITION_MAX_IMAGE_BYTES=8388608`
  - `VET_API_NUTRITION_OCR_PROVIDER=tesseract`
  - `VET_API_NUTRITION_TESSERACT_LANG=rus+eng`
  - `VET_API_NUTRITION_OCR_TIMEOUT_S=20`
  - `VET_API_NUTRITION_OCR_MAX_CHARS=20000`
- [ ] Каталог `uploads/nutrition` находится вне web-root и доступен только API.
- [ ] API-образ пересобран с Tesseract (см. `Dockerfile`), либо Tesseract
      установлен на хост и доступен внутри контейнера.

### 2.4. Юридические и клинические gates

- [ ] **ODbL:** согласована схема использования OPFF: атрибуция в UI/API,
      share-alike для адаптированной базы, способ публикации/экспорта.
- [ ] **Клинический sign-off:** `configs/nutrition/rules.yaml` имеет
      `status: signed_off`; подписанный `CLINICAL_SIGNOFF_v1.17.0.md` приложен.
- [ ] Назначен ответственный за ежемесячную проверку каталога и safety-правил.

---

## 3. Stage D1 — миграции PostgreSQL

Порядок строгий: `recipes` использует `ingredients` и `nutrition_reviews`.

```bash
cd /srv/vetassistant

for f in \
  scripts/migrations/2026-12-09_nutrition.sql \
  scripts/migrations/2026-12-15_catalog.sql \
  scripts/migrations/2026-12-15_ingredients.sql \
  scripts/migrations/2026-12-20_nutrition_reviews.sql \
  scripts/migrations/2026-12-20_rules_version.sql \
  scripts/migrations/2026-12-20_recipes.sql; do
  echo "== $f"
  docker compose -f docker-compose.edge.yml exec -T db \
    sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1' < "$f"
done
```

- [ ] Все 6 миграций применены без ошибок.
- [ ] Проверены таблицы:

```sql
\dt nutrition_*
\dt catalog_sources
\dt ingredients
\dt recipes
\dt recipe_items
\dt nutrition_reviews
\d users
```

- [ ] Проверено наличие колонок:
  - `foods.source_id`, `foods.source_url`, `foods.license`,
    `foods.last_verified_at`;
  - `food_analyses.retention_until`;
  - `feeding_plans.rules_version`;
  - `nutrition_reviews.plan_id` nullable и `recipe_id`;
  - `users.is_nutrition_reviewer`.
- [ ] Проверен откат на staging (drop только новых таблиц, без `users`/`patients`).
- [ ] После миграций `/health` API отвечает `200`.

---

## 4. Stage D2 — импорт каталога Open Pet Food Facts

### 4.1. Скачивание

Официальные экспорты: <https://world.openpetfoodfacts.org/data>.
Скрипт импорта понимает **JSONL и JSON-массив** (Parquet/CSV сначала
конвертировать в JSONL или использовать JSONL-дамп).

```bash
mkdir -p /srv/vetassistant/data/opff

# JSONL gzip (рекомендуется для импортёра)
curl -L --fail -o /srv/vetassistant/data/opff/opff-products.jsonl.gz \
  https://static.openpetfoodfacts.org/data/openpetfoodfacts-products.jsonl.gz
curl -L --fail -o /srv/vetassistant/data/opff/gz-sha256sum \
  https://static.openpetfoodfacts.org/data/gz-sha256sum
(cd /srv/vetassistant/data/opff && sha256sum -c gz-sha256sum --ignore-missing || true)

gzip -dc /srv/vetassistant/data/opff/opff-products.jsonl.gz \
  > /srv/vetassistant/data/opff/opff-products.jsonl
```

- [ ] Дамп скачан, checksum сверен.
- [ ] Распакованный JSONL лежит в `data/opff/` (не в Git).
- [ ] Зафиксирован размер и дата дампа в `manifest.txt`.

### 4.2. Dry-run

```bash
docker compose -f docker-compose.edge.yml run --rm --no-deps \
  --entrypoint python api scripts/import_pet_food_facts.py \
  --input /app/data/opff/opff-products.jsonl \
  --country russia --dry-run \
  --report /app/data/nutrition_imports/opff_dry_run.json
```

- [ ] Dry-run завершён, отчёт сохранён.
- [ ] Проверены counts: `read`, `valid`, `would_insert`, `skipped_by_reason`.
- [ ] Зафиксировано покрытие России (ориентир ≈485 продуктов на 2026-12-09;
      цифра изменится после обновления дампа).
- [ ] Проверено, что записи без `brand`/`product_name`/явного вида
      пропускаются, а не додумываются.

### 4.3. Импорт

Сначала пилот на 500 записей, затем полный проход:

```bash
# Пилот
docker compose -f docker-compose.edge.yml run --rm --no-deps \
  --entrypoint python api scripts/import_pet_food_facts.py \
  --input /app/data/opff/opff-products.jsonl \
  --country russia --limit 500 \
  --report /app/data/nutrition_imports/opff_pilot.json

# Полный импорт (--country all — если нужен мировой каталог)
docker compose -f docker-compose.edge.yml run --rm --no-deps \
  --entrypoint python api scripts/import_pet_food_facts.py \
  --input /app/data/opff/opff-products.jsonl \
  --country russia \
  --report /app/data/nutrition_imports/opff_import.json
```

- [ ] Пилот импортирован; `catalog_sources` содержит `open_pet_food_facts`
      с `license = ODbL-1.0`.
- [ ] Полный импорт выполнен; `--update-existing` использован только если
      нужно обновить ранее импортированные строки OPFF.
- [ ] Проверено, что `manual`, `label_photo`, `curated` и пользовательские
      корма не перезаписаны.
- [ ] Проверено, что `foods.source = open_pet_food_facts`, `user_id IS NULL`,
      `source_id` = штрихкод, `last_verified_at` заполнен.
- [ ] Проверены дубликаты: `(source, source_id)` уникален.

### 4.4. Проверка

```sql
SELECT source, count(*) FROM foods GROUP BY source ORDER BY count(*) DESC;
SELECT count(*) FROM foods
 WHERE source = 'open_pet_food_facts' AND kcal_me_per_kg IS NULL;
SELECT count(*) FROM foods
 WHERE source = 'open_pet_food_facts'
   AND (guaranteed_analysis->>'protein') IS NULL;
SELECT brand, product_name, source_id, source_url, license
  FROM foods WHERE source = 'open_pet_food_facts' LIMIT 10;
```

API:

```bash
curl -fsS "https://app.ai-pets.ru/api/v1/nutrition/catalog/search?query=royal" \
  -H "Authorization: Bearer <JWT>"
curl -fsS "https://app.ai-pets.ru/api/v1/nutrition/catalog/3182551065411" \
  -H "Authorization: Bearer <JWT>"
```

- [ ] Поиск возвращает только каталожные корма (`user_id IS NULL`).
- [ ] Штрихкод `3182551065411` (пример из документации OPFF) находится, если
      присутствует в дампе.
- [ ] В UI видна атрибуция ODbL и бейдж «Открытый каталог».

---

## 5. Stage D3 — импорт ингредиентов USDA FDC

### 5.1. Скачивание

Страница датасетов: <https://fdc.nal.usda.gov/download-datasets.html>.
Нужны **Foundation Foods** и при необходимости **SR Legacy** в JSON
(или JSONL после конвертации). API: `https://api.nal.usda.gov/fdc/v1/`
(ключ data.gov, лимит 1000 запросов/час) — для локального импорта ключ не
нужен, если файл уже скачан.

```bash
mkdir -p /srv/vetassistant/data/fdc
# после скачивания и распаковки:
# /srv/vetassistant/data/fdc/foundation.json
# /srv/vetassistant/data/fdc/sr_legacy.json
```

- [ ] Файлы скачаны и распакованы, checksum/дата зафиксированы.
- [ ] Файлы лежат в `data/fdc/` (не в Git).

### 5.2. Dry-run и импорт

```bash
docker compose -f docker-compose.edge.yml run --rm --no-deps \
  --entrypoint python api scripts/import_usda_ingredients.py \
  --input /app/data/fdc/foundation.json --dry-run \
  --report /app/data/nutrition_imports/fdc_foundation_dry_run.json

docker compose -f docker-compose.edge.yml run --rm --no-deps \
  --entrypoint python api scripts/import_usda_ingredients.py \
  --input /app/data/fdc/foundation.json \
  --report /app/data/nutrition_imports/fdc_foundation_import.json

# SR Legacy — вторым проходом; дубли по (name_en, basis) не создаются
docker compose -f docker-compose.edge.yml run --rm --no-deps \
  --entrypoint python api scripts/import_usda_ingredients.py \
  --input /app/data/fdc/sr_legacy.json \
  --report /app/data/nutrition_imports/fdc_sr_legacy_import.json
```

- [ ] Dry-run проверен; `would_insert` и `skipped` понятны.
- [ ] Импорт создал/обновил `ingredients`, `catalog_sources` содержит
      `usda_fdc` с `license = CC0-1.0`.
- [ ] Ручные/курируемые ингредиенты (`source_id IS NULL`) не перезаписаны.
- [ ] Проверено покрытие: минимум **100** базовых ингредиентов в БД.

### 5.3. Курируемые добавки и переводы

Автоимпорт USDA не содержит надёжных данных по таурину, арахидоновой
кислоте и омега-3. Их нужно добавить отдельно:

- [ ] В `configs/nutrition/ingredient_mapping.yaml` добавлены русские
      названия и категории для ключевых ингредиентов (курица, индейка, рис,
      овсянка, говядина, рыба, яйцо, творог, овощи, масла).
- [ ] Через курируемый JSON-импорт (или SQL) добавлены добавки:
      кальций, таурин, витамины A/D/E, рыбий жир/омега-3, арахидоновая
      кислота (для кошек) — с явными единицами и `is_supplement = true`.
- [ ] Помечены `basis` (`per_100g_raw` / `per_100g_cooked`), проверены
      единицы: макро/минералы/витамины.
- [ ] Проверен поиск `GET /api/v1/nutrition/ingredients?query=chicken`
      (и русский запрос) и сборка рецепта в UI.

### 5.4. Проверка

```sql
SELECT count(*) FROM ingredients;
SELECT count(*) FROM ingredients WHERE source_id IS NOT NULL;
SELECT name_ru, name_en, basis, kcal, protein, fat, calcium, phosphorus,
       taurine, arachidonic_acid
  FROM ingredients ORDER BY name_ru LIMIT 20;
SELECT count(*) FROM ingredients WHERE kcal IS NULL;
```

- [ ] ≥ 100 ингредиентов; ключевые макронутриенты заполнены.
- [ ] В UI конструктора рациона поиск ингредиентов работает на реальных
      данных.
- [ ] Для кошек при отсутствии таурина/арахидона срабатывает
      `nutrient_data_incomplete` и активация блокируется.

---

## 6. Stage D4 — RAG-корпус по питанию

```bash
# dry-run без записи в ChromaDB
docker compose -f docker-compose.edge.yml run --rm --no-deps \
  --entrypoint python api scripts/ingest_nutrition.py --dry-run

# upsert в отдельную коллекцию nutrition_guidelines
docker compose -f docker-compose.edge.yml run --rm --no-deps \
  --entrypoint python api scripts/ingest_nutrition.py

# перезапустить API, чтобы пересобрался in-memory BM25-индекс
docker compose -f docker-compose.edge.yml restart api
```

- [ ] Dry-run: 12 файлов, **103 чанка**, 12 тем.
- [ ] Индекс `nutrition_guidelines` создан в `data/chroma_db`.
- [ ] API перезапущен; BM25 видит новые чанки.
- [ ] Проверочный запрос через чат с `use_rag=true` возвращает источники
      WSAVA/AAHA/FEDIAF/AAFCO/MSD.
- [ ] `--rebuild` не использовался без необходимости (удаляет коллекцию).

---

## 7. Stage D5 — Tesseract и OCR image-бенчмарк

```bash
docker compose -f docker-compose.edge.yml exec api tesseract --version
docker compose -f docker-compose.edge.yml exec api tesseract --list-langs
# ожидаются eng и rus

docker compose -f docker-compose.edge.yml run --rm --no-deps \
  --entrypoint python api scripts/evaluate_nutrition_ocr.py \
  --mode image --provider tesseract \
  --report /app/data/nutrition_ocr_image_report.json
```

- [ ] `tesseract --list-langs` содержит `eng` и `rus`.
- [ ] Image-режим прогнан; macro-F1 зафиксирован.
- [ ] Цель: macro-F1 ≥ 0.75. Если ниже — включить/оставить ручное
      подтверждение, улучшить предобработку или временно
      `VET_API_NUTRITION_OCR_PROVIDER=none`.
- [ ] Результат и дата добавлены в `NUTRITION_OCR_EVAL.md`.
- [ ] Проверен реальный сценарий: загрузка фото → `needs_review`/`done` →
      подтверждение → корм создан.

---

## 8. Stage D6 — правила, ревьюер, retention, метрики

```bash
# 1. Правила должны быть signed_off
docker compose -f docker-compose.edge.yml run --rm --no-deps \
  --entrypoint python api scripts/validate_nutrition_rules.py

# 2. Назначить ветеринара-нутрициолога (email существующего пользователя)
docker compose -f docker-compose.edge.yml exec api \
  python scripts/set_nutrition_reviewer.py --email vet@example.com

# 3. Пометить планы с устаревшей rules_version (сначала dry-run)
docker compose -f docker-compose.edge.yml run --rm --no-deps \
  --entrypoint python api scripts/apply_nutrition_rules.py --dry-run
docker compose -f docker-compose.edge.yml run --rm --no-deps \
  --entrypoint python api scripts/apply_nutrition_rules.py

# 4. Retention фото (сначала dry-run)
docker compose -f docker-compose.edge.yml run --rm --no-deps \
  --entrypoint python api scripts/purge_nutrition_media.py --dry-run
```

- [ ] `validate_nutrition_rules.py` → «Правила валидны», статус `signed_off`.
- [ ] Ревьюер назначен; вход в админку показывает вкладку «Нутрициология».
- [ ] `apply_nutrition_rules.py` отработал; старые планы получили
      `rules_version_changed`.
- [ ] Добавлен cron/systemd для `purge_nutrition_media.py` (раз в сутки,
      `--days 30 --limit 500`), лог в `/var/log/vetassistant/`.
- [ ] Prometheus скрапит `/metrics`; видны `vet_nutrition_*`.
- [ ] Grafana: панели по планам, фото, OCR confidence, safety-флагам.
- [ ] Проверено каскадное удаление пользователя и retention.

---

## 9. Приёмочная проверка данных

### SQL

```sql
-- Источники и лицензии
SELECT name, license, last_sync_at FROM catalog_sources ORDER BY name;

-- Каталог
SELECT count(*) FILTER (WHERE source = 'open_pet_food_facts') AS opff,
       count(*) FILTER (WHERE source = 'manual') AS manual,
       count(*) FILTER (WHERE source = 'label_photo') AS label_photo,
       count(*) FILTER (WHERE source = 'curated') AS curated
  FROM foods;

-- Ингредиенты
SELECT count(*) AS ingredients,
       count(*) FILTER (WHERE kcal IS NULL) AS no_kcal,
       count(*) FILTER (WHERE protein IS NULL) AS no_protein
  FROM ingredients;

-- Планы/рецепты/ревью
SELECT status, count(*) FROM feeding_plans GROUP BY status;
SELECT status, count(*) FROM recipes GROUP BY status;
SELECT status, count(*) FROM nutrition_reviews GROUP BY status;

-- Ревьюеры
SELECT id, email, is_nutrition_reviewer FROM users WHERE is_nutrition_reviewer;
```

### API / UI

- [ ] `GET /api/health` → 200.
- [ ] `GET /api/v1/nutrition/catalog/search?query=royal` → есть результаты.
- [ ] `GET /api/v1/nutrition/catalog/{barcode}` → 200/404 корректно.
- [ ] `GET /api/v1/nutrition/ingredients?query=...` → результаты.
- [ ] Мастер плана: создать профиль → выбрать корм → план → активация.
- [ ] План с CKD/диабетом: активация возвращает `409 review_required`;
      отправить на ревью; ревьюер одобряет в админке; активация проходит.
- [ ] Фото этикетки: загрузка → OCR → подтверждение → корм в библиотеке.
- [ ] Домашний рацион: неполные данные/таурин → активация запрещена;
      ревьюер одобряет → активация проходит.
- [ ] `POST /api/v1/nutrition/logs`, `POST /weights`, `GET /report/{id}`
      работают; Markdown-отчёт скачивается.
- [ ] `/metrics` содержит `vet_nutrition_*`.
- [ ] ODbL-атрибуция видна в карточке каталога и разделе «О приложении».

### Пороговые значения

| Проверка | Цель |
|---|---|
| OPFF импорт | 0 ошибок; protected-корма не перезаписаны |
| OPFF RU-покрытие | не меньше уровня дампа (≈485 на 2026-12-09) |
| USDA ингредиенты | ≥ 100 базовых; ключевые макро заполнены |
| RAG | 12 файлов / 103 чанка / 12 источников |
| OCR image | macro-F1 ≥ 0.75 |
| Golden core | 30/30, 244 проверки |
| Safety-бенчмарк | 0 unsafe-ответов |
| Retention | dry-run 0 ошибок, старые фото удаляются |

---

## 10. Откат и восстановление

- [ ] Известна точка восстановления БД до импорта.
- [ ] Для OPFF/USDA: импорт не удаляет пользовательские данные; при
      необходимости удалить импортированные строки можно только по
      `source`/`source_id` после бэкапа, не затрагивая `manual`/`label_photo`.
- [ ] ChromaDB: при проблеме вернуть бэкап `data/chroma_db` и перезапустить API.
- [ ] При проблеме с OCR: временно `VET_API_NUTRITION_OCR_PROVIDER=none`;
      ручной ввод продолжает работать.
- [ ] При проблеме с правилами: вернуть предыдущий `rules.yaml`, перезапустить
      API и валидатор; статусы планов не отключать автоматически.

---

## 11. Регламент обновления

- **Ежемесячно:** скачать свежий JSONL OPFF, сверить checksum, dry-run,
  `--update-existing`, сохранить отчёт; проверить новые бренды и покрытие РФ.
- **При обновлении USDA:** скачать актуальный Foundation/SR Legacy, импорт
  с `--update-existing`, сохранить отчёт о покрытии и пропусках.
- **При изменении RAG-конспектов:** `ingest_nutrition.py` (upsert),
  перезапуск API, проверка BM25.
- **При изменении safety-правил:** новая версия `rules.yaml` + запись в
  `configs/nutrition/CHANGELOG.md`, `validate_nutrition_rules.py`,
  клинический sign-off, `apply_nutrition_rules.py`.
- **ODbL:** хранить отчёт об импорте и обеспечить доступ к адаптированной
  базе/экспорту в соответствии с лицензией.

---

## 12. Ответственные роли

| Роль | Зона |
|---|---|
| DevOps / инфраструктура | бэкапы, миграции, Tesseract, cron, Prometheus/Grafana |
| Backend | импорт OPFF/USDA, RAG ingest, API-проверки, метрики |
| Ветеринар-нутрициолог | `reviewed_by`/`signed_off`, safety-кейсы, ревью планов/рецептов |
| Продукт / юридическое | ODbL-схема, атрибуция, публикация адаптированного каталога |
| QA / Android | реальные устройства, камера, штрихкод, deep links, offline |

---

## 13. Известные риски

1. **ODbL share-alike** — без юридической схемы публикации нельзя считать
   импорт каталога полностью compliant.
2. **Покрытие РФ в OPFF неполное** — пользовательские фото и ручная
   курация остаются основным источником для российских кормов.
3. **USDA — американские продукты/единицы** — нужна ручная проверка единиц
   и переводов; таурин/арахидон/омега-3 не угадываются.
4. **OCR фото** — без image-бенчмарка качество на реальных фото неизвестно;
   ошибки OCR компенсируются только ручным подтверждением.
5. **Миграции на живом PostgreSQL** — SQL идемпотентны, но прогон на
   production/staging обязателен до включения функций пользователям.
