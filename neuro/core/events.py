"""neuro.core.events — EventBus + event schema (§9.4, §15, §27, §39.3).

Правила эволюции схемы (§9.4):
  нестабильное экспериментальное поле → payload (free-form)
  поле стабилизировалось → переносим наверх + bump SCHEMA_VERSION
Payload — единственное место без схемы, сознательно.

Критичность (§39.3): каждое новое событие несёт в конверте
`criticality` рядом с `schema_version`, вне payload. Исторические
записи без поля классифицируются по EVENT_CRITICALITY; для новых
событий значение из конверта главнее реестра. Реестр — один на все
production-типы, незарегистрированный тип писать нельзя.

Инвариант id: уникальны в пределах жизни лога. Уникальность на границе
restore гарантируется seed_event_ids() (вызывается из boot после
чтения лога). Без инварианта кортеж (priority, id, event) в heap
может дойти до сравнения Event и упасть на TypeError.
"""
from __future__ import annotations

import asyncio
import heapq
import itertools
import time
from collections import defaultdict
from collections.abc import Mapping
from enum import Enum, IntEnum
from types import MappingProxyType
from typing import Any, Awaitable, Callable

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = 1
Handler = Callable[["Event"], Awaitable[None]]


class Criticality(str, Enum):
    """Насколько событие важно для восстановления состояния."""
    STATE_CRITICAL = "STATE_CRITICAL"
    OPTIONAL = "OPTIONAL"


class UnregisteredEventTypeError(ValueError):
    """Тип события не внесён в EVENT_CRITICALITY."""


# Один реестр на все production-типы. STATE_CRITICAL — событие читает
# reducer/state/memory/emotion/relationship код; OPTIONAL — трасса,
# диагностика или выходной артефакт, который replay может пропустить.
EVENT_CRITICALITY: Mapping[str, Criticality] = MappingProxyType({
    # ── state / reducer / memory / emotion / relationship ──
    "Started": Criticality.STATE_CRITICAL,
    "IdentityLoaded": Criticality.STATE_CRITICAL,
    "LoopReady": Criticality.STATE_CRITICAL,
    "SnapshotSaved": Criticality.STATE_CRITICAL,
    "SystemShutdown": Criticality.STATE_CRITICAL,
    "PlanStarted": Criticality.STATE_CRITICAL,
    "PlanStepStarted": Criticality.STATE_CRITICAL,
    "PlanStepDone": Criticality.STATE_CRITICAL,
    "PlanPaused": Criticality.STATE_CRITICAL,
    "PlanResumed": Criticality.STATE_CRITICAL,
    "PlanStepFailed": Criticality.STATE_CRITICAL,
    "PlanRecoveryStarted": Criticality.STATE_CRITICAL,
    "PlanRecoveryFailed": Criticality.STATE_CRITICAL,
    "PatienceSpent": Criticality.STATE_CRITICAL,
    "VerificationCompleted": Criticality.STATE_CRITICAL,
    "ActionFailed": Criticality.STATE_CRITICAL,
    "ActionBlocked": Criticality.STATE_CRITICAL,
    "EmotionChanged": Criticality.STATE_CRITICAL,
    "PersonaGrowthChanged": Criticality.STATE_CRITICAL,
    "ScenarioFailed": Criticality.STATE_CRITICAL,
    "ScenarioPreempted": Criticality.STATE_CRITICAL,
    "ScenarioCompleted": Criticality.STATE_CRITICAL,
    "MemoryRecalled": Criticality.STATE_CRITICAL,
    "MemoryRecorded": Criticality.STATE_CRITICAL,
    "TextVerified": Criticality.STATE_CRITICAL,

    # ── трассы / диагностика / выходные артефакты ──
    "ActionExecuted": Criticality.OPTIONAL,
    "ScenarioStarted": Criticality.OPTIONAL,
    "ScenarioStep": Criticality.OPTIONAL,
    "VisionModeSelected": Criticality.OPTIONAL,
    "FocusTrace": Criticality.OPTIONAL,
    "TextClicked": Criticality.OPTIONAL,
    "AngleUnitTrace": Criticality.OPTIONAL,
    "DisplayOcrRead": Criticality.OPTIONAL,
    "ExistingWindowFocused": Criticality.OPTIONAL,
    "WindowOnScreenAdjusted": Criticality.OPTIONAL,
    "VisualTargetFinderReport": Criticality.OPTIONAL,
    "PublicThought": Criticality.OPTIONAL,
    # Phase 5 avatar (VTube Studio §24): связь, настроение, обрыв.
    # Reducer'ы их не читают — это след для аудита; replay без них
    # не теряет состояние, аватар переподключается живьём.
    "AvatarConnected": Criticality.OPTIONAL,
    "AvatarDisconnected": Criticality.OPTIONAL,
    "AvatarMoodChanged": Criticality.OPTIONAL,
    # Маркер эмоции из реплики Нейро (--chat): её воля над лицом.
    "AvatarMoodCommand": Criticality.OPTIONAL,
    # Маркер жеста из реплики Нейро (--chat): её воля над руками.
    "AvatarGestureCommand": Criticality.OPTIONAL,
    # Маркер век из реплики Нейро (--chat): закрыть или открыть глаза.
    "AvatarLidsCommand": Criticality.OPTIONAL,
    # LLM-композиция (§37.2): отказ планировщика и превышение жёстких
    # границ во время исполнения. Reducer'ы их не читают — это след
    # для аудита, replay без них не теряет состояние.
    "LLMPlanRejected": Criticality.OPTIONAL,
    "LLMPlanLimitViolation": Criticality.OPTIONAL,
})


