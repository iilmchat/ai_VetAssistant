"""Тесты индексации нутритивного RAG-корпуса (T-204)."""

from __future__ import annotations

import builtins
import itertools
import sys
import types
from pathlib import Path

import pytest
from loguru import logger

from scripts.ingest_nutrition import (
    DEFAULT_COLLECTION,
    MAX_CHUNK_LENGTH,
    NutritionChunk,
    build_chunks,
    chunk_text,
    ingest_chunks,
    load_documents,
    load_sources,
    main,
    parse_markdown,
    topic_from_source,
    validate_sources,
)

SAMPLE_BODY = (
    "Полнорационный корм закрывает потребности здорового животного. "
    "Оценивайте кондицию тела и вес регулярно. "
    "При заболевании обсудите рацион с ветеринаром. "
)


def _write_doc(
    directory: Path,
    name: str,
    *,
    title: str = "Тестовый конспект",
    body: str | None = None,
    year: int = 2020,
) -> Path:
    text = (
        f"# {title}\n\n"
        "**Тема:** тест\n\n"
        f"{body or SAMPLE_BODY * 5}\n\n"
        "## Источники\n\n"
        f"- Официальная страница ({year}) — https://example.org/guideline\n"
    )
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


def _write_sources(path: Path) -> Path:
    path.write_text(
        "sources:\n"
        "  - id: example\n"
        "    title: Example guideline\n"
        "    url: https://example.org/guideline\n"
        "    year: 2020\n"
        "    evidence_level: guideline\n"
        "    license_note: Test only\n",
        encoding="utf-8",
    )
    return path


def _install_fake_rag(
    monkeypatch: pytest.MonkeyPatch,
    *,
    existing_ids: list[str] | None = None,
) -> tuple[list[dict[str, object]], list[str]]:
    """Подменить chromadb/sentence-transformers, не устанавливая torch."""
    upserts: list[dict[str, object]] = []
    deleted: list[str] = []

    class FakeCollection:
        def __init__(self) -> None:
            self.ids: list[str] = list(existing_ids or [])

        def get(
            self,
            ids: list[str],
            include: list[str] | None = None,
        ) -> dict[str, list[str]]:
            return {"ids": [item for item in ids if item in self.ids]}

        def count(self) -> int:
            return len(self.ids)

        def upsert(self, **kwargs: object) -> None:
            upserts.append(kwargs)
            batch_ids = kwargs.get("ids")
            if isinstance(batch_ids, list):
                for item in batch_ids:
                    if isinstance(item, str) and item not in self.ids:
                        self.ids.append(item)

    collection = FakeCollection()

    class FakeClient:
        def __init__(self, path: str) -> None:
            self.path = path

        def delete_collection(self, name: str) -> None:
            deleted.append(name)

        def get_or_create_collection(
            self,
            name: str,
            metadata: dict[str, str] | None = None,
        ) -> FakeCollection:
            assert metadata == {"hnsw:space": "cosine"}
            return collection

    class FakeVector(list[float]):
        def tolist(self) -> list[float]:
            return list(self)

    class FakeModel:
        def __init__(self, name: str) -> None:
            self.name = name

        def encode(self, texts: list[str], **kwargs: object) -> list[FakeVector]:
            return [FakeVector([0.1, 0.2]) for _ in texts]

    chromadb = types.ModuleType("chromadb")
    chromadb.PersistentClient = FakeClient  # type: ignore[attr-defined]
    sentence_transformers = types.ModuleType("sentence_transformers")
    sentence_transformers.SentenceTransformer = FakeModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "chromadb", chromadb)
    monkeypatch.setitem(sys.modules, "sentence_transformers", sentence_transformers)
    return upserts, deleted


def test_parse_markdown_extracts_title_topic_url_year() -> None:
    text = (
        "# Энергия и вода\n\n"
        "Текст конспекта.\n\n"
        "## Источники\n\n"
        "- NRC (2006) — https://nap.nationalacademies.org/catalog/11757.\n"
        "- WSAVA — https://wsava.org/global-guidelines/global-nutrition-guidelines/\n"
    )

    parsed = parse_markdown(text, source="02_energy_requirements.md")

    assert parsed.title == "Энергия и вода"
    assert parsed.topic == "energy_requirements"
    assert parsed.url == "https://nap.nationalacademies.org/catalog/11757"
    assert parsed.year == 2006
    assert "https://" not in parsed.body
    assert "## Источники" not in parsed.body


def test_parse_markdown_falls_back_without_h1_and_sources() -> None:
    parsed = parse_markdown("Просто текст без заголовка.", source="09_notes.md")

    assert parsed.title == "notes"
    assert parsed.topic == "notes"
    assert parsed.url == ""
    assert parsed.year is None


def test_topic_from_source_strips_number_prefix() -> None:
    assert topic_from_source("04_life_stage_nutrition.md") == "life_stage_nutrition"
    assert topic_from_source("12-toxic-foods.md") == "toxic_foods"


