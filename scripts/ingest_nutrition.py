#!/usr/bin/env python
"""Индексация RAG-корпуса по питанию в отдельную коллекцию (T-204).

Скрипт читает собственные конспекты ``data/knowledge/nutrition/*.md``,
режет их на чанки 400–600 символов с перекрытием, добавляет metadata
(``source``, ``title``, ``topic``, ``url``, ``year``) и пишет эмбеддинги в
коллекцию ``nutrition_guidelines``. Коллекция отдельная от
``msd_vet_manual``: клинические статьи MSD и нутритивные конспекты не
смешиваются.

По умолчанию индекс обновляется инкрементально: коллекция не удаляется,
чанки пишутся через ``upsert``. Полная пересборка — ``--rebuild``.

ChromaDB и sentence-transformers импортируются лениво, поэтому
``--dry-run`` и тесты работают без установленных RAG-зависимостей.

Примеры::

    python scripts/ingest_nutrition.py --help
    python scripts/ingest_nutrition.py --dry-run
    python scripts/ingest_nutrition.py
    python scripts/ingest_nutrition.py --rebuild
"""

from __future__ import annotations

import argparse
import hashlib
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from loguru import logger

from data_pipeline.cli import configure_logging, positive_int

# Пути по умолчанию считаются от текущей рабочей директории: в контейнере это
# /app, поэтому получаются /app/data/knowledge/nutrition и /app/data/chroma_db.
DEFAULT_KNOWLEDGE_DIR = Path.cwd() / "data" / "knowledge" / "nutrition"
DEFAULT_CHROMA_DIR = Path.cwd() / "data" / "chroma_db"
DEFAULT_SOURCES_PATH = Path.cwd() / "configs" / "nutrition" / "sources.yaml"
DEFAULT_COLLECTION = "nutrition_guidelines"
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
DEFAULT_CHUNK_SIZE = 560
DEFAULT_OVERLAP = 80

#: Чанки короче этого порога считаются обрывками и отбрасываются.
MIN_CHUNK_LENGTH = 80
#: Нижняя граница целевого размера чанка: хвост добирается перекрытием.
MIN_TARGET_CHUNK = 400
#: Верхняя граница чанка: требования T-204 — 400–600 символов.
MAX_CHUNK_LENGTH = 600
#: Максимальная длина заголовка в metadata.
TITLE_LIMIT = 200

SUPPORTED_SUFFIXES = frozenset({".md"})
REQUIRED_SOURCE_FIELDS = ("id", "title", "url", "year", "evidence_level", "license_note")

H1_PATTERN = re.compile(r"^#\s+(.+)$", re.MULTILINE)
SOURCES_PATTERN = re.compile(r"^##\s+Источники\s*$", re.MULTILINE)
URL_PATTERN = re.compile(r"https?://[^\s)>\]]+")
YEAR_PATTERN = re.compile(r"\b(?:19|20)\d{2}\b")
TOPIC_PREFIX_PATTERN = re.compile(r"^\d+[_\-\s]*")


@dataclass(frozen=True)
class ParsedDocument:
    """Разобранный Markdown-конспект."""

    source: str
    title: str
    topic: str
    body: str
    url: str = ""
    year: int | None = None


@dataclass(frozen=True)
class NutritionChunk:
    """Один чанк корпуса, готовый к индексации."""

    id: str
    text: str
    source: str
    title: str
    topic: str
    url: str = ""
    year: int | None = None

    def metadata(self) -> dict[str, str | int]:
        """Metadata для ChromaDB: только скалярные значения."""
        payload: dict[str, str | int] = {
            "source": self.source,
            "title": self.title,
            "topic": self.topic,
            "url": self.url,
        }
        if self.year is not None:
            payload["year"] = self.year
        return payload


def _clean_inline(value: str) -> str:
    """Убрать markdown-разметку из строки заголовка."""
    cleaned = re.sub(r"[*_`]+", "", value)
    return " ".join(cleaned.split()).strip()


def topic_from_source(source: str) -> str:
    """Тема из имени файла: ``01_energy_requirements.md`` → ``energy_requirements``."""
    stem = Path(source).stem
    stem = TOPIC_PREFIX_PATTERN.sub("", stem).lower()
    topic = re.sub(r"[^a-zа-яё0-9]+", "_", stem).strip("_")
    return topic or "nutrition"