def registered_criticality(event_type: str) -> Criticality:
    """Критичность по реестру; неизвестный тип — явная ошибка."""
    registered = EVENT_CRITICALITY.get(event_type)
    if registered is None:
        raise UnregisteredEventTypeError(
            f"event type {event_type!r} has no criticality registration; "
            f"add it to EVENT_CRITICALITY before emitting")
    return registered


def resolve_criticality(
    event_type: str,
    criticality: Criticality | str | None = None,
) -> Criticality:
    """Значение для нового события: явный конверт главнее реестра.

    Тип обязан быть зарегистрирован даже при явном criticality: иначе
    writer и replay разойдутся в понимании того, что это за событие.
    """
    registered = registered_criticality(event_type)
    if criticality is None:
        return registered
    try:
        return Criticality(criticality)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"unrecognized criticality {criticality!r}; expected "
            f"{[item.value for item in Criticality]}") from exc


_event_id_counter = itertools.count(1)


def _next_event_id() -> int:
    return next(_event_id_counter)


def seed_event_ids(after_id: int) -> None:
    """Boot: live-id не столкнутся с replayed.

    Вызывается после чтения существующего лога:
        seed_event_ids(log.max_event_id())
    Не thread-safe; single-process asyncio (Phase 0/1).
    """
    global _event_id_counter
    current = next(_event_id_counter)  # один id расходуется впустую — ок
    _event_id_counter = itertools.count(max(current, after_id + 1))


class Priority(IntEnum):
    """Приоритеты (§15). Меньше — важнее."""
    P0_SAFETY = 0
    P1_CREATOR = 1
    P2_TASK = 2
    P3_CHAT = 3
    P4_GOAL = 4
    P5_CURIOSITY = 5
    P6_IDLE = 6


class Event(BaseModel):
    """Запись о произошедшем. Immutable.

    Live: new_event(...). Replay: Event(...) с явными id/timestamp
    (§9.3: timestamp — параметр, не системные часы). `criticality` —
    поле конверта: у historical-записей его может не быть в файле,
    reader подставляет значение реестра до валидации.
    """
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: int = SCHEMA_VERSION
    criticality: Criticality | None = None
    id: int
    timestamp: float
    type: str
    priority: int = int(Priority.P6_IDLE)
    payload: dict[str, Any] = Field(default_factory=dict)


