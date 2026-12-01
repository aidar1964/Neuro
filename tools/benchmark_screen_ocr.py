"""Benchmark screen-level Tesseract localization on verified Phase 2 targets.

The Calculator window is cropped using capture metadata so the benchmark
isolates OCR localization from window discovery. Only manually verified
target boxes are scored.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import subprocess
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from PIL import Image

if __package__:
    from .benchmark_button_ocr import _canonical_button_text
    from .benchmark_tesseract_ocr import _find_tesseract
    from .target_artifacts import GLYPHS
else:
    from benchmark_button_ocr import _canonical_button_text
    from benchmark_tesseract_ocr import _find_tesseract
    from target_artifacts import GLYPHS

DATASET = Path(__file__).resolve().parents[1] / "docs" / "phase2" / "dataset"
OUTPUT_DEFAULT = DATASET / "tesseract_screen_ocr_benchmark.json"


def _contains_expected(expected: str, detected: str) -> bool:
    expected_text = _canonical_button_text(expected)
    detected_text = _canonical_button_text(detected)
    return (expected_text == detected_text
            or (len(expected_text) >= 3 and expected_text in detected_text))


def _center_in_rect(box: tuple[int, int, int, int],
                    target: tuple[int, int, int, int]) -> bool:
    center_x = (box[0] + box[2]) / 2
    center_y = (box[1] + box[3]) / 2
    return (target[0] <= center_x < target[2]
            and target[1] <= center_y < target[3])


def _iou(left: tuple[int, int, int, int],
         right: tuple[int, int, int, int]) -> float:
    x0, y0 = max(left[0], right[0]), max(left[1], right[1])
    x1, y1 = min(left[2], right[2]), min(left[3], right[3])
    intersection = max(0, x1 - x0) * max(0, y1 - y0)
    left_area = max(0, left[2] - left[0]) * max(0, left[3] - left[1])
    right_area = max(0, right[2] - right[0]) * max(0, right[3] - right[1])
    union = left_area + right_area - intersection
    return intersection / union if union else 0.0


def _verified_targets(metadata: dict) -> list[dict]:
    verified = set(metadata.get("verified_elements", []))
    return [
        element
        for element in metadata.get("elements", [])
        if (element.get("automation_id") in verified
            and GLYPHS.get(element.get("automation_id")) is not None
            and element.get("in_frame") is True
            and isinstance(element.get("bbox_local"), list)
            and len(element["bbox_local"]) == 4)
    ]


def _read_tsv(executable: str, png_path: Path,
              window_rect: tuple[int, int, int, int]) -> list[dict]:
    left, top, right, bottom = window_rect
    with Image.open(png_path) as image:
        if (left < 0 or top < 0 or right > image.width
                or bottom > image.height or right <= left or bottom <= top):
            raise ValueError(
                f"invalid window rect {window_rect} for {png_path.name} "
                f"with size {image.size}"
            )
        buffer = io.BytesIO()
        image.crop(window_rect).save(buffer, format="PNG")

    process = subprocess.run(
        [
            executable, "stdin", "stdout",
            "--oem", "1", "--psm", "11", "-l", "rus+eng", "tsv",
        ],
        input=buffer.getvalue(),
        capture_output=True,
        check=False,
    )
    if process.returncode:
        details = process.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(
            f"Tesseract failed for {png_path.name} "
            f"(exit {process.returncode}): {details}"
        )

    text = process.stdout.decode("utf-8", errors="replace")
    words = []
    for row in csv.DictReader(io.StringIO(text), delimiter="\t"):
        if row.get("level") != "5" or not row.get("text", "").strip():
            continue
        x, y = int(row["left"]), int(row["top"])
        width, height = int(row["width"]), int(row["height"])
        words.append({
            "text": row["text"].strip(),
            "bbox": [x + left, y + top, x + width + left,
                     y + height + top],
            "confidence": float(row["conf"]),
        })
    return words


def _score_frame(metadata: dict, words: list[dict]) -> list[dict]:
    results = []
    for element in _verified_targets(metadata):
        aid = element["automation_id"]
        expected = GLYPHS[aid]
        target_box = tuple(element["bbox_local"])
        candidates = [
            word for word in words
            if _contains_expected(expected, word["text"])
        ]
        hits = [
            word for word in candidates
            if _center_in_rect(tuple(word["bbox"]), target_box)
        ]
        results.append({
            "automation_id": aid,
            "expected_glyph": expected,
            "bbox": list(target_box),
            "found": bool(hits),
            "false_match_count": len(candidates) - len(hits),
            "best_bbox_iou": round(
                max((_iou(tuple(word["bbox"]), target_box) for word in hits),
                    default=0.0),
                4,
            ),
            "detections": candidates,
        })
    return results


def _summarize(results: list[dict]) -> dict:
    stats: dict[tuple[str | None, str], dict] = defaultdict(
        lambda: {"count": 0, "found": 0, "false_matches": 0,
                 "iou_sum": 0.0, "elapsed_sum": 0.0}
    )
    for result in results:
        key = (result["scale"], result["automation_id"])
        item = stats[key]
        item["count"] += 1
        item["found"] += bool(result["found"])
        item["false_matches"] += result["false_match_count"]
        item["iou_sum"] += result["best_bbox_iou"]
        item["elapsed_sum"] += result["elapsed_ms"]

    return {
        f"{scale or 'unknown'}:{aid}": {
            "count": item["count"],
            "found": item["found"],
            "localization_rate": round(item["found"] / item["count"], 4),
            "false_match_count": item["false_matches"],
            "mean_bbox_iou": round(item["iou_sum"] / item["count"], 4),
            "mean_frame_ocr_elapsed_ms": round(
                item["elapsed_sum"] / item["count"], 1),
        }
        for (scale, aid), item in sorted(stats.items())
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--frames", nargs="+", type=Path,
        help="frame PNGs (default: frames with verified OCR targets)",
    )
    parser.add_argument(
        "--tesseract", help="path to tesseract.exe (auto-detected by default)")
    parser.add_argument("--output", type=Path, default=OUTPUT_DEFAULT)
    args = parser.parse_args()

    executable = _find_tesseract(args.tesseract)
    frame_paths = args.frames or [
        path for path in sorted(DATASET.glob("*.png"))
        if path.with_suffix(".json").is_file()
    ]
    results = []
    for png_path in frame_paths:
        metadata_path = png_path.with_suffix(".json")
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if not _verified_targets(metadata):
            continue
        window_rect = tuple(metadata["win_rect"])
        started = time.monotonic()
        words = _read_tsv(executable, png_path, window_rect)
        elapsed_ms = round((time.monotonic() - started) * 1000, 1)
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
        "benchmark": "Tesseract screen-level OCR localization",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "scope": (
            "Calculator window cropped from capture metadata; window "
            "discovery is not evaluated. Only manually verified target "
            "boxes are scored."
        ),
        "tesseract": "rus+eng, OEM 1, PSM 11, TSV",
        "sample_count": len(results),
        "found_count": found,
        "localization_rate": round(found / len(results), 4),
        "false_match_count": false_matches,
        "mean_bbox_iou": round(
            sum(result["best_bbox_iou"] for result in results) / len(results),
            4,
        ),
        "summary_by_scale_and_target": _summarize(results),
        "results": results,
    }
    output.write_text(
        json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Screen OCR localization: {found}/{len(results)} targets found; "
        f"false matches={false_matches}; "
        f"mean bbox IoU={document['mean_bbox_iou']:.4f}; results={output}"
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
