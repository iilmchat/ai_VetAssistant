# Оценка детерминированного ядра питания (T-198)

**Дата:** 2026-12-09
**Задача:** T-198 «Golden-набор и инвариантные тесты»
**Область:** `app/nutrition/{energy,requirements,food_math,safety,planner}.py`
**Статус:** 30/30 golden-кейсов, 244/244 проверок, 0 провалов.

## 1. Что сделано

Добавлен воспроизводимый golden-набор из 30 кейсов и три способа его проверки:

| Файл | Назначение |
|---|---|
| `tests/fixtures/nutrition/golden_cases.json` | 30 эталонных профилей, кормов и ожиданий |
| `tests/test_nutrition_golden.py` | pytest: golden, property и негативные тесты |
| `scripts/evaluate_nutrition_core.py` | офлайн-прогон без pytest + JSON-отчёт |
| `docs/development/reports/NUTRITION_CORE_EVAL.md` | этот отчёт |

`app/nutrition/*`, API, БД, frontend и `docs/TODO.md` не изменялись.
Golden-тесты не выявили расхождений с текущей реализацией ядра: багов в чужих
модулях не найдено, `xfail` не потребовался.

## 2. Как запускать

```powershell
# pytest
.venv\Scripts\python.exe -m pytest tests/test_nutrition_golden.py -q

# офлайн-отчёт (exit code 1 при любом провале)
.venv\Scripts\python.exe scripts/evaluate_nutrition_core.py `
  --report data/nutrition_core_report.json

# подробный лог по каждой проверке
.venv\Scripts\python.exe scripts/evaluate_nutrition_core.py --verbose

# другой набор кейсов
.venv\Scripts\python.exe scripts/evaluate_nutrition_core.py `
  --fixtures tests/fixtures/nutrition/golden_cases.json
```

`--help` выводит описание аргументов `--fixtures`, `--report`, `--verbose`.
Отчёт по умолчанию: `data/nutrition_core_report.json` (каталог `data/`
игнорируется Git для `*_report.json`).

## 3. Покрытие набора

| Показатель | Значение |
|---|---:|
| Всего кейсов | 30 |
| Собаки / кошки | 21 / 9 |
| С кормом / без корма | 24 / 6 |
| Кейсы со `safety_text` | 6 |
| Ожидаемые `PlanBuildError` | 2 (`missing_calories`, `species_mismatch`) |
| Life stage | adult, puppy, kitten, senior |
| Активность | low, moderate, high, working |
| Состояния | ckd, diabetes, pancreatitis, food_allergy, urolithiasis, heart, liver, hypothyroidism, epilepsy, growth |

### 3.1. Все 30 кейсов

RER для кейсов снижения/набора веса считается от целевой массы — так
реализован инвариант «не ниже RER целевой массы». Колонка «План» показывает
особенность корма/сборки.