def new_event(
    type: str,
    payload: dict[str, Any] | None = None,
    priority: int = int(Priority.P6_IDLE),
    *,
    criticality: Criticality | str | None = None,
) -> Event:
    """Factory для live-режима: id и timestamp из системного состояния.

    criticality берётся из реестра; явное значение разрешено и главнее
    реестра. Незарегистрированный тип — ошибка, а не OPTIONAL.
    """
    return Event(
        criticality=resolve_criticality(type, criticality),
        id=_next_event_id(),
        timestamp=time.time(),
        type=type,
        priority=int(priority),
        payload=payload or {},
    )


# Bookkeeping-события: собственные служебные записи Neuro. Они не
# прерывают задачу, даже если эмитятся с P0 (периодический снапшот).
_NON_PREEMPTING = frozenset({"SnapshotSaved"})


def _is_preempting(priority: int, event: Event) -> bool:
    """P0, который действительно требует остановки задачи."""
    return (priority == int(Priority.P0_SAFETY)
            and event.type not in _NON_PREEMPTING)


class EventBus:
    """Priority queue + async dispatch.

    publish() из любой корутины; run() — фоновая корутина.
    Внутри приоритета — FIFO по id. Drain при stop: события,
    опубликованные до stop(), обязаны дойти до подписчиков
    (SystemShutdown — в том числе).
    """

    def __init__(self) -> None:
        self._subs: dict[str, list[Handler]] = defaultdict(list)
        self._heap: list[tuple[int, int, Event]] = []
        self._wakeup = asyncio.Event()
        self._running = False

    # ─── Подписка ───

    def subscribe(self, event_type: str, handler: Handler) -> None:
        self._subs[event_type].append(handler)

    def subscribe_all(self, handler: Handler) -> None:
        self._subs["*"].append(handler)

    # ─── Публикация ───

    async def publish(self, event: Event) -> None:
        heapq.heappush(self._heap, (event.priority, event.id, event))
        self._wakeup.set()

    # ─── Preemption-хук (§27) ───

    def peek_priority(self) -> int | None:
        """Приоритет ближайшего прерывающего события (bookkeeping не в
        счёт: собственный SnapshotSaved не должен выглядеть как P0)."""
        for priority, _, event in self._heap:
            if _is_preempting(priority, event):
                return priority
        return None

    def has_p0_pending(self) -> bool:
        """Runtime спрашивает это между атомарными действиями.

        Bookkeeping-события (SnapshotSaved) игнорируются: живой кейс
        2026-11-21 — периодический снапшот попал в очередь и план сам
        себя поставил на паузу перед безопасным шагом.
        """
        for priority, _, event in self._heap:
            if _is_preempting(priority, event):
                return True
        return False

    async def drain(self) -> None:
        """Дождаться, пока очередь опустеет.
        Нужно перед запуском сценария: boot эмитит P0-события, которые
        ещё в heap. Без drain первая проверка preemption() вернёт True
        и сценарий умрёт на старте.
        """
        while self._heap:
            await asyncio.sleep(0.01)

    # ─── Главный цикл ───

    async def run(self) -> None:
        self._running = True
        while self._running:
            while self._heap:
                _, _, event = heapq.heappop(self._heap)
                await self._dispatch(event)

            self._wakeup.clear()
            if self._heap:  # double-check: событие пришло до clear()
                continue
            try:
                await asyncio.wait_for(self._wakeup.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                pass

        # Drain: подписчик видит всё опубликованное до stop().
        while self._heap:
            _, _, event = heapq.heappop(self._heap)
            await self._dispatch(event)

    async def _dispatch(self, event: Event) -> None:
        handlers = list(self._subs.get(event.type, ()))
        handlers += self._subs.get("*", ())
        for handler in handlers:
            try:
                await handler(event)
            except Exception as exc:
                # Один упавший handler не останавливает bus.
                # TODO: заменить на logger при появлении config.
                print(
                    '{"event":"HandlerFailed","type":"%s","error":"%s"}'
                    % (event.type, str(exc).replace('"', '\\"'))
                )

    def stop(self) -> None:
        self._running = False
        self._wakeup.set()