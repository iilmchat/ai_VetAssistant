"""Импорт и нормализация открытого каталога кормов (T-215).

Модуль не ходит в сеть и не трогает БД: он превращает сырые записи Open Pet
Food Facts (OPFF) в неизменяемые :class:`CatalogProduct` и отдаёт словарь
полей для ORM ``Food``. Импортёр ``scripts/import_pet_food_facts.py``
отвечает за дедупликацию, провенанс и запись.

Принципы маппинга (Design_v2_Nutrition.md §4.7, §6.2):

- ``code`` (штрихкод) обязателен и становится ``source_id``;
- вид животного не угадывается: если в тегах/названии нет явного dog/cat,
  продукт пропускается;
- гарантированный анализ читается из ``nutriments`` (``*_100g``) и из
  верхнеуровневых процентных полей (``proteins``, ``fat`` и т.д.);
- ``kcal_me_per_kg`` берётся только из ``energy-kcal_100g`` × 10; kJ не
  пересчитываются;
- ``is_complete`` равен ``True`` только при явном заявлении о
  полнорационности, иначе ``None`` (не ``False``);
- лицензия OPFF — ``ODbL-1.0``, каждый продукт хранит ссылку на источник.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, cast

#: Имя источника для колонки ``foods.source`` и реестра ``catalog_sources``.
OPEN_PET_FOOD_FACTS = "open_pet_food_facts"

#: Лицензия базы Open Pet Food Facts.
OPFF_LICENSE = "ODbL-1.0"

#: Шаблон публичной карточки продукта.
OPFF_PRODUCT_URL = "https://world.openpetfoodfacts.org/product/{code}"

#: Канонические ключи гарантированного анализа (в процентах as-fed).
GUARANTEED_ANALYSIS_KEYS: tuple[str, ...] = (
    "protein",
    "fat",
    "fiber",
    "ash",
    "moisture",
)

_GA_ALIASES: dict[str, tuple[str, ...]] = {
    "protein": ("proteins_100g", "protein_100g", "proteins", "protein"),
    "fat": ("fats_100g", "fat_100g", "fats", "fat"),
    "fiber": ("fiber_100g", "fibers_100g", "fibres_100g", "fiber", "fibers", "fibres"),
    "ash": ("ash_100g", "ash"),
    "moisture": ("moisture_100g", "water_100g", "moisture", "water"),
}

_ENERGY_KCAL_KEYS: tuple[str, ...] = (
    "energy-kcal_100g",
    "energy_kcal_100g",
    "energy-kcal",
    "energy_kcal",
    "kcal_100g",
    "energy-kcal_value",
)

_BOTH_RE = re.compile(
    r"\b(?:both|dogs?\s*(?:and|&)\s*cats?|cats?\s*(?:and|&)\s*dogs?)\b"
    r"|собак\w*\s+и\s+кош",
    re.IGNORECASE,
)
_DOG_RE = re.compile(r"\b(?:dogs?|canine)\b|собак|щен", re.IGNORECASE)
_CAT_RE = re.compile(
    r"\b(?:cats?|feline|kittens?)\b|кошк|кошек|кошкам|котят|котён|котик",
    re.IGNORECASE,
)

_PUPPY_RE = re.compile(r"\b(?:pupp(?:y|ies)|junior|growth)\b|щен|юниор", re.IGNORECASE)
_KITTEN_RE = re.compile(r"\bkittens?\b|котят|котён", re.IGNORECASE)
_SENIOR_RE = re.compile(
    r"\b(?:senior|mature|elderly)\b|пожил|старш|престарел",
    re.IGNORECASE,
)
_ADULT_RE = re.compile(r"\badult\b|взросл", re.IGNORECASE)
_ALL_AGES_RE = re.compile(
    r"\ball[- ]life[- ]stages?\b|\ball ages\b|все возраст|любой возраст",
    re.IGNORECASE,
)

_TREAT_RE = re.compile(
    r"\btreats?\b|\bsnacks?\b|\bbiscuits?\b|\bchews?\b|лакомств|поощр",
    re.IGNORECASE,
)
_COMPLEMENTARY_RE = re.compile(
    r"\bcomplementary\b|\btoppers?\b|\bmixers?\b|добавк|неполнорацион",
    re.IGNORECASE,
)
_SEMI_MOIST_RE = re.compile(r"semi[-_ ]?moist|\bsoft\b|полувлаж", re.IGNORECASE)
_WET_RE = re.compile(
    r"\bwet\b|\bcanned\b|\bcan\b|\bpouch(?:es)?\b|\bpate\b|\bterrine\b"
    r"|консерв|влажн|пауч",
    re.IGNORECASE,
)
_DRY_RE = re.compile(r"\bdry\b|\bkibble\b|\bcroquettes?\b|сух|гранул", re.IGNORECASE)

_COMPLETE_RE = re.compile(r"\bcomplete\b|полнорацион", re.IGNORECASE)
_INCOMPLETE_RE = re.compile(
    r"\b(?:not\s+complete|incomplete|complementary|treats?|snacks?)\b"
    r"|неполнорацион|лакомств",
    re.IGNORECASE,
)

_SPECIES_KEYS: tuple[str, ...] = (
    "species",
    "categories_tags",
    "labels_tags",
    "product_name",
    "generic_name",
    "ingredients_text",
)
_LIFE_STAGE_KEYS: tuple[str, ...] = (
    "life_stage",
    "age_range",
    "categories_tags",
    "labels_tags",
    "product_name",
    "generic_name",
)
_FORM_KEYS: tuple[str, ...] = (
    "form",
    "categories_tags",
    "labels_tags",
    "product_name",
    "generic_name",
)


@dataclass(frozen=True)
class CatalogProduct:
    """Нормализованный продукт открытого каталога.

    ``raw`` сохраняет исходную запись для аудита, но в БД не пишется.
    ``is_complete`` — ``True`` только при явном заявлении о полнорационности,
    иначе ``None``.
    """

    source: str
    source_id: str
    brand: str
    product_name: str
    species: str
    life_stage: str
    form: str
    guaranteed_analysis: dict[str, float | None]
    kcal_me_per_kg: float | None
    ingredients: str | None
    aafco_statement: str | None
    source_url: str | None
    license: str
    confidence: float
    raw: dict[str, Any]
    is_complete: bool | None = None


def _as_mapping(value: Any) -> Mapping[str, Any]:
    """Вернуть ``value`` как mapping или пустой mapping."""
    if isinstance(value, Mapping):
        return cast(Mapping[str, Any], value)
    return {}


def _string_items(value: Any) -> Iterator[str]:
    """Рекурсивно развернуть строки из скаляров, списков и словарей."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _string_items(item)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _string_items(item)


