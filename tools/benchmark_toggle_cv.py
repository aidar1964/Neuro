"""Evaluate blue-highlight state classification on labeled toggle crops."""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from PIL import Image

from neuro.body.locator import Rect
from neuro.body.visual_state import (
    BLUE_HIGHLIGHT_THRESHOLD,
    blue_fill_fraction,
)

DATASET = Path(__file__).resolve().parents[1] / "docs" / "phase2" / "dataset"
OUTPUT_DEFAULT = DATASET / "toggle_cv_benchmark.json"
STATE_FLAGS = {
    "trigShiftButton": ("2nd_on", "2nd_off"),
    "hypShiftButton": ("hyp_on", "hyp_off"),
}


def _samples(target: str, dataset: Path) -> list[dict]:
    if target not in STATE_FLAGS:
        raise ValueError(f"unsupported toggle target: {target}")
    on_flag, off_flag = STATE_FLAGS[target]
    crops_root = dataset / "crops"
    samples = []
    for metadata_path in sorted(dataset.glob("*.json")):
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if not isinstance(metadata.get("elements"), list):
            continue
        flags = metadata.get("flags", {})
        is_on = flags.get(on_flag)
        is_off = flags.get(off_flag)
        if bool(is_on) == bool(is_off):
            continue
        crop_path = crops_root / metadata_path.stem / f"{target}.png"
        if not crop_path.is_file():
            raise FileNotFoundError(
                f"labeled toggle crop is missing: {crop_path}")
        with Image.open(crop_path) as image:
            ratio = blue_fill_fraction(
                image, Rect(0, 0, image.width, image.height))
        samples.append({
            "frame": metadata_path.stem,
            "scale": metadata.get("scale_declared"),
            "expected_on": bool(is_on),
            "blue_fill_fraction": round(ratio, 4),
            "predicted_on": ratio >= BLUE_HIGHLIGHT_THRESHOLD,
            "crop": str(crop_path.relative_to(dataset)),
        })
    return samples


def _summary(samples: list[dict]) -> dict:
    counts: dict[str, dict] = defaultdict(
        lambda: {"samples": 0, "correct": 0, "false_positive": 0,
                 "false_negative": 0}
    )
    for sample in samples:
        scale = sample["scale"] or "unknown"
        item = counts[scale]
        item["samples"] += 1
        item["correct"] += sample["expected_on"] == sample["predicted_on"]
        item["false_positive"] += (
            not sample["expected_on"] and sample["predicted_on"])
        item["false_negative"] += (
            sample["expected_on"] and not sample["predicted_on"])
    return {
        scale: {
            **item,
            "accuracy": round(item["correct"] / item["samples"], 4),
        }
        for scale, item in sorted(counts.items())
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--targets", default="trigShiftButton,hypShiftButton",
        help="comma-separated toggle targets with labeled dataset flags",
    )
    parser.add_argument("--output", type=Path, default=OUTPUT_DEFAULT)
    args = parser.parse_args()

    targets = [target.strip() for target in args.targets.split(",")
               if target.strip()]
    results = []
    for target in targets:
        samples = _samples(target, DATASET)
        positives = sum(sample["expected_on"] for sample in samples)
        negatives = len(samples) - positives
        for sample in samples:
            results.append({"target": target, **sample})
        print(
            f"{target}: {len(samples)} labeled samples "
            f"({positives} on, {negatives} off)"
        )

    if not results:
        parser.error("no labeled toggle samples found")

    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "benchmark": "Windows blue-highlight toggle state",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "classifier": (
            "blue accent pixels / region pixels >= "
            f"{BLUE_HIGHLIGHT_THRESHOLD}"
        ),
        "scope": (
            "Classifies state inside a known target rectangle; target "
            "localization is not evaluated."
        ),
        "summary_by_target_and_scale": {},
        "results": results,
    }
    for target in targets:
        target_results = [item for item in results
                          if item["target"] == target]
        positives = sum(item["expected_on"] for item in target_results)
        negatives = len(target_results) - positives
        document["summary_by_target_and_scale"][target] = {
            "total": len(target_results),
            "positive_count": positives,
            "negative_count": negatives,
            "both_classes_present": bool(positives and negatives),
            "by_scale": _summary(target_results),
        }
    output.write_text(
        json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Toggle CV results: {output}")
    for target, summary in document["summary_by_target_and_scale"].items():
        for scale, metrics in summary["by_scale"].items():
            print(
                f"{target} {scale}: "
                f"{metrics['correct']}/{metrics['samples']} correct; "
                f"FP={metrics['false_positive']}, "
                f"FN={metrics['false_negative']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
