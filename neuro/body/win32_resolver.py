"""neuro.body.win32_resolver — настоящий resolver для Sandbox.

Клик/движение → окно под точкой. Ввод → окно, владеющее фокусом.

Фокус берём через UIA GetFocusedElement + GA_ROOT: поле ввода
Windows Search рендерится WebView2 (процесс msedge.exe), и наивный
GetForegroundWindow-резолв ложно блокирует печать в поиске
(ActionBlocked: app not allowed: msedge.exe). Root-окно владельца
даёт настоящего получателя: SearchHost.exe.
"""
from __future__ import annotations

import psutil
import win32gui
import win32process

from neuro.body.sandbox import Action, ActionType

GA_ROOT = 2


def _exe_of_hwnd(hwnd: int) -> str | None:
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if not pid:
            return None
        return psutil.Process(pid).name().lower()
    except Exception:
        return None


def _root_of(hwnd: int) -> int:
    try:
        return win32gui.GetAncestor(hwnd, GA_ROOT) or hwnd
    except Exception:
        return hwnd


def _focused_root_hwnd() -> int | None:
    """HWND top-level окна, владеющего клавиатурным фокусом."""
    try:
        from neuro.body.uia_locator import _engine
        uia, _mod = _engine()
        el = uia.GetFocusedElement()
        hwnd = el.CurrentNativeWindowHandle
        if hwnd:
            return _root_of(int(hwnd))
    except Exception:
        pass
    try:  # fallback: foreground
        hwnd = win32gui.GetForegroundWindow()
        if hwnd:
            return _root_of(hwnd)
    except Exception:
        pass
    return None


def _window_at(x: int, y: int) -> int | None:
    try:
        hwnd = win32gui.WindowFromPoint((x, y))
        return _root_of(hwnd) if hwnd else None
    except Exception:
        return None


def resolve_target(action: Action) -> str | None:
    if action.type in (ActionType.MOUSE_MOVE, ActionType.MOUSE_CLICK):
        if action.x is None or action.y is None:
            return None
        hwnd = _window_at(action.x, action.y)
        return _exe_of_hwnd(hwnd) if hwnd else None

    if action.type in (ActionType.KEY_TYPE, ActionType.KEY_PRESS):
        hwnd = _focused_root_hwnd()
        return _exe_of_hwnd(hwnd) if hwnd else None

    return None  # screen_capture получателя не имеет


def resolve_target_without_uia(action: Action) -> str | None:
    """Resolve action recipients using Win32 only for the visual exam."""
    if action.type in (ActionType.MOUSE_MOVE, ActionType.MOUSE_CLICK):
        if action.x is None or action.y is None:
            return None
        hwnd = _window_at(action.x, action.y)
        return _exe_of_hwnd(hwnd) if hwnd else None

    if action.type in (ActionType.KEY_TYPE, ActionType.KEY_PRESS):
        try:
            import win32gui

            hwnd = win32gui.GetForegroundWindow()
        except Exception:
            return None
        return _exe_of_hwnd(_root_of(hwnd)) if hwnd else None

    return None