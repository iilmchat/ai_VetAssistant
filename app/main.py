"""OpenAI-совместимый API поверх локальной GGUF-модели (T-022).

Запуск::

    uvicorn app.main:app --host 0.0.0.0 --port 8000

Эндпоинт ``POST /v1/chat/completions`` принимает стандартный OpenAI-формат
(JSON с ``messages``) и поддерживает потоковый ответ (SSE) при
``"stream": true``.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Annotated, Any, Literal, cast

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from loguru import logger
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel, ConfigDict, Field, field_validator
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.admin import router as admin_router
from app.auth import (
    AccessRequestCreate,
    AccessRequestResponse,
    AuthResponse,
    ChangePasswordRequest,
    ChangePasswordResponse,
    LoginRequest,
    UserRead,
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)
from app.backends import ChatModel, CpuLlamaBackend, GpuHttpBackend
from app.database import (
    Database,
    Episode,
    Patient,
    User,
    count_episodes,
    create_access_request,
    create_patient,
    get_database,
    get_patient,
    get_pending_access_request,
    get_user_by_email,
    get_user_by_id,
    list_appointments,
    list_episodes,
    list_patients,
    list_reminders,
    update_patient,
    update_user_password,
    upsert_feedback,
)
from app.inference_usage import TokenUsage
from app.knowledge import KnowledgeBase, get_knowledge_base, with_rag_context
from app.memory import (
    PatientMemory,
    get_patient_memory,
    with_patient_context,
)
from app.metrics import (
    record_generation,
    record_rag_search,
    record_user_usage,
    set_rag_index_ready,
)
from app.nutrition.api import router as nutrition_router
from app.nutrition.catalog_api import router as catalog_router
from app.nutrition.guard import GuardResult, apply_guard
from app.nutrition.prompts import with_nutrition_instruction
from app.nutrition.tools import NUTRITION_TOOL_NAMES, NUTRITION_TOOLS
from app.rate_limit import limiter
from app.router import (
    BackendRouter,
    triage_message,
    with_emergency_instruction,
)
from app.settings import AppSettings, get_app_settings
from app.telegram_link import is_bot_account, resolve_bot_login_user
from app.telegram_link import router as telegram_router
from app.telegram_notify import (
    NOTIFY_TOOLS,
    is_bot_request,
    notification_for_tool,
    send_telegram_message,
)
from app.tools import (
    CREATE_PATIENT_TOOL,
    ToolCall,
    ToolDefinition,
    ToolExecutionError,
    ToolExecutionRequest,
    execute_tool,
    normalize_native_tool_calls,
    parse_tool_calls,
    with_tools_instruction,
)

DEFAULT_TEMPERATURE = 0.2
DEFAULT_TOP_P = 0.95
DEFAULT_MAX_TOKENS = 1024
MAX_AGENT_STEPS = 3

#: T-206: маркеры питания, при которых инструменты домена подключаются в чат
#: даже без выбранной карточки питомца.
_NUTRITION_QUERY_MARKERS: tuple[str, ...] = (
    "рацион",
    "питани",
    "корм",
    "кормлен",
    "калори",
    "похуд",
    "порци",
    "таурин",
    "барф",
    "натурал",
    "вес",
)

#: T-206: nutrition-инструменты, в схему которых входит ``patient_id``.
#: ``check_food_safety`` и ``analyze_food_label`` не привязаны к питомцу,
#: поэтому им нельзя добавлять лишний аргумент.
_PATIENT_SCOPED_NUTRITION_TOOL_NAMES: frozenset[str] = frozenset(
    str(tool["function"]["name"])
    for tool in NUTRITION_TOOLS
    if "patient_id" in tool["function"]["parameters"].get("properties", {})
)

#: Теги reasoning-блока Qwen3.
_THINK_OPEN = "<think>"
_THINK_CLOSE = "</think>"

#: Origins React-фронтенда: Vite dev server и Docker/Nginx.
CORS_ALLOWED_ORIGINS: tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    # T-177: прямой доступ к API с прода и мобильной оболочки.
    # Основной путь фронтенда — прокси /api на том же origin.
    "https://app.ai-pets.ru",
    "https://ai-pets.ru",
)

#: Системная инструкция ветеринарного ассистента (добавляется, если клиент
#: не передал собственный system message).
VET_SYSTEM_PROMPT = (
    "Ты — ветеринарный ассистент для владельцев животных. Отвечай на русском языке, "
    "кратко и по делу. Не ставь диагноз без осмотра и не назначай лекарства с дозировками; "
    "при опасных симптомах направляй к ветеринарному врачу."
)


class ChatMessage(BaseModel):
    """Сообщение в формате OpenAI."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1)


class ChatCompletionRequest(BaseModel):
    """Запрос ``POST /v1/chat/completions``."""

    model_config = ConfigDict(extra="ignore")

    model: str | None = None
    messages: list[ChatMessage] = Field(min_length=1)
    temperature: float = Field(default=DEFAULT_TEMPERATURE, ge=0.0, le=2.0)
    top_p: float = Field(default=DEFAULT_TOP_P, gt=0.0, le=1.0)
    max_tokens: int = Field(default=DEFAULT_MAX_TOKENS, ge=1)
    stream: bool = False
    use_rag: bool = Field(
        default=False,
        description="Использовать поиск по локальной базе знаний",
    )
    patient_id: int | None = Field(
        default=None,
        ge=1,
        description=(
            "T-162: карточка питомца для контекста памяти; "
            "ответ сохраняется как эпизод"
        ),
    )
    use_patient_tools: bool = Field(
        default=True,
        description=(
            "T-163: автоматически добавлять create_patient, если "
            "patient_id не передан"
        ),
    )
    tools: list[ToolDefinition] | None = Field(
        default=None,
        description="OpenAI-совместимые инструменты для Function Calling",
    )


class ResponseMessage(BaseModel):
    """Ответ ассистента внутри choice."""

    role: Literal["assistant"] = "assistant"
    content: str | None = None
    tool_calls: list[ToolCall] | None = None


class ChatCompletionChoice(BaseModel):
    """Один вариант ответа в формате OpenAI."""

    index: int = 0
    message: ResponseMessage
    finish_reason: str = "stop"


class Usage(BaseModel):
    """Счётчики токенов (если модель их вернула)."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class ChatCompletionResponse(BaseModel):
    """Нестриминговый ответ в формате OpenAI."""

    id: str
    object: Literal["chat.completion"] = "chat.completion"
    created: int
    model: str
    choices: list[ChatCompletionChoice]
    usage: Usage


class AppointmentRead(BaseModel):
    """Запись на приём для GET /v1/appointments."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    patient_id: int | None = None
    pet_name: str
    date: str
    time: str


class ReminderRead(BaseModel):
    """Напоминание для GET /v1/reminders."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    text: str
    time: str


class FeedbackCreate(BaseModel):
    """Оценка ответа ассистента (T-139.2).

    ``message_id`` — непрозрачный идентификатор сообщения на клиенте.
    Текст ответа не передаётся и не хранится (152-ФЗ).
    """

    model_config = ConfigDict(extra="forbid")

    message_id: str = Field(min_length=1, max_length=128)
    rating: Literal[1, -1]


class FeedbackRead(BaseModel):
    """Подтверждение сохранённой оценки."""

    message: str
    message_id: str
    rating: Literal[1, -1]


class PatientCreate(BaseModel):
    """Создание карточки питомца (T-161)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    species: Literal["dog", "cat"]
    breed: str | None = Field(default=None, max_length=120)
    birth_date: date | None = None
    weight: float | None = Field(default=None, gt=0, lt=10000)
    known_allergies: str | None = Field(default=None, max_length=2000)
    chronic_conditions: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("имя питомца не может быть пустым")
        return value

    @field_validator("birth_date")
    @classmethod
    def _birth_date_not_future(cls, value: date | None) -> date | None:
        if value is not None and value > date.today():
            raise ValueError("дата рождения не может быть в будущем")
        return value


