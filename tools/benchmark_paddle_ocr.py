"""Benchmark PaddleOCR on the Phase 2 button crops from target_artifacts.

Same manifest, filters, metrics and result schema as
benchmark_button_ocr.py (Tesseract baseline), so the numbers compare
directly. Two pipeline modes:

- full det+rec: what a live screen run would do (detector + recognizer);
- --rec-only: detector disabled (text_detection_model_name=None) — the
  honest analogue of Tesseract PSM 7/10 on an already-localized glyph.

Timing is per-crop monotonic around predict AFTER an untimed warm-up of
the first crops; model load time is reported separately. The paddleocr
import is lazy so the module and its contract tests work in the main
venv without paddle installed.
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

if __package__:
    from .benchmark_button_ocr import (
        MANIFEST,
        MAX_SHEET_FAILURES,
        _canonical_button_text,
        _character_error_rate,
        _is_blank,
        _is_cyrillic,
        build_failure_sheet,
        load_records,
    )
else:
    from benchmark_button_ocr import (
        MANIFEST,
        MAX_SHEET_FAILURES,
        _canonical_button_text,
        _character_error_rate,
        _is_blank,
        _is_cyrillic,
        build_failure_sheet,
        load_records,
    )

DATASET = Path(__file__).resolve().parents[1] / "docs" / "phase2" / "dataset"
OUTPUT_DEFAULT = DATASET / "paddle_button_benchmark.json"
SHEET_DEFAULT = DATASET / "paddle_button_failures.png"
WARMUP_CROPS = 5


# ─── Движок (ленивый импорт paddleocr) ───


def make_engine(lang: str, rec_only: bool, size: str = "medium"):
    """Создать PaddleOCR-движок. Возвращает (engine, actual_rec_only).

    Импорт внутри функции: контрактные тесты гоняются в основном venv
    без paddle. Если отключение детектора не поддержано — честно
    падаем на полный пайплайн, флаг возвращается False.

    enable_mkldnn=False — обход бага Paddle 3.3.1 на Windows (oneDNN
    PIR-конвертация падает: ConvertPirAttribute2RuntimeAttribute not
    support ArrayAttribute<DoubleAttribute>). Для версий без этого
    параметра — фоллбэк на конструктор без него.

    size: medium (по умолчанию) | small | tiny — оба модуля (детектор
    и распознавание) всегда одного размера.
    """
    names = {
        "medium": ("PP-OCRv6_medium_det", "PP-OCRv6_medium_rec"),
        "small": ("PP-OCRv6_small_det", "PP-OCRv6_small_rec"),
        "tiny": ("PP-OCRv6_tiny_det", "PP-OCRv6_tiny_rec"),
    }
    if size not in names:
        raise ValueError(f"unknown model size: {size!r}")

    def _create(**overrides):
        det_name, rec_name = names[size]
        kwargs = {
            "lang": lang,
            "text_detection_model_name": det_name,
            "text_recognition_model_name": rec_name,
            "use_doc_orientation_classify": False,
            "use_doc_unwarping": False,
            "use_textline_orientation": False,
        }
        kwargs.update(overrides)
        try:
            return PaddleOCR(**{**kwargs, "enable_mkldnn": False})
        except TypeError:
            return PaddleOCR(**kwargs)

    from paddleocr import PaddleOCR

    if rec_only:
        try:
            return (_create(text_detection_model_name=None), True)
        except (TypeError, ValueError):
            return _create(), False
    return _create(), False


def predict_text(engine, path: Path) -> tuple[str, float]:
    """Один кроп -> (текст, средний score распознавания).

    PaddleOCR 3.x возвращает список Result-словарей (rec_texts /
    rec_scores); стиль 2.x ([(box, (text, score)), ...]) — фоллбэк.
    """
    result = engine.predict(str(path))
    if not result:
        return "", 0.0
    first = result[0]
    texts: list[str] = []
    scores: list[float] = []
    if isinstance(first, dict):
        for text in first.get("rec_texts") or []:
            if text:
                texts.append(str(text))
        for score in first.get("rec_scores") or []:
            scores.append(float(score))
    else:
        for item in first:
            if (isinstance(item, (list, tuple)) and len(item) == 2
                    and isinstance(item[1], (list, tuple))
                    and len(item[1]) == 2):
                texts.append(str(item[1][0]))
                scores.append(float(item[1][1]))
    text = " ".join(texts).strip()
    score = sum(scores) / len(scores) if scores else 0.0
    return text, score


def make_engines(langs: tuple[str, ...], rec_only: bool,
                 size: str = "medium") -> dict:
    """Движки по языкам. Недоступный язык -> None (не падаем, честно
    помечаем в результате). Время загрузки моделей суммируется."""
    engines: dict[str, object] = {}
    load_s = 0.0
    for lang in langs:
        started = time.monotonic()
        try:
            engine, actual = make_engine(lang, rec_only, size)
        except Exception as exc:  # модель/сеть — не роняем весь прогон
            engines[lang] = None
            engines[f"{lang}_error"] = str(exc)[:200]
            load_s += time.monotonic() - started
            continue
        engines[lang] = engine
        engines[f"{lang}_actual_rec_only"] = actual
        load_s += time.monotonic() - started
    engines["_load_s"] = round(load_s, 2)
    return engines


def _lang_for(engines: dict, expected_glyph: str) -> str:
    if (_is_cyrillic(expected_glyph)
            and engines.get("cyrillic") is not None):
        return "cyrillic"
    return "en"


def recognize_record(engines: dict, record: dict) -> dict:
    """Один кроп через выбранный движок: текст, score, время."""
    lang = _lang_for(engines, record["expected_glyph"])
    engine = engines.get(lang)
    started = time.monotonic()
    text, score = predict_text(engine, record["path"])
    elapsed_ms = round((time.monotonic() - started) * 1000, 1)
    return {"lang": lang, "text": text, "score": round(score, 4),
            "elapsed_ms": elapsed_ms}


# ─── Ядро прогона (тестируется без paddle) ───


def score_records(records: list[dict], engines: dict,
                  pipeline: str) -> tuple[list[dict], list[dict]]:
    """records (уже отфильтрованные expected + непустые) -> результаты.

    Возвращает (results, invalid_blank): results — метрики по каждому
    кропу (схема как у Tesseract-тула + поля paddle), invalid_blank —
    вырезанные blank-кропы.
    """
    scored: list[dict] = []
    invalid_blank: list[dict] = []
    for record in records:
        if _is_blank(record["path"]):
            invalid_blank.append({
                "frame": record["frame"],
                "automation_id": record["automation_id"],
                "crop": record["crop"],
            })
            continue
        scored.append(record)

    if scored and len(scored) > WARMUP_CROPS:
        for record in scored[:WARMUP_CROPS]:
            recognize_record(engines, record)

    results = []
    for record in scored:
        recognized = recognize_record(engines, record)
        expected_n = _canonical_button_text(record["expected_glyph"])
        recognized_n = _canonical_button_text(recognized["text"])
        results.append({
            "frame": record["frame"],
            "scale": record["scale"],
            "automation_id": record["automation_id"],
            "expected_glyph": record["expected_glyph"],
            "ocr_text": recognized["text"],
            "language": recognized["lang"],
            "pipeline": pipeline,
            "paddle_score": recognized["score"],
            "exact_match": recognized_n == expected_n,
            "glyph_found_in_output": (
                expected_n in recognized_n and len(expected_n) >= 3
            ),
            "character_error_rate": round(
                _character_error_rate(expected_n, recognized_n), 4),
            "elapsed_ms": recognized["elapsed_ms"],
            "crop": record["crop"],
            "path": str(record["path"]),
        })
    return results, invalid_blank


def summarize(results: list[dict], invalid_blank: list[dict]) -> dict:
    """Сводка по целям и по масштабам + документ результата."""
    total = len(results)
    exact = sum(item["exact_match"] for item in results)
    found = sum(item["glyph_found_in_output"] for item in results)

    summary_by_target: dict[str, dict] = {}
    for item in results:
        stats = summary_by_target.setdefault(item["automation_id"], {
            "count": 0, "exact": 0, "found": 0,
            "cer_sum": 0.0, "ms_sum": 0.0,
        })
        stats["count"] += 1
        stats["exact"] += item["exact_match"]
        stats["found"] += item["glyph_found_in_output"]
        stats["cer_sum"] += item["character_error_rate"]
        stats["ms_sum"] += item["elapsed_ms"]
    summary_by_target = {
        aid: {
            "count": stats["count"],
            "exact_match_rate": round(stats["exact"] / stats["count"], 4),
            "glyph_found_rate": round(stats["found"] / stats["count"], 4),
            "mean_character_error_rate": round(
                stats["cer_sum"] / stats["count"], 4),
            "mean_elapsed_ms": round(stats["ms_sum"] / stats["count"], 1),
        }
        for aid, stats in sorted(summary_by_target.items())
    }

    summary_by_scale: dict[str, dict] = {}
    for item in results:
        scale = item["scale"] or "unknown"
        stats = summary_by_scale.setdefault(scale, {
            "count": 0, "exact": 0, "found": 0,
            "cer_sum": 0.0, "ms_sum": 0.0,
        })
        stats["count"] += 1
        stats["exact"] += item["exact_match"]
        stats["found"] += item["glyph_found_in_output"]
        stats["cer_sum"] += item["character_error_rate"]
        stats["ms_sum"] += item["elapsed_ms"]
    summary_by_scale = {
        scale: {
            "count": stats["count"],
            "exact_match_rate": round(stats["exact"] / stats["count"], 4),
            "glyph_found_rate": round(stats["found"] / stats["count"], 4),
            "mean_character_error_rate": round(
                stats["cer_sum"] / stats["count"], 4),
            "mean_elapsed_ms": round(stats["ms_sum"] / stats["count"], 1),
        }
        for scale, stats in sorted(summary_by_scale.items())
    }

    failures = [item for item in results if not item["exact_match"]]

    def _public(item: dict) -> dict:
        return {key: value for key, value in item.items() if key != "path"}

    return {
        "total": total,
        "exact_match_count": exact,
        "exact_match_rate": round(exact / max(1, total), 4),
        "glyph_found_count": found,
        "glyph_found_rate": round(found / max(1, total), 4),
        "mean_character_error_rate": round(
            sum(item["character_error_rate"] for item in results)
            / max(1, total), 4),
        "mean_elapsed_ms": round(
            sum(item["elapsed_ms"] for item in results) / max(1, total), 1),
        "summary_by_target": summary_by_target,
        "summary_by_scale": summary_by_scale,
        "invalid_blank": {
            "count": len(invalid_blank),
            "note": (
                "nearly-uniform crops: UIA reports the element but it "
                "is visually occluded (nav pane); excluded from scoring"
            ),
            "items": invalid_blank,
        },
        "failures": [_public(item) for item in failures],
        "results": [_public(item) for item in results],
    }


# ─── CLI ───


def tool_rev() -> str:
    """Git-хэш HEAD на момент прогона + суффикс '-dirty' при
    незакоммиченных правках: версии результатов не путаются (какой
    ревизией тула и какой моделью получены цифры)."""
    import subprocess

    try:
        head = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(Path(__file__).resolve().parents[1]),
            capture_output=True, text=True, check=True, timeout=10,
        ).stdout.strip() or "uncommitted"
        dirty = subprocess.run(
            ["git", "diff", "--quiet"],
            cwd=str(Path(__file__).resolve().parents[1]),
            capture_output=True, timeout=10,
        ).returncode != 0
        return f"{head}-dirty" if dirty else head
    except (OSError, subprocess.SubprocessError):
        return "uncommitted"


def _versions() -> dict[str, str]:
    from importlib import metadata

    versions = {}
    for package in ("paddleocr", "paddlex", "paddlepaddle"):
        try:
            versions[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            versions[package] = "not installed"
    return versions


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--targets",
        help="comma-separated automation ids (default: all expected crops)",
    )
    parser.add_argument(
        "--scale", choices=("100%", "125%"),
        help="restrict to one declared Windows scale",
    )
    parser.add_argument(
        "--limit", type=int,
        help="score only the first N matching crops (smoke runs)",
    )
    parser.add_argument(
        "--rec-only", action="store_true",
        help="disable the text detector: recognition over the whole crop",
    )
    parser.add_argument(
        "--no-cyrillic", action="store_true",
        help="skip the cyrillic engine (Cyrillic glyphs fall back to en)",
    )
    parser.add_argument(
        "--mobile", action="store_true",
        help="use PP-OCRv6 small models instead of the medium defaults",
    )
    parser.add_argument(
        "--tiny", action="store_true",
        help="use PP-OCRv6 tiny models (fastest; fewest languages)",
    )
    parser.add_argument("--output", type=Path, default=OUTPUT_DEFAULT)
    parser.add_argument("--sheet", type=Path, default=SHEET_DEFAULT)
    args = parser.parse_args()

    targets = (
        tuple(part.strip() for part in args.targets.split(",")
              if part.strip())
        if args.targets else None
    )
    records = load_records(MANIFEST, MANIFEST.parent, targets, args.scale)
    if args.limit:
        records = records[:args.limit]
    if not records:
        print("ERROR: no expected-status crops match the filters")
        return 2

    langs = ("en",) if args.no_cyrillic else ("en", "cyrillic")
    size = "tiny" if args.tiny else ("small" if args.mobile else "medium")
    engines = make_engines(langs, args.rec_only, size)
    pipeline = "rec_only" if args.rec_only else "det+rec"

    results, invalid_blank = score_records(records, engines, pipeline)
    summary = summarize(results, invalid_blank)
    failures_raw = [item for item in results if not item["exact_match"]]
    if failures_raw:
        build_failure_sheet(failures_raw, args.sheet.resolve())

    cyrillic_state = "unavailable" if engines.get("cyrillic") is None \
        else "loaded"
    actual_rec_only = (engines.get("en_actual_rec_only", False)
                       if args.rec_only else False)
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "benchmark": "PaddleOCR button crops",
        "created_at": datetime.now().astimezone().isoformat(
            timespec="seconds"),
        "filter": {"targets": targets, "scale": args.scale,
                   "limit": args.limit},
        "pipeline": pipeline,
        "models": (
            f"PP-OCRv6_{size}_det / PP-OCRv6_{size}_rec"
        ),
        "tool_rev": tool_rev(),
        "rec_only_actually_disabled_detector": actual_rec_only,
        "cyrillic_model": cyrillic_state,
        "cyrillic_error": engines.get("cyrillic_error"),
        "model_load_s": engines.get("_load_s"),
        "warmup_crops_untimed": min(WARMUP_CROPS, len(results)),
        "versions": _versions(),
        "normalization": (
            "remove whitespace, normalize minus, casefold; "
            "en engine for digits/latin, cyrillic engine for Cyrillic "
            "glyphs when available"
        ),
        **summary,
    }
    output.write_text(
        json.dumps(document, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(
        f"PaddleOCR button crops [{pipeline}]: {document['exact_match_count']}"
        f"/{document['total']} exact, "
        f"{document['glyph_found_count']}/{document['total']} glyph-found; "
        f"mean CER={document['mean_character_error_rate']:.4f}; "
        f"mean {document['mean_elapsed_ms']} ms/crop; "
        f"blank-excluded={len(invalid_blank)}; results={output}"
    )
    for aid, stats in document["summary_by_target"].items():
        print(
            f"{aid}: exact={stats['exact_match_rate']:.2f}, "
            f"found={stats['glyph_found_rate']:.2f}, "
            f"CER={stats['mean_character_error_rate']:.4f}, "
            f"{stats['mean_elapsed_ms']:.0f} ms, n={stats['count']}"
        )
    if failures_raw:
        print(f"failure sheet: {args.sheet.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
