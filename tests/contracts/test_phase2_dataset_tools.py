from __future__ import annotations

from argparse import Namespace
import sys
from types import SimpleNamespace

import pytest

from tools.calibrate_coords import (
    CalibrationError,
    _calibrate,
    _fit_axis,
    _parse_anchor_selection,
)
from tools.make_dataset import (
    CaptureError,
    _read_display_value,
    _capture_image,
    _norm,
    _monitor_for_window,
    _required_aids,
    _safe_frame_name,
    _validate,
)


class _DisplayElement:
    def __init__(self, name: str, pattern_error: Exception | None = None):
        self.CurrentName = name
        self.pattern_error = pattern_error

    def GetCurrentPattern(self, _pattern_id):
        if self.pattern_error:
            raise self.pattern_error
        raise AssertionError("ValuePattern path is not expected in this test")


def _mod():
    return Namespace(
        UIA_ValuePatternId=100,
        IUIAutomationValuePattern=object(),
    )


def _args(**overrides):
    values = {
        "min_elements": 0,
        "panel_open": False,
        "flyout_open": False,
        "second_on": False,
        "second_off": False,
        "hyp_on": False,
        "hyp_off": False,
        "rad_on": False,
        "disp_value": None,
        "angle_unit_uia_name": "",
    }
    values.update(overrides)
    return Namespace(**values)


def test_dataset_normalizes_decimal_separator_and_spaces():
    assert _norm(" 0,766 044 ") == "0.766044"


def test_display_value_falls_back_to_current_name_when_pattern_is_null():
    element = _DisplayElement(
        "Отображение — 0",
        RuntimeError("NULL COM pointer access"),
    )

    value, source, error = _read_display_value(element, _mod())

    assert value == "0"
    assert source == "CurrentName numeric fallback"
    assert error is None


def test_display_name_fallback_handles_minus_and_decimal_comma():
    element = _DisplayElement(
        "Отображение минус 0,766",
        RuntimeError("NULL COM pointer access"),
    )

    value, source, error = _read_display_value(element, _mod())

    assert value == "-0,766"
    assert source == "CurrentName numeric fallback"
    assert error is None


def test_display_name_fallback_reports_unreadable_value():
    element = _DisplayElement(
        "Отображение",
        RuntimeError("NULL COM pointer access"),
    )

    value, source, error = _read_display_value(element, _mod())

    assert value is None
    assert source is None
    assert "CurrentName has no number" in error


@pytest.mark.parametrize("name", ["nav-open_disp0", "2nd-on", "frame_125.png"])
def test_frame_name_accepts_safe_labels(name):
    assert _safe_frame_name(name) == name


@pytest.mark.parametrize("name", ["../frame", "with space", "", "x" * 81])
def test_frame_name_rejects_path_or_ambiguous_labels(name):
    with pytest.raises(CaptureError):
        _safe_frame_name(name)


def test_required_targets_match_requested_frame_states():
    args = _args(panel_open=True, flyout_open=True,
                 second_on=True, hyp_off=True)
    assert _required_aids(args) == {
        "CalculatorResults",
        "TogglePaneButton",
        "trigButton",
        "Scientific",
        "Trigflyout",
        "trigShiftButton",
        "hypShiftButton",
    }


def test_monitor_selection_uses_win32con_default_flag(monkeypatch):
    calls = {}
    api = SimpleNamespace(
        MONITOR_DEFAULTTONEAREST=None,
        MonitorFromPoint=lambda point, flags: calls.update(
            point=point, flags=flags
        ) or 17,
        GetMonitorInfo=lambda monitor: {
            "Monitor": (0, 0, 1920, 1080),
        },
    )
    con = SimpleNamespace(MONITOR_DEFAULTTONEAREST=2)
    monkeypatch.setitem(sys.modules, "win32api", api)
    monkeypatch.setitem(sys.modules, "win32con", con)

    result = _monitor_for_window((100, 100, 500, 400))

    assert calls == {"point": (300, 250), "flags": 2}
    assert result["rect"] == [0, 0, 1920, 1080]


def test_capture_image_uses_current_mss_class_api(monkeypatch):
    calls = {}

    class FakeMSS:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def grab(self, region):
            calls["region"] = region
            return SimpleNamespace(
                width=2,
                height=1,
                size=(2, 1),
                bgra=bytes((0, 0, 255, 255, 0, 255, 0, 255)),
            )

    monkeypatch.setitem(sys.modules, "mss", SimpleNamespace(MSS=FakeMSS))
    monitor = {
        "offset": [10, 20],
        "width": 2,
        "height": 1,
    }

    image = _capture_image(monitor)

    assert calls["region"] == {
        "left": 10,
        "top": 20,
        "width": 2,
        "height": 1,
    }
    assert image.size == (2, 1)


