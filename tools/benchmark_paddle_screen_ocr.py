"""Benchmark screen-level PaddleOCR localization on verified Phase 2 targets.

Mirror of benchmark_screen_ocr.py (Tesseract baseline): the Calculator
window is cropped using capture metadata, only manually verified target
boxes are scored (contains-expected + center-in-rect, false matches,
bbox IoU). Paddle runs full det+rec — localization is exactly what the
detector is for. Both en and cyrillic engines run per frame when the
cyrillic model is available (labels are mixed Russian/English).
"""
from __future__ import annotations

import argparse
import json
import tempfile
import time
from datetime import datetime
from pathlib import Path

from PIL import Image

if __package__:
    from .benchmark_paddle_ocr import make_engines, tool_rev, _versions
    from .benchmark_screen_ocr import (
        DATASET,
        _score_frame,
        _summarize,
        _verified_targets,
    )
else:
    from benchmark_paddle_ocr import make_engines, tool_rev, _versions
    from benchmark_screen_ocr import (
        DATASET,
        _score_frame,
        _summarize,
        _verified_targets,
    )

OUTPUT_DEFAULT = DATASET / "paddle_screen_ocr_benchmark.json"


def predict_words(engine, path: Path) -> list[dict]:
    """Paddle predict -> слова с bbox (dt_polys -> min/max box)."""
    result = engine.predict(str(path))
    if not result:
        return []
    first = result[0]
    if not isinstance(first, dict):
        return []
    polys = first.get("dt_polys") or []
    texts = first.get("rec_texts") or []
    words = []
    for poly, text in zip(polys, texts):
        if not text:
            continue
        xs = [int(point[0]) for point in poly]
        ys = [int(point[1]) for point in poly]
        words.append({
            "text": str(text),
            "bbox": [min(xs), min(ys), max(xs), max(ys)],
        })
    return words


def _window_crop(png_path: Path, window_rect: tuple[int, int, int, int],
                 crop_dir: Path) -> Path:
    left, top, right, bottom = window_rect
    with Image.open(png_path) as image:
        if (left < 0 or top < 0 or right > image.width
                or bottom > image.height or right <= left or bottom <= top):
            raise ValueError(
                f"invalid window rect {window_rect} for {png_path.name} "
                f"with size {image.size}"
            )
        crop_path = crop_dir / f"{png_path.stem}_window.png"
        image.crop(window_rect).save(crop_path)
        return crop_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--frames", nargs="+", type=Path,
        help="frame PNGs (default: frames with verified OCR targets)",
    )
    parser.add_argument(
        "--no-cyrillic", action="store_true",
        help="run the en engine only (Cyrillic labels will be missed)",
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
    args = parser.parse_args()

    langs = ("en",) if args.no_cyrillic else ("en", "cyrillic")
    size = "tiny" if args.tiny else ("small" if args.mobile else "medium")
    engines = make_engines(langs, rec_only=False, size=size)
    frame_paths = args.frames or [
        path for path in sorted(DATASET.glob("*.png"))
        if path.with_suffix(".json").is_file()
    ]

    with tempfile.TemporaryDirectory(prefix="neuro-paddle-screen-") as temp:
        crop_dir = Path(temp) / "crops"
        crop_dir.mkdir()
        results = []
        for png_path in frame_paths:
            metadata_path = png_path.with_suffix(".json")
            metadata = json.loads(
                metadata_path.read_text(encoding="utf-8"))
            if not _verified_targets(metadata):
                continue
            window_rect = tuple(metadata["win_rect"])
            left, top = window_rect[0], window_rect[1]
            crop_path = _window_crop(png_path, window_rect, crop_dir)

            words = []
            started = time.monotonic()
            for lang in langs:
                engine = engines.get(lang)
                if engine is None:
                    continue
                for word in predict_words(engine, crop_path):
                    box = word["bbox"]
                    word["bbox"] = [
                        box[0] + left, box[1] + top,
                        box[2] + left, box[3] + top,
                    ]
                    words.append(word)
            elapsed_ms = round((time.monotonic() - started) * 1000, 1)
            print(f"{png_path.stem}: {len(words)} words, "
                  f"{elapsed_ms} ms", flush=True)
            for result in _score_frame(metadata, words):
                results.append({
                    "frame": png_path.stem,
                    "scale": metadata.get("scale_declared"),
                    "elapsed_ms": elapsed_ms,
                    **result,
                })

    if not results:
        parser.error("no manually verified OCR targets found in selected frames")

    found = sum(result["found"] for result in results)
    false_matches = sum(result["false_match_count"] for result in results)
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "benchmark": "PaddleOCR screen-level OCR localization",
        "created_at": datetime.now().astimezone().isoformat(
            timespec="seconds"),
        "scope": (
            "Calculator window cropped from capture metadata; window "
            "discovery is not evaluated. Only manually verified target "
            "boxes are scored."
        ),
        "pipeline": "det+rec",
        "models": (
            f"PP-OCRv6_{size}_det / PP-OCRv6_{size}_rec"
        ),
        "tool_rev": tool_rev(),
        "languages": list(langs),
        "cyrillic_model": (
            "loaded" if engines.get("cyrillic") is not None
            else "unavailable"),
        "cyrillic_error": engines.get("cyrillic_error"),
        "model_load_s": engines.get("_load_s"),
        "versions": _versions(),
        "sample_count": len(results),
        "found_count": found,
        "localization_rate": round(found / len(results), 4),
        "false_match_count": false_matches,
        "mean_bbox_iou": round(
            sum(result["best_bbox_iou"] for result in results) / len(results),
            4,
        ),
        "mean_frame_elapsed_ms": round(
            sum(result["elapsed_ms"] for result in results) / len(results),
            1,
        ),
        "summary_by_scale_and_target": _summarize(results),
        "results": results,
    }
    output.write_text(
        json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Paddle screen OCR localization: {found}/{len(results)} targets "
        f"found; false matches={false_matches}; "
        f"mean bbox IoU={document['mean_bbox_iou']:.4f}; "
        f"mean {document['mean_frame_elapsed_ms']} ms/frame; "
        f"results={output}"
    )
    for key, stats in document["summary_by_scale_and_target"].items():
        print(
            f"{key}: found={stats['found']}/{stats['count']}, "
            f"false={stats['false_match_count']}, "
            f"IoU={stats['mean_bbox_iou']:.4f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
