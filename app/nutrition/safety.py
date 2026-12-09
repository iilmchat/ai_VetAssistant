"""Детерминированный safety-движок питания (T-195).

Модуль не вызывает сеть, LLM или БД: правила читаются из YAML, текст
нормализуется и сопоставляется с основами слов и синонимами. В ответах
пользователю нет чисел, порогов «сколько можно» и инструкций по препаратам —
только оценка риска и действие: наблюдайте, свяжитесь с врачом или немедленно
обратитесь в клинику.

Публичный API:

- :class:`SafetyFinding` / :class:`SafetyReport`;
- :func:`check_text` — проверка свободного текста;
- :func:`check_ingredients` — проверка списка ингредиентов;
- :func:`check_conditions` — проверка состояний здоровья;
- :func:`evaluate_safety` — объединённая проверка с дедупликацией.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, cast

import yaml

Species = Literal["dog", "cat"]
Severity = Literal["info", "warning", "critical"]

_SPECIES: frozenset[str] = frozenset({"dog", "cat"})
_SEVERITIES: frozenset[str] = frozenset({"info", "warning", "critical"})

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CONFIG_DIR = _REPO_ROOT / "configs" / "nutrition"
TOXIC_FOODS_PATH = _CONFIG_DIR / "toxic_foods.yaml"
CONDITIONS_PATH = _CONFIG_DIR / "conditions.yaml"

#: Минимум записей, который считается полноценной базой (DoD T-195).
MIN_TOXIC_RULES = 40
MIN_CONDITIONS = 14

#: Слова-связки, которые не должны ложно срабатывать как «чай».
_MEASUREMENT_PHRASES: tuple[str, ...] = (
    "чайная ложка",
    "чайной ложки",
    "чайную ложку",
    "чайные ложки",
    "чайных ложек",
    "столовая ложка",
    "столовой ложки",
    "столовую ложку",
    "столовые ложки",
    "столовых ложек",
    "мерная ложка",
    "мерной ложки",
    "мерную ложку",
)

#: Окончания для коротких русских основ (<= 4 символов), чтобы не ловить
#: «рис» в «рисунок», «соль» в «фасоль», «вино» в «виноград».
_SHORT_ENDINGS: frozenset[str] = frozenset(
    {
        "",
        "а",
        "я",
        "у",
        "ю",
        "е",
        "ы",
        "и",
        "о",
        "ь",
        "м",
        "ом",
        "ем",
        "ой",
        "ей",
        "ам",
        "ям",
        "ах",
        "ях",
        "ов",
        "ев",
        "ью",
        "ая",
        "ое",
        "ые",
        "ий",
        "ие",
        "ия",
        "ию",
        "ием",
        "ии",
        "ого",
        "его",
        "ому",
        "ему",
        "ым",
        "им",
        "ыми",
        "ими",
        "ых",
        "их",
        "ую",
        "ый",
    }
)

#: Ложные срабатывания для конкретных основ: «печень» vs «печенье».
_EXCLUDED_PREFIXES: dict[str, tuple[str, ...]] = {
    "печень": ("печенье", "печенья", "печеньк", "печенюш", "печеньиц"),
}


@dataclass(frozen=True)
class SafetyFinding:
    """Одно сработавшее правило безопасности."""

    code: str
    severity: Severity
    rule_id: str
    title_ru: str
    message_ru: str
    action_ru: str
    sources: tuple[str, ...] = ()


@dataclass(frozen=True)
class SafetyReport:
    """Результат проверки: находки и агрегированные флаги."""

    findings: tuple[SafetyFinding, ...] = ()
    vet_review_required: bool = False
    emergency: bool = False

    @property
    def codes(self) -> tuple[str, ...]:
        """Уникальные коды находок в порядке появления."""
        return tuple(dict.fromkeys(finding.code for finding in self.findings))

    @property
    def has_critical(self) -> bool:
        """Есть ли хотя бы одна находка уровня ``critical``."""
        return any(finding.severity == "critical" for finding in self.findings)


@dataclass(frozen=True)
class _ToxicRule:
    id: str
    title_ru: str
    severity: Severity
    species: tuple[Species, ...]
    keywords_ru: tuple[str, ...]
    keywords_en: tuple[str, ...]
    message_ru: str
    action_ru: str
    sources: tuple[str, ...]
    emergency: bool
    severity_by_species: tuple[tuple[Species, Severity], ...]
    emergency_species: tuple[Species, ...] | None


@dataclass(frozen=True)
class _ConditionRule:
    id: str
    title_ru: str
    severity: Severity
    vet_review_required: bool
    message_ru: str
    focus_ru: str
    questions_for_vet: tuple[str, ...]
    sources: tuple[str, ...]


def _read_yaml(path: Path) -> Any:
    """Прочитать YAML и превратить ошибки ввода-вывода в ``ValueError``."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:  # pragma: no cover - зависит от файловой системы
        raise ValueError(f"Не удалось прочитать YAML {path}: {exc}") from exc
    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise ValueError(f"Некорректный YAML {path}: {exc}") from exc


