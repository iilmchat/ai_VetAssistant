# Release v1.17.0 - Nutrition Core & Clinical Review (release candidate)

**Дата подготовки:** 2026-12-10
**Статус:** тег `v1.17.0` создан вместе с релизным коммитом. Клинический
sign-off получен 2026-12-14 (правила `2026.12.1` — `signed_off`). Релиз
выровнен по названию sign-off и заменяет release candidate `v1.15.0` (тег
оставлен в истории). Выкладка в production — после закрытия оставшегося
чек-листа (ODbL, миграции, устройство).
**База:** v1.14.2
**Ветка:** `main`

---

## 1. Что входит в релиз

| Блок | Задачи | Результат |
|---|---|---|
| Nutrition Core | T-192…T-198 | модели и миграции, RER/MER, вода, BCS, food math, safety, планы, golden 30/30 |
| Фото и OCR | T-199…T-203 | приватное хранилище, Tesseract `rus+eng`, парсер этикеток, асинхронный анализ, OCR-бенчмарк |
| Каталог и ингредиенты | T-215, T-216, T-221 | OPFF (ODbL), USDA FDC (CC0), поиск, штрихкод, карточка с лицензией |
| ИИ-слой | T-204…T-206 | RAG `nutrition_guidelines`, 4 инструмента, numeric guard, офлайн-бенчмарк 50 + 20 |
| Клиническое ревью | T-213, T-213b, T-214 | роль reviewer, очередь, approve/reject, аудит, `rules_version`, админ-вкладка |
| Домашние рационы | T-217…T-219 | adequacy, дефициты, API submit/approve/activate, веб-конструктор |
| Дневник и отчёт | T-211 | логи, вес/BCS, график, Markdown-отчёт врачу |
| Android | T-210, T-220 | камера, офлайн-очередь, ярлык и deep link, без отдельного APK |
| Метрики и retention | T-212a | 9 метрик `vet_nutrition_*`, `purge_nutrition_media.py`, `apply_nutrition_rules.py` |
| Документация | T-212b | README, CHANGELOG, DEPLOYMENT, SECURITY, user guide, этот отчёт |

Подробности — в [CHANGELOG.md](../../CHANGELOG.md) §`[1.17.0]`.

---

## 2. Чек-лист релиза

### Тесты и линтеры

- [ ] Backend: `pytest -q` — зелёный (на 2026-12-10 собрано **1622** теста).
- [ ] Frontend: `npm test -- --run` — зелёный (**283** теста, 23 файла).
- [ ] `ruff check .` — чисто.
- [ ] `mypy app` — чисто.
- [ ] `npm run lint` и `npm run build` — без ошибок.
- [ ] Офлайн-оценки: core 30/30, OCR text macro-F1 ≥ 0.90, LLM safety 100 %.

### Миграции

- [ ] Бэкап PostgreSQL снят и проверен.
- [ ] Применены по порядку: `2026-12-09_nutrition` → `2026-12-15_catalog`
      → `2026-12-15_ingredients` → `2026-12-20_nutrition_reviews`
      → `2026-12-20_rules_version` → `2026-12-20_recipes`.
- [ ] Проверены таблицы `nutrition_*`, `catalog_sources`, `ingredients`,
      `recipes`, `recipe_items`, `nutrition_reviews` и колонка
      `users.is_nutrition_reviewer`.
- [ ] Откат проверен на копии БД (drop в обратном порядке).

### Клинический sign-off

- [x] `configs/nutrition/rules.yaml` переведён из `draft` в `reviewed` /
      `signed_off` (2026-12-14).
- [x] [CLINICAL_SIGNOFF_v1.17.0.md](CLINICAL_SIGNOFF_v1.17.0.md) заполнен и
      подписан ветеринаром-нутрициологом (подтверждено владельцем продукта).
- [x] Safety-кейсы 1–12 проверены, дозировок и лечебных диет нет.
- [x] Формулы RER/MER, Ca:P, таурин/арахидон и пороги BCS подтверждены.
- [x] Тексты дисклеймеров и ветфлагов согласованы.