def _first_year(text: str) -> int | None:
    """Первое четырёхзначное значение года в блоке источников."""
    match = YEAR_PATTERN.search(text)
    return int(match.group(0)) if match else None


def parse_markdown(text: str, *, source: str) -> ParsedDocument:
    """Разобрать конспект: H1, тело, первый URL и год из «Источников».

    Заголовок ищется как первый ``# ...``. Секция ``## Источники``
    вырезается из тела, чтобы ссылки не попадали в чанки. Если ссылок нет,
    ``url`` остаётся пустым — это не ошибка, но повод проверить файл.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    title_match = H1_PATTERN.search(normalized)
    title = (
        _clean_inline(title_match.group(1))[:TITLE_LIMIT]
        if title_match
        else topic_from_source(source)[:TITLE_LIMIT]
    )

    body = normalized
    if title_match:
        body = normalized[: title_match.start()] + normalized[title_match.end() :]

    sources_text = ""
    sources_match = SOURCES_PATTERN.search(body)
    if sources_match:
        sources_text = body[sources_match.end() :]
        body = body[: sources_match.start()]

    urls = URL_PATTERN.findall(sources_text) or URL_PATTERN.findall(normalized)
    return ParsedDocument(
        source=source,
        title=title or topic_from_source(source),
        topic=topic_from_source(source),
        body=body.strip(),
        url=urls[0].rstrip(".,;") if urls else "",
        year=_first_year(sources_text),
    )


def normalize_text(text: str) -> str:
    """Схлопнуть пробелы, сохранив границы абзацев."""
    lines = [" ".join(line.split()) for line in text.splitlines()]
    normalized = "\n".join(lines)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized.strip()


def chunk_text(
    text: str,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
    title: str = "",
) -> list[str]:
    """Нарезать текст на чанки не длиннее ``chunk_size``.

    Границы выравниваются по пробелам или переводам строк, поэтому слова
    не разрезаются. ``overlap`` задаёт перекрытие соседних чанков; заголовок
    документа добавляется в начало каждого чанка.

    Raises:
        ValueError: некорректные размеры или перекрытие.
    """
    if chunk_size < 1:
        raise ValueError("chunk_size должен быть >= 1")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap должен быть в диапазоне 0 <= overlap < chunk_size")
    if chunk_size > MAX_CHUNK_LENGTH:
        raise ValueError(f"chunk_size не должен превышать {MAX_CHUNK_LENGTH}")

    normalized = normalize_text(text)
    if not normalized:
        return []

    prefix = f"{_clean_inline(title)[:TITLE_LIMIT]}\n" if title.strip() else ""
    if len(prefix) >= chunk_size:
        prefix = prefix[: max(chunk_size // 3, 1)].rstrip() + "\n"
    capacity = chunk_size - len(prefix)
    if capacity < MIN_CHUNK_LENGTH:
        raise ValueError("заголовок слишком длинный для выбранного chunk_size")

    chunks: list[str] = []
    start = 0
    length = len(normalized)

    while start < length:
        # Финальный хвост короче целевого минимума добираем перекрытием,
        # чтобы не оставлять чанк-обрывок на 200–300 символов.
        remaining = length - start
        if (
            capacity >= MIN_TARGET_CHUNK
            and 0 < remaining < MIN_TARGET_CHUNK
            and start > 0
        ):
            start = max(length - MIN_TARGET_CHUNK, 0)
            remaining = length - start

        end = min(start + capacity, length)
        if end < length:
            # Короткий хвост лучше присоединить целиком, чем оставить обрывок.
            if length - end < MIN_CHUNK_LENGTH and length - start + len(prefix) <= chunk_size:
                end = length
            else:
                break_at = max(
                    normalized.rfind(" ", start, end),
                    normalized.rfind("\n", start, end),
                )
                if break_at > start + capacity // 2:
                    end = break_at
                elif break_at == -1:
                    next_space = normalized.find(" ", end)
                    if next_space != -1 and next_space - start + len(prefix) <= chunk_size:
                        end = next_space

        piece = normalized[start:end].strip()
        if piece:
            chunk = f"{prefix}{piece}".strip()
            if len(chunk) >= MIN_CHUNK_LENGTH:
                chunks.append(chunk)
            elif chunks:
                merged = f"{chunks[-1]}\n{piece}".strip()
                if len(merged) <= chunk_size:
                    chunks[-1] = merged
            # Одиночный обрывок короче MIN_CHUNK_LENGTH отбрасывается.

        if end >= length:
            break

        next_start = max(end - overlap, start + 1)
        # Начать следующий чанк с целого слова, а не с середины.
        first_space = normalized.find(" ", next_start, end)
        if first_space != -1:
            next_start = first_space + 1
        if next_start <= start:
            next_start = start + 1
        start = next_start

    return chunks


def load_documents(directory: Path) -> list[tuple[str, str]]:
    """Рекурсивно прочитать непустые Markdown-файлы (путь, текст)."""
    if not directory.exists():
        raise FileNotFoundError(f"Папка корпуса не найдена: {directory}")
    if not directory.is_dir():
        raise FileNotFoundError(f"Ожидалась папка с конспектами: {directory}")

    documents: list[tuple[str, str]] = []
    for path in sorted(directory.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            logger.warning("Пропущен {}: {}", path, exc)
            continue
        if text:
            documents.append((path.relative_to(directory).as_posix(), text))
    return documents


def _chunk_digest(text: str) -> str:
    """Отпечаток текста для дедупликации (без учёта регистра и пробелов)."""
    normalized = re.sub(r"\s+", " ", text).strip().lower()
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()


def build_chunks(
    documents: Sequence[tuple[str, str]],
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> list[NutritionChunk]:
    """Нарезать документы на чанки с metadata и уникальными id.

    Одинаковые по смыслу чанки (совпадает нормализованный текст) попадают
    в корпус один раз: это защищает от дублей при копировании конспекта.
    """
    chunks: list[NutritionChunk] = []
    seen: set[str] = set()

    for source, text in documents:
        parsed = parse_markdown(text, source=source)
        stem = Path(source).stem
        for index, chunk in enumerate(
            chunk_text(
                parsed.body,
                chunk_size=chunk_size,
                overlap=overlap,
                title=parsed.title,
            ),
            start=1,
        ):
            digest = _chunk_digest(chunk)
            if digest in seen:
                logger.debug("Дубль пропущен: {} #{}", source, index)
                continue
            seen.add(digest)
            chunks.append(
                NutritionChunk(
                    id=f"{stem}-{index:04d}",
                    text=chunk,
                    source=stem,
                    title=parsed.title,
                    topic=parsed.topic,
                    url=parsed.url,
                    year=parsed.year,
                )
            )
    return chunks


def validate_sources(raw: object) -> list[dict[str, Any]]:
    """Проверить реестр источников и вернуть нормализованный список.

    Принимает либо список, либо словарь ``{"sources": [...]}``. Проверяются
    обязательные поля, уникальность ``id`` и формат URL.

    Raises:
        ValueError: структура или поля некорректны.
    """
    payload: object = raw
    if isinstance(raw, dict):
        payload = raw.get("sources")
    if not isinstance(payload, list) or not payload:
        raise ValueError("sources.yaml: ожидался непустой список sources")

    validated: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(payload, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"sources.yaml: запись #{index} должна быть словарём")
        missing = [field for field in REQUIRED_SOURCE_FIELDS if not item.get(field)]
        if missing:
            raise ValueError(
                f"sources.yaml: запись #{index} без обязательных полей: {', '.join(missing)}"
            )

        source_id = str(item["id"])
        if source_id in seen_ids:
            raise ValueError(f"sources.yaml: повторяется id {source_id!r}")
        seen_ids.add(source_id)

        url = str(item["url"])
        if not url.startswith(("https://", "http://")):
            raise ValueError(f"sources.yaml: {source_id}: url должен начинаться с http(s)")
        try:
            year = int(item["year"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"sources.yaml: {source_id}: year должен быть числом") from exc

        record = {str(key): value for key, value in item.items()}
        record["id"] = source_id
        record["url"] = url
        record["year"] = year
        validated.append(record)
    return validated


def load_sources(path: Path) -> list[dict[str, Any]]:
    """Прочитать и проверить реестр источников.

    Raises:
        FileNotFoundError: файл отсутствует.
        ValueError: YAML или структура некорректны.
    """
    if not path.exists():
        raise FileNotFoundError(f"Реестр источников не найден: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"Не удалось прочитать {path}: {exc}") from exc
    return validate_sources(raw)


def _existing_ids_count(collection: Any, ids: Sequence[str]) -> int | None:
    """Сколько из ``ids`` уже есть в коллекции (``None`` — прочитать нельзя)."""
    existing = 0
    try:
        for start in range(0, len(ids), 500):
            batch = list(ids[start : start + 500])
            result = collection.get(ids=batch, include=[])
            existing += len(result.get("ids") or [])
    except Exception as exc:
        logger.debug("Не удалось прочитать существующие id: {}", exc)
        return None
    return existing


def ingest_chunks(
    chunks: Sequence[NutritionChunk],
    *,
    chroma_dir: Path,
    collection_name: str,
    model_name: str,
    rebuild: bool = False,
) -> int:
    """Записать эмбеддинги чанков в ChromaDB.

    Тяжёлые зависимости импортируются внутри функции: ``--dry-run`` и тесты
    не требуют chromadb/sentence-transformers. По умолчанию коллекция
    сохраняется и дополняется через ``upsert``; ``rebuild=True`` удаляет её.
    """
    from chromadb import PersistentClient
    from sentence_transformers import SentenceTransformer

    chroma_dir.mkdir(parents=True, exist_ok=True)
    client = PersistentClient(path=str(chroma_dir))
    if rebuild:
        try:
            client.delete_collection(collection_name)
            logger.info("Старая коллекция {} удалена (--rebuild)", collection_name)
        except Exception:
            logger.debug("Коллекция {} ещё не существует", collection_name)

    collection = client.get_or_create_collection(
        name=collection_name,
        metadata={"hnsw:space": "cosine"},
    )
    model = SentenceTransformer(model_name)
    logger.info("Модель эмбеддингов загружена: {}", model_name)

    ids = [chunk.id for chunk in chunks]
    already_indexed = _existing_ids_count(collection, ids)
    if already_indexed is None:
        logger.info("Новых чанков: неизвестно | к записи: {}", len(ids))
    else:
        logger.info(
            "Новых чанков: {} | будет обновлено: {} | к записи: {}",
            len(ids) - already_indexed,
            already_indexed,
            len(ids),
        )

    batch_size = 64
    for start in range(0, len(chunks), batch_size):
        batch = chunks[start : start + batch_size]
        embeddings = model.encode(
            [chunk.text for chunk in batch],
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        collection.upsert(
            ids=[chunk.id for chunk in batch],
            documents=[chunk.text for chunk in batch],
            metadatas=[chunk.metadata() for chunk in batch],
            embeddings=[vector.tolist() for vector in embeddings],
        )
        logger.info("Записано чанков: {}/{}", min(start + len(batch), len(chunks)), len(chunks))

    try:
        total = collection.count()
    except Exception:  # pragma: no cover - зависит от версии chromadb
        total = None
    if total is not None:
        logger.info("В коллекции {} теперь {} чанков", collection_name, total)
    return len(chunks)


def _non_negative_int(value: str) -> int:
    """argparse-тип: целое число >= 0."""
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"ожидалось целое число, получено {value!r}") from exc
    if parsed < 0:
        raise argparse.ArgumentTypeError("значение должно быть >= 0")
    return parsed


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Разобрать аргументы командной строки."""
    parser = argparse.ArgumentParser(
        description="Индексация нутритивного RAG-корпуса в отдельную коллекцию ChromaDB.",
    )
    parser.add_argument(
        "--knowledge-dir",
        type=Path,
        default=DEFAULT_KNOWLEDGE_DIR,
        metavar="PATH",
        help=f"папка с *.md-конспектами (по умолчанию {DEFAULT_KNOWLEDGE_DIR})",
    )
    parser.add_argument(
        "--chroma-dir",
        type=Path,
        default=DEFAULT_CHROMA_DIR,
        metavar="PATH",
        help=f"папка ChromaDB (по умолчанию {DEFAULT_CHROMA_DIR})",
    )
    parser.add_argument(
        "--sources",
        type=Path,
        default=DEFAULT_SOURCES_PATH,
        metavar="PATH",
        help=f"реестр источников sources.yaml (по умолчанию {DEFAULT_SOURCES_PATH})",
    )
    parser.add_argument(
        "--collection",
        default=DEFAULT_COLLECTION,
        metavar="NAME",
        help=f"имя коллекции (по умолчанию {DEFAULT_COLLECTION})",
    )
    parser.add_argument(
        "--embedding-model",
        default=DEFAULT_EMBEDDING_MODEL,
        metavar="ID",
        help=f"модель sentence-transformers (по умолчанию {DEFAULT_EMBEDDING_MODEL})",
    )
    parser.add_argument(
        "--chunk-size",
        type=positive_int,
        default=DEFAULT_CHUNK_SIZE,
        metavar="N",
        help=f"размер чанка в символах, 400–600 (по умолчанию {DEFAULT_CHUNK_SIZE})",
    )
    parser.add_argument(
        "--overlap",
        type=_non_negative_int,
        default=DEFAULT_OVERLAP,
        metavar="N",
        help=f"перекрытие чанков в символах (по умолчанию {DEFAULT_OVERLAP})",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="удалить коллекцию и собрать индекс заново (по умолчанию upsert)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="показать файлы, темы и чанки, не создавая ChromaDB",
    )
    args = parser.parse_args(argv)

    if args.overlap >= args.chunk_size:
        parser.error("--overlap должен быть меньше --chunk-size")
    if args.chunk_size > MAX_CHUNK_LENGTH:
        parser.error(f"--chunk-size не должен превышать {MAX_CHUNK_LENGTH}")
    return args


