"""neuro.body.keyboard — посимвольный ввод и нажатия (Phase 1, §5).

Unicode через SendInput KEYEVENTF_UNICODE (раскладко-независимо),
нажатия через pynput. Оба — инъекции, тесты идут с фейками.

INPUT-структура — с union (Windows x64 = 40 байт, x86 = 28).
Без union SendInput возвращает 0 с ERROR_INVALID_PARAMETER.

Имена клавиш — единый словарь для сценария и sandbox-политики;
короткие синонимы (esc, del) поддерживаются наравне с длинными.
"""
from __future__ import annotations

import asyncio
import ctypes
import random
from collections.abc import Callable

from neuro.body.human.typing import TypingProfile, plan_typing
from neuro.body.sandbox import Action, ActionType

CharTyper = Callable[[str], None]
KeyPresser = Callable[[str], None]


# ─── Windows SendInput ───

_ULONG_PTR = (ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8
              else ctypes.c_ulong)
_KEYEVENTF_UNICODE = 0x0004
_KEYEVENTF_KEYUP = 0x0002


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long), ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong), ("dwExtraInfo", _ULONG_PTR),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


_user32 = None


def _ensure_user32():
    global _user32
    if _user32 is not None:
        return _user32
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.SendInput.argtypes = (ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int)
    u.SendInput.restype = ctypes.c_uint
    _user32 = u
    return u


def _send_unit(code_unit: int, keyup: bool) -> None:
    u = _ensure_user32()
    inp = _INPUT()
    inp.type = 1
    inp.u.ki.wVk = 0
    inp.u.ki.wScan = code_unit
    inp.u.ki.dwFlags = _KEYEVENTF_UNICODE | (_KEYEVENTF_KEYUP if keyup else 0)
    inp.u.ki.time = 0
    inp.u.ki.dwExtraInfo = 0
    sent = u.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))
    if sent != 1:
        raise RuntimeError(
            f"SendInput failed (err={ctypes.get_last_error()}, U+{code_unit:04X})")


def win32_type_char(char: str) -> None:
    code = ord(char)
    if code > 0xFFFF:
        code -= 0x10000
        units = (0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF))
    else:
        units = (code,)
    for unit in units:
        _send_unit(unit, False)
        _send_unit(unit, True)


def _split_hotkey(name: str) -> list[str]:
    return [p.strip().lower() for p in name.split("+") if p.strip()]


def _hotkey_part(part: str, mapping: dict):
    """Клавиша сочетания: для одиночного символа — ВИРТУАЛЬНЫЙ код.

    pynput KeyCode.from_char() даёт keycode с VkCode=0: Chromium видит
    обычный ввод и НЕ распознаёт Ctrl+L/Ctrl+A как шорткат (живой кейс
    2026-11-21: ctrl+l не переводил фокус в адресную строку). from_vk
    отправляет настоящий VK — сочетание работает.
    """
    if len(part) == 1:
        if part.isascii() and part.isalnum():
            from pynput.keyboard import KeyCode

            return KeyCode.from_vk(ord(part.upper()))
        return part
    return mapping.get(part)


def pynput_press_key(name: str) -> None:
    from pynput.keyboard import Controller, Key
    mapping = {
        "enter": Key.enter, "escape": Key.esc, "esc": Key.esc,
        "tab": Key.tab, "backspace": Key.backspace, "delete": Key.delete,
        "del": Key.delete, "space": Key.space, "win": Key.cmd,
        "cmd": Key.cmd, "alt": Key.alt, "ctrl": Key.ctrl,
        "shift": Key.shift,
        "up": Key.up, "down": Key.down, "left": Key.left, "right": Key.right,
        "pagedown": Key.page_down, "end": Key.end,
    }
    parts = _split_hotkey(name)
    if not parts:
        raise ValueError(f"empty hotkey: {name!r}")
    keys = [_hotkey_part(p, mapping) for p in parts]
    if None in keys:
        raise ValueError(f"unknown key: {name!r}")

    c = Controller()
    mods, main = keys[:-1], keys[-1]
    for m in mods:
        c.press(m)
    c.press(main)
    c.release(main)
    for m in reversed(mods):
        c.release(m)


# ─── Keyboard ───

class Keyboard:
    def __init__(
        self,
        char_typer: CharTyper,
        key_presser: KeyPresser,
        profile: TypingProfile | None = None,
        seed: int | None = None,
    ) -> None:
        self._char_typer = char_typer
        self._key_presser = key_presser
        self._profile = profile or TypingProfile()
        self._rng = random.Random(seed)
        # Хук §11.1: confidence ↑ -> typing быстрее (масштаб задержек).
        # 1.0 = обычный темп; > 1 = быстрее; < 1 = медленнее.
        self.pace_scale: float = 1.0
        # Темп одного шага (params.pace у type_text). Пока задан, заменяет
        # pace_scale: хук пересчитывает pace_scale на каждом событии и
        # затёр бы темп шага.
        self.pace_override: float | None = None

    async def type_text(self, text: str) -> None:
        for char, delay in plan_typing(text, self._profile, self._rng):
            pace = (self.pace_scale if self.pace_override is None
                    else self.pace_override)
            scaled = delay / max(0.1, pace)
            if scaled > 0:
                await asyncio.sleep(scaled)
            self._char_typer(char)

    async def press(self, key: str) -> None:
        self._key_presser(key)


def make_keyboard_executor(keyboard: Keyboard):
    async def execute(action: Action) -> None:
        if action.type == ActionType.KEY_TYPE:
            if action.char is None or len(action.char) != 1:
                raise ValueError(
                    f"key_type requires exactly one character, "
                    f"got {action.char!r}")
            await keyboard.type_text(action.char)
        elif action.type == ActionType.KEY_PRESS:
            if not action.key:
                raise ValueError("key_press requires key")
            await keyboard.press(action.key)
        else:
            raise ValueError(
                f"keyboard executor received non-keyboard action: "
                f"{action.type.value}")
    return execute