### ODbL / юридическая проверка

- [ ] Схема хранения и публикации адаптированного каталога согласована с
      юристом.
- [ ] Атрибуция OPFF и ссылка на ODbL видны в UI и отчётах.
- [ ] `license`, `license_url`, `attribution_text`, `source_url` хранятся
      для каждой импортированной записи.
- [ ] Пользовательские фото и курируемые данные не смешаны с ODbL-базой.
- [ ] Условия OPFF/DbCL проверены на дату релиза.

### RuStore / Android

- [ ] Debug/release APK или AAB собран, подпись и версия совпадают с
      веб-релизом.
- [ ] На физическом устройстве проверены камера, галерея, разрешение
      `CAMERA` по действию, офлайн-очередь и deep link.
- [ ] В анкете RuStore указаны камера/фото, retention 30 дней, удаление
      данных, отсутствие облачного OCR.
- [ ] Ярлык «Составить рацион» и `vetassistant://nutrition/{patientId}`
      работают на cold start.
- [ ] Напоминания — только in-app/Telegram (RuStore Push SDK не входит).

### Инфраструктура и наблюдаемость

- [ ] Tesseract `rus+eng` доступен (если OCR включён): `docker compose ...
      exec api tesseract --list-langs` показывает `eng` и `rus`.
- [ ] Импорт OPFF и USDA выполнен после `--dry-run`; отчёты сохранены.
- [ ] `scripts/ingest_nutrition.py` выполнен, коллекция
      `nutrition_guidelines` доступна, API перезапущен.
- [ ] `VET_API_NUTRITION_*` заданы; папка `uploads/nutrition` не публична.
- [ ] Retention запускается по cron/systemd; `--dry-run` проверен.
- [ ] `/health` и `/metrics` отвечают; в метриках есть `vet_nutrition_*`.
- [ ] Проверены профиль, план, фото, каталог, дневник, вес и отчёт под JWT.

### Rollback

- [ ] Предыдущий тег/образ API известен и доступен.
- [ ] План отката: остановить новый API → вернуть предыдущий → при
      необходимости drop новых таблиц (см. DEPLOYMENT §«Модуль питания»).
- [ ] Фото и пользовательские данные не теряются при откате только кода.

---

## 3. Метрики и наблюдаемость

Метрики объявлены в `app/nutrition/metrics.py` и отдаются на `/metrics`:

- `vet_nutrition_plans_total{status}`
- `vet_nutrition_plan_creation_seconds`
- `vet_nutrition_photo_analyses_total{result}`
- `vet_nutrition_ocr_confidence`
- `vet_nutrition_safety_flags_total{rule}`
- `vet_nutrition_vet_review_total{decision}`
- `vet_nutrition_logs_total`
- `vet_nutrition_weight_entries_total`
- `vet_nutrition_recipes_total{status}`

Рекомендуемые панели Grafana: воронка «профиль → план → активация», доля
успешных фото и p95 OCR, топ safety-флагов, очередь и исходы клинического
ревью. PromQL-примеры — в [NUTRITION_METRICS.md](NUTRITION_METRICS.md) §3.

---

## 4. Результаты оценки

| Проверка | Результат | Источник |
|---|---|---|
| Golden-набор ядра | 30/30 кейсов, 244/244 проверки | [NUTRITION_CORE_EVAL.md](NUTRITION_CORE_EVAL.md) |
| OCR text-режим | macro-F1 **0.9881**, 16/20 без расхождений | [NUTRITION_OCR_EVAL.md](NUTRITION_OCR_EVAL.md) |
| OCR image-режим | **не измерен** (Tesseract не установлен) | там же, §5 |
| LLM / safety | 50 вопросов + 20 safety-кейсов, guard готов | [NUTRITION_LLM_EVAL.md](NUTRITION_LLM_EVAL.md) |
| RAG-корпус | 12 конспектов, 103 чанка, 12 источников | [NUTRITION_CORPUS.md](NUTRITION_CORPUS.md) |
| Backend-тесты | **1622** собрано | `pytest --collect-only -q`, 2026-12-10 |
| Frontend-тесты | **283** в 23 файлах | `npm test -- --run`, 2026-12-10 |

