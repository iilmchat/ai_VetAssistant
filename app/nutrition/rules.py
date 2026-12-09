"""Версионируемые клинические правила питания (T-214).

Модуль — единый источник версии правил и числовых порогов, по которым
работает детерминированное ядро. Списки опасных продуктов и состояний
по-прежнему лежат в ``toxic_foods.yaml`` и ``conditions.yaml``: здесь
фиксируются только версии этих файлов, чтобы sign-off проверял согласованный
набор данных.

Публичный API:

- :class:`ClinicalRules` — неизменяемый снимок версии;
- :func:`load_rules` — чтение и разбор ``configs/nutrition/rules.yaml``;
- :func:`current_rules_version` — версия для новых планов;
- :func:`validate_rules` — список ошибок (пустой список = правила валидны);
- :func:`rules_diff` — человекочитаемые различия двух версий;
- :func:`needs_review` — нужен ли плану пересмотр после смены версии.

Модуль не обращается к сети и БД и не содержит клинических текстов.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, cast

import yaml

RulesStatus = Literal["draft", "reviewed", "signed_off"]

_STATUSES: frozenset[str] = frozenset({"draft", "reviewed", "signed_off"})
_SEVERITIES: frozenset[str] = frozenset({"info", "warning", "critical"})

#: Версия вида ``2026.12.1``, ``2026-12-09`` или ``v1.17.0``.
_VERSION_RE = re.compile(r"^v?\d{1,4}(?:[.\-]\d{1,4}){1,3}$")

_REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = _REPO_ROOT / "configs" / "nutrition"

#: Пути по умолчанию. Тесты подменяют их, чтобы проверить отсутствие файла.
DEFAULT_RULES_PATH = CONFIG_DIR / "rules.yaml"
TOXIC_FOODS_PATH = CONFIG_DIR / "toxic_foods.yaml"
CONDITIONS_PATH = CONFIG_DIR / "conditions.yaml"


@dataclass(frozen=True)
class ClinicalRules:
    """Снимок версии клинических правил.

    ``thresholds`` — содержимое секции ``rules`` из YAML без потери
    вложенности. ``changelog`` и ``sources`` хранятся как кортежи словарей:
    это исторические записи, которые не должны меняться после загрузки.
    """

    version: str
    released_at: date
    author: str
    status: RulesStatus
    reviewed_by: str | None
    signed_off_at: date | None
    changelog: tuple[dict[str, Any], ...]
    sources: tuple[dict[str, Any], ...]
    thresholds: dict[str, Any]
    toxic_foods_version: str
    conditions_version: str


def _read_yaml(path: Path) -> Any:
    """Прочитать YAML и превратить ошибки ввода-вывода в ``ValueError``."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"Не удалось прочитать YAML {path}: {exc}") from exc
    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise ValueError(f"Некорректный YAML {path}: {exc}") from exc


