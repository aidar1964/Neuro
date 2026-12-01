from __future__ import annotations

import sys
from types import SimpleNamespace

from neuro.body import win32_resolver
from neuro.body.sandbox import Action, ActionType


def test_visual_keyboard_resolver_uses_win32_foreground_only(
    monkeypatch,
):
    monkeypatch.setitem(
        sys.modules,
        "win32gui",
        SimpleNamespace(GetForegroundWindow=lambda: 123),
    )
    monkeypatch.setattr(
        win32_resolver,
        "_root_of",
        lambda hwnd: hwnd,
    )
    monkeypatch.setattr(
        win32_resolver,
        "_exe_of_hwnd",
        lambda hwnd: "calculatorapp.exe" if hwnd == 123 else None,
    )
    monkeypatch.setattr(
        win32_resolver,
        "_focused_root_hwnd",
        lambda: (_ for _ in ()).throw(
            AssertionError("UIA resolver must not be called")
        ),
    )

    recipient = win32_resolver.resolve_target_without_uia(
        Action(type=ActionType.KEY_PRESS, key="enter")
    )

    assert recipient == "calculatorapp.exe"
