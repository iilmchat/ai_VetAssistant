"""Тесты офлайн-бенчмарка OCR и парсера этикеток (T-203).

Проверяем целостность 20 кейсов, качество парсера на эталонном тексте
(macro-F1 ≥ 0.90), запись JSON-отчёта и честное поведение image-режима при
недоступном OCR. Реальный Tesseract для этих тестов не требуется.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from PIL import Image

from scripts.evaluate_nutrition_ocr import METRIC_FIELDS, evaluate_text

REPO_ROOT = Path(__file__).resolve().parents[1]
CASES_DIR = REPO_ROOT / "evaluation" / "nutrition" / "ocr_cases"
SCRIPT = REPO_ROOT / "scripts" / "evaluate_nutrition_ocr.py"
REQUIRED_KEYS = {
    "species",
    "life_stage",
    "form",
    "is_complete",
    "guaranteed_analysis",
    "kcal_me_per_kg",
    "warnings_contains",
}
MAX_CASES_BYTES = 2 * 1024 * 1024


def _image_for(stem: str) -> Path:
    for suffix in (".png", ".jpg", ".jpeg"):
        candidate = CASES_DIR / f"{stem}{suffix}"
        if candidate.is_file():
            return candidate
    raise AssertionError(f"{stem}: нет изображения")


def _run_script(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def test_twenty_cases_have_valid_images_texts_and_expected_fields() -> None:
    json_paths = sorted(CASES_DIR.glob("*.json"))
    assert len(json_paths) == 20

    total_bytes = 0
    difficulties: dict[str, int] = {"clean": 0, "hard": 0}
    for json_path in json_paths:
        stem = json_path.stem
        text_path = CASES_DIR / f"{stem}.txt"
        image_path = _image_for(stem)
        assert text_path.is_file(), f"{stem}: нет .txt"
        assert text_path.read_text(encoding="utf-8").strip(), f"{stem}: пустой .txt"

        total_bytes += json_path.stat().st_size
        total_bytes += text_path.stat().st_size
        total_bytes += image_path.stat().st_size

        with Image.open(image_path) as image:
            image.load()
            assert image.format in {"PNG", "JPEG"}, f"{stem}: формат {image.format}"
            assert image.width >= 400 and image.height >= 400, f"{stem}: слишком мало"
            assert image.getbbox() is not None, f"{stem}: пустое изображение"

        expected: Any = json.loads(json_path.read_text(encoding="utf-8"))
        assert isinstance(expected, dict), f"{stem}: ожидается объект"
        missing = REQUIRED_KEYS - set(expected)
        assert not missing, f"{stem}: нет ключей {sorted(missing)}"
        assert isinstance(expected["guaranteed_analysis"], dict)
        assert isinstance(expected["warnings_contains"], list)
        difficulty = expected.get("difficulty")
        assert difficulty in difficulties, f"{stem}: неизвестная сложность {difficulty!r}"
        difficulties[difficulty] += 1

    assert difficulties == {"clean": 12, "hard": 8}
    assert total_bytes < MAX_CASES_BYTES, f"кейсы весят {total_bytes} байт"


def test_parser_ground_truth_macro_f1_is_at_least_090() -> None:
    result = evaluate_text(CASES_DIR)
    metrics = result["metrics"]
    assert metrics["cases_total"] == 20
    assert metrics["fields_evaluated"] == len(METRIC_FIELDS)
    assert metrics["macro_f1"] >= 0.90, metrics

    # Чистые этикетки обязаны разбираться без ошибок; провалы допустимы только
    # в намеренно повреждённых hard-кейсах и фиксируются в отчёте.
    clean_cases = {
        path.stem
        for path in sorted(CASES_DIR.glob("*.json"))
        if json.loads(path.read_text(encoding="utf-8")).get("difficulty") == "clean"
    }
    failed_cases = {item["case"] for item in result["failed"]}
    assert clean_cases.isdisjoint(failed_cases), failed_cases & clean_cases


def test_text_mode_writes_json_report(tmp_path: Path) -> None:
    report_path = tmp_path / "nutrition_ocr_report.json"
    completed = _run_script("--mode", "text", "--report", str(report_path))

    assert completed.returncode == 0, completed.stderr
    assert report_path.is_file()
    report: Any = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["mode"] == "text"
    assert report["cases"] == 20
    assert report["metrics"]["macro_f1"] >= 0.90
    assert isinstance(report["failed"], list)


def test_image_mode_without_provider_reports_ocr_unavailable(tmp_path: Path) -> None:
    report_path = tmp_path / "nutrition_ocr_image_report.json"
    completed = _run_script(
        "--mode",
        "image",
        "--provider",
        "none",
        "--report",
        str(report_path),
    )

    assert completed.returncode == 2, completed.stderr
    assert report_path.is_file()
    report: Any = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["mode"] == "image"
    assert report["provider"] == "none"
    assert report["ocr_available"] is False
    assert report["error"]["code"] == "ocr_unavailable"
    assert report["cases"] == 20


def test_help_exits_zero() -> None:
    completed = _run_script("--help")

    assert completed.returncode == 0, completed.stderr
    assert "usage" in completed.stdout.lower()
    assert "--cases-dir" in completed.stdout
    assert "--mode" in completed.stdout
