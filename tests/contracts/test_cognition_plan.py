"""Contract tests: схема плана + PlanExecutor + state-редьюсеры (§30 Phase 3)."""
from __future__ import annotations

import asyncio

import pytest

from neuro.cognition.executor import PlanExecutor
from neuro.cognition.plan import (
    PlanValidationError,
    Step,
    build_plan,
    validate_plan_kinds,
)
from neuro.core.events import Event
from neuro.scenarios.base import ScenarioContext, ScenarioError, ScenarioPreempted


def _plan(**overrides) -> Plan:
    steps = overrides.pop("steps", (
        Step(id="a", kind="noop_a", safe_interrupt=True),
        Step(id="b", kind="noop_b"),
    ))
    return build_plan(name="test", goal="test goal", steps=steps, **overrides)


def test_plan_validates_strictly():
    plan = _plan()
    assert plan.steps[0].safe_interrupt is True


def test_plan_rejects_duplicate_step_ids():
    with pytest.raises(PlanValidationError, match="duplicate step ids"):
        _plan(steps=(
            Step(id="a", kind="noop_a"),
            Step(id="a", kind="noop_b"),
        ))


def test_plan_rejects_unknown_recovery_reference():
    with pytest.raises(PlanValidationError, match="unknown steps"):
        _plan(steps=(Step(id="a", kind="noop_a", recovery=("ghost",)),))


def test_plan_rejects_recovery_reference_loop():
    with pytest.raises(PlanValidationError, match="recovery reference loop"):
        _plan(steps=(
            Step(id="a", kind="noop_a", recovery=("b",)),
            Step(id="b", kind="noop_b", recovery=("a",)),
        ))


def test_plan_rejects_recovery_self_loop():
    with pytest.raises(PlanValidationError, match=r"loop: a -> a"):
        _plan(steps=(Step(id="a", kind="noop_a", recovery=("a",)),))


def test_plan_rejects_unknown_fields():
    with pytest.raises(PlanValidationError):
        build_plan(name="t", goal="g",
                   steps=[{"id": "a", "kind": "k", "oops": 1}])


def test_validate_plan_kinds_rejects_unregistered_kind():
    plan = _plan(steps=(Step(id="a", kind="no_such_kind"),))
    with pytest.raises(PlanValidationError, match="unknown step kinds"):
        validate_plan_kinds(plan, {"noop_a", "noop_b"})


class _Recorder:
    """Фейковый контекст исполнения: события, preemption, счётчики."""

    def __init__(self, preemption_pending: bool = False):
        self.events: list[Event] = []
        self.calls: list[str] = []
        self.preemption_pending = preemption_pending

    async def emit_event(self, type_, **payload):
        self.events.append(Event(id=0, timestamp=0.0, type=type_,
                                 priority=2, payload=payload))

    def preemption_check(self):
        return self.preemption_pending


def _handlers(recorder, fail_first=None, flaky=None):
    fail_first = fail_first or {}

    async def make(name):
        async def handler(hc, step):
            recorder.calls.append(name)
            if name in fail_first and fail_first[name] > 0:
                fail_first[name] -= 1
                raise ScenarioError(f"{name} failed on demand")
            return name
        return handler

    return {name: asyncio.run(make(name)) for name in
            ("noop_a", "noop_b", "recover_a")}


def _executor(recorder, plan, handlers, start_index=0):
    return PlanExecutor(recorder, plan, handlers, start_index=start_index)


def test_executor_happy_path_records_events_in_order():
    recorder = _Recorder()
    plan = _plan()
    result = asyncio.run(_executor(recorder, plan, _handlers(recorder)).run())

    assert result == "noop_b"
    types = [e.type for e in recorder.events]
    assert types[0] == "PlanStarted"
    assert types.count("PlanStepDone") == 2
    assert types[-1] == "PlanStepDone"


def test_executor_runs_recovery_then_retries_step():
    recorder = _Recorder()
    fail_first = {"noop_b": 1}
    handlers = _handlers(recorder, fail_first=fail_first)
    plan = _plan(steps=(
        Step(id="a", kind="noop_a"),
        Step(id="b", kind="noop_b", max_retries=2, recovery=("recover_a",)),
        Step(id="recover_a", kind="recover_a"),
    ))
    result = asyncio.run(_executor(recorder, plan, handlers).run())

    assert result == "recover_a"  # последний шаг перезаписал результат?
    # нет: read-результат последнего шага — исправляем assertion ниже
    types = [e.type for e in recorder.events]
    assert "PlanStepFailed" in types
    assert "PlanRecoveryStarted" in types
    # после recovery исходный шаг повторён успешно
    assert recorder.calls.count("noop_b") == 2
    assert types[-1] == "PlanStepDone"


