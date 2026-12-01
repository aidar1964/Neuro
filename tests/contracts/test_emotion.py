"""Contract tests: Phase 5 — движок эмоций, редьюсер, хуки §11.1."""
from __future__ import annotations

import asyncio

import pytest

from neuro.core.state import NeuroState
from neuro.emotion.engine import EmotionEngine
from neuro.core.events import Event
from neuro.scenarios.base import ScenarioError


def _engine() -> EmotionEngine:
    return EmotionEngine()


def test_failure_raises_frustration_and_drops_valence():
    engine = _engine()
    before = (engine.state.frustration, engine.state.valence)

    engine.observe("PlanStepFailed", now=100.0)

    assert engine.state.frustration > before[0]
    assert engine.state.valence < before[1]


def test_success_raises_valence_and_drops_frustration():
    engine = _engine()
    engine.observe("PlanStepFailed", now=100.0)  # разозлились
    engine.observe("ScenarioCompleted", now=101.0)  # успех

    assert engine.state.valence > 0
    assert engine.state.frustration < 0.3


def test_verification_matched_builds_confidence():
    engine = _engine()
    before = engine.state.confidence
    engine.observe("VerificationCompleted", now=100.0)
    assert engine.state.confidence > before


def test_memory_recalled_is_pleasant():
    engine = _engine()
    before = engine.state.valence
    engine.observe("MemoryRecalled", now=100.0)
    assert engine.state.valence > before


def test_components_stay_within_limits():
    engine = _engine()
    for _ in range(20):
        engine.observe("ActionBlocked", now=engine.state.updated_at + 5)
        engine.observe("ScenarioCompleted", now=engine.state.updated_at + 5)
    assert -1.0 <= engine.state.valence <= 1.0
    assert 0.0 <= engine.state.frustration <= 1.0
    assert 0.0 <= engine.state.confidence <= 1.0


def test_decay_pulls_toward_baseline_after_idle():
    engine = _engine()
    engine.observe("PlanStepFailed", now=100.0)
    frustrated = engine.state.frustration

    engine.observe("LoopReady", now=100.0 + 3600)  # час спустя, ничего не произошло
    assert engine.state.frustration < frustrated  # затухло к базовой линии


def test_changed_detects_and_resets():
    engine = _engine()
    assert not engine.changed()  # старт = базовая линия
    engine.observe("PlanStepFailed", now=100.0)
    assert engine.changed()
    engine.mark_emitted()
    assert not engine.changed()


def test_unknown_event_types_do_not_shift_emotions():
    engine = _engine()
    engine.observe("SnapshotSaved", now=100.0)  # decay no-op (уже на базе)
    after = engine.state.model_copy()
    assert after.valence == 0.0
    assert after.frustration == 0.0
    assert after.confidence == 0.5


# ─── Редьюсер NeuroState.emotion ───


def test_state_reducer_stores_emotion_snapshot():
    state = NeuroState()
    state.apply(Event(id=0, timestamp=100.0, type="EmotionChanged",
                      priority=3, payload={
                          "valence": 0.2, "arousal": 0.3,
                          "frustration": 0.4, "confidence": 0.6,
                          "curiosity": 0.5, "attention_need": 0.3}))
    assert state.emotion["valence"] == 0.2
    assert state.emotion["frustration"] == 0.4
    assert state.emotion["updated_at"] == 100.0


# ─── Хук 1: frustration -> recovery пропускается ───


class _FrustratedHC:
    """Утиная утка: hc с управляемым frustration и вызывающими шагами."""

    def __init__(self, frustration: float):
        self._frustration = frustration
        self.events: list[dict] = []

    async def emit_event(self, type_, **payload):
        self.events.append({"type": type_, **payload})

    def frustration(self):
        return self._frustration


def _flaky_plan():
    from neuro.cognition.plan import Plan, Step

    return Plan(name="flaky", goal="g", steps=[
        Step(id="only", kind="only", max_retries=3,
             recovery=["recovery"]),
        Step(id="recovery", kind="only", recovery_only=True),
    ])


def test_frustration_skips_recovery_patience_spent():
    from neuro.cognition.executor import PlanExecutor

    calls: list[str] = []
    hc = _FrustratedHC(frustration=0.9)

    async def handler(hc, step):
        calls.append(step.id)
        raise ScenarioError("boom")

    executor = PlanExecutor(hc, _flaky_plan(), {"only": handler})
    with pytest.raises(ScenarioError, match="patience spent"):
        asyncio.run(executor.run())

    recovery_calls = [c for c in calls if c == "recovery"]
    assert recovery_calls == [], "recovery не должен выполняться при frustration >= 0.6"


def test_low_frustration_still_runs_recovery():
    from neuro.cognition.executor import PlanExecutor

    calls: list[str] = []
    hc = _FrustratedHC(frustration=0.2)
    attempts = {"n": 0}

    async def handler(hc, step):
        calls.append(step.id)
        if step.id == "only":
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise ScenarioError("flaky failure")
        return "ok"

    executor = PlanExecutor(hc, _flaky_plan(),
                            {"only": handler})
    result = asyncio.run(executor.run())
    assert result == "ok"
    assert "recovery" in calls  # recovery отработал при низком frustration