def _collect_text(raw: Mapping[str, Any], keys: Sequence[str]) -> str:
    """Склеить и нормализовать текст перечисленных полей."""
    parts: list[str] = []
    for key in keys:
        parts.extend(_string_items(raw.get(key)))
    return " ".join(parts).casefold()


def _source_text(raw: Any, keys: Sequence[str]) -> str:
    """Текст для нормализации: mapping, строка или список строк."""
    if isinstance(raw, Mapping):
        return _collect_text(cast(Mapping[str, Any], raw), keys)
    if isinstance(raw, str):
        return raw.casefold()
    return " ".join(_string_items(raw)).casefold()


def normalize_species(raw: Any) -> str | None:
    """Определить вид: ``dog``, ``cat``, ``both`` или ``None``.

    ``both`` возвращается только при явном указании обоих видов (тег both
    или одновременное упоминание собак и кошек). Если вид не указан —
    ``None``: импортёр пропускает такой продукт вместо угадывания.
    """
    if isinstance(raw, Mapping):
        explicit = cast(Mapping[str, Any], raw).get("species")
        if isinstance(explicit, str) and explicit.strip().lower() in {
            "dog",
            "cat",
            "both",
        }:
            return explicit.strip().lower()

    text = _source_text(raw, _SPECIES_KEYS)
    if not text.strip():
        return None
    if _BOTH_RE.search(text):
        return "both"

    has_dog = _DOG_RE.search(text) is not None
    has_cat = _CAT_RE.search(text) is not None
    if has_dog and has_cat:
        return "both"
    if has_dog:
        return "dog"
    if has_cat:
        return "cat"
    return None


