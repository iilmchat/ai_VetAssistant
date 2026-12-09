"""Тесты приватного хранилища фото этикеток (T-199).

Проверяем magic bytes, Pillow-валидацию, удаление EXIF/GPS, downscale,
лимит размера, retention и защиту от path traversal. Сеть и PostgreSQL не
нужны: всё работает в ``tmp_path``.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path, PurePosixPath

import pytest
from PIL import Image

from app.nutrition.storage import (
    ImageValidationError,
    cleanup_expired,
    delete_image,
    store_image,
    validate_image_bytes,
)
from app.settings import AppSettings
from configs.settings import PROJECT_ROOT

_MAX_BYTES = 8 * 1024 * 1024


def _make_image_bytes(
    fmt: str = "JPEG",
    size: tuple[int, int] = (100, 80),
    mode: str = "RGB",
    exif: bytes | None = None,
) -> bytes:
    """Сгенерировать изображение в памяти без обращения к диску."""
    image = Image.new(mode, size)
    buffer = BytesIO()
    if exif is None:
        image.save(buffer, format=fmt)
    else:
        image.save(buffer, format=fmt, exif=exif)
    return buffer.getvalue()


def _gps_exif() -> bytes:
    """Собрать EXIF с GPS-IFD, чтобы проверить его вырезание."""
    exif = Image.Exif()
    exif[0x8825] = {
        1: "N",
        2: (55.0, 45.0, 0.0),
        3: "E",
        4: (37.0, 36.0, 0.0),
    }
    return exif.tobytes()


@pytest.fixture()
def upload_dir(tmp_path: Path) -> Path:
    """Приватная папка загрузок внутри временного каталога теста."""
    return tmp_path / "uploads" / "nutrition"


def test_store_jpeg_creates_private_jpeg(upload_dir: Path) -> None:
    raw = _make_image_bytes("JPEG", (640, 480))

    stored = store_image(
        raw,
        user_id=7,
        upload_dir=upload_dir,
        retention_days=30,
        max_bytes=_MAX_BYTES,
    )

    assert stored.path.is_file()
    assert stored.path.suffix == ".jpg"
    assert stored.media_type == "image/jpeg"
    assert stored.size_bytes == stored.path.stat().st_size
    with Image.open(stored.path) as saved:
        assert saved.format == "JPEG"
        assert saved.size == (640, 480)
        assert not saved.getexif()


def test_png_is_reencoded_to_jpeg(upload_dir: Path) -> None:
    raw = _make_image_bytes("PNG", (64, 48))

    stored = store_image(
        raw,
        user_id=1,
        upload_dir=upload_dir,
        retention_days=30,
        max_bytes=_MAX_BYTES,
    )

    with Image.open(stored.path) as saved:
        assert saved.format == "JPEG"
        assert saved.size == (64, 48)


def test_webp_is_reencoded_to_jpeg(upload_dir: Path) -> None:
    raw = _make_image_bytes("WEBP", (50, 40))

    stored = store_image(
        raw,
        user_id=2,
        upload_dir=upload_dir,
        retention_days=30,
        max_bytes=_MAX_BYTES,
    )

    with Image.open(stored.path) as saved:
        assert saved.format == "JPEG"


def test_gps_exif_is_stripped(upload_dir: Path) -> None:
    exif = _gps_exif()
    raw = _make_image_bytes("JPEG", (120, 90), exif=exif)

    # Убеждаемся, что во входном файле действительно есть GPS.
    with Image.open(BytesIO(raw)) as source:
        assert dict(source.getexif().get_ifd(0x8825))

    stored = store_image(
        raw,
        user_id=3,
        upload_dir=upload_dir,
        retention_days=30,
        max_bytes=_MAX_BYTES,
    )

    with Image.open(stored.path) as saved:
        metadata = saved.getexif()
        assert not metadata
        assert not metadata.get_ifd(0x8825)


def test_image_too_large_raises(upload_dir: Path) -> None:
    raw = _make_image_bytes("JPEG")

    with pytest.raises(ImageValidationError) as exc_info:
        store_image(
            raw,
            user_id=4,
            upload_dir=upload_dir,
            retention_days=30,
            max_bytes=len(raw) - 1,
        )

    assert exc_info.value.code == "image_too_large"


def test_unsupported_magic_raises(upload_dir: Path) -> None:
    with pytest.raises(ImageValidationError) as exc_info:
        store_image(
            b"this is definitely not an image",
            user_id=5,
            upload_dir=upload_dir,
            retention_days=30,
            max_bytes=_MAX_BYTES,
        )

    assert exc_info.value.code == "unsupported_format"


def test_broken_jpeg_with_valid_magic_raises(upload_dir: Path) -> None:
    raw = b"\xff\xd8\xff" + b"not a real jpeg body" * 50

    with pytest.raises(ImageValidationError) as exc_info:
        store_image(
            raw,
            user_id=6,
            upload_dir=upload_dir,
            retention_days=30,
            max_bytes=_MAX_BYTES,
        )

    assert exc_info.value.code == "invalid_image"


def test_downscale_respects_max_side(upload_dir: Path) -> None:
    raw = _make_image_bytes("JPEG", (3000, 2000))

    stored = store_image(
        raw,
        user_id=8,
        upload_dir=upload_dir,
        retention_days=30,
        max_bytes=_MAX_BYTES,
        max_side=2048,
    )

    assert stored.width == 2048
    assert stored.height == 1365
    assert max(stored.width, stored.height) <= 2048


def test_relative_path_is_private_and_inside_user_dir(upload_dir: Path) -> None:
    raw = _make_image_bytes("JPEG")

    stored = store_image(
        raw,
        user_id=123,
        upload_dir=upload_dir,
        retention_days=30,
        max_bytes=_MAX_BYTES,
    )

    assert stored.relative_path.startswith("123/")
    assert not PurePosixPath(stored.relative_path).is_absolute()
    assert "\\" not in stored.relative_path
    assert str(upload_dir) not in stored.relative_path
    assert stored.path == upload_dir / stored.relative_path


def test_delete_image_removes_and_is_idempotent(upload_dir: Path) -> None:
    raw = _make_image_bytes("JPEG")
    stored = store_image(
        raw,
        user_id=9,
        upload_dir=upload_dir,
        retention_days=30,
        max_bytes=_MAX_BYTES,
    )

    assert delete_image(stored.relative_path, upload_dir=upload_dir) is True
    assert not stored.path.exists()
    assert delete_image(stored.relative_path, upload_dir=upload_dir) is False


def test_delete_image_rejects_path_traversal(
    upload_dir: Path,
    tmp_path: Path,
) -> None:
    upload_dir.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "evil.jpg"
    outside.write_bytes(b"do not delete me")

    assert delete_image("../evil.jpg", upload_dir=upload_dir) is False
    assert delete_image(str(outside), upload_dir=upload_dir) is False
    assert outside.exists()


def test_cleanup_expired_removes_only_old_images(
    upload_dir: Path,
    tmp_path: Path,
) -> None:
    user_dir = upload_dir / "1"
    user_dir.mkdir(parents=True)
    old = user_dir / "old.jpg"
    fresh = user_dir / "fresh.jpg"
    note = user_dir / "notes.txt"
    old.write_bytes(b"old")
    fresh.write_bytes(b"fresh")
    note.write_bytes(b"not an image")

    now = datetime(2026, 12, 9, tzinfo=UTC)
    old_ts = (now - timedelta(days=40)).timestamp()
    fresh_ts = (now - timedelta(days=1)).timestamp()
    os.utime(old, (old_ts, old_ts))
    os.utime(fresh, (fresh_ts, fresh_ts))
    os.utime(note, (old_ts, old_ts))

    removed = cleanup_expired(upload_dir=upload_dir, now=now)

    assert removed == 1
    assert not old.exists()
    assert fresh.exists()
    assert note.exists()


def test_retention_until_is_now_plus_days(upload_dir: Path) -> None:
    raw = _make_image_bytes("JPEG")
    before = datetime.now(UTC)

    stored = store_image(
        raw,
        user_id=10,
        upload_dir=upload_dir,
        retention_days=30,
        max_bytes=_MAX_BYTES,
    )

    after = datetime.now(UTC)
    assert before + timedelta(days=30) <= stored.retention_until
    assert stored.retention_until <= after + timedelta(days=30)


def test_validate_image_bytes_detects_format() -> None:
    assert "jpeg" in validate_image_bytes(_make_image_bytes("JPEG"), max_bytes=_MAX_BYTES)
    assert "png" in validate_image_bytes(_make_image_bytes("PNG"), max_bytes=_MAX_BYTES)
    assert "webp" in validate_image_bytes(_make_image_bytes("WEBP"), max_bytes=_MAX_BYTES)


def test_vision_reexports_storage_contract() -> None:
    from app.nutrition import vision

    assert vision.store_image is store_image
    assert vision.ImageValidationError is ImageValidationError
    result = vision.OcrResult(text="label", confidence=0.5, provider="mock")
    assert result.provider == "mock"
    assert result.text == "label"


def test_settings_defaults() -> None:
    settings = AppSettings(_env_file=None)

    assert settings.nutrition_upload_dir == (
        PROJECT_ROOT / "data" / "uploads" / "nutrition"
    )
    assert settings.nutrition_image_retention_days == 30
    assert settings.nutrition_max_image_bytes == 8 * 1024 * 1024