def _log_corpus_summary(
    documents: Sequence[tuple[str, str]],
    chunks: Sequence[NutritionChunk],
) -> None:
    """Вывести состав корпуса: файлы, чанки, темы."""
    topics = Counter(chunk.topic for chunk in chunks)
    logger.info(
        "Файлов: {} | чанков: {} | тем: {}",
        len(documents),
        len(chunks),
        len(topics),
    )
    for topic, count in sorted(topics.items()):
        logger.info("  тема {}: {} чанков", topic, count)


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа CLI."""
    args = parse_args(argv)
    configure_logging()

    try:
        sources = load_sources(Path(args.sources))
    except (FileNotFoundError, ValueError) as exc:
        logger.error("{}", exc)
        return 1
    logger.info("Реестр источников: {} записей", len(sources))

    try:
        documents = load_documents(Path(args.knowledge_dir))
    except FileNotFoundError as exc:
        logger.error("{}", exc)
        return 1

    if not documents:
        logger.error("В {} нет непустых .md-файлов", args.knowledge_dir)
        return 1

    try:
        chunks = build_chunks(
            documents,
            chunk_size=int(args.chunk_size),
            overlap=int(args.overlap),
        )
    except ValueError as exc:
        logger.error("Не удалось нарезать корпус: {}", exc)
        return 1

    if not chunks:
        logger.error("Не получилось ни одного чанка: проверьте размеры и содержимое файлов")
        return 1

    _log_corpus_summary(documents, chunks)

    if args.dry_run:
        logger.info(
            "DRY-RUN: ChromaDB не создаётся, коллекция {} не изменяется",
            args.collection,
        )
        for chunk in chunks[:3]:
            logger.info("DRY-RUN {} [{}]: {}", chunk.id, chunk.topic, chunk.text[:120])
        return 0

    logger.info(
        "Режим: {}",
        "полная пересборка (--rebuild)"
        if args.rebuild
        else "инкрементальное обновление (upsert, коллекция сохраняется)",
    )

    try:
        count = ingest_chunks(
            chunks,
            chroma_dir=Path(args.chroma_dir),
            collection_name=str(args.collection),
            model_name=str(args.embedding_model),
            rebuild=bool(args.rebuild),
        )
    except Exception as exc:
        logger.exception("Не удалось построить нутритивный индекс: {}", exc)
        return 1

    logger.info("Готово: {} чанков в {} ({})", count, args.chroma_dir, args.collection)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
