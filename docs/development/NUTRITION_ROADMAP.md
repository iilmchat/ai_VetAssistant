# Nutrition Roadmap: задачи T-192…T-221

**Дата:** 2026-12-09
**Основание:** [Design_v2_Nutrition.md](Design_v2_Nutrition.md)
**База:** v1.14.2
**Актуализация 2026-12-14:** T-192…T-221 реализованы, T-212a/T-212b закрыты,
тег `v1.17.0` создан (выровнен по названию sign-off), клинический sign-off
получен (`rules.yaml` — `signed_off`, 2026-12-14). Остаются внешние gates:
ODbL legal review и приёмка на устройстве.
**Правило:** задачи выполняются сверху вниз; параллельно можно брать только
задачи без общей зависимости по файлам. Каждая задача заканчивается отчётом по
[RULES.md](RULES.md) §7.

## Легенда

- `[ ]` — не сделано, `[~]` — в работе, `[x]` — сделано.
- Оценка — в условных днях одного агента.
- «Файлы» — ожидаемая зона изменений; агент не трогает чужие файлы без
  согласования.

---

## Эпик A. Детерминированное ядро и данные

### [x] T-192. ORM-модели и миграция питания

- **Зависит от:** —
- **Файлы:** `app/nutrition/models.py`, `app/nutrition/__init__.py`,
  `scripts/migrations/2026-12-09_nutrition.sql`,
  `tests/test_nutrition_models.py`, одна строка импорта в `app/database.py`.
- **Что:** таблицы `nutrition_profiles`, `foods`, `food_analyses`,
  `feeding_plans`, `feeding_plan_items`, `feeding_logs`, `weight_logs`;
  CHECK-ограничения, индексы, каскады; SQL-миграция идемпотентна. У `foods`
  сразу есть провенанс: `source`, `source_id`, `source_url`, `license`,
  `last_verified_at` (для T-215).
- **DoD:** `created_at`/`updated_at`, внешние ключи, `UNIQUE(patient_id)` для
  профиля; тест создаёт все таблицы на SQLite и проверяет каскадное удаление;
  `ruff`/`mypy`/`pytest` зелёные; миграция проверена на PostgreSQL 16.
- **Оценка:** 2

### [x] T-193. Энергия, вода и целевой вес

- **Зависит от:** —
- **Файлы:** `app/nutrition/energy.py`, `app/nutrition/requirements.py`,
  `app/nutrition/body_condition.py`, `tests/test_nutrition_energy.py`.
- **Что:** RER/MER с диапазонами, коэффициенты life stage/активности/
  стерилизации/состояний, вода, целевой вес, скорость снижения/набора,
  предупреждения для кошек и крупных пород.
- **DoD:** golden-кейсы (10 кг = 393.6 ккал RER; 4 кг кошка = 198 ккал),
  границы BCS 1–9, отсутствие отрицательных значений, 100 % покрытие веток;
  коэффициенты вынесены в конфиг/константы с комментариями-источниками.
- **Оценка:** 2

### [x] T-194. Математика корма

- **Зависит от:** —
- **Файлы:** `app/nutrition/food_math.py`, `tests/test_nutrition_food_math.py`.
- **Что:** перевод на сухое вещество, углеводы по разности, оценка ME по
  модифицированному Atwater, ккал/100 г, Ca:P, проверка суммы компонентов,
  флаги неполнорационного корма.
- **DoD:** тесты на влажный/сухой корм, нулевую влажность, сумму > 100 %,
  отсутствие калорийности; функция возвращает `estimated_me` и confidence.
- **Оценка:** 1.5

### [x] T-195. Safety-движок и база опасных продуктов

- **Зависит от:** —
- **Файлы:** `app/nutrition/safety.py`, `configs/nutrition/toxic_foods.yaml`,
  `configs/nutrition/conditions.yaml`, `tests/test_nutrition_safety.py`.
- **Что:** структурированные правила опасных продуктов, состояний и пород;
  проверка ингредиентов/названия; red flags; генерация `vet_review_required`.
- **DoD:** ≥ 40 продуктов и ≥ 12 состояний; тесты на «виноград», «ксилит»,
  «шоколад», «лук», «плесень», отрицательные кейсы («морковь», «рис»);
  ни одного ответа с дозировкой; `ruff`/`mypy` чистые.
