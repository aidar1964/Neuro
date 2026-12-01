"""CalculatorScenarioReplayable — exit-критерий Phase 1 (§30, §39.2).

Уровень Runtime: полный boot → сценарий → shutdown через единый канал
(log → state → bus). Mock body + mock finder — ни окна, ни мыши, ни COM.

MockFinder эмулирует живой престейт «Обычный режим, меню закрыто»:
«Инженерный» появляется в дереве только после клика по гамбургеру.
Гамбургер — toggle: MockBody инвертирует menu_open на каждый клик,
как в живом калькуляторе.
"""
from __future__ import annotations

import asyncio
import math

from PIL import Image

from neuro.body.locator import Rect, Target
from neuro.body.sandbox import Action, ActionType, Verdict
from neuro.body.verify import VerifyResult, VerifyVerdict
from neuro.core.event_log import EventLog
from neuro.core.events import EventBus
from neuro.core.identity import IdentityCore
from neuro.core.loop import Runtime
from neuro.core.snapshot import SnapshotStore
from neuro.core.state import RuntimeStatus
from neuro.scenarios import calculator

EXPECTED = math.cos(math.radians(40))


class MockFinder:
    """Глаза с состоянием: пункт «Инженерный» виден только при
    открытом меню навигации."""

    def __init__(self) -> None:
        self.menu_open = False

    def find(self, target: Target) -> Rect | None:
        if target == calculator.TOGGLE_NAV:
            return Rect(900, 120, 980, 160)
        if target == calculator.DISPLAY:
            return Rect(400, 100, 700, 160)  # ← добавлено
        if target == calculator.SCIENTIFIC:
            return Rect(40, 200, 240, 240) if self.menu_open else None
        if target in (calculator.COS, calculator.EQUALS):
            return Rect(300, 300, 360, 340)
        return None

    def read_text(self, target: Target) -> str | None:
        if target == calculator.DISPLAY:
            return f"Display is {EXPECTED:.15f}"
        return None

class MockVerifier:
    async def verify(self, expectation, baseline) -> VerifyResult:
        return VerifyResult(verdict=VerifyVerdict.MATCHED,
                            changed_in=0.5, changed_out=0.0,
                            polls=1, elapsed_s=0.0)


class MockBody:
    """Тело без мира: всё разрешено, всё записано. Каждый клик —
    toggle меню (поведение гамбургера)."""

    def __init__(self, finder: MockFinder) -> None:
        self.executed: list[Action] = []
        self.verifier = MockVerifier()
        self._finder = finder

    def snapshot(self) -> Image.Image:
        return Image.new("RGB", (64, 64), "black")

    async def execute(self, action: Action) -> Verdict:
        self.executed.append(action)
        if action.type == ActionType.MOUSE_CLICK:
            self._finder.menu_open = not self._finder.menu_open
        return Verdict(allowed=True)


def _build(tmp_path):
    cfg, data = tmp_path / "config", tmp_path / "data"
    cfg.mkdir()
    data.mkdir()
    identity = cfg / "identity.yaml"
    integrity = data / "identity.sha256"
    identity.write_text(
        "name: Neuro\ncreator: Test\norigin: test rig\nidentity_version: 1\n",
        encoding="utf-8")
    IdentityCore.from_config(identity).reseed(integrity)

    finder = MockFinder()
    body = MockBody(finder)
    runtime = Runtime(
        log=EventLog(data / "event_log" / "events.jsonl"),
        snapshot_store=SnapshotStore(data / "snapshots"),
        identity_config=identity,
        identity_integrity=integrity,
        bus=EventBus(),
        body_factory=lambda rt: body,
        scenario_hook=(calculator.run, finder, "calculator"),
    )
    return runtime, body, data


def test_calculator_scenario_replayable(tmp_path):
    runtime, body, data = _build(tmp_path)
    asyncio.run(runtime.run())

    events = list(EventLog(data / "event_log" / "events.jsonl").read_all())
    types = [e.type for e in events]

    # Boot-последовательность (§30 Phase 0) и корректный финал.
    assert types[0] == "Started"
    assert "IdentityLoaded" in types
    assert "LoopReady" in types
    # shutdown(): сначала SystemShutdown, затем SnapshotSaved(shutdown).
    assert types[-2:] == ["SystemShutdown", "SnapshotSaved"]
    assert types.count("SnapshotSaved") >= 2  # boot + shutdown
    assert "ScenarioFailed" not in types

    # Инвариант id: строго монотонны.
    ids = [e.id for e in events]
    assert all(b > a for a, b in zip(ids, ids[1:])), "id немонотонны"

    # Сценарий дошёл до конца с математически верным результатом.
    completed = [e for e in events if e.type == "ScenarioCompleted"]
    assert len(completed) == 1
    assert abs(completed[0].payload["result"] - EXPECTED) < 1e-9

    # Шаги закрываются: start → done, без повторов и висячих.
    open_steps: set[str] = set()
    for e in events:
        if e.type != "ScenarioStep":
            continue
        assert e.payload["scenario"] == "calculator"
        step, phase = e.payload["step"], e.payload["phase"]
        if phase == "start":
            assert step not in open_steps, f"re-start без done: {step}"
            open_steps.add(step)
        elif phase == "done":
            assert step in open_steps, f"done без start: {step}"
            open_steps.discard(step)
    assert not open_steps, f"висячие шаги: {sorted(open_steps)}"

    # Human Mode (§5, §19): меню → Инженерный, без alt+2.
        # Human Mode (§5, §19): меню → Инженерный, очистка перед вводом.
    keys = [a.key for a in body.executed if a.type == ActionType.KEY_PRESS]
    assert keys == ["win", "enter", "esc"]  # esc: clear_display
    chars = [a.char for a in body.executed if a.type == ActionType.KEY_TYPE]
    assert chars == list("калькулятор") + ["4", "0"]
    clicks = [a for a in body.executed if a.type == ActionType.MOUSE_CLICK]
    assert len(clicks) == 4  # nav, scientific, cos, equals
    assert all(a.x is not None and a.y is not None for a in clicks)


def test_restore_deterministic(tmp_path):
    runtime, _, data = _build(tmp_path)
    asyncio.run(runtime.run())

    log = EventLog(data / "event_log" / "events.jsonl")
    store = SnapshotStore(data / "snapshots")

    # Один и тот же лог → одно и то же состояние, сколько ни replay
    # (§9.3: reducer живёт только на event.timestamp).
    first = store.restore(log).model_dump_json()
    second = store.restore(log).model_dump_json()
    assert first == second

    state = store.restore(log)
    assert state.identity.loaded is True
    assert state.runtime.status is RuntimeStatus.SLEEP
    assert state.runtime.started_at is not None
    assert state.runtime.last_snapshot_at is not None