def normalize_life_stage(raw: Any) -> str:
    """Определить возрастную стадию; неизвестная — ``all``.

    Поддерживаются теги OPFF и русские подписи. Если одновременно указаны
    щенки и котята (редкий универсальный продукт), возвращается ``all``.
    """
    if isinstance(raw, Mapping):
        explicit = cast(Mapping[str, Any], raw).get("life_stage")
        if isinstance(explicit, str):
            value = explicit.strip().lower()
            if value in {"puppy", "kitten", "adult", "senior", "all"}:
                return value

    text = _source_text(raw, _LIFE_STAGE_KEYS)
    has_puppy = _PUPPY_RE.search(text) is not None
    has_kitten = _KITTEN_RE.search(text) is not None
    if has_puppy and has_kitten:
        return "all"
    if has_puppy:
        return "puppy"
    if has_kitten:
        return "kitten"
    if _SENIOR_RE.search(text):
        return "senior"
    if _ADULT_RE.search(text):
        return "adult"
    return "all"


def normalize_form(raw: Any) -> str:
    """Определить форму корма: dry/wet/semi_moist/treat/complementary.

    Сначала используются явные теги и название, затем влажность из
    гарантированного анализа. Если данных нет, возвращается ``dry`` —
    самый частый формат; ``quality_score`` при этом не повышается.
    """
    if isinstance(raw, Mapping):
        explicit = cast(Mapping[str, Any], raw).get("form")
        if isinstance(explicit, str):
            value = explicit.strip().lower()
            if value in {
                "dry",
                "wet",
                "semi_moist",
                "treat",
                "complementary",
            }:
                return value

    text = _source_text(raw, _FORM_KEYS)
    if _TREAT_RE.search(text):
        return "treat"
    if _COMPLEMENTARY_RE.search(text):
        return "complementary"
    if _SEMI_MOIST_RE.search(text):
        return "semi_moist"
    if _WET_RE.search(text):
        return "wet"
    if _DRY_RE.search(text):
        return "dry"

    moisture = normalize_guaranteed_analysis(raw)["moisture"]
    if moisture is not None:
        if moisture >= 60:
            return "wet"
        if moisture >= 20:
            return "semi_moist"
    return "dry"


def _to_float(value: Any) -> float | None:
    """Привести число/строку/словарь к конечному float без домыслов."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, str):
        match = re.search(r"[-+]?\d+(?:[.,]\d+)?", value)
        if match is None:
            return None
        try:
            number = float(match.group(0).replace(",", "."))
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    if isinstance(value, Mapping):
        mapping = cast(Mapping[str, Any], value)
        for key in ("value", "amount", "100g"):
            if key in mapping:
                return _to_float(mapping[key])
    return None


def _first_number(
    sources: Sequence[Mapping[str, Any]],
    keys: Sequence[str],
) -> float | None:
    """Первое числовое значение по списку источников и ключей."""
    for source in sources:
        for key in keys:
            number = _to_float(source.get(key))
            if number is not None:
                return number
    return None


def _first_percent(
    sources: Sequence[Mapping[str, Any]],
    keys: Sequence[str],
) -> float | None:
    """Процент 0..100; значения вне диапазона отбрасываются."""
    value = _first_number(sources, keys)
    if value is None or value < 0 or value > 100:
        return None
    return round(value, 2)


def _nutrient_sources(raw: Any) -> list[Mapping[str, Any]]:
    """Источники нутриентов: сначала ``nutriments``, затем сама запись."""
    record = _as_mapping(raw)
    nutriments = _as_mapping(record.get("nutriments"))
    return [nutriments, record] if nutriments else [record]


def normalize_guaranteed_analysis(raw: Any) -> dict[str, float | None]:
    """Собрать гарантированный анализ в процентах.

    Поддерживаются оба варианта OPFF: ``nutriments.*_100g`` и
    верхнеуровневые ``proteins``/``fat``/``fiber``/``ash``/``moisture``.
    Отсутствующие поля остаются ``None`` — значения не выдумываются.
    """
    sources = _nutrient_sources(raw)
    return {
        key: _first_percent(sources, aliases)
        for key, aliases in _GA_ALIASES.items()
    }


def _kcal_per_100g(raw: Any) -> float | None:
    """Калорийность на 100 г из OPFF (только kcal, без пересчёта kJ)."""
    value = _first_number(_nutrient_sources(raw), _ENERGY_KCAL_KEYS)
    if value is None or value <= 0:
        return None
    return round(value, 2)


def _extract_code(raw: Mapping[str, Any]) -> str | None:
    """Штрихкод продукта из ``code``/``barcode``."""
    for key in ("code", "barcode"):
        value = raw.get(key)
        if isinstance(value, (str, int)) and not isinstance(value, bool):
            code = str(value).strip()
            if code:
                return code
    return None


def _first_brand_text(value: Any) -> str | None:
    """Первый бренд из строки ``"A, B"`` или списка."""
    if isinstance(value, str):
        first = value.split(",")[0].strip()
        return first or None
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, str) and item.strip():
                return item.strip()
    return None


def _extract_brand(raw: Mapping[str, Any]) -> str | None:
    """Бренд: ``brands``, затем ``brands_tags``."""
    brand = _first_brand_text(raw.get("brands"))
    if brand:
        return brand

    tags = raw.get("brands_tags")
    if isinstance(tags, str):
        tags = [tags]
    if isinstance(tags, (list, tuple)):
        for item in tags:
            if not isinstance(item, str) or not item.strip():
                continue
            value = item.strip()
            if ":" in value:
                value = value.split(":", 1)[1]
            value = value.replace("-", " ").strip()
            if value:
                return value
    return None


def _extract_product_name(raw: Mapping[str, Any]) -> str | None:
    """Название продукта с fallback на локализованные поля."""
    for key in ("product_name", "product_name_en", "product_name_ru", "generic_name"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _extract_ingredients(raw: Mapping[str, Any]) -> str | None:
    """Текст состава, если он есть."""
    value = raw.get("ingredients_text")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _extract_aafco(raw: Mapping[str, Any]) -> str | None:
    """Заявление о полнорационности по AAFCO/этикетке."""
    for key in ("aafco_statement", "aafco", "statement"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _is_complete(raw: Mapping[str, Any], aafco_statement: str | None) -> bool | None:
    """``True`` только при явном заявлении complete; иначе ``None``.

    Явные маркеры «not complete», «incomplete», «complementary» и «treat»
    дают ``False``: такой корм не является полнорационным.
    """
    tags_text = _collect_text(raw, ("labels_tags", "categories_tags"))
    for text in (aafco_statement, tags_text):
        if text and _INCOMPLETE_RE.search(text):
            return False
    if aafco_statement and _COMPLETE_RE.search(aafco_statement):
        return True
    if _COMPLETE_RE.search(tags_text):
        return True
    return None


def product_skip_reason(raw: Mapping[str, Any]) -> str | None:
    """Причина пропуска записи или ``None``, если продукт пригоден.

    Коды причин стабильны: их использует отчёт импортёра.
    """
    if _extract_code(raw) is None:
        return "missing_code"
    if _extract_brand(raw) is None:
        return "missing_brand"
    if _extract_product_name(raw) is None:
        return "missing_product_name"
    if normalize_species(raw) is None:
        return "unknown_species"
    return None


def _url_for_code(code: str) -> str:
    return OPFF_PRODUCT_URL.format(code=code)


def parse_opff_product(raw: Mapping[str, Any]) -> CatalogProduct | None:
    """Превратить запись OPFF в :class:`CatalogProduct` или ``None``.

    Продукт пропускается, если нет штрихкода, бренда, названия или явного
    вида (dog/cat/both). ``confidence`` равен :func:`quality_score`.
    """
    if product_skip_reason(raw) is not None:
        return None

    code = _extract_code(raw)
    brand = _extract_brand(raw)
    product_name = _extract_product_name(raw)
    species = normalize_species(raw)
    # Проверки выше гарантируют значения; assert нужен для mypy.
    assert code is not None
    assert brand is not None
    assert product_name is not None
    assert species is not None

    guaranteed_analysis = normalize_guaranteed_analysis(raw)
    kcal_per_100g = _kcal_per_100g(raw)
    aafco_statement = _extract_aafco(raw)

    product = CatalogProduct(
        source=OPEN_PET_FOOD_FACTS,
        source_id=code,
        brand=brand,
        product_name=product_name,
        species=species,
        life_stage=normalize_life_stage(raw),
        form=normalize_form(raw),
        guaranteed_analysis=guaranteed_analysis,
        kcal_me_per_kg=(
            round(kcal_per_100g * 10.0, 2) if kcal_per_100g is not None else None
        ),
        ingredients=_extract_ingredients(raw),
        aafco_statement=aafco_statement,
        source_url=_url_for_code(code),
        license=OPFF_LICENSE,
        confidence=0.0,
        raw=dict(raw),
        is_complete=_is_complete(raw, aafco_statement),
    )
    return replace(product, confidence=quality_score(product))


def quality_score(product: CatalogProduct) -> float:
    """Оценить полноту данных продукта от 0 до 1.

    Веса: калорийность 0.25, белок 0.15, жир 0.15, состав 0.15, вид 0.15,
    явная возрастная стадия 0.15. ``life_stage == "all"`` считается
    неопределённой стадией и балла не даёт.
    """
    score = 0.0
    if product.kcal_me_per_kg is not None and product.kcal_me_per_kg > 0:
        score += 0.25
    if product.guaranteed_analysis.get("protein") is not None:
        score += 0.15
    if product.guaranteed_analysis.get("fat") is not None:
        score += 0.15
    if product.ingredients:
        score += 0.15
    if product.species in {"dog", "cat", "both"}:
        score += 0.15
    if product.life_stage in {"puppy", "kitten", "adult", "senior"}:
        score += 0.15
    return round(min(max(score, 0.0), 1.0), 2)


def to_food_values(product: CatalogProduct) -> dict[str, Any]:
    """Поля для ORM-модели ``Food`` (без ``user_id`` и ``last_verified_at``)."""
    return {
        "brand": product.brand,
        "product_name": product.product_name,
        "species": product.species,
        "life_stage": product.life_stage,
        "form": product.form,
        "is_complete": product.is_complete,
        "guaranteed_analysis": dict(product.guaranteed_analysis),
        "kcal_me_per_kg": product.kcal_me_per_kg,
        "ingredients": product.ingredients,
        "aafco_statement": product.aafco_statement,
        "source": product.source,
        "source_id": product.source_id,
        "source_url": product.source_url,
        "license": product.license,
        "confidence": product.confidence,
    }


def iter_raw_records(path: Path) -> Iterator[Mapping[str, Any]]:
    """Прочитать JSONL или JSON-массив записей OPFF.

    Для ``.json`` поддерживается как массив, так и объект с ключом
    ``products``. Не-объекты пропускаются.
    """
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
        if isinstance(payload, Mapping):
            mapping = cast(Mapping[str, Any], payload)
            products = mapping.get("products")
            if isinstance(products, list):
                for item in products:
                    if isinstance(item, Mapping):
                        yield cast(Mapping[str, Any], item)
                return
            yield mapping
            return
        if isinstance(payload, list):
            for item in payload:
                if isinstance(item, Mapping):
                    yield cast(Mapping[str, Any], item)
            return
        return

    raise ValueError(
        f"неподдерживаемый формат {path.suffix!r}: ожидается JSONL или JSON"
    )


def iter_products(path: Path, *, limit: int | None = None) -> Iterator[CatalogProduct]:
    """Итерировать валидные продукты; ``limit`` ограничивает сырые записи."""
    for index, raw in enumerate(iter_raw_records(path)):
        if limit is not None and index >= limit:
            break
        product = parse_opff_product(raw)
        if product is not None:
            yield product
