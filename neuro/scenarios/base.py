"""neuro.scenarios.base — каркас сценариев (§4, §27).

scenarios/ импортирует body/ напрямую: правило «core не знает про body»
касается только core/. Здесь типы известны, Any не нужен.

Два канала событий:
    emit_event(type_, **payload)   — ScenarioStarted/Completed
    emit_step(step, phase)         — шаг, частный случай emit_event
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from neuro.body.body import Body
from neuro.body.locator import Rect, Target, TargetFinder
from neuro.body.sandbox import Action, ActionType, Verdict
from neuro.body.verify import Expectation, VerifyResult, VerifyVerdict
from neuro.core.events import Event, Priority, new_event

Emitter = Callable[[Event], Awaitable[None]]


class ScenarioError(Exception):
    """Шаг провален: блокировка, UNEXPECTED, retry исчерпан."""


class ScenarioPreempted(ScenarioError):
    """Прервано P0-событием между атомарными действиями (§27)."""


@dataclass
class ScenarioContext:
    body: Body
    find: TargetFinder
    emit: Emitter
    preemption_check: Callable[[], bool] | None = None
    name: str = "scenario"

    async def emit_event(self, type_: str, **payload) -> None:
        await self.emit(new_event(
            type_,
            payload={"scenario": self.name, **payload},
            priority=Priority.P2_TASK,
        ))

    async def emit_step(self, step: str, phase: str) -> None:
        await self.emit_event("ScenarioStep", step=step, phase=phase)

    async def locate(self, target: Target) -> Rect | None:
        return await asyncio.to_thread(self.find.find, target)

    async def read(self, target: Target) -> str | None:
        return await asyncio.to_thread(self.find.read_text, target)

    async def step(
        self, action: Action, expectation: Expectation, step: str,
    ) -> VerifyResult:
        if self.preemption_check and self.preemption_check():
            await self.emit_step(step, "preempted")
            raise ScenarioPreempted(f"{step}: preempted by P0 before start")

        await self.emit_step(step, "start")
        verdict, result = await self._attempt(action, expectation)
        if result.verdict in (VerifyVerdict.NO_CHANGE, VerifyVerdict.PARTIAL):
            await self.emit_step(step, "retry")
            verdict, result = await self._attempt(action, expectation)

        if not verdict.allowed:
            raise ScenarioError(f"{step}: blocked — {verdict.reason}")
        if result.verdict is VerifyVerdict.UNEXPECTED:
            raise ScenarioError(
                f"{step}: unexpected change "
                f"(in={result.changed_in:.4f} out={result.changed_out:.4f})")
        if result.verdict is not VerifyVerdict.MATCHED:
            raise ScenarioError(
                f"{step}: {result.verdict.value} after retry "
                f"(in={result.changed_in:.4f})")

        await self.emit_step(step, "done")
        return result

    async def _attempt(
        self, action: Action, expectation: Expectation,
    ) -> tuple[Verdict, VerifyResult]:
        """Snapshot → execute → verify. При блокировке — NO_CHANGE-заглушка
        (верификации не было; вызывающий step() поднимет ScenarioError)."""
        baseline = self.body.snapshot()
        verdict = await self.body.execute(action)
        if not verdict.allowed:
            dead = VerifyResult(
                verdict=VerifyVerdict.NO_CHANGE,
                changed_in=0.0, changed_out=0.0, polls=0, elapsed_s=0.0,
            )
            return verdict, dead
        return verdict, await self.body.verifier.verify(expectation, baseline)

    async def click_target(self, target: Target, step: str) -> Rect:
        rect = await self.locate(target)
        if rect is None:
            raise ScenarioError(f"{step}: target not found — {target}")
        cx, cy = rect.center
        await self.step(
            Action(type=ActionType.MOUSE_CLICK, x=cx, y=cy),
            Expectation(region=None), step)
        return rect