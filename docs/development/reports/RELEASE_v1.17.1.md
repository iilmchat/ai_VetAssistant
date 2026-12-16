# Release v1.17.1 - Nutrition Review UX, Privacy & Accessibility

**Дата подготовки:** 2026-12-17
**Статус:** релизный коммит и версия `1.17.1` в `main`; **тег `v1.17.1`
ожидает зелёного CI** (self-hosted `VPS-Runner` offline, Linux-джобы в
очереди). Клинический sign-off получен 2026-12-14 (правила `2026.12.1` —
`signed_off`).
**База:** v1.17.0
**Ветка:** `main`

---

## 1. Что входит в релиз

| Задача | Изменение |
|---|---|
| U-04 | Явная кнопка «Отправить на ревью» для ветфлагового плана, статус/комментарий ревьюера, активация только после `approved` |
| U-05 | Активный домашний рацион отображается в «Обзоре» рядом с планом |
| U-06 | Backend `GET /v1/nutrition/reviews/{id}/context` + UI-модалка «Подробнее»: пациент, профиль, план/рецепт, позиции, adequacy, история ревью |
| U-10 | `DELETE /analyses/{id}` (с удалением файла), `/logs/{id}`, `/weights/{id}` + UI с подтверждением; обновлены `SECURITY.md` и user guide |
| U-11 | Проверены все 11 кодов adequacy findings в EN + fallback |
| U-12 | Доступность: focus-visible, клавиатура/Escape/focus-trap модалок, aria-атрибуты, touch-цели ≥44 px, 360 px, контраст тем, тест `a11y.test.tsx` |
| D-14 | `scripts/export_open_catalog.py` — ODbL-экспорт адаптированного каталога (JSONL/CSV + meta с лицензией/атрибуцией) |
| Docs | `NUTRITION_DATA_TODO.md`, `NUTRITION_DATA_UI_SPRINTS.md`, обновлённые спринт-статусы и release notes |

Модуль питания целиком (как в v1.17.0): детерминированное ядро, safety,
фото/OCR, каталог OPFF, USDA-ингредиенты, RAG, ИИ-инструменты с numeric guard,
домашние рационы с клиническим gate, дневник/вес/отчёт, Android-камера и
ярлык, метрики/retention.

---

## 2. Проверки

- [x] Backend `pytest -q` — полный прогон зелёный, **1650 тестов** (на момент
      коммита U-04…U-11/D-14; U-12 — только frontend).
- [x] Frontend `npm test` — **314 тестов**, 24 файла.
- [x] `ruff check .` — чисто.
- [x] `mypy app` — 48 файлов, чисто.
- [x] `npm run lint` — без ошибок (только существующие warning'и
      `react/only-export-components`).
- [x] `npm run build` — успешно.
- [x] `pytest tests/test_deployment.py` после bump версии — зелёный.
- [ ] **CI GitHub Actions** — ждёт `VPS-Runner`; Android Build на
      `ubuntu-latest` успешен.
- [ ] **Release / Deploy** — ждут раннер.

---

## 3. Данные и миграции

Новых миграций относительно v1.17.0 нет. Порядок для staging/production:

1. `2026-12-09_nutrition.sql`
2. `2026-12-15_catalog.sql`
3. `2026-12-15_ingredients.sql`
4. `2026-12-20_nutrition_reviews.sql`
5. `2026-12-20_rules_version.sql`
6. `2026-12-20_recipes.sql`

Чек-лист импорта и спринты — `docs/development/NUTRITION_DATA_TODO.md`,
`docs/development/NUTRITION_DATA_UI_SPRINTS.md`.

---

## 4. Что остаётся внешними gates

- [ ] **ODbL legal review** и пробный экспорт/публикация адаптированного
      каталога (скрипт D-14 готов).
- [ ] **Миграции и импорт на PostgreSQL**: OPFF, USDA, RAG, курируемые
      добавки, retention cron (D-01…D-13).
- [ ] **OCR image-F1** на сервере с реальным Tesseract (D-11).
- [ ] **Android QA** на физическом устройстве: камера, offline-очередь,
      deep links, ярлык, штрихкод (U-13/U-14/U-15).
- [ ] **CI/Release/Deploy**: поднять `VPS-Runner`, дождаться зелёного CI,
      поставить тег `v1.17.1` и выпустить релиз.

---

## 5. Откат

- Код: предыдущий стабильный тег `v1.17.0` (`3e3b978`); релиз `v1.17.1` —
  `main` после `3faf6b4` / `84a5cc6` + коммит U-12/версии.
- БД: новых миграций нет; при откате кода миграции v1.17.0 остаются
  совместимыми.
- При проблемах с OCR: `VET_API_NUTRITION_OCR_PROVIDER=none`.
- Данные пользователей: удаление аккаунта каскадное; фото — retention 30 дней
  и `purge_nutrition_media.py`.

---

## 6. Известные ограничения

- Каталог РФ в OPFF неполный (≈485 продуктов на 2026-12-09); нужны
  пользовательские фото и ручная курация.
- USDA — американские продукты/единицы; таурин/арахидон/омега-3 только из
  явных источников/курируемых добавок.
- Image-OCR не измерен на реальных фото; действует ручное подтверждение при
  `confidence < 0.75`.
- OCR выполняется через `BackgroundTasks` in-process; durable-очереди нет.
- Офлайн-очередь Android хранит data URL до 2 МБ.
- Оригинал клинической подписи хранится у владельца продукта; в репозитории
  зафиксированы `signed_off` и дата.
