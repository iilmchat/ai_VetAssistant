"""Парсер текста этикетки корма (T-201).

Модуль превращает распознанный OCR-текст (RU/EN) в :class:`ParsedLabel`:
бренд, название, вид, возрастную стадию, форму выпуска, гарантированный
анализ, калорийность, состав и заявление о полнорационности. Работает
детерминированно, без БД, сети и LLM.

Принципы (Design_v2_Nutrition.md §9, RULES.md §1):

- значения не выдумываются: если число или единица не распознаны, поле
  остаётся ``None``;
- противоречия и пробелы в этикетке не исправляются молча, а попадают в
  ``warnings`` машинными кодами;
- ``confidence`` считается по доступным полям, а не по «красоте» текста;
- анализ на сухое вещество, Ca:P и полнорационность по AAFCO — зона
  :mod:`app.nutrition.food_math`, здесь только извлечение фактов.

Текст этикетки может содержать пользовательские данные, поэтому модуль
ничего не логирует.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

Species = Literal["dog", "cat"]
LifeStage = Literal["puppy", "kitten", "adult", "senior", "all"]
FoodForm = Literal["dry", "wet", "semi_moist", "treat", "complementary"]

__all__ = [
    "FieldValue",
    "FoodForm",
    "LifeStage",
    "ParsedLabel",
    "Species",
    "normalize_label_text",
    "parse_label_text",
    "parse_numeric",
]

#: Канонические ключи гарантированного анализа (проценты as-fed).
GA_KEYS: tuple[str, ...] = (
    "protein",
    "fat",
    "fiber",
    "ash",
    "moisture",
    "calcium",
    "phosphorus",
)

#: Веса полей в итоговой уверенности (Design_v2_Nutrition.md §9.2).
FIELD_WEIGHTS: dict[str, float] = {
    "protein": 0.2,
    "fat": 0.15,
    "moisture": 0.15,
    "kcal": 0.2,
    "species": 0.1,
    "life_stage": 0.1,
    "is_complete": 0.1,
}

#: Сумма компонентов этикетки, выше которой данные противоречивы.
_LABEL_SUM_LIMIT = 100.5
#: Ниже этой суммы гарантированный анализ неполон.
_INCOMPLETE_LABEL_SUM = 70.0
#: Обычный диапазон калорийности корма, ккал/кг.
_KCAL_MIN = 2000.0
_KCAL_MAX = 6000.0
#: Максимальная длина состава, символов.
_INGREDIENTS_LIMIT = 4000
#: 1 ккал = 4.184 кДж.
_KJ_PER_KCAL = 4.184


@dataclass(frozen=True)
class FieldValue:
    """Значение поля с уверенностью и исходным фрагментом.

    ``value`` — число для нутриентов и ``1.0``/``0.0`` для булевых признаков
    (``is_complete``) и распознанных категорий (``species``, ``life_stage``,
    ``form``). ``confidence`` — уверенность именно в этом поле, ``0..1``.
    ``raw`` — фрагмент текста этикетки, из которого получено значение.
    """

    value: float | None
    confidence: float
    raw: str | None = None


@dataclass(frozen=True)
class ParsedLabel:
    """Структурированный результат разбора этикетки."""

    brand: str | None
    product_name: str | None
    species: Species | None
    life_stage: LifeStage
    form: FoodForm
    guaranteed_analysis: dict[str, float | None]
    kcal_me_per_kg: float | None
    ingredients: str | None
    is_complete: bool | None
    confidence: float
    fields: dict[str, FieldValue]
    warnings: tuple[str, ...]
    text_length: int


@dataclass(frozen=True)
class _IngredientSection:
    """Найденный блок состава и его границы в нормализованном тексте."""

    text: str | None
    start: int
    end: int


# --- Нормализация и числа ---------------------------------------------------

_NUMBER_BODY = r"(?:\d{1,3}(?:[ \u00a0]\d{3})+|\d+(?:[.,]\d+)?)"
_NUMBER_RE = re.compile(rf"(?<![\d.,]){_NUMBER_BODY}")
_INLINE_NUMBER = rf"(?<![\d.,]){_NUMBER_BODY}"


def normalize_label_text(text: str) -> str:
    """Привести текст этикетки к каноническому виду.

    - ``casefold`` и замена ``ё`` → ``е``;
    - десятичная запятая между цифрами → точка;
    - неразрывные пробелы → обычные, схлопывание пробелов внутри строки;
    - пустые строки удаляются, но строки состава сохраняются раздельно.
    """
    if not text:
        return ""

    normalized = text.casefold().replace("ё", "е").replace("\u00a0", " ")
    normalized = re.sub(r"(?<=\d),(?=\d)", ".", normalized)

    lines: list[str] = []
    for raw_line in normalized.splitlines():
        line = re.sub(r"[ \t]+", " ", raw_line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def _to_number(raw: str) -> float | None:
    """Превратить числовой фрагмент в конечный ``float`` без домыслов."""
    cleaned = raw.replace("\u00a0", "").replace(" ", "").replace(",", ".").strip()
    if not cleaned:
        return None
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def parse_numeric(value: str) -> float | None:
    """Извлечь число из произвольной строки с единицами.

    Поддерживаются десятичная запятая, пробел-разделитель тысяч и знаки
    сравнения: ``"25,5 %"`` → ``25.5``, ``"3.5g/100g"`` → ``3.5``,
    ``"1 200 ккал/кг"`` → ``1200.0``, ``"<0.1%"`` → ``0.1``.
    """
    if not value:
        return None
    text = value.replace("\u00a0", " ").strip()
    match = _NUMBER_RE.search(text)
    if match is None:
        return None
    return _to_number(match.group(0))


# --- Гарантированный анализ -------------------------------------------------

_COMPONENT_ALIASES: dict[str, tuple[str, ...]] = {
    "protein": (
        "crude protein",
        "сырой протеин",
        "сырой белок",
        "протеин",
        "белок",
        "protein",
    ),
    "fat": ("crude fat", "сырой жир", "жир", "fat"),
    "fiber": (
        "crude fibre",
        "crude fiber",
        "сырая клетчатка",
        "клетчатка",
        "fibre",
        "fiber",
    ),
    "ash": ("crude ash", "сырая зола", "зола", "ash"),
    "moisture": ("влажность", "влага", "moisture", "water"),
    "calcium": ("кальций", "calcium", "ca"),
    "phosphorus": ("фосфор", "phosphorus", "p"),
}


def _alias_pattern(alias: str) -> str:
    """Собрать регулярное выражение для термина с границами слов."""
    body = r"\s+".join(re.escape(part) for part in alias.split())
    return rf"\b{body}\b"


def _compile_aliases(aliases: tuple[str, ...]) -> re.Pattern[str]:
    """Скомпилировать альтернацию терминов, длинные — первыми."""
    ordered = sorted(aliases, key=len, reverse=True)
    return re.compile("|".join(_alias_pattern(alias) for alias in ordered))


_COMPONENT_RES: dict[str, re.Pattern[str]] = {
    key: _compile_aliases(aliases) for key, aliases in _COMPONENT_ALIASES.items()
}

#: Единицы после числа. ``мг`` проверяется раньше ``г``, иначе «мг/100 г»
#: ошибочно распознается как «г/100 г».
_MILLIGRAM_100_RE = re.compile(r"(?:мг|mg)\s*/\s*100\s*(?:г|g)\b")
_GRAM_100_RE = re.compile(r"(?:г|g)\s*/\s*100\s*(?:г|g)\b")
_GRAM_KG_RE = re.compile(r"(?:г|g)\s*/\s*(?:кг|kg)\b")
_PLAIN_MASS_RE = re.compile(r"(?:мг|mg|г|g)\b")


def _parse_component_segment(segment: str) -> tuple[float, float, str] | None:
    """Вытащить процент из фрагмента после названия компонента.

    Возвращает ``(значение, уверенность, raw)`` или ``None``. Значение
    переводится в проценты as-fed; единица без базы (просто «г») считается
    неоднозначной и отклоняется.
    """
    match = _NUMBER_RE.search(segment)
    if match is None:
        return None
    value = _to_number(match.group(0))
    if value is None:
        return None

    tail = segment[match.end() :].lstrip().casefold()
    confidence = 1.0
    if tail.startswith("%") or tail.startswith("percent") or tail.startswith("процент"):
        percent = value
    elif _MILLIGRAM_100_RE.match(tail):
        percent = value / 1000.0
    elif _GRAM_100_RE.match(tail):
        percent = value
    elif _GRAM_KG_RE.match(tail):
        percent = value / 10.0
    elif _PLAIN_MASS_RE.match(tail):
        return None
    else:
        # Единица не указана: принимаем число как процент, но с меньшей
        # уверенностью. Значения > 100 % для компонента невозможны.
        percent = value
        confidence = 0.7

    if percent < 0 or percent > 100:
        return None
    return (round(percent, 2), confidence, segment[match.start() : match.end()].strip())


def _key_spans(text: str) -> list[tuple[int, int]]:
    """Позиции всех названий компонентов в тексте (для границ фрагментов)."""
    spans: list[tuple[int, int]] = []
    for pattern in _COMPONENT_RES.values():
        for match in pattern.finditer(text):
            spans.append((match.start(), match.end()))
    spans.sort()
    return spans


def _in_ingredients(position: int, section: _IngredientSection) -> bool:
    """Попадает ли позиция в блок состава (там не ищем анализ)."""
    return section.start >= 0 and section.start <= position < section.end


def _extract_component(
    text: str,
    key: str,
    spans: Sequence[tuple[int, int]],
    section: _IngredientSection,
) -> tuple[float | None, float, str | None]:
    """Найти первое валидное значение компонента."""
    pattern = _COMPONENT_RES[key]
    for match in pattern.finditer(text):
        if _in_ingredients(match.start(), section):
            continue
        # «Ca/P 1.2» — это отношение, а не фосфор.
        if match.start() > 0 and text[match.start() - 1] in "/:":
            continue

        limit = len(text)
        for start, _ in spans:
            if start >= match.end():
                limit = start
                break
        segment = text[match.end() : min(limit, match.end() + 120)]
        parsed = _parse_component_segment(segment)
        if parsed is not None:
            return parsed
    return (None, 0.0, None)


# --- Калорийность -----------------------------------------------------------

_KCAL_UNIT_FIRST_RE = re.compile(
    rf"(?P<unit>ккал|kcal)\s*/\s*(?P<basis>кг|kg|100\s*(?:г|g))"
    rf"\s*[:=—–-]?\s*(?P<num>{_INLINE_NUMBER})"
)
_KCAL_RE = re.compile(
    rf"(?P<num>{_INLINE_NUMBER})\s*(?P<unit>ккал|kcal)"
    rf"\s*/\s*(?P<basis>кг|kg|100\s*(?:г|g))"
)
_KJ_UNIT_FIRST_RE = re.compile(
    rf"(?P<unit>кдж|kj)\s*/\s*(?P<basis>кг|kg|100\s*(?:г|g))"
    rf"\s*[:=—–-]?\s*(?P<num>{_INLINE_NUMBER})"
)
_KJ_RE = re.compile(
    rf"(?P<num>{_INLINE_NUMBER})\s*(?P<unit>кдж|kj)"
    rf"\s*/\s*(?P<basis>кг|kg|100\s*(?:г|g))"
)
_ENERGY_MARKER_RE = re.compile(
    r"энергетическ\w*\s+ценност|обменн\w*\s+энерги"
    r"|metaboli[sz]able\s+energy|\bme\b"
)
_BARE_KCAL_RE = re.compile(r"\b(?:ккал|kcal)\b")
_KCAL_BASIS_100_RE = re.compile(r"(?:ккал|kcal|кдж|kj)\s*/\s*100")
_KCAL_BASIS_KG_RE = re.compile(r"(?:ккал|kcal|кдж|kj)\s*/\s*(?:кг|kg)")


def _convert_energy(raw: str, *, is_kj: bool, basis: str) -> float | None:
    """Перевести энергию в ккал/кг с учётом базы (кг или 100 г)."""
    value = _to_number(raw)
    if value is None or value <= 0:
        return None
    kcal = value / _KJ_PER_KCAL if is_kj else value
    if "100" in basis:
        kcal *= 10.0
    return round(kcal, 2)


def _kcal_without_basis(value: float, *, is_kj: bool) -> float | None:
    """Разрешить ккал без базы: крупные значения — на кг, малые — на 100 г."""
    if value <= 0:
        return None
    kcal = value / _KJ_PER_KCAL if is_kj else value
    if kcal < 1000.0:
        kcal *= 10.0
    return round(kcal, 2)


def _kcal_from_segment(segment: str) -> tuple[float, float, str] | None:
    """Извлечь энергию из фрагмента после маркера «энергетическая ценность»."""
    match = _NUMBER_RE.search(segment)
    if match is None:
        return None
    value = _to_number(match.group(0))
    if value is None:
        return None

    tail = segment[match.end() :].lstrip().casefold()
    is_kj = tail.startswith("кдж") or tail.startswith("kj")
    if _KCAL_BASIS_100_RE.match(tail):
        kcal = _convert_energy(match.group(0), is_kj=is_kj, basis="100")
    elif _KCAL_BASIS_KG_RE.match(tail):
        kcal = _convert_energy(match.group(0), is_kj=is_kj, basis="kg")
    else:
        kcal = _kcal_without_basis(value, is_kj=is_kj)
    if kcal is None:
        return None
    return (kcal, 0.8, segment[match.start() : match.end()].strip())


def _extract_kcal(text: str) -> tuple[float | None, float, str | None]:
    """Найти метаболическую энергию в ккал/кг.

    Порядок: явные единицы (включая ``кДж`` и «единица перед числом»),
    затем маркеры «энергетическая ценность»/``ME``, затем одиночное «ккал»
    рядом с числом. Без базы крупное значение считается на кг, малое — на
    100 г; такая догадка помечается пониженной уверенностью.
    """
    patterns: tuple[tuple[re.Pattern[str], bool], ...] = (
        (_KCAL_UNIT_FIRST_RE, False),
        (_KCAL_RE, False),
        (_KJ_UNIT_FIRST_RE, True),
        (_KJ_RE, True),
    )
    for pattern, is_kj in patterns:
        match = pattern.search(text)
        if match is None:
            continue
        value = _convert_energy(
            match.group("num"),
            is_kj=is_kj,
            basis=match.group("basis"),
        )
        if value is not None:
            return (value, 1.0, match.group(0)[:60])

    marker = _ENERGY_MARKER_RE.search(text)
    if marker is not None:
        parsed = _kcal_from_segment(text[marker.end() : marker.end() + 80])
        if parsed is not None:
            return parsed

    for match in _BARE_KCAL_RE.finditer(text):
        before = text[max(0, match.start() - 40) : match.start()]
        numbers = list(_NUMBER_RE.finditer(before))
        if not numbers:
            continue
        value = _to_number(numbers[-1].group(0))
        if value is None:
            continue
        kcal = _kcal_without_basis(value, is_kj=False)
        if kcal is not None:
            return (kcal, 0.6, numbers[-1].group(0))

    return (None, 0.0, None)


# --- Вид, стадия, форма, полнорационность ------------------------------------

_DOG_RE = re.compile(r"\b(?:dogs?|pupp(?:y|ies)|canine)\b|собак|собач|\bщен")
_CAT_RE = re.compile(r"\b(?:cats?|kittens?|feline)\b|кошк|кошек|кошач|котят|котен|котик")

_PUPPY_RE = re.compile(r"\b(?:pupp(?:y|ies)|junior|growth)\b|щен|юниор")
_KITTEN_RE = re.compile(r"\bkittens?\b|котят|котен")
_SENIOR_RE = re.compile(r"\b(?:senior|mature|elderly)\b|пожил|старш|престарел")
_ADULT_RE = re.compile(r"\badult\b|взросл")
_ALL_STAGE_RE = re.compile(
    r"\ball[- ]life[- ]stages?\b|\ball\s+ages\b|все\s+возраст|любой\s+возраст"
)

_TREAT_RE = re.compile(r"\btreats?\b|\bsnacks?\b|лакомств|поощр")
_COMPLEMENTARY_RE = re.compile(r"\bcomplementary\b|\btoppers?\b|\bmixers?\b|неполнорацион|добавк")
_SEMI_MOIST_RE = re.compile(r"semi[-_ ]?moist|\bsoft\b|полувлаж")
_WET_RE = re.compile(
    r"\bwet\b|\bcanned\b|\bpouches?\b|\bpate\b|\bterrine\b"
    r"|консерв|влажн(?!ост)|пауч|паштет"
)
_DRY_RE = re.compile(r"\bdry\b|\bkibble\b|\bcroquettes?\b|сух|гранул")

_COMPLETE_MARKER_RE = re.compile(r"\bcomplete\b|\bbalanced\b|полнорацион|сбалансирован")
_INCOMPLETE_RE = re.compile(
    r"\bnot\s+complete\b|\bincomplete\b|\bcomplementary\b|\btreats?\b"
    r"|\bsnacks?\b|\btoppers?\b|неполнорацион|не\s+полнорацион|лакомств|поощр"
)


def _detect_species(text: str) -> Species | None:
    """Вид животного; при упоминании обоих видов — ``None`` (не угадываем)."""
    has_dog = _DOG_RE.search(text) is not None
    has_cat = _CAT_RE.search(text) is not None
    if has_dog and has_cat:
        return None
    if has_dog:
        return "dog"
    if has_cat:
        return "cat"
    return None


def _detect_life_stage(text: str) -> tuple[LifeStage, bool]:
    """Возрастная стадия и признак явного указания на этикетке."""
    has_puppy = _PUPPY_RE.search(text) is not None
    has_kitten = _KITTEN_RE.search(text) is not None
    if has_puppy and has_kitten:
        return ("all", False)
    if has_puppy:
        return ("puppy", True)
    if has_kitten:
        return ("kitten", True)
    if _SENIOR_RE.search(text):
        return ("senior", True)
    if _ADULT_RE.search(text):
        return ("adult", True)
    if _ALL_STAGE_RE.search(text):
        return ("all", True)
    return ("all", False)


def _detect_form(text: str) -> tuple[FoodForm, bool]:
    """Форма выпуска и признак явного указания; по умолчанию ``dry``."""
    if _TREAT_RE.search(text):
        return ("treat", True)
    if _COMPLEMENTARY_RE.search(text):
        return ("complementary", True)
    if _SEMI_MOIST_RE.search(text):
        return ("semi_moist", True)
    if _WET_RE.search(text):
        return ("wet", True)
    if _DRY_RE.search(text):
        return ("dry", True)
    return ("dry", False)


def _detect_complete(lines: Sequence[str]) -> bool | None:
    """Заявление о полнорационности: отрицательные маркеры важнее.

    Проверяются только строки с явными маркерами, чтобы слова из списка
    ингредиентов («витаминные добавки») не создавали ложный отказ.
    """
    for line in lines:
        has_negative = _INCOMPLETE_RE.search(line) is not None
        if has_negative:
            return False
        if _COMPLETE_MARKER_RE.search(line) is not None:
            return True
    return None


def _form_text(text: str, section: _IngredientSection) -> str:
    """Текст для определения формы: без состава и слова «влажность».

    Иначе «рыбий жир» в составе и «влажность 10 %» в анализе дают ложные
    признаки формы.
    """
    if section.start >= 0:
        text = f"{text[: section.start]} {text[section.end :]}"
    return re.sub(r"влажност\w*", " ", text)


# --- Бренд, название, состав -------------------------------------------------

_INGREDIENT_MARKER_RE = re.compile(r"\b(?:состав|ингредиенты|ingredients)\b")
_BLOCK_STOP_RE = re.compile(
    r"^(?:гарантированн|guaranteed|пищевая\s+ценность|аналитическ|analytical"
    r"|энергетическ|калорийност|energy|nutrition\s+facts|условия\s+хранения"
    r"|срок\s+годности|рекомендации)"
)
_HEADER_STOP_RE = re.compile(
    r"^(?:гарантированн|guaranteed|пищевая\s+ценность|аналитическ|analytical"
    r"|энергетическ|калорийност|energy|nutrition\s+facts|состав|ингредиенты"
    r"|ingredients|условия\s+хранения|срок\s+годности|рекомендации)"
)
_BRAND_RE = re.compile(r"\b(?:brand|бренд|производител\w*|изготовител\w*)\b")
_PRODUCT_STOPWORDS: tuple[str, ...] = (
    "состав",
    "ингредиент",
    "гарантированн",
    "анализ",
    "пищев",
    "энерг",
    "калорийн",
    "бренд",
    "brand",
    "производител",
    "изготовител",
)


def _extract_ingredients(normalized: str) -> _IngredientSection:
    """Выделить состав после маркера до следующего блока."""
    lines = normalized.split("\n") if normalized else []
    offset = 0
    for index, line in enumerate(lines):
        marker = _INGREDIENT_MARKER_RE.search(line)
        if marker is None:
            offset += len(line) + 1
            continue

        start = offset + marker.start()
        parts: list[str] = []
        first = line[marker.end() :].strip(" \t:-—–")
        if first:
            parts.append(first)

        end = len(normalized)
        cursor = offset + len(line) + 1
        for follow in lines[index + 1 :]:
            if follow and _BLOCK_STOP_RE.match(follow):
                end = cursor
                break
            if follow:
                parts.append(follow)
            cursor += len(follow) + 1

        value = re.sub(r"\s+", " ", " ".join(parts)).strip()
        if not value:
            return _IngredientSection(None, start, end)
        return _IngredientSection(value[:_INGREDIENTS_LIMIT], start, end)
    return _IngredientSection(None, -1, -1)


def _header_lines(lines: Sequence[str]) -> list[str]:
    """Строки до первого блока анализа/состава (максимум шесть)."""
    header: list[str] = []
    for line in lines:
        if _HEADER_STOP_RE.match(line):
            break
        header.append(line)
        if len(header) >= 6:
            break
    return header


def _extract_brand(header: Sequence[str]) -> str | None:
    """Бренд из строки с явным маркером ``brand``/``бренд``/производитель."""
    for line in header:
        match = _BRAND_RE.search(line)
        if match is None:
            continue
        rest = line[match.end() :].strip(" \t:-—–")
        if rest:
            return rest[:120]
    return None


def _extract_product_name(header: Sequence[str]) -> str | None:
    """Первая подходящая строка заголовка как название продукта."""
    for line in header:
        if len(line) < 3 or len(line) > 120:
            continue
        if "%" in line:
            continue
        lowered = line.casefold()
        if any(word in lowered for word in _PRODUCT_STOPWORDS):
            continue
        if re.search(r"[a-zа-я]", lowered) is None:
            continue
        return line
    return None


# --- Публичный разбор --------------------------------------------------------


def parse_label_text(text: str) -> ParsedLabel:
    """Разобрать текст этикетки в :class:`ParsedLabel`.

    Функция чистая и детерминированная: одинаковый вход всегда даёт
    одинаковый результат. Значения не додумываются, а проблемы этикетки
    возвращаются кодами в ``warnings``.
    """
    normalized = normalize_label_text(text)
    lines = normalized.split("\n") if normalized else []
    section = _extract_ingredients(normalized)
    spans = _key_spans(normalized)

    guaranteed_analysis: dict[str, float | None] = {}
    fields: dict[str, FieldValue] = {}
    for key in GA_KEYS:
        value, field_confidence, raw = _extract_component(normalized, key, spans, section)
        guaranteed_analysis[key] = value
        fields[key] = FieldValue(
            value=value,
            confidence=field_confidence,
            raw=raw,
        )

    kcal, kcal_confidence, kcal_raw = _extract_kcal(normalized)
    fields["kcal"] = FieldValue(
        value=kcal,
        confidence=kcal_confidence,
        raw=kcal_raw,
    )

    species = _detect_species(normalized)
    fields["species"] = FieldValue(
        value=1.0 if species is not None else None,
        confidence=1.0 if species is not None else 0.0,
        raw=species,
    )

    life_stage, life_stage_explicit = _detect_life_stage(normalized)
    fields["life_stage"] = FieldValue(
        value=1.0 if life_stage_explicit else None,
        confidence=1.0 if life_stage_explicit else 0.0,
        raw=life_stage if life_stage_explicit else None,
    )

    form, form_explicit = _detect_form(_form_text(normalized, section))
    fields["form"] = FieldValue(
        value=1.0 if form_explicit else None,
        confidence=1.0 if form_explicit else 0.0,
        raw=form if form_explicit else None,
    )

    is_complete = _detect_complete(lines)
    if is_complete is None:
        fields["is_complete"] = FieldValue(None, 0.0, None)
    else:
        fields["is_complete"] = FieldValue(
            value=1.0 if is_complete else 0.0,
            confidence=1.0,
            raw="complete" if is_complete else "not_complete",
        )

    confidence = round(
        sum(weight for key, weight in FIELD_WEIGHTS.items() if fields[key].value is not None),
        2,
    )

    components = [
        guaranteed_analysis[key] for key in ("protein", "fat", "fiber", "ash", "moisture")
    ]
    component_sum = sum(value for value in components if value is not None)

    warnings: list[str] = []
    if component_sum > _LABEL_SUM_LIMIT:
        warnings.append("conflicting_label")
    if component_sum < _INCOMPLETE_LABEL_SUM:
        warnings.append("incomplete_analysis")
    if kcal is None:
        warnings.append("missing_calories")
    if species is None:
        warnings.append("species_unknown")
    if confidence < 0.75:
        warnings.append("low_confidence")
    if kcal is not None and not _KCAL_MIN <= kcal <= _KCAL_MAX:
        warnings.append("kcal_out_of_range")

    header = _header_lines(lines)

    return ParsedLabel(
        brand=_extract_brand(header),
        product_name=_extract_product_name(header),
        species=species,
        life_stage=life_stage,
        form=form,
        guaranteed_analysis=guaranteed_analysis,
        kcal_me_per_kg=kcal,
        ingredients=section.text,
        is_complete=is_complete,
        confidence=confidence,
        fields=fields,
        warnings=tuple(warnings),
        text_length=len(normalized),
    )
