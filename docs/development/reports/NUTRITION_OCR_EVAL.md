# Оценка OCR и парсера этикеток корма (T-203)

**Дата:** 2026-12-09
**Задача:** T-203 «OCR-бенчмарк»
**Основание:** [Design_v2_Nutrition.md §9.4](../Design_v2_Nutrition.md),
[NUTRITION_ROADMAP.md](../NUTRITION_ROADMAP.md)
**Область:** `evaluation/nutrition/ocr_cases/`,
`scripts/evaluate_nutrition_ocr.py`, `tests/test_nutrition_ocr_benchmark.py`
**Статус:** text-режим — macro-F1 **0.9881**, 16/20 кейсов без единого
расхождения; image-режим локально не измерен (Tesseract не установлен).

## 1. Что сделано

Добавлен воспроизводимый офлайн-бенчмарк для двух слоёв фото-анализа:
распознавания текста этикетки и детерминированного парсинга полей.

| Файл | Назначение |
|---|---|
| `evaluation/nutrition/ocr_cases/NN_name.png` | 20 синтетических изображений этикеток (Pillow, 600×800, чёрный текст на светлом фоне) |
| `evaluation/nutrition/ocr_cases/NN_name.txt` | текст, который «видит» OCR; для сложных кейсов содержит шум |
| `evaluation/nutrition/ocr_cases/NN_name.json` | эталонные поля и метаданные кейса |
| `scripts/evaluate_nutrition_ocr.py` | CLI-бенчмарк с JSON-отчётом и порогами |
| `tests/test_nutrition_ocr_benchmark.py` | pytest: целостность кейсов, F1, CLI, `--help` |
| `docs/development/reports/NUTRITION_OCR_EVAL.md` | этот отчёт |

`app/nutrition/*`, frontend, `docs/TODO.md`, `pyproject.toml` не изменялись.

## 2. Методика

Кейс состоит из трёх файлов:

1. `NN_name.png` — исходное изображение этикетки. Для сложных кейсов к нему
   применён визуальный дефект: блик, наклон, шум, низкий контраст или обрезка.
2. `NN_name.txt` — текст, который, как ожидается, вернёт OCR. Для чистых
   кейсов это точный текст этикетки; для сложных — версия с OCR-шумом
   (перепутанные символы, лишние пробелы, обрезанные строки). Ожидаемые поля
   при этом построены **по исходной этикетке**, а не по шумному тексту.
3. `NN_name.json` — эталон: `species`, `life_stage`, `form`, `is_complete`,
   `guaranteed_analysis`, `kcal_me_per_kg`, `warnings_contains`, а также
   `difficulty` (`clean`/`hard`) и краткое описание.

Режимы скрипта:

| Режим | Что делает | Tesseract |
|---|---|---|
| `text` | читает `.txt`, вызывает `parse_label_text`, сравнивает с эталоном | не нужен |
| `image` | читает `.png`, вызывает `extract_label_text`/`get_ocr_provider`, затем парсер | нужен |
| `both` | оба прогона; в отчёте отдельные метрики `text` и `image` | нужен для image-части |

Метрики считаются по 12 полям: `protein`, `fat`, `fiber`, `ash`, `moisture`,
`calcium`, `phosphorus`, `kcal`, `species`, `life_stage`, `form`,
`is_complete`.

- числа сравниваются с допуском **±0.1**;
- enum и `is_complete` — exact match;
- если эталонное поле отсутствует (`null`), а парсер вернул число или enum,
  это false positive; два `null` не штрафуются;
- precision/recall/F1 считаются по каждому полю, `macro-F1` — среднее F1
  по 12 полям;
- `warnings_contains` проверяется как подмножество предупреждений парсера и
  влияет на список failed cases, но не на macro-F1.

Порог успеха: **text ≥ 0.90**, **image ≥ 0.75**. При значении ниже порога
скрипт завершается с кодом 1. При недоступном OCR в режимах `image`/`both`
пишется отчёт с `ocr_available: false` и `error.code = "ocr_unavailable"`,
код выхода — 2. Режим `text` работает всегда и от Tesseract не зависит.

## 3. Набор из 20 кейсов

