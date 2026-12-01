"""Manually calibrate UIA-to-image coordinates for one dataset frame.

The user chooses seven distinct, visible controls: five training anchors and
two held-out controls. The first anchor is clicked a second time to measure
click repeatability (not absolute hand accuracy). The display is excluded
because its text center is not the UIA rectangle center.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime
from pathlib import Path
from typing import Sequence

TOLERANCE_PX = 4.0
TRAIN_COUNT = 5
CONTROL_COUNT = 2
REPEAT_CLICK_COUNT = 1


class CalibrationError(ValueError):
    """The frame or manual anchor selection cannot support calibration."""


def _fit_axis(uia_values: Sequence[float],
              image_values: Sequence[float]) -> tuple[float, float, float]:
    if len(uia_values) != len(image_values) or len(uia_values) < 2:
        raise CalibrationError("at least two paired points are required")
    mean_uia = sum(uia_values) / len(uia_values)
    mean_image = sum(image_values) / len(image_values)
    denominator = sum((value - mean_uia) ** 2 for value in uia_values)
    if denominator <= 1e-12:
        raise CalibrationError("training points have no spread on an axis")
    slope = sum(
        (u - mean_uia) * (image - mean_image)
        for u, image in zip(uia_values, image_values)
    ) / denominator
    intercept = mean_image - slope * mean_uia
    max_residual = max(
        abs(slope * u + intercept - image)
        for u, image in zip(uia_values, image_values)
    )
    return slope, intercept, max_residual


def _quadrant(point: tuple[float, float],
              window: tuple[float, float, float, float]) -> tuple[int, int]:
    left, top, right, bottom = window
    center_x, center_y = (left + right) / 2, (top + bottom) / 2
    return int(point[0] >= center_x), int(point[1] >= center_y)


def _read_frame(png_path: Path) -> tuple[dict, list[dict]]:
    json_path = png_path.with_suffix(".json")
    try:
        metadata = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CalibrationError(f"could not read frame metadata: {exc}") from exc
    if not isinstance(metadata.get("elements"), list):
        raise CalibrationError("metadata has no elements list")
    if metadata.get("markup_status") != "preliminary":
        raise CalibrationError(
            "expected a dataset frame with preliminary markup_status"
        )
    if metadata.get("stability") != "pre/grab/post consistent":
        raise CalibrationError(
            "frame has no successful pre/grab/post consistency check"
        )
    screen_size = metadata.get("screen_size")
    if (not isinstance(screen_size, list) or len(screen_size) != 2
            or any(not isinstance(value, int) or value <= 0
                   for value in screen_size)):
        raise CalibrationError("metadata has no valid image dimensions")
    from PIL import Image

    try:
        with Image.open(png_path) as image:
            if image.size != tuple(screen_size):
                raise CalibrationError(
                    "PNG dimensions do not match metadata: "
                    f"{image.size} != {tuple(screen_size)}"
                )
    except OSError as exc:
        raise CalibrationError(f"could not inspect PNG dimensions: {exc}") from exc

    elements = []
    for element in metadata["elements"]:
        bounds = element.get("bbox_local")
        if (
            not element.get("automation_id")
            or not isinstance(bounds, list)
            or len(bounds) != 4
            or element.get("in_frame") is not True
            or element["automation_id"] == "CalculatorResults"
            or not element.get("name")
        ):
            continue
        left, top, right, bottom = bounds
        if not all(isinstance(value, int) for value in bounds):
            continue
        if right <= left or bottom <= top or right - left >= 200 or bottom - top >= 80:
            continue
        elements.append(element)
    unique: dict[str, dict] = {}
    for element in elements:
        unique.setdefault(element["automation_id"], element)
    if len(unique) < TRAIN_COUNT + CONTROL_COUNT:
        raise CalibrationError(
            "frame needs at least seven distinct, visible named controls; "
            f"found {len(unique)}"
        )
    return metadata, list(unique.values())


def _parse_anchor_selection(text: str, count: int) -> list[int]:
    try:
        indices = [int(part.strip()) - 1 for part in text.split(",")]
    except ValueError as exc:
        raise CalibrationError("enter comma-separated item numbers") from exc
    if len(indices) != TRAIN_COUNT + CONTROL_COUNT:
        raise CalibrationError("select exactly seven distinct item numbers")
    if len(set(indices)) != len(indices):
        raise CalibrationError("anchor selections must be distinct")
    if any(index < 0 or index >= count for index in indices):
        raise CalibrationError(f"selection must be between 1 and {count}")
    return indices


def _choose_anchors(candidates: list[dict], supplied: str | None) -> list[dict]:
    print("Available anchors:")
    for index, element in enumerate(candidates, 1):
        print(
            f"  {index:2d}. {element['automation_id']} "
            f"({element['name'][:50]!r}) bbox={element['bbox_local']}"
        )
    if supplied is None:
        supplied = input(
            "Enter 7 distinct numbers in order (5 train, then 2 control): "
        )
    indices = _parse_anchor_selection(supplied, len(candidates))
    return [candidates[index] for index in indices]


def _make_click_window(png_path: Path, anchors: list[dict]) -> list[tuple[float, float]]:
    import tkinter as tk
    from PIL import Image, ImageTk

    original = Image.open(png_path).convert("RGB")
    scale = min(1.0, 1400 / original.width, 900 / original.height)
    display_size = (
        max(1, round(original.width * scale)),
        max(1, round(original.height * scale)),
    )
    display_image = original.resize(display_size)

    root = tk.Tk()
    root.title("Coordinate calibration")
    canvas = tk.Canvas(
        root, width=display_size[0], height=display_size[1], highlightthickness=0
    )
    canvas.pack()
    photo = ImageTk.PhotoImage(display_image)
    canvas.create_image(0, 0, image=photo, anchor="nw")
    label = tk.Label(root, text="", font=("Consolas", 11))
    label.pack(fill="x")

    click_order = [*anchors, anchors[0]]
    points: list[tuple[float, float]] = []
    state = {"index": 0}

    def update_instruction() -> None:
        index = state["index"]
        element = click_order[index]
        label.config(
            text=(
                f"[{index + 1}/{len(click_order)}] click center of "
                f"{element['automation_id']} ({element['name'][:45]})"
                + (" — repeatability check" if index == len(anchors) else "")
            )
        )

    def on_click(event) -> None:
        index = state["index"]
        if index >= len(click_order):
            return
        points.append((event.x / scale, event.y / scale))
        canvas.create_oval(
            event.x - 4, event.y - 4, event.x + 4, event.y + 4,
            outline="red", width=2,
        )
        state["index"] += 1
        if state["index"] == len(click_order):
            label.config(text="Done. Close this window to calculate.")
            root.after(350, root.destroy)
        else:
            update_instruction()

    canvas.bind("<Button-1>", on_click)
    update_instruction()
    root.mainloop()
    original.close()
    return points


def _calibrate(metadata: dict, anchors: list[dict],
               clicks: list[tuple[float, float]]) -> dict:
    expected_clicks = len(anchors) + REPEAT_CLICK_COUNT
    if len(clicks) != expected_clicks:
        raise CalibrationError(
            f"expected {expected_clicks} clicks, received {len(clicks)}"
        )

    monitor = metadata.get("monitor", {})
    offset = monitor.get("offset")
    if not isinstance(offset, list) or len(offset) != 2:
        raise CalibrationError("metadata has no monitor offset")
    monitor_x, monitor_y = float(offset[0]), float(offset[1])
    win_rect = metadata.get("win_rect")
    if not isinstance(win_rect, list) or len(win_rect) != 4:
        raise CalibrationError("metadata has no valid window rectangle")
    window = (
        float(win_rect[0]) - monitor_x,
        float(win_rect[1]) - monitor_y,
        float(win_rect[2]) - monitor_x,
        float(win_rect[3]) - monitor_y,
    )
    window_width = window[2] - window[0]
    window_height = window[3] - window[1]
    if window_width <= 0 or window_height <= 0:
        raise CalibrationError("window rectangle has invalid dimensions")

    centers: list[tuple[float, float]] = []
    for element in anchors:
        left, top, right, bottom = element["bbox_local"]
        centers.append(((left + right) / 2, (top + bottom) / 2))

    train_centers = centers[:TRAIN_COUNT]
    control_centers = centers[TRAIN_COUNT:]
    train_x = [point[0] for point in train_centers]
    train_y = [point[1] for point in train_centers]
    span_x, span_y = max(train_x) - min(train_x), max(train_y) - min(train_y)
    if span_x < 0.6 * window_width or span_y < 0.6 * window_height:
        raise CalibrationError(
            "training anchors do not span 60% of the window: "
            f"X={span_x:.1f}/{window_width:.1f}, "
            f"Y={span_y:.1f}/{window_height:.1f}"
        )

    train_centroid = (
        sum(train_x) / TRAIN_COUNT,
        sum(train_y) / TRAIN_COUNT,
    )
    control_centroid = (
        sum(point[0] for point in control_centers) / CONTROL_COUNT,
        sum(point[1] for point in control_centers) / CONTROL_COUNT,
    )
    if _quadrant(train_centroid, window) == _quadrant(control_centroid, window):
        raise CalibrationError(
            "control anchors are in the same window quadrant as training "
            "anchors; select controls in another quadrant"
        )
    diagonal = math.hypot(window_width, window_height)
    if math.dist(train_centroid, control_centroid) < 0.25 * diagonal:
        raise CalibrationError(
            "control centroid is too close to training centroid; "
            "select controls from another region"
        )

    train_clicks = clicks[:TRAIN_COUNT]
    control_clicks = clicks[TRAIN_COUNT:TRAIN_COUNT + CONTROL_COUNT]
    ax, bx, train_rx = _fit_axis(
        [point[0] for point in train_centers],
        [point[0] for point in train_clicks],
    )
    ay, by, train_ry = _fit_axis(
        [point[1] for point in train_centers],
        [point[1] for point in train_clicks],
    )
    control_residuals = []
    for element, source, observed in zip(
        anchors[TRAIN_COUNT:], control_centers, control_clicks
    ):
        predicted = (ax * source[0] + bx, ay * source[1] + by)
        residual = math.dist(predicted, observed)
        control_residuals.append({
            "automation_id": element["automation_id"],
            "residual_px": round(residual, 2),
        })
    max_control = max(item["residual_px"] for item in control_residuals)

    repeatability = math.dist(clicks[0], clicks[-1])
    verdict = "A" if max_control <= TOLERANCE_PX else "B"
    point_records = []
    for index, (element, source, observed) in enumerate(
        zip(anchors, centers, train_clicks + control_clicks)
    ):
        point_records.append({
            "automation_id": element["automation_id"],
            "name": element["name"],
            "split": "train" if index < TRAIN_COUNT else "control",
            "uia_center_image_local": list(source),
            "manual_click_image_local": list(observed),
        })

    return {
        "protocol": {
            "tolerance_px": TOLERANCE_PX,
            "train_anchors": [
                element["automation_id"] for element in anchors[:TRAIN_COUNT]
            ],
            "control_anchors": [
                element["automation_id"] for element in anchors[TRAIN_COUNT:]
            ],
            "display_excluded": (
                "the manually selected text center differs from the UIA "
                "display rectangle center"
            ),
            "click_repeatability_px": round(repeatability, 2),
            "repeatability_is_absolute_accuracy": False,
        },
        "window_image_local": list(window),
        "train_span_px": {"x": round(span_x, 2), "y": round(span_y, 2)},
        "affine": {
            "x": {"a": round(ax, 6), "b": round(bx, 3),
                 "train_max_residual_px": round(train_rx, 2)},
            "y": {"a": round(ay, 6), "b": round(by, 3),
                 "train_max_residual_px": round(train_ry, 2)},
        },
        "control_residuals": control_residuals,
        "max_control_residual_px": round(max_control, 2),
        "verdict": verdict,
        "verdict_boundary": (
            "A: transform works on this frame and its held-out controls only; "
            "it does not validate future frames"
            if verdict == "A"
            else "B: diagnostics-only; coherence does not filter frames"
        ),
        "points": point_records,
    }


def _next_output_path(png_path: Path) -> Path:
    base = png_path.with_suffix("")
    candidate = base.with_name(base.name + ".calibration.json")
    index = 1
    while candidate.exists():
        candidate = base.with_name(
            f"{base.name}.calibration-{index:02d}.json"
        )
        index += 1
    return candidate


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frame", type=Path, help="dataset frame PNG")
    parser.add_argument(
        "--anchors",
        help="seven comma-separated candidate numbers (5 train, 2 control)",
    )
    args = parser.parse_args()
    png_path = args.frame.resolve()
    if png_path.suffix.casefold() != ".png" or not png_path.is_file():
        print("ERROR: frame must be an existing PNG file", file=sys.stderr)
        return 2

    try:
        metadata, candidates = _read_frame(png_path)
        anchors = _choose_anchors(candidates, args.anchors)
        clicks = _make_click_window(png_path, anchors)
        result = _calibrate(metadata, anchors, clicks)
    except (CalibrationError, OSError, ValueError) as exc:
        print(f"CALIBRATION REJECTED: {exc}", file=sys.stderr)
        return 2

    result["frame_png"] = png_path.name
    result["calibrated_at"] = datetime.now().astimezone().isoformat(
        timespec="seconds"
    )
    output = _next_output_path(png_path)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(
        f"repeatability={result['protocol']['click_repeatability_px']} px; "
        f"max control residual={result['max_control_residual_px']} px; "
        f"verdict={result['verdict']}; output={output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
