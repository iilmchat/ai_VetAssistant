"""System prompt домена питания и его подключение к сообщениям (T-205).

Промпт короткий и запрещающий: модель объясняет результат инструментов и RAG,
но не считает числа и не назначает лечение. Это слой поверх общего
ветеринарного system prompt: инструкция добавляется к существующему
system-сообщению и не дублируется при повторном вызове.
"""

from __future__ import annotations

from collections.abc import Sequence

#: Доменная инструкция для чата о питании (Design v2 §8.3).
NUTRITION_SYSTEM_PROMPT = (
    "Ты — ветеринарный нутрициолог-ассистент. Опирайся только на результаты "
    "инструментов питания и RAG-контекст: не вычисляй калории, граммы и проценты "
    "самостоятельно и не придумывай числа. Не назначай лечебные диеты, препараты "
    "и дозировки. При заболеваниях, беременности, лактации, росте, а также при BCS "
    "8–9 требуй подтверждения ветеринарного врача. Отвечай кратко, ссылайся на "
    "источники и явно добавляй дисклеймер: это ориентир, а не медицинское "
    "назначение."
)


def with_nutrition_instruction(
    messages: Sequence[dict[str, str]],
) -> list[dict[str, str]]:
    """Добавить инструкцию питания в system message без дублей.

    - если system-сообщение есть, инструкция дописывается в конец;
    - если его нет, создаётся новое первым;
    - если инструкция уже присутствует, сообщения не меняются.

    Исходная последовательность не мутируется.
    """
    result = [dict(message) for message in messages]

    for index, message in enumerate(result):
        if message.get("role") != "system":
            continue
        content = message.get("content", "").strip()
        if NUTRITION_SYSTEM_PROMPT in content:
            return result
        result[index] = {
            **message,
            "content": f"{content}\n\n{NUTRITION_SYSTEM_PROMPT}".strip(),
        }
        return result

    return [{"role": "system", "content": NUTRITION_SYSTEM_PROMPT}, *result]


__all__: tuple[str, ...] = (
    "NUTRITION_SYSTEM_PROMPT",
    "with_nutrition_instruction",
)