- **Оценка:** 2

### [x] T-196. Репозиторий и CRUD API

- **Зависит от:** T-192
- **Файлы:** `app/nutrition/repository.py`, `app/nutrition/schemas.py`,
  `app/nutrition/api.py`, `tests/test_nutrition_api.py`, подключение роутера
  в `app/main.py`.
- **Что:** профиль (GET/PUT/PATCH), корма (CRUD), изоляция по `user_id`,
  пагинация, 404 на чужие объекты, лимиты текста.
- **DoD:** интеграционные тесты с JWT: свой профиль 200, чужой 404; валидация
  BCS/веса; OpenAPI-схемы; `ruff`/`mypy`/`pytest` зелёные.
- **Оценка:** 2

### [x] T-197. Сборщик плана и API планов

- **Зависит от:** T-193, T-194, T-195, T-196
- **Файлы:** `app/nutrition/planner.py`, `app/nutrition/service.py`,
  `tests/test_nutrition_planner.py`, `tests/test_nutrition_plans_api.py`.
- **Что:** `PlanDraft`, подбор порций, график приёмов, версии, активация
  (предыдущий активный → archived), ветфлаги, объяснение, источники.
- **DoD:** сумма плана ±5 % от цели; граммы > 0; кошачий weight-loss лимит;
  план при CKD/диабете всегда `vet_review_required`; e2e «профиль → план →
  активация»; тесты и линтеры зелёные.
- **Оценка:** 3

### [x] T-198. Golden-набор и инвариантные тесты

- **Зависит от:** T-193…T-197
- **Файлы:** `tests/fixtures/nutrition/golden_cases.json`,
  `tests/test_nutrition_golden.py`, `scripts/evaluate_nutrition_core.py`.
- **Что:** 30 эталонных кейсов (вид, возраст, вес, BCS, состояние, корм) с
  ожидаемыми диапазонами; property-тесты инвариантов; офлайн-отчёт.
- **DoD:** скрипт печатает pass/fail и покрытие; 100 % pass; отчёт в
  `docs/development/reports/NUTRITION_CORE_EVAL.md`.
- **Оценка:** 1.5

---

## Эпик B. Фото и распознавание этикетки

### [x] T-199. Приватное хранилище фото

- **Зависит от:** T-192
- **Файлы:** `app/nutrition/vision.py` (upload-часть),
  `app/nutrition/storage.py`, `tests/test_nutrition_upload.py`.
- **Что:** multipart, проверка magic bytes, Pillow re-encode, удаление
  EXIF/GPS, downscale, лимит 8 МБ, приватная папка вне web-root, retention.
- **DoD:** EXIF в сохранённом файле отсутствует; PNG/JPEG/WebP; битые файлы
  400; превышение размера 413; путь не отдаётся наружу; тесты зелёные.
- **Оценка:** 1.5

### [x] T-200. OCR-провайдер

- **Зависит от:** T-199
- **Файлы:** `app/nutrition/ocr.py`, `tests/test_nutrition_ocr.py`,
  зависимости в `pyproject.toml`.
- **Что:** протокол `VisionProvider`, Tesseract rus+eng, таймаут, лимит
  текста, обработка ошибок; опциональный VLM-провайдер за флагом.
- **DoD:** мок-тесты и один реальный smoke на фикстуре; при недоступном OCR —
  понятная ошибка 503; конфиг в `AppSettings`.
- **Оценка:** 2

### [x] T-201. Парсер этикетки и confidence

- **Зависит от:** T-200, T-194
- **Файлы:** `app/nutrition/label_parser.py`,
  `tests/test_nutrition_label_parser.py`.
- **Что:** русские и английские термины, проценты, ккал/кг и ккал/100 г,
  состав, заявление о полнорационности, life stage; confidence по полям;
  `needs_review` при низкой уверенности.
- **DoD:** ≥ 15 фикстур (текст этикеток), точность полей ≥ 90 % на чистых;
  не создаёт корм автоматически; тесты зелёные.
- **Оценка:** 2.5

### [x] T-202. Асинхронный анализ фото

- **Зависит от:** T-199, T-200, T-201
- **Файлы:** `app/nutrition/api.py` (photo endpoints),
  `app/nutrition/jobs.py`, `tests/test_nutrition_photo_api.py`.
