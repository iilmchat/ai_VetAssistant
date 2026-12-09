"""Приватное хранилище фото этикеток (T-199).

Изображения не публичны: файлы лежат вне web-root, наружу отдаётся только
относительный путь для БД (``user_id/name.jpg``), никогда абсолютный путь и
никогда публичный URL.

При сохранении выполняется полный безопасный цикл:

1. проверка magic bytes (расширение и ``Content-Type`` не доверяем);
2. лимит размера;
3. ``Pillow``: ``verify()`` и повторное открытие с полной декодировкой;
4. downscale по длинной стороне;
5. пере-кодирование в JPEG без ``EXIF``/``GPS`` (создаётся чистое изображение).

Retention (T-199): ``cleanup_expired`` удаляет файлы старше настроенного срока
по ``mtime``. Для MVP этого достаточно; точный ``retention_until`` хранится в
БД (``food_analyses.image_retention_until``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from PIL import Image, UnidentifiedImageError

from app.settings import get_app_settings

#: MIME-тип сохранённого изображения: всё пере-кодируется в JPEG.
MEDIA_TYPE_JPEG = "image/jpeg"

#: Качество JPEG при пере-кодировании.
_JPEG_QUALITY = 85

#: Сигнатуры, которые принимаем на входе (magic bytes, не расширение).
_MAGIC_JPEG = b"\xff\xd8\xff"
_MAGIC_PNG = b"\x89PNG"
_RIFF = b"RIFF"
_WEBP = b"WEBP"

#: Расширения, которые имеет смысл удалять при очистке retention.
_ALLOWED_SUFFIXES: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".webp"})


class ImageValidationError(ValueError):
    """Изображение не прошло проверку.

    ``code`` — машинный код причины: ``unsupported_format``, ``image_too_large``
    или ``invalid_image``. API-слой (T-202) сопоставляет его с HTTP-статусом.
    """

    code: str
    message: str

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        self.message = message if message is not None else code
        super().__init__(self.message)


@dataclass(frozen=True)
class StoredImage:
    """Результат сохранения изображения в приватное хранилище."""

    path: Path
    """Абсолютный путь на диске; наружу не отдаётся."""

    relative_path: str
    """Путь для БД в POSIX-формате, например ``42/ab12cd34.jpg``."""

    media_type: str
    """MIME-тип сохранённого файла (всегда ``image/jpeg``)."""

    size_bytes: int
    """Размер сохранённого JPEG в байтах."""

    width: int
    """Ширина сохранённого изображения после downscale."""

    height: int
    """Высота сохранённого изображения после downscale."""

    retention_until: datetime
    """Момент, после которого файл подлежит удалению."""


def _detect_formats(data: bytes) -> tuple[str, ...]:
    """Определить формат по magic bytes, не доверяя расширению/Content-Type."""
    formats: list[str] = []
    if data.startswith(_MAGIC_JPEG):
        formats.append("jpeg")
    if data.startswith(_MAGIC_PNG):
        formats.append("png")
    if len(data) >= 12 and data[:4] == _RIFF and data[8:12] == _WEBP:
        formats.append("webp")
    return tuple(formats)


def validate_image_bytes(data: bytes, *, max_bytes: int) -> tuple[str, ...]:
    """Проверить размер и magic bytes.

    Args:
        data: Сырые байты загруженного файла.
        max_bytes: Максимально допустимый размер в байтах.

    Returns:
        Кортеж распознанных форматов (``("jpeg",)``, ``("png",)`` и т.п.).

    Raises:
        ImageValidationError: файл больше лимита (``image_too_large``) или его
            сигнатура не похожа на поддерживаемый формат
            (``unsupported_format``).
    """
    if len(data) > max_bytes:
        raise ImageValidationError(
            "image_too_large",
            f"размер изображения превышает лимит {max_bytes} байт",
        )

    formats = _detect_formats(data)
    if not formats:
        raise ImageValidationError(
            "unsupported_format",
            "поддерживаются только JPEG, PNG и WebP",
        )
    return formats


def _to_rgb(image: Image.Image) -> Image.Image:
    """Привести поддерживаемые режимы к RGB (JPEG не умеет RGBA/P)."""
    if image.mode == "RGB":
        return image
    return image.convert("RGB")


def _downscale(image: Image.Image, max_side: int) -> Image.Image:
    """Уменьшить изображение по длинной стороне до ``max_side`` пикселей."""
    longest = max(image.size)
    if longest <= max_side:
        return image
    scale = max_side / longest
    width = max(1, round(image.width * scale))
    height = max(1, round(image.height * scale))
    return image.resize((width, height), Image.Resampling.LANCZOS)


def _decode_and_encode_jpeg(data: bytes, max_side: int) -> tuple[bytes, int, int]:
    """Проверить и пере-кодировать изображение в JPEG без метаданных.

    ``verify()`` не декодирует пиксели и оставляет объект непригодным, поэтому
    файл открывается повторно. Итоговое изображение создаётся заново и не
    наследует ``info``/``EXIF``/``GPS`` исходника.
    """
    try:
        with Image.open(BytesIO(data)) as probe:
            probe.verify()

        with Image.open(BytesIO(data)) as source:
            source.load()
            normalized = _downscale(_to_rgb(source), max_side)
            clean = Image.new("RGB", normalized.size)
            clean.paste(normalized)

            buffer = BytesIO()
            clean.save(
                buffer,
                format="JPEG",
                quality=_JPEG_QUALITY,
                optimize=True,
            )
            width, height = clean.size
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        OSError,
        SyntaxError,
        ValueError,
    ) as exc:
        raise ImageValidationError(
            "invalid_image",
            "не удалось прочитать изображение",
        ) from exc

    return buffer.getvalue(), width, height


def store_image(
    data: bytes,
    *,
    user_id: int,
    upload_dir: Path,
    retention_days: int,
    max_bytes: int,
    max_side: int = 2048,
) -> StoredImage:
    """Проверить, нормализовать и сохранить изображение в приватную папку.

    Файл кладётся в ``upload_dir/<user_id>/<uuid>.jpg``. Наружу возвращается
    только ``relative_path`` (POSIX), пригодный для БД.

    Raises:
        ImageValidationError: см. :func:`validate_image_bytes` и
            :func:`_decode_and_encode_jpeg`.
    """
    validate_image_bytes(data, max_bytes=max_bytes)
    payload, width, height = _decode_and_encode_jpeg(data, max_side)

    directory = upload_dir / str(user_id)
    directory.mkdir(parents=True, exist_ok=True)

    filename = f"{uuid4().hex}.jpg"
    destination = directory / filename
    destination.write_bytes(payload)

    now = datetime.now(UTC)
    return StoredImage(
        path=destination,
        relative_path=f"{user_id}/{filename}",
        media_type=MEDIA_TYPE_JPEG,
        size_bytes=len(payload),
        width=width,
        height=height,
        retention_until=now + timedelta(days=retention_days),
    )


def delete_image(relative_path: str, *, upload_dir: Path) -> bool:
    """Удалить изображение по относительному пути.

    Путь защищён от traversal: resolved-путь обязан лежать внутри
    ``upload_dir``. Абсолютные пути и ``..`` за пределы папки отклоняются.

    Returns:
        ``True``, если файл был удалён; ``False``, если его нет, он вне
        хранилища или удалить не удалось.
    """
    try:
        base = upload_dir.resolve()
        candidate = (base / relative_path).resolve()
    except (OSError, RuntimeError):
        return False

    if candidate == base or not candidate.is_relative_to(base):
        return False

    try:
        if not candidate.is_file():
            return False
        candidate.unlink()
    except OSError:
        return False
    return True


def cleanup_expired(*, upload_dir: Path, now: datetime | None = None) -> int:
    """Удалить изображения старше настроенного retention-срока.

    Возраст определяется по ``mtime`` файла. Срок берётся из
    ``AppSettings.nutrition_image_retention_days``. Файлы с другими
    расширениями не трогаются.

    Returns:
        Количество удалённых файлов.
    """
    if not upload_dir.exists():
        return 0

    moment = now if now is not None else datetime.now(UTC)
    retention_days = get_app_settings().nutrition_image_retention_days
    cutoff = moment - timedelta(days=retention_days)

    removed = 0
    for path in upload_dir.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in _ALLOWED_SUFFIXES:
            continue
        try:
            modified = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
        except OSError:
            continue
        if modified >= cutoff:
            continue
        try:
            path.unlink()
        except OSError:
            continue
        removed += 1
    return removed
