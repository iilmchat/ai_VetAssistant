# Метрики питания и retention фото (T-212)

**Дата:** 2026-12-10
**Задача:** T-212 «Метрики, документация и релизы» (backend-часть T-212a)
**Основание:** [Design_v2_Nutrition.md](../Design_v2_Nutrition.md) §14, §6.3, §9.2;
[NUTRITION_ROADMAP.md](../NUTRITION_ROADMAP.md) T-212.

## 1. Метрики

Все метрики объявлены в `app/nutrition/metrics.py` на `prometheus_client` и
отдаются на общем `/metrics` вместе с HTTP-метриками instrumentator'а.
Импорт модуля не требует БД, OCR, FastAPI или сети.

| Метрика | Тип | Метки | Смысл |
|---|---|---|---|
| `vet_nutrition_plans_total` | Counter | `status` | Планы кормления: `draft`, `active`, `archived`, `failed` |
| `vet_nutrition_plan_creation_seconds` | Histogram | — | Время сборки и сохранения плана |
| `vet_nutrition_photo_analyses_total` | Counter | `result` | Анализы фото: `done`, `needs_review`, `failed` |
| `vet_nutrition_ocr_confidence` | Histogram | — | Уверенность OCR в диапазоне 0..1 |
| `vet_nutrition_safety_flags_total` | Counter | `rule` | Сработавшие safety-флаги по коду |
| `vet_nutrition_vet_review_total` | Counter | `decision` | Решения ревью: `approved`, `changes_requested`, `rejected` |
| `vet_nutrition_logs_total` | Counter | — | Созданные записи дневника кормления |
| `vet_nutrition_weight_entries_total` | Counter | — | Созданные измерения веса/BCS |
| `vet_nutrition_recipes_total` | Counter | `status` | Домашние рационы по статусу |

### Безопасные метки

- Для статусов, результатов и решений используется закрытый набор значений.
  Неизвестное значение сводится к `other`.
- Код safety-флага допускается только в формате `snake_case`
  (`^[a-z][a-z0-9_]{0,63}$`); всё остальное — `other`.
- В метки не попадают `user_id`, `patient_id`, тексты этикеток, пути к файлам
  и любые другие ПДн (152-ФЗ).
- `record_ocr_confidence` ограничивает значение диапазоном 0..1, отрицательные
  и завышенные значения не ломают гистограмму.

## 2. Где инкрементируются

| Метрика | Место |
|---|---|
| `vet_nutrition_plans_total{status="draft"}` | `app/nutrition/service.py::build_and_save_plan` после сохранения плана и позиций |
| `vet_nutrition_plan_creation_seconds` | там же: `perf_counter` от входа в сервис до сохранения |
| `vet_nutrition_safety_flags_total{rule}` | там же: по `draft.safety_flags` |
| `vet_nutrition_photo_analyses_total{result="failed"}` | `app/nutrition/jobs.py::_fail` |
| `vet_nutrition_photo_analyses_total{result="done\|needs_review"}` | `app/nutrition/jobs.py::process_food_analysis` после коммита |
| `vet_nutrition_ocr_confidence` | `app/nutrition/jobs.py::process_food_analysis` сразу после успешного OCR |
| `vet_nutrition_recipes_total{status="draft"}` | `app/nutrition/recipe_service.py::build_and_save_recipe` |
| `vet_nutrition_recipes_total{status="submitted"}` | `app/nutrition/recipe_service.py::submit_recipe` при переходе в `submitted` |
| `vet_nutrition_recipes_total{status="approved\|changes_requested\|rejected"}` | `app/nutrition/api.py::decide_review_endpoint` для ревью рецепта |
| `vet_nutrition_vet_review_total{decision}` | `app/nutrition/api.py::decide_review_endpoint` |
| `vet_nutrition_logs_total` | `app/nutrition/api.py::create_feeding_log_endpoint` |
| `vet_nutrition_weight_entries_total` | `app/nutrition/api.py::create_weight_log_endpoint` |

Планы и рецепты, созданные не через API (например, будущие инструменты чата),
учитываются в сервисном слое, а не в роутере. Решения ревью фиксируются в API:
`repository.decide_review` остаётся чистым CRUD-слоем.

## 3. PromQL-примеры

Воронка планов по статусам:

```promql
sum by (status) (rate(vet_nutrition_plans_total[5m]))
```

Доля успешных анализов фото:

```promql
sum(rate(vet_nutrition_photo_analyses_total{result="done"}[5m]))
/
sum(rate(vet_nutrition_photo_analyses_total[5m]))
```

p95 времени создания плана:

```promql
histogram_quantile(
  0.95,
  sum by (le) (rate(vet_nutrition_plan_creation_seconds_bucket[5m]))
)
```

p50/p95 уверенности OCR:

```promql
histogram_quantile(
  0.5,
  sum by (le) (rate(vet_nutrition_ocr_confidence_bucket[5m]))
)
histogram_quantile(
  0.95,
  sum by (le) (rate(vet_nutrition_ocr_confidence_bucket[5m]))
)
```

Топ safety-флагов за час:

```promql
topk(10, sum by (rule) (increase(vet_nutrition_safety_flags_total[1h])))
```

Решения клинического ревью:

```promql
sum by (decision) (rate(vet_nutrition_vet_review_total[5m]))
```