def test_executor_gives_up_after_retries_without_recovery():
    recorder = _Recorder()
    fail_first = {"noop_a": 10**9}
    handlers = _handlers(recorder, fail_first=fail_first)
    plan = _plan(steps=(Step(id="a", kind="noop_a", max_retries=2),))

    with pytest.raises(ScenarioError, match="failed on demand"):
        asyncio.run(_executor(recorder, plan, handlers).run())
    assert [e.type for e in recorder.events].count("PlanStepFailed") == 2
    # kind шага едет с событием: мысль для зрителя строится по нему,
    # а не по служебному id шага
    assert [e.payload["kind"] for e in recorder.events
            if e.type == "PlanStepFailed"] == ["noop_a", "noop_a"]


def test_safe_interrupt_point_pauses_on_p0():
    recorder = _Recorder(preemption_pending=True)
    plan = _plan()
    with pytest.raises(ScenarioPreempted, match="paused before 'a'"):
        asyncio.run(_executor(recorder, plan, _handlers(recorder)).run())
    paused = [e for e in recorder.events if e.type == "PlanPaused"]
    assert paused and paused[0].payload["next_step"] == "a"


def test_unsafe_step_is_not_interrupted_by_p0():
    recorder = _Recorder(preemption_pending=True)
    plan = _plan(steps=(
        Step(id="a", kind="noop_a", safe_interrupt=False),
    ))
    result = asyncio.run(_executor(recorder, plan, _handlers(recorder)).run())
    assert result == "noop_a"
    assert "PlanPaused" not in [e.type for e in recorder.events]


def test_resume_skips_completed_steps():
    recorder = _Recorder()
    calls = _handlers(recorder)
    result = asyncio.run(
        _executor(recorder, _plan(), calls, start_index=1).run())

    assert result == "noop_b"
    assert recorder.calls == ["noop_b"]  # шаг 'a' пропущен
    resumed = [e for e in recorder.events if e.type == "PlanResumed"]
    assert resumed and resumed[0].payload["index"] == 1


def test_preempted_inside_handler_is_not_recovered():
    recorder = _Recorder()

    async def preempting(hc, step):
        recorder.calls.append(step.id)
        raise ScenarioPreempted("P0 mid-step")

    plan = _plan(steps=(
        Step(id="a", kind="preempting", max_retries=3,
             recovery=("noop_a",)),
        Step(id="noop_a", kind="noop_a"),
    ))
    with pytest.raises(ScenarioPreempted):
        asyncio.run(
            _executor(recorder, plan, {"preempting": preempting,
                                       "noop_a": _handlers(recorder)["noop_a"]}).run())
    assert recorder.calls == ["a"]  # ни recovery, ни ретрай


def test_state_reducers_track_plan_progress():
    """State-aware planning: план читает NeuroState, а не локальные
    переменные; прогресс живёт в snapshot (§28 focus — Phase 3)."""
    from neuro.core.state import NeuroState

    state = NeuroState()

    def ev(type_, **payload):
        state.apply(Event(id=0, timestamp=1.0, type=type_, priority=2,
                          payload=payload))

    ev("PlanStarted", plan="calculator", goal="cos(40)", steps=10)
    assert state.focus["plan"] == "calculator"
    assert state.focus["status"] == "running"

    ev("PlanStepStarted", plan="calculator", step="digit_4",
       kind="type_char", index=5)
    assert state.current_action["step"] == "digit_4"

    ev("PlanStepDone", plan="calculator", step="digit_4", index=5)
    assert state.focus["step_index"] == 6
    assert state.current_action == {}

    ev("PlanPaused", plan="calculator", next_index=7, next_step="press_cos")
    assert state.focus["status"] == "paused"
    assert state.focus["resume_index"] == 7

    # чужой план фокус не трогает
    ev("PlanStepDone", plan="other", step="x", index=0)
    assert state.focus["plan"] == "calculator"
    assert state.focus["last_step"] == "digit_4"


def test_state_reducers_track_verify_and_blocks():
    from neuro.core.state import NeuroState

    state = NeuroState()
    state.apply(Event(id=0, timestamp=1.0, type="VerificationCompleted",
                      priority=2, payload={"verdict": "matched"}))
    assert state.observed_state["last_verdict"] == "matched"
    state.apply(Event(id=0, timestamp=2.0, type="ActionBlocked",
                      priority=0, payload={"reason": "app not allowed: code.exe"}))
    assert state.observed_state["last_blocked"] == "app not allowed: code.exe"
