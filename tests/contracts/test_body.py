"""Contract tests: Sandbox + ActionQueue (§20.2, §27, §39.1)."""
from __future__ import annotations

import asyncio

import pytest

from neuro.body.action_queue import ActionQueue
from neuro.body.sandbox import (
    Action, ActionType, Sandbox, SandboxPolicy,
)
from neuro.core.events import Event


def _sandbox(policy: SandboxPolicy, target: str | None) -> Sandbox:
    return Sandbox(policy, resolver=lambda a: target)


def _queue(sandbox: Sandbox):
    executed: list[Action] = []
    events: list[Event] = []

    async def executor(action: Action) -> None:
        executed.append(action)

    async def emit(event: Event) -> None:
        events.append(event)

    return ActionQueue(sandbox, executor, emit), executed, events


CLICK = Action(type=ActionType.MOUSE_CLICK, x=500, y=300)
TYPE = Action(type=ActionType.KEY_TYPE, char="к")
PRESS = Action(type=ActionType.KEY_PRESS, key="enter")
CAPTURE = Action(type=ActionType.SCREEN_CAPTURE)


# ── Exit criteria: SandboxActive ──

def test_empty_policy_blocks_everything():
    """ГЛАВНЫЙ тест Phase 1: пустая политика = denied, включая скриншоты."""
    sandbox = _sandbox(SandboxPolicy(), "calc.exe")
    for action in (CLICK, TYPE, PRESS, CAPTURE,
                   Action(type=ActionType.MOUSE_MOVE, x=1, y=1)):
        assert sandbox.check(action).allowed is False


def test_missing_policy_file_is_deny_all(tmp_path):
    policy = SandboxPolicy.load(tmp_path / "nope.yaml")
    assert _sandbox(policy, "anything.exe").check(CAPTURE).allowed is False


def test_empty_policy_file_is_deny_all(tmp_path):
    path = tmp_path / "sandbox_policy.yaml"
    path.write_text("", encoding="utf-8")
    sandbox = _sandbox(SandboxPolicy.load(path), "calc.exe")
    assert sandbox.check(CLICK).allowed is False


# ── Allow ──

def test_click_allowed_in_whitelisted_app():
    policy = SandboxPolicy(
        apps=frozenset({"calc.exe"}),
        mouse=frozenset({"move", "click"}),
    )
    assert _sandbox(policy, "calc.exe").check(CLICK).allowed is True


def test_click_blocked_in_non_whitelisted_app():
    policy = SandboxPolicy(
        apps=frozenset({"calc.exe"}), mouse=frozenset({"click"}))
    v = _sandbox(policy, "discord.exe").check(CLICK)
    assert v.allowed is False and "discord.exe" in v.reason


def test_same_click_different_target_different_verdict():
    """Ядро §20.2: тип один, вердикт решает получатель."""
    policy = SandboxPolicy(
        apps=frozenset({"calc.exe"}), mouse=frozenset({"click"}))
    assert _sandbox(policy, "calc.exe").check(CLICK).allowed is True
    assert _sandbox(policy, "chrome.exe").check(CLICK).allowed is False


def test_unresolvable_target_blocks():
    policy = SandboxPolicy(
        apps=frozenset({"calc.exe"}), mouse=frozenset({"click"}))
    v = _sandbox(policy, None).check(CLICK)
    assert v.allowed is False and "resolve" in v.reason


def test_app_case_insensitive():
    policy = SandboxPolicy(
        apps=frozenset({"calc.exe"}), mouse=frozenset({"click"}))
    assert _sandbox(policy, "CALC.EXE").check(CLICK).allowed is True


def test_screen_capture_governed_by_screen_flag():
    policy = SandboxPolicy(screen=frozenset({"capture"}))
    assert _sandbox(policy, None).check(CAPTURE).allowed is True
    policy2 = SandboxPolicy()
    assert _sandbox(policy2, None).check(CAPTURE).allowed is False