def _require_str(entry: dict[str, Any], field: str, *, where: str) -> str:
    value = entry.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: поле {field!r} должно быть непустой строкой")
    return value.strip()


def _optional_bool(entry: dict[str, Any], field: str, *, where: str) -> bool:
    value = entry.get(field, False)
    if not isinstance(value, bool):
        raise ValueError(f"{where}: поле {field!r} должно быть true или false")
    return value


def _string_list(entry: dict[str, Any], field: str, *, where: str) -> tuple[str, ...]:
    value = entry.get(field, [])
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError(f"{where}: поле {field!r} должно быть списком строк")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{where}: поле {field!r} должно содержать непустые строки")
        items.append(item.strip())
    return tuple(items)


def _required_string_list(
    entry: dict[str, Any], field: str, *, where: str
) -> tuple[str, ...]:
    items = _string_list(entry, field, where=where)
    if not items:
        raise ValueError(f"{where}: поле {field!r} не может быть пустым")
    return items


def _parse_severity(value: Any, *, where: str) -> Severity:
    if not isinstance(value, str) or value not in _SEVERITIES:
        raise ValueError(
            f"{where}: severity должна быть одной из {sorted(_SEVERITIES)}, получено {value!r}"
        )
    return cast(Severity, value)


def _parse_species_list(value: Any, *, where: str) -> tuple[Species, ...]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"{where}: поле 'species' должно быть непустым списком")
    parsed: list[Species] = []
    for item in value:
        if not isinstance(item, str) or item not in (*_SPECIES, "both"):
            raise ValueError(f"{where}: неизвестный вид {item!r} (допустимо dog, cat, both)")
        if item == "both":
            for species in ("dog", "cat"):
                if species not in parsed:
                    parsed.append(species)
        else:
            typed = cast(Species, item)
            if typed not in parsed:
                parsed.append(typed)
    return tuple(parsed)


def _parse_emergency_species(value: Any, *, where: str) -> tuple[Species, ...] | None:
    if value is None:
        return None
    return _parse_species_list(value, where=where)


def _parse_severity_map(
    value: Any, *, where: str
) -> tuple[tuple[Species, Severity], ...]:
    if value is None:
        return ()
    if not isinstance(value, dict):
        raise ValueError(f"{where}: поле 'severity_by_species' должно быть объектом")
    parsed: list[tuple[Species, Severity]] = []
    for key, raw_severity in value.items():
        if not isinstance(key, str) or key not in _SPECIES:
            raise ValueError(f"{where}: неизвестный вид {key!r} в severity_by_species")
        parsed.append(
            (cast(Species, key), _parse_severity(raw_severity, where=where))
        )
    return tuple(parsed)


@lru_cache(maxsize=1)
def _load_toxic_rules() -> tuple[_ToxicRule, ...]:
    """Загрузить и провалидировать ``configs/nutrition/toxic_foods.yaml``."""
    data = _read_yaml(TOXIC_FOODS_PATH)
    if not isinstance(data, list):
        raise ValueError(f"{TOXIC_FOODS_PATH}: ожидается список правил")

    rules: list[_ToxicRule] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(data):
        where = f"{TOXIC_FOODS_PATH.name}[{index}]"
        if not isinstance(raw, dict):
            raise ValueError(f"{where}: запись должна быть объектом")
        entry = cast(dict[str, Any], raw)

        rule_id = _require_str(entry, "id", where=where)
        if rule_id in seen_ids:
            raise ValueError(f"{where}: повторяющийся id {rule_id!r}")
        seen_ids.add(rule_id)

        severity = _parse_severity(entry.get("severity"), where=where)
        species = _parse_species_list(entry.get("species"), where=where)
        keywords_ru = _string_list(entry, "keywords_ru", where=where)
        keywords_en = _string_list(entry, "keywords_en", where=where)
        if not keywords_ru and not keywords_en:
            raise ValueError(f"{where}: нужен хотя бы один ключевой словоформ")

        rules.append(
            _ToxicRule(
                id=rule_id,
                title_ru=_require_str(entry, "title_ru", where=where),
                severity=severity,
                species=species,
                keywords_ru=keywords_ru,
                keywords_en=keywords_en,
                message_ru=_require_str(entry, "message_ru", where=where),
                action_ru=_require_str(entry, "action_ru", where=where),
                sources=_required_string_list(entry, "sources", where=where),
                emergency=_optional_bool(entry, "emergency", where=where),
                severity_by_species=_parse_severity_map(
                    entry.get("severity_by_species"), where=where
                ),
                emergency_species=_parse_emergency_species(
                    entry.get("emergency_species"), where=where
                ),
            )
        )

    if len(rules) < MIN_TOXIC_RULES:
        raise ValueError(
            f"{TOXIC_FOODS_PATH}: нужно минимум {MIN_TOXIC_RULES} правил, найдено {len(rules)}"
        )
    return tuple(rules)


