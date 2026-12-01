"""Capture a calculator screenshot together with UIA markup for Phase 2.

The screenshot and UIA tree are sampled back-to-back, not atomically. A
pre/grab/post comparison rejects observable state changes, but cannot rule
out a change that occurs and is reverted between samples. UIA coordinates
are kept in screen space and also translated to monitor-local image space;
the latter mapping remains preliminary until manually calibrated.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

OUT = Path(__file__).resolve().parents[1] / "docs" / "phase2" / "dataset"

AID_DISPLAY = "CalculatorResults"
AID_NAV = "TogglePaneButton"
AID_SCIENTIFIC = "Scientific"
AID_TRIG = "trigButton"
AID_TRIG_FLYOUT = "Trigflyout"
AID_2ND = "trigShiftButton"
AID_HYP = "hypShiftButton"
AID_ANGLE = "degButton"
BASE_REQUIRED = {AID_DISPLAY, AID_TRIG}


class CaptureError(RuntimeError):
    """A requested dataset frame could not be captured with valid metadata."""


def _rect_tuple(rect: Any) -> tuple[int, int, int, int]:
    return (
        int(rect.left),
        int(rect.top),
        int(rect.right),
        int(rect.bottom),
    )


def _norm(value: str) -> str:
    return re.sub(r"\s+", "", value.strip()).replace(",", ".")


def _read_display_value(
    element: Any, mod: Any
) -> tuple[str | None, str | None, str | None]:
    pattern_error = "ValuePattern unavailable"
    try:
        pattern = element.GetCurrentPattern(mod.UIA_ValuePatternId)
        value = pattern.QueryInterface(
            mod.IUIAutomationValuePattern
        ).CurrentValue
        if value is not None:
            return str(value), "ValuePattern", None
    except Exception as exc:
        pattern_error = f"ValuePattern read failed: {exc}"

    try:
        name = str(element.CurrentName or "")
    except Exception as exc:
        return None, None, (
            f"{pattern_error}; CurrentName read failed: {exc}"
        )

    match = re.search(r"[-−+]?\d[\d.,\s\u00a0]*", name)
    if match:
        display_value = re.sub(r"\s+", "", match.group(0)).replace("−", "-")
        prefix = name[:match.start()].casefold()
        if (
            not display_value.startswith("-")
            and re.search(r"(?:минус|minus|negative)\s*$", prefix)
        ):
            display_value = f"-{display_value.lstrip('+')}"
        return display_value, "CurrentName numeric fallback", None
    return None, None, f"{pattern_error}; CurrentName has no number: {name!r}"


def _read_toggle(element: Any, mod: Any) -> tuple[int | None, str | None]:
    try:
        pattern = element.GetCurrentPattern(mod.UIA_TogglePatternId)
        if pattern is None:
            return None, "TogglePattern unavailable"
        state = int(pattern.QueryInterface(
            mod.IUIAutomationTogglePattern
        ).CurrentToggleState)
        return state, None
    except Exception as exc:
        return None, f"TogglePattern read failed: {exc}"


def _dump_window(
    uia: Any, mod: Any, scope: Any
) -> tuple[list[dict], int, list[str]]:
    started = time.monotonic()
    try:
        elements = scope.FindAll(
            mod.TreeScope_Descendants, uia.CreateTrueCondition()
        )
    except Exception as exc:
        raise CaptureError(f"UIA descendant enumeration failed: {exc}") from exc

    items: list[dict] = []
    errors: list[str] = []
    for index in range(elements.Length):
        try:
            element = elements.GetElement(index)
            aid = element.CurrentAutomationId or ""
            name = element.CurrentName or ""
            bounds = _rect_tuple(element.CurrentBoundingRectangle)
        except Exception as exc:
            errors.append(f"element[{index}] properties unavailable: {exc}")
            continue

        left, top, right, bottom = bounds
        if right <= left or bottom <= top:
            errors.append(f"element[{index}] has empty bounds: {bounds}")
            continue

        item: dict[str, Any] = {
            "automation_id": aid,
            "name": name,
            "bbox": [left, top, right, bottom],
        }
        toggle_state, toggle_error = _read_toggle(element, mod)
        if toggle_state is not None:
            item["toggle_state"] = toggle_state
        if aid in (AID_2ND, AID_HYP) and toggle_error:
            item["toggle_error"] = toggle_error

        if aid == AID_DISPLAY:
            value, value_source, value_error = _read_display_value(element, mod)
            if value is not None:
                item["value"] = value
                item["value_source"] = value_source
            else:
                item["value_error"] = value_error
        items.append(item)

    elapsed_ms = round((time.monotonic() - started) * 1000, 2)
    return items, elapsed_ms, errors


def _by_aid(elements: list[dict], aid: str) -> dict | None:
    return next((item for item in elements
                 if item["automation_id"] == aid), None)


def _required_aids(args: argparse.Namespace) -> set[str]:
    required = set(BASE_REQUIRED)
    required.add(AID_NAV)
    if args.panel_open:
        required.add(AID_SCIENTIFIC)
    if args.flyout_open:
        required.add(AID_TRIG_FLYOUT)
    if args.second_on:
        required.add(AID_2ND)
    if args.second_off:
        required.add(AID_2ND)
    if args.hyp_on:
        required.add(AID_HYP)
    if args.hyp_off:
        required.add(AID_HYP)
    return required


def _validate(elements: list[dict], args) -> list[str]:
    problems: list[str] = []
    if args.min_elements and len(elements) < args.min_elements:
        problems.append(
            f"element count {len(elements)} is below --min-elements "
            f"{args.min_elements}"
        )

    aids = {item["automation_id"] for item in elements}
    for aid in sorted(_required_aids(args) - aids):
        problems.append(f"required target missing: {aid}")

    if args.second_on:
        element = _by_aid(elements, AID_2ND)
        if element and element.get("toggle_state") != 1:
            problems.append(
                f"--2nd-on expected ToggleState=1, got "
                f"{element.get('toggle_state')!r} "
                f"({element.get('toggle_error', 'state unavailable')})"
            )
    if args.second_off:
        element = _by_aid(elements, AID_2ND)
        if element is None:
            problems.append("--2nd-off: trigShiftButton is missing")
        elif element.get("toggle_state") != 0:
            problems.append(
                f"--2nd-off expected ToggleState=0, got "
                f"{element.get('toggle_state')!r} "
                f"({element.get('toggle_error', 'state unavailable')})"
            )
    if args.hyp_off:
        element = _by_aid(elements, AID_HYP)
        if element is None:
            problems.append("--hyp-off: hypShiftButton is missing")
        elif element.get("toggle_state") != 0:
            problems.append(
                f"--hyp-off expected ToggleState=0, got "
                f"{element.get('toggle_state')!r} "
                f"({element.get('toggle_error', 'state unavailable')})"
            )
    if args.hyp_on:
        element = _by_aid(elements, AID_HYP)
        if element and element.get("toggle_state") != 1:
            problems.append(
                f"--hyp-on expected ToggleState=1, got "
                f"{element.get('toggle_state')!r} "
                f"({element.get('toggle_error', 'state unavailable')})"
            )

    if args.rad_on:
        names = [
            item["name"] for item in elements
            if item["name"]
            and ("радиан" in item["name"].casefold()
                 or "градус" in item["name"].casefold()
                 or "radian" in item["name"].casefold()
                 or "degree" in item["name"].casefold())
        ]
        args.angle_unit_uia_name = names[0] if names else ""
        if not names:
            problems.append(
                "--rad-on requested, but UIA exposes no angle-unit name"
            )
    else:
        angle = _by_aid(elements, AID_ANGLE)
        args.angle_unit_uia_name = angle["name"] if angle else ""

    if args.disp_value is not None:
        display = _by_aid(elements, AID_DISPLAY)
        if display is None:
            problems.append("--disp-value requested, but display target is missing")
        elif "value" not in display:
            problems.append(
                "--disp-value requested, but ValuePattern did not return a value "
                f"({display.get('value_error', 'unknown error')})"
            )
        elif _norm(display["value"]) != _norm(args.disp_value):
            problems.append(
                f"display value mismatch: observed {display['value']!r}, "
                f"expected {args.disp_value!r}"
            )
    return problems


def _state_signature(elements: list[dict]) -> list[tuple]:
    return [
        (
            item["automation_id"],
            item["name"],
            tuple(item["bbox"]),
            item.get("toggle_state"),
            item.get("value"),
            item.get("value_source"),
            item.get("toggle_error"),
            item.get("value_error"),
        )
        for item in elements
    ]


def _snapshot_state(
    elements: list[dict], dump_errors: list[str], scope: Any, hwnd: int
) -> dict:
    import win32gui

    try:
        uia_window_rect = _rect_tuple(scope.CurrentBoundingRectangle)
        win_rect = tuple(int(v) for v in win32gui.GetWindowRect(hwnd))
        foreground = int(win32gui.GetForegroundWindow())
    except Exception as exc:
        raise CaptureError(f"could not read window state: {exc}") from exc
    display = _by_aid(elements, AID_DISPLAY)
    return {
        "foreground": foreground,
        "win_rect": win_rect,
        "uia_window_rect": uia_window_rect,
        "elements": _state_signature(elements),
        "dump_errors": tuple(dump_errors),
        "display_value": display.get("value") if display else None,
    }


def _state_differences(before: dict, after: dict) -> list[str]:
    differences = []
    if before["foreground"] != after["foreground"]:
        differences.append("foreground window changed")
    if before["win_rect"] != after["win_rect"]:
        differences.append("Win32 window rectangle changed")
    if before["uia_window_rect"] != after["uia_window_rect"]:
        differences.append("UIA window rectangle changed")
    if before["elements"] != after["elements"]:
        differences.append("UIA element state changed")
    if before["dump_errors"] != after["dump_errors"]:
        differences.append("UIA element-read errors changed")
    return differences


def _monitor_for_window(win_rect: tuple[int, int, int, int]) -> dict:
    import win32api
    import win32con

    left, top, right, bottom = win_rect
    center = ((left + right) // 2, (top + bottom) // 2)
    monitor = win32api.MonitorFromPoint(
        center, win32con.MONITOR_DEFAULTTONEAREST
    )
    info = win32api.GetMonitorInfo(monitor)
    monitor_rect = tuple(int(v) for v in info["Monitor"])
    mon_left, mon_top, mon_right, mon_bottom = monitor_rect
    if not (
        mon_left <= left < right <= mon_right
        and mon_top <= top < bottom <= mon_bottom
    ):
        raise CaptureError(
            "calculator window is not fully contained on one monitor: "
            f"window={win_rect}, monitor={monitor_rect}"
        )
    return {
        "offset": [mon_left, mon_top],
        "width": mon_right - mon_left,
        "height": mon_bottom - mon_top,
        "rect": list(monitor_rect),
    }


def _capture_image(monitor: dict):
    import mss

    with mss.MSS() as sct:
        raw = sct.grab({
            "left": monitor["offset"][0],
            "top": monitor["offset"][1],
            "width": monitor["width"],
            "height": monitor["height"],
        })
    if (raw.width, raw.height) != (monitor["width"], monitor["height"]):
        raise CaptureError(
            "captured image dimensions do not match monitor bounds: "
            f"image={raw.width}x{raw.height}, monitor="
            f"{monitor['width']}x{monitor['height']}"
        )
    from PIL import Image

    return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")


def _capture(args: argparse.Namespace) -> dict:
    import ctypes
    import win32gui

    from neuro.body.uia_locator import _engine

    uia, mod = _engine()
    hwnd = int(win32gui.GetForegroundWindow())
    if not hwnd:
        raise CaptureError("there is no foreground window")
    title = win32gui.GetWindowText(hwnd) or ""
    if "калькулятор" not in title.casefold():
        raise CaptureError(f"foreground is not Calculator: {title!r}")

    try:
        scope = uia.ElementFromHandle(hwnd)
        if scope is None:
            raise CaptureError(f"UIA returned no element for HWND {hwnd}")
    except CaptureError:
        raise
    except Exception as exc:
        raise CaptureError(f"UIA could not bind foreground HWND: {exc}") from exc

    win_rect = tuple(int(v) for v in win32gui.GetWindowRect(hwnd))
    monitor = _monitor_for_window(win_rect)
    uia_window_rect = _rect_tuple(scope.CurrentBoundingRectangle)
    frame_observation = {
        "uia_window_rect": list(uia_window_rect),
        "win32_window_rect": list(win_rect),
        "equal": uia_window_rect == win_rect,
    }

    elements_pre, dump_pre_ms, dump_errors_pre = _dump_window(uia, mod, scope)
    dump_pre_completed_at = time.monotonic()
    state_pre = _snapshot_state(elements_pre, dump_errors_pre, scope, hwnd)
    if state_pre["foreground"] != hwnd:
        raise CaptureError("foreground changed before pre-capture dump")
    problems = _validate(elements_pre, args)
    if problems:
        raise CaptureError("frame rejected by state gate: " + "; ".join(problems))

    capture_after_dump_pre_ms = round(
        (time.monotonic() - dump_pre_completed_at) * 1000, 2
    )
    grab_started = time.monotonic()
    image = _capture_image(monitor)
    grab_ms = round((time.monotonic() - grab_started) * 1000, 2)

    elements_post, dump_post_ms, dump_errors_post = _dump_window(uia, mod, scope)
    state_post = _snapshot_state(elements_post, dump_errors_post, scope, hwnd)
    differences = _state_differences(state_pre, state_post)
    if differences:
        raise CaptureError(
            "pre/grab/post consistency check failed: "
            + "; ".join(differences)
        )

    monitor_left, monitor_top = monitor["offset"]
    out_of_frame: list[str] = []
    required_aids = _required_aids(args)
    for item in elements_pre:
        left, top, right, bottom = item["bbox"]
        local = [
            left - monitor_left,
            top - monitor_top,
            right - monitor_left,
            bottom - monitor_top,
        ]
        item["bbox_local"] = local
        item["in_frame"] = (
            0 <= local[0] < local[2] <= image.width
            and 0 <= local[1] < local[3] <= image.height
        )
        if not item["in_frame"]:
            out_of_frame.append(item["automation_id"] or item["name"] or "?")
            if item["automation_id"] in required_aids:
                raise CaptureError(
                    "required target is outside the captured image: "
                    f"{item['automation_id']}"
                )

    try:
        user32 = ctypes.windll.user32
        get_dpi = user32.GetDpiForWindow
        get_dpi.argtypes = [ctypes.c_void_p]
        get_dpi.restype = ctypes.c_uint
        dpi = int(get_dpi(ctypes.c_void_p(hwnd)))
        dpi_error = None
    except Exception as exc:
        dpi = None
        dpi_error = str(exc)

    expected_dpi = round(96 * args.scale / 100)
    return {
        "image": image,
        "hwnd": hwnd,
        "title": title,
        "win_rect": list(win_rect),
        "uia_window_rect": list(uia_window_rect),
        "frame_observation": frame_observation,
        "monitor": monitor,
        "elements": elements_pre,
        "dump_errors_pre": dump_errors_pre,
        "dump_errors_post": dump_errors_post,
        "out_of_frame_elements": out_of_frame,
        "dpi_measured": dpi,
        "dpi_error": dpi_error,
        "scale_declared": f"{args.scale}%",
        "scale_match": (
            None if dpi is None else dpi == expected_dpi
        ),
        "angle_unit_uia_name": args.angle_unit_uia_name,
        "stability": "pre/grab/post consistent",
        "timing_ms": {
            "dump_pre": dump_pre_ms,
            "capture_after_dump_pre": capture_after_dump_pre_ms,
            "grab": grab_ms,
            "dump_post": dump_post_ms,
        },
    }


def _safe_frame_name(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", name):
        raise CaptureError(
            "frame name must be 1-80 ASCII letters, digits, '.', '_' or '-'"
        )
    return name


def _next_stem(name: str, day: str) -> str:
    base = f"{name}_{day}"
    suffix = 1
    while (
        (OUT / f"{base}_{suffix:02d}.png").exists()
        or (OUT / f"{base}_{suffix:02d}.json").exists()
    ):
        suffix += 1
    return f"{base}_{suffix:02d}"


def _write_capture(data: dict, args: argparse.Namespace) -> tuple[Path, Path]:
    OUT.mkdir(parents=True, exist_ok=True)
    stem = _next_stem(args.name, datetime.now().strftime("%Y%m%d"))
    png_path = OUT / f"{stem}.png"
    json_path = OUT / f"{stem}.json"
    png_tmp = OUT / f".{stem}.png.tmp"
    json_tmp = OUT / f".{stem}.json.tmp"

    metadata = {
        "frame": args.name,
        "captured_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "window": {"hwnd": data["hwnd"], "title": data["title"]},
        "win_rect": data["win_rect"],
        "screen_size": list(data["image"].size),
        "monitor": data["monitor"],
        "uia_window_rect": data["uia_window_rect"],
        "frame_observation": data["frame_observation"],
        "dpi_measured": data["dpi_measured"],
        "dpi_error": data["dpi_error"],
        "dpi_awareness": data["dpi_awareness"],
        "scale_declared": data["scale_declared"],
        "scale_match": data["scale_match"],
        "stability": data["stability"],
        "timing_ms": data["timing_ms"],
        "dump_errors": {
            "pre": data["dump_errors_pre"],
            "post": data["dump_errors_post"],
        },
        "flags": {
            "panel_open": args.panel_open,
            "flyout_open": args.flyout_open,
            "2nd_on": args.second_on,
            "2nd_off": args.second_off,
            "hyp_on": args.hyp_on,
            "hyp_off": args.hyp_off,
            "rad_on": args.rad_on,
            "disp_value": args.disp_value,
            "scale_declared": data["scale_declared"],
        },
        "angle_unit_uia_name": data["angle_unit_uia_name"],
        "elements": data["elements"],
        "out_of_frame_elements": data["out_of_frame_elements"],
        "markup_status": "preliminary",
        "verified_elements": [],
        "notes": "",
        "coordinate_mapping": (
            "UIA screen coordinates translated by monitor offset; "
            "not yet manually calibrated"
        ),
    }

    try:
        data["image"].save(png_tmp, format="PNG")
        json_tmp.write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        png_tmp.replace(png_path)
        json_tmp.replace(json_path)
    except Exception:
        for path in (png_tmp, json_tmp, png_path):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    return png_path, json_path


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="short frame label, e.g. nav-open-disp0")
    parser.add_argument("--panel-open", action="store_true")
    parser.add_argument("--flyout-open", action="store_true")
    parser.add_argument("--2nd-on", dest="second_on", action="store_true")
    parser.add_argument("--2nd-off", dest="second_off", action="store_true")
    parser.add_argument("--hyp-on", action="store_true")
    parser.add_argument("--hyp-off", action="store_true")
    parser.add_argument("--rad-on", action="store_true")
    parser.add_argument("--disp-value")
    parser.add_argument("--scale", type=int, required=True, choices=(100, 125, 150))
    parser.add_argument(
        "--min-elements",
        type=int,
        default=0,
        help="optional general sanity threshold; default disables this heuristic",
    )
    args = parser.parse_args()
    try:
        args.name = _safe_frame_name(args.name)
        if args.min_elements < 0:
            raise CaptureError("--min-elements cannot be negative")
        if args.second_on and args.second_off:
            raise CaptureError("--2nd-on and --2nd-off cannot be used together")
        if args.hyp_on and args.hyp_off:
            raise CaptureError("--hyp-on and --hyp-off cannot be used together")
    except CaptureError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    import ctypes

    dpi_awareness = "per-monitor-v2-requested"
    try:
        result = ctypes.windll.shcore.SetProcessDpiAwareness(2)
        if result not in (None, 0):
            dpi_awareness = f"SetProcessDpiAwareness returned {result}"
    except Exception as exc:
        dpi_awareness = f"SetProcessDpiAwareness failed: {exc}"

    print(
        f"Capturing {args.name!r} in 3 seconds; focus the intended "
        "Calculator window."
    )
    await asyncio.sleep(3)
    try:
        data = await asyncio.to_thread(_capture, args)
        data["dpi_awareness"] = dpi_awareness
        png_path, json_path = _write_capture(data, args)
    except Exception as exc:
        print(f"CAPTURE REJECTED: {exc}", file=sys.stderr)
        return 2

    print(
        f"OK: {png_path.name} + {json_path.name}; "
        f"{len(data['elements'])} elements; "
        f"DPI={data['dpi_measured']}; declared scale={data['scale_declared']}; "
        f"scale_match={data['scale_match']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
