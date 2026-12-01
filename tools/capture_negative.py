"""Capture a read-only hard-negative frame: full screen, non-Calculator
foreground.

Extends the Phase 2 negative set for benchmark_equals_cv, which picks up
every dataset JSON with `sample_type: "hard_negative_full_screen"`
automatically. Refuses to capture while a Calculator window is in the
foreground — by definition a negative must not contain the target app.
After the grab it runs the equals detector once and prints the candidate
count, so false positives are visible at capture time.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

DATASET = Path(__file__).resolve().parents[1] / "docs" / "phase2" / "dataset"
WINDOW_TITLES = ("калькулятор", "calculator")


def _set_dpi_aware() -> str:
    import ctypes

    try:
        result = ctypes.windll.shcore.SetProcessDpiAwareness(2)
        if result in (None, 0):
            return "per-monitor-v2-requested"
        return f"SetProcessDpiAwareness returned {result}"
    except Exception as exc:
        return f"SetProcessDpiAwareness failed: {exc}"


def _foreground_info() -> dict:
    import win32gui

    hwnd = win32gui.GetForegroundWindow()
    if not hwnd:
        raise RuntimeError("there is no foreground window")
    title = win32gui.GetWindowText(hwnd) or ""
    if any(name in title.casefold() for name in WINDOW_TITLES):
        raise RuntimeError(
            f"foreground is a Calculator window ({title!r}); "
            "a hard negative must not contain the target app"
        )
    process = ""
    try:
        import win32process
        import psutil

        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        process = psutil.Process(pid).name()
    except Exception:
        pass
    return {"hwnd": hwnd, "title": title, "process": process}


def _capture_screen() -> "object":
    import mss

    with mss.MSS() as capture:
        monitor = capture.monitors[0]
        raw = capture.grab({
            "left": monitor["left"],
            "top": monitor["top"],
            "width": monitor["width"],
            "height": monitor["height"],
        })
    from PIL import Image

    return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")


def _detect_equals(image) -> list[list[int]]:
    from neuro.body.visual_target import find_equals_buttons

    return [
        [rect.x0, rect.y0, rect.x1, rect.y1]
        for rect in find_equals_buttons(image)
    ]


def _next_stem() -> str:
    day = datetime.now().strftime("%Y%m%d")
    suffix = 1
    while (DATASET / f"hard-negative-live_{day}_{suffix:02d}.png").exists():
        suffix += 1
    return f"hard-negative-live_{day}_{suffix:02d}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ground-truth",
        help="short note on the foreground app, e.g. 'messenger window'",
    )
    args = parser.parse_args()

    _set_dpi_aware()
    print("Capturing a hard negative in 3 seconds; put the NON-Calculator "
          "window in the foreground.")
    time.sleep(3)
    try:
        info = _foreground_info()
        image = _capture_screen()
        detections = _detect_equals(image)
    except Exception as exc:
        print(f"CAPTURE REJECTED: {exc}", file=sys.stderr)
        return 2

    stem = _next_stem()
    png_path = DATASET / f"{stem}.png"
    json_path = DATASET / f"{stem}.json"
    metadata = {
        "frame": stem,
        "captured_at": datetime.now().astimezone().isoformat(
            timespec="seconds"),
        "sample_type": "hard_negative_full_screen",
        "ground_truth": args.ground_truth or info["title"],
        "foreground_is_calculator": False,
        "foreground_title": info["title"],
        "foreground_process": info["process"],
        "screen_size": list(image.size),
        "detector": "find_equals_buttons",
        "detections": detections,
        "notes": "captured by tools/capture_negative.py (read-only)",
    }
    png_tmp = DATASET / f".{stem}.png.tmp"
    json_tmp = DATASET / f".{stem}.json.tmp"
    try:
        image.save(png_tmp, format="PNG")
        json_tmp.write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2),
            encoding="utf-8")
        png_tmp.replace(png_path)
        json_tmp.replace(json_path)
    except Exception:
        for path in (png_tmp, json_tmp, png_path):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    status = "OK: 0 candidates" if not detections else (
        f"WARNING: {len(detections)} false-positive candidates: "
        f"{detections}")
    print(f"{status}; saved {png_path.name} + {json_path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
