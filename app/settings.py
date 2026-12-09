"""Настройки API локальной GGUF-модели (T-022).

Как и остальные конфиги проекта, читаются через pydantic-settings из `.env`;
`os.getenv` не используется (RULES §3).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from configs.settings import PROJECT_ROOT

#: Путь к основной Q4_K_M-модели, полученной в T-018.
DEFAULT_MODEL_PATH = PROJECT_ROOT / "data" / "gguf" / "qwen3-8b-vet-Q4_K_M.gguf"

#: Имя модели по умолчанию в ответах OpenAI-совместимого API.
DEFAULT_MODEL_ID = "qwen3-8b-vet"

#: Адрес API по умолчанию для Streamlit UI (локальный запуск).
DEFAULT_UI_API_URL = "http://127.0.0.1:8000/v1/chat/completions"

#: Таймаут HTTP-запроса UI к API по умолчанию.
DEFAULT_UI_TIMEOUT_S = 300.0

#: Размер контекста llama.cpp по умолчанию.
#: 4096 экономит RAM на CPU-инференсе; при OOM снижайте до 2048.
DEFAULT_N_CTX = 4096

#: Локальная async-SQLite БД по умолчанию; Docker Compose переопределяет на PostgreSQL.
DEFAULT_DATABASE_URL = (
    f"sqlite+aiosqlite:///{(PROJECT_ROOT / 'data' / 'vetassistant.db').as_posix()}"
)


class AppSettings(BaseSettings):
    """Параметры загрузки GGUF-модели и генерации."""

    model_config = SettingsConfigDict(
        env_prefix="VET_API_",
        env_file=(".env", str(PROJECT_ROOT / ".env")),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    model_path: Path = Field(default=DEFAULT_MODEL_PATH, description="Путь к GGUF-файлу")
    model_id: str = Field(
        default=DEFAULT_MODEL_ID,
        min_length=1,
        description="Имя модели в ответах API",
    )
    n_ctx: int = Field(default=DEFAULT_N_CTX, ge=512, description="Размер контекста llama.cpp")
    n_threads: int | None = Field(default=None, ge=1, description="Потоки CPU (None — авто)")
    n_gpu_layers: int = Field(default=0, ge=0, description="Слоёв на GPU (0 — только CPU)")
    chroma_dir: Path = Field(
        default=PROJECT_ROOT / "data" / "chroma_db",
        description="Папка локальной ChromaDB",
    )
    chroma_collection: str = Field(
        default="msd_vet_manual",
        min_length=1,
        description="Имя коллекции ChromaDB",
    )
    embedding_model: str = Field(
        default="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        min_length=1,
        description="Модель эмбеддингов sentence-transformers",
    )
    rag_top_k: int = Field(default=3, ge=1, le=10, description="Сколько чанков извлекать")
    rag_mode: Literal["vector", "hybrid"] = Field(
        default="hybrid",
        description=(
            "T-141: vector — только эмбеддинги, hybrid — BM25 + векторы через RRF"
        ),
    )
    rag_candidates: int = Field(
        default=10,
        ge=1,
        le=50,
        description="T-141: сколько кандидатов берёт каждый канал до слияния RRF",
    )
    rag_bm25_weight: float = Field(
        default=1.0,
        ge=0.0,
        le=10.0,
        description="T-141: вес BM25-ранжирования в RRF (вектор всегда 1.0)",
    )
    database_url: str = Field(
        default=DEFAULT_DATABASE_URL,
        min_length=1,
        description="SQLAlchemy async URL (PostgreSQL/asyncpg или SQLite/aiosqlite)",
    )
    jwt_secret: str = Field(
        default="dev-insecure-jwt-secret-change-me",
        min_length=16,
        description="Секрет подписи JWT (обязательно заменить в production)",
    )
    access_token_expire_minutes: int = Field(
        default=60 * 24 * 7,
        ge=1,
        description="Срок жизни access-токена, минуты",
    )
    allow_public_registration: bool = Field(
        default=True,
        description=(
            "Разрешить публичную регистрацию; в production обычно false"
        ),
    )
    telegram_bot_username: str = Field(
        default="",
        max_length=64,
        description=(
            "Username Telegram-бота без @ (T-134): подставляется в инструкцию "
            "привязки аккаунта; пусто — инструкция без имени бота"
        ),
    )
    telegram_bot_token: str = Field(
        default="",
        validation_alias="TELEGRAM_BOT_TOKEN",
        description=(
            "Токен Telegram-бота для уведомлений (T-134.4); "
            "пусто — уведомления не отправляются"
        ),
    )
    telegram_api_base: str = Field(
        default="https://api.telegram.org",
        validation_alias="VET_API_TELEGRAM_API_BASE",
        min_length=1,
        description="Базовый URL Telegram Bot API для уведомлений",
    )
    telegram_notify: bool = Field(
        default=True,
        validation_alias="VET_API_TELEGRAM_NOTIFY",
        description="Отправлять уведомления в Telegram (T-134.4)",
    )
    prometheus_url: str = Field(
        default="http://vetassistant-prometheus:9090",
        description=(
            "Базовый URL Prometheus для админской аналитики (T-135). "
            "Пусто — использовать только in-process снимок"
        ),
    )
    prometheus_timeout_s: float = Field(
        default=2.0,
        ge=0.1,
        le=30.0,
        description="Таймаут запроса к Prometheus, секунды",
    )
    gpu_backend_enabled: bool = Field(
        default=False,
        description=(
            "T-144: использовать GPU-бэкенд LM Studio с fallback на CPU; "
            "включать только при доступном туннеле"
        ),
    )
    gpu_backend_base: str = Field(
        default="",
        description="T-144: базовый URL LM Studio, например http://172.18.0.1:8034/v1",
    )
    gpu_backend_api_key: str = Field(
        default="",
        description="T-144: токен LM Studio (Require Auth), в git не коммитить",
    )
    gpu_backend_model: str = Field(
        default="qwen3-8b-vet@q4_k_m",
        min_length=1,
        description="T-144: имя модели LM Studio для запросов",
    )
    gpu_backend_probe_interval_s: float = Field(
        default=15.0,
        ge=1.0,
        le=600.0,
        description="T-144: интервал фонового probe GPU, секунды",
    )
    gpu_backend_probe_timeout_s: float = Field(
        default=3.0,
        ge=0.1,
        le=60.0,
        description="T-144: таймаут probe GPU, секунды",
    )
    gpu_backend_ttft_fallback_s: float = Field(
        default=8.0,
        ge=0.1,
        le=120.0,
        description=(
            "T-144: сколько ждать первый токен GPU-стрима до fallback на CPU"
        ),
    )
    nutrition_upload_dir: Path = Field(
        default=PROJECT_ROOT / "data" / "uploads" / "nutrition",
        description=(
            "T-199: приватная папка фото этикеток вне web-root; "
            "публичных URL из неё не отдаём"
        ),
    )
    nutrition_image_retention_days: int = Field(
        default=30,
        ge=1,
        le=365,
        description=(
            "T-199: срок хранения фото этикеток в днях "
            "(retention по умолчанию 30)"
        ),
    )
    nutrition_max_image_bytes: int = Field(
        default=8 * 1024 * 1024,
        ge=1024,
        le=32 * 1024 * 1024,
        description="T-199: максимальный размер загружаемого фото этикетки, байт",
    )
    nutrition_ocr_provider: Literal["tesseract", "none"] = Field(
        default="tesseract",
        description=(
            "T-200: OCR-провайдер этикеток; tesseract — локальный OCR, "
            "none — распознавание отключено (API вернёт 503)"
        ),
    )
    nutrition_tesseract_lang: str = Field(
        default="rus+eng",
        min_length=3,
        description="T-200: языки Tesseract через '+', например rus+eng",
    )
    nutrition_ocr_timeout_s: float = Field(
        default=20.0,
        ge=1.0,
        le=120.0,
        description="T-200: таймаут распознавания Tesseract, секунды",
    )
    nutrition_ocr_max_chars: int = Field(
        default=20000,
        ge=1000,
        le=100000,
        description="T-200: максимальная длина распознанного текста, символов",
    )


@lru_cache(maxsize=1)
def get_app_settings() -> AppSettings:
    """Вернуть настройки API (кеш на процесс)."""
    # Значения приходят из окружения, а не из аргументов конструктора.
    return AppSettings()


class UISettings(BaseSettings):
    """Параметры Streamlit UI; в Docker позволяют указать адрес API-сервиса."""

    model_config = SettingsConfigDict(
        env_prefix="VET_UI_",
        env_file=(".env", str(PROJECT_ROOT / ".env")),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    api_url: str = Field(
        default=DEFAULT_UI_API_URL,
        min_length=1,
        description="Полный URL /v1/chat/completions",
    )
    model_id: str = Field(
        default=DEFAULT_MODEL_ID,
        min_length=1,
        description="Имя модели в запросах UI",
    )
    timeout_s: float = Field(
        default=DEFAULT_UI_TIMEOUT_S,
        gt=0,
        description="Таймаут запроса к API, секунды",
    )


@lru_cache(maxsize=1)
def get_ui_settings() -> UISettings:
    """Вернуть настройки UI (кеш на процесс)."""
    return UISettings()