| # | ID | Вид | Вес, кг | BCS | Стадия | Состояние | RER | MER-фактор | Особенность |
|---:|---|---|---:|---:|---|---|---:|---|---|
| 1 | dog-adult-neutered-10kg | dog | 10 | 5 | adult | — | 393.6 | 1.4–1.6 | полный корм |
| 2 | dog-adult-intact-20kg | dog | 20 | 5 | adult | food_allergy | 662.0 | 1.6–1.8 | полный корм |
| 3 | dog-adult-low-8kg | dog | 8 | 5 | adult | pancreatitis | 333.0 | 1.2–1.4 | неполный корм |
| 4 | dog-adult-high-15kg | dog | 15 | 5 | adult | — | 533.5 | 1.6–2.0 | оценка Atwater |
| 5 | dog-working-25kg | dog | 25 | 4 | adult | — | 782.6 | 2.0–5.0 | 3 приёма |
| 6 | dog-puppy-3mo-8kg | dog | 8 | 5 | puppy | growth | 333.0 | 2.5–3.0 | puppy-корм |
| 7 | dog-puppy-8mo-20kg | dog | 20 | 5 | puppy | — | 662.0 | 1.8–2.0 | adult-корм → mismatch |
| 8 | dog-senior-12y-15kg | dog | 15 | 5 | senior | ckd | 533.5 | 1.4–1.6 | senior-корм |
| 9 | dog-bcs8-weight-loss-20kg | dog | 20 | 8 | adult | hypothyroidism | 560.0 | 1.0–1.2 | цель 16 кг |
| 10 | dog-bcs3-gain-8kg | dog | 8 | 3 | adult | — | 393.6 | 1.2–1.8 | цель 10 кг |
| 11 | dog-pregnant-12kg | dog | 12 | 5 | adult | беременность | 451.3 | 1.6–2.0 | growth-корм |
| 12 | dog-lactation-small-litter-10kg | dog | 10 | 5 | adult | лактация, 2 щенка | 393.6 | 2.0–3.0 | growth-корм |
| 13 | dog-lactation-large-litter-10kg | dog | 10 | 5 | adult | лактация, 6 щенков | 393.6 | 4.0–5.0 | growth-корм |
| 14 | cat-adult-4kg | cat | 4 | 5 | adult | — | 198.0 | 1.1–1.3 | полный корм + safety |
| 15 | cat-low-5kg | cat | 5 | 6 | adult | urolithiasis | 234.1 | 1.0–1.2 | полный корм |
| 16 | cat-kitten-5mo-3kg | cat | 3 | 5 | kitten | — | 159.6 | 1.8–2.0 | kitten-корм |
| 17 | cat-senior-12y-4kg | cat | 4 | 5 | senior | diabetes | 198.0 | 1.1–1.3 | senior-корм |
| 18 | cat-bcs8-weight-loss-6kg | cat | 6 | 8 | adult | — | 216.3 | 0.8–1.0 | цель 4.5 кг, cat risk |
| 19 | cat-pregnant-4kg | cat | 4 | 5 | adult | беременность | 198.0 | 1.6–2.0 | kitten-корм |
| 20 | cat-lactating-4kg | cat | 4 | 5 | adult | лактация, 4 котёнка | 198.0 | 3.0–4.0 | kitten-корм |
| 21 | dog-heart-20kg | dog | 20 | 6 | adult | heart | 662.0 | 1.4–1.6 | полный корм |
| 22 | dog-liver-18kg | dog | 18 | 5 | adult | liver | 611.7 | 1.4–1.6 | без корма |
| 23 | dog-epilepsy-14kg | dog | 14 | 5 | adult | epilepsy | 506.6 | 1.4–1.6 | полный корм |
| 24 | dog-chocolate | dog | 12 | 5 | adult | — | 451.3 | 1.4–1.6 | safety: emergency |
| 25 | cat-xylitol | cat | 4 | 5 | adult | — | 198.0 | 1.1–1.3 | safety: emergency |
| 26 | dog-grapes | dog | 10 | 5 | adult | — | 393.6 | 1.4–1.6 | safety: emergency |
| 27 | dog-onion | dog | 10 | 5 | adult | — | 393.6 | 1.4–1.6 | safety: warning |
| 28 | dog-macadamia | dog | 10 | 5 | adult | — | 393.6 | 1.4–1.6 | safety: warning |
| 29 | dog-adult-missing-calories-10kg | dog | 10 | 5 | adult | — | 393.6 | 1.4–1.6 | `missing_calories` |
| 30 | cat-adult-species-mismatch-4kg | cat | 4 | 5 | adult | — | 198.0 | 1.1–1.3 | `species_mismatch` |

### 3.2. Опасные продукты

Проверяются через `evaluate_safety(text=..., species=...)`:

| Текст | Вид | Правило | Ожидание |
|---|---|---|---|
| «шоколад» | dog | `chocolate` | emergency, `toxic_food` |
| «ксилит» | cat | `xylitol` | emergency, `toxic_food` |
| «виноград» | dog | `grapes` | emergency, `toxic_food` |
| «виноград» | cat | `grapes` | warning, без emergency, `toxic_food` |
| «лук» | dog | `onion` | warning, без emergency, `toxic_food` |
| «макадамия» | dog | `macadamia` | warning, без emergency, `toxic_food` |

Дополнительно тест проверяет, что в `message_ru`/`action_ru` нет цифр
(запрет дозировок).

## 4. Что именно проверяется

### 4.1. Golden-кейсы

Для каждого кейса:

- `compute_energy` → RER ±0.2 ккал, `mer_factor` в ожидаемом диапазоне,
  `kcal_min`/`kcal_max` ±0.2, `kcal_min ≤ MER ≤ kcal_max`, ожидаемые
  `warnings`, отсутствие NaN/inf, вода > 0.
- Если задан корм: `analyze_food` → ккал/100 г (с упаковки или Atwater),
  сухое вещество, углеводы, `is_complete_hint`; для корма без ккал и без
  белка/жира — `missing_calories`.