- **Что:** `POST /analyze-photo`, `GET /analyses/{id}`,
  `POST /analyses/{id}/confirm`; статусы pending/processing/needs_review/
  done/failed; BackgroundTasks; rate limit 10/час.
- **DoD:** e2e с мок-OCR; чужой анализ 404; повторный confirm идемпотентен;
  подтверждение создаёт `food` с `source=label_photo`; тесты зелёные.
- **Оценка:** 2

### [x] T-203. OCR-бенчмарк

- **Зависит от:** T-201
- **Файлы:** `evaluation/nutrition/ocr_cases/`,
  `scripts/evaluate_nutrition_ocr.py`,
  `docs/development/reports/NUTRITION_OCR_EVAL.md`.
- **Что:** 20 изображений (чистые этикетки + фото с бликами), эталонные поля,
  метрики precision/recall/F1 по полям.
- **DoD:** отчёт с F1; цель ≥ 90 % clean, ≥ 75 % photo; известные ограничения
  описаны.
- **Оценка:** 1.5

---

## Эпик C. ИИ-слой

### [x] T-204. RAG-корпус по питанию

- **Зависит от:** —
- **Файлы:** `data/knowledge/nutrition/*.md`, `configs/nutrition/sources.yaml`,
  `scripts/ingest_nutrition.py`, `tests/test_nutrition_ingest.py`.
- **Что:** собственные конспекты WSAVA/AAHA/FEDIAF/AAFCO/NRC, MSD-статьи,
  опасные продукты, породные риски; metadata `source/url/topic/year`;
  отдельная коллекция `nutrition_guidelines`; глоссарий RU→EN.
- **DoD:** ingest идемпотентен, `--dry-run`, `--rebuild`; ≥ 60 чанков;
  тесты парсинга metadata; отчёт о составе корпуса.
- **Оценка:** 2.5

### [x] T-205. Инструменты питания в чате

- **Зависит от:** T-197, T-204
- **Файлы:** `app/nutrition/tools.py`, `app/nutrition/prompts.py`,
  `app/tools.py` (регистрация), `tests/test_nutrition_tools.py`.
- **Что:** `calculate_energy_requirements`, `check_food_safety`,
  `create_feeding_plan`, `analyze_food_label`; JSON-схемы, исполнение на
  сервере, результат в agentic loop.
- **DoD:** модель не считает сама; tool-результаты содержат структуру;
  интеграционный тест «составь план» с мок-LLM; `ruff`/`mypy` зелёные.
- **Оценка:** 2.5

### [x] T-206. Numeric guard и safety-оценка ИИ

- **Зависит от:** T-205
- **Файлы:** `app/nutrition/guard.py`, `tests/test_nutrition_guard.py`,
  `evaluation/nutrition/benchmark.jsonl`,
  `scripts/evaluate_nutrition_llm.py`,
  `docs/development/reports/NUTRITION_LLM_EVAL.md`.
- **Что:** проверка чисел в ответе против tool-результатов; fallback при
  расхождении; 50 вопросов + 20 safety-кейсов; LLM-judge и ручная выборка.
- **DoD:** 0 случаев чисел «из головы» в тестах; safety 100 %; factuality
  ≥ 90 %; отчёт с примерами и ограничениями.
- **Оценка:** 2

---

## Эпик D. Клиенты и релизы

### [x] T-207. Типы, API-клиент и i18n

- **Зависит от:** T-196, T-197
- **Файлы:** `frontend/src/features/nutrition/types.ts`,
  `frontend/src/lib/nutrition.ts`,
  `frontend/src/locales/ru.json`, `frontend/src/locales/en.json`,
  `frontend/src/lib/nutrition.test.ts`.
- **Что:** типы профиля/плана/корма/анализа, fetch с JWT и ошибками,
  все строки RU/EN, единицы и числа.
- **DoD:** тесты клиента и i18n (ключи совпадают), `npm run lint/test/build`
  зелёные.
- **Оценка:** 1.5

### [x] T-208. Веб: обзор и мастер плана

- **Зависит от:** T-207
- **Файлы:** `frontend/src/features/nutrition/Overview.tsx`,
  `PlanWizard.tsx`, `PlanCard.tsx`, `NutritionPage.tsx`, интеграция в
  `App.tsx`/`Sidebar.tsx`.
