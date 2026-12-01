"""neuro.body.factory — продакшн-сборка Body.

Единственное место, где продакшн-инъекции соединяются.
DPI-aware обязателен: UIA и mss должны видеть одну сетку пикселей,
иначе на скейлинге ≠100% клики уедут.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path

from neuro.body.body import Body
from neuro.body.dpi import make_dpi_aware
from neuro.body.keyboard import Keyboard, pynput_press_key, win32_type_char
from neuro.body.mouse import Mouse
from neuro.body.sandbox import Sandbox, SandboxPolicy
from neuro.body.screen import Screen
from neuro.body.win32_resolver import (
    resolve_target,
    resolve_target_without_uia,
)
from neuro.core.events import Event

Emitter = Callable[[Event], Awaitable[None]]


def build_production_body(
    emit: Emitter,
    policy_path: Path,
    *,
    use_uia_resolver: bool = True,
) -> Body:
    make_dpi_aware()
    from pynput.mouse import Controller as MouseController

    screen = Screen()
    mouse = Mouse(MouseController())
    keyboard = Keyboard(char_typer=win32_type_char,
                        key_presser=pynput_press_key)
    sandbox = Sandbox(
        policy=SandboxPolicy.load(policy_path),
        resolver=(
            resolve_target if use_uia_resolver
            else resolve_target_without_uia
        ),
    )
    return Body(screen, mouse, keyboard, sandbox, emit)