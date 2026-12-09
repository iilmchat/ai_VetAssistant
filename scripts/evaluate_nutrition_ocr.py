#!/usr/bin/env python
"""Офлайн-бенчмарк распознавания этикеток и парсинга полей (T-203).

Скрипт оценивает два независимых слоя фото-анализа этикетки:

* ``text`` — парсер ``parse_label_text`` на эталонном тексте из ``*.txt``.
  Tesseract не нужен, поэтому режим работает в любом окружении и в CI;
* ``image`` — полный путь «изображение → OCR → парсер». Требует локальный
  Tesseract (``pytesseract``); при недоступности возвращает понятный отчёт
  ``ocr_unavailable`` и код выхода 2;
* ``both`` — оба прогона подряд, с отдельными метриками.

Кейсы лежат в ``evaluation/nutrition/ocr_cases`` парами:

* ``NN_name.png`` — изображение этикетки;
* ``NN_name.txt`` — текст, который «видит» OCR (для сложных кейсов содержит
  шум, а ожидаемые поля построены по исходной этикетке);
* ``NN_name.json`` — эталонные поля.

Метрики считаются по полям: precision/recall/F1, exact match для enum,
допуск ±0.1 для чисел, macro-F1 и список проваленных кейсов. Отчёт пишется
в JSON. Текст этикеток никогда не логируется: наружу отдаются только ID
кейсов, имена полей и числа.

Примеры::

    python scripts/evaluate_nutrition_ocr.py --mode text
    python scripts/evaluate_nutrition_ocr.py --mode text --verbose
    python scripts/evaluate_nutrition_ocr.py --mode image --provider tesseract
    python scripts/evaluate_nutrition_ocr.py --mode both \\
        --report data/nutrition_ocr_report.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from loguru import logger

from app.nutrition.label_parser import ParsedLabel, parse_label_text
from app.nutrition.ocr import NullProvider, OcrUnavailableError, get_ocr_provider
from app.nutrition.vision import VisionProvider

_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CASES_DIR = _REPO_ROOT / "evaluation" / "nutrition" / "ocr_cases"
DEFAULT_REPORT = _REPO_ROOT / "data" / "nutrition_ocr_report.json"

#: Порог macro-F1 для режима ``text``; чистый и шумный текст без OCR.
TEXT_THRESHOLD = 0.90
#: Порог macro-F1 для режима ``image``; OCR добавляет ошибки распознавания.
IMAGE_THRESHOLD = 0.75
#: Допуск сравнения чисел.
NUMERIC_TOLERANCE = 0.1

#: Числовые поля: гарантированный анализ + калорийность.
NUMERIC_FIELDS: tuple[str, ...] = (
    "protein",
    "fat",
    "fiber",
    "ash",
    "moisture",
    "calcium",
    "phosphorus",
    "kcal",
)
#: Enum/булевы поля: сравниваются точно.
ENUM_FIELDS: tuple[str, ...] = ("species", "life_stage", "form", "is_complete")
#: Все поля, по которым считаются метрики.
METRIC_FIELDS: tuple[str, ...] = NUMERIC_FIELDS + ENUM_FIELDS
#: Ключи, обязательные в ``NN_name.json``.
_REQUIRED_KEYS: tuple[str, ...] = (
    "species",
    "life_stage",
    "form",
    "is_complete",
    "guaranteed_analysis",
    "kcal_me_per_kg",
    "warnings_contains",
)

_IMAGE_SUFFIXES: tuple[str, ...] = (".png", ".jpg", ".jpeg")


@dataclass(frozen=True)
class Case:
    """Один кейс бенчмарка."""

    case_id: str
    difficulty: str
    text_path: Path
    expected_path: Path
    expected: dict[str, Any]
    image_path: Path | None


# --- Загрузка кейсов ---------------------------------------------------------


def _find_image(cases_dir: Path, stem: str) -> Path | None:
    """Найти изображение кейса по любому поддерживаемому расширению."""
    for suffix in _IMAGE_SUFFIXES:
        candidate = cases_dir / f"{stem}{suffix}"
        if candidate.is_file():
            return candidate
    return None


def _read_json(path: Path) -> dict[str, Any]:
    """Прочитать JSON-объект кейса и проверить обязательные ключи."""
    raw: Any = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path.name}: ожидается JSON-объект")
    expected = cast(dict[str, Any], raw)
    missing = [key for key in _REQUIRED_KEYS if key not in expected]
    if missing:
        raise ValueError(f"{path.name}: нет обязательных ключей {missing}")
    if not isinstance(expected["guaranteed_analysis"], dict):
        raise ValueError(f"{path.name}: guaranteed_analysis должен быть объектом")
    return expected


def load_cases(cases_dir: Path) -> list[Case]:
    """Загрузить все кейсы из каталога, отсортированные по имени.

    Raises:
        FileNotFoundError: каталог не существует.
        ValueError: нет кейсов или нарушена структура файлов.
    """
    if not cases_dir.is_dir():
        raise FileNotFoundError(f"каталог кейсов не найден: {cases_dir}")

    expected_paths = sorted(cases_dir.glob("*.json"))
    if not expected_paths:
        raise ValueError(f"в {cases_dir} нет ни одного *.json")

    cases: list[Case] = []
    for expected_path in expected_paths:
        stem = expected_path.stem
        text_path = cases_dir / f"{stem}.txt"
        if not text_path.is_file():
            raise ValueError(f"{stem}: нет файла {text_path.name}")
        expected = _read_json(expected_path)
        image_path = _find_image(cases_dir, stem)
        difficulty = str(expected.get("difficulty", "clean"))
        cases.append(
            Case(
                case_id=stem,
                difficulty=difficulty,
                text_path=text_path,
                expected_path=expected_path,
                expected=expected,
                image_path=image_path,
            )
        )
    return cases


# --- Сравнение полей ---------------------------------------------------------


def _expected_value(expected: dict[str, Any], field: str) -> Any:
    """Достать эталонное значение поля из JSON кейса."""
    if field == "kcal":
        return expected.get("kcal_me_per_kg")
    if field in NUMERIC_FIELDS:
        analysis = cast(dict[str, Any], expected["guaranteed_analysis"])
        return analysis.get(field)
    return expected.get(field)


def _parsed_value(parsed: ParsedLabel, field: str) -> Any:
    """Достать значение поля из результата парсера."""
    if field == "kcal":
        return parsed.kcal_me_per_kg
    if field in NUMERIC_FIELDS:
        return parsed.guaranteed_analysis.get(field)
    return getattr(parsed, field)


def _field_matches(field: str, expected: Any, actual: Any) -> bool:
    """Сравнить значения: числа с допуском, enum и bool — точно."""
    if expected is None or actual is None:
        return expected is None and actual is None
    if field in NUMERIC_FIELDS:
        try:
            return abs(float(expected) - float(actual)) <= NUMERIC_TOLERANCE + 1e-9
        except (TypeError, ValueError):
            return False
    return bool(expected == actual)


def _new_stats() -> dict[str, dict[str, int]]:
    """Счётчики tp/fp/fn по каждому полю."""
    return {field: {"tp": 0, "fp": 0, "fn": 0} for field in METRIC_FIELDS}


def _build_metrics(
    stats: dict[str, dict[str, int]],
    *,
    cases_total: int,
    cases_passed: int,
) -> dict[str, Any]:
    """Посчитать precision/recall/F1 по полям и macro-F1."""
    fields: dict[str, dict[str, float | int]] = {}
    f1_values: list[float] = []
    for field in METRIC_FIELDS:
        counters = stats[field]
        tp = counters["tp"]
        fp = counters["fp"]
        fn = counters["fn"]
        precision = tp / (tp + fp) if tp + fp else 1.0
        recall = tp / (tp + fn) if tp + fn else 1.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        fields[field] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "expected": tp + fn,
        }
        f1_values.append(f1)

    macro_f1 = sum(f1_values) / len(f1_values) if f1_values else 0.0
    return {
        "fields": fields,
        "macro_f1": round(macro_f1, 4),
        "fields_evaluated": len(METRIC_FIELDS),
        "cases_total": cases_total,
        "cases_passed": cases_passed,
        "case_pass_rate": round(cases_passed / cases_total, 4) if cases_total else 0.0,
    }


def _evaluate_cases(
    cases: list[Case],
    texts: dict[str, str],
    *,
    mode: str,
    provider: str,
    verbose: bool,
) -> dict[str, Any]:
    """Прогнать парсер по готовым текстам и собрать метрики."""
    stats = _new_stats()
    failures: list[dict[str, Any]] = []
    cases_passed = 0

    for case in cases:
        parsed = parse_label_text(texts[case.case_id])
        mismatched: list[str] = []

        for field in METRIC_FIELDS:
            expected = _expected_value(case.expected, field)
            actual = _parsed_value(parsed, field)
            counters = stats[field]
            if expected is None:
                if actual is not None:
                    counters["fp"] += 1
                    mismatched.append(field)
                continue
            if actual is None:
                counters["fn"] += 1
                mismatched.append(field)
            elif _field_matches(field, expected, actual):
                counters["tp"] += 1
            else:
                counters["fn"] += 1
                counters["fp"] += 1
                mismatched.append(field)

        raw_warnings = case.expected.get("warnings_contains") or []
        expected_warnings = {str(value) for value in cast(list[Any], raw_warnings)}
        missing_warnings = sorted(expected_warnings - set(parsed.warnings))

        if mismatched or missing_warnings:
            failures.append(
                {
                    "case": case.case_id,
                    "difficulty": case.difficulty,
                    "fields": mismatched,
                    "warnings_missing": missing_warnings,
                }
            )
            if mismatched:
                logger.warning(
                    "{}: field mismatches: {}",
                    case.case_id,
                    ", ".join(mismatched),
                )
            else:
                logger.warning(
                    "{}: missing warnings: {}",
                    case.case_id,
                    ", ".join(missing_warnings),
                )
        else:
            cases_passed += 1
            if verbose:
                logger.debug("{}: OK", case.case_id)

    return {
        "mode": mode,
        "provider": provider,
        "cases": len(cases),
        "ocr_available": None,
        "metrics": _build_metrics(
            stats,
            cases_total=len(cases),
            cases_passed=cases_passed,
        ),
        "failed": failures,
    }


# --- Режимы ------------------------------------------------------------------


def _evaluate_text_cases(cases: list[Case], *, verbose: bool = False) -> dict[str, Any]:
    """Режим ``text``: парсер по эталонным ``*.txt`` без OCR."""
    texts = {case.case_id: case.text_path.read_text(encoding="utf-8") for case in cases}
    return _evaluate_cases(cases, texts, mode="text", provider="none", verbose=verbose)


def _make_provider(provider_name: str) -> VisionProvider:
    """Выбрать OCR-провайдер: ``none`` — заглушка, ``tesseract`` — из настроек."""
    if provider_name == "none":
        return NullProvider()
    if provider_name == "tesseract":
        return get_ocr_provider()
    raise ValueError(f"неизвестный OCR-провайдер: {provider_name}")


async def _ocr_all(cases: list[Case], provider: VisionProvider) -> dict[str, str]:
    """Распознать текст всех кейсов последовательно."""
    texts: dict[str, str] = {}
    for case in cases:
        if case.image_path is None:
            raise ValueError(f"{case.case_id}: нет изображения")
        image = case.image_path.read_bytes()
        result = await provider.extract_text(image)
        texts[case.case_id] = result.text
    return texts


def _evaluate_image_cases(
    cases: list[Case],
    provider_name: str,
    *,
    verbose: bool = False,
) -> dict[str, Any]:
    """Режим ``image``: OCR изображения, затем парсер и метрики.

    Raises:
        OcrUnavailableError: Tesseract/провайдер недоступен или изображение
            не читается.
    """
    provider = _make_provider(provider_name)
    texts = asyncio.run(_ocr_all(cases, provider))
    return _evaluate_cases(
        cases,
        texts,
        mode="image",
        provider=provider_name,
        verbose=verbose,
    )


# --- CLI ---------------------------------------------------------------------


def evaluate_text(cases_dir: Path, *, verbose: bool = False) -> dict[str, Any]:
    """Публичная обёртка text-режима для тестов и внешних вызовов."""
    return _evaluate_text_cases(load_cases(cases_dir), verbose=verbose)


def evaluate_image(
    cases_dir: Path,
    provider_name: str = "tesseract",
    *,
    verbose: bool = False,
) -> dict[str, Any]:
    """Публичная обёртка image-режима для тестов и внешних вызовов."""
    return _evaluate_image_cases(load_cases(cases_dir), provider_name, verbose=verbose)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Офлайн-бенчмарк OCR и парсера этикеток корма (T-203).",
    )
    parser.add_argument(
        "--cases-dir",
        type=Path,
        default=DEFAULT_CASES_DIR,
        help=f"каталог кейсов (по умолчанию {DEFAULT_CASES_DIR})",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=DEFAULT_REPORT,
        help=f"путь к JSON-отчёту (по умолчанию {DEFAULT_REPORT})",
    )
    parser.add_argument(
        "--mode",
        choices=("text", "image", "both"),
        default="text",
        help="text — только парсер, image — OCR + парсер, both — оба прогона",
    )
    parser.add_argument(
        "--provider",
        choices=("tesseract", "none"),
        default="tesseract",
        help="OCR-провайдер для режимов image/both",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="логировать каждый пройденный кейс",
    )
    return parser.parse_args(argv)


def _write_report(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def _log_metrics(label: str, result: dict[str, Any]) -> None:
    metrics = cast(dict[str, Any], result["metrics"])
    logger.info(
        "{}: cases={}, macro-F1={:.4f}, passed={}/{}, failed={}",
        label,
        result["cases"],
        float(metrics["macro_f1"]),
        metrics["cases_passed"],
        metrics["cases_total"],
        len(cast(list[Any], result["failed"])),
    )


def _thresholds_ok(mode: str, report: dict[str, Any]) -> bool:
    checks: list[tuple[str, float, float]] = []
    if mode in ("text", "both"):
        checks.append(
            ("text", float(report["text_metrics"]["macro_f1"]), TEXT_THRESHOLD)
        )
    if mode in ("image", "both"):
        checks.append(
            ("image", float(report["image_metrics"]["macro_f1"]), IMAGE_THRESHOLD)
        )
    ok = True
    for label, value, threshold in checks:
        if value < threshold:
            logger.error(
                "{}: macro-F1 {:.4f} is below threshold {:.2f}",
                label,
                value,
                threshold,
            )
            ok = False
    return ok


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    logger.remove()
    logger.add(sys.stderr, level="DEBUG" if args.verbose else "INFO")

    cases_dir = Path(args.cases_dir)
    report_path = Path(args.report)
    try:
        cases = load_cases(cases_dir)
    except (OSError, ValueError) as exc:
        logger.error("Failed to load cases: {}", exc)
        return 1
    if not cases:
        logger.error("No cases in {}", cases_dir)
        return 1

    mode = str(args.mode)
    provider_name = str(args.provider)
    report: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "mode": mode,
        "provider": provider_name,
        "cases": len(cases),
        "ocr_available": None,
        "metrics": None,
        "failed": [],
    }

    text_result: dict[str, Any] | None = None
    if mode in ("text", "both"):
        text_result = _evaluate_text_cases(cases, verbose=bool(args.verbose))
        _log_metrics("text", text_result)
        report["ocr_available"] = None

    image_result: dict[str, Any] | None = None
    if mode in ("image", "both"):
        try:
            image_result = _evaluate_image_cases(
                cases,
                provider_name,
                verbose=bool(args.verbose),
            )
        except OcrUnavailableError as exc:
            report["ocr_available"] = False
            report["error"] = {"code": "ocr_unavailable", "reason": exc.reason}
            if text_result is not None:
                report["text_metrics"] = text_result["metrics"]
                report["text_failed"] = text_result["failed"]
            _write_report(report_path, report)
            logger.error(
                "OCR unavailable ({}). text mode works without Tesseract; "
                "report: {}",
                exc.reason,
                report_path,
            )
            return 2
        _log_metrics("image", image_result)
        report["ocr_available"] = True

    if mode == "both":
        assert text_result is not None and image_result is not None
        report["metrics"] = {
            "text": text_result["metrics"],
            "image": image_result["metrics"],
        }
        report["failed"] = {
            "text": text_result["failed"],
            "image": image_result["failed"],
        }
        report["text_metrics"] = text_result["metrics"]
        report["image_metrics"] = image_result["metrics"]
        report["text_failed"] = text_result["failed"]
        report["image_failed"] = image_result["failed"]
    elif mode == "text":
        assert text_result is not None
        report["metrics"] = text_result["metrics"]
        report["failed"] = text_result["failed"]
        report["text_metrics"] = text_result["metrics"]
        report["text_failed"] = text_result["failed"]
    else:
        assert image_result is not None
        report["metrics"] = image_result["metrics"]
        report["failed"] = image_result["failed"]
        report["image_metrics"] = image_result["metrics"]
        report["image_failed"] = image_result["failed"]

    _write_report(report_path, report)

    if not _thresholds_ok(mode, report):
        logger.error("Report saved: {}", report_path)
        return 1

    logger.info("Report saved: {}", report_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