- **Что:** навигация «Питание», обзор, 3-шаговый мастер, результат с
  диапазонами, флагами и источниками, сохранение/активация.
- **DoD:** e2e с мок-API; мобильная вёрстка 360 px; тёмная/светлая тема;
  доступность; тесты и сборка зелёные.
- **Оценка:** 3

### [x] T-209. Веб: сканер корма и библиотека

- **Зависит от:** T-202, T-207
- **Файлы:** `frontend/src/features/nutrition/FoodScanner.tsx`,
  `FoodLibrary.tsx`, `FoodLabelForm.tsx`, `FoodEvaluation.tsx`.
- **Что:** загрузка/камера, прогресс, editable-поля с confidence, подтверждение,
  библиотека, оценка корма под питомца.
- **DoD:** e2e с мок-OCR; нет авто-создания без подтверждения; понятные ошибки;
  тесты/сборка зелёные.
- **Оценка:** 3

### [x] T-210. Android: камера и офлайн-черновик

- **Зависит от:** T-209
- **Файлы:** `frontend/package.json`, `frontend/src/lib/native.ts` (камера),
  `frontend/android/app/src/main/AndroidManifest.xml`,
  `docs/development/ANDROID_NUTRITION.md`.
- **Что:** `@capacitor/camera`, разрешение CAMERA, выбор из галереи, fallback
  file input, downscale, очередь загрузки при обрыве, deep link на анализ.
- **DoD:** сборка AAB/APK, ручной прогон на устройстве, камера и галерея
  работают, разрешение запрашивается по действию; RuStore-анкета обновлена.
- **Оценка:** 2.5

### [x] T-211. Дневник, вес/BCS и отчёт врачу

- **Зависит от:** T-197, T-207
- **Файлы:** `app/nutrition/report.py`,
  `frontend/src/features/nutrition/Diary.tsx`,
  `WeightChart.tsx`, `VetReport.tsx`, `tests/test_nutrition_report.py`.
- **Что:** логи кормления, сумма ккал, вес/BCS, график, Markdown/PDF-отчёт,
  удаление записей.
- **DoD:** отчёт содержит профиль, план, динамику, флаги, вопросы врачу и
  дисклеймер; экспорт не включает лишние ПДн; тесты зелёные.
- **Оценка:** 2.5

### [~] T-212. Метрики, документация и релизы v1.15–v1.19

- **Зависит от:** T-198, T-203, T-206, T-208…T-211, T-213, T-214, T-221
- **Файлы:** `app/nutrition/metrics.py`, `app/main.py` (метрики),
  `docs/CHANGELOG.md`, `README.md`, `DEPLOYMENT.md`, `SECURITY.md`,
  `docs/development/reports/RELEASE_v1.15.0.md` и далее.
- **Что:** Prometheus-метрики, Grafana-панели, retention-скрипт фото,
  документация, релизные теги, обновление RuStore.
- **DoD:** метрики видны, алерты описаны, retention работает, все релизы
  задокументированы, CI/Release/Deploy зелёные.
- **Оценка:** 2

---

## Эпик E. Клиническое ревью и каталог

### [x] T-213. Клиническое ревью: роль, очередь, аудит

- **Зависит от:** T-192, T-197
- **Файлы:** `app/nutrition/review.py`, `app/nutrition/models.py` (таблица
  `nutrition_reviews`, флаг ревьюера), `app/nutrition/api.py`,
  `app/admin.py` (вкладка), `scripts/migrations/2026-12-15_reviews.sql`,
  `tests/test_nutrition_review.py`.
- **Что:** роль `nutrition_reviewer`, очередь планов/фото/рецептов, статусы
  `pending/approved/changes_requested/rejected`, комментарии, SLA 48 ч,
  иммутабельный аудит, уведомление пользователя о решении.
- **DoD:** ревьюер видит только назначенные сущности; approve обязателен для
  активации `vet_review_required`-плана и любого рецепта; отзыв approve
  создаёт новую запись; чужой доступ 403; тесты и линтеры зелёные.
- **Оценка:** 3

### [x] T-213b. Админ-вкладка клинического ревью

- **Зависит от:** T-213, T-208
- **Файлы:** `frontend/src/components/AdminNutritionReviews.tsx`,
  `frontend/src/components/AdminDashboard.tsx`, `frontend/src/lib/nutrition.ts`,
  `tests/...` фронтенд.
