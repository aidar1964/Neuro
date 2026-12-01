"""Benchmark Calculator hamburger-icon localization on verified captures."""
from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from PIL import Image

from neuro.body.locator import Rect
from neuro.body.visual_target import find_calculator_menu_icons

DATASET = Path(__file__).resolve().parents[1] / "docs" / "phase2" / "dataset"
OUTPUT_DEFAULT = DATASET / "togglepane_icon_cv_benchmark.json"


def _target_record(metadata: dict) -> dict | None:
    verified = set(metadata.get("verified_elements", []))
    for element in metadata.get("elements", []):
        if (element.get("automation_id") == "TogglePaneButton"
                and element.get("automation_id") in verified
                and element.get("in_frame") is True
                and isinstance(element.get("bbox_local"), list)
                and len(element["bbox_local"]) == 4):
            return element
    return None


def _frame_result(metadata_path: Path) -> dict | None:
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if metadata.get("sample_type") == "hard_negative_full_screen":
        return None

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
    detections_start = time.perf_counter()
    detections = find_calculator_menu_icons(window)
    elapsed_ms = (time.perf_counter() - detections_start) * 1000
    matches = [
        detection for detection in detections
        if target_rect.x0 <= (detection.x0 + detection.x1) / 2 < target_rect.x1
        and target_rect.y0 <= (detection.y0 + detection.y1) / 2 < target_rect.y1
    ]
    found = bool(matches)
    return {
        "frame": metadata_path.stem,
        "scale": metadata.get("scale_declared"),
        "target_bbox": [
            target_rect.x0, target_rect.y0,
            target_rect.x1, target_rect.y1,
        ],
        "found": found,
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
            "unmatched_candidate_count": 0,
            "elapsed_sum": 0.0,
        }
    )
    for result in results:
        scale = result["scale"] or "unknown"
        item = counts[scale]
        item["frames"] += 1
        item["detected"] += bool(result["found"])
        item["missed"] += not result["found"]
        item["unmatched_candidate_count"] += (
            result["unmatched_candidate_count"])
        item["elapsed_sum"] += result["elapsed_ms"]
    return {
        scale: {
            **item,
            "localization_rate": round(item["detected"] / item["frames"], 4),
            "mean_elapsed_ms": round(item["elapsed_sum"] / item["frames"], 2),
        }
        for scale, item in sorted(counts.items())
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT_DEFAULT)
    args = parser.parse_args()

    results = []
    for metadata_path in sorted(DATASET.glob("*.json")):
        result = _frame_result(metadata_path)
        if result is not None:
            results.append(result)
    if not results:
        parser.error("no manually verified TogglePaneButton targets found")

    document = {
        "benchmark": "Windows Calculator hamburger icon pixel localization",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "detector": (
            "three aligned dark horizontal strokes on a light background"
        ),
        "reference": (
            "Manually verified TogglePaneButton boxes in capture metadata."
        ),
        "scope": (
            "Each image is cropped to the Calculator window using capture "
            "metadata. Detection searches only the upper-left Calculator "
            "header area. Window discovery and other applications are "
            "outside this benchmark."
        ),
        "frame_count": len(results),
        "summary_by_scale": _summarize(results),
        "results": results,
    }
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Icon CV: {len(results)} manually verified frames; report={output}")
    for scale, metrics in document["summary_by_scale"].items():
        print(
            f"{scale}: {metrics['detected']}/{metrics['frames']} detected; "
            f"missed={metrics['missed']}, "
            f"unmatched candidates={metrics['unmatched_candidate_count']}, "
            f"mean={metrics['mean_elapsed_ms']:.1f} ms"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