class PatientUpdate(BaseModel):
    """Дозаполнение карточки питомца (PATCH-семантика).

    Отсутствующие поля не меняются; явный ``null`` очищает необязательное
    поле. Имя и вид обязательны — ``null`` для них отклоняется.
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    species: Literal["dog", "cat"] | None = None
    breed: str | None = Field(default=None, max_length=120)
    birth_date: date | None = None
    weight: float | None = Field(default=None, gt=0, lt=10000)
    known_allergies: str | None = Field(default=None, max_length=2000)
    chronic_conditions: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("имя питомца не может быть пустым")
        return value

    @field_validator("birth_date")
    @classmethod
    def _birth_date_not_future(cls, value: date | None) -> date | None:
        if value is not None and value > date.today():
            raise ValueError("дата рождения не может быть в будущем")
        return value


class PatientRead(BaseModel):
    """Карточка питомца в ответах API."""

    id: int
    name: str
    species: Literal["dog", "cat"]
    breed: str | None
    birth_date: date | None
    weight: float | None
    known_allergies: str | None
    chronic_conditions: str | None
    age_years: int | None
    created_at: datetime
    updated_at: datetime


class EpisodeRead(BaseModel):
    """Эпизод памяти питомца (без вектора и user_id)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    patient_id: int
    type: Literal["chat", "appointment", "reminder", "manual"]
    content: str
    created_at: datetime


class PatientHistory(BaseModel):
    """Страница истории эпизодов питомца."""

    items: list[EpisodeRead]
    total: int
    limit: int
    offset: int


def _age_years(birth_date: date | None) -> int | None:
    """Полных лет по дате рождения (None, если дата не заполнена)."""
    if birth_date is None:
        return None
    today = date.today()
    years = today.year - birth_date.year
    if (today.month, today.day) < (birth_date.month, birth_date.day):
        years -= 1
    return max(0, years)


def _patient_read(patient: Patient) -> PatientRead:
    """Собрать ответ API из ORM-модели и вычислить возраст."""
    return PatientRead(
        id=patient.id,
        name=patient.name,
        species=cast(Literal["dog", "cat"], patient.species),
        breed=patient.breed,
        birth_date=patient.birth_date,
        weight=float(patient.weight) if patient.weight is not None else None,
        known_allergies=patient.known_allergies,
        chronic_conditions=patient.chronic_conditions,
        age_years=_age_years(patient.birth_date),
        created_at=patient.created_at,
        updated_at=patient.updated_at,
    )


def _episode_read(episode: Episode) -> EpisodeRead:
    """Собрать ответ истории без раскрытия embedding."""
    return EpisodeRead(
        id=episode.id,
        patient_id=episode.patient_id,
        type=cast(
            Literal["chat", "appointment", "reminder", "manual"],
            episode.type,
        ),
        content=episode.content,
        created_at=episode.created_at,
    )


@lru_cache(maxsize=1)
def _load_model() -> ChatModel:
    """Загрузить GGUF один раз на процесс."""
    settings = get_app_settings()
    path = settings.model_path
    if not path.exists():
        raise FileNotFoundError(f"GGUF-модель не найдена: {path}")

    # Импорт внутри функции: llama-cpp-python — тяжёлая опциональная
    # зависимость, тесты API подменяют модель и не должны её грузить.
    from llama_cpp import Llama

    logger.info("Загружаю GGUF-модель: {}", path)
    return cast(
        ChatModel,
        Llama(
            model_path=str(path),
            n_ctx=settings.n_ctx,
            n_threads=settings.n_threads,
            n_gpu_layers=settings.n_gpu_layers,
            verbose=False,
        ),
    )


def get_model() -> ChatModel:
    """FastAPI-зависимость: ленивая загрузка модели.

    В тестах переопределяется через ``app.dependency_overrides``.
    """
    try:
        return _load_model()
    except Exception as exc:
        logger.error("Не удалось загрузить модель: {}", exc)
        raise HTTPException(status_code=503, detail="Модель недоступна") from exc


