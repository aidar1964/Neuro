"""neuro.body.executor — композитный роутер по ActionType."""
from __future__ import annotations

from collections.abc import Awaitable, Callable

from neuro.body.sandbox import Action, ActionType

Executor = Callable[[Action], Awaitable[None]]


def make_composite_executor(executors: dict[ActionType, Executor]) -> Executor:
    if not executors:
        raise ValueError("composite executor requires at least one sub-executor")

    async def execute(action: Action) -> None:
        if action.type not in executors:
            raise ValueError(
                f"no executor registered for action type: {action.type.value}")
        await executors[action.type](action)

    return execute