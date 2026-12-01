"""Dump the visual finder's display view of every visible Calculator window.

Read-only diagnostic (§39.4): enumerates Calculator windows by title,
captures each, runs the production PSM-11 word pass and the calibrated
display-rect math exactly as CalculatorVisualTargetFinder.read_text does,
then saves the window image and the exact OCR crop and prints the per-mode
PSM ladder results. Explains WHY the lone display zero is unreadable in a
given window geometry (live case 2026-11-16: windowed 1136x676).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

OUT_DEFAULT = (
    Path(__file__).resolve().parents[1] / "data" / "debug_display"
)


def _set_dpi_aware() -> None:
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


def _find_calculator_windows() -> list[dict]:
    import re

    import win32gui

    found = []
    pattern = re.compile(r"(?:^|\s)(калькулятор|calculator)(?:\s|$)")

    def _collect(hwnd, _acc):
        if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
            return
        title = win32gui.GetWindowText(hwnd) or ""
        if not pattern.search(title.casefold()):
            return
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        if right <= left or bottom <= top:
            return
        found.append({
            "hwnd": hwnd,
            "title": title,
            "rect": (int(left), int(top), int(right), int(bottom)),
        })

    win32gui.EnumWindows(_collect, None)
    return found


def _rect_list(rect) -> list[int]:
    return [rect.x0, rect.y0, rect.x1, rect.y1]


def _dump_window(entry: dict, executable: str, out_dir: Path) -> None:
    from neuro.body.display_ocr import (
        DisplayOcrError,
        TesseractDisplayReader,
    )
    from neuro.body.locator import Rect
    from neuro.body.visual_locator import (
        CalculatorVisualTargetFinder,
        _capture_window,
        _read_display,
        _read_words,
    )

    rect = Rect(*entry["rect"])
    image = _capture_window(rect)
    words = _read_words(executable, image)
    stamp = datetime.now().strftime("%H%M%S")
    stem = out_dir / f"win{entry['hwnd']}_{stamp}"
    image.save(f"{stem}_window.png")

    report: dict = {
        "title": entry["title"],
        "window_rect": list(entry["rect"]),
        "image_size": list(image.size),
        "word_count": len(words),
        "words": [
            {"text": w["text"], "bbox": _rect_list(w["bbox"]),
             "conf": round(w["confidence"], 1)}
            for w in words
        ],
    }

    calibrated = CalculatorVisualTargetFinder._display_rect(image)
    word = CalculatorVisualTargetFinder._display_word(words, image)
    target_rect = CalculatorVisualTargetFinder._display_target_rect(
        image, words)
    report["calibrated_display_rect"] = _rect_list(calibrated)
    report["display_word"] = (
        {"text": word["text"], "bbox": _rect_list(word["bbox"])}
        if word else None
    )
    report["display_target_rect"] = _rect_list(target_rect)

    visible_text = word["text"] if word else ""
    normalized = visible_text.replace(" ", "")
    display_height = target_rect.y1 - target_rect.y0
    expected_width = max(
        round(display_height * 2.5),
        round(len(normalized) * display_height * 0.58 + display_height),
    )
    crop_left = max(target_rect.x0, target_rect.x1 - expected_width)
    crop = image.crop((crop_left, target_rect.y0, target_rect.x1,
                       target_rect.y1))
    crop.save(f"{stem}_display_crop.png")
    report["final_crop"] = list(crop.size)

    ladder = []
    for upscale, psm in ((3, 7), (3, 8), (6, 10)):
        scaled = crop.resize(
            (crop.width * upscale, crop.height * upscale))
        reader = TesseractDisplayReader(
            executable=executable,
            capture_region=lambda r, s=scaled: s.crop(
                (r.x0, r.y0, r.x1, r.y1)),
            page_segmentation_mode=psm,
        )
        try:
            text = reader.read(Rect(0, 0, scaled.width, scaled.height))
            ladder.append({"upscale": upscale, "psm": psm, "text": text})
        except DisplayOcrError as exc:
            ladder.append({"upscale": upscale, "psm": psm,
                           "error": str(exc)[:120]})
        finally:
            scaled.close()
    report["psm_ladder"] = ladder
    try:
        report["_read_display_result"] = _read_display(executable, crop)
    except DisplayOcrError as exc:
        report["_read_display_result"] = f"FAILED: {exc}"

    print(json.dumps(report, ensure_ascii=False, indent=1))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=OUT_DEFAULT,
        help="directory for window/crop PNG dumps")
    parser.add_argument(
        "--tesseract", help="path to tesseract.exe (auto by default)")
    args = parser.parse_args()

    _set_dpi_aware()
    from neuro.body.display_ocr import _find_tesseract

    executable = args.tesseract or _find_tesseract()
    windows = _find_calculator_windows()
    if not windows:
        print("ERROR: no visible Calculator window found",
              file=sys.stderr)
        return 2
    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    for entry in windows:
        print(f"=== {entry['title']} @ {entry['rect']}")
        try:
            _dump_window(entry, executable, out_dir)
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
    print(f"PNG dumps: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
