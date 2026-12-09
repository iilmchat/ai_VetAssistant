"""Интеграция инструментов питания и numeric guard в чат (T-206)."""

from __future__ import annotations

import json
from typing import Any, cast

import pytest

from app.main import (
    ChatCompletionChoice,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ResponseMessage,
    Usage,
    _complete,
    _effective_tools,
    _execute_tool_calls,
)
from app.nutrition.guard import GUARD_WARNING
from app.nutrition.guard import apply_guard as real_apply_guard
from app.nutrition.prompts import NUTRITION_SYSTEM_PROMPT
from app.nutrition.tools import (
    CALCULATE_ENERGY_TOOL,
    NUTRITION_TOOL_NAMES,
    NUTRITION_TOOLS,
)
from app.tools import ToolCall, ToolCallFunction, ToolDefinition


class _FakeSession:
    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None


class _FakeDatabase:
    def session(self) -> _FakeSession:
        return _FakeSession()


def _request(**overrides: Any) -> ChatCompletionRequest:
    payload: dict[str, Any] = {
        "messages": [{"role": "user", "content": "Привет"}],
    }
    payload.update(overrides)
    return ChatCompletionRequest.model_validate(payload)


def _tool_call(name: str, arguments: str) -> ToolCall:
    return ToolCall(
        id="call-1",
        function=ToolCallFunction(name=name, arguments=arguments),
    )


def _response(
    *,
    content: str | None = None,
    tool_calls: list[ToolCall] | None = None,
) -> ChatCompletionResponse:
    return ChatCompletionResponse(
        id="chatcmpl-test",
        created=0,
        model="test",
        choices=[
            ChatCompletionChoice(
                message=ResponseMessage(content=content, tool_calls=tool_calls),
            )
        ],
        usage=Usage(),
    )


def _names(tools: list[ToolDefinition]) -> list[str]:
    return [tool.function.name for tool in tools]


def test_effective_tools_adds_nutrition_for_patient_id() -> None:
    tools = _effective_tools(_request(patient_id=5), query="Как кормить?")

    names = _names(tools)
    assert set(NUTRITION_TOOL_NAMES) <= set(names)


def test_effective_tools_adds_nutrition_for_food_marker() -> None:
    tools = _effective_tools(_request(), query="Подбери рацион для собаки")

    assert set(NUTRITION_TOOL_NAMES) <= set(_names(tools))


def test_effective_tools_skips_nutrition_without_signal() -> None:
    tools = _effective_tools(_request(), query="Какая погода завтра?")

    assert not (set(NUTRITION_TOOL_NAMES) & set(_names(tools)))


def test_effective_tools_does_not_duplicate_nutrition_tools() -> None:
    client_tools = [ToolDefinition.model_validate(CALCULATE_ENERGY_TOOL)]
    tools = _effective_tools(
        _request(patient_id=5, tools=client_tools),
        query="Сколько калорий?",
    )

    names = _names(tools)
    assert names.count("calculate_energy_requirements") == 1
    assert len(names) == len(NUTRITION_TOOLS)


def test_with_nutrition_instruction_is_used_for_nutrition_tools() -> None:
    # Endpoint добавляет инструкцию, если среди effective tools есть питание.
    tools = _effective_tools(_request(patient_id=5), query="")
    assert any(tool.function.name in NUTRITION_TOOL_NAMES for tool in tools)

    from app.nutrition.prompts import with_nutrition_instruction

    messages = with_nutrition_instruction(
        [{"role": "system", "content": "Базовый промпт"}]
    )
    assert NUTRITION_SYSTEM_PROMPT in messages[0]["content"]
    assert "Базовый промпт" in messages[0]["content"]


async def test_execute_tool_calls_injects_patient_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[tuple[str, str | dict[str, Any] | None]] = []

    async def fake_execute(
        name: str,
        arguments: str | dict[str, Any] | None,
        *,
        session: object,
        user_id: int,
    ) -> dict[str, Any]:
        captured.append((name, arguments))
        return {"mer_kcal": 400.0}

    monkeypatch.setattr("app.main.execute_tool", fake_execute)

    messages, results = await _execute_tool_calls(
        [_tool_call("calculate_energy_requirements", '{"weight_kg": 10}')],
        database=cast(Any, _FakeDatabase()),
        user_id=1,
        patient_id=5,
    )

    assert results == [{"mer_kcal": 400.0}]
    assert json.loads(cast(str, captured[0][1])) == {
        "weight_kg": 10,
        "patient_id": 5,
    }
    assert json.loads(messages[0]["content"]) == {"mer_kcal": 400.0}


async def test_execute_tool_calls_keeps_model_patient_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[str | dict[str, Any] | None] = []

    async def fake_execute(
        name: str,
        arguments: str | dict[str, Any] | None,
        *,
        session: object,
        user_id: int,
    ) -> dict[str, Any]:
        captured.append(arguments)
        return {"ok": True}

    monkeypatch.setattr("app.main.execute_tool", fake_execute)

    await _execute_tool_calls(
        [_tool_call("create_feeding_plan", '{"patient_id": 9, "food_id": 1}')],
        database=cast(Any, _FakeDatabase()),
        user_id=1,
        patient_id=5,
    )

    assert json.loads(cast(str, captured[0]))["patient_id"] == 9


async def test_execute_tool_calls_does_not_inject_into_safety_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[str | dict[str, Any] | None] = []

    async def fake_execute(
        name: str,
        arguments: str | dict[str, Any] | None,
        *,
        session: object,
        user_id: int,
    ) -> dict[str, Any]:
        captured.append(arguments)
        return {"findings": []}

    monkeypatch.setattr("app.main.execute_tool", fake_execute)

    await _execute_tool_calls(
        [_tool_call("check_food_safety", '{"species": "dog", "text": "шоколад"}')],
        database=cast(Any, _FakeDatabase()),
        user_id=1,
        patient_id=5,
    )

    assert "patient_id" not in json.loads(cast(str, captured[0]))


async def test_complete_applies_guard_after_nutrition_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = [
        _response(
            tool_calls=[
                _tool_call("calculate_energy_requirements", '{"patient_id": 5}')
            ],
        ),
        _response(content="Собаке нужно 1200 ккал в сутки."),
    ]
    calls: list[tuple[str, list[dict[str, Any]]]] = []

    async def fake_generate(*args: object, **kwargs: object) -> ChatCompletionResponse:
        return responses.pop(0)

    async def fake_execute(*args: object, **kwargs: object) -> tuple[
        list[dict[str, Any]], list[dict[str, Any]]
    ]:
        return (
            [
                {
                    "role": "tool",
                    "tool_call_id": "call-1",
                    "name": "calculate_energy_requirements",
                    "content": "{}",
                }
            ],
            [{"mer_kcal": 400.0}],
        )

    def spy_guard(
        text: str,
        tool_results: Any,
    ) -> Any:
        calls.append((text, list(tool_results)))
        return real_apply_guard(text, tool_results)

    monkeypatch.setattr("app.main._generate_once", fake_generate)
    monkeypatch.setattr("app.main._execute_tool_calls", fake_execute)
    monkeypatch.setattr("app.main.apply_guard", spy_guard)

    response = await _complete(
        cast(Any, object()),
        [{"role": "user", "content": "Сколько ккал?"}],
        _request(patient_id=5),
        "test",
        database=cast(Any, _FakeDatabase()),
        user_id=1,
    )

    assert len(calls) == 1
    assert calls[0][1] == [{"mer_kcal": 400.0}]
    content = response.choices[0].message.content or ""
    assert "1200 ккал" in content
    assert content.endswith(GUARD_WARNING)


async def test_complete_does_not_guard_without_nutrition_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    async def fake_generate(*args: object, **kwargs: object) -> ChatCompletionResponse:
        return _response(content="Обычный ответ без чисел.")

    async def fake_execute(*args: object, **kwargs: object) -> tuple[
        list[dict[str, Any]], list[dict[str, Any]]
    ]:
        raise AssertionError("инструменты не должны вызываться")

    def spy_guard(text: str, tool_results: Any) -> Any:
        nonlocal called
        called = True
        return real_apply_guard(text, tool_results)

    monkeypatch.setattr("app.main._generate_once", fake_generate)
    monkeypatch.setattr("app.main._execute_tool_calls", fake_execute)
    monkeypatch.setattr("app.main.apply_guard", spy_guard)

    response = await _complete(
        cast(Any, object()),
        [{"role": "user", "content": "Привет"}],
        _request(),
        "test",
        database=cast(Any, _FakeDatabase()),
        user_id=1,
    )

    assert called is False
    assert response.choices[0].message.content == "Обычный ответ без чисел."
