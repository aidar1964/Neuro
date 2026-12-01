"""neuro.body.mouse — движение и клики (Phase 1).

pynput изолирован ЗА инъекцией ButtonMapper и Controller. Тесты
идут с фейками, продакшн — с pynput. Движение — await asyncio.sleep
по шагам, НЕ time.sleep: event loop живёт во время жеста (§27).

КРИТИЧНО: pynput Controller.move(dx, dy) — ОТНОСИТЕЛЬНЫЙ сдвиг,
а plan_movement выдаёт АБСОЛЮТНЫЕ точки пути. Смешение даёт
накопление дельт: курсор улетает в край экрана и кликает
«Свернуть все окна» (диагностировано живым прогоном: matched-фантомы,
foreground=Program Manager, курсор в правом нижнем углу).
Поэтому позиция ставится ТОЛЬКО через absolute-сеттер .position,
перед нажатием — принудительный довод до цели.
"""
from __future__ import annotations

import asyncio
import random
from collections.abc import Callable

from neuro.body.human.cursor import CursorProfile, plan_movement
from neuro.body.sandbox import Action, ActionType

ButtonMapper = Callable[[str], object]


def _default_button_mapper(name: str):
    from pynput.mouse import Button
    mapping = {"left": Button.left, "right": Button.right,
               "middle": Button.middle}
    if name not in mapping:
        raise ValueError(f"unknown mouse button: {name!r}")
    return mapping[name]


def _current_cursor_pos() -> tuple[int, int] | None:
    try:
        import win32api
        gx, gy = win32api.GetCursorPos()
        return int(gx), int(gy)
    except Exception:
        return None


class Mouse:
    """Human-like мышь поверх инъектированного контроллера."""

    def __init__(
        self,
        controller,
        profile: CursorProfile | None = None,
        seed: int | None = None,
        button_mapper: ButtonMapper | None = None,
    ) -> None:
        self._c = controller
        self._profile = profile or CursorProfile()
        self._rng = random.Random(seed)
        self._button_mapper = button_mapper or _default_button_mapper

    async def move_to(self, x: int, y: int) -> None:
        fresh = _current_cursor_pos()
        start = fresh if fresh is not None \
            else (int(self._c.position[0]), int(self._c.position[1]))
        for pos, dt in plan_movement(start, (int(x), int(y)),
                                     self._profile, self._rng):
            if dt > 0:
                await asyncio.sleep(dt)
            # ABSOLUTE-сеттер. move(dx,dy) у pynput — относительный:
            # абсолютные точки через него накапливаются и уводят
            # курсор в край экрана.
            self._c.position = pos
        # Довод перед нажатием: гарантия, что клик встанет точно
        # в цель, даже если последний шаг анимации отдрейфовал.
        self._c.position = (int(x), int(y))

    async def click(
        self, x: int | None = None, y: int | None = None,
        button: str = "left",
    ) -> None:
        if x is not None and y is not None:
            await self.move_to(x, y)
        b = self._button_mapper(button)
        self._c.press(b)
        await asyncio.sleep(self._rng.uniform(0.04, 0.10))
        self._c.release(b)


def make_mouse_executor(mouse: Mouse):
    async def execute(action: Action) -> None:
        if action.type == ActionType.MOUSE_MOVE:
            if action.x is None or action.y is None:
                raise ValueError("mouse_move requires x and y")
            await mouse.move_to(action.x, action.y)
        elif action.type == ActionType.MOUSE_CLICK:
            if action.x is None or action.y is None:
                raise ValueError("mouse_click requires x and y")
            await mouse.click(action.x, action.y, action.button)
        else:
            raise ValueError(
                f"mouse executor received non-mouse action: "
                f"{action.type.value}")
    return execute