def get_backend_router(request: Request) -> BackendRouter:
    """FastAPI-зависимость: роутер GPU/CPU, созданный в lifespan."""
    router = getattr(request.app.state, "backend_router", None)
    if not isinstance(router, BackendRouter):
        raise HTTPException(status_code=503, detail="Инференс-бэкенд не инициализирован")
    return router


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Создать таблицы при старте и закрыть пул БД при остановке."""
    settings = get_app_settings()

    # RAG-индекс проверяется до загрузки модели: если его нет, API стартует
    # без базы знаний и явно предупреждает в логах. Ingest — отдельный шаг
    # (entrypoint контейнера или scripts/ingest_knowledge.py).
    rag_ready = (settings.chroma_dir / "chroma.sqlite3").exists()
    set_rag_index_ready(rag_ready)
    if rag_ready:
        logger.info("RAG: индекс ChromaDB найден: {}", settings.chroma_dir)
    else:
        logger.warning(
            "RAG: индекс ChromaDB не найден ({}), API запускается без базы знаний. "
            "Соберите индекс: python scripts/ingest_knowledge.py",
            settings.chroma_dir,
        )

    database = Database(settings.database_url)
    application.state.db = database
    await database.create_tables()
    logger.info(
        "БД готова: {}",
        database.engine.url.render_as_string(hide_password=True),
    )

    # T-144: GPU-бэкенд включается настройкой; CPU-модель загружается лениво,
    # только если GPU недоступен — иначе GGUF зря занимает RAM.
    backend_router = BackendRouter(
        gpu=GpuHttpBackend(settings) if settings.gpu_backend_enabled else None,
        cpu=CpuLlamaBackend(model_factory=get_model),
        settings=settings,
    )
    application.state.backend_router = backend_router
    await backend_router.start()
    logger.info(
        "Инференс: GPU backend {}",
        "включён" if backend_router.gpu_enabled else "выключен",
    )
    try:
        yield
    finally:
        await backend_router.aclose()
        await database.dispose()


app = FastAPI(title="VetAssistant API", version="1.15.0", lifespan=lifespan)

# Limiter общий с роутерами (app.rate_limit), чтобы лимиты и их счётчики жили
# в одном месте; app.state.limiter нужен slowapi для заголовков и обработчика.
app.state.limiter = limiter
app.add_exception_handler(
    RateLimitExceeded,
    cast(Any, _rate_limit_exceeded_handler),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(CORS_ALLOWED_ORIGINS),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Prometheus: стандартные HTTP-метрики + кастомные vet_llm_*/vet_rag_*.
# /metrics не публикуется наружу: Caddy проксирует только /api/*, а сам API
# доступен лишь во внутренних сетях Docker — Prometheus ходит на
# vetassistant-api:8000 по сети edge.
Instrumentator().instrument(app).expose(app)
app.include_router(admin_router)
app.include_router(telegram_router)
app.include_router(nutrition_router)
app.include_router(catalog_router)


def _auth_response(user: User, settings: AppSettings) -> AuthResponse:
    """Собрать ответ с токеном и публичными данными пользователя."""
    return AuthResponse(
        access_token=create_access_token(
            user_id=user.id,
            email=user.email,
            settings=settings,
        ),
        user=UserRead.model_validate(user),
    )


@app.post(
    "/v1/auth/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register() -> AuthResponse:
    """Публичная регистрация закрыта: доступ только по заявкам."""
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Регистрация только по заявкам",
    )


@app.post(
    "/v1/access/request",
    response_model=AccessRequestResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit("3/hour")
async def request_access(
    request: Request,
    payload: AccessRequestCreate,
    database: Annotated[Database, Depends(get_database)],
) -> AccessRequestResponse:
    """Принять заявку на доступ (не более 3 в час с одного IP)."""
    email = str(payload.email).strip().lower()

    async with database.session() as session:
        existing = await get_pending_access_request(session, email)
        if existing is None:
            await create_access_request(
                session,
                email=email,
                reason=payload.reason,
            )
            logger.info("Access: новая заявка от {}", email)
        else:
            logger.info("Access: повторная заявка от {}", email)

    return AccessRequestResponse(
        message="Заявка отправлена. Мы свяжемся с вами после одобрения",
    )


@app.post("/v1/auth/login", response_model=AuthResponse)
async def login(
    payload: LoginRequest,
    database: Annotated[Database, Depends(get_database)],
    settings: Annotated[AppSettings, Depends(get_app_settings)],
) -> AuthResponse:
    """Проверить email и пароль, выдав JWT."""
    email = str(payload.email).strip().lower()

    async with database.session() as session:
        user = await get_user_by_email(session, email)
        if user is None or not verify_password(
            payload.password,
            user.hashed_password,
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Неверный email или пароль",
                headers={"WWW-Authenticate": "Bearer"},
            )
        # T-134.3: бот входит под synthetic-аккаунтом, но если Telegram уже
        # привязан к веб-аккаунту, токен должен принадлежать владельцу —
        # иначе записи и напоминания из бота останутся в отдельном аккаунте.
        user = await resolve_bot_login_user(session, user)

    # T-140.3: заблокированный пользователь не получает даже новый токен.
    # Проверка после пароля: неверный пароль остаётся 401 и не раскрывает
    # статус чужого аккаунта.
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Аккаунт заблокирован. Обратитесь к администратору",
        )

    logger.info("Auth: вход пользователя {}", user.id)
    return _auth_response(user, settings)


@app.get("/v1/auth/me", response_model=UserRead)
async def read_current_user(
    current_user: Annotated[User, Depends(get_current_user)],
) -> UserRead:
    """Вернуть данные пользователя по действующему токену."""
    return UserRead.model_validate(current_user)


@app.post("/v1/auth/change-password", response_model=ChangePasswordResponse)
async def change_password(
    payload: ChangePasswordRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> ChangePasswordResponse:
    """Сменить пароль текущего пользователя после проверки старого."""
    if (
        payload.new_password_confirm is not None
        and payload.new_password_confirm != payload.new_password
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Новые пароли не совпадают",
        )

    async with database.session() as session:
        user = await get_user_by_id(session, current_user.id)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Требуется авторизация",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not verify_password(payload.old_password, user.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Неверный старый пароль",
            )
        if verify_password(payload.new_password, user.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Новый пароль должен отличаться от старого",
            )
        await update_user_password(
            session,
            user_id=user.id,
            hashed_password=hash_password(payload.new_password),
            must_change_password=False,
        )

    logger.info("Auth: пользователь {} сменил пароль", current_user.id)
    return ChangePasswordResponse(message="Пароль изменён")


@app.post("/v1/feedback", response_model=FeedbackRead)
async def submit_feedback(
    payload: FeedbackCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> FeedbackRead:
    """Сохранить оценку ответа: 👍 (1) или 👎 (-1) (T-139.2).

    Одна оценка на сообщение: повторный запрос перезаписывает предыдущую
    (upsert). Идентификатор нормализуется по краям; текст сообщения в БД
    не попадает.
    """
    message_id = payload.message_id.strip()
    if not message_id:
        raise HTTPException(
            status_code=422,
            detail="message_id не может быть пустым",
        )

    async with database.session() as session:
        await upsert_feedback(
            session,
            user_id=current_user.id,
            message_id=message_id,
            rating=payload.rating,
        )

    logger.info(
        "Feedback: пользователь {} оценил сообщение {} как {}",
        current_user.id,
        message_id,
        payload.rating,
    )
    return FeedbackRead(
        message="Спасибо за оценку",
        message_id=message_id,
        rating=payload.rating,
    )


# --- Карточки пациентов (T-161) ----------------------------------------------


@app.get("/v1/patients", response_model=list[PatientRead])
async def get_patients(
    database: Annotated[Database, Depends(get_database)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[PatientRead]:
    """Вернуть карточки питомцев текущего пользователя."""
    async with database.session() as session:
        patients = await list_patients(session, user_id=current_user.id)
    return [_patient_read(patient) for patient in patients]


@app.post(
    "/v1/patients",
    response_model=PatientRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_patient_endpoint(
    payload: PatientCreate,
    database: Annotated[Database, Depends(get_database)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> PatientRead:
    """Создать карточку питомца для текущего пользователя."""
    async with database.session() as session:
        try:
            patient = await create_patient(
                session,
                user_id=current_user.id,
                **payload.model_dump(),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    logger.info(
        "Patients: пользователь {} создал карточку {} (id={})",
        current_user.id,
        patient.name,
        patient.id,
    )
    return _patient_read(patient)


@app.patch("/v1/patients/{patient_id}", response_model=PatientRead)
async def update_patient_endpoint(
    patient_id: int,
    payload: PatientUpdate,
    database: Annotated[Database, Depends(get_database)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> PatientRead:
    """Дозаполнить карточку питомца (только свою)."""
    changes = payload.model_dump(exclude_unset=True)
    for required in ("name", "species"):
        if required in changes and changes[required] is None:
            raise HTTPException(
                status_code=422,
                detail=f"поле {required} не может быть пустым",
            )

    async with database.session() as session:
        if not changes:
            patient = await get_patient(
                session,
                user_id=current_user.id,
                patient_id=patient_id,
            )
        else:
            try:
                patient = await update_patient(
                    session,
                    user_id=current_user.id,
                    patient_id=patient_id,
                    changes=changes,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

    if patient is None:
        raise HTTPException(status_code=404, detail="Питомец не найден")
    return _patient_read(patient)


@app.get(
    "/v1/patients/{patient_id}/history",
    response_model=PatientHistory,
)
async def get_patient_history(
    patient_id: int,
    database: Annotated[Database, Depends(get_database)],
    current_user: Annotated[User, Depends(get_current_user)],
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> PatientHistory:
    """Вернуть историю эпизодов питомца с пагинацией."""
    async with database.session() as session:
        patient = await get_patient(
            session,
            user_id=current_user.id,
            patient_id=patient_id,
        )
        if patient is None:
            raise HTTPException(status_code=404, detail="Питомец не найден")
        episodes = await list_episodes(
            session,
            user_id=current_user.id,
            patient_id=patient_id,
            limit=limit,
            offset=offset,
        )
        total = await count_episodes(
            session,
            user_id=current_user.id,
            patient_id=patient_id,
        )

    return PatientHistory(
        items=[_episode_read(episode) for episode in episodes],
        total=total,
        limit=limit,
        offset=offset,
    )


def _date_context(now: datetime | None = None) -> str:
    """Строка с текущей и завтрашней датой для системного промпта (H-3).

    Модель не знает реальную дату и иначе отвечает «завтра = 2023-10-10».
    """
    moment = now or datetime.now()
    tomorrow = moment + timedelta(days=1)
    return (
        f"Сегодня: {moment.strftime('%Y-%m-%d')}. "
        f"Завтра: {tomorrow.strftime('%Y-%m-%d')}."
    )


def build_messages(
    messages: Sequence[ChatMessage],
    *,
    now: datetime | None = None,
) -> list[dict[str, str]]:
    """Добавить system prompt и актуальную дату перед отправкой в LLM."""
    payload = [message.model_dump() for message in messages]
    date_line = _date_context(now)
    for message in payload:
        if message["role"] == "system":
            message["content"] = f"{message['content']}\n\n{date_line}"
            return payload
    return [
        {"role": "system", "content": f"{VET_SYSTEM_PROMPT}\n\n{date_line}"},
        *payload,
    ]


def _model_name(request: ChatCompletionRequest, settings: AppSettings) -> str:
    return request.model or settings.model_id


def _last_user_message(messages: Sequence[ChatMessage]) -> str | None:
    """Вернуть текст последнего сообщения пользователя."""
    for message in reversed(messages):
        if message.role == "user":
            return message.content
    return None


#: Явные маркеры, что пользователь рассказывает о своём питомце (T-163).
#: Только они включают проактивное создание карточки: обычные вопросы
#: («кот не ест», «доза для кошки») не должны менять режим стриминга.
_PET_CONTEXT_CUES: tuple[str, ...] = (
    "у меня",
    "моя ",
    "мой ",
    "мои ",
    "наш",
    "наша",
    "зовут",
    "кличк",
    "питом",
    "завели",
    "завёл",
    "завел",
)

#: Явная просьба создать карточку (T-169). Проверяется регуляркой, чтобы
#: ловить перестановки слов и формы глаголов, а не только точные фразы.
_PATIENT_CREATION_PATTERN = re.compile(
    r"(?:"
    r"\bсозда(?:й|йте|ть)\b[^.!?\n]{0,40}\bкарточк"
    r"|\bсозда(?:й|йте|ть)\b[^.!?\n]{0,25}\bпитомц"
    r"|\bдобав(?:ь|ьте|ить)\b[^.!?\n]{0,30}\bпитомц"
    r"|\b(?:завед(?:и|ите|ём|ем|у)|завести)\b[^.!?\n]{0,40}\bкарточк"
    r"|\bнов(?:ая|ую|ой)\s+карточк"
    r"|\bcreate\s+(?:a\s+)?(?:new\s+)?(?:patient|pet)\b"
    r"|\badd\s+(?:a\s+)?(?:new\s+)?pet\b"
    r")",
    re.IGNORECASE | re.UNICODE,
)


def _requests_patient_creation(text: str) -> bool:
    """Прямо ли пользователь просит создать карточку питомца (T-169).

    Это намерение сильнее эвристики «рассказывает о питомце»: при явной
    просьбе ``create_patient`` добавляется в запрос даже при выбранной
    карточке и при ``use_patient_tools=false`` — иначе модель выбирает
    единственный доступный инструмент (``book_appointment``).
    """
    if not text:
        return False
    return _PATIENT_CREATION_PATTERN.search(text) is not None


#: T-172: модель не должна утверждать, что карточка создана, если вызова
#: ``create_patient`` не было (или инструмент вернул ошибку).
_CARD_CREATED_CLAIM = re.compile(
    r"(?:"
    r"\bкарточк\w*[^.!?\n]{0,60}?\bсоздан\w*"
    r"|\bсоздан\w*[^.!?\n]{0,40}?\bкарточк\w*"
    r"|\bсозда(?:л|ла|ли)\b[^.!?\n]{0,30}?\bкарточк\w*"
    r"|\bзав[её]л\w*[^.!?\n]{0,40}?\bкарточк\w*"
    r"|\b(?:patient\s+)?card[^.!?\n]{0,40}?\bcreated\b"
    r"|\bcreated\b[^.!?\n]{0,40}?\b(?:patient\s+)?card\b"
    r")",
    re.IGNORECASE | re.UNICODE,
)

_CARD_CREATION_FAILED_MESSAGE = (
    "Извините, произошла ошибка при создании карточки, попробуйте еще раз."
)


def _claims_card_created(text: str) -> bool:
    """Утверждает ли текст, что карточка питомца создана (T-172)."""
    if not text:
        return False
    for match in _CARD_CREATED_CLAIM.finditer(text):
        fragment = match.group(0).casefold()
        prefix = text[max(0, match.start() - 20) : match.start()].casefold()
        if re.search(r"\bне\s+", fragment) or re.search(
            r"\bне\s+(?:\w+\s+){0,2}$", prefix
        ):
            continue
        if text[match.end() : match.end() + 1].strip() == "?":
            continue
        return True
    return False


def _executed_tool_created_patient(
    tool_messages: Sequence[dict[str, Any]],
) -> bool:
    """Была ли карточка реально создана в этом шаге agentic loop.

    Учитывает и ``create_patient``, и автосоздание внутри
    ``book_appointment`` (T-173), чтобы не заменять правдивый ответ.
    """
    for message in tool_messages:
        name = message.get("name")
        if name not in {"create_patient", "book_appointment"}:
            continue
        try:
            payload = json.loads(str(message.get("content") or ""))
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        status = payload.get("status")
        if name == "create_patient" and status in {"success", "exists"}:
            return True
        if (
            name == "book_appointment"
            and status == "success"
            and "создана автоматически" in str(payload.get("message", "")).casefold()
        ):
            return True
    return False


def _mentions_pet(text: str) -> bool:
    """Похоже ли сообщение на рассказ о питомце или просьбу о карточке.

    Инструмент добавляется при явных маркерах («у меня», «зовут», «завели»)
    и при прямой просьбе создать карточку («создай карточку», «добавь
    питомца»), чтобы не переводить обычные ответы в agentic-режим на вопрос
    «какая доза для кошки».
    """
    if not text:
        return False
    folded = text.casefold()
    return _requests_patient_creation(text) or any(
        cue in folded for cue in _PET_CONTEXT_CUES
    )


def _tool_names(request: ChatCompletionRequest) -> set[str]:
    """Имена инструментов, разрешённых в текущем запросе."""
    return {tool.function.name for tool in request.tools or []}


def _mentions_nutrition(query: str) -> bool:
    """Есть ли в запросе маркеры темы питания (T-206)."""
    if not query:
        return False
    folded = query.casefold()
    return any(marker in folded for marker in _NUTRITION_QUERY_MARKERS)


def _effective_tools(
    request: ChatCompletionRequest,
    *,
    query: str = "",
) -> list[ToolDefinition]:
    """Инструменты запроса плюс create_patient и домен питания (T-163/T-206).

    Если карточка ещё не выбрана, пользователь упомянул питомца и клиент
    не прислал инструмент, сервер добавляет ``create_patient`` сам — проактивное
    создание работает без тумблера «Инструменты». Отключается флагом
    ``use_patient_tools=false``.

    Прямая просьба создать карточку (T-169) важнее контекста: инструмент
    добавляется даже при выбранной карточке и при выключенной
    автоинъекции, потому что пользователь явно просит создать новую.

    T-206: инструменты питания добавляются при выбранной карточке или при
    явных маркерах питания в запросе. Уже присланные клиентом инструменты
    не дублируются.
    """
    tools = list(request.tools or [])
    explicit_creation = _requests_patient_creation(query)

    add_patient_tool = explicit_creation
    if not explicit_creation and request.use_patient_tools and request.patient_id is None:
        # T-173: запись на приём без выбранной карточки требует create_patient,
        # иначе book_appointment не сможет привязать запись к питомцу.
        booking_without_card = any(
            tool.function.name == "book_appointment" for tool in tools
        )
        add_patient_tool = _mentions_pet(query) or booking_without_card

    if add_patient_tool and all(
        tool.function.name != "create_patient" for tool in tools
    ):
        tools.append(ToolDefinition.model_validate(CREATE_PATIENT_TOOL))

    if request.patient_id is not None or _mentions_nutrition(query):
        existing = {tool.function.name for tool in tools}
        for tool in NUTRITION_TOOLS:
            name = str(tool["function"]["name"])
            if name in existing:
                continue
            tools.append(ToolDefinition.model_validate(tool))
            existing.add(name)

    return tools



def _generation_kwargs(request: ChatCompletionRequest) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "temperature": request.temperature,
        "top_p": request.top_p,
        "max_tokens": request.max_tokens,
    }
    if request.tools:
        kwargs["tools"] = [tool.model_dump(exclude_none=True) for tool in request.tools]
        kwargs["tool_choice"] = "auto"
    return kwargs


async def _generate_once(
    backend: BackendRouter,
    messages: Sequence[dict[str, Any]],
    request: ChatCompletionRequest,
    model_name: str,
    *,
    user_id: int,
) -> ChatCompletionResponse:
    """Один вызов модели с приведением ответа к формату OpenAI."""
    started = time.perf_counter()
    try:
        result = await backend.create_chat_completion(
            messages=messages,
            **_generation_kwargs(request),
        )
    except Exception:
        record_generation(
            "chat",
            prompt_tokens=0,
            completion_tokens=0,
            duration_s=time.perf_counter() - started,
            status="error",
        )
        record_user_usage(user_id)
        raise

    choices = result.get("choices") or []
    if not choices:
        record_generation(
            "chat",
            prompt_tokens=0,
            completion_tokens=0,
            duration_s=time.perf_counter() - started,
            status="empty",
        )
        record_user_usage(user_id)
        raise HTTPException(status_code=502, detail="Модель вернула пустой ответ")

    choice = choices[0]
    message = choice.get("message") or {}
    usage_payload = result.get("usage") or {}
    usage = Usage(
        prompt_tokens=int(usage_payload.get("prompt_tokens", 0)),
        completion_tokens=int(usage_payload.get("completion_tokens", 0)),
        total_tokens=int(usage_payload.get("total_tokens", 0)),
    )
    record_generation(
        "chat",
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        duration_s=time.perf_counter() - started,
    )
    record_user_usage(
        user_id,
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
    )

    allowed_tools = _tool_names(request)
    raw_content = str(message.get("content") or "")
    tool_calls = normalize_native_tool_calls(
        message.get("tool_calls"),
        allowed_tools=allowed_tools,
    )
    if request.tools and not tool_calls:
        tool_calls, raw_content = parse_tool_calls(raw_content, allowed_tools=allowed_tools)

    # H-4: Qwen3 кладёт reasoning в <think>...</think> — в UI он не нужен.
    content = strip_think_tags(raw_content)
    response_content: str | None = content
    if tool_calls and not content:
        response_content = None
    finish_reason = "tool_calls" if tool_calls else str(choice.get("finish_reason") or "stop")

    return ChatCompletionResponse(
        id=f"chatcmpl-{uuid.uuid4().hex}",
        created=int(time.time()),
        model=model_name,
        choices=[
            ChatCompletionChoice(
                message=ResponseMessage(
                    content=response_content,
                    tool_calls=tool_calls or None,
                ),
                finish_reason=finish_reason,
            )
        ],
        usage=usage,
    )


def _inject_patient_id(
    arguments: str | dict[str, Any] | None,
    patient_id: int,
) -> str | dict[str, Any] | None:
    """Добавить ``patient_id`` в аргументы nutrition-инструмента (T-206).

    Модель может не знать выбранную карточку. Аргументы приходят JSON-строкой
    (OpenAI-формат), поэтому строку нужно распарсить и сериализовать обратно.
    При ошибке JSON аргументы остаются как есть: инструмент сам вернёт
    ``invalid_arguments``. Уже переданный моделью ``patient_id`` не
    перезаписывается — сервер только проверяет владельца.
    """
    if isinstance(arguments, str):
        stripped = arguments.strip()
        if not stripped:
            return json.dumps({"patient_id": patient_id})
        try:
            parsed: Any = json.loads(stripped)
        except json.JSONDecodeError:
            return arguments
        if not isinstance(parsed, dict) or "patient_id" in parsed:
            return arguments
        parsed["patient_id"] = patient_id
        return json.dumps(parsed, ensure_ascii=False)
    if isinstance(arguments, dict):
        if "patient_id" in arguments:
            return arguments
        return {**arguments, "patient_id": patient_id}
    if arguments is None:
        return {"patient_id": patient_id}
    return arguments


async def _execute_tool_calls(
    tool_calls: Sequence[ToolCall],
    *,
    database: Database,
    user_id: int,
    telegram_id: int | None = None,
    background: BackgroundTasks | None = None,
    patient_id: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Выполнить вызовы и сформировать сообщения с ролью ``tool``.

    Для привязанного пользователя успешная запись/напоминание ставит в
    фоновые задачи уведомление в Telegram (T-134.4). Ошибка Telegram не
    влияет на ответ API.

    T-206: nutrition-инструментам, привязанным к питомцу, подставляется
    выбранный ``patient_id``; возвращаются и сообщения, и сырые результаты
    для numeric guard.
    """
    messages: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    async with database.session() as session:
        for tool_call in tool_calls:
            name = tool_call.function.name
            arguments: str | dict[str, Any] | None = tool_call.function.arguments
            if (
                patient_id is not None
                and name in _PATIENT_SCOPED_NUTRITION_TOOL_NAMES
            ):
                arguments = _inject_patient_id(arguments, patient_id)
            try:
                result = await execute_tool(
                    name,
                    arguments,
                    session=session,
                    user_id=user_id,
                )
            except ToolExecutionError as exc:
                logger.warning("Agent: инструмент {} не выполнен — {}", name, exc)
                result = {"status": "error", "message": str(exc)}
            except Exception as exc:
                logger.exception("Agent: ошибка выполнения инструмента {}", name)
                result = {
                    "status": "error",
                    "message": f"Ошибка выполнения инструмента {name}: {exc}",
                }

            results.append(result)

            if (
                telegram_id is not None
                and background is not None
                and name in NOTIFY_TOOLS
                and result.get("status") == "success"
            ):
                background.add_task(
                    send_telegram_message,
                    telegram_id,
                    notification_for_tool(name, str(result.get("message", ""))),
                )

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "name": name,
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )
    return messages, results



