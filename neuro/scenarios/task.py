"""neuro.scenarios.task — свободная задача своими словами (--task).

Человек пишет цель обычными словами, локальная модель (LM Studio)
составляет план, Neuro исполняет его тем же run_plan, что и готовые
сценарии: лимиты LLM-плана, эмоции и мысли для зрителя — без изменений.
Что модели можно, а что нет, решает код (llm_policy), а не её вежливость.

Порядок сознательный: модель грузится, думает и ВЫГРУЖАЕТСЯ до первого
действия — видеокарта занята только пока Neuro придумывает план, а
действует она уже с чистой видеопамятью.

«Тетрадь» памяти для свободных задач не ведётся: у цели своими словами
нет устойчивого имени (кириллица схлопывается в один ключ llm-task),
записи разных задач смешались бы.
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

from neuro.cognition.handlers import HANDLERS
from neuro.cognition.llm import GLMClient, LLMAPIError
from neuro.cognition.llm_planner import make_plan
from neuro.cognition.local_llm import UNLOAD_TTL_SECONDS, LmStudio
from neuro.cognition.runner import run_plan
from neuro.scenarios.base import ScenarioContext, ScenarioError, ScenarioPreempted

LOADING_THOUGHT = "Настраиваю мозги, секунду..."
THINKING_THOUGHT = "Дай-ка подумаю, как это сделать..."


def _print_plan(plan) -> None:
    """Составленный план — в консоль до исполнения: человек видит, что
    модель собралась сделать, пока Нейро ещё не начала."""
    print(json.dumps({"task_plan": [
        {"id": step.id, "kind": step.kind, "params": step.params}
        for step in plan.steps]}, ensure_ascii=False))


async def run(
    ctx: ScenarioContext,
    goal: str,
    *,
    client: GLMClient,
    lm: LmStudio,
    emit: Callable | None = None,
    plan_only: bool = False,
    keep_model_minutes: int = 0,
    eyes: str = "ocr",
    display_reader: Any = None,
    emotion_engine: Any = None,
    thoughts_path=None,
    persona: Any = None,
) -> Any:
    """emit — синхронный приёмник Event (EventLog.append): отказы модели
    пишутся в журнал как LLMPlanRejected. keep_model_minutes > 0 — модель
    остаётся в памяти на N минут (серия задач подряд), иначе выгружается
    сразу после планирования."""
    if ctx.preemption_check and ctx.preemption_check():
        raise ScenarioPreempted("task: preempted by P0 before planning")

    await ctx.emit_event("PublicThought", thought=LOADING_THOUGHT)
    await ctx.emit_step("prepare_model", "start")
    ttl = (keep_model_minutes * 60 if keep_model_minutes > 0
           else UNLOAD_TTL_SECONDS)
    try:
        await asyncio.to_thread(lm.ensure_server)
        loaded_here = await asyncio.to_thread(lm.ensure_model, ttl)
    except BaseException:
        await ctx.emit_step("prepare_model", "failed")
        raise
    await ctx.emit_step("prepare_model", "done")

    await ctx.emit_event("PublicThought", thought=THINKING_THOUGHT)
    try:
        plan = await asyncio.to_thread(
            make_plan, goal, client.chat, known_kinds=set(HANDLERS),
            emit=emit)
    except LLMAPIError as exc:
        raise ScenarioError(f"local model unavailable: {exc}") from exc
    finally:
        if loaded_here and keep_model_minutes <= 0:
            await asyncio.to_thread(lm.unload)

    _print_plan(plan)
    if plan_only:
        return plan
    return await run_plan(
        ctx, plan, HANDLERS, eyes=eyes, display_reader=display_reader,
        emotion_engine=emotion_engine, thoughts_path=thoughts_path,
        persona=persona)