def test_state_gate_rejects_incorrect_toggle_and_display():
    args = _args(
        second_on=True,
        disp_value="0,766",
    )
    elements = [
        {"automation_id": aid, "name": "", "bbox": [0, 0, 10, 10]}
        for aid in ("CalculatorResults", "TogglePaneButton", "trigButton",
                    "trigShiftButton")
    ]
    elements[0]["value"] = "0.5"
    elements[-1]["toggle_state"] = 0
    problems = _validate(elements, args)
    assert any("display value mismatch" in problem for problem in problems)
    assert any("--2nd-on expected ToggleState=1" in problem
               for problem in problems)


def test_state_gate_records_angle_name_as_ui_automation_observation():
    args = _args(rad_on=True)
    elements = [
        {"automation_id": aid, "name": name, "bbox": [0, 0, 10, 10]}
        for aid, name in (
            ("CalculatorResults", ""),
            ("TogglePaneButton", ""),
            ("trigButton", ""),
            ("degButton", "Переключить на градусы"),
        )
    ]
    assert _validate(elements, args) == []
    assert args.angle_unit_uia_name == "Переключить на градусы"


def test_fit_axis_returns_expected_scale_offset_and_residual():
    slope, intercept, residual = _fit_axis(
        [0.0, 10.0, 20.0],
        [5.0, 25.0, 45.0],
    )
    assert slope == pytest.approx(2.0)
    assert intercept == pytest.approx(5.0)
    assert residual == pytest.approx(0.0)


def test_fit_axis_rejects_points_without_axis_spread():
    with pytest.raises(CalibrationError, match="no spread"):
        _fit_axis([2.0, 2.0, 2.0], [1.0, 2.0, 3.0])


def test_anchor_selection_requires_seven_distinct_valid_indices():
    assert _parse_anchor_selection("1, 2, 3, 4, 5, 6, 7", 8) == list(range(7))
    with pytest.raises(CalibrationError, match="exactly seven"):
        _parse_anchor_selection("1,2,3", 8)
    with pytest.raises(CalibrationError, match="distinct"):
        _parse_anchor_selection("1,2,3,4,5,6,6", 8)


def test_calibration_uses_monitor_local_coordinates_and_held_out_points():
    ids = [f"button-{index}" for index in range(7)]
    source_centers = [
        (100.0, 100.0),
        (850.0, 100.0),
        (100.0, 700.0),
        (850.0, 700.0),
        (500.0, 400.0),
        (850.0, 100.0),
        (900.0, 100.0),
    ]
    anchors = []
    for aid, (x, y) in zip(ids, source_centers):
        anchors.append({
            "automation_id": aid,
            "name": aid,
            "bbox_local": [
                int(x - 5), int(y - 5), int(x + 5), int(y + 5),
            ],
        })
    clicks = [(x - 10, y - 20) for x, y in source_centers[:5]]
    clicks += [(x - 10, y - 20) for x, y in source_centers[5:]]
    clicks.append(clicks[0])
    metadata = {
        "win_rect": [0, 0, 1000, 800],
        "monitor": {"offset": [0, 0]},
    }

    result = _calibrate(metadata, anchors, clicks)

    assert result["verdict"] == "A"
    assert result["affine"]["x"]["a"] == pytest.approx(1.0)
    assert result["affine"]["x"]["b"] == pytest.approx(-10.0)
    assert result["affine"]["y"]["b"] == pytest.approx(-20.0)
    assert result["max_control_residual_px"] == pytest.approx(0.0)
    assert result["protocol"]["click_repeatability_px"] == pytest.approx(0.0)


def test_calibration_rejects_control_anchors_in_training_quadrant():
    ids = [f"button-{index}" for index in range(7)]
    centers = [
        (100.0, 100.0),
        (850.0, 100.0),
        (100.0, 700.0),
        (850.0, 700.0),
        (500.0, 400.0),
        (100.0, 650.0),
        (150.0, 700.0),
    ]
    anchors = [
        {
            "automation_id": aid,
            "name": aid,
            "bbox_local": [int(x - 5), int(y - 5), int(x + 5), int(y + 5)],
        }
        for aid, (x, y) in zip(ids, centers)
    ]
    clicks = [(x, y) for x, y in centers[:5]]
    clicks += [(x, y) for x, y in centers[5:]]
    clicks.append(clicks[0])

    with pytest.raises(CalibrationError, match="same window quadrant"):
        _calibrate(
            {"win_rect": [0, 0, 1000, 800], "monitor": {"offset": [0, 0]}},
            anchors,
            clicks,
        )