async def _complete(
    backend: BackendRouter,
    messages: Sequence[dict[str, Any]],
    request: ChatCompletionRequest,
    model_name: str,
    *,
    database: Database,
    user_id: int,
    telegram_id: int | None = None,
    background: BackgroundTasks | None = None,
) -> ChatCompletionResponse:
    """Сгенерировать ответ, выполняя tool_calls в agentic loop."""
    working = [dict(message) for message in messages]
    executed: list[ToolCall] = []
    tool_results: list[dict[str, Any]] = []
    nutrition_used = False
    patient_created = False
    response = await _generate_once(
        backend,
        working,
        request,
        model_name,
        user_id=user_id,
    )

    for _ in range(MAX_AGENT_STEPS):
        message = response.choices[0].message
        tool_calls = message.tool_calls or []
        if not tool_calls:
            break

        executed.extend(tool_calls)
        if any(tool_call.function.name in NUTRITION_TOOL_NAMES for tool_call in tool_calls):
            nutrition_used = True
        logger.info("Agent: выполняю инструментов: {}", len(tool_calls))
        working.append(
            {
                "role": "assistant",
                "content": message.content or "",
                "tool_calls": [tool_call.model_dump() for tool_call in tool_calls],
            }
        )
        tool_messages, step_results = await _execute_tool_calls(
            tool_calls,
            database=database,
            user_id=user_id,
            telegram_id=telegram_id,
            background=background,
            patient_id=request.patient_id,
        )
        working.extend(tool_messages)
        tool_results.extend(step_results)
        if _executed_tool_created_patient(tool_messages):
            patient_created = True
        response = await _generate_once(
            backend,
            working,
            request,
            model_name,
            user_id=user_id,
        )

    if executed:
        # Оставляем вызовы в ответе как визуальную индикацию для UI.
        response.choices[0].message.tool_calls = executed

    # T-172: не даём модели приписать себе создание карточки, которого не было.
    content = response.choices[0].message.content or ""
    if _claims_card_created(content) and not patient_created:
        logger.warning(
            "Agent: модель заявила о создании карточки без успешного create_patient"
        )
        content = _CARD_CREATION_FAILED_MESSAGE
        response.choices[0].message.content = content

    # T-206: числа в ответе должны опираться на результаты инструментов.
    # Текст не логируем — только количество нарушений.
    if nutrition_used and content:
        guarded: GuardResult = apply_guard(content, tool_results)
        if guarded.violations:
            logger.warning(
                "Guard: {} неподтверждённых чисел в ответе о питании",
                len(guarded.violations),
            )
        response.choices[0].message.content = guarded.text
    return response