def test_chunk_text_keeps_title_and_respects_size() -> None:
    text = " ".join(["полезный", "текст"] * 300)

    chunks = chunk_text(text, chunk_size=300, overlap=40, title="Конспект")

    assert len(chunks) > 1
    assert all(chunk.startswith("Конспект\n") for chunk in chunks)
    assert all(len(chunk) <= 300 for chunk in chunks)


def test_chunk_text_does_not_split_words() -> None:
    text = " ".join(["слово"] * 400)

    chunks = chunk_text(text, chunk_size=200, overlap=20, title="Заголовок")

    assert chunks
    assert all(chunk.endswith("слово") for chunk in chunks)


def test_chunk_text_overlap_present() -> None:
    words = [f"слово{index}" for index in range(300)]
    chunks = chunk_text(" ".join(words), chunk_size=250, overlap=80, title="Т")

    assert len(chunks) > 2
    for previous, following in itertools.pairwise(chunks):
        previous_words = set(previous.split())
        following_words = set(following.split())
        assert previous_words & following_words


def test_chunk_text_rejects_invalid_sizes() -> None:
    with pytest.raises(ValueError):
        chunk_text("текст", chunk_size=0)
    with pytest.raises(ValueError):
        chunk_text("текст", chunk_size=500, overlap=500)
    with pytest.raises(ValueError):
        chunk_text("текст", chunk_size=MAX_CHUNK_LENGTH + 1)


def test_chunk_text_drops_empty_and_short_text() -> None:
    assert chunk_text("   \n\n ") == []
    assert chunk_text("коротко") == []


def test_chunk_text_keeps_minimum_length() -> None:
    text = " ".join(["слово"] * 100) + " хвост"

    chunks = chunk_text(text, chunk_size=220, overlap=40, title="Т")

    assert chunks
    assert all(80 <= len(chunk) <= 220 for chunk in chunks)


def test_build_chunks_metadata() -> None:
    text = (
        "# Оценка питания\n\n"
        "Оценка питания включает анамнез, осмотр и анализ рациона. "
        "Важно проверять полнорационность корма и кондицию тела.\n\n"
        "## Источники\n\n- WSAVA (2011) — https://wsava.org/global-guidelines/\n"
    )

    chunks = build_chunks(
        [("01_assessment.md", text)],
        chunk_size=300,
        overlap=40,
    )

    assert chunks
    metadata = chunks[0].metadata()
    assert metadata["source"] == "01_assessment"
    assert metadata["title"] == "Оценка питания"
    assert metadata["topic"] == "assessment"
    assert metadata["url"] == "https://wsava.org/global-guidelines/"
    assert metadata["year"] == 2011
    assert set(metadata) == {"source", "title", "topic", "url", "year"}
    assert chunks[0].id == "01_assessment-0001"


def test_build_chunks_omits_year_when_absent() -> None:
    text = "# Без года\n\n" + SAMPLE_BODY * 5

    chunks = build_chunks([("01_no_year.md", text)], chunk_size=300, overlap=40)

    assert chunks
    assert "year" not in chunks[0].metadata()
    assert chunks[0].metadata()["url"] == ""


def test_build_chunks_deduplicates_identical_text() -> None:
    body = SAMPLE_BODY * 10
    document = (
        "# Одинаковый конспект\n\n"
        f"{body}\n\n"
        "## Источники\n\n- WSAVA (2011) — https://wsava.org/\n"
    )

    chunks = build_chunks(
        [
            ("01_first.md", document),
            ("02_second.md", document),
        ],
        chunk_size=300,
        overlap=40,
    )

    assert chunks
    assert all(chunk.source == "01_first" for chunk in chunks)
    assert len({chunk.text for chunk in chunks}) == len(chunks)


def test_load_documents_reads_only_markdown(tmp_path: Path) -> None:
    _write_doc(tmp_path, "a.md")
    (tmp_path / "b.txt").write_text("Не markdown", encoding="utf-8")
    (tmp_path / "empty.md").write_text("   ", encoding="utf-8")

    documents = load_documents(tmp_path)

    assert [name for name, _ in documents] == ["a.md"]


def test_load_documents_rejects_missing_directory(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_documents(tmp_path / "absent")


def test_validate_sources_accepts_wrapped_mapping() -> None:
    raw = {
        "sources": [
            {
                "id": "wsava",
                "title": "WSAVA",
                "url": "https://wsava.org/",
                "year": 2011,
                "evidence_level": "guideline",
                "license_note": "Link only",
            }
        ]
    }

    sources = validate_sources(raw)

    assert sources[0]["id"] == "wsava"
    assert sources[0]["year"] == 2011


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        [{"id": "x"}],
        [
            {
                "id": "x",
                "title": "X",
                "url": "ftp://example.org",
                "year": 2020,
                "evidence_level": "guideline",
                "license_note": "note",
            }
        ],
        [
            {
                "id": "x",
                "title": "X",
                "url": "https://example.org",
                "year": "не год",
                "evidence_level": "guideline",
                "license_note": "note",
            }
        ],
    ],
)
def test_validate_sources_rejects_invalid_records(raw: object) -> None:
    with pytest.raises(ValueError):
        validate_sources(raw)


