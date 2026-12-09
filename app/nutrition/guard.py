"""Numeric guard ответов ИИ в домене питания (T-206).

Модель не должна называть калории, граммы и проценты, которых нет в
результатах инструментов (Design v2 §8.2). Guard извлекает из текста числа
с единицами измерения и сверяет их с числами, вернувшимися из tool-слоя.

Правила MVP:

* числа **без единиц** не проверяются — слишком много ложных срабатываний
  (возраст, BCS, «2 раза», ссылки на источники);
* число считается поддержанным, если оно близко (± ``tolerance``) к любому
  числу из результата инструмента;
* дополнительно разрешены очевидные служебные значения: число приёмов 1–6,
  Ca:P 1.0–2.0, проценты 0–100 и дни 1–365;
* при нарушении текст **не переписывается** (MVP): добавляется безопасное
  предупреждение, а сами нарушения возвращаются вызывающему слою.

Текст ответа не логируется: guard работает только с числами и единицами.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

#: Единицы, которые проверяются guard-ом. Длинные варианты идут первыми,
#: иначе ``г`` перехватит ``г/день``, а ``ккал`` — ``ккал/кг``.
_UNITS = r"ккал/день|ккал/кг|г/день|kcal|ккал|кг|kg|мл|ml|г|g|%"

#: Число с запятой/точкой и пробельными разделителями тысяч.
_NUMBER = r"(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+)(?:[.,]\d+)?"

_NUMBER_WITH_UNIT = re.compile(
    rf"(?<![\w.,])(?P<number>{_NUMBER})\s*(?P<unit>{_UNITS})(?![\w])",
    re.IGNORECASE,
)

#: Предупреждение, которое добавляется к ответу при нарушениях.
GUARD_WARNING = (
    "\n\n⚠️ Проверьте числа: часть значений не совпадает с расчётом. "
    "Ориентируйтесь на карточку плана и уточните у ветеринара-нутрициолога."
)

#: Ключи tool-результата, которые не являются расчётными числами.
_SKIPPED_KEYS = frozenset({"id", "version", "status"})


@dataclass(frozen=True)
class GuardViolation:
    """Число в ответе, которому не нашлось подтверждения в tool-результате."""

    value: float
    unit: str
    reason: str


@dataclass(frozen=True)
class GuardResult:
    """Итог проверки: возможно изменённый текст и найденные нарушения."""

    text: str
    violations: tuple[GuardViolation, ...]
    applied: bool


def _is_skipped_key(key: object) -> bool:
    """Служебный ли ключ (``id``, ``version``, ``status``, ``*_id``)."""
    text = str(key).casefold()
    return text in _SKIPPED_KEYS or text.endswith("_id")


def _collect_numbers(value: Any, target: list[float]) -> None:
    """Рекурсивно собрать конечные числа из dict/list-структуры."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            if _is_skipped_key(key):
                continue
            _collect_numbers(item, target)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _collect_numbers(item, target)
        return
    if isinstance(value, bool):
        # bool — подкласс int, но это флаг, а не расчётное число.
        return
    if isinstance(value, (int, float)):
        number = float(value)
        if math.isfinite(number):
            target.append(number)


def collect_tool_numbers(
    tool_results: Sequence[Mapping[str, Any]],
) -> tuple[float, ...]:
    """Собрать все расчётные числа из результатов инструментов.

    Рекурсивно обходит словари и списки, пропуская служебные ключи
    (``id``, ``version``, ``status``, ``*_id``) и логические флаги.
    Порядок чисел сохраняется, дубликаты не удаляются: это дешёвая операция,
    а близость проверяется через ``math.isclose``.
    """
    numbers: list[float] = []
    for result in tool_results:
        _collect_numbers(result, numbers)
    return tuple(numbers)


def _parse_number(raw: str) -> float:
    """Разобрать число с запятой, точкой и пробелами тысяч."""
    cleaned = (
        raw.replace("\u00a0", "")
        .replace("\u202f", "")
        .replace(" ", "")
        .replace(",", ".")
    )
    return float(cleaned)


def _is_supported(
    value: float,
    unit: str,
    tool_numbers: Sequence[float],
    tolerance: float,
) -> bool:
    """Есть ли у числа подтверждение в tool-результатах или исключение."""
    if any(
        math.isclose(value, candidate, rel_tol=tolerance, abs_tol=tolerance)
        for candidate in tool_numbers
    ):
        return True
    # Число приёмов пищи: 1–6.
    if value.is_integer() and 1.0 <= value <= 6.0:
        return True
    # Соотношение Ca:P и близкие служебные коэффициенты.
    if 1.0 <= value <= 2.0:
        return True
    # Проценты всегда лежат в 0–100.
    if unit == "%" and 0.0 <= value <= 100.0:
        return True
    # Дни (например, «30 дней») — если единица всё же распознана.
    return bool(
        unit.startswith("дн")
        and value.is_integer()
        and 1.0 <= value <= 365.0
    )


def check_numbers(
    text: str,
    tool_numbers: Sequence[float],
    *,
    tolerance: float = 0.05,
) -> tuple[GuardViolation, ...]:
    """Проверить числа с единицами в тексте против чисел инструментов.

    ``tolerance`` — относительный и абсолютный допуск (0.05 = 5 %), чтобы
    округление моделью «850» вместо «849.7» не считалось ошибкой.
    """
    violations: list[GuardViolation] = []
    for match in _NUMBER_WITH_UNIT.finditer(text):
        value = _parse_number(match.group("number"))
        unit = match.group("unit").casefold()
        if _is_supported(value, unit, tool_numbers, tolerance):
            continue
        violations.append(
            GuardViolation(value=value, unit=unit, reason="unsupported_number")
        )
    return tuple(violations)


def apply_guard(
    text: str,
    tool_results: Sequence[Mapping[str, Any]],
) -> GuardResult:
    """Проверить ответ и при необходимости добавить безопасное предупреждение.

    Числа в тексте не переписываются (MVP): результат фиксирует нарушения,
    а пользователь получает явное указание сверить значения с карточкой плана.
    Предупреждение не дублируется при повторном вызове.
    """
    numbers = collect_tool_numbers(tool_results)
    violations = check_numbers(text, numbers) if text.strip() else ()
    if not violations or not tool_results:
        return GuardResult(text=text, violations=violations, applied=False)
    if GUARD_WARNING.strip() in text:
        return GuardResult(text=text, violations=violations, applied=False)

    updated = f"{text.rstrip()}{GUARD_WARNING}"
    return GuardResult(text=updated, violations=violations, applied=True)


__all__: tuple[str, ...] = (
    "GUARD_WARNING",
    "GuardResult",
    "GuardViolation",
    "apply_guard",
    "check_numbers",
    "collect_tool_numbers",
)
