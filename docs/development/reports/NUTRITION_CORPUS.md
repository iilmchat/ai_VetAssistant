# RAG-корпус по питанию (T-204)

**Дата:** 2026-12-09
**Статус:** корпус и скрипт индексации готовы, ChromaDB не собиралась (в окружении нет RAG-зависимостей)
**Основание:** [Design_v2_Nutrition.md](../Design_v2_Nutrition.md) §4, §8.1; [NUTRITION_ROADMAP.md](../NUTRITION_ROADMAP.md) T-204

## 1. Состав корпуса

12 собственных конспектов на русском языке, только собаки и кошки. Файлы —
`data/knowledge/nutrition/*.md`, объём 486–606 слов на файл.

| Файл | Тема | Слов |
|---|---|---:|
| `01_wsava_aaha_nutrition_assessment.md` | Оценка питания по WSAVA и AAHA | 555 |
| `02_energy_requirements.md` | RER/MER, вода, сухое вещество, Atwater | 606 |
| `03_body_condition_score.md` | BCS 9 баллов, MCS у кошек | 558 |
| `04_life_stage_nutrition.md` | Рост, взрослые, senior, крупные породы, Ca:P | 565 |
| `05_pregnancy_lactation.md` | Беременность и лактация | 523 |
| `06_obesity_weight_loss.md` | Ожирение, безопасный темп, липидоз | 575 |
| `07_chronic_kidney_disease.md` | CKD, фосфор, белок, вода | 486 |
| `08_diabetes_mellitus.md` | Диабет у кошек и собак | 527 |
| `09_pancreatitis_low_fat.md` | Панкреатит и низкожировое питание | 538 |
| `10_food_allergy_elimination.md` | Пищевая аллергия, элиминационная диета | 502 |
| `11_gi_urolithiasis_heart_liver.md` | ЖКТ, уролитиаз, сердце, печень | 580 |
| `12_toxic_foods_and_breed_risks.md` | Опасные продукты, red flags, породные риски | 547 |

Темы из задания, которые объединены в один файл, чтобы уложиться в лимит
8–12 файлов:

- WSAVA + AAHA → `01_wsava_aaha_nutrition_assessment.md`;
- опасные продукты + породные риски → `12_toxic_foods_and_breed_risks.md`.

Все остальные темы имеют отдельный конспект.

## 2. Чанки и metadata

Параметры по умолчанию (`scripts/ingest_nutrition.py`):

- размер чанка — 560 символов, допустимый диапазон 400–600;
- перекрытие — 80 символов;
- границы — по пробелам и переводам строк, слова не разрезаются;
- заголовок H1 добавляется в начало каждого чанка;
- короткие хвосты добираются перекрытием, обрывки < 80 символов
  отбрасываются;
- одинаковые нормализованные чанки дедуплицируются.

Фактический dry-run по текущему корпусу:

```text
Файлов: 12 | чанков: 103 | тем: 12
Размер чанков: от 440 до 559 символов
```

Распределение по темам:

| Тема | Чанков |
|---|---:|
| `body_condition_score` | 8 |
| `chronic_kidney_disease` | 8 |
| `diabetes_mellitus` | 8 |
| `energy_requirements` | 9 |
| `food_allergy_elimination` | 8 |
| `gi_urolithiasis_heart_liver` | 10 |
| `life_stage_nutrition` | 9 |
| `obesity_weight_loss` | 8 |
| `pancreatitis_low_fat` | 9 |
| `pregnancy_lactation` | 8 |
| `toxic_foods_and_breed_risks` | 9 |
| `wsava_aaha_nutrition_assessment` | 9 |

Metadata каждого чанка:

| Поле | Значение |
|---|---|
| `source` | имя файла без `.md` |
| `title` | первый H1 |
| `topic` | тема из имени файла без числового префикса |
| `url` | первый URL из секции «Источники» |
| `year` | первое четырёхзначное значение года из «Источников» (если найдено) |