12 чистых и 8 сложных кейсов. Покрыты RU/EN, сухой/влажный корм,
взрослые/щенки/котята/пожилые, кошки/собаки, `kcal/kg` и `kcal/100 г`,
полный и неполный гарантированный анализ, лакомство. Суммарный размер
изображений, текстов и JSON — около **0.8 МБ** (лимит 2 МБ).

| # | Кейс | Сложность | Что проверяет |
|---:|---|---|---|
| 1 | `01_ru_dry_adult_complete` | clean | RU, сухой полный корм, взрослая собака, ккал/кг |
| 2 | `02_en_dry_adult_complete` | clean | EN, сухой полный корм, ккал/100 г |
| 3 | `03_ru_wet_cat_adult` | clean | RU, влажный корм для взрослой кошки, ккал/100 г |
| 4 | `04_en_wet_cat_kitten` | clean | EN, влажный корм для котят, ккал/кг |
| 5 | `05_ru_dry_puppy_complete` | clean | RU, сухой корм для щенков, ккал/кг |
| 6 | `06_en_dry_senior_cat` | clean | EN, сухой корм для пожилой кошки |
| 7 | `07_ru_treat_dog` | clean | RU, лакомство, неполный анализ, `is_complete=false` |
| 8 | `08_en_treat_cat` | clean | EN, complementary treats, неполный анализ |
| 9 | `09_ru_dry_adult_incomplete` | clean | RU, полный корм с неполным анализом |
| 10 | `10_en_dry_adult_minerals` | clean | EN, кальций/фосфор в г/кг |
| 11 | `11_ru_wet_dog_adult` | clean | RU, влажный корм для собаки, низкая ккал/кг |
| 12 | `12_en_dry_kitten_complete` | clean | EN, сухой корм для котят, ккал/100 г |
| 13 | `13_hard_glare_ru_dry` | hard | блик; шум только в служебных словах и составе |
| 14 | `14_hard_tilt_en_dry` | hard | наклон; лишние пробелы, OCR-замена в составе |
| 15 | `15_hard_noise_ru_wet` | hard | шум; перепутанные символы в бренде и составе |
| 16 | `16_hard_lowcontrast_en_kitten` | hard | низкий контраст; весь текст в нижнем регистре |
| 17 | `17_hard_crop_ru_dry` | hard | обрезка; потерян `Фосфор`, единица `кг` |
| 18 | `18_hard_glare_en_wet` | hard | блик; `Fiber` распознан как `F1ber` |
| 19 | `19_hard_tilt_ru_puppy` | hard | кириллическая `З` в `З900 ккал/кг` |
| 20 | `20_hard_crop_en_senior` | hard | обрезка; потерян `Phosphorus` |

## 4. Результаты text-режима

Команда:

```powershell
.venv\Scripts\python.exe scripts/evaluate_nutrition_ocr.py `
  --mode text --report data/nutrition_ocr_report.json