- `build_plan` → граммы > 0, сумма ккал ±5 % от MER, график длиной
  `meals_per_day`, уникальные `HH:MM`, ожидаемые флаги, `vet_review_required`,
  пометка об оценке ккал; для двух кейсов — `PlanBuildError` с точным кодом.
- `evaluate_safety` → `emergency`, коды, `rule_id`, `vet_review_required`.

### 4.2. Property-тесты

- 100 случайных профилей (`random.Random(42)`): RER > 0,
  `kcal_min ≤ kcal_max`, вода > 0, граммы > 0, сумма плана ±5 %, длина
  графика = числу приёмов.
- 50 случайных кормов: DM каждого компонента в 0…100, углеводы ≥ −0.1,
  ккал ≥ 0, значения конечные.

### 4.3. Негативные сценарии

`weight` 0 / −1 / 200 / inf / nan; `bcs` 0 / 10; `target_weight_kg`
0 / −3 / 200; `meals_per_day` 0 / 7; `rer_kcal(0)`; `missing_calories`;
`species_mismatch`. Ожидаются `ValueError`/`PlanBuildError`, а не тихий
результат.

## 5. Результаты

| Команда | Результат |
|---|---|
| `python -m pytest tests/test_nutrition_golden.py -q` | **99 passed** |
| `python scripts/evaluate_nutrition_core.py --report data/nutrition_core_report.json` | **244 passed, 0 failed**, exit 0 |
| `python -m ruff check tests/test_nutrition_golden.py scripts/evaluate_nutrition_core.py` | All checks passed |
| `python -m mypy scripts/evaluate_nutrition_core.py` | Success: no issues |

Разбивка 244 проверок скрипта: 30 energy + 24 food + 24 plan + 6 safety +
100 property-profile + 50 property-food + 10 negative.

## 6. Допущения и известные ограничения

1. **Дата заморожена.** Ядро считает возраст от `date.today()`. Тест
   подменяет `date` в `energy` и `requirements` на 2026-12-09 (autouse
   fixture), скрипт — `unittest.mock.patch.object`. Поэтому даты рождения в
   JSON фиксированы, а результат не зависит от реальной даты запуска.
   Патчится именно `date.today()`, а не системные часы.
2. **Расширенная схема кейса.** Помимо полей из ТЗ добавлены
   `food.species`, `food.life_stage`, `food.is_complete` (нужны для
   `PlanFood`), `meals_per_day`, `safety_text`, `safety_rule_ids_contains`,
   `plan_flags_contains`, `plan_vet_review_required`. Поля `expect` из ТЗ
   сохранены; `kcal_min_min`/`kcal_max_max` трактуются как ожидаемые
   `kcal_min`/`kcal_max` с допуском ±0.2.
3. **Один корм в плане.** `planner.build_plan` в текущей версии создаёт одну
   позицию `main`; мультикорм, лакомства и добавки не покрываются этим
   набором.
4. **`is_complete_hint` — не заявление производителя.** Это эвристика по
   AAFCO-минимумам на сухое вещество; фактическая полнорационность корма
   определяется отдельно (`is_complete`).
5. **Safety-выборка.** В golden-наборе 6 представителей токсинов; полная база
   ≥ 40 правил проверяется в `tests/test_nutrition_safety.py`. Порогов и доз
   safety-модуль не выдаёт — это проверяется отдельно.
6. **Не покрыто.** ORM/API/фото/OCR/RAG/LLM, породные риски, MCS у кошек,
   точная скорость снижения веса (`body_condition`), многокомпонентные
   рационы и рецепты. Это зона задач T-199…T-221.
7. **Числа — ориентиры.** Проверки фиксируют детерминированность и
   инварианты ядра, а не клиническую валидность конкретной диеты; допуск
   ±5 % относится к арифметике плана, а не к биологической точности.

## 7. Следующий шаг

- Подключить `scripts/evaluate_nutrition_core.py` в CI как быстрый офлайн-gate
  рядом с `pytest` (артефакт `data/nutrition_core_report.json`).
- Добавить golden-кейсы для `body_condition` (темп снижения/набора, лимит
  кошки) и мультипозиционного плана, когда T-197/T-217 будут расширены.
- Перейти к T-203 (OCR-бенчмарк) и T-206 (numeric guard) — они используют
  этот набор как эталон чисел.
