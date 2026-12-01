"""Contract tests для Screen. Требует реального дисплея (mss)."""
from __future__ import annotations

import asyncio
import base64
from pathlib import Path

import pytest
from PIL import Image

from neuro.body.sandbox import Action, ActionType
from neuro.body.screen import Screen, ScreenConfig, make_screen_executor


def _make_screen(**kw) -> Screen:
    return Screen(ScreenConfig(
        max_side=kw.get("max_side", 400),
        jpeg_quality=kw.get("jpeg_quality", 60),
        cache_ttl_ms=kw.get("cache_ttl_ms", 0),
    ))


def test_capture_produces_jpeg_bytes():
    s = _make_screen()
    s.capture()
    data = s.latest_bytes()
    assert data[:2] == b"\xff\xd8"  # JPEG SOI


def test_capture_fits_max_side():
    s = _make_screen(max_side=400)
    s.capture()
    img = s.latest_pil()
    assert max(img.size) <= 400


def test_latest_b64_roundtrip():
    s = _make_screen()
    s.capture()
    b64 = s.latest_b64()
    assert base64.b64decode(b64) == s.latest_bytes()


def test_latest_before_capture_raises():
    s = _make_screen()
    with pytest.raises(RuntimeError, match="before any successful capture"):
        s.latest_bytes()


def test_save_debug_creates_file(tmp_path: Path):
    s = _make_screen()
    s.capture()
    out = tmp_path / "nested" / "shot.jpg"
    s.save_debug(out)
    assert out.is_file()
    assert Image.open(out).format == "JPEG"


def test_cache_returns_same_bytes_within_ttl():
    s = _make_screen(cache_ttl_ms=1000)
    s.capture()
    first = s.latest_bytes()
    s.capture()
    assert s.latest_bytes() is first


def test_force_bypasses_cache():
    s = _make_screen(cache_ttl_ms=10000)
    s.capture()
    s.capture(force=True)
    assert s.latest_bytes()


def test_executor_rejects_wrong_action():
    s = _make_screen()
    exec_fn = make_screen_executor(s)
    wrong = Action(type=ActionType.MOUSE_CLICK, x=1, y=1)
    with pytest.raises(ValueError, match="non-screen action"):
        asyncio.run(exec_fn(wrong))


def test_executor_captures_on_screen_action():
    s = _make_screen()
    exec_fn = make_screen_executor(s)
    asyncio.run(exec_fn(Action(type=ActionType.SCREEN_CAPTURE)))
    assert s.latest_bytes()