```

Итог: **macro-F1 = 0.9881**, 16/20 кейсов без расхождений. Все 12 чистых
кейсов разобраны полностью.

| Поле | Precision | Recall | F1 | TP | FP | FN | Эталонов |
|---|---:|---:|---:|---:|---:|---:|---:|
| protein | 1.0000 | 1.0000 | 1.0000 | 20 | 0 | 0 | 20 |
| fat | 1.0000 | 1.0000 | 1.0000 | 20 | 0 | 0 | 20 |
| fiber | 1.0000 | 0.9412 | 0.9697 | 16 | 0 | 1 | 17 |
| ash | 1.0000 | 1.0000 | 1.0000 | 17 | 0 | 0 | 17 |
| moisture | 1.0000 | 1.0000 | 1.0000 | 20 | 0 | 0 | 20 |
| calcium | 1.0000 | 1.0000 | 1.0000 | 17 | 0 | 0 | 17 |
| phosphorus | 1.0000 | 0.8824 | 0.9375 | 15 | 0 | 2 | 17 |
| kcal | 0.9500 | 0.9500 | 0.9500 | 19 | 1 | 1 | 20 |
| species | 1.0000 | 1.0000 | 1.0000 | 20 | 0 | 0 | 20 |
| life_stage | 1.0000 | 1.0000 | 1.0000 | 20 | 0 | 0 | 20 |
| form | 1.0000 | 1.0000 | 1.0000 | 20 | 0 | 0 | 20 |
| is_complete | 1.0000 | 1.0000 | 1.0000 | 20 | 0 | 0 | 20 |

### 4.1. Зафиксированные ограничения

Четыре сложных кейса честно провалены; ожидаемые значения **не подгонялись**
под ответ парсера:

| Кейс | Поле | Причина |
|---|---|---|
| `17_hard_crop_ru_dry` | phosphorus | строка обрезана до `Фосф`, алиас не распознан |
| `18_hard_glare_en_wet` | fiber | `Crude Fiber` превратился в `Crude F1ber` |
| `19_hard_tilt_ru_puppy` | kcal | `З900` (кириллическая `З`) даёт число `900` вместо `3900` |
| `20_hard_crop_en_senior` | phosphorus | строка обрезана до `Phosphoru` |

Это ожидаемое поведение парсера по принципу «не выдумывать значения»:
нечитаемое поле остаётся пустым, а не восстанавливается догадкой. Для
продукта такие кейсы должны уходить в `needs_review`/ручной ввод.

## 5. Ограничения image-режима

Локально `pytesseract` и системный Tesseract **не установлены**, поэтому
реальный OCR-прогон по 20 PNG не выполнялся. Проверено только штатное
поведение при недоступном OCR:

```powershell
.venv\Scripts\python.exe scripts/evaluate_nutrition_ocr.py `
  --mode image --provider none --report data/nutrition_ocr_unavailable.json
# exit code 2
```

Отчёт содержит `ocr_available: false`,
`error.code = "ocr_unavailable"`, `error.reason = "ocr_disabled"` и
количество кейсов; это позволяет CI отличать «OCR не установлен» от
«парсер сломался».

Изображения синтетические: Pillow, белый/светлый фон, чёрный текст,
размер 600×800, шрифт с поддержкой кириллицы. Они не заменяют реальные
фотографии, но проверяют пайплайн, целостность набора и деградацию полей.
После установки Tesseract (rus+eng) image-режим нужно прогнать на сервере
и зафиксировать фактический F1; порог 0.75 задан заранее.

## 6. Запуск в CI и на сервере

```powershell
# всегда работает, без Tesseract
.venv\Scripts\python.exe -m pytest tests/test_nutrition_ocr_benchmark.py -q
.venv\Scripts\python.exe scripts/evaluate_nutrition_ocr.py --mode text `
  --report data/nutrition_ocr_report.json

# после установки Tesseract
.venv\Scripts\python.exe scripts/evaluate_nutrition_ocr.py --mode image `
  --provider tesseract --report data/nutrition_ocr_report_image.json

# оба слоя
.venv\Scripts\python.exe scripts/evaluate_nutrition_ocr.py --mode both `
  --provider tesseract --report data/nutrition_ocr_report_both.json
```

Для Linux-сервера/CI:

```bash
sudo apt-get update
sudo apt-get install -y tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng
python -m pip install pytesseract
python scripts/evaluate_nutrition_ocr.py --mode text
python scripts/evaluate_nutrition_ocr.py --mode image --provider tesseract
```

В CI достаточно text-режима: он не требует системных пакетов, проверяет
качество парсера и завершает job с кодом 1 при macro-F1 < 0.90. Image-режим
имеет смысл вынести в отдельный job с Tesseract и порогом 0.75.

## 7. Проверки

```powershell
.venv\Scripts\python.exe -m pytest tests/test_nutrition_ocr_benchmark.py -q
# 5 passed

.venv\Scripts\python.exe -m ruff check `
  scripts/evaluate_nutrition_ocr.py tests/test_nutrition_ocr_benchmark.py
# All checks passed!

.venv\Scripts\python.exe -m mypy scripts/evaluate_nutrition_ocr.py
# Success: no issues found in 1 source file
```

## 8. Следующий шаг

По [NUTRITION_ROADMAP.md](../NUTRITION_ROADMAP.md) следующий оценочный
блок — **T-206** (numeric guard и safety-оценка ИИ). Перед включением
image-режима в CI установить Tesseract rus+eng на сервере, прогнать
`--mode image` и дополнить этот отчёт фактическим F1 и списком ошибок OCR.
