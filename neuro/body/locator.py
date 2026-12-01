"""neuro.body.locator — TargetFinder Protocol (Phase 1→2).

Phase 1: UIA-реализация. Phase 2: vision-реализация.
Сценарии не меняются при смене (маленькая стабильная граница).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Rect:
    x0: int
    y0: int
    x1: int
    y1: int

    @property
    def center(self) -> tuple[int, int]:
        return (self.x0 + self.x1) // 2, (self.y0 + self.y1) // 2


@dataclass(frozen=True)
class Target:
    automation_id: str | None = None
    names: tuple[str, ...] = ()


class TargetFinder(Protocol):
    def find(self, target: Target) -> Rect | None: ...
    def read_text(self, target: Target) -> str | None: ...