def _partial_tag_suffix(text: str, tag: str) -> int:
    """Длина суффикса ``text``, который может быть началом ``tag``.

    Нужна, чтобы не потерять и не показать пользователю половину тега,
    когда ``<think>`` или ``</think>`` разрезан между SSE-чанками.
    """
    folded = text.casefold()
    for size in range(min(len(folded), len(tag) - 1), 0, -1):
        if folded.endswith(tag[:size]):
            return size
    return 0


class ThinkTagFilter:
    """Потоковый фильтр reasoning-блоков Qwen3 ``<think>...</think>``.

    Обычный ``re.sub`` не работает на SSE: тег может быть разрезан между
    чанками. Фильтр хранит хвост, который ещё может оказаться началом тега,
    и не отдаёт содержимое think-блока наружу.
    """

    def __init__(self) -> None:
        self._pending = ""
        self._in_think = False

    def feed(self, text: str) -> str:
        """Скормить очередной кусок текста и вернуть безопасный вывод."""
        data = self._pending + text
        self._pending = ""
        parts: list[str] = []

        while data:
            if self._in_think:
                index = data.casefold().find(_THINK_CLOSE)
                if index < 0:
                    keep = _partial_tag_suffix(data, _THINK_CLOSE)
                    self._pending = data[-keep:] if keep else ""
                    return "".join(parts)
                data = data[index + len(_THINK_CLOSE) :]
                self._in_think = False
                continue

            index = data.casefold().find(_THINK_OPEN)
            if index < 0:
                keep = _partial_tag_suffix(data, _THINK_OPEN)
                if keep:
                    parts.append(data[:-keep])
                    self._pending = data[-keep:]
                else:
                    parts.append(data)
                return "".join(parts)

            parts.append(data[:index])
            data = data[index + len(_THINK_OPEN) :]
            self._in_think = True

        return "".join(parts)

    def flush(self) -> str:
        """Отдать накопленный хвост в конце потока."""
        pending, self._pending = self._pending, ""
        if self._in_think:
            # Незакрытый think-блок в конце ответа — это reasoning, не ответ.
            return ""
        return pending


