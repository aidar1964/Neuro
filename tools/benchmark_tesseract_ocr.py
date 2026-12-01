"""Benchmark Tesseract on manually checked Calculator display crops."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
import tempfile

if __package__:
    from .benchmark_windows_ocr import (
        DATASET,
        DEFAULT_FRAMES,
        _canonical_text,
        _character_error_rate,
        _prepare_crops,
    )
else:
    from benchmark_windows_ocr import (
        DATASET,
        DEFAULT_FRAMES,
        _canonical_text,
        _character_error_rate,
        _prepare_crops,
    )


DEFAULT_TESSERACT = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")


def _find_tesseract(requested: str | None) -> str:
    if requested:
        executable = Path(requested)
        if not executable.is_file():
            raise FileNotFoundError(f"Tesseract executable not found: {requested}")
        return str(executable)
    on_path = shutil.which("tesseract")
    if on_path:
        return on_path
    if DEFAULT_TESSERACT.is_file():
        return str(DEFAULT_TESSERACT)
    raise FileNotFoundError(
        "Tesseract is not on PATH and was not found at "
        f"{DEFAULT_TESSERACT}; use --tesseract to specify it."
    )


def _recognize(executable: str, crop_path: str) -> str:
    process = subprocess.run(
        [
            executable,
            crop_path,
            "stdout",
            "--oem",
            "1",
            "--psm",
            "7",
            "-l",
            "eng",
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if process.returncode:
        raise RuntimeError(
            f"Tesseract failed for {crop_path} "
            f"(exit {process.returncode}): {process.stderr.strip()}"
        )
    return process.stdout.replace("\x0c", "").strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--frames",
        nargs="+",
        default=DEFAULT_FRAMES,
        help="dataset frame stems to OCR (default: checked 0/fraction/minus/big examples)",
    )
    parser.add_argument(
        "--tesseract",
        help="path to tesseract.exe (auto-detected by default)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DATASET / "tesseract_ocr_benchmark.json",
        help="benchmark result JSON path",
    )
    args = parser.parse_args()
    executable = _find_tesseract(args.tesseract)
    languages = subprocess.run(
        [executable, "--list-langs"],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if languages.returncode:
        raise RuntimeError(
            "Could not query Tesseract languages: "
            f"{languages.stderr.strip()}"
        )
    if "eng" not in languages.stdout.split():
        raise RuntimeError(
            "Tesseract English language data (eng) is not installed."
        )

    with tempfile.TemporaryDirectory(prefix="neuro-tesseract-ocr-") as temp:
        crop_dir = Path(temp) / "crops"
        crop_dir.mkdir()
        _, truth_records = _prepare_crops(tuple(args.frames), crop_dir)
        records = []
        for truth in truth_records:
            crop_path = crop_dir / f"{truth['frame']}.png"
            recognized_text = _recognize(executable, str(crop_path))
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
            })

    exact_matches = sum(item["exact_match_normalized"] for item in records)
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    result_document = {
        "benchmark": "Tesseract",
        "tesseract_version": subprocess.run(
            [executable, "--version"],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        ).stdout.splitlines()[0],
        "language": "eng",
        "page_segmentation_mode": 7,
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
        f"Tesseract: {exact_matches}/{len(records)} exact after "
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
