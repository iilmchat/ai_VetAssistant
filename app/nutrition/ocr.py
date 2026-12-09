"""OCR-провайдер этикеток корма (T-200).

Реализация по умолчанию — локальный Tesseract (``rus+eng``), CPU и
zero-budget. Модуль импортируется без установленного Tesseract и без
``pytesseract``: обе зависимости подтягиваются лениво внутри вызова. Это
позволяет тестам подменять ``pytesseract`` и не требует системного бинарника
на CI.

Контракт провайдера задан в :mod:`app.nutrition.vision`
(``VisionProvider``/``OcrResult``). Текст этикетки может содержать данные
пользователя, поэтому он никогда не логируется: наружу отдаются только
машинные коды ошибок.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from importlib import import_module
from io import BytesIO
from typing import TYPE_CHECKING, Any

from app.nutrition.vision import OcrResult, VisionProvider
from app.settings import get_app_settings

if TYPE_CHECKING:
    from PIL import Image

__all__ = [
    "NullProvider",
    "OcrTimeoutError",
    "OcrUnavailableError",
    "TesseractProvider",
    "extract_label_text",
    "get_ocr_provider",
]

#: Идентификаторы провайдеров в :class:`OcrResult`.
PROVIDER_TESSERACT = "tesseract"
PROVIDER_NONE = "none"


class OcrUnavailableError(RuntimeError):
    """OCR недоступен: нет бинарника, отключён конфигом или сломан ввод.

    ``code`` — стабильный машинный код для API-слоя (T-202 сопоставляет его
    с HTTP 503). Причина передаётся в сообщении, но не содержит текста
    этикетки.
    """

    code = "ocr_unavailable"

    def __init__(self, reason: str = "ocr_unavailable") -> None:
        self.reason = reason
        super().__init__(reason)


class OcrTimeoutError(OcrUnavailableError):
    """Tesseract не уложился в таймаут (``code = ocr_timeout``)."""

    code = "ocr_timeout"


def _import_pytesseract() -> Any:
    """Лениво импортировать ``pytesseract``.

    ``importlib`` обходит отсутствие type stubs: ``pytesseract`` — тонкая
    обёртка без ``py.typed``, поэтому модуль типизируется как ``Any``.

    Raises:
        OcrUnavailableError: пакет ``pytesseract`` не установлен.
    """
    try:
        pytesseract: Any = import_module("pytesseract")
    except ImportError as exc:
        raise OcrUnavailableError("tesseract_not_installed") from exc
    return pytesseract


def _open_image(image: bytes) -> Image.Image:
    """Декодировать байты в RGB-изображение без доверия расширению файла.

    Raises:
        OcrUnavailableError: пустые байты или битое изображение
            (``invalid_image``).
    """
    if not image:
        raise OcrUnavailableError("invalid_image")

    # Pillow импортируется лениво: модуль должен импортироваться без OCR-стека.
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(BytesIO(image)) as source:
            source.load()
            return source.convert("RGB")
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        OSError,
        SyntaxError,
        ValueError,
    ) as exc:
        raise OcrUnavailableError("invalid_image") from exc


def _parse_words(data: Mapping[str, Any]) -> tuple[str, float]:
    """Собрать текст и среднюю уверенность из ``image_to_data``.

    Слова с пустым текстом пропускаются. В среднее попадают только слова с
    ``conf > 0``; ``conf`` у Tesseract задан в процентах (0..100), наружу
    отдаётся диапазон 0..1. Текст не логируется.
    """
    texts = data.get("text") or ()
    confidences = data.get("conf") or ()

    words: list[str] = []
    scores: list[float] = []
    for index, raw_text in enumerate(texts):
        word = " ".join(str(raw_text).split())
        if not word:
            continue
        words.append(word)

        raw_conf = confidences[index] if index < len(confidences) else -1
        try:
            score = float(raw_conf)
        except (TypeError, ValueError):
            continue
        if score > 0:
            scores.append(score / 100.0)

    text = " ".join(words)
    confidence = sum(scores) / len(scores) if scores else 0.0
    return text, min(max(confidence, 0.0), 1.0)


class TesseractProvider:
    """Локальный OCR через Tesseract (``rus+eng`` по умолчанию).

    Блокирующий вызов Tesseract выполняется в отдельном потоке, чтобы не
    блокировать event loop FastAPI. Таймаут передаётся самому
    ``pytesseract.image_to_data``.
    """

    provider = PROVIDER_TESSERACT

    def __init__(
        self,
        *,
        lang: str = "rus+eng",
        timeout_s: float = 20.0,
        max_chars: int = 20000,
    ) -> None:
        self._lang = lang
        self._timeout_s = timeout_s
        self._max_chars = max(1, max_chars)

    async def extract_text(self, image: bytes) -> OcrResult:
        """Распознать текст этикетки.

        Raises:
            OcrTimeoutError: Tesseract не уложился в таймаут.
            OcrUnavailableError: нет бинарника/пакета, битое изображение или
                ошибка Tesseract.
        """
        return await asyncio.to_thread(self._extract_sync, image)

    def _extract_sync(self, image: bytes) -> OcrResult:
        """Синхронная часть OCR: выполняется в рабочем потоке."""
        pil_image = _open_image(image)
        pytesseract = _import_pytesseract()

        try:
            data = pytesseract.image_to_data(
                pil_image,
                lang=self._lang,
                output_type=pytesseract.Output.DICT,
                timeout=self._timeout_s,
            )
        except pytesseract.TesseractNotFoundError as exc:
            raise OcrUnavailableError("tesseract_not_installed") from exc
        except pytesseract.TesseractError as exc:
            # TesseractError наследует RuntimeError, поэтому перехватываем
            # его раньше обычного RuntimeError (таймаута).
            raise OcrUnavailableError("tesseract_error") from exc
        except RuntimeError as exc:
            # pytesseract поднимает RuntimeError при timeout у subprocess.
            raise OcrTimeoutError("tesseract_timeout") from exc

        text, confidence = _parse_words(data)
        return OcrResult(
            text=text[: self._max_chars],
            confidence=confidence,
            provider=self.provider,
        )


class NullProvider:
    """Заглушка OCR, когда распознавание отключено конфигом.

    Честно сообщает, что OCR недоступен: API-слой (T-202) конвертирует это в
    понятную ошибку 503 вместо пустого результата, который выглядел бы как
    «на этикетке ничего не написано».
    """

    provider = PROVIDER_NONE

    async def extract_text(self, image: bytes) -> OcrResult:
        """Всегда сигнализирует, что OCR отключён."""
        raise OcrUnavailableError("ocr_disabled")


def get_ocr_provider() -> VisionProvider:
    """Выбрать провайдер OCR по настройкам приложения.

    ``nutrition_ocr_provider``: ``tesseract`` (по умолчанию) или ``none``.
    """
    settings = get_app_settings()
    if settings.nutrition_ocr_provider == "none":
        return NullProvider()
    return TesseractProvider(
        lang=settings.nutrition_tesseract_lang,
        timeout_s=settings.nutrition_ocr_timeout_s,
        max_chars=settings.nutrition_ocr_max_chars,
    )


async def extract_label_text(image: bytes) -> OcrResult:
    """Распознать текст этикетки текущим провайдером.

    Raises:
        OcrUnavailableError: OCR отключён, недоступен или изображение битое.
        OcrTimeoutError: Tesseract не уложился в таймаут.
    """
    return await get_ocr_provider().extract_text(image)