def strip_think_tags(text: str) -> str:
    """Убрать ``<think>...</think>`` (и незакрытый хвост) из ответа модели."""
    think_filter = ThinkTagFilter()
    cleaned = think_filter.feed(text) + think_filter.flush()
    # Страховка от разрезанных/битых тегов, которые не попали в фильтр.
    cleaned = re.sub(r"</?think>", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


def _clean_stream_chunk(
    chunk: Any,
    filters: dict[int, ThinkTagFilter],
) -> Any:
    """Применить ``ThinkTagFilter`` к ``delta.content`` SSE-чанка."""
    if not isinstance(chunk, dict):
        return chunk
    choices = chunk.get("choices")
    if not isinstance(choices, list):
        return chunk

    cleaned_choices: list[Any] = []
    for choice in choices:
        if not isinstance(choice, dict):
            cleaned_choices.append(choice)
            continue
        delta = choice.get("delta")
        content = delta.get("content") if isinstance(delta, dict) else None
        if not isinstance(delta, dict) or not isinstance(content, str):
            cleaned_choices.append(choice)
            continue

        raw_index = choice.get("index", 0)
        index = raw_index if isinstance(raw_index, int) else 0
        think_filter = filters.setdefault(index, ThinkTagFilter())
        cleaned_choices.append(
            {**choice, "delta": {**delta, "content": think_filter.feed(content)}}
        )

    return {**chunk, "choices": cleaned_choices}


def _flush_think_filters(
    filters: dict[int, ThinkTagFilter],
    last_payload: dict[str, Any] | None,
    model_name: str,
) -> list[dict[str, Any]]:
    """Сформировать финальные чанки с хвостами, задержанными фильтром."""
    flushed: list[dict[str, Any]] = []
    for index, think_filter in filters.items():
        tail = think_filter.flush()
        if not tail:
            continue
        base = last_payload or {}
        flushed.append(
            {
                "id": base.get("id", f"chatcmpl-{uuid.uuid4().hex}"),
                "object": "chat.completion.chunk",
                "created": base.get("created", int(time.time())),
                "model": model_name,
                "choices": [
                    {
                        "index": index,
                        "delta": {"content": tail},
                        "finish_reason": None,
                    }
                ],
            }
        )
    return flushed


def _sse_chunk(payload: dict[str, Any]) -> str:
    """Сериализовать один SSE-чанк."""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _chunk_has_output(chunk: Any) -> bool:
    """Есть ли в чанке реальный текст или tool_calls (для TTFT)."""
    if not isinstance(chunk, dict):
        return True
    choices = chunk.get("choices")
    if not isinstance(choices, list):
        return False
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        delta = choice.get("delta")
        if not isinstance(delta, dict):
            continue
        content = delta.get("content")
        if isinstance(content, str) and content:
            return True
        if delta.get("tool_calls"):
            return True
    return False


def _usage_chunk(
    last_payload: dict[str, Any] | None,
    model_name: str,
    usage_payload: dict[str, Any],
) -> dict[str, Any]:
    """Собрать финальный SSE-чанк с точным usage (T-138)."""
    parsed = TokenUsage.from_mapping(usage_payload)
    usage = parsed.as_dict() if parsed is not None else dict(usage_payload)
    base = last_payload or {}
    return {
        "id": base.get("id", f"chatcmpl-{uuid.uuid4().hex}"),
        "object": "chat.completion.chunk",
        "created": base.get("created", int(time.time())),
        "model": model_name,
        "choices": [],
        "usage": usage,
    }


async def _stream_with_tools(
    backend: BackendRouter,
    messages: Sequence[dict[str, Any]],
    request: ChatCompletionRequest,
    model_name: str,
    *,
    database: Database,
    user_id: int,
    telegram_id: int | None = None,
    background: BackgroundTasks | None = None,
) -> AsyncIterator[str]:
    """Отдать SSE-поток после выполнения agentic loop.

    Модель вызывается без ``stream``, чтобы корректно разобрать tool_calls
    и выполнить инструменты. Финальный текст отдаётся одним чанком; вызовы
    инструментов остаются в ``delta.tool_calls`` как индикация для UI.
    """
    try:
        response = await _complete(
            backend,
            messages,
            request,
            model_name,
            database=database,
            user_id=user_id,
            telegram_id=telegram_id,
            background=background,
        )
        message = response.choices[0].message
        delta: dict[str, Any] = {
            "role": "assistant",
            "content": strip_think_tags(message.content or ""),
        }
        if message.tool_calls:
            delta["tool_calls"] = [
                {"index": index, **tool_call.model_dump()}
                for index, tool_call in enumerate(message.tool_calls)
            ]
        yield _sse_chunk(
            {
                "id": response.id,
                "object": "chat.completion.chunk",
                "created": response.created,
                "model": model_name,
                "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
            }
        )
        yield _sse_chunk(
            {
                "id": response.id,
                "object": "chat.completion.chunk",
                "created": response.created,
                "model": model_name,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                # T-138: usage в финальном чанке стрима (в т.ч. с tools).
                "usage": TokenUsage(
                    prompt_tokens=response.usage.prompt_tokens,
                    completion_tokens=response.usage.completion_tokens,
                    total_tokens=response.usage.total_tokens,
                ).as_dict(),
            }
        )
    except Exception as exc:
        logger.error("Ошибка генерации с инструментами: {}", exc)
        error = {"error": {"message": str(exc), "type": "server_error"}}
        yield _sse_chunk(error)
    yield "data: [DONE]\n\n"


def _stream_text_delta(chunk: str) -> str:
    """Извлечь текст ассистента из одного SSE-чанка (T-162)."""
    prefix = "data: "
    if not chunk.startswith(prefix):
        return ""
    payload = chunk[len(prefix) :].strip()
    if not payload or payload == "[DONE]":
        return ""
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return ""
    if not isinstance(data, dict):
        return ""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    choice = choices[0]
    if not isinstance(choice, dict):
        return ""
    delta = choice.get("delta")
    if not isinstance(delta, dict):
        return ""
    content = delta.get("content")
    return content if isinstance(content, str) else ""


async def _save_chat_episode(
    database: Database,
    memory: PatientMemory,
    *,
    user_id: int,
    patient_id: int | None,
    question: str,
    answer: str,
) -> None:
    """Сохранить эпизод после ответа; ошибки памяти не ломают чат."""
    if patient_id is None or not answer.strip():
        return
    try:
        async with database.session() as session:
            episode = await memory.save_episode(
                session,
                user_id=user_id,
                patient_id=patient_id,
                question=question,
                answer=answer,
            )
    except Exception as exc:
        logger.warning("Memory: эпизод не сохранён — {}", exc)
        return
    if episode is not None:
        logger.info(
            "Memory: сохранён эпизод {} для питомца {}",
            episode.id,
            patient_id,
        )


async def _stream_with_memory(
    backend: BackendRouter,
    messages: Sequence[dict[str, Any]],
    request: ChatCompletionRequest,
    model_name: str,
    *,
    database: Database,
    user_id: int,
    telegram_id: int | None = None,
    background: BackgroundTasks | None = None,
    memory: PatientMemory,
    patient_id: int | None,
    question: str,
) -> AsyncIterator[str]:
    """Обёртка над SSE-потоком: сохраняет эпизод после генерации (T-162)."""
    parts: list[str] = []
    try:
        async for sse_chunk in _stream(
            backend,
            messages,
            request,
            model_name,
            database=database,
            user_id=user_id,
            telegram_id=telegram_id,
            background=background,
        ):
            delta = _stream_text_delta(sse_chunk)
            if delta:
                parts.append(delta)
            yield sse_chunk
    finally:
        await _save_chat_episode(
            database,
            memory,
            user_id=user_id,
            patient_id=patient_id,
            question=question,
            answer="".join(parts),
        )


async def _stream(
    backend: BackendRouter,
    messages: Sequence[dict[str, Any]],
    request: ChatCompletionRequest,
    model_name: str,
    *,
    database: Database,
    user_id: int,
    telegram_id: int | None = None,
    background: BackgroundTasks | None = None,
) -> AsyncIterator[str]:
    """Отдать ответ потоком SSE в формате OpenAI."""
    if request.tools:
        async for sse_chunk in _stream_with_tools(
            backend,
            messages,
            request,
            model_name,
            database=database,
            user_id=user_id,
            telegram_id=telegram_id,
            background=background,
        ):
            yield sse_chunk
        return

    started = time.perf_counter()
    ttft_s: float | None = None
    prompt_tokens = 0
    completion_tokens = 0
    usage_payload: dict[str, Any] | None = None
    think_filters: dict[int, ThinkTagFilter] = {}
    last_payload: dict[str, Any] | None = None

    try:
        async for chunk in backend.stream_chat_completion(
            messages=messages,
            stream=True,
            **_generation_kwargs(request),
        ):
            chunk_usage: dict[str, Any] | None = None
            if isinstance(chunk, dict):
                raw_usage = chunk.get("usage")
                if isinstance(raw_usage, dict) and raw_usage:
                    chunk_usage = raw_usage
                    parsed_usage = TokenUsage.from_mapping(raw_usage)
                    if parsed_usage is not None:
                        prompt_tokens = parsed_usage.prompt_tokens
                        completion_tokens = parsed_usage.completion_tokens
                        usage_payload = raw_usage
                    # usage уходит отдельным финальным чанком, чтобы клиент
                    # получал его и при finish_reason, и без него.
                    chunk = {
                        key: value
                        for key, value in chunk.items()
                        if key != "usage"
                    }

                if ttft_s is None and _chunk_has_output(chunk):
                    ttft_s = time.perf_counter() - started
                stream_payload = {
                    **_clean_stream_chunk(chunk, think_filters),
                    "model": model_name,
                }
                if stream_payload.get("choices"):
                    last_payload = stream_payload
                if chunk_usage is not None and not stream_payload.get("choices"):
                    continue
            else:
                if ttft_s is None:
                    ttft_s = time.perf_counter() - started
                stream_payload = chunk
            yield f"data: {json.dumps(stream_payload, ensure_ascii=False)}\n\n"

        # H-4: хвост, задержанный фильтром (например, «<thi»), отдаём в конце.
        for tail_payload in _flush_think_filters(think_filters, last_payload, model_name):
            yield _sse_chunk(tail_payload)

        # T-138: usage — последним data-чанком, после хвоста think-фильтра.
        if usage_payload is not None:
            yield _sse_chunk(_usage_chunk(last_payload, model_name, usage_payload))
    except Exception as exc:
        record_generation(
            "stream",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            duration_s=time.perf_counter() - started,
            status="error",
            ttft_s=ttft_s,
        )
        record_user_usage(
            user_id,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
        logger.error("Ошибка потоковой генерации: {}", exc)
        error = {"error": {"message": str(exc), "type": "server_error"}}
        yield f"data: {json.dumps(error, ensure_ascii=False)}\n\n"
    else:
        record_generation(
            "stream",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            duration_s=time.perf_counter() - started,
            status="empty" if ttft_s is None else "success",
            ttft_s=ttft_s,
        )
        record_user_usage(
            user_id,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
    yield "data: [DONE]\n\n"


@app.get("/health")
def health(
    backend: Annotated[BackendRouter, Depends(get_backend_router)],
) -> dict[str, Any]:
    """Проверка живости API, файла модели и текущего инференс-бэкенда."""
    settings = get_app_settings()
    return {
        "status": "ok",
        "model": settings.model_id,
        "model_path": str(settings.model_path),
        "model_path_exists": settings.model_path.exists(),
        "backend": backend.active_backend_name,
        "gpu_backend": {
            "enabled": backend.gpu_enabled,
            "available": backend.gpu_available,
        },
        "config": {
            "n_ctx": settings.n_ctx,
            "n_threads": settings.n_threads,
            "n_gpu_layers": settings.n_gpu_layers,
        },
    }


@app.post("/v1/chat/completions", response_model=None)
async def chat_completions(
    request: ChatCompletionRequest,
    http_request: Request,
    background: BackgroundTasks,
    backend: Annotated[BackendRouter, Depends(get_backend_router)],
    knowledge: Annotated[KnowledgeBase | None, Depends(get_knowledge_base)],
    database: Annotated[Database, Depends(get_database)],
    current_user: Annotated[User, Depends(get_current_user)],
    memory: Annotated[PatientMemory, Depends(get_patient_memory)],
) -> ChatCompletionResponse | StreamingResponse:
    """Сгенерировать ответ модели в формате OpenAI Chat Completions."""
    # Быстрый триаж до генерации: не тратим ресурсы LLM на prompt injection
    # и сразу помечаем угрожающие жизни случаи.
    user_message = _last_user_message(request.messages) or ""
    triage = triage_message(user_message)
    if triage["injection_detected"]:
        logger.warning("Triage: запрос отклонён — {}", triage["reason"])
        raise HTTPException(
            status_code=400,
            detail=f"Запрос отклонён системой безопасности: {triage['reason']}",
        )
    if triage["is_emergency"]:
        logger.info("Triage: экстренный случай — {}", triage["reason"])

    settings = get_app_settings()
    model_name = _model_name(request, settings)
    messages = build_messages(request.messages)
    effective_request = request.model_copy(
        update={
            "tools": _effective_tools(request, query=user_message) or None,
        }
    )

    # T-162: память пациента добавляется после базового prompt и до RAG,
    # чтобы модель видела профиль и прошлые эпизоды рядом с правилами.
    if request.patient_id is not None:
        try:
            async with database.session() as session:
                memory_context = await memory.build_context(
                    session,
                    user_id=current_user.id,
                    patient_id=request.patient_id,
                    query=user_message,
                )
        except LookupError as exc:
            raise HTTPException(
                status_code=404,
                detail="Питомец не найден",
            ) from exc
        except Exception as exc:
            # Память не должна ломать чат: работаем без неё.
            logger.warning("Memory: контекст не собран — {}", exc)
            memory_context = ""
        if memory_context:
            messages = with_patient_context(messages, memory_context)
            logger.info(
                "Memory: контекст пациента {} добавлен ({} символов)",
                request.patient_id,
                len(memory_context),
            )

    if request.use_rag and knowledge is not None:
        query = _last_user_message(request.messages)
        if query:
            rag_started = time.perf_counter()
            try:
                chunks = knowledge.search(query, top_k=settings.rag_top_k)
            except Exception as exc:
                record_rag_search(
                    result="error",
                    chunks=0,
                    duration_s=time.perf_counter() - rag_started,
                )
                logger.warning("RAG: поиск не удался — {}", exc)
                chunks = []
            else:
                record_rag_search(
                    result="hit" if chunks else "miss",
                    chunks=len(chunks),
                    duration_s=time.perf_counter() - rag_started,
                )
            if chunks:
                messages = with_rag_context(messages, chunks)
                logger.info("RAG: добавлено чанков: {}", len(chunks))

    if effective_request.tools:
        messages = with_tools_instruction(messages, effective_request.tools)
        if any(
            tool.function.name in NUTRITION_TOOL_NAMES
            for tool in effective_request.tools
        ):
            messages = with_nutrition_instruction(messages)

    # Инструкция добавляется последней, чтобы модель прочитала её после RAG.
    if triage["is_emergency"]:
        messages = with_emergency_instruction(messages)

    # Уведомления в Telegram (T-134.4): только привязанным пользователям и не
    # для запросов из бота — бот сам отвечает в чат, дублировать не нужно.
    notify_chat_id = (
        None
        if is_bot_request(http_request.headers)
        or is_bot_account(current_user.email)
        else current_user.telegram_id
    )

    if request.stream:
        return StreamingResponse(
            _stream_with_memory(
                backend,
                messages,
                effective_request,
                model_name,
                database=database,
                user_id=current_user.id,
                telegram_id=notify_chat_id,
                background=background,
                memory=memory,
                patient_id=request.patient_id,
                question=user_message,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            background=background,
        )

    response = await _complete(
        backend,
        messages,
        effective_request,
        model_name,
        database=database,
        user_id=current_user.id,
        telegram_id=notify_chat_id,
        background=background,
    )
    await _save_chat_episode(
        database,
        memory,
        user_id=current_user.id,
        patient_id=request.patient_id,
        question=user_message,
        answer=response.choices[0].message.content or "",
    )
    return response


@app.get("/v1/appointments", response_model=list[AppointmentRead])
async def get_appointments(
    database: Annotated[Database, Depends(get_database)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[AppointmentRead]:
    """Вернуть записи на приём текущего пользователя."""
    async with database.session() as session:
        appointments = await list_appointments(
            session,
            user_id=current_user.id,
        )
    return [AppointmentRead.model_validate(item) for item in appointments]


@app.get("/v1/reminders", response_model=list[ReminderRead])
async def get_reminders(
    database: Annotated[Database, Depends(get_database)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[ReminderRead]:
    """Вернуть напоминания текущего пользователя."""
    async with database.session() as session:
        reminders = await list_reminders(
            session,
            user_id=current_user.id,
        )
    return [ReminderRead.model_validate(item) for item in reminders]


@app.post("/v1/tools/execute")
async def execute_tool_endpoint(
    request: ToolExecutionRequest,
    database: Annotated[Database, Depends(get_database)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict[str, str]:
    """Выполнить инструмент и сохранить результат текущему пользователю."""
    logger.info("Tool execute: name={} arguments={}", request.name, request.arguments)
    async with database.session() as session:
        try:
            return await execute_tool(
                request.name,
                request.arguments,
                session=session,
                user_id=current_user.id,
            )
        except ToolExecutionError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