def test_key_press_governed_by_keyboard_policy():
    policy = SandboxPolicy(
        apps=frozenset({"calc.exe"}), keyboard=frozenset({"press"}))
    assert _sandbox(policy, "calc.exe").check(PRESS).allowed is True
    policy2 = SandboxPolicy(
        apps=frozenset({"calc.exe"}), keyboard=frozenset({"type"}))
    assert _sandbox(policy2, "calc.exe").check(PRESS).allowed is False


# ── ActionQueue ──

def _run(coro):
    return asyncio.run(coro)


def test_queue_executes_allowed_and_emits():
    policy = SandboxPolicy(
        apps=frozenset({"calc.exe"}), mouse=frozenset({"click"}))
    q, executed, events = _queue(_sandbox(policy, "calc.exe"))

    async def scenario():
        v = await q.execute(CLICK)
        assert v.allowed is True
    _run(scenario())

    assert executed == [CLICK]
    assert [e.type for e in events] == ["ActionExecuted"]


def test_queue_blocks_and_does_not_execute():
    """Ядро exit criteria: блокировка не исполняется, ActionBlocked в лог."""
    policy = SandboxPolicy(apps=frozenset(), mouse=frozenset({"click"}))
    q, executed, events = _queue(_sandbox(policy, "calc.exe"))

    async def scenario():
        v = await q.execute(CLICK)
        assert v.allowed is False
    _run(scenario())

    assert executed == []
    assert [e.type for e in events] == ["ActionBlocked"]
    assert "not allowed" in events[0].payload["reason"]


def test_queue_serializes_actions():
    policy = SandboxPolicy(
        apps=frozenset({"calc.exe"}),
        mouse=frozenset({"click"}), keyboard=frozenset({"type"}))
    q, executed, _ = _queue(_sandbox(policy, "calc.exe"))

    async def scenario():
        await asyncio.gather(*[q.execute(a) for a in (
            CLICK, TYPE, CLICK, TYPE, CLICK,
        )])
    _run(scenario())

    assert [a.type for a in executed] == [
        ActionType.MOUSE_CLICK, ActionType.KEY_TYPE,
        ActionType.MOUSE_CLICK, ActionType.KEY_TYPE,
        ActionType.MOUSE_CLICK,
    ]


def test_policy_loads_from_yaml(tmp_path):
    path = tmp_path / "sandbox_policy.yaml"
    path.write_text(
        "apps: [calc.exe]\n"
        "actions:\n"
        "  mouse: [move, click]\n"
        "  keyboard: [type, press]\n"
        "  screen: [capture]\n",
        encoding="utf-8",
    )


    policy = SandboxPolicy.load(path)
    sb = _sandbox(policy, "calc.exe")
    assert sb.check(CLICK).allowed is True
    assert sb.check(TYPE).allowed is True
    assert sb.check(PRESS).allowed is True
    assert sb.check(CAPTURE).allowed is True

def test_system_key_bypasses_target_resolver():
    """Win/Cmd — системные, не имеют получателя-окна.
    Sandbox пропускает их без проверки target."""
    policy = SandboxPolicy(
        apps=frozenset(),              # ни одного разрешённого приложения
        keyboard=frozenset({"press"}),
        system_keys=frozenset({"win"}),
    )
    sb = _sandbox(policy, None)        # resolver вернёт None
    win_press = Action(type=ActionType.KEY_PRESS, key="win")
    assert sb.check(win_press).allowed is True


def test_regular_key_press_still_needs_target():
    """Enter — обычная клавиша, идёт в активное окно, target обязателен."""
    policy = SandboxPolicy(
        apps=frozenset({"calc.exe"}),
        keyboard=frozenset({"press"}),
        system_keys=frozenset({"win"}),
    )
    # calc.exe разрешён — Enter проходит
    assert _sandbox(policy, "calc.exe").check(PRESS).allowed is True
    # discord.exe не разрешён — Enter блокируется
    assert _sandbox(policy, "discord.exe").check(PRESS).allowed is False