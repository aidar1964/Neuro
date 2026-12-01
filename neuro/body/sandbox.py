"""neuro.body.sandbox — Capability Sandbox (§20.2).

Deny by default: пустая или отсутствующая политика блокирует ВСЁ.
Sandbox проверяет ПОЛУЧАТЕЛЯ действия, не только тип: клик в
Calculator и клик в Discord — одно действие, разные получатели.
Разрешение цели — в resolver (инъекция).

Системные клавиши (win/cmd) не имеют получателя-окна — они
перехватываются ОС. Для них target-резолвинг пропускается,
проверяется только право на нажатие (system_keys + keyboard.press).

Не эмитит ничего сам: события пишет ActionQueue через единый
канал Runtime.emit.
"""
from __future__ import annotations

from collections.abc import Callable
from enum import Enum
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict


class ActionType(str, Enum):
    MOUSE_MOVE = "mouse_move"
    MOUSE_CLICK = "mouse_click"
    KEY_TYPE = "key_type"        # один символ
    KEY_PRESS = "key_press"      # клавиша: enter, escape, win, alt+2
    SCREEN_CAPTURE = "screen_capture"


class Action(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    type: ActionType
    x: int | None = None
    y: int | None = None
    button: str = "left"
    char: str | None = None       # key_type: ровно один символ
    key: str | None = None        # key_press: enter / escape / win / alt+2


class Verdict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    allowed: bool
    reason: str = ""


class SandboxPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    apps: frozenset[str] = frozenset()
    mouse: frozenset[str] = frozenset()
    keyboard: frozenset[str] = frozenset()
    screen: frozenset[str] = frozenset()
    system_keys: frozenset[str] = frozenset()

    @classmethod
    def load(cls, path: Path) -> "SandboxPolicy":
        """Отсутствующий/пустой файл = deny everything (fail closed)."""
        if not path.is_file():
            return cls()
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return cls()
        return cls(
            apps=frozenset(str(a).lower() for a in raw.get("apps", []) or []),
            mouse=frozenset(raw.get("actions", {}).get("mouse", []) or []),
            keyboard=frozenset(raw.get("actions", {}).get("keyboard", []) or []),
            screen=frozenset(raw.get("actions", {}).get("screen", []) or []),
            system_keys=frozenset(
                str(k).lower() for k in raw.get("system_keys", []) or []),
        )


TargetResolver = Callable[[Action], "str | None"]


class Sandbox:
    """Veto-точка Computer Body. Существует с первого клика."""

    def __init__(self, policy: SandboxPolicy, resolver: TargetResolver) -> None:
        self._policy = policy
        self._resolver = resolver

    def check(self, action: Action) -> Verdict:
        t = action.type

        # ─── Системные клавиши: нет получателя-окна, только право нажатия ───
        if t == ActionType.KEY_PRESS and action.key:
            if action.key.lower() in self._policy.system_keys:
                if "press" not in self._policy.keyboard:
                    return Verdict(
                        allowed=False,
                        reason="key_press not allowed by policy")
                return Verdict(allowed=True)

        # ─── Скриншот: не имеет получателя-окна ───
        if t == ActionType.SCREEN_CAPTURE:
            if "capture" in self._policy.screen:
                return Verdict(allowed=True)
            return Verdict(allowed=False, reason="screen capture not allowed")

        # ─── Обычные действия: verb + target ───
        verb = {
            "mouse_move": "move", "mouse_click": "click",
            "key_type": "type", "key_press": "press",
        }[t.value]
        allowed_verbs = {
            ActionType.MOUSE_MOVE: self._policy.mouse,
            ActionType.MOUSE_CLICK: self._policy.mouse,
            ActionType.KEY_TYPE: self._policy.keyboard,
            ActionType.KEY_PRESS: self._policy.keyboard,
        }[t]
        if verb not in allowed_verbs:
            return Verdict(allowed=False,
                           reason=f"{t.value} not allowed by policy")

        target = self._resolver(action)
        if target is None:
            return Verdict(allowed=False,
                           reason="cannot resolve action target window")
        if target.lower() not in self._policy.apps:
            return Verdict(allowed=False, reason=f"app not allowed: {target}")
        return Verdict(allowed=True)