---

## 5. Известные ограничения

1. **Tesseract не проверяется в CI.** В Docker-образ `api` пакеты
   `tesseract-ocr` + `rus` + `eng` + `osd` уже включены, но CI гоняет только
   text-режим OCR; image-режим требует отдельного job или ручного прогона.
2. **Image-F1 не измерен.** Синтетические изображения не заменяют реальные
   фото; после установки Tesseract нужен прогон `--mode image` и фиксация F1.
3. **ODbL legal review не завершён.** Атрибуция и share-alike описаны, но
   схема публикации адаптированной базы не подписана юристом.
4. **Клинический sign-off получен 2026-12-14.** Правила `2026.12.1` имеют
   статус `signed_off`; оригинал подписи хранится у владельца продукта.
5. **OCR in-process.** Анализ фото идёт через `BackgroundTasks`; durable
   очереди нет, при рестарте возможны зависшие `processing`.
6. **Android-офлайн хранит data URL.** Очередь ограничена ~2 МБ; это
   черновик, а не замена серверному хранилищу.
7. **Каталог РФ неполный.** ≈485 продуктов с тегом России в OPFF; для
   остальных — фото этикетки или ручной ввод.
8. **Числа без единиц не проверяются numeric guard.** Выдуманное «10» без
   «кг/г/ккал» не будет поймано; предупреждение мягкое и не переписывает
   ответ.
9. **Отдельного Android-приложения нет.** Питание — раздел существующего
   Capacitor-приложения; product flavor отложен до подтверждённой traction.
10. **Нет API удаления одной записи.** Фото удаляется retention-скриптом
    (30 дней) или каскадом при удалении аккаунта; записи дневника и веса
    также удаляются только каскадом. Отдельных кнопок «удалить фото/запись» в
    v1.17.0 нет, хотя Design v2 их предусматривает.

---

## 6. Ссылки

- [CHANGELOG v1.17.0](../../CHANGELOG.md)
- [README: Питание](../../../README.md#-питание-v1150)
- [DEPLOYMENT: модуль питания](../../../DEPLOYMENT.md)
- [SECURITY: модуль питания](../../../SECURITY.md)
- [Руководство владельца](../../user_guide/NUTRITION.md)
- [Design v2: Nutrition](../Design_v2_Nutrition.md)
- [Nutrition Roadmap](../NUTRITION_ROADMAP.md)
- [Nutrition UX Spec](../NUTRITION_UX_SPEC.md)
- [Android Nutrition](../ANDROID_NUTRITION.md)
- Отчёты: [Core](NUTRITION_CORE_EVAL.md), [OCR](NUTRITION_OCR_EVAL.md),
  [LLM](NUTRITION_LLM_EVAL.md), [Corpus](NUTRITION_CORPUS.md),
  [Metrics](NUTRITION_METRICS.md), [Catalog](CATALOG_IMPORT.md),
  [Ingredients](INGREDIENTS_IMPORT.md)
- [Клинический sign-off (подписан)](CLINICAL_SIGNOFF_v1.17.0.md)

---

## 7. Следующий шаг

1. Прогнать полный `pytest`/`npm test` на финальном дереве и приложить
   результаты к этому отчёту.
2. Прогнать image-режим OCR на образе с Tesseract и измерить F1; при
   провале — оставить OCR выключенным (`provider=none`) и выпускать только
   ручной ввод.
3. Клинический sign-off получен 2026-12-14 (`rules.yaml` → `signed_off`);
   повторить `scripts/validate_nutrition_rules.py`.
4. Закрыть ODbL legal review.
5. Проверить Android на физическом устройстве и обновить анкету RuStore.
6. После зелёного CI — тег `v1.17.0` и deploy (вне T-212b).
