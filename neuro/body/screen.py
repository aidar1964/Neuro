"""neuro.body.screen — Screen Capture (Phase 1).

Read-only орган. Единственный в body/, знающий про mss и PIL.
Экран — сенсор, не возвращает картинку через событие: VLM/OCR
читают latest_*() по требованию.

Кэш: capture() в пределах cache_ttl_ms возвращает уже снятый кадр.
VLM и OCR используют один и тот же кадр — второй захват в 100 мс
бессмыслен.
"""
from __future__ import annotations

import asyncio
import base64
import io
import time
from dataclasses import dataclass
from pathlib import Path

import mss
from PIL import Image

from neuro.body.sandbox import Action, ActionType


@dataclass
class ScreenConfig:
    max_side: int = 1280
    jpeg_quality: int = 80
    cache_ttl_ms: int = 100


class Screen:
    def __init__(self, config: ScreenConfig | None = None) -> None:
        self._config = config or ScreenConfig()
        self._latest_jpeg: bytes | None = None
        self._latest_captured_at: float = 0.0

    def capture(self, force: bool = False) -> None:
        now = time.monotonic()
        if (not force
                and self._latest_jpeg is not None
                and (now - self._latest_captured_at) * 1000
                < self._config.cache_ttl_ms):
            return

        with mss.MSS() as sct:
            monitor = sct.monitors[1]
            raw = sct.grab(monitor)

        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        img = self._fit_max_side(img)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=self._config.jpeg_quality)
        self._latest_jpeg = buf.getvalue()
        self._latest_captured_at = now

    def _fit_max_side(self, img: Image.Image) -> Image.Image:
        w, h = img.size
        longest = max(w, h)
        if longest <= self._config.max_side:
            return img
        k = self._config.max_side / longest
        return img.resize((int(w * k), int(h * k)), Image.LANCZOS)

    def latest_bytes(self) -> bytes:
        if self._latest_jpeg is None:
            raise RuntimeError(
                "screen.latest_bytes() called before any successful capture()")
        return self._latest_jpeg

    def latest_b64(self) -> str:
        return base64.b64encode(self.latest_bytes()).decode("ascii")

    def latest_pil(self) -> Image.Image:
        return Image.open(io.BytesIO(self.latest_bytes()))

    def save_debug(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.latest_bytes())


def make_screen_executor(screen: Screen):
    """Executor только для SCREEN_CAPTURE. Захват — в to_thread:
    не блокирует event loop (§27)."""

    async def execute(action: Action) -> None:
        if action.type != ActionType.SCREEN_CAPTURE:
            raise ValueError(
                f"screen executor received non-screen action: {action.type.value}")
        await asyncio.to_thread(screen.capture)
    return execute


def make_capturer(screen: Screen):
    """Продакшн-инъекция для Verifier: свежий кадр при каждом вызове.
    force=True — verify сравнивает 'до/после', кэш здесь вреден."""
    def capture() -> Image.Image:
        screen.capture(force=True)
        return screen.latest_pil()
    return capture