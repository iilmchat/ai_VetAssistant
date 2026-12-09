"""Нутриентная база ингредиентов из USDA FoodData Central (T-216).

Модуль не ходит в сеть и не трогает БД: он превращает сырые записи FDC в
неизменяемые :class:`IngredientProfile` и отдаёт словарь полей для ORM
``Ingredient``. Импортёр ``scripts/import_usda_ingredients.py`` отвечает за
дедупликацию, провенанс и запись.

Принципы маппинга (Design_v2_Nutrition.md §4.7, §6.8, §7.5):

- USDA nutrient number -> поле берётся из
  ``configs/nutrition/ingredient_mapping.yaml``, а не из кода;
- значения считаются на 100 г в базисе ``raw`` / ``cooked`` / ``dry``;
- таурин, арахидоновая кислота и омега-3 заполняются только при наличии
  явного поля или названия нутриента в исходнике — номера не выдумываются;
- ``description`` становится ``name_en``, ``fdcId`` — ``source_ref``;
- русское название и категория берутся из YAML-маппинга, иначе категория
  угадывается по ключевым словам, а ``name_ru`` совпадает с ``name_en``;
- запись без названия или без калорийности/белка/жира бесполезна для
  расчёта рациона и пропускается.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, cast

import yaml

from configs.settings import PROJECT_ROOT

#: Поля нутриентов, которые хранит ORM-модель ``Ingredient``.
NUTRIENT_FIELDS: tuple[str, ...] = (
    "water",
    "protein",
    "fat",
    "fiber",
    "ash",
    "kcal",
    "calcium",
    "phosphorus",
    "taurine",
    "arachidonic_acid",
    "zinc",
    "iron",
    "copper",
    "vitamin_a",
    "vitamin_d",
    "vitamin_e",
    "omega3",
)

#: Минералы и витамины, влияющие на confidence.
_MICRONUTRIENTS: tuple[str, ...] = (
    "calcium",
    "phosphorus",
    "zinc",
    "iron",
    "copper",
    "vitamin_a",
    "vitamin_d",
    "vitamin_e",
)

#: Явные верхнеуровневые поля FDC/ручных выгрузок для нестандартных нутриентов.
_EXPLICIT_FIELDS: tuple[str, ...] = ("taurine", "arachidonic_acid", "omega3")

#: Путь к маппингу по умолчанию.
DEFAULT_MAPPING_PATH = (
    PROJECT_ROOT / "configs" / "nutrition" / "ingredient_mapping.yaml"
)

#: Максимальная длина названия в ORM (String(200)).
_MAX_NAME_LENGTH = 200

#: Максимальная длина ``source_ref`` в ORM (String(100)).
_MAX_SOURCE_REF_LENGTH = 100

_NUMBER_RE = re.compile(r"[-+]?\d+(?:[.,]\d+)?")


@dataclass(frozen=True)
class IngredientProfile:
    """Нормализованный нутриентный профиль ингредиента на 100 г."""

    name_ru: str
    name_en: str
    category: str
    species: str
    basis: str
    nutrients: dict[str, float | None]
    is_supplement: bool
    source_ref: str | None
    confidence: float
    safety_flags: tuple[str, ...]


@dataclass(frozen=True)
class _MappingParts:
    """Подготовленные части YAML-маппинга для быстрого парсинга."""

    numbers: Mapping[str, str]
    translations: Mapping[str, Mapping[str, Any]]
    category_rules: tuple[tuple[str, tuple[str, ...]], ...]


_LAST_MAPPING_KEY: int | None = None
_LAST_MAPPING_PARTS: _MappingParts | None = None


@lru_cache(maxsize=1)
def _default_mapping() -> Mapping[str, Any]:
    """Прочитать YAML-маппинг по умолчанию (пустой mapping при ошибке)."""
    if not DEFAULT_MAPPING_PATH.exists():
        return {}
    try:
        payload: Any = yaml.safe_load(
            DEFAULT_MAPPING_PATH.read_text(encoding="utf-8")
        )
    except (OSError, yaml.YAMLError):
        return {}
    if isinstance(payload, Mapping):
        return cast(Mapping[str, Any], payload)
    return {}


def _number_key(value: Any) -> str | None:
    """Нормализовать USDA nutrient number в строку без хвоста ``.0``."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return str(int(value)) if value.is_integer() else str(value)
    if isinstance(value, str):
        text = value.strip()
        return text or None
    return None