Идентификатор чанка стабилен: `<stem>-<номер>`, поэтому повторный запуск
обновляет те же записи через `upsert`.

## 3. Коллекция и режим индексации

- Коллекция по умолчанию — `nutrition_guidelines` (отдельно от
  `msd_vet_manual`).
- Модель по умолчанию — `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`.
- Режим по умолчанию — инкрементальный `upsert`; `--rebuild` удаляет
  коллекцию и собирает её заново.
- ChromaDB и sentence-transformers импортируются лениво, поэтому
  `--dry-run` работает без установленных RAG-зависимостей.

## 4. Реестр источников

`configs/nutrition/sources.yaml` содержит 12 записей с полями `id`, `title`,
`url`, `year`, `evidence_level`, `license_note`:

- WSAVA Global Nutrition Guidelines;
- AAHA Nutritional Assessment Guidelines;
- FEDIAF Nutritional Guidelines;
- AAFCO Dog and Cat Food Nutrient Profiles;
- NRC Nutrient Requirements of Dogs and Cats (2006);
- MSD Veterinary Manual;
- ASPCA Animal Poison Control Center;
- Pet Poison Helpline;
- FDA Center for Veterinary Medicine;
- IRIS Kidney Guidelines;
- AAFP Diabetes Management Guidelines;
- ACVIM Consensus Statements.

Для источников, где точный путь страницы может меняться, указан корневой
официальный раздел сайта. В `license_note` зафиксировано: в корпусе —
собственные конспекты, полные тексты не воспроизводятся.

## 5. Ограничения

1. **Не лечение.** В корпусе нет лечебных назначений, дозировок препаратов и
   токсинов. Формулировки отсылают к ветеринарному врачу.
2. **Не копии.** Тексты написаны своими словами; ссылки ведут на официальные
   страницы, а не на скачанные PDF.
3. **Только собаки и кошки.** Экзотические виды не включены.
4. **Точность дат.** Годы в реестре — ориентировочные даты публикации или
   редакции; для постоянно обновляемых сайтов (MSD, FDA, ASPCA) указан год
   проверки, а не «вечная» версия.
5. **Без RU→EN глоссария.** Расширение BM25 нутритивными терминами
   (`protein`, `phosphorus`, `taurine`, `MER`, `BCS`) — отдельная задача:
   существующий `app/rag_hybrid.py` в T-204 не менялся.
6. **Клинические детали.** Конспекты не заменяют руководства и не содержат
   диагностических критериев; при сложных случаях ассистент должен
   отправлять к врачу.
7. **ChromaDB не собрана.** В текущем окружении нет `chromadb` и
   `sentence-transformers`; проверен dry-run, реальная индексация — на
   машине с RAG-зависимостями.

## 6. Как обновлять корпус

1. Добавить или отредактировать `*.md` в `data/knowledge/nutrition/`.
   Обязательны H1, секция `## Источники` и ссылка на официальный источник.
2. При новом источнике добавить запись в `configs/nutrition/sources.yaml`
   (все шесть полей обязательны, `id` уникален).
3. Проверить состав и чанки:

   ```powershell
   .venv\Scripts\python.exe scripts/ingest_nutrition.py --dry-run
   ```

4. Собрать индекс (нужны chromadb и sentence-transformers):

   ```powershell
   .venv\Scripts\python.exe scripts/ingest_nutrition.py
   ```

   Полная пересборка:

   ```powershell
   .venv\Scripts\python.exe scripts/ingest_nutrition.py --rebuild
   ```

5. Перезапустить API, чтобы он перечитал коллекцию (как для
   `msd_vet_manual`, см. `DEPLOYMENT.md`).

## 7. Проверки

```text
pytest tests/test_nutrition_ingest.py -q    → 30 passed
ruff check scripts/ingest_nutrition.py tests/test_nutrition_ingest.py → All checks passed
mypy scripts/ingest_nutrition.py            → Success: no issues found
python scripts/ingest_nutrition.py --dry-run → 12 файлов, 103 чанка, 12 тем
```
