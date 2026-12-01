"""neuro.cognition.executor — исполнение декларативного плана (Phase 3).

Порядок: на границе шага, помеченного safe_interrupt, P0-событие
останавливает план (PlanPaused + ScenarioPreempted, §27.1 — только в
safe точках, только между атомарными действиями). Шаг упал → recovery-
цепочка → повтор; не вышел — ScenarioError. Прогресс пишется событиями
в NeuroState.focus (редьюсер) и живёт в snapshot — основа resume.

Все действия идут через ctx.body.execute / ctx.step → ActionQueue и
sandbox (Guardian-veto сохраняется, обходного пути нет, §20/§27).

LLM-созданный план (created_by=llm) дополнительно живёт под жёсткими
границами: wall-clock проверяется только между атомарными шагами
(§27.1), max_retries и общее число recovery-повторов ограничены
константами llm_planner; превышение — ScenarioError + событие
LLMPlanLimitViolation, а не тихий цикл.
"""
from __future__ import annotations

import time
from typing import Any, Awaitable, Callable

from neuro.cognition.llm_planner import (
    MAX_PLAN_SECONDS,
    MAX_PLAN_STEPS,
    MAX_STEP_RETRIES,
    MAX_TOTAL_RECOVERY_REPEATS,
)
from neuro.cognition.plan import Plan, Step, validate_plan_kinds
from neuro.scenarios.base import ScenarioContext, ScenarioError, ScenarioPreempted

Handler = Callable[[Any, Step], Awaitable[Any]]


