# Импорт каталога Open Pet Food Facts (T-215)

**Дата:** 2026-12-09
**Задача:** T-215 «Импорт каталога Open Pet Food Facts»
**Источники:** [Design_v2_Nutrition.md](../Design_v2_Nutrition.md) §4.7, §6.2, §6.8;
[Open Pet Food Facts](https://world.openpetfoodfacts.org/data).

## 1. Что импортируем

В таблицу `foods` попадают карточки коммерческих кормов для собак и кошек из
открытой базы Open Pet Food Facts (OPFF):

- штрихкод (`code`) → `source_id`;
- первый бренд из `brands` → `brand`;
- название продукта → `product_name`;
- вид (`dog`/`cat`/`both`) — только если он явно указан в тегах/названии;
- возрастная стадия (`puppy`, `kitten`, `adult`, `senior`, `all`);
- форма (`dry`, `wet`, `semi_moist`, `treat`, `complementary`);
- гарантированный анализ: белок, жир, клетчатка, зола, влажность;
- калорийность `kcal_me_per_kg` из `energy-kcal_100g` × 10;
- состав (`ingredients_text`) и заявление о полнорационности;
- провенанс: `source`, `source_id`, `source_url`, `license`,
  `last_verified_at`, `confidence`.

Продукты без штрихкода, бренда, названия или явного вида **не импортируются**.
Вид не угадывается: запись «pet food» без dog/cat пропускается с причиной
`unknown_species`.

Реестр источников `catalog_sources` хранит имя, URL, лицензию, ссылку на
лицензию, текст атрибуции, дату последней синхронизации и заметки.

## 2. Лицензия ODbL 1.0

OPFF распространяется под **Open Database License (ODbL) 1.0** (плюс DbCL для
содержимого; изображения — отдельно, CC-BY-SA). Для продукта это означает:

- **Атрибуция.** В UI, отчётах и экспорте указывается:
  «Contains data from Open Pet Food Facts, available under the Open Database
  License (ODbL).» со ссылкой на
  <https://opendatacommons.org/licenses/odbl/1.0/>.
- **Share-alike.** Публично используемая адаптированная база (наш каталог,
  производный от OPFF) должна быть доступна под ODbL. Внутреннее
  использование и отображение отдельных фактов с атрибуцией допустимы, но
  схему публикации нужно согласовать с юристом до production.
- **Не смешивать лицензии.** Пользовательские фото этикеток и курируемые
  данные имеют собственный статус; нельзя выдавать их за ODbL-данные или
  наоборот.
- **Keep notices.** `license`, `license_url`, `source_url` и
  `attribution_text` хранятся в БД и не удаляются при обновлении.

USDA FoodData Central — **CC0 1.0** (public domain). Запись добавлена в
`configs/nutrition/catalog_sources.yaml`, но импорт ингредиентов относится к
T-216 и здесь не реализован.

## 3. Покрытие

По данным Design v2 на 2026-12-09:

| Срез | Продуктов |
|---|---:|
| Весь OPFF | ≈ 16 373 |
| Продукты с тегом России | ≈ 485 |

Покрытие РФ неполное: многие российские корма либо отсутствуют, либо имеют
незаполненные гарантированный анализ/калорийность. Такие карточки импортируются
с меньшим `confidence`; в UI их нужно помечать «Открытый каталог» и предлагать
сфотографировать этикетку.

## 4. Ограничения

1. **Community-данные.** OPFF заполняется волонтёрами; возможны устаревшие
   состав, калорийность и штрихкоды. Перед медицинскими/нутритивными
   решениями этикетку проверяет человек.
2. **Нет гарантии полнорационности.** `is_complete` равен `True` только при
   явном заявлении `complete`/AAFCO; иначе `None`, а не `False`.
3. **Энергия только в kcal.** `energy-kcal_100g` × 10. Значения в kJ не
   пересчитываются, чтобы не выдумывать коэффициент.
4. **Нет парсинга ритейлеров и брендовых сайтов.** Только открытый дамп OPFF
   и пользовательские фото этикеток.
5. **Дедупликация по штрихкоду.** Записи без кода отбрасываются. Одинаковый
   штрихкод у другого источника (кроме protected) даёт `source_conflict`, а не
   молчаливое слияние.
6. **Формат входа MVP.** JSONL и JSON-массив. Parquet/CSV — следующий шаг.
7. **Сеть по умолчанию выключена.** `--download-sample` — явный флаг; для
  production надёжнее скачать nightly-дамп OPFF и импортировать локально.

## 5. Как запускать

```powershell
# 1. Проверить дамп без записи в БД
.venv\Scripts\python.exe scripts/import_pet_food_facts.py `
    --input data/opff/opff.jsonl --dry-run --report reports/opff_dry_run.json

# 2. Импортировать первые 500 записей по России
.venv\Scripts\python.exe scripts/import_pet_food_facts.py `
    --input data/opff/opff.jsonl --country russia --limit 500

# 3. Обновить ранее импортированные записи каталога
.venv\Scripts\python.exe scripts/import_pet_food_facts.py `
    --input data/opff/opff.jsonl --update-existing `
    --report reports/opff_import.json

# 4. Явно скачать небольшую выборку через API v3 (сеть)
.venv\Scripts\python.exe scripts/import_pet_food_facts.py `
    --download-sample --country russia --limit 20
```

Полезные флаги:

- `--database-url` — PostgreSQL/asyncpg в production, SQLite/aiosqlite локально;
- `--source-url` — переопределить URL источника в `catalog_sources`;
- `--country all` — отключить фильтр по стране;
- `--report PATH` — JSON-отчёт: counts, skipped_by_reason, top_brands,
  missing_kcal, quality_distribution, license/attribution.

Ограничения поведения:

- Импорт **не перезаписывает** `manual`, `label_photo`, `curated` и строки с
  `user_id`, даже при `--update-existing`.
- Без `--update-existing` существующие записи OPFF пропускаются
  (`already_exists`) — повторный запуск идемпотентен.
- `last_verified_at` обновляется при вставке/обновлении каталога.

## 6. Как обновлять

1. Скачать свежий дамп OPFF (JSONL) и сохранить его версионированно через DVC
   (`data/*.dvc`), не коммитить тяжёлый файл в Git.
2. Запустить `--dry-run` и сравнить отчёт с предыдущим: counts, top brands,
   missing kcal, распределение качества.
3. Запустить импорт с `--update-existing`.
4. Проверить, что пользовательские и проверенные корма не изменились:
   `source IN ('manual','label_photo','curated')` и `user_id IS NOT NULL`.
5. Обновить `catalog_sources.last_sync_at` (делается автоматически) и
   зафиксировать в отчёте дату/ETag/объём дампа.

## 7. Юридический чек-лист

- [ ] В UI и About есть атрибуция OPFF и ссылка на ODbL 1.0.
- [ ] Публичный экспорт адаптированной базы (если появится) доступен под ODbL.
- [ ] `license`, `license_url`, `attribution_text`, `source_url` хранятся для
      каждой импортированной записи.
- [ ] Пользовательские фото и курируемые данные не смешиваются с ODbL-базой
      без явной пометки.
- [ ] Условия использования OPFF и DbCL проверены на дату релиза.
- [ ] Юридическая проверка схемы хранения/публикации завершена до production
      (Design v2 §4.7, п. 4).
- [ ] Обратная отправка исправлений в OPFF — только по явному согласию
      пользователя.

## 8. Проверки

```powershell
.venv\Scripts\python.exe -m pytest tests/test_nutrition_catalog.py tests/test_nutrition_models.py -q
.venv\Scripts\python.exe -m ruff check app/nutrition/catalog.py app/nutrition/models.py scripts/import_pet_food_facts.py tests/test_nutrition_catalog.py
.venv\Scripts\python.exe -m mypy app/nutrition/catalog.py app/nutrition/models.py scripts/import_pet_food_facts.py
.venv\Scripts\python.exe scripts/import_pet_food_facts.py --help
```

Тесты не используют сеть: только локальные фикстуры и SQLite.

## 9. ODbL-экспорт (D-14)

**Зачем.** Если адаптированная база каталога (производная от OPFF)
публично используется, ODbL 1.0 требует share-alike: пользователям нужно
предоставить доступ к этой базе под ODbL с атрибуцией. Скрипт
`scripts/export_open_catalog.py` формирует такую выгрузку только из
каталожных записей (`foods.user_id IS NULL`, `source IN
('open_pet_food_facts', 'catalog')`); пользовательские, ручные
(`manual`/`label_photo`/`curated`) корма и содержимое этикеток в неё не
попадают.

**Команда:**

```powershell
# Посчитать количество записей без записи файлов
.venv\Scripts\python.exe scripts/export_open_catalog.py --dry-run `
    --report data/nutrition_imports/open_catalog_dry_run.json

# Выгрузить JSONL и рядом <output>.meta.json
.venv\Scripts\python.exe scripts/export_open_catalog.py `
    --output data/nutrition_imports/open_catalog.jsonl

# Или CSV с теми же колонками (JSON-поля сериализуются JSON-строкой)
.venv\Scripts\python.exe scripts/export_open_catalog.py --format csv `
    --output data/nutrition_imports/open_catalog.csv `
    --report data/nutrition_imports/open_catalog_report.json
```

**Что внутри:**

- строка выгрузки: `source`, `source_id`, `brand`, `product_name`,
  `species`, `life_stage`, `form`, `is_complete`, `guaranteed_analysis`,
  `kcal_me_per_kg`, `ingredients`, `aafco_statement`, `source_url`,
  `license`, `last_verified_at`, `confidence`, а также `_attribution`
  (текст атрибуции OPFF);
- рядом с файлом — `<output>.meta.json`: `license` (`ODbL-1.0`),
  `license_url`, `attribution_text`, `generated_at` (UTC), `count`,
  `sources`;
- `--limit N` ограничивает число записей, `--dry-run` только считает,
  `--report PATH` пишет JSON-отчёт о запуске без содержимого строк.

**Важно:** выгрузка — техническая заготовка для исполнения ODbL. Схему
публикации (где и как публикуется адаптированная база, формулировки
атрибуции, сроки обновления экспорта) необходимо согласовать с юристом до
production (D-03/D-14, `NUTRITION_DATA_TODO.md` §2.4 и §11).