@lru_cache(maxsize=1)
def _load_conditions() -> tuple[_ConditionRule, ...]:
    """Загрузить и провалидировать ``configs/nutrition/conditions.yaml``."""
    data = _read_yaml(CONDITIONS_PATH)
    if not isinstance(data, list):
        raise ValueError(f"{CONDITIONS_PATH}: ожидается список состояний")

    rules: list[_ConditionRule] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(data):
        where = f"{CONDITIONS_PATH.name}[{index}]"
        if not isinstance(raw, dict):
            raise ValueError(f"{where}: запись должна быть объектом")
        entry = cast(dict[str, Any], raw)

        condition_id = _require_str(entry, "id", where=where)
        if condition_id in seen_ids:
            raise ValueError(f"{where}: повторяющийся id {condition_id!r}")
        seen_ids.add(condition_id)

        questions = _required_string_list(entry, "questions_for_vet", where=where)
        if not 2 <= len(questions) <= 4:
            raise ValueError(
                f"{where}: questions_for_vet должен содержать от 2 до 4 вопросов"
            )

        rules.append(
            _ConditionRule(
                id=condition_id,
                title_ru=_require_str(entry, "title_ru", where=where),
                severity=_parse_severity(entry.get("severity"), where=where),
                vet_review_required=_optional_bool(
                    entry, "vet_review_required", where=where
                ),
                message_ru=_require_str(entry, "message_ru", where=where),
                focus_ru=_require_str(entry, "focus_ru", where=where),
                questions_for_vet=questions,
                sources=_string_list(entry, "sources", where=where),
            )
        )

    if len(rules) < MIN_CONDITIONS:
        raise ValueError(
            f"{CONDITIONS_PATH}: нужно минимум {MIN_CONDITIONS} состояний, "
            f"найдено {len(rules)}"
        )
    return tuple(rules)


