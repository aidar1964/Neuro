"""neuro.body.action_queue — body mutex + единый путь исполнения (§27)."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from neuro.body.sandbox import Action, Sandbox, Verdict
from neuro.core.events import Event, Priority, new_event

Executor = Callable[[Action], Awaitable[None]]
Emitter = Callable[[Event], Awaitable[None]]


class ActionQueue:
    """Единственный исполнитель физических действий. Обойти очередь =
    обойти sandbox — такого пути в коде нет."""

    def __init__(self, sandbox: Sandbox, executor: Executor, emit: Emitter) -> None:
        self._sandbox = sandbox
        self._executor = executor
        self._emit = emit
        self._mutex = asyncio.Lock()

    async def execute(self, action: Action) -> Verdict:
        async with self._mutex:
            verdict = self._sandbox.check(action)

            if not verdict.allowed:
                await self._emit(new_event(
                    "ActionBlocked",
                    payload={
                        "action": action.model_dump(mode="json"),
                        "reason": verdict.reason,
                    },
                    priority=Priority.P0_SAFETY,
                ))
                return verdict

            try:
                await self._executor(action)
            except Exception as exc:
                await self._emit(new_event(
                    "ActionFailed",
                    payload={
                        "action": action.model_dump(mode="json"),
                        "error": str(exc)[:120],
                    },
                    priority=Priority.P2_TASK,
                ))
                raise

            await self._emit(new_event(
                "ActionExecuted",
                payload={"action": action.model_dump(mode="json")},
                priority=Priority.P2_TASK,
            ))
            return verdict