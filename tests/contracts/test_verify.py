"""Contract tests для Verifier + diff_stats. Без дисплея."""
from __future__ import annotations

import asyncio

from PIL import Image, ImageDraw

from neuro.body.verify import (
    Expectation, VerifyVerdict, Verifier, diff_stats,
)
from neuro.core.events import Event

W, H = 640, 360


def _blank() -> Image.Image:
    return Image.new("RGB", (W, H), (20, 20, 20))


def _with_rect(x0, y0, x1, y1) -> Image.Image:
    img = _blank()
    ImageDraw.Draw(img).rectangle([x0, y0, x1, y1], fill=(240, 240, 240))
    return img


class ScriptedCapture:
    def __init__(self, frames):
        self.frames = frames
        self.calls = 0

    def __call__(self) -> Image.Image:
        idx = min(self.calls, len(self.frames) - 1)
        self.calls += 1
        return self.frames[idx]


# ── diff_stats ──

def test_identical_zero_diff():
    a = _with_rect(10, 10, 50, 50)
    assert diff_stats(a, a) == (0.0, 0.0)


def test_change_inside_region():
    before, after = _blank(), _with_rect(10, 10, 50, 50)
    cin, cout = diff_stats(before, after, region=(0, 0, 100, 100))
    assert cin > 0.1 and cout < 0.001


def test_change_outside_region():
    before, after = _blank(), _with_rect(10, 10, 50, 50)
    cin, cout = diff_stats(before, after, region=(400, 200, 600, 340))
    assert cin < 0.001 and cout > 0.005


# ── Verifier ──

def test_change_eventually_matched():
    src = ScriptedCapture([_blank(), _with_rect(0, 0, W, H)])
    v = Verifier(src)
    r = asyncio.run(v.verify(
        Expectation(timeout_s=1.0, poll_interval_s=0.01), _blank()))
    assert r.verdict is VerifyVerdict.MATCHED
    assert src.calls >= 2


def test_no_change_times_out():
    v = Verifier(ScriptedCapture([_blank()]))
    r = asyncio.run(v.verify(
        Expectation(timeout_s=0.1, poll_interval_s=0.03), _blank()))
    assert r.verdict is VerifyVerdict.NO_CHANGE


def test_no_change_expectation_matched():
    v = Verifier(ScriptedCapture([_blank()]))
    r = asyncio.run(v.verify(
        Expectation(kind="no_change", timeout_s=0.1,
                    poll_interval_s=0.03), _blank()))
    assert r.verdict is VerifyVerdict.MATCHED


def test_no_change_expectation_violated():
    src = ScriptedCapture([_blank(), _with_rect(0, 0, W, H)])
    v = Verifier(src)
    r = asyncio.run(v.verify(
        Expectation(kind="no_change", timeout_s=1.0,
                    poll_interval_s=0.01), _blank()))
    assert r.verdict is VerifyVerdict.UNEXPECTED


def test_partial_when_below_threshold():
    v = Verifier(ScriptedCapture([_with_rect(0, 0, 180, 100)]))
    r = asyncio.run(v.verify(
        Expectation(min_changed=0.5, timeout_s=0.1,
                    poll_interval_s=0.03), _blank()))
    assert r.verdict is VerifyVerdict.PARTIAL


def test_unexpected_when_change_outside_region():
    v = Verifier(ScriptedCapture([_with_rect(100, 250, 600, 340)]))
    r = asyncio.run(v.verify(
        Expectation(region=(0, 0, 200, 100),
                    timeout_s=0.15, poll_interval_s=0.03), _blank()))
    assert r.verdict is VerifyVerdict.UNEXPECTED


def test_verifier_emits_event():
    events: list[Event] = []

    async def emit(e: Event) -> None:
        events.append(e)

    v = Verifier(ScriptedCapture([_blank()]), emit=emit)
    asyncio.run(v.verify(
        Expectation(timeout_s=0.1, poll_interval_s=0.03), _blank()))
    assert [e.type for e in events] == ["VerificationCompleted"]
    assert events[0].payload["verdict"] == "no_change"