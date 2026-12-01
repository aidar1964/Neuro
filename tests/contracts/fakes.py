"""Общие фейки для body-тестов. Не дисплей, не Windows, не pynput."""
from __future__ import annotations

import io

from PIL import Image


class FakeMouseController:
    """Эмулирует контракт, который использует Mouse: абсолютный
    position-сеттер (pynput position) + press/release. Все установки
    позиции попадают в moves — независимо от пути (сеттер или move()).

    ВАЖНО: настоящий pynput Controller.move() — ОТНОСИТЕЛЬНЫЙ сдвиг.
    Mouse не использует его именно поэтому; фейк зеркалит только
    абсолютную часть контракта (position-сеттер), и move() у него
    идёт через сеттер — т.е. трактуется как абсолютная установка.
    """

    def __init__(self, start=(0, 0)):
        self._position = (int(start[0]), int(start[1]))
        self.moves: list[tuple[int, int]] = []
        self.presses: list[str] = []
        self.releases: list[str] = []

    @property
    def position(self) -> tuple[int, int]:
        return self._position

    @position.setter
    def position(self, value) -> None:
        self._position = (int(value[0]), int(value[1]))
        self.moves.append(self._position)

    def move(self, x, y) -> None:
        self.position = (x, y)

    def press(self, button) -> None:
        self.presses.append(str(button))

    def release(self, button) -> None:
        self.releases.append(str(button))


class FakeScreen:
    """Каждый capture отдаёт кадр ярче на 40 — verify на 'change'
    проходит честным пиксельным диффом."""

    def __init__(self, size=(640, 360)):
        self.size = size
        self._n = 0
        self.captures = 0

    def capture(self, force: bool = False) -> None:
        self._n += 1
        self.captures += 1

    def latest_pil(self) -> Image.Image:
        v = (20 + self._n * 40) % 256
        return Image.new("RGB", self.size, (v, v, v))

    def latest_bytes(self) -> bytes:
        buf = io.BytesIO()
        self.latest_pil().save(buf, format="JPEG")
        return buf.getvalue()