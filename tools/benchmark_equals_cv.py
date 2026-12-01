"""Benchmark pixel-based equals-button localization on Phase 2 captures."""
from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from PIL import Image

from neuro.body.locator import Rect
from neuro.body.visual_target import EQUALS_MIN_IOU, find_equals_buttons

DATASET = Path(__file__).resolve().parents[1] / "docs" / "phase2" / "dataset"
OUTPUT_DEFAULT = DATASET / "equals_cv_benchmark.json"


def _iou(left: Rect, right: Rect) -> float:
    x0, y0 = max(left.x0, right.x0), max(left.y0, right.y0)
    x1, y1 = min(left.x1, right.x1), min(left.y1, right.y1)
    intersection = max(0, x1 - x0) * max(0, y1 - y0)
    left_area = max(0, left.x1 - left.x0) * max(0, left.y1 - left.y0)
    right_area = max(0, right.x1 - right.x0) * max(0, right.y1 - right.y0)
    union = left_area + right_area - intersection
    return intersection / union if union else 0.0


def _target_record(metadata: dict) -> dict | None:
    for element in metadata.get("elements", []):
        if (element.get("automation_id") == "equalButton"
                and element.get("in_frame") is True
                and isinstance(element.get("bbox_local"), list)
                and len(element["bbox_local"]) == 4):
            return element
    return None


def _negative_result(metadata_path: Path, metadata: dict) -> dict:
    image_path = metadata_path.with_suffix(".png")
    if not image_path.is_file():
        raise FileNotFoundError(f"capture image is missing: {image_path}")

    screen_size = metadata.get("screen_size")
    if (not isinstance(screen_size, list) or len(screen_size) != 2
            or any(not isinstance(value, int) for value in screen_size)):
        raise ValueError(f"invalid screen_size in {metadata_path}")

    with Image.open(image_path) as image:
        if image.size != tuple(screen_size):
            raise ValueError(
                f"screen size mismatch in {metadata_path.name}: "
                f"{image.size} != {screen_size}"
            )
        start = time.perf_counter()
        detections = find_equals_buttons(image)
        elapsed_ms = (time.perf_counter() - start) * 1000

    return {
        "sample_type": "hard_negative_full_screen",
        "frame": metadata_path.stem,
        "scale": None,
        "candidate_count": len(detections),
        "false_positive_count": len(detections),
        "false_positive": bool(detections),
        "elapsed_ms": round(elapsed_ms, 2),
        "detections": [
            [detection.x0, detection.y0, detection.x1, detection.y1]
            for detection in detections
        ],
    }


def _frame_result(metadata_path: Path) -> dict | None:
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if metadata.get("sample_type") == "hard_negative_full_screen":
        return _negative_result(metadata_path, metadata)

    target = _target_record(metadata)
    if target is None:
        return None

    image_path = metadata_path.with_suffix(".png")
    if not image_path.is_file():
        raise FileNotFoundError(f"capture image is missing: {image_path}")

    window_rect = metadata.get("win_rect")
    if (not isinstance(window_rect, list) or len(window_rect) != 4
            or any(not isinstance(value, int) for value in window_rect)):
        raise ValueError(f"invalid win_rect in {metadata_path}")

    left, top, right, bottom = window_rect
    with Image.open(image_path) as source:
        if (left < 0 or top < 0 or right > source.width
                or bottom > source.height or right <= left or bottom <= top):
            raise ValueError(
                f"invalid window rect {window_rect} for {image_path.name} "
                f"with image size {source.size}"
            )
        window = source.crop(window_rect)

    target_box = target["bbox_local"]
    target_rect = Rect(
        target_box[0] - left,
        target_box[1] - top,
        target_box[2] - left,
        target_box[3] - top,
    )
    if (target_rect.x0 < 0 or target_rect.y0 < 0
            or target_rect.x1 > window.width
            or target_rect.y1 > window.height
            or target_rect.x1 <= target_rect.x0
            or target_rect.y1 <= target_rect.y0):
        raise ValueError(
            f"invalid equalButton bbox {target_box} in {metadata_path.name}"
        )

    start = time.perf_counter()
    detections = find_equals_buttons(window)
    elapsed_ms = (time.perf_counter() - start) * 1000
    best_iou = max((_iou(detection, target_rect)
                    for detection in detections), default=0.0)
    found = best_iou >= EQUALS_MIN_IOU
    return {
        "sample_type": "target",
        "frame": metadata_path.stem,
        "scale": metadata.get("scale_declared"),
        "window_rect": window_rect,
        "target_bbox": [
            target_rect.x0, target_rect.y0,
            target_rect.x1, target_rect.y1,
        ],
        "manually_verified": (
            "equalButton" in metadata.get("verified_elements", [])
        ),
        "found": found,
        "best_bbox_iou": round(best_iou, 4),
        "unmatched_candidate_count": len(detections) - int(found),
        "elapsed_ms": round(elapsed_ms, 2),
        "detections": [
            [detection.x0, detection.y0, detection.x1, detection.y1]
            for detection in detections
        ],
    }


