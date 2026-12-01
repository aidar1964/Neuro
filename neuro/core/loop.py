"""neuro.core.loop — Runtime (§26, §27, §37.1).

Топологический инвариант: core/ не импортирует body/ на runtime.
Body приходит через body_factory (инъекция), типовая связь — только
TYPE_CHECKING. Проверка: grep -r "neuro.body" neuro/core/ пуст.

Единый канал emit: log.append → state.apply → bus.publish.
state.apply синхронно с emit, не через bus-подписку: snapshot сразу
после emit(SnapshotSaved) обязан видеть применённое состояние.
Следствие: state — НЕ bus-подписчик, иначе двойное применение.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from neuro.core.event_log import EventLog
from neuro.core.events import (
    Event, EventBus, Priority, new_event, seed_event_ids,
)
from neuro.core.identity import IdentityCore
from neuro.core.snapshot import SnapshotStore
from neuro.core.state import NeuroState
from neuro.emotion.engine import EmotionEngine


if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from neuro.body.body import Body
    from neuro.body.locator import TargetFinder
    from neuro.scenarios.base import ScenarioContext


class Runtime:
    """Оркестратор: boot, единый канал, периодический snapshot,
    graceful shutdown, запуск сценариев."""

    def __init__(
        self,
        log: EventLog,
        snapshot_store: SnapshotStore,
        identity_config: Path,
        identity_integrity: Path,
        bus: EventBus,
        snapshot_every_n_events: int = 100,
        snapshot_every_seconds: float = 30.0,
        body_factory: "Callable[[Runtime], Body] | None" = None,
        scenario_hook: (
            "tuple[Callable[[ScenarioContext], Awaitable[Any]], "
            "TargetFinder, str] | None"
        ) = None,
        emotion_engine: "EmotionEngine | None" = None,
    ) -> None:
        self.log = log
        self.snapshot_store = snapshot_store
        self.identity_config = Path(identity_config)
        self.identity_integrity = Path(identity_integrity)
        self.bus = bus
        self.state = NeuroState()

        self._snapshot_every_n_events = snapshot_every_n_events
        self._snapshot_every_seconds = snapshot_every_seconds
        self._events_since_snapshot = 0
        self._last_snapshot_monotonic = time.monotonic()
        self._in_snapshot = False

        self._body_factory = body_factory
        self._scenario_hook = scenario_hook
        self.emotion_engine = emotion_engine
        self.body: "Body | None" = None

        self._stop_event = asyncio.Event()
        self._bus_task: asyncio.Task | None = None
        self._shutdown_done = False

    # ─── Единый канал ───

    async def emit(self, event: Event) -> None:
        """log → state → bus. Счётчиковый триггер snapshot здесь, не
        в _loop: события приходят, пока _loop спит в wait_for."""
        self.log.append(event)
        self.state.apply(event)

        emotion_event = None
        if self.emotion_engine is not None:
            if self.emotion_engine.observe(event.type, event.timestamp):
                self.emotion_engine.mark_emitted()
                emotion_event = new_event(
                    "EmotionChanged",
                    payload=self.emotion_engine.snapshot(),
                    priority=Priority.P3_CHAT,
                )
                self.log.append(emotion_event)
                self.state.apply(emotion_event)
            # Хук §11.1: confidence ↑ -> typing быстрее (pace_scale).
            if self.body is not None and hasattr(self.body, "keyboard"):
                pace = 1.0 - self.emotion_engine.confidence / 2
                self.body.keyboard.pace_scale = max(0.5, min(1.5, pace))

        await self.bus.publish(event)
        if emotion_event is not None:
            await self.bus.publish(emotion_event)
        self._events_since_snapshot += 1
        if (self._events_since_snapshot >= self._snapshot_every_n_events
                and not self._in_snapshot):
            await self._take_snapshot(reason="periodic")

    async def _log_event(self, event: Event) -> None:
        """Живой вывод событий в консоль. Подписчик, не часть ядра —
        отключается удалением subscribe в boot()."""
        record = {
            "id": event.id,
            "type": event.type,
            "priority": event.priority,
        }
        # Только полезные поля из payload — чтобы консоль была читаемой.
        for key in ("reason", "name", "creator", "step", "phase",
                    "verdict", "scenario", "error", "eyes",
                    "target_finder", "display_reader", "execution_mode",
                    "uia_required", "observations", "window_debug",
                    "action_resolver"):
            if key in event.payload:
                record[key] = event.payload[key]
        print(json.dumps(record, ensure_ascii=False), flush=True)



    # ─── Boot ───

    async def boot(self) -> None:
        """Started → IdentityLoaded → SnapshotSaved(boot) → LoopReady."""
        # Лог первичен: seed до первой эмиссии.
        self.log.open()
        seed_event_ids(self.log.max_event_id())

        # Restore: snapshot + replay хвоста.
        self.state = self.snapshot_store.restore(self.log)

        # Identity с диска, не из лога (§6). Tampering между запусками
        # ловится ЗДЕСЬ (fail closed).
        core = IdentityCore.load(self.identity_config, self.identity_integrity)
        self.state.identity = core.to_section()

        # Bus до первой эмиссии: подписчики не пропускают события.
        self._bus_task = asyncio.create_task(self.bus.run(), name="event_bus")
        await asyncio.sleep(0)
        self.bus.subscribe_all(self._log_event)

        # Boot-последовательность (exit criteria Phase 0).
        await self.emit(new_event("Started", priority=Priority.P0_SAFETY))
        await self.emit(new_event(
            "IdentityLoaded",
            payload={
                "name": self.state.identity.name,
                "creator": self.state.identity.creator,
            },
            priority=Priority.P0_SAFETY,
        ))
        await self._take_snapshot(reason="boot")
        await self.emit(new_event("LoopReady", priority=Priority.P0_SAFETY))

        # Тело — после LoopReady, инъекцией (§37.1).
        if self._body_factory is not None:
            self.body = self._body_factory(self)

    # ─── Run / Loop ───

    async def run(self) -> None:
        try:
            await self.boot()
            if self._scenario_hook is not None:
                fn, finder, name = self._scenario_hook
                await self.run_scenario(fn, finder, name)
            else:
                await self._loop()
        except asyncio.CancelledError:
            pass
        finally:
            await self.shutdown()

    async def _loop(self) -> None:
        """Временной snapshot + preemption-хук + ожидание стопа."""
        while not self._stop_event.is_set():
            if self.bus.has_p0_pending():
                pass  # Phase 1: safe interrupt point + body mutex

            if self._should_snapshot():
                await self._take_snapshot(reason="periodic")

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                continue

    async def run_scenario(
        self,
        scenario_fn: "Callable[[ScenarioContext], Awaitable[Any]]",
        finder: "TargetFinder",
        name: str,
    ) -> Any:
        """Сценарий в живом runtime; emit — тот же единый канал.

        Перед стартом — drain шины: boot-события (P0) ещё в heap,
        без этого первая же проверка preemption убьёт сценарий.
        Падение — событие лога (ScenarioFailed/ScenarioPreempted),
        не только исключение: replay обязан воспроизводить провал
        (§39.2; живой кейс 2026-11-16 — падения без следа в логе).
        """
        from neuro.scenarios.base import (
            ScenarioContext,
            ScenarioPreempted,
        )
        if self.body is None:
            raise RuntimeError("scenario requires body; pass body_factory")
        await self.bus.drain()

        ctx = ScenarioContext(
            body=self.body,
            find=finder,
            emit=self.emit,
            preemption_check=self.bus.has_p0_pending,
            name=name,
        )
        try:
            return await scenario_fn(ctx)
        except asyncio.CancelledError:
            raise
        except ScenarioPreempted:
            await self._emit_failure(
                "ScenarioPreempted", name, "preempted by P0 event")
            raise
        except Exception as exc:
            await self._emit_failure("ScenarioFailed", name, str(exc)[:200])
            raise

    async def _emit_failure(
        self, event_type: str, name: str, error: str,
    ) -> None:
        try:
            await self.emit(new_event(
                event_type,
                payload={"scenario": name, "error": error},
                priority=Priority.P2_TASK,
            ))
        except Exception as emit_error:
            # Канал мог умереть вместе со сценарием: оригинал важнее.
            print(f'{{"event":"EmitFailed","of":"{event_type}",'
                  f'"error":"{str(emit_error)[:120]}"}}')

    # ─── Snapshot ───

    def _should_snapshot(self) -> bool:
        """Только временной триггер. Счётчиковый — в emit()."""
        return (time.monotonic() - self._last_snapshot_monotonic
                >= self._snapshot_every_seconds)

    async def _take_snapshot(self, reason: str) -> None:
        """Контракт snapshot.py: SnapshotSaved ДО save,
        max_event_id = id события. Replay хвоста не задвоит."""
        self._in_snapshot = True
        try:
            # Сброс ДО emit: иначе рекурсия через счётчик.
            self._events_since_snapshot = 0
            event = new_event(
                "SnapshotSaved",
                payload={"reason": reason},
                priority=Priority.P0_SAFETY,
            )
            await self.emit(event)
            self.snapshot_store.save(
                state=self.state,
                max_event_id=event.id,
                created_at=event.timestamp,
            )
            # Таймер — только после успешного save: упал → повторит.
            self._last_snapshot_monotonic = time.monotonic()
        finally:
            self._in_snapshot = False

    # ─── Shutdown ───

    def request_stop(self) -> None:
        self._stop_event.set()

    async def shutdown(self) -> None:
        """Идемпотентен. SystemShutdown → финальный snapshot → close.
        Лог закрывается любой ценой (последний слой защиты)."""
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self._stop_event.set()

        if self._bus_task is None:
            self.log.close()
            return

        try:
            await self.emit(new_event(
                "SystemShutdown", priority=Priority.P0_SAFETY))
            await self._take_snapshot(reason="shutdown")
        except Exception as exc:
            print(f'{{"event":"ShutdownFailed","error":"{str(exc)[:120]}"}}')

        self.bus.stop()
        try:
            await self._bus_task
        except (asyncio.CancelledError, Exception):
            pass  # лог закрыть важнее, чем дождаться мёртвого bus
        self.log.close()