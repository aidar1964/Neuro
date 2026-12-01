"""Contract tests для EventBus и реестра критичности (§39.1, §39.3)."""
from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path

import pytest

from neuro.core.events import (
    EVENT_CRITICALITY,
    Criticality,
    Event,
    EventBus,
    Priority,
    UnregisteredEventTypeError,
    new_event,
    seed_event_ids,
)


def test_event_is_immutable():
    e = new_event("FocusTrace")
    with pytest.raises(Exception):
        e.type = "Pong"  # type: ignore[misc]


def test_event_has_schema_version_and_criticality():
    event = new_event("FocusTrace")
    assert event.schema_version == 1
    assert event.criticality is Criticality.OPTIONAL


def test_event_forbids_extra_fields():
    with pytest.raises(Exception):
        Event(id=1, timestamp=0.0, type="FocusTrace", unknown_field=True)  # type: ignore[call-arg]


def test_new_event_fills_id_and_timestamp():
    a, b = new_event("FocusTrace"), new_event("FocusTrace")
    assert a.id != b.id and b.id > a.id and a.timestamp <= b.timestamp


def test_replay_determinism():
    e1 = Event(id=42, timestamp=1.0, type="FocusTrace",
               criticality=Criticality.OPTIONAL, payload={"x": 1})
    e2 = Event(id=42, timestamp=1.0, type="FocusTrace",
               criticality=Criticality.OPTIONAL, payload={"x": 1})
    assert e1 == e2


def test_priority_enum_values():
    assert int(Priority.P0_SAFETY) == 0
    assert int(Priority.P6_IDLE) == 6


def test_priority_order_dispatch():
    async def scenario():
        bus = EventBus()
        received: list[str] = []

        async def handler(event: Event) -> None:
            received.append(event.type)

        bus.subscribe_all(handler)
        bus_task = asyncio.create_task(bus.run())
        await asyncio.sleep(0)

        await bus.publish(new_event("FocusTrace", priority=Priority.P6_IDLE))
        await bus.publish(new_event("ActionExecuted", priority=Priority.P0_SAFETY))
        await bus.publish(new_event("ScenarioStep", priority=Priority.P3_CHAT))
        await asyncio.sleep(0.2)

        bus.stop()
        await bus_task
        return received

    assert asyncio.run(scenario()) == [
        "ActionExecuted", "ScenarioStep", "FocusTrace"]


def test_has_p0_pending():
    async def scenario():
        bus = EventBus()
        assert not bus.has_p0_pending()
        await bus.publish(new_event("FocusTrace", priority=Priority.P3_CHAT))
        assert not bus.has_p0_pending()
        await bus.publish(new_event("FocusTrace", priority=Priority.P0_SAFETY))
        assert bus.has_p0_pending()
        return True

    assert asyncio.run(scenario())


def test_own_snapshot_does_not_preempt_the_task():
    """Живой кейс 2026-11-21: периодический SnapshotSaved (P0) попал в
    очередь — план сам себя поставил на паузу перед safe_interrupt
    шагом. Собственный bookkeeping не прерывает задачу, аварийный P0 —
    прерывает."""
    async def scenario():
        bus = EventBus()
        await bus.publish(new_event("SnapshotSaved", priority=Priority.P0_SAFETY))
        assert not bus.has_p0_pending()
        assert bus.peek_priority() is None
        await bus.publish(new_event("SystemShutdown",
                                    priority=Priority.P0_SAFETY))
        assert bus.has_p0_pending()
        assert bus.peek_priority() == int(Priority.P0_SAFETY)
        return True

    assert asyncio.run(scenario())


def test_seed_event_ids_prevents_collision_after_restore():
    replayed = Event(id=417, timestamp=0.0, type="FocusTrace",
                     criticality=Criticality.OPTIONAL)
    seed_event_ids(replayed.id)
    assert new_event("FocusTrace").id > 417


# ─── criticality registry (§39.3) ───


def test_new_event_uses_registered_criticality():
    assert new_event("Started").criticality is Criticality.STATE_CRITICAL
    assert new_event("ScenarioStep").criticality is Criticality.OPTIONAL


def test_new_event_explicit_criticality_wins_over_registry():
    event = new_event("ScenarioStep", criticality="STATE_CRITICAL")
    assert event.criticality is Criticality.STATE_CRITICAL


def test_new_event_rejects_unregistered_type():
    with pytest.raises(UnregisteredEventTypeError):
        new_event("TotallyNewEvent")


def test_new_event_rejects_unrecognized_criticality():
    with pytest.raises(ValueError, match="unrecognized criticality"):
        new_event("ScenarioStep", criticality="MAYBE")


def test_criticality_is_envelope_field_not_payload():
    obj = json.loads(new_event("FocusTrace").model_dump_json())
    assert list(obj)[:2] == ["schema_version", "criticality"]
    assert obj["criticality"] == "OPTIONAL"
    assert "criticality" not in obj["payload"]


def _emitted_event_type_literals() -> set[str]:
    root = Path(__file__).resolve().parents[2] / "neuro"
    literals: set[str] = set()
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = (
                fn.attr if isinstance(fn, ast.Attribute)
                else fn.id if isinstance(fn, ast.Name)
                else ""
            )
            if name == "Event":
                for kw in node.keywords:
                    if (kw.arg == "type"
                            and isinstance(kw.value, ast.Constant)
                            and isinstance(kw.value.value, str)):
                        literals.add(kw.value.value)
                continue
            if name not in {"emit_event", "new_event", "_emit_failure"}:
                continue
            if not node.args:
                continue
            first = node.args[0]
            if (isinstance(first, ast.Constant)
                    and isinstance(first.value, str)):
                literals.add(first.value)
    return literals


def test_all_emitted_event_type_literals_are_registered():
    """Статический guard для константных call-site'ов.

    AST не разрешает динамически собранные типы (f-strings, переменные,
    значения из конфигурации): `emit_event(type_)`,
    `_emit_failure(event_type)` проходят как dynamic. Runtime-барьер на
    этот случай — writer, который откажет незарегистрированному типу.
    """
    literals = _emitted_event_type_literals()
    assert literals, "AST scanner found no event emission call sites"
    missing = literals - set(EVENT_CRITICALITY)
    assert not missing, (
        f"register criticality for emitted event types: {sorted(missing)}")