def _require_mapping(value: Any, *, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{where}: ожидается объект (mapping)")
    return cast(dict[str, Any], value)


def _require_text(entry: dict[str, Any], field: str, *, where: str) -> str:
    value = entry.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: поле {field!r} должно быть непустой строкой")
    return value.strip()


def _optional_text(entry: dict[str, Any], field: str, *, where: str) -> str | None:
    value = entry.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{where}: поле {field!r} должно быть строкой или null")
    cleaned = value.strip()
    return cleaned or None


def _parse_date_value(value: Any, *, field: str, where: str) -> date:
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: поле {field!r} должно быть датой ISO 8601")
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(
            f"{where}: поле {field!r} должно быть датой ISO 8601, получено {value!r}"
        ) from exc


def _optional_date(entry: dict[str, Any], field: str, *, where: str) -> date | None:
    value = entry.get(field)
    if value is None:
        return None
    return _parse_date_value(value, field=field, where=where)


def _parse_status(value: Any, *, where: str) -> RulesStatus:
    if not isinstance(value, str) or value not in _STATUSES:
        raise ValueError(
            f"{where}: status должен быть одним из {sorted(_STATUSES)}, получено {value!r}"
        )
    return cast(RulesStatus, value)


def _parse_entries(entry: dict[str, Any], field: str, *, where: str) -> tuple[dict[str, Any], ...]:
    value = entry.get(field)
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError(f"{where}: поле {field!r} должно быть списком объектов")
    parsed: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise ValueError(f"{where}: {field}[{index}] должен быть объектом")
        parsed.append(cast(dict[str, Any], item))
    return tuple(parsed)


@lru_cache(maxsize=4)
def load_rules(path: Path | None = None) -> ClinicalRules:
    """Загрузить клинические правила из YAML (кешируется по пути).

    Raises:
        ValueError: файл отсутствует, YAML синтаксически неверен или
            обязательные поля не заполнены.
    """
    source_path = path if path is not None else DEFAULT_RULES_PATH
    where = source_path.name
    root = _require_mapping(_read_yaml(source_path), where=where)

    thresholds_raw = root.get("rules")
    if not isinstance(thresholds_raw, dict):
        raise ValueError(f"{where}: секция 'rules' должна быть объектом")

    return ClinicalRules(
        version=_require_text(root, "version", where=where),
        released_at=_parse_date_value(
            root.get("released_at"), field="released_at", where=where
        ),
        author=_require_text(root, "author", where=where),
        status=_parse_status(root.get("status"), where=where),
        reviewed_by=_optional_text(root, "reviewed_by", where=where),
        signed_off_at=_optional_date(root, "signed_off_at", where=where),
        changelog=_parse_entries(root, "changelog", where=where),
        sources=_parse_entries(root, "sources", where=where),
        thresholds=cast(dict[str, Any], thresholds_raw),
        toxic_foods_version=str(root.get("toxic_foods_version") or "").strip(),
        conditions_version=str(root.get("conditions_version") or "").strip(),
    )


def current_rules_version() -> str:
    """Версия правил, с которой создаются новые планы и рецепты."""
    return load_rules().version


def _as_number(value: Any) -> float | None:
    """Число из YAML без bool-ловушек."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    return None


def _check_number(
    entry: dict[str, Any],
    field: str,
    *,
    where: str,
    errors: list[str],
    minimum: float | None = None,
    maximum: float | None = None,
    integer: bool = False,
) -> float | None:
    value = _as_number(entry.get(field))
    if value is None:
        errors.append(f"{where}.{field}: ожидается число, получено {entry.get(field)!r}")
        return None
    if integer and not value.is_integer():
        errors.append(f"{where}.{field}: ожидается целое число, получено {value!r}")
        return None
    if minimum is not None and value < minimum:
        errors.append(f"{where}.{field}: должно быть >= {minimum}, получено {value}")
    if maximum is not None and value > maximum:
        errors.append(f"{where}.{field}: должно быть <= {maximum}, получено {value}")
    return value


def _threshold_entry(
    rules: ClinicalRules,
    key: str,
    *,
    errors: list[str],
) -> dict[str, Any] | None:
    value = rules.thresholds.get(key)
    if not isinstance(value, dict):
        errors.append(f"thresholds.{key}: ожидается объект с порогами")
        return None
    return cast(dict[str, Any], value)


def _validate_thresholds(rules: ClinicalRules, errors: list[str]) -> None:
    """Проверить числовые пороги и их диапазоны."""
    bcs = _threshold_entry(rules, "bcs", errors=errors)
    if bcs is not None:
        obesity = _check_number(
            bcs, "obesity_min", where="thresholds.bcs", errors=errors,
            minimum=1, maximum=9, integer=True,
        )
        overweight = _check_number(
            bcs, "overweight_min", where="thresholds.bcs", errors=errors,
            minimum=1, maximum=9, integer=True,
        )
        if obesity is not None and overweight is not None and overweight >= obesity:
            errors.append("thresholds.bcs: overweight_min должен быть меньше obesity_min")

    weight_loss = _threshold_entry(rules, "weight_loss", errors=errors)
    if weight_loss is not None:
        for species in ("dog", "cat"):
            minimum = _check_number(
                weight_loss,
                f"{species}_weekly_min_percent",
                where="thresholds.weight_loss",
                errors=errors,
                minimum=0.01,
                maximum=5.0,
            )
            maximum = _check_number(
                weight_loss,
                f"{species}_weekly_max_percent",
                where="thresholds.weight_loss",
                errors=errors,
                minimum=0.01,
                maximum=5.0,
            )
            if minimum is not None and maximum is not None and minimum >= maximum:
                errors.append(
                    "thresholds.weight_loss: "
                    f"{species}_weekly_min_percent должен быть меньше max"
                )

    growth = _threshold_entry(rules, "growth", errors=errors)
    if growth is not None:
        _check_number(
            growth, "puppy_months", where="thresholds.growth", errors=errors,
            minimum=1, maximum=36, integer=True,
        )
        _check_number(
            growth, "kitten_months", where="thresholds.growth", errors=errors,
            minimum=1, maximum=36, integer=True,
        )

    cats = _threshold_entry(rules, "cats", errors=errors)
    if cats is not None:
        _check_number(
            cats, "taurine_dm_min_percent", where="thresholds.cats", errors=errors,
            minimum=0.0001, maximum=10.0,
        )
        _check_number(
            cats, "arachidonic_dm_min_percent", where="thresholds.cats", errors=errors,
            minimum=0.0001, maximum=10.0,
        )

    ca_p = _threshold_entry(rules, "ca_p", errors=errors)
    if ca_p is not None:
        minimum = _check_number(
            ca_p, "min", where="thresholds.ca_p", errors=errors,
            minimum=0.01, maximum=10.0,
        )
        maximum = _check_number(
            ca_p, "max", where="thresholds.ca_p", errors=errors,
            minimum=0.01, maximum=10.0,
        )
        if minimum is not None and maximum is not None and minimum >= maximum:
            errors.append("thresholds.ca_p: min должен быть меньше max")

    severities = rules.thresholds.get("emergency_severities")
    if not isinstance(severities, list) or not severities:
        errors.append("thresholds.emergency_severities: нужен непустой список")
    else:
        unknown = sorted(
            str(item) for item in severities if not isinstance(item, str) or item not in _SEVERITIES
        )
        if unknown:
            errors.append(
                "thresholds.emergency_severities: неизвестные уровни " + ", ".join(unknown)
            )


def _validate_changelog(rules: ClinicalRules, errors: list[str]) -> None:
    if not rules.changelog:
        errors.append("changelog: нужна хотя бы одна запись об изменении")
        return

    seen: set[str] = set()
    for index, entry in enumerate(rules.changelog):
        where = f"changelog[{index}]"
        version = entry.get("version")
        if not isinstance(version, str) or not version.strip():
            errors.append(f"{where}.version: нужна непустая версия")
            continue
        version = version.strip()
        if not _VERSION_RE.fullmatch(version):
            errors.append(f"{where}.version: неверный формат версии {version!r}")
        if version in seen:
            errors.append(f"{where}.version: повторяющаяся версия {version!r}")
        seen.add(version)

        raw_date = entry.get("date")
        if isinstance(raw_date, date):
            parsed_date = raw_date
        elif isinstance(raw_date, str) and raw_date.strip():
            try:
                parsed_date = date.fromisoformat(raw_date.strip())
            except ValueError:
                errors.append(f"{where}.date: неверная дата {raw_date!r}")
                continue
        else:
            errors.append(f"{where}.date: нужна дата ISO 8601")
            continue
        if parsed_date > date.today():
            errors.append(f"{where}.date: дата в будущем ({parsed_date.isoformat()})")

        changes = entry.get("changes")
        if not isinstance(changes, list) or not changes:
            errors.append(f"{where}.changes: нужен непустой список изменений")
            continue
        if any(not isinstance(item, str) or not item.strip() for item in changes):
            errors.append(f"{where}.changes: изменения должны быть непустыми строками")

    if rules.version.strip() not in seen:
        errors.append(
            f"changelog: текущая версия {rules.version!r} отсутствует в истории изменений"
        )


def _validate_sources(rules: ClinicalRules, errors: list[str]) -> None:
    if not rules.sources:
        errors.append("sources: нужен хотя бы один источник")
        return

    seen: set[str] = set()
    max_year = date.today().year + 1
    for index, entry in enumerate(rules.sources):
        where = f"sources[{index}]"
        source_id = entry.get("id")
        if not isinstance(source_id, str) or not source_id.strip():
            errors.append(f"{where}.id: нужен непустой идентификатор")
        elif source_id.strip() in seen:
            errors.append(f"{where}.id: повторяющийся идентификатор {source_id!r}")
        else:
            seen.add(source_id.strip())

        title = entry.get("title")
        if not isinstance(title, str) or not title.strip():
            errors.append(f"{where}.title: нужно непустое название")

        url = entry.get("url")
        if not isinstance(url, str) or not url.strip().startswith(("http://", "https://")):
            errors.append(f"{where}.url: нужна ссылка http(s)")

        year = _as_number(entry.get("year"))
        if year is None or not year.is_integer():
            errors.append(f"{where}.year: нужен год числом")
        elif not 1900 <= year <= max_year:
            errors.append(f"{where}.year: год вне диапазона 1900..{max_year}")


def validate_rules(rules: ClinicalRules) -> list[str]:
    """Проверить снимок правил и вернуть список ошибок.

    Пустой список означает, что правила можно использовать в продакшене.
    Проверяются версия, даты, статус sign-off, changelog, источники,
    диапазоны порогов и наличие связанных файлов правил безопасности.
    """
    errors: list[str] = []

    version = rules.version.strip()
    if not version:
        errors.append("version: версия не может быть пустой")
    elif not _VERSION_RE.fullmatch(version):
        errors.append(f"version: неверный формат версии {version!r}")

    if not rules.author.strip():
        errors.append("author: автор не может быть пустым")

    if rules.released_at > date.today():
        errors.append(f"released_at: дата в будущем ({rules.released_at.isoformat()})")

    if rules.status not in _STATUSES:
        errors.append(f"status: неизвестный статус {rules.status!r}")

    reviewer = (rules.reviewed_by or "").strip()
    if rules.status in ("reviewed", "signed_off") and not reviewer:
        errors.append(f"reviewed_by: обязателен для статуса {rules.status!r}")
    if rules.status == "signed_off" and rules.signed_off_at is None:
        errors.append("signed_off_at: обязателен для статуса 'signed_off'")
    if rules.signed_off_at is not None and rules.status != "signed_off":
        errors.append("signed_off_at: заполнен, но статус не 'signed_off'")
    if rules.signed_off_at is not None and rules.signed_off_at > date.today():
        errors.append(
            f"signed_off_at: дата в будущем ({rules.signed_off_at.isoformat()})"
        )

    _validate_changelog(rules, errors)
    _validate_sources(rules, errors)
    _validate_thresholds(rules, errors)

    if not rules.toxic_foods_version.strip():
        errors.append("toxic_foods_version: версия не может быть пустой")
    if not rules.conditions_version.strip():
        errors.append("conditions_version: версия не может быть пустой")
    if not TOXIC_FOODS_PATH.is_file():
        errors.append(f"toxic_foods_file: файл не найден ({TOXIC_FOODS_PATH})")
    if not CONDITIONS_PATH.is_file():
        errors.append(f"conditions_file: файл не найден ({CONDITIONS_PATH})")

    return errors


def _flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    """Развернуть вложенные пороги в плоскую карту ``путь -> значение``."""
    if isinstance(value, dict):
        flat: dict[str, Any] = {}
        for key in sorted(value):
            child = f"{prefix}.{key}" if prefix else str(key)
            flat.update(_flatten(value[key], child))
        return flat
    return {prefix: value}


def rules_diff(old: ClinicalRules, new: ClinicalRules) -> list[str]:
    """Перечислить различия двух версий правил для CHANGELOG и ревью."""
    changes: list[str] = []

    if old.version != new.version:
        changes.append(f"version: {old.version} -> {new.version}")
    if old.status != new.status:
        changes.append(f"status: {old.status} -> {new.status}")
    if old.toxic_foods_version != new.toxic_foods_version:
        changes.append(
            f"toxic_foods_version: {old.toxic_foods_version} -> {new.toxic_foods_version}"
        )
    if old.conditions_version != new.conditions_version:
        changes.append(
            f"conditions_version: {old.conditions_version} -> {new.conditions_version}"
        )

    old_thresholds = _flatten(old.thresholds)
    new_thresholds = _flatten(new.thresholds)
    for key in sorted(set(old_thresholds) | set(new_thresholds)):
        before = old_thresholds.get(key)
        after = new_thresholds.get(key)
        if before != after:
            changes.append(f"thresholds.{key}: {before!r} -> {after!r}")

    return changes


def needs_review(plan_rules_version: str | None, current_version: str) -> bool:
    """Нужен ли плану пересмотр после смены клинических правил.

    ``None`` (план создан до версионирования) и пустая строка считаются
    устаревшими. План не отключается автоматически — только помечается.
    """
    if plan_rules_version is None:
        return True
    stored = plan_rules_version.strip()
    if not stored:
        return True
    return stored != current_version.strip()
