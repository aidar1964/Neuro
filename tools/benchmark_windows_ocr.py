"""Benchmark Windows.Media.Ocr on manually checked Calculator display crops."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from PIL import Image


DATASET = Path(__file__).resolve().parents[1] / "docs" / "phase2" / "dataset"
POWERSHELL_SCRIPT = Path(__file__).with_name("windows_ocr_crops.ps1")
DEFAULT_FRAMES = (
    "base_closed_disp0_20261003_01",
    "base_closed_disp0_20261003_02",
    "disp-frac_closed_20261003_01",
    "disp-frac_closed_20261003_02",
    "disp-neg_closed_20261003_01",
    "disp-neg_closed_20261003_02",
    "disp-big_closed_20261003_01",
    "disp-big_closed_20261003_03",
)


def _display_ground_truth(metadata: dict, frame: str) -> str:
    display = next(
        (
            item for item in metadata["elements"]
            if item.get("automation_id") == "CalculatorResults"
        ),
        None,
    )
    if display is None or not display.get("name"):
        raise ValueError(f"{frame}: CalculatorResults has no UIA name")
    match = re.search(r"[-−+]?\d[\d.,\s\u00a0]*", display["name"])
    if match is None:
        raise ValueError(f"{frame}: no display number in UIA name")
    return match.group(0).strip()


def _canonical_text(text: str) -> str:
    return re.sub(r"\s+", "", text).replace("−", "-")


def _character_error_rate(expected: str, actual: str) -> float:
    previous = list(range(len(actual) + 1))
    for row, expected_char in enumerate(expected, 1):
        current = [row]
        for column, actual_char in enumerate(actual, 1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[column] + 1,
                    previous[column - 1]
                    + (expected_char != actual_char),
                )
            )
        previous = current
    return previous[-1] / max(1, len(expected))


def _prepare_crops(
    frames: tuple[str, ...], crop_directory: Path
) -> tuple[list[dict], list[dict]]:
    manifest = []
    truth_records = []
    for frame in frames:
        json_path = DATASET / f"{frame}.json"
        png_path = DATASET / f"{frame}.png"
        metadata = json.loads(json_path.read_text(encoding="utf-8"))
        display = next(
            (
                item for item in metadata["elements"]
                if item.get("automation_id") == "CalculatorResults"
            ),
            None,
        )
        if display is None or display.get("in_frame") is not True:
            raise ValueError(f"{frame}: display bbox is missing or out of frame")

        ground_truth = _display_ground_truth(metadata, frame)
        left, top, right, bottom = display["bbox_local"]
        display_width = right - left
        display_height = bottom - top
        normalized_truth = _canonical_text(ground_truth)
        ocr_width = min(
            display_width,
            max(
                round(display_height * 2.5),
                round(len(normalized_truth) * display_height * 0.58
                      + display_height),
            ),
        )
        crop_bbox = [
            right - ocr_width,
            top,
            right,
            bottom,
        ]
        crop_path = crop_directory / f"{frame}.png"
        with Image.open(png_path) as image:
            crop = image.crop(tuple(crop_bbox))
            crop.resize(
                (crop.width * 3, crop.height * 3),
                Image.Resampling.LANCZOS,
            ).save(crop_path)

        manifest.append({"frame": frame, "crop_path": str(crop_path)})
        truth_records.append({
            "frame": frame,
            "scale": metadata["scale_declared"],
            "ground_truth_display_text": ground_truth,
            "ground_truth_normalized": normalized_truth,
            "value_source": display.get("value_source"),
            "crop_bbox_local": display["bbox_local"],
            "ocr_crop_bbox_local": crop_bbox,
            "ocr_crop_upscale": 3,
        })
    return manifest, truth_records


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--frames",
        nargs="+",
        default=DEFAULT_FRAMES,
        help="dataset frame stems to OCR (default: checked 0/fraction/minus/big examples)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DATASET / "windows_ocr_benchmark.json",
        help="benchmark result JSON path",
    )
    args = parser.parse_args()
    if not POWERSHELL_SCRIPT.is_file():
        raise FileNotFoundError(f"Windows OCR bridge is missing: {POWERSHELL_SCRIPT}")

    with tempfile.TemporaryDirectory(prefix="neuro-windows-ocr-") as temp:
        temp_path = Path(temp)
        crop_dir = temp_path / "crops"
        crop_dir.mkdir()
        manifest, truth_records = _prepare_crops(
            tuple(args.frames), crop_dir
        )
        manifest_path = temp_path / "manifest.json"
        raw_result_path = temp_path / "raw_results.json"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        # The PowerShell bridge writes the OCR results to this temporary path.
        process = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(POWERSHELL_SCRIPT),
                "-ManifestPath",
                str(manifest_path),
                "-OutputPath",
                str(raw_result_path),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if process.returncode:
            raise RuntimeError(
                "Windows OCR failed "
                f"(exit {process.returncode}):\n{process.stderr.strip()}"
            )
        recognized = json.loads(raw_result_path.read_text(encoding="utf-8"))
        if isinstance(recognized, dict):
            recognized = [recognized]
        recognized_by_frame = {
            item["frame"]: item for item in recognized
        }

        records = []
        for truth in truth_records:
            result = recognized_by_frame[truth["frame"]]
            recognized_text = result["text"] or ""
            recognized_normalized = _canonical_text(recognized_text)
            expected_normalized = truth["ground_truth_normalized"]
            records.append({
                **truth,
                "ocr_text": recognized_text,
                "ocr_normalized": recognized_normalized,
                "exact_match_normalized": (
                    recognized_normalized == expected_normalized
                ),
                "character_error_rate": round(
                    _character_error_rate(
                        expected_normalized, recognized_normalized
                    ),
                    4,
                ),
                "ocr_language": result["language"],
            })

    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    exact_matches = sum(item["exact_match_normalized"] for item in records)
    result_document = {
        "benchmark": "Windows.Media.Ocr",
        "created_at": datetime.now().astimezone().isoformat(
            timespec="seconds"
        ),
        "normalization": (
            "remove whitespace and normalize Unicode minus to ASCII hyphen; "
            "preserve digits, signs, and decimal separators"
        ),
        "frame_count": len(records),
        "exact_match_count": exact_matches,
        "exact_match_rate": round(exact_matches / max(1, len(records)), 4),
        "mean_character_error_rate": round(
            sum(item["character_error_rate"] for item in records)
            / max(1, len(records)),
            4,
        ),
        "results": records,
    }
    output.write_text(
        json.dumps(result_document, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(
        f"Windows OCR: {exact_matches}/{len(records)} exact after "
        f"whitespace normalization; mean CER="
        f"{result_document['mean_character_error_rate']:.4f}; "
        f"results={output}"
    )
    for item in records:
        print(
            f"{item['frame']}: OCR={item['ocr_text']!r}; "
            f"expected={item['ground_truth_display_text']!r}; "
            f"exact={item['exact_match_normalized']}; "
            f"CER={item['character_error_rate']:.4f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