def _parse_number_map(payload: Mapping[str, Any]) -> dict[str, str]:
    """Собрать ``nutrient number -> поле`` из секции ``nutrient_numbers``."""
    raw = payload.get("nutrient_numbers")
    if not isinstance(raw, Mapping):
        return {}
    result: dict[str, str] = {}
    for key, value in raw.items():
        number = _number_key(key)
        if number is None or not isinstance(value, str) or not value.strip():
            continue
        result[number] = value.strip()
    return result


def _parse_translations(payload: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """Индексировать переводы по ``name_en`` и ``aliases`` (casefold)."""
    raw = payload.get("translations")
    if not isinstance(raw, list):
        return {}
    index: dict[str, Mapping[str, Any]] = {}
    for entry in raw:
        if not isinstance(entry, Mapping):
            continue
        typed = cast(Mapping[str, Any], entry)
        names: list[str] = []
        name_en = typed.get("name_en")
        if isinstance(name_en, str) and name_en.strip():
            names.append(name_en.strip().casefold())
        aliases = typed.get("aliases")
        if isinstance(aliases, list):
            names.extend(
                alias.strip().casefold()
                for alias in aliases
                if isinstance(alias, str) and alias.strip()
            )
        for name in names:
            index.setdefault(name, typed)
    return index


def _parse_category_rules(
    payload: Mapping[str, Any],
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Развернуть секцию ``categories`` в упорядоченные правила."""
    raw = payload.get("categories")
    if not isinstance(raw, list):
        return ()
    rules: list[tuple[str, tuple[str, ...]]] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            continue
        typed = cast(Mapping[str, Any], entry)
        name = typed.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        keywords_raw = typed.get("keywords")
        keywords: list[str] = []
        if isinstance(keywords_raw, list):
            keywords.extend(
                keyword.strip().casefold()
                for keyword in keywords_raw
                if isinstance(keyword, str) and keyword.strip()
            )
        rules.append((name.strip(), tuple(keywords)))
    return tuple(rules)


def _mapping_parts(mapping: Mapping[str, Any] | None) -> _MappingParts:
    """Подготовить маппинг; последний объект кэшируется для потокового импорта."""
    global _LAST_MAPPING_KEY, _LAST_MAPPING_PARTS

    key = id(mapping) if mapping is not None else -1
    if _LAST_MAPPING_PARTS is not None and key == _LAST_MAPPING_KEY:
        return _LAST_MAPPING_PARTS

    payload = mapping if mapping is not None else _default_mapping()
    parts = _MappingParts(
        numbers=_parse_number_map(payload),
        translations=_parse_translations(payload),
        category_rules=_parse_category_rules(payload),
    )
    _LAST_MAPPING_KEY = key
    _LAST_MAPPING_PARTS = parts
    return parts


def nutrient_number_map() -> dict[str, str]:
    """Вернуть карту ``USDA nutrient number -> поле ``Ingredient``.

    Значения читаются из ``configs/nutrition/ingredient_mapping.yaml``.
    Номера таурина/арахидоновой кислоты/омега-3 в карте отсутствуют
    намеренно: для них нет стабильных стандартных номеров.
    """
    return dict(_mapping_parts(None).numbers)


def _keyword_match(text: str, keyword: str) -> bool:
    """Найти ключевое слово по границам букв (``oat`` не матчит ``goat``)."""
    start = 0
    while True:
        index = text.find(keyword, start)
        if index < 0:
            return False
        before = text[index - 1] if index > 0 else " "
        end = index + len(keyword)
        after = text[end] if end < len(text) else " "
        if not before.isalpha() and not after.isalpha():
            return True
        start = index + 1


def normalize_category(name: str) -> str:
    """Определить категорию ингредиента: meat/fish/.../other.

    Правила и их порядок заданы в ``configs/nutrition/ingredient_mapping.yaml``:
    добавки проверяются раньше масел, рыбий жир — раньше рыбы. Неизвестное
    описание получает ``other``.
    """
    text = " ".join(name.casefold().split())
    if not text:
        return "other"
    for category, keywords in _mapping_parts(None).category_rules:
        if any(_keyword_match(text, keyword) for keyword in keywords):
            return category
    return "other"


def _to_float(value: Any) -> float | None:
    """Привести число/строку/словарь к конечному float без домыслов."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, str):
        match = _NUMBER_RE.search(value)
        if match is None:
            return None
        try:
            number = float(match.group(0).replace(",", "."))
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    if isinstance(value, Mapping):
        mapping = cast(Mapping[str, Any], value)
        for key in ("value", "amount"):
            if key in mapping:
                return _to_float(mapping[key])
    return None


def _clean_text(value: Any, *, limit: int) -> str | None:
    """Схлопнуть пробелы и обрезать текст под ограничение колонки."""
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    if not text:
        return None
    return text[:limit]


def _extract_name_en(raw: Mapping[str, Any]) -> str | None:
    """Название ингредиента из ``description``."""
    return _clean_text(raw.get("description"), limit=_MAX_NAME_LENGTH)


def _extract_source_ref(raw: Mapping[str, Any]) -> str | None:
    """Идентификатор записи FDC (``fdcId`` / ``fdc_id``)."""
    for key in ("fdcId", "fdc_id"):
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            continue
        text = str(value).strip()
        if text:
            return text[:_MAX_SOURCE_REF_LENGTH]
    return None


def _iter_nutrient_entries(
    raw: Mapping[str, Any],
) -> Iterator[tuple[Any, Any, Any]]:
    """Развернуть ``foodNutrients`` в тройки ``(number, name, amount)``.

    Поддерживаются оба варианта FDC: ``{nutrient: {number, name}, amount}``
    и плоский ``{nutrientNumber, nutrientName, value}``.
    """
    items = raw.get("foodNutrients")
    if not isinstance(items, list):
        return
    for item in items:
        if not isinstance(item, Mapping):
            continue
        entry = cast(Mapping[str, Any], item)
        number: Any = entry.get("number")
        name: Any = entry.get("name")
        amount: Any = entry.get("amount")
        nutrient = entry.get("nutrient")
        if isinstance(nutrient, Mapping):
            nested = cast(Mapping[str, Any], nutrient)
            if number is None:
                number = nested.get("number")
            if name is None:
                name = nested.get("name")
            if amount is None:
                amount = nested.get("amount")
        if number is None:
            number = entry.get("nutrientNumber")
        if name is None:
            name = entry.get("nutrientName")
        if amount is None:
            amount = entry.get("value")
        yield number, name, amount


def _field_from_name(name: Any) -> str | None:
    """Поле для нутриентов без стандартного USDA number.

    Срабатывает только на явное название в исходнике. Суммы EPA/DHA не
    складываются в омега-3: поле заполняется лишь при явном ``omega-3``.
    """
    if not isinstance(name, str):
        return None
    text = name.casefold()
    if "taurine" in text:
        return "taurine"
    if "arachidonic" in text:
        return "arachidonic_acid"
    if "omega-3" in text or "omega 3" in text or text.strip() == "omega3":
        return "omega3"
    return None


def _extract_nutrients(
    raw: Mapping[str, Any],
    numbers: Mapping[str, str],
) -> dict[str, float | None]:
    """Собрать нутриенты на 100 г; отрицательные значения отбрасываются."""
    nutrients: dict[str, float | None] = {
        field: None for field in NUTRIENT_FIELDS
    }

    for number, name, amount in _iter_nutrient_entries(raw):
        key = _number_key(number)
        field = numbers.get(key) if key is not None else None
        if field is None:
            field = _field_from_name(name)
        if field is None or field not in nutrients:
            continue
        if nutrients[field] is not None:
            continue
        value = _to_float(amount)
        if value is not None and value >= 0:
            nutrients[field] = round(value, 4)

    for field in _EXPLICIT_FIELDS:
        if nutrients[field] is not None:
            continue
        value = _to_float(raw.get(field))
        if value is not None and value >= 0:
            nutrients[field] = round(value, 4)

    return nutrients


def _detect_basis(name_en: str) -> str:
    """Базис на 100 г: по умолчанию сырой, при cooked/boiled — варёный."""
    text = name_en.casefold()
    if "cooked" in text or "boiled" in text:
        return "per_100g_cooked"
    return "per_100g_raw"


def quality_score(profile: IngredientProfile) -> float:
    """Оценить полноту нутриентного профиля от 0 до 1.

    Веса: калорийность 0.30, белок 0.15, жир 0.15, минералы/витамины до 0.40
    (по 0.10 за каждый из первых четырёх). Полный профиль даёт 1.0.
    """
    score = 0.0
    if profile.nutrients.get("kcal") is not None:
        score += 0.30
    if profile.nutrients.get("protein") is not None:
        score += 0.15
    if profile.nutrients.get("fat") is not None:
        score += 0.15
    present = sum(
        1 for field in _MICRONUTRIENTS if profile.nutrients.get(field) is not None
    )
    score += min(present, 4) * 0.10
    return round(min(max(score, 0.0), 1.0), 2)


def parse_usda_food(
    raw: Mapping[str, Any],
    *,
    mapping: Mapping[str, Any] | None = None,
) -> IngredientProfile | None:
    """Превратить запись FDC в :class:`IngredientProfile` или ``None``.

    Запись пропускается, если нет ``description`` или нет ни калорийности,
    ни белка/жира. ``confidence`` равен :func:`quality_score`.
    """
    name_en = _extract_name_en(raw)
    if name_en is None:
        return None

    parts = _mapping_parts(mapping)
    nutrients = _extract_nutrients(raw, parts.numbers)
    if (
        nutrients["kcal"] is None
        and nutrients["protein"] is None
        and nutrients["fat"] is None
    ):
        return None

    entry = parts.translations.get(name_en.casefold())
    name_ru = name_en
    category: str | None = None
    if entry is not None:
        translated = _clean_text(entry.get("name_ru"), limit=_MAX_NAME_LENGTH)
        if translated is not None:
            name_ru = translated
        raw_category = entry.get("category")
        if isinstance(raw_category, str) and raw_category.strip():
            category = raw_category.strip()
    if category is None:
        category = normalize_category(name_en)

    basis = _detect_basis(name_en)
    profile = IngredientProfile(
        name_ru=name_ru,
        name_en=name_en,
        category=category,
        species="both",
        basis=basis,
        nutrients=nutrients,
        is_supplement=category == "supplement",
        source_ref=_extract_source_ref(raw),
        confidence=0.0,
        safety_flags=(),
    )
    return replace(profile, confidence=quality_score(profile))


def to_orm_values(profile: IngredientProfile) -> dict[str, Any]:
    """Поля для ORM-модели ``Ingredient`` (без ``source_id``/``created_at``)."""
    values: dict[str, Any] = {
        "name_ru": profile.name_ru,
        "name_en": profile.name_en,
        "category": profile.category,
        "species": profile.species,
        "basis": profile.basis,
        "is_supplement": profile.is_supplement,
        "source_ref": profile.source_ref,
        "confidence": profile.confidence,
        "safety_flags": list(profile.safety_flags),
    }
    values.update(profile.nutrients)
    return values


def _yield_foods(payload: Any) -> Iterator[Mapping[str, Any]]:
    """Развернуть JSON-объект/массив FDC в записи продуктов."""
    if isinstance(payload, Mapping):
        mapping = cast(Mapping[str, Any], payload)
        for key in ("foods", "FoundationFoods", "SRLegacyFoods", "BrandedFoods"):
            items = mapping.get(key)
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, Mapping):
                        yield cast(Mapping[str, Any], item)
                return
        yield mapping
        return
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, Mapping):
                yield cast(Mapping[str, Any], item)


def iter_usda_foods(path: Path) -> Iterator[Mapping[str, Any]]:
    """Прочитать JSON-массив, JSON-объект или JSONL с записями FDC."""
    if not path.exists():
        raise FileNotFoundError(f"файл не найден: {path}")

    suffix = path.suffix.lower()
    if suffix in {".jsonl", ".ndjson"}:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped:
                    continue
                record = json.loads(stripped)
                if isinstance(record, Mapping):
                    yield cast(Mapping[str, Any], record)
        return

    if suffix == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        yield from _yield_foods(payload)
        return

    raise ValueError(
        f"неподдерживаемый формат {path.suffix!r}: ожидается JSONL или JSON"
    )