Активность дневника и веса:

```promql
rate(vet_nutrition_logs_total[5m])
rate(vet_nutrition_weight_entries_total[5m])
```

Статусы домашних рационов:

```promql
sum by (status) (rate(vet_nutrition_recipes_total[5m]))
```

Рекомендуемые панели Grafana из Design v2 §14:

- воронка «профиль → план → активация»;
- доля photo success и p95 OCR;
- топ safety-флагов;
- очередь и исходы клинического ревью.

## 4. Retention-политика фото

1. При загрузке `storage.store_image` пишет файл в приватную папку
   `VET_API_NUTRITION_UPLOAD_DIR` (вне web-root) и возвращает
   `retention_until = now + VET_API_NUTRITION_IMAGE_RETENTION_DAYS`.
   Значение по умолчанию — **30 дней**, допустимый диапазон 1..365.
2. `food_analyses.image_retention_until` хранит этот срок. Пока срок не истёк,
   фото доступно только внутреннему пайплайну; наружу отдаётся лишь статус и
   распознанные поля.
3. После истечения срока `scripts/purge_nutrition_media.py` удаляет файл и
   обнуляет `image_path`. Запись анализа, `parsed`, `warnings`, `confidence` и
   (по умолчанию) `ocr_text` сохраняются — история нужна пользователю и врачу.
4. Для записей без `image_retention_until` используется fallback:
   `created_at + days`, где `days` — аргумент `--days` (по умолчанию 30).
5. `--clear-ocr` дополнительно удаляет `ocr_text`, если текст этикетки больше
   не нужен.
6. Скрипт не трогает `foods`, `feeding_plans`, `recipes` и другие таблицы.
7. Файл вне `upload_dir` или отсутствующий файл не считаются ошибкой:
   `delete_image` защищён от path traversal, путь всё равно обнуляется.

## 5. Запуск retention-скрипта

```bash
# Только посчитать, ничего не удаляя
.venv/bin/python scripts/purge_nutrition_media.py --dry-run

# Реальная очистка: 30 дней, максимум 500 записей
.venv/bin/python scripts/purge_nutrition_media.py --days 30 --limit 500

# Дополнительно удалить ocr_text
.venv/bin/python scripts/purge_nutrition_media.py --clear-ocr

# Явные БД и папка (по умолчанию берутся из VET_API_*)
.venv/bin/python scripts/purge_nutrition_media.py \
  --database-url postgresql+asyncpg://user:pass@db/vetassistant \
  --upload-dir /srv/vetassistant/data/uploads/nutrition
```

Параметры: `--database-url`, `--days` (30), `--limit` (500), `--dry-run`,
`--clear-ocr`, `--upload-dir`, `--help`. Работа идёт батчами по 100 записей;
`--limit` ограничивает общее число записей за запуск.

### Cron

```cron
# Каждую ночь в 03:17, лог без пользовательских данных
17 3 * * * cd /srv/vetassistant && \
  .venv/bin/python scripts/purge_nutrition_media.py --days 30 --limit 500 \
  >> /var/log/vetassistant/purge-nutrition.log 2>&1
```

### systemd

`/etc/systemd/system/vetassistant-purge-nutrition.service`:

```ini
[Unit]
Description=VetAssistant nutrition media retention
After=network.target postgresql.service

[Service]
Type=oneshot
WorkingDirectory=/srv/vetassistant
EnvironmentFile=/srv/vetassistant/.env
ExecStart=/srv/vetassistant/.venv/bin/python scripts/purge_nutrition_media.py --days 30 --limit 500
User=vetassistant
Group=vetassistant
```

`/etc/systemd/system/vetassistant-purge-nutrition.timer`:

```ini
[Unit]
Description=Nightly VetAssistant nutrition media retention

[Timer]
OnCalendar=*-*-* 03:17:00
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
systemctl daemon-reload
systemctl enable --now vetassistant-purge-nutrition.timer
systemctl list-timers vetassistant-purge-nutrition.timer
```

## 6. Ограничения

- Метрики process-local: после рестарта счётчики начинаются с нуля, поэтому в
  алертах используются `rate`/`increase`, а не абсолютные значения. При
  нескольких uvicorn-воркерах Prometheus должен собирать `/metrics` с каждого
  процесса (или используется один воркер).
- Retention-скрипт глобальный: он не фильтрует по пользователю и не заменяет
  каскадное удаление данных при удалении аккаунта.
- За один запуск обрабатывается не больше `--limit` записей; при большом
  бэклоге нужен повторный запуск или увеличенный лимит.
- Пустые папки пользователей после удаления файлов не удаляются.
- Скрипт не выполняет `VACUUM`/дефрагментацию и не чистит резервные копии:
  старые копии БД и диска живут по политике инфраструктуры.
- `storage.cleanup_expired` (очистка по `mtime`) остаётся аварийным fallback;
  штатная политика — DB-driven скрипт выше. Не запускайте две очистки
  одновременно на одной папке без необходимости.
- Метрики retention-очистки не публикуются; результат виден в
  структурированных логах (агрегированные счётчики без путей и текстов).
- Dashboard-панели Grafana и алерты в этом отчёте описаны, но их конфигурация
  хранится в инфраструктурном репозитории/Provisioning и не входит в T-212a.