def _summarize(results: list[dict]) -> dict:
    counts: dict[str, dict] = defaultdict(
        lambda: {
            "frames": 0,
            "detected": 0,
            "missed": 0,
            "manually_verified_frames": 0,
            "verified_detected": 0,
            "unmatched_candidate_count": 0,
            "iou_sum": 0.0,
            "elapsed_sum": 0.0,
        }
    )
    for result in results:
        scale = result["scale"] or "unknown"
        item = counts[scale]
        item["frames"] += 1
        item["detected"] += bool(result["found"])
        item["missed"] += not result["found"]
        item["manually_verified_frames"] += bool(
            result["manually_verified"])
        item["verified_detected"] += bool(
            result["manually_verified"] and result["found"])
        item["unmatched_candidate_count"] += (
            result["unmatched_candidate_count"])
        item["iou_sum"] += result["best_bbox_iou"]
        item["elapsed_sum"] += result["elapsed_ms"]

    summary = {}
    for scale, item in sorted(counts.items()):
        frames = item["frames"]
        verified = item["manually_verified_frames"]
        summary[scale] = {
            **item,
            "localization_rate": round(item["detected"] / frames, 4),
            "verified_localization_rate": (
                round(item["verified_detected"] / verified, 4)
                if verified else None
            ),
            "mean_bbox_iou": round(item["iou_sum"] / frames, 4),
            "mean_elapsed_ms": round(item["elapsed_sum"] / frames, 2),
        }
        del summary[scale]["iou_sum"]
        del summary[scale]["elapsed_sum"]
    return summary


def _summarize_hard_negatives(results: list[dict]) -> dict:
    false_positive_frames = sum(
        bool(result["false_positive"]) for result in results)
    return {
        "frames": len(results),
        "false_positive_frames": false_positive_frames,
        "false_positive_candidates": sum(
            result["false_positive_count"] for result in results),
        "false_positive_rate": (
            round(false_positive_frames / len(results), 4)
            if results else None
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT_DEFAULT)
    args = parser.parse_args()

    results = []
    hard_negative_results = []
    for metadata_path in sorted(DATASET.glob("*.json")):
        result = _frame_result(metadata_path)
        if result is not None:
            if result["sample_type"] == "hard_negative_full_screen":
                hard_negative_results.append(result)
            else:
                results.append(result)
    if not results:
        parser.error("no equalButton targets found in dataset metadata")

    verified_frames = sum(result["manually_verified"] for result in results)
    document = {
        "benchmark": "Windows Calculator equals-button pixel localization",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "detector": (
            "Windows blue-accent horizontal span plus centered double-line "
            "glyph"
        ),
        "match_iou_threshold": EQUALS_MIN_IOU,
        "reference": (
            "UIA bbox from capture metadata; only frames listed in "
            "verified_elements were manually checked."
        ),
        "scope": (
            "The Calculator window is cropped using capture metadata. "
            "This evaluates button localization inside a known window, "
            "not window discovery. All-frame rates are provisional where "
            "the equals bbox was not manually verified."
        ),
        "frame_count": len(results),
        "manually_verified_frame_count": verified_frames,
        "summary_by_scale": _summarize(results),
        "hard_negative_summary": _summarize_hard_negatives(
            hard_negative_results),
        "results": [*results, *hard_negative_results],
    }

    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Equals CV: {len(results)} frames; "
        f"{verified_frames} manually verified; report={output}"
    )
    for scale, metrics in document["summary_by_scale"].items():
        print(
            f"{scale}: {metrics['detected']}/{metrics['frames']} detected "
            f"(verified {metrics['verified_detected']}/"
            f"{metrics['manually_verified_frames']}), "
            f"missed={metrics['missed']}, "
            f"unmatched candidates={metrics['unmatched_candidate_count']}, "
            f"mean IoU={metrics['mean_bbox_iou']:.3f}, "
            f"mean={metrics['mean_elapsed_ms']:.1f} ms"
        )
    negative_summary = document["hard_negative_summary"]
    if negative_summary["frames"]:
        print(
            f"Hard negatives: {negative_summary['frames']} frames; "
            f"false-positive frames="
            f"{negative_summary['false_positive_frames']}; "
            f"candidates={negative_summary['false_positive_candidates']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
