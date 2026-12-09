"""Vision-слой домена питания: upload/storage-часть (T-199).

Модуль пока не выполняет OCR: это задача T-200. Здесь только:

- ре-экспорт приватного хранилища изображений (``storage``);
- контракт провайдера распознавания ``VisionProvider`` и результат
  ``OcrResult`` для будущей реализации.

Никаких сетевых вызовов и никакого публичного доступа к файлам: фото этикеток
живут в приватной папке, наружу отдаётся только относительный путь.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from app.nutrition.storage import (
    ImageValidationError,
    StoredImage,
    cleanup_expired,
    delete_image,
    store_image,
)

__all__ = [
    "ImageValidationError",
    "OcrResult",
    "StoredImage",
    "VisionProvider",
    "cleanup_expired",
    "delete_image",
    "store_image",
]


@dataclass(frozen=True)
class OcrResult:
    """Результат распознавания текста с изображения (T-200).

    Attributes:
        text: Распознанный текст этикетки.
        confidence: Средняя уверенность распознавания в диапазоне 0..1.
        provider: Идентификатор провайдера, например ``tesseract``.
    """

    text: str
    confidence: float
    provider: str


@runtime_checkable
class VisionProvider(Protocol):
    """Контракт провайдера OCR/VLM для анализа этикеток (T-200).

    Реализации (Tesseract, локальная VLM) обязаны быть офлайн или явно
    сконфигурированы; облачные провайдеры по умолчанию запрещены.
    """

    async def extract_text(self, image: bytes) -> OcrResult:
        """Распознать текст на байтах изображения."""
        ...
