"""neuro.cognition.runner — общий запуск плана как задачи (Phase 3/4).

Единая обвязка для любой задачи планера: жизненный цикл событий
(ScenarioStarted → VisionModeSelected → шаги → ScenarioCompleted),
контекст исполнения, судья плана (plan.judge). Calculator и Notepad —
просто разные планы над одним runner'ом.

Phase 4: до запуска — recall навыка (MemoryRecalled, «узнала задачу»);
после — запись навыка и эпизода (§8.1 provenance в момент записи).
Любая ошибка памяти не ломает задачу (сбой тетрадки ≠ сбой Нейро).
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from neuro.cognition.executor import PlanExecutor
from neuro.cognition.handlers import HandlerContext
from neuro.cognition.plan import Plan
from neuro.cognition.thoughts import thought_for
from neuro.persona.model import PersonaState, apply_growth
from neuro.emotion.engine import EmotionEngine
from neuro.persona.model import PersonaState, apply_growth
from neuro.memory import episodes, skills
from neuro.memory.relationships import RelationshipStore
from neuro.memory.store import MemoryStore
from neuro.scenarios.base import ScenarioContext, ScenarioError


async def _apply_persona_growth(ctx, persona, outcome, memory=None):
    """Рост личности (§7 Growth): медленный дрейф черт от опыта
    (успех укрепляет решимость, падения добавляют осторожностей)."""
    if persona is None:
        return
    applied = apply_growth(persona, outcome)
    await ctx.emit_event(
        "PersonaGrowthChanged",
        outcome=outcome,
        applied=applied,
        traits=persona.model_dump(),
    )
    if memory is not None:
        _safe(lambda: memory.save_persona(persona.model_dump()),
              "persona_save")
    return applied


def _safe(action, context: str) -> Any:
    """Сбой памяти не должен ломать задачу (§8: память — орган, не судья)."""
    try:
        return action()
    except Exception as exc:
        print(json.dumps({
            "event": "MemoryWriteFailed",
            "context": context,
            "error": str(exc)[:120],
        }, ensure_ascii=False))
        return None


async def run_plan(ctx: ScenarioContext,
                   plan: Plan,
                   handlers: dict[str, Any],
                   *,
                   eyes: str = "uia",
                   display_reader: Any = None,
                   resume_index: int = 0,
                   memory: MemoryStore | None = None,
                   emotion_engine: EmotionEngine | None = None,
                   thoughts_path=None,
                   relationships: "RelationshipStore | None" = None,
                   persona: "PersonaState | None" = None,
                   vision_viewer: Any = None) -> Any:
    live = bool(getattr(ctx.find, "is_live", False))
    await ctx.emit_event("ScenarioStarted")
    await ctx.emit_event(
        "VisionModeSelected",
        eyes=eyes,
        target_finder=type(ctx.find).__name__,
        display_reader=(
            "visual-target-finder" if eyes == "vision"
            else "tesseract" if live and eyes == "ocr"
            else "uia"
        ),
        execution_mode="live" if live else "headless",
        uia_required=live and eyes != "vision",
    )

    skill = None
    if memory is not None:
        skill = _safe(
            lambda: skills.recall(memory, plan.name, time.time()),
            "recall")
    if skill is not None:
        await ctx.emit_event(
            "MemoryRecalled",
            plan=plan.name,
            successes=skill.get("successes", 0),
            failures=skill.get("failures", 0),
            confidence=skill.get("confidence"),
            status=skill.get("status"),
        )

    route = [step.id for step in plan.steps]
    started_monotonic = time.monotonic()

    class _ThoughtContext:
        """Прокси ctx (§23): на каждое событие порождает PublicThought
        из события и эмоций. Raw reasoning физически не проходит —
        генератор видит только (event_type, payload, emotion)."""

        def __init__(self, inner, thoughts_path, emotion_snapshot):
            self._inner = inner
            self._thoughts_path = thoughts_path
            self._emotion_snapshot = emotion_snapshot

        def __getattr__(self, name):
            return getattr(self._inner, name)

        async def emit_event(self, type_, **payload):
            await self._inner.emit_event(type_, **payload)
            thought = thought_for(type_, payload,
                                  emotion=self._emotion_snapshot())
            if not thought:
                return
            await self._inner.emit_event("PublicThought", thought=thought)
            path = self._thoughts_path
            if path is not None:
                def append():
                    Path(path).parent.mkdir(parents=True, exist_ok=True)
                    with Path(path).open("a", encoding="utf-8") as f:
                        stamp = time.strftime("%H:%M:%S")
                        f.write(f"[{stamp}] {thought}\n")
                _safe(append, "thought_file")

    def _emotion_snapshot():
        return (emotion_engine.state.model_dump()
                if emotion_engine is not None else {})

    thoughts_proxy = (_ThoughtContext(ctx, thoughts_path, _emotion_snapshot)
                      if thoughts_path is not None else None)
    working_ctx = thoughts_proxy or ctx

    hc = HandlerContext(
        ctx=working_ctx, eyes=eyes, display_reader=display_reader, live=live,
        frustration_getter=(lambda: emotion_engine.frustration)
        if emotion_engine is not None else None,
        vision_viewer=vision_viewer)
    try:
        result = await PlanExecutor(
            hc, plan, handlers, start_index=resume_index).run()
    except Exception as exc:
        now = time.time()
        await _apply_persona_growth(ctx, persona, "failure", memory)
        if memory is not None:
            _safe(lambda: skills.record_failure(
                memory, plan.name, plan.goal, route,
                str(exc)[:200], now), "record_failure")
        if relationships is not None:
            _safe(lambda: relationships.touch(
                "Айдар", outcome="failure",
                note=f"план {plan.name}: падение", now=now),
                "relationship_touch")
        _safe(lambda: episodes.record_episode(
            memory,
            episode_id=f"{plan.name}-{int(now * 1000)}",
            timestamp=now, plan=plan.name, outcome="failure",
            error=str(exc)[:200],
            duration_s=round(
                time.monotonic() - started_monotonic, 2),
            route=route), "record_episode_failure")
        raise

    expected = None
    judge = plan.judge
    if judge and judge.get("kind") == "close_to":
        expected = judge["value"]
        if abs(result - expected) > judge["tolerance"]:
            failure = ScenarioError(
                f"plan {plan.name}: wrong result {result} != {expected}")
            await _apply_persona_growth(ctx, persona, "failure", memory)
            now = time.time()
            if memory is not None:
                _safe(lambda: skills.record_failure(
                    memory, plan.name, plan.goal, route,
                    str(failure)[:200], now), "record_failure")
            if relationships is not None:
                _safe(lambda: relationships.touch(
                    "Айдар", outcome="failure",
                    note=f"план {plan.name}: неверный результат", now=now),
                    "relationship_touch")
            _safe(lambda: episodes.record_episode(
                memory,
                episode_id=f"{plan.name}-{int(now * 1000)}",
                timestamp=now, plan=plan.name, outcome="failure",
                error=str(failure)[:200],
                duration_s=round(
                    time.monotonic() - started_monotonic, 2),
                route=route), "record_episode_failure")
            raise failure

    if memory is not None:
        now = time.time()
        _safe(lambda: skills.record_success(
            memory, plan.name, plan.goal, route, now), "record_success")
        await _apply_persona_growth(ctx, persona, "success", memory)
        if relationships is not None:
            _safe(lambda: relationships.touch(
                "Айдар", creator=True, outcome="success",
                note=f"план {plan.name}: успех", now=now),
                "relationship_touch")
        episode = _safe(lambda: episodes.record_episode(
            memory,
            episode_id=f"{plan.name}-{int(now * 1000)}",
            timestamp=now, plan=plan.name, outcome="success",
            duration_s=round(time.monotonic() - started_monotonic, 2),
            route=route, result=result), "record_episode_success")
        if episode is not None:
            await ctx.emit_event(
                "MemoryRecorded",
                plan=plan.name,
                outcome="success",
                episode=episode["id"],
            )

    await ctx.emit_event(
        "ScenarioCompleted", result=result, expected=expected)
    return result
