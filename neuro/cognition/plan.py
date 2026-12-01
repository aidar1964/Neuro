"""neuro.cognition.plan — декларативный план задачи (Phase 3, §30).

План = имя + цель + шаги. Шаг декларативен: kind (реестр обработчиков),
params, ожидание, safe_interrupt-маркер (§27.1), recovery-ссылки,
confidence. Сложность живёт в обработчиках шагов (handlers.py), план
остаётся документом. Шаги detect-then-act (идемпотентны) — это делает
возобновление безопасным: пропущенный Done-шаг перепроверяется при
необходимости.

Strict validation (§30): pydantic extra=forbid + структурные проверки
(уникальность id, существование recovery-ссылок, отсутствие циклов
recovery, kind в реестре).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PlanValidationError(ValueError):
    """План не прошёл строгую валидацию."""


def find_recovery_loop(
    edges: Mapping[str, Sequence[str]],
) -> list[str] | None:
    """Найти цикл recovery-ссылок и вернуть его путь [A, B, A].

    Recovery-ссылка на самого себя — тоже цикл. Неизвестные id здесь
    не ошибка: их проверяет Plan до вызова этой функции.
    """
    white, gray, black = 0, 1, 2
    color = {node: white for node in edges}
    parent: dict[str, str | None] = {}
    for root in edges:
        if color.get(root, white) != white:
            continue
        color[root] = gray
        parent[root] = None
        stack: list[tuple[str, int]] = [(root, 0)]
        while stack:
            node, index = stack[-1]
            refs = edges.get(node, ())
            if index < len(refs):
                stack[-1] = (node, index + 1)
                ref = refs[index]
                if color.get(ref, white) == gray:
                    path = []
                    current: str | None = node
                    while current is not None:
                        path.append(current)
                        if current == ref:
                            break
                        current = parent.get(current)
                    path.reverse()
                    return path + [ref]
                if color.get(ref, white) == white:
                    color[ref] = gray
                    parent[ref] = node
                    stack.append((ref, 0))
            else:
                color[node] = black
                stack.pop()
    return None


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1, max_length=64)
    kind: str = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)
    expectation: dict[str, Any] | None = None
    safe_interrupt: bool = False
    recovery_only: bool = False
    max_retries: int = Field(default=2, ge=1, le=5)
    recovery: tuple[str, ...] = ()
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1, max_length=64)
    goal: str = Field(min_length=1)
    steps: tuple[Step, ...] = Field(min_length=1)
    judge: dict[str, Any] | None = None
    created_by: str = "human"  # human | llm (второй движок, §37.2)

    @model_validator(mode="after")
    def _validate_structure(self) -> "Plan":
        ids = [step.id for step in self.steps]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise PlanValidationError(f"duplicate step ids: {duplicates}")
        known = set(ids)
        unknown = sorted({
            ref
            for step in self.steps
            for ref in step.recovery
            if ref not in known
        })
        if unknown:
            raise PlanValidationError(
                f"recovery references unknown steps: {unknown}")
        loop = find_recovery_loop(
            {step.id: step.recovery for step in self.steps})
        if loop is not None:
            raise PlanValidationError(
                f"recovery reference loop: {' -> '.join(loop)}")
        return self


def build_plan(**data: Any) -> Plan:
    """Конструирование плана с честным типом ошибки: pydantic оборачивает
    ValueError из валидаторов в свой ValidationError — разворачиваем
    обратно в PlanValidationError (единый тип для вызовов)."""
    import pydantic

    try:
        return Plan(**data)
    except pydantic.ValidationError as exc:
        raise PlanValidationError(str(exc)) from exc


def validate_plan_kinds(plan: Plan, known_kinds: set[str]) -> None:
    """kind проверяется вне модели: реестр обработчиков живёт в
    handlers.py, и schema-модуль не должен его импортировать."""
    unknown = sorted({s.kind for s in plan.steps if s.kind not in known_kinds})
    if unknown:
        raise PlanValidationError(f"unknown step kinds: {unknown}")
