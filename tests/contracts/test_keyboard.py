"""Contract tests для Keyboard. Без pynput, без Win32."""
from __future__ import annotations

import asyncio
import ctypes

import pytest

from neuro.body.human.typing import TypingProfile
from neuro.body.keyboard import (
    Keyboard, make_keyboard_executor, _split_hotkey, _INPUT,
)
from neuro.body.sandbox import Action, ActionType


class FakeTyper:
    def __init__(self):
        self.chars: list[str] = []
    def __call__(self, char: str) -> None:
        self.chars.append(char)


class FakePresser:
    def __init__(self):
        self.keys: list[str] = []
    def __call__(self, key: str) -> None:
        self.keys.append(key)


def _keyboard(char_typer=None, key_presser=None, seed=1) -> Keyboard:
    return Keyboard(
        char_typer=char_typer or FakeTyper(),
        key_presser=key_presser or FakePresser(),
        profile=TypingProfile(cps_base=100.0),
        seed=seed,
    )


# ── INPUT struct layout ──

def test_input_struct_size_matches_windows():
    """x64: 40, x86: 28. Иначе SendInput отклоняет cbSize и возвращает 0."""
    expected = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
    assert ctypes.sizeof(_INPUT) == expected


# ── hotkey split ──

def test_split_hotkey():
    assert _split_hotkey("alt+2") == ["alt", "2"]
    assert _split_hotkey("Ctrl+T") == ["ctrl", "t"]
    assert _split_hotkey("") == []
    assert _split_hotkey("enter") == ["enter"]


# ── Keyboard ──

def test_type_text_emits_in_order():
    t = FakeTyper()
    asyncio.run(_keyboard(char_typer=t).type_text("Нейро"))
    assert "".join(t.chars) == "Нейро"


def test_pace_override_replaces_hook_pace_until_cleared(monkeypatch):
    """Темп шага (params.pace у type_text) подменяет pace_scale, который
    хук §11.1 пересчитывает на каждом событии; None — снова pace_scale."""
    delays: list[float] = []

    async def fake_sleep(seconds, *args, **kwargs):
        delays.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    keyboard = Keyboard(
        FakeTyper(), FakePresser(),
        profile=TypingProfile(cps_base=100.0,
                              pre_type_pause_range=(0.4, 0.4)), seed=1)
    keyboard.pace_scale = 2.0
    asyncio.run(keyboard.type_text("a"))
    keyboard.pace_override = 4.0
    asyncio.run(keyboard.type_text("a"))
    assert delays == [0.2, 0.1]


def test_press_routes_to_presser():
    p = FakePresser()
    asyncio.run(_keyboard(key_presser=p).press("enter"))
    assert p.keys == ["enter"]


# ── executor ──

def test_executor_types_single_char():
    t = FakeTyper()
    exec_fn = make_keyboard_executor(_keyboard(char_typer=t))
    asyncio.run(exec_fn(Action(type=ActionType.KEY_TYPE, char="A")))
    assert t.chars == ["A"]


def test_executor_presses_key():
    p = FakePresser()
    exec_fn = make_keyboard_executor(_keyboard(key_presser=p))
    asyncio.run(exec_fn(Action(type=ActionType.KEY_PRESS, key="enter")))
    assert p.keys == ["enter"]


def test_executor_rejects_non_keyboard_action():
    exec_fn = make_keyboard_executor(_keyboard())
    with pytest.raises(ValueError, match="non-keyboard action"):
        asyncio.run(exec_fn(Action(type=ActionType.SCREEN_CAPTURE)))
    with pytest.raises(ValueError, match="non-keyboard action"):
        asyncio.run(exec_fn(Action(type=ActionType.MOUSE_CLICK, x=1, y=1)))


def test_executor_requires_single_char():
    exec_fn = make_keyboard_executor(_keyboard())
    with pytest.raises(ValueError, match="exactly one character"):
        asyncio.run(exec_fn(Action(type=ActionType.KEY_TYPE)))
    with pytest.raises(ValueError, match="exactly one character"):
        asyncio.run(exec_fn(Action(type=ActionType.KEY_TYPE, char="ab")))


def test_hotkey_parts_use_virtual_keycodes():
    """Ctrl+L должен уходить как VK, а не как текстовый символ: иначе
    Chromium не распознаёт сочетание (живой кейс 2026-11-21)."""
    import pynput.keyboard as kb

    from neuro.body.keyboard import _hotkey_part

    part = _hotkey_part("l", {"ctrl": kb.Key.ctrl})
    assert isinstance(part, kb.KeyCode)
    assert part.vk == ord("L")
    assert part.char is None


def test_hotkey_parts_keep_named_keys():
    import pynput.keyboard as kb

    from neuro.body.keyboard import _hotkey_part

    assert _hotkey_part("ctrl", {"ctrl": kb.Key.ctrl}) is kb.Key.ctrl
    assert _hotkey_part("f1", {}) is None


def test_split_hotkey_tolerates_spaces():
    from neuro.body.keyboard import _split_hotkey

    assert _split_hotkey(" Ctrl + A ") == ["ctrl", "a"]
    assert _split_hotkey("enter") == ["enter"]


def test_executor_requires_key_for_press():
    exec_fn = make_keyboard_executor(_keyboard())
    with pytest.raises(ValueError, match="key_press requires key"):
        asyncio.run(exec_fn(Action(type=ActionType.KEY_PRESS)))


# ── event loop жив во время печати ──

def test_typing_yields_control_to_event_loop():
    t = FakeTyper()
    kb = _keyboard(char_typer=t)
    ticks = {"n": 0}

    async def ticker():
        for _ in range(5):
            await asyncio.sleep(0.001)
            ticks["n"] += 1

    async def scenario():
        await asyncio.gather(kb.type_text("привет"), ticker())

    asyncio.run(scenario())
    assert ticks["n"] == 5


def test_presser_knows_standard_key_names():
    """Имена клавиш, используемые сценариями и sandbox-политикой
    (system_keys: win/cmd; esc, enter, alt+2...), обязаны существовать
    в маппинге pynput_press_key. Щель между sandbox и исполнителем =
    ActionFailed в живом прогоне (диагностировано: 'esc')."""
    import inspect

    from neuro.body import keyboard as kb

    REQUIRED = {"enter", "escape", "esc", "tab", "backspace", "delete",
                "space", "win", "cmd", "alt", "ctrl", "shift",
                "up", "down", "left", "right", "pagedown", "end"}
    src = inspect.getsource(kb.pynput_press_key)
    missing = [k for k in sorted(REQUIRED) if f'"{k}"' not in src]
    assert not missing, f"pynput_press_key не знает клавиши: {missing}"