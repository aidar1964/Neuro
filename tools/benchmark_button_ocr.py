"""Benchmark Tesseract on the Phase 2 button crops from target_artifacts.

Reads crops/manifest.json, recognizes every crop whose glyph_status is
"expected" with the per-target language (rus for Cyrillic glyphs, eng
otherwise) and compares against the expected glyph. Produces a result
JSON plus a review sheet of failures for manual inspection.

Locating text inside full frames is NOT benchmarked here — this run
scores recognition of already-localized crops only (§30 Phase 2 step 3).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

if __package__:
    from .benchmark_tesseract_ocr import _find_tesseract
else:
    from benchmark_tesseract_ocr import _find_tesseract

DATASET = Path(__file__).resolve().parents[1] / "docs" / "phase2" / "dataset"
MANIFEST = DATASET / "crops" / "manifest.json"
OUTPUT_DEFAULT = DATASET / "tesseract_button_benchmark.json"
SHEET_DEFAULT = DATASET / "tesseract_button_failures.png"

MAX_SHEET_FAILURES = 60


def _canonical_button_text(text: str) -> str:
    return re.sub(r"\s+", "", text).replace("−", "-").casefold()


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
    if not expected:
        return 0.0 if not actual else 1.0
    return previous[-1] / len(expected)


def _recognize(executable: str, crop_path: Path, language: str,
               single_char: bool) -> str:
    process = subprocess.run(
        [
            executable,
            str(crop_path),
            "stdout",
            "--oem",
            "1",
            "--psm",
            "10" if single_char else "7",
            "-l",
            language,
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


def _is_blank(crop_path: Path, contrast_limit: int = 32) -> bool:
    """True when the crop has near-zero luminance contrast: it cannot
    contain any glyph.

    Happens when UIA still reports the element but the nav pane visually
    occludes it (dataset nav-open / panel-open frames). Contrast (not
    dominant-color share) is the discriminator: large flat buttons keep
    a small glyph on a uniform fill with a wide luminance range.
    """
    from PIL import Image

    with Image.open(crop_path) as image:
        minimum, maximum = image.convert("L").getextrema()
    return maximum - minimum <= contrast_limit


def _is_cyrillic(text: str) -> bool:
    return any("CYRILLIC" in __import__("unicodedata").name(ch, "")
               for ch in text)


def load_records(manifest_path: Path, crops_root: Path,
                 targets: tuple[str, ...] | None,
                 scale: str | None) -> list[dict]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    records = []
    for frame in manifest["frames"]:
        if scale is not None and frame.get("scale_declared") != scale:
            continue
        for crop in frame["crops"]:
            if crop["glyph_status"] != "expected":
                continue
            if targets and crop["automation_id"] not in targets:
                continue
            records.append({**crop, "frame": frame["frame"],
                            "scale": frame.get("scale_declared"),
                            "path": crops_root / crop["crop"]})
    return records


def build_failure_sheet(failures: list[dict], sheet_path: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    shown = failures[:MAX_SHEET_FAILURES]
    font = _font(18)
    cell_h, cell_w = 120, 420
    columns = 4
    rows = (len(shown) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * cell_w, rows * cell_h),
                      (255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    for index, failure in enumerate(shown):
        x = (index % columns) * cell_w
        y = (index // columns) * cell_h
        try:
            crop = Image.open(failure["path"]).convert("RGB")
            crop.thumbnail((cell_w - 20, 70))
            sheet.paste(crop, (x + 10, y + 8))
        except OSError:
            pass
        draw.text(
            (x + 10, y + 84),
            f"{failure['automation_id']} exp={failure['expected_glyph']!r}",
            font=font, fill=(180, 0, 0),
        )
        draw.text(
            (x + 10, y + 102),
            f"got={failure['ocr_text']!r}",
            font=font, fill=(0, 0, 0),
        )
        draw.rectangle(
            (x, y, x + cell_w - 2, y + cell_h - 2),
            outline=(220, 220, 220),
        )
    sheet.save(sheet_path)


def _font(size: int):
    from PIL import ImageFont

    try:
        return ImageFont.truetype("consola.ttf", size)
    except OSError:
        return ImageFont.load_default()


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
        "--tesseract", help="path to tesseract.exe (auto-detected by default)")
    parser.add_argument("--output", type=Path, default=OUTPUT_DEFAULT)
    parser.add_argument("--sheet", type=Path, default=SHEET_DEFAULT)
    args = parser.parse_args()

    executable = _find_tesseract(args.tesseract)
    targets = (
        tuple(part.strip() for part in args.targets.split(",")
              if part.strip())
        if args.targets else None
    )
    records = load_records(MANIFEST, MANIFEST.parent, targets, args.scale)
    if not records:
        print("ERROR: no expected-status crops match the filters",
              file=__import__("sys").stderr)
        return 2

    invalid_blank = []
    scored = []
    for record in records:
        if _is_blank(record["path"]):
            invalid_blank.append({
                "frame": record["frame"],
                "automation_id": record["automation_id"],
                "crop": record["crop"],
            })
            continue
        scored.append(record)
    if not scored:
        print("ERROR: every matching crop is blank",
              file=__import__("sys").stderr)
        return 2

    results = []
    for record in scored:
        language = "rus" if _is_cyrillic(record["expected_glyph"]) else "eng"
        single_char = len(_canonical_button_text(record["expected_glyph"])) == 1
        started = time.monotonic()
        recognized = _recognize(executable, record["path"], language,
                                single_char)
        elapsed_ms = round((time.monotonic() - started) * 1000, 1)
        expected_n = _canonical_button_text(record["expected_glyph"])
        recognized_n = _canonical_button_text(recognized)
        results.append({
            "frame": record["frame"],
            "scale": record["scale"],
            "automation_id": record["automation_id"],
            "expected_glyph": record["expected_glyph"],
            "ocr_text": recognized,
            "language": language,
            "psm": 10 if single_char else 7,
            "exact_match": recognized_n == expected_n,
            "glyph_found_in_output": (
                expected_n in recognized_n and len(expected_n) >= 3
            ),
            "character_error_rate": round(
                _character_error_rate(expected_n, recognized_n), 4),
            "elapsed_ms": elapsed_ms,
            "crop": record["crop"],
            "path": str(record["path"]),
        })

    total = len(results)
    exact = sum(item["exact_match"] for item in results)
    found = sum(item["glyph_found_in_output"] for item in results)

    summary_by_target: dict[str, dict] = {}
    for item in results:
        aid = item["automation_id"]
        stats = summary_by_target.setdefault(aid, {
            "count": 0, "exact": 0, "found": 0,
            "cer_sum": 0.0, "ms_sum": 0.0,
        })
        stats["count"] += 1
        stats["exact"] += item["exact_match"]
        stats["found"] += item["glyph_found_in_output"]
        stats["cer_sum"] += item["character_error_rate"]
        stats["ms_sum"] += item["elapsed_ms"]
    summary = {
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
    if failures:
        build_failure_sheet(failures, args.sheet.resolve())

    def _public(item: dict) -> dict:
        return {key: value for key, value in item.items() if key != "path"}

    output = args.output.resolve()
    output.write_text(
        json.dumps({
            "benchmark": "Tesseract button crops",
            "created_at": datetime.now().astimezone().isoformat(
                timespec="seconds"),
            "filter": {"targets": targets, "scale": args.scale},
            "normalization": (
                "remove whitespace, normalize minus, casefold; "
                "language per target (rus for Cyrillic, eng otherwise); "
                "PSM 10 for single-char glyphs, PSM 7 otherwise"
            ),
            "total": total,
            "exact_match_count": exact,
            "exact_match_rate": round(exact / max(1, total), 4),
            "glyph_found_count": found,
            "glyph_found_rate": round(found / max(1, total), 4),
            "mean_character_error_rate": round(
                sum(item["character_error_rate"] for item in results)
                / max(1, total), 4),
            "mean_elapsed_ms": round(
                sum(item["elapsed_ms"] for item in results) / max(1, total),
                1),
            "summary_by_target": summary,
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
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(
        f"Tesseract button crops: {exact}/{total} exact, "
        f"{found}/{total} glyph-found; "
        f"mean CER={sum(item['character_error_rate'] for item in results) / max(1, total):.4f}; "
        f"failures={len(failures)}; blank-excluded={len(invalid_blank)}; "
        f"results={output}"
    )
    for aid, stats in sorted(summary.items()):
        print(
            f"{aid}: exact={stats['exact_match_rate']:.2f}, "
            f"found={stats['glyph_found_rate']:.2f}, "
            f"CER={stats['mean_character_error_rate']:.4f}, "
            f"{stats['mean_elapsed_ms']:.0f} ms, n={stats['count']}"
        )
    if failures:
        print(f"failure sheet: {args.sheet.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
