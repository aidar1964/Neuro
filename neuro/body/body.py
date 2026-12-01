"""neuro.body.body — фасад Computer Body (Phase 1).

Body видит Runtime через один execute(action) → verdict. Что внутри
(Screen, Mouse, Keyboard, Sandbox, ActionQueue, Verifier) — Runtime
не знает (§18).

Не знает про bus. Emitter инъектируется.
"""
from __future__ import annotations

import os
import time
from collections.abc import Awaitable, Callable

from PIL import Image

from neuro.body.action_queue import ActionQueue
from neuro.body.executor import make_composite_executor
from neuro.body.keyboard import Keyboard, make_keyboard_executor
from neuro.body.mouse import Mouse, make_mouse_executor
from neuro.body.sandbox import Action, ActionType, Sandbox, Verdict
from neuro.body.screen import Screen, make_capturer, make_screen_executor
from neuro.body.verify import Verifier
from neuro.core.events import Event

Emitter = Callable[[Event], Awaitable[None]]


class Body:
    def __init__(
        self,
        screen: Screen,
        mouse: Mouse,
        keyboard: Keyboard,
        sandbox: Sandbox,
        emit: Emitter,
    ) -> None:
        self.screen = screen
        self.mouse = mouse
        self.keyboard = keyboard
        self.sandbox = sandbox

        composite = make_composite_executor({
            ActionType.SCREEN_CAPTURE: make_screen_executor(screen),
            ActionType.MOUSE_MOVE: make_mouse_executor(mouse),
            ActionType.MOUSE_CLICK: make_mouse_executor(mouse),
            ActionType.KEY_TYPE: make_keyboard_executor(keyboard),
            ActionType.KEY_PRESS: make_keyboard_executor(keyboard),
        })
        self._queue = ActionQueue(sandbox, composite, emit)
        self._verifier = Verifier(make_capturer(screen), emit)

    async def execute(self, action: Action) -> Verdict:
        return await self._queue.execute(action)

    def snapshot(self) -> Image.Image:
        self.screen.capture(force=True)
        img = self.screen.latest_pil()
        debug_dir = os.environ.get("NEURO_DEBUG_FRAMES")
        if debug_dir:
            from pathlib import Path
            p = Path(debug_dir) / f"frame_{time.monotonic_ns()}.jpg"
            p.parent.mkdir(parents=True, exist_ok=True)
            img.save(p, format="JPEG", quality=90)
        return img

    @property
    def verifier(self) -> Verifier:
        return self._verifier