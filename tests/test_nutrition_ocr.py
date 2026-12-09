"""Тесты OCR-провайдера этикеток (T-200).

Реальный Tesseract и пакет ``pytesseract`` не нужны: модуль подменяется
фейковым в ``sys.modules``, а изображения генерируются через Pillow в памяти.
Проверяем склейку текста и confidence, лимит длины, обработку ошибок,
graceful degradation (NullProvider), выбор провайдера по настройкам и
отсутствие текста этикетки в логах.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import types
from io import BytesIO
from typing import Any

import pytest
from PIL import Image
from pydantic import ValidationError

from app.nutrition import ocr
from app.nutrition.ocr import (
    NullProvider,
    OcrTimeoutError,
    OcrUnavailableError,
    TesseractProvider,
    extract_label_text,
    get_ocr_provider,
)
from app.nutrition.vision import OcrResult
from app.settings import AppSettings
from configs.settings import PROJECT_ROOT


class _FakeTesseractNotFoundError(OSError):
    """Аналог ``pytesseract.TesseractNotFoundError``."""


class _FakeTesseractError(RuntimeError):
    """Аналог ``pytesseract.TesseractError`` (в реальном пакете — RuntimeError)."""


def _jpeg_bytes() -> bytes:
    """Сгенерировать валидный JPEG в памяти."""
    image = Image.new("RGB", (32, 32), "white")
    buffer = BytesIO()
    image.save(buffer, format="JPEG")
    return buffer.getvalue()


def _install_fake_pytesseract(monkeypatch: pytest.MonkeyPatch, handler: Any) -> Any:
    """Подменить ``pytesseract`` модулем с минимальным контрактом."""
    module: Any = types.ModuleType("pytesseract")
    module.Output = types.SimpleNamespace(DICT="dict")
    module.TesseractNotFoundError = _FakeTesseractNotFoundError
    module.TesseractError = _FakeTesseractError
    module.image_to_data = handler
    monkeypatch.setitem(sys.modules, "pytesseract", module)
    return module


def _data(words: list[str], confidences: list[Any]) -> dict[str, list[Any]]:
    """Собрать словарь в формате ``Output.DICT``."""
    return {"text": words, "conf": confidences}


def _make_handler(result: Any, calls: dict[str, Any] | None = None) -> Any:
    """Вернуть ``image_to_data``-совместимый обработчик."""

    def handler(image: Any, **kwargs: Any) -> Any:
        if calls is not None:
            calls["image"] = image
            calls.update(kwargs)
        if isinstance(result, BaseException):
            raise result
        return result

    return handler


@pytest.fixture()
def image_bytes() -> bytes:
    """Валидный JPEG этикетки."""
    return _jpeg_bytes()


def _run(coroutine: Any) -> Any:
    """Выполнить корутину без pytest-asyncio (для синхронных проверок)."""
    import asyncio

    return asyncio.run(coroutine)


def test_success_joins_words_and_normalizes_confidence(
    monkeypatch: pytest.MonkeyPatch, image_bytes: bytes
) -> None:
    calls: dict[str, Any] = {}
    data = _data(
        ["  Гарантированный ", "анализ\tбелок", "", "25%"],
        ["95", "80", "70", "50"],
    )
    _install_fake_pytesseract(monkeypatch, _make_handler(data, calls))
    provider = TesseractProvider(lang="rus+eng", timeout_s=12.5)

    result = _run(provider.extract_text(image_bytes))

    assert isinstance(result, OcrResult)
    assert result.text == "Гарантированный анализ белок 25%"
    assert result.provider == "tesseract"
    assert 0.0 <= result.confidence <= 1.0
    assert result.confidence == pytest.approx((95 + 80 + 50) / 3 / 100)
    assert calls["lang"] == "rus+eng"
    assert calls["timeout"] == 12.5
    assert calls["image"].mode == "RGB"


def test_max_chars_truncates_text(monkeypatch: pytest.MonkeyPatch, image_bytes: bytes) -> None:
    data = _data(["alpha", "beta"], ["90", "90"])
    _install_fake_pytesseract(monkeypatch, _make_handler(data))
    provider = TesseractProvider(max_chars=5)

    result = _run(provider.extract_text(image_bytes))

    assert result.text == "alpha"
    assert len(result.text) <= 5


def test_empty_result_returns_empty_text_and_zero_confidence(
    monkeypatch: pytest.MonkeyPatch, image_bytes: bytes
) -> None:
    data = _data(["", " ", ""], ["-1", "-1", "-1"])
    _install_fake_pytesseract(monkeypatch, _make_handler(data))
    provider = TesseractProvider()

    result = _run(provider.extract_text(image_bytes))

    assert result.text == ""
    assert result.confidence == 0.0
    assert result.provider == "tesseract"


def test_tesseract_not_installed_maps_to_unavailable(
    monkeypatch: pytest.MonkeyPatch, image_bytes: bytes
) -> None:
    handler = _make_handler(_FakeTesseractNotFoundError("tesseract is not installed"))
    _install_fake_pytesseract(monkeypatch, handler)
    provider = TesseractProvider()

    with pytest.raises(OcrUnavailableError) as excinfo:
        _run(provider.extract_text(image_bytes))

    assert not isinstance(excinfo.value, OcrTimeoutError)
    assert excinfo.value.reason == "tesseract_not_installed"
    assert excinfo.value.code == "ocr_unavailable"


def test_runtime_error_maps_to_timeout(
    monkeypatch: pytest.MonkeyPatch, image_bytes: bytes
) -> None:
    _install_fake_pytesseract(
        monkeypatch,
        _make_handler(RuntimeError("Tesseract process timeout")),
    )
    provider = TesseractProvider()

    with pytest.raises(OcrTimeoutError) as excinfo:
        _run(provider.extract_text(image_bytes))

    assert excinfo.value.code == "ocr_timeout"
    assert excinfo.value.reason == "tesseract_timeout"
    assert isinstance(excinfo.value, OcrUnavailableError)


def test_tesseract_error_maps_to_unavailable(
    monkeypatch: pytest.MonkeyPatch, image_bytes: bytes
) -> None:
    """``TesseractError`` наследует RuntimeError и не должен стать timeout."""
    _install_fake_pytesseract(
        monkeypatch,
        _make_handler(_FakeTesseractError(1, "failed to recognize")),
    )
    provider = TesseractProvider()

    with pytest.raises(OcrUnavailableError) as excinfo:
        _run(provider.extract_text(image_bytes))

    assert not isinstance(excinfo.value, OcrTimeoutError)
    assert excinfo.value.reason == "tesseract_error"


def test_invalid_image_maps_to_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    # Фейковый pytesseract не должен даже понадобиться: изображение ломается раньше.
    _install_fake_pytesseract(monkeypatch, _make_handler(_data([], [])))
    provider = TesseractProvider()

    with pytest.raises(OcrUnavailableError) as excinfo:
        _run(provider.extract_text(b"this is not an image"))

    assert excinfo.value.reason == "invalid_image"
    assert not isinstance(excinfo.value, OcrTimeoutError)


def test_missing_pytesseract_module_maps_to_unavailable(
    monkeypatch: pytest.MonkeyPatch, image_bytes: bytes
) -> None:
    monkeypatch.setitem(sys.modules, "pytesseract", None)
    provider = TesseractProvider()

    with pytest.raises(OcrUnavailableError) as excinfo:
        _run(provider.extract_text(image_bytes))

    assert excinfo.value.reason == "tesseract_not_installed"


async def test_null_provider_raises_ocr_disabled() -> None:
    provider = NullProvider()

    with pytest.raises(OcrUnavailableError) as excinfo:
        await provider.extract_text(_jpeg_bytes())

    assert excinfo.value.reason == "ocr_disabled"
    assert excinfo.value.code == "ocr_unavailable"


def test_get_ocr_provider_returns_tesseract_from_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        ocr,
        "get_app_settings",
        lambda: types.SimpleNamespace(
            nutrition_ocr_provider="tesseract",
            nutrition_tesseract_lang="eng",
            nutrition_ocr_timeout_s=7.5,
            nutrition_ocr_max_chars=1234,
        ),
    )

    provider = get_ocr_provider()

    assert isinstance(provider, TesseractProvider)
    assert provider._lang == "eng"
    assert provider._timeout_s == 7.5
    assert provider._max_chars == 1234


def test_get_ocr_provider_returns_null_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        ocr,
        "get_app_settings",
        lambda: types.SimpleNamespace(nutrition_ocr_provider="none"),
    )

    provider = get_ocr_provider()

    assert isinstance(provider, NullProvider)


async def test_extract_label_text_uses_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = OcrResult(text="белок 25%", confidence=0.9, provider="stub")
    calls: list[bytes] = []

    class _StubProvider:
        async def extract_text(self, image: bytes) -> OcrResult:
            calls.append(image)
            return expected

    monkeypatch.setattr(ocr, "get_ocr_provider", lambda: _StubProvider())

    result = await extract_label_text(b"image-bytes")

    assert result == expected
    assert calls == [b"image-bytes"]


def test_recognized_text_is_not_logged(
    monkeypatch: pytest.MonkeyPatch,
    image_bytes: bytes,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "СекретнаяЭтикеткаБелок25"
    data = _data([secret], ["99"])
    _install_fake_pytesseract(monkeypatch, _make_handler(data))
    caplog.set_level(logging.DEBUG)

    result = _run(TesseractProvider().extract_text(image_bytes))

    assert result.text == secret
    assert secret not in caplog.text


def test_settings_defaults() -> None:
    settings = AppSettings()

    assert settings.nutrition_ocr_provider == "tesseract"
    assert settings.nutrition_tesseract_lang == "rus+eng"
    assert settings.nutrition_ocr_timeout_s == 20.0
    assert settings.nutrition_ocr_max_chars == 20000


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("nutrition_ocr_provider", "vlm"),
        ("nutrition_tesseract_lang", "ru"),
        ("nutrition_ocr_timeout_s", 0.5),
        ("nutrition_ocr_timeout_s", 121.0),
        ("nutrition_ocr_max_chars", 999),
        ("nutrition_ocr_max_chars", 100_001),
    ],
)
def test_settings_reject_invalid_values(field: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        AppSettings(**{field: value})


def test_module_imports_without_pytesseract() -> None:
    """Top-level импорт модуля не должен требовать ``pytesseract``."""
    script = (
        "import sys\n"
        "sys.modules['pytesseract'] = None\n"
        "import app.nutrition.ocr as module\n"
        "print(module.get_ocr_provider.__name__)\n"
    )

    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert "get_ocr_provider" in completed.stdout