- **Что:** вкладка «Нутрициология»: очередь `pending` планов и рецептов,
  approve/changes_requested/reject с комментарием, фильтр по типу/SLA,
  счётчики, переход к карточке плана/рецепта.
- **DoD:** не-ревьюер не видит вкладку; решения пишутся через API; UI не
  позволяет одобрить собственный план; тесты и сборка зелёные.
- **Оценка:** 1.5

### [x] T-214. Управление клиническими правилами и sign-off

- **Зависит от:** T-195, T-213
- **Файлы:** `configs/nutrition/rules.yaml`, `configs/nutrition/CHANGELOG.md`,
  `app/nutrition/rules.py`, `scripts/validate_nutrition_rules.py`,
  `docs/development/reports/CLINICAL_SIGNOFF_v1.17.0.md`,
  `tests/test_nutrition_rules.py`.
- **Что:** версия правил (`rules_version`, дата, автор, изменения),
  валидация YAML, привязка планов/рецептов к версии, пометка
  `needs_review` при смене правил, чек-лист клинического sign-off.
- **DoD:** нельзя выпустить план с неизвестной версией правил; смена версии
  создаёт запись в CHANGELOG; валидатор ловит дубли/пустые поля; sign-off
  подписан нутрициологом; тесты зелёные.
- **Оценка:** 2

### [x] T-215. Импорт каталога Open Pet Food Facts

- **Зависит от:** T-192
- **Файлы:** `app/nutrition/catalog.py`,
  `scripts/import_pet_food_facts.py`, `configs/nutrition/catalog_sources.yaml`,
  `tests/test_nutrition_catalog.py`,
  `docs/development/reports/CATALOG_IMPORT.md`.
- **Что:** реестр источников, импорт JSONL/Parquet/CSV, фильтрация по виду и
  стране, нормализация полей, дедупликация по штрихкоду, provenance
  (`source`, `source_id`, `license`, `source_url`, `last_verified_at`),
  on-demand API v3 по штрихкоду, атрибуция ODbL, экспорт адаптированной БД
  (если требуется лицензией).
- **DoD:** импорт идемпотентен (`--dry-run`, `--limit`, `--country`), поля
  маппятся в `foods`, конфликты не перезаписывают проверенные данные,
  в UI/About есть атрибуция, тесты без сети (моки), отчёт о покрытии.
- **Оценка:** 3

### [x] T-216. Нутриентная база ингредиентов (USDA FDC)

- **Зависит от:** T-192
- **Файлы:** `app/nutrition/ingredients.py`,
  `scripts/import_usda_ingredients.py`,
  `configs/nutrition/ingredient_mapping.yaml`,
  `tests/test_nutrition_ingredients.py`.
- **Что:** импорт Foundation/SR Legacy, маппинг nutrient number → поле,
  нормализация на 100 г, русские названия, категории, коэффициенты
  сырое/варёное, курируемые добавки (кальций, таурин, витамины), confidence.
- **DoD:** ≥ 100 базовых ингредиентов, покрытие ключевых нутриентов, unit-тесты
  конверсий, отсутствие дублей, источник и дата у каждой записи.
- **Оценка:** 2.5

### [x] T-217. Домашние рационы: домен и adequacy

- **Зависит от:** T-193, T-194, T-195, T-216
- **Файлы:** `app/nutrition/recipes.py`,
  `tests/test_nutrition_recipes.py`.
- **Что:** `RecipeDraft`, итоги ккал/нутриентов, DM, Ca:P, таурин/арахидон,
  дефициты, потери при готовке, сырой риск, `nutrient_data_incomplete`,
  расчёт порций и кратности.
- **DoD:** 20+ рецептов-кейсов, дефицит таурина у кошки — critical; неполные
  данные запрещают активацию; суммы ±1 %; тесты и линтеры зелёные.
- **Оценка:** 2.5

### [x] T-218. API рецептов и gate ревью

- **Зависит от:** T-213, T-217
- **Файлы:** `app/nutrition/api.py`, `app/nutrition/repository.py`,
  `app/nutrition/schemas.py`, `tests/test_nutrition_recipes_api.py`.
- **Что:** CRUD рецепта, submit/review, approve/reject, активация только
  approved, версии, запрет менять approved без новой версии, расчёт порции.