class PlanExecutor:
    def __init__(
        self,
        hc: Any,
        plan: Plan,
        handlers: dict[str, Handler],
        *,
        start_index: int = 0,
    ) -> None:
        # hc — контекст исполнения обработчиков (HandlerContext).
        # Утиная типизация: hc обязан уметь emit_event() и
        # preemption_check(); устройство hc executor'у неизвестно.
        self.hc = hc
        self.plan = plan
        self.handlers = handlers
        self.start_index = start_index
        self._llm_limited = plan.created_by == "llm"
        self._started_at = time.monotonic()
        self._recovery_repeats = 0

    async def _emit_limit(
        self,
        reason: str,
        detail: str,
        *,
        step: str | None = None,
        limit: float | int | None = None,
        actual: float | int | None = None,
    ) -> None:
        """Граница LLM-плана нарушена: событие в Event Log + отказ."""
        await self.hc.emit_event(
            "LLMPlanLimitViolation",
            plan=self.plan.name,
            reason=reason,
            step=step,
            limit=limit,
            actual=actual,
            detail=detail[:200],
        )
        raise ScenarioError(f"plan {self.plan.name!r}: {detail}")

    async def _check_time_budget(self, *, step: str | None = None) -> None:
        """Wall-clock LLM-плана: только между атомарными шагами (§27.1)."""
        if not self._llm_limited:
            return
        elapsed = time.monotonic() - self._started_at
        if elapsed > MAX_PLAN_SECONDS:
            await self._emit_limit(
                "time_budget",
                f"time budget exceeded: {elapsed:.1f}s > "
                f"{MAX_PLAN_SECONDS:.0f}s",
                step=step,
                limit=MAX_PLAN_SECONDS,
                actual=round(elapsed, 3),
            )

    async def _check_static_limits(self) -> None:
        if not self._llm_limited:
            return
        if len(self.plan.steps) > MAX_PLAN_STEPS:
            await self._emit_limit(
                "plan_too_long",
                f"plan has {len(self.plan.steps)} steps; "
                f"limit is {MAX_PLAN_STEPS}",
                limit=MAX_PLAN_STEPS,
                actual=len(self.plan.steps),
            )
        over = [
            (item.id, item.max_retries) for item in self.plan.steps
            if item.max_retries > MAX_STEP_RETRIES
        ]
        if over:
            await self._emit_limit(
                "retry_budget",
                f"max_retries above {MAX_STEP_RETRIES}: {over}",
                limit=MAX_STEP_RETRIES,
                actual=max(item.max_retries for item in self.plan.steps),
            )

    async def run(self) -> Any:
        validate_plan_kinds(self.plan, set(self.handlers))
        self._started_at = time.monotonic()
        self._recovery_repeats = 0
        await self._check_static_limits()
        await self.hc.emit_event(
            "PlanStarted",
            plan=self.plan.name,
            goal=self.plan.goal,
            steps=len(self.plan.steps),
            created_by=self.plan.created_by,
        )
        if self.start_index:
            await self.hc.emit_event(
                "PlanResumed", plan=self.plan.name, index=self.start_index)

        result: Any = None
        for index in range(self.start_index, len(self.plan.steps)):
            step = self.plan.steps[index]
            if step.recovery_only:
                continue
            if (step.safe_interrupt
                    and self.hc.preemption_check
                    and self.hc.preemption_check()):
                await self.hc.emit_event(
                    "PlanPaused",
                    plan=self.plan.name,
                    next_index=index,
                    next_step=step.id,
                )
                raise ScenarioPreempted(
                    f"plan {self.plan.name!r} paused before {step.id!r}")
            await self._check_time_budget(step=step.id)
            result = await self._run_step(step, index)
        if self._llm_limited:
            await self._check_time_budget()
        return result

    async def _run_step(self, step: Step, index: int) -> Any:
        handler = self.handlers[step.kind]
        await self.hc.emit_event(
            "PlanStepStarted",
            plan=self.plan.name,
            step=step.id,
            kind=step.kind,
            index=index,
            confidence=step.confidence,
        )
        last_error: Exception | None = None
        for attempt in range(1, step.max_retries + 1):
            await self._check_time_budget(step=step.id)
            try:
                result = await handler(self.hc, step)
                await self.hc.emit_event(
                    "PlanStepDone",
                    plan=self.plan.name,
                    step=step.id,
                    index=index,
                    attempt=attempt,
                )
                return result
            except ScenarioPreempted:
                raise
            except Exception as exc:  # noqa: BLE001 — recovery решает по факту
                last_error = exc
                await self.hc.emit_event(
                    "PlanStepFailed",
                    plan=self.plan.name,
                    step=step.id,
                    kind=step.kind,
                    attempt=attempt,
                    error=str(exc)[:200],
                )
                if attempt < step.max_retries or step.recovery:
                    await self._run_recovery(step)
        raise last_error if last_error else AssertionError(
            f"step {step.id!r} failed without an error")

    async def _run_recovery(self, step: Step) -> None:
        """Recovery-цепочка: фоллбек-шаги; их собственные провалы не
        затирают причину исходного шага (ошибка решает финал).
        Хук §11.1: frustration >= 0.6 -> терпение кончилось, recovery
        пропускается — план громко падает вместо вежливых повторов."""
        getter = getattr(self.hc, "frustration", None)
        frustration = float(getter()) if callable(getter) else 0.0
        if frustration >= 0.6:
            await self.hc.emit_event(
                "PatienceSpent",
                plan=self.plan.name,
                step=step.id,
                frustration=round(frustration, 2),
            )
            raise ScenarioError(
                f"{step.id}: frustration {frustration:.2f} >= 0.6 — "
                f"recovery skipped (patience spent)")
        by_id = {s.id: s for s in self.plan.steps}
        for ref in step.recovery:
            if self._llm_limited:
                await self._check_time_budget(step=step.id)
                if self._recovery_repeats >= MAX_TOTAL_RECOVERY_REPEATS:
                    await self._emit_limit(
                        "recovery_budget",
                        f"recovery repeats above "
                        f"{MAX_TOTAL_RECOVERY_REPEATS}",
                        step=step.id,
                        limit=MAX_TOTAL_RECOVERY_REPEATS,
                        actual=self._recovery_repeats + 1,
                    )
                self._recovery_repeats += 1
            recovery_step = by_id[ref]
            try:
                await self.hc.emit_event(
                    "PlanRecoveryStarted",
                    plan=self.plan.name,
                    step=step.id,
                    recovery=recovery_step.id,
                )
                await self.handlers[recovery_step.kind](self.hc, recovery_step)
            except Exception as exc:  # noqa: BLE001
                await self.hc.emit_event(
                    "PlanRecoveryFailed",
                    plan=self.plan.name,
                    step=step.id,
                    recovery=recovery_step.id,
                    error=str(exc)[:200],
                )