def test_validate_sources_rejects_duplicate_ids() -> None:
    record = {
        "id": "same",
        "title": "Same",
        "url": "https://example.org",
        "year": 2020,
        "evidence_level": "guideline",
        "license_note": "note",
    }

    with pytest.raises(ValueError):
        validate_sources([record, dict(record)])


def test_load_sources_reads_yaml(tmp_path: Path) -> None:
    path = _write_sources(tmp_path / "sources.yaml")

    assert load_sources(path)[0]["id"] == "example"


def test_load_sources_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_sources(tmp_path / "absent.yaml")


def test_dry_run_works_without_chromadb(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    knowledge_dir = tmp_path / "nutrition"
    knowledge_dir.mkdir()
    _write_doc(knowledge_dir, "01_assessment.md")
    sources = _write_sources(tmp_path / "sources.yaml")
    chroma_dir = tmp_path / "chroma"
    real_import = builtins.__import__

    def guarded_import(name: str, *args: object, **kwargs: object) -> object:
        if name.startswith(("chromadb", "sentence_transformers")):
            raise AssertionError(f"dry-run не должен импортировать {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    monkeypatch.setattr(
        "scripts.ingest_nutrition.configure_logging",
        lambda *args, **kwargs: None,
    )
    messages: list[str] = []
    sink_id = logger.add(
        lambda message: messages.append(message),
        level="INFO",
        format="{message}",
    )

    try:
        exit_code = main(
            [
                "--knowledge-dir",
                str(knowledge_dir),
                "--sources",
                str(sources),
                "--chroma-dir",
                str(chroma_dir),
                "--dry-run",
            ]
        )
    finally:
        logger.remove(sink_id)

    assert exit_code == 0
    assert not chroma_dir.exists()
    assert any("Файлов: 1" in message for message in messages)
    assert any("DRY-RUN" in message for message in messages)


def test_dry_run_reports_missing_directory(tmp_path: Path) -> None:
    sources = _write_sources(tmp_path / "sources.yaml")

    exit_code = main(
        [
            "--knowledge-dir",
            str(tmp_path / "absent"),
            "--sources",
            str(sources),
            "--dry-run",
        ]
    )

    assert exit_code == 1


def test_dry_run_reports_empty_corpus(tmp_path: Path) -> None:
    knowledge_dir = tmp_path / "empty"
    knowledge_dir.mkdir()
    sources = _write_sources(tmp_path / "sources.yaml")

    exit_code = main(
        [
            "--knowledge-dir",
            str(knowledge_dir),
            "--sources",
            str(sources),
            "--dry-run",
        ]
    )

    assert exit_code == 1


def test_ingest_chunks_upserts_metadata_without_deleting(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    upserts, deleted = _install_fake_rag(monkeypatch)
    text = (
        "# Оценка питания\n\n"
        f"{SAMPLE_BODY * 10}\n\n"
        "## Источники\n\n- WSAVA (2011) — https://wsava.org/\n"
    )
    chunks = build_chunks([("01_assessment.md", text)], chunk_size=300, overlap=40)

    count = ingest_chunks(
        chunks,
        chroma_dir=tmp_path,
        collection_name=DEFAULT_COLLECTION,
        model_name="fake-model",
    )

    assert count == len(chunks)
    assert deleted == []
    assert upserts[0]["metadatas"] == [chunk.metadata() for chunk in chunks]
    assert upserts[0]["ids"] == [chunk.id for chunk in chunks]


def test_ingest_chunks_rebuild_deletes_collection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    upserts, deleted = _install_fake_rag(monkeypatch)
    chunks = [
        NutritionChunk(
            id="01_test-0001",
            text="Текст чанка",
            source="01_test",
            title="Тест",
            topic="test",
            url="https://example.org",
            year=2020,
        )
    ]

    ingest_chunks(
        chunks,
        chroma_dir=tmp_path,
        collection_name="nutrition_guidelines",
        model_name="fake-model",
        rebuild=True,
    )

    assert deleted == ["nutrition_guidelines"]
    assert upserts


def test_ingest_chunks_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    chunk = NutritionChunk(
        id="01_test-0001",
        text="Текст чанка",
        source="01_test",
        title="Тест",
        topic="test",
    )
    upserts, deleted = _install_fake_rag(monkeypatch, existing_ids=[chunk.id])
    messages: list[str] = []
    sink_id = logger.add(
        lambda message: messages.append(message),
        level="INFO",
        format="{message}",
    )

    try:
        ingest_chunks(
            [chunk],
            chroma_dir=tmp_path,
            collection_name="nutrition_guidelines",
            model_name="fake-model",
        )
    finally:
        logger.remove(sink_id)

    assert deleted == []
    assert upserts
    assert any("Новых чанков: 0" in message for message in messages)


def test_default_collection_is_dedicated() -> None:
    assert DEFAULT_COLLECTION == "nutrition_guidelines"