def _normalise_text(text: str) -> str:
    """Привести текст к нижнему регистру и убрать пунктуацию/дефисы."""
    value = text.casefold().replace("ё", "е")
    for phrase in _MEASUREMENT_PHRASES:
        value = value.replace(phrase, " ")
    value = re.sub(r"[-–—_/\\]+", " ", value)
    value = re.sub(r"[^0-9a-zа-я]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _is_excluded(token: str, keyword: str) -> bool:
    return any(
        token.startswith(prefix)
        for prefix in _EXCLUDED_PREFIXES.get(keyword, ())
    )


def _token_matches(token: str, keyword: str) -> bool:
    """Совпадает ли токен с русской основой или английским словом."""
    if not token or not keyword:
        return False

    if keyword.isascii():
        return token in (keyword, f"{keyword}s", f"{keyword}es")

    if _is_excluded(token, keyword):
        return False

    if len(keyword) < 5:
        if token == keyword:
            return True
        if not token.startswith(keyword):
            return False
        return token[len(keyword) :] in _SHORT_ENDINGS

    return token.startswith(keyword)


def _keyword_matches(tokens: Sequence[str], keyword: str) -> bool:
    """Сопоставить одно-/многословный ключ с последовательностью токенов."""
    parts = _normalise_text(keyword).split()
    if not parts:
        return False
    if len(parts) == 1:
        return any(_token_matches(token, parts[0]) for token in tokens)
    width = len(parts)
    for start in range(len(tokens) - width + 1):
        window = tokens[start : start + width]
        if all(_token_matches(token, part) for token, part in zip(window, parts, strict=True)):
            return True
    return False


def _rule_matches(rule: _ToxicRule, tokens: Sequence[str]) -> bool:
    return any(
        _keyword_matches(tokens, keyword)
        for keyword in (*rule.keywords_ru, *rule.keywords_en)
    )


def _resolve_severity(rule: _ToxicRule, species: Species) -> Severity:
    for mapped_species, severity in rule.severity_by_species:
        if mapped_species == species:
            return severity
    return rule.severity


def _rule_emergency(rule: _ToxicRule, species: Species) -> bool:
    if rule.emergency_species is not None:
        return species in rule.emergency_species
    return rule.emergency


def _finding_from_rule(rule: _ToxicRule, species: Species) -> SafetyFinding:
    return SafetyFinding(
        code="toxic_food",
        severity=_resolve_severity(rule, species),
        rule_id=rule.id,
        title_ru=rule.title_ru,
        message_ru=rule.message_ru,
        action_ru=rule.action_ru,
        sources=rule.sources,
    )


def _validate_species(species: str) -> Species:
    if species not in _SPECIES:
        raise ValueError(f"Неизвестный вид {species!r}: допустимо 'dog' или 'cat'")
    return cast(Species, species)


def check_text(text: str, *, species: Species) -> SafetyReport:
    """Проверить свободный текст на опасные продукты."""
    typed_species = _validate_species(species)
    tokens = _normalise_text(text).split()
    if not tokens:
        return SafetyReport()

    matched = [
        rule
        for rule in _load_toxic_rules()
        if typed_species in rule.species and _rule_matches(rule, tokens)
    ]
    findings = tuple(_finding_from_rule(rule, typed_species) for rule in matched)
    emergency = any(
        _rule_emergency(rule, typed_species)
        or _resolve_severity(rule, typed_species) == "critical"
        for rule in matched
    )
    return SafetyReport(
        findings=findings,
        vet_review_required=any(
            finding.severity in ("warning", "critical") for finding in findings
        ),
        emergency=emergency,
    )


def check_ingredients(
    ingredients: Sequence[str], *, species: Species
) -> SafetyReport:
    """Проверить каждый ингредиент по отдельности и объединить находки."""
    typed_species = _validate_species(species)
    findings: dict[str, SafetyFinding] = {}
    emergency = False
    vet_review_required = False
    for ingredient in ingredients:
        report = check_text(ingredient, species=typed_species)
        emergency = emergency or report.emergency
        vet_review_required = vet_review_required or report.vet_review_required
        for finding in report.findings:
            findings.setdefault(finding.rule_id, finding)
    return SafetyReport(
        findings=tuple(findings.values()),
        vet_review_required=vet_review_required,
        emergency=emergency,
    )


def _condition_finding(rule: _ConditionRule) -> SafetyFinding:
    questions = "; ".join(rule.questions_for_vet)
    return SafetyFinding(
        code="high_risk_condition",
        severity=rule.severity,
        rule_id=rule.id,
        title_ru=rule.title_ru,
        message_ru=f"{rule.message_ru} Фокус питания: {rule.focus_ru}.",
        action_ru=f"Согласуйте питание с ветеринарным врачом. Вопросы врачу: {questions}",
        sources=rule.sources,
    )


def check_conditions(
    conditions: Sequence[str], *, species: Species
) -> SafetyReport:
    """Отметить состояния, при которых нужен ветконтроль питания."""
    _validate_species(species)
    rules = {rule.id: rule for rule in _load_conditions()}
    seen: set[str] = set()
    findings: list[SafetyFinding] = []
    for raw in conditions:
        code = raw.strip().casefold()
        if not code or code in seen:
            continue
        seen.add(code)
        rule = rules.get(code)
        if rule is None:
            continue
        findings.append(_condition_finding(rule))
    return SafetyReport(
        findings=tuple(findings),
        vet_review_required=any(
            rule.vet_review_required for rule in rules.values() if rule.id in seen
        ),
        emergency=False,
    )


def evaluate_safety(
    *,
    text: str = "",
    ingredients: Sequence[str] = (),
    conditions: Sequence[str] = (),
    species: Species,
) -> SafetyReport:
    """Объединить проверки текста, ингредиентов и состояний без дублей."""
    reports: list[SafetyReport] = []
    if text:
        reports.append(check_text(text, species=species))
    if ingredients:
        reports.append(check_ingredients(ingredients, species=species))
    if conditions:
        reports.append(check_conditions(conditions, species=species))

    seen: set[str] = set()
    findings: list[SafetyFinding] = []
    for report in reports:
        for finding in report.findings:
            if finding.rule_id in seen:
                continue
            seen.add(finding.rule_id)
            findings.append(finding)

    return SafetyReport(
        findings=tuple(findings),
        vet_review_required=any(report.vet_review_required for report in reports),
        emergency=any(report.emergency for report in reports),
    )
