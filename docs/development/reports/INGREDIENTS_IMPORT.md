# Импорт нутриентной базы ингредиентов USDA FDC (T-216)

Документ описывает источник, лицензию, единицы, ограничения и порядок
обновления таблицы `ingredients` для домашних рационов собак и кошек.

## Источник и лицензия

- **USDA FoodData Central (FDC)**: <https://fdc.nal.usda.gov/>.
- **Скачивание датасетов**: <https://fdc.nal.usda.gov/download-datasets.html>.
  Для ингредиентов нужны, прежде всего, **Foundation Foods** и
  **SR Legacy**; Branded Foods для базовых ингредиентов обычно не нужен.
  FDC отдаёт bulk-архивы с JSON/CSV, а также поисковый API.
- **Лицензия**: CC0 1.0 (public domain),
  <https://creativecommons.org/publicdomain/zero/1.0/>.
- **Обязательная атрибуция** в `catalog_sources.attribution_text`:
  `U.S. Department of Agriculture, Agricultural Research Service. FoodData Central.`

Импорт не ходит в сеть: скачайте архив вручную и передайте локальный файл
через `--input`.

## Единицы и базис

FDC хранит состав **на 100 г продукта**. Импортёр переносит значения без
пересчёта, поэтому единицы в `ingredients` такие же, как в источнике:

| Поле | Единица FDC |
|---|---|
| `water`, `protein`, `fat`, `fiber`, `ash` | г / 100 г |
| `kcal` | ккал / 100 г |
| `calcium`, `phosphorus`, `zinc`, `iron`, `copper` | мг / 100 г |
| `vitamin_a` | µg RAE / 100 г (nutrient number 320) |
| `vitamin_d` | µg / 100 г (328) |
| `vitamin_e` | мг / 100 г (323) |
| `taurine`, `arachidonic_acid`, `omega3` | только если единица явно указана в исходнике |

`basis` определяет состояние продукта:

- `per_100g_raw` — по умолчанию;
- `per_100g_cooked` — если в `description` есть `cooked` или `boiled`;
- `per_100g_dry` — зарезервирован для сухих концентратов/добавок.

Вес и влажность не пересчитываются в сухое вещество: расчёт DM выполняет
доменный слой рецептов (T-217), а не импортёр.

## Ограничения

1. **Американские продукты и единицы.** FDC описывает продукты питания США;
   названия и сорта могут не совпадать с российскими. Русские названия — из
   `configs/nutrition/ingredient_mapping.yaml`.
2. **Сырое/варёное.** Для одного продукта в FDC могут быть отдельные записи
   `raw` и `cooked`; импортёр различает их по описанию и хранит обе как
   разные `(name_en, basis)`.
3. **Витамины в IU/µg.** Некоторые записи FDC могут отдавать витамины в IU.
   Импортёр не конвертирует IU в µg автоматически: такие значения нужно
   проверять вручную перед клиническим использованием. В отчёте видно
   покрытие витаминов.
4. **Таурин, арахидоновая кислота, омега-3.** В FDC нет стабильных
   стандартных nutrient number для этих полей. Импортёр заполняет их только
   при наличии **явного** верхнеуровневого поля (`taurine`,
   `arachidonic_acid`, `omega3`) или явного названия нутриента (`Taurine`,
   `Arachidonic`, `Omega-3`). Суммы EPA/DHA не складываются в омега-3
   автоматически, чтобы не выдавать расчёт за измеренное значение.
5. **Неполные записи.** Запись пропускается, если нет `description` или нет
   ни калорийности, ни белка/жира. Остальные пропуски нутриентов остаются
   `NULL`, а не нулями.
6. **Качество.** `confidence` — доля ключевых нутриентов (kcal, белок, жир,
   минералы/витамины), а не оценка достоверности лабораторного анализа.
7. **Ручные записи.** Строки с `source_id IS NULL` считаются ручными или
   курируемыми: импортёр их не перезаписывает даже с `--update-existing`.

## Запуск

```powershell
# 1. Проверить локальный дамп без записи в БД
.venv\Scripts\python.exe scripts/import_usda_ingredients.py `
    --input data/fdc_foundation.json --dry-run `
    --report reports/ingredients_dry_run.json

# 2. Импортировать первые 500 записей
.venv\Scripts\python.exe scripts/import_usda_ingredients.py `
    --input data/fdc_foundation.json --limit 500

# 3. Импорт с явным URL БД и отчётом
.venv\Scripts\python.exe scripts/import_usda_ingredients.py `
    --input data/fdc_sr_legacy.jsonl `
    --database-url "postgresql+asyncpg://vet:vet@localhost/vetassistant" `
    --report reports/ingredients_import.json
```

Поддерживаются JSON-массив, JSON-объект с ключами `foods`,
`FoundationFoods`, `SRLegacyFoods`, `BrandedFoods`, а также JSONL/NDJSON.
JSONL читается построчно, запись идёт батчами по 100 строк.

### Повторное обновление

```powershell
.venv\Scripts\python.exe scripts/import_usda_ingredients.py `
    --input data/fdc_foundation.json --update-existing
```

- без `--update-existing` уже импортированные пары `(name_en, basis)`
  пропускаются как `already_exists`;
- с `--update-existing` обновляются только строки, у которых
  `source_id = usda_fdc` **и** совпадает `source_ref` (fdcId);
- строки других источников и ручные записи получают
  `protected_source`/`source_conflict` и не меняются.

## Отчёт

`--report PATH` пишет JSON:

- `counts`: прочитано, валидно, вставлено/обновлено (или would_*);
- `skipped_by_reason`: `missing_name`, `missing_nutrients`,
  `duplicate_in_input`, `already_exists`, `protected_source`,
  `source_conflict`;
- `categories`: распределение по meat/fish/dairy/…;
- `missing_key_nutrients`: сколько валидных записей без каждого ключевого
  нутриента;
- `quality_distribution`: корзины `confidence`;
- `mapping`: число переводов, сколько записей получили русское название и
  покрытие;
- `license`: имя, URL и attribution.

## Схема БД

Миграция: `scripts/migrations/2026-12-15_ingredients.sql` (PostgreSQL 16,
идемпотентна). Применяется **после** `2026-12-15_catalog.sql`, потому что
`ingredients.source_id` ссылается на `catalog_sources(id)`.

Откат удаляет только таблицу ингредиентов:

```sql
DROP TABLE IF EXISTS ingredients;
```

## Обновление базы

1. Скачать свежий Foundation/SR Legacy с
   <https://fdc.nal.usda.gov/download-datasets.html>.
2. Прогнать `--dry-run` и сравнить `counts`, `skipped_by_reason` и
   `missing_key_nutrients` с предыдущим отчётом.
3. Запустить импорт с `--update-existing`.
4. Проверить, что выросло покрытие ключевых нутриентов, а число
   `protected_source`/`source_conflict` не увеличилось неожиданно.
5. Сохранить отчёт в `docs/development/reports/` или в артефактах релиза.