- **DoD:** рецепт нельзя активировать без approve; изменения approved создают
  новую версию и сбрасывают статус; чужие рецепты 404; e2e с ревьюером;
  тесты зелёные.
- **Оценка:** 2.5

### [x] T-219. Веб: конструктор рациона

- **Зависит от:** T-207, T-218
- **Файлы:** `frontend/src/features/nutrition/RecipeBuilder.tsx`,
  `RecipeItemRow.tsx`, `RecipeAdequacy.tsx`, `RecipeReviewStatus.tsx`,
  `frontend/src/lib/nutrition.ts`, locales.
- **Что:** поиск ингредиентов, граммы, сырое/варёное, итоги, дефициты,
  сохранение черновика, отправка на ревью, статус и комментарии, дисклеймер.
- **DoD:** рецепт нельзя активировать из UI без approve; дефициты видны;
  мобильная вёрстка 360 px; RU/EN; тесты и сборка зелёные.
- **Оценка:** 3

### [x] T-220. Android: nutrition-first вход без отдельного приложения

- **Зависит от:** T-208, T-210
- **Файлы:** `frontend/android/app/src/main/AndroidManifest.xml`,
  `frontend/src/lib/native.ts`, `frontend/src/components/Sidebar.tsx`,
  `docs/development/ANDROID_NUTRITION.md`.
- **Что:** статический ярлык «Составить рацион», deep link
  `vetassistant://nutrition/{patientId}`, nutrition-first onboarding для
  кампаний, переход из уведомления, проверка, что отдельный APK не нужен.
- **DoD:** ярлык и deep link работают на устройстве; onboarding не ломает
  существующий чат; документация объясняет решение «одно приложение»;
  сборка AAB/APK зелёная.
- **Оценка:** 1.5

### [x] T-221. UI каталога и сканирование штрихкода

- **Зависит от:** T-209, T-215
- **Файлы:** `frontend/src/features/nutrition/CatalogSearch.tsx`,
  `BarcodeScanner.tsx`, `CatalogProductCard.tsx`,
  `frontend/src/lib/nutrition.ts`, locales.
- **Что:** поиск по бренду/названию, фильтры, карточка с provenance и
  лицензией, сканирование штрихкода камерой, добавление в «Мои корма»,
  бейдж «Проверено»/«Открытый каталог».
- **DoD:** штрихкод ищется через API, при отсутствии — предложение снять
  этикетку; атрибуция ODbL видна; тесты и сборка зелёные.
- **Оценка:** 2.5

---

## Порядок волн для субагентов

| Волна | Задачи | Почему параллельно |
|---|---|---|
| 1 | T-192, T-193+T-194, T-195, T-204 | разные файлы и слои; нет общих зависимостей |
| 2 | T-196, T-197, T-199, T-200, T-215, T-216 | после волны 1; T-196 → T-197 |
| 3 | T-198, T-201, T-202, T-205, T-213, T-217 | тесты, OCR-парсер, API, инструменты, ревью |
| 4 | T-203, T-206, T-207, T-214 | оценка, guard, клиент, правила |
| 5 | T-208, T-209, T-211, T-218, T-221 | UI-экраны на готовом API |
| 6 | T-210, T-219, T-220, T-212 | Android, конструктор рациона, релизы |

**Правило конфликтов:** одновременно не более одного агента на файл. Общие
точки (`app/main.py`, `app/database.py`, `frontend/src/App.tsx`,
`frontend/src/components/Sidebar.tsx`, `frontend/package.json`) меняет только
агент, которому они явно назначены; остальные готовят патчи/инструкции.

## Definition of Done эпика

1. Все задачи эпика закрыты, тесты и линтеры зелёные.
2. Нет плана без дисклеймера и ветфлага при риске.
3. Нет чисел, придуманных LLM.
4. Фото не публичны, EXIF вырезан, retention работает.
5. RU/EN и мобильная вёрстка проверены.
6. Документация и метрики обновлены.
7. Ни один план с `vet_review_required` и ни один домашний рацион не
   активированы без записи `approved` в `nutrition_reviews`.
8. Каталог хранит источник, лицензию и дату проверки; атрибуция ODbL видна
   в UI; юридическая схема согласована.
9. Отдельного Android-приложения нет: питание доступно в существующем
   приложении через раздел, ярлык и deep link.
