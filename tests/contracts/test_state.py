"""Contract tests для NeuroState (§39.1)."""
from __future__ import annotations

import time

import pytest

from neuro.core.events import Event
from neuro.core.state import NeuroState, RuntimeStatus


def _ev(etype: str, eid: int, ts: float) -> Event:
    return Event(id=eid, timestamp=ts, type=etype)


def test_all_fifteen_sections_present():
    state = NeuroState()
    expected = {
        "identity", "self_model", "world", "focus", "goal", "priorities",
        "emotion", "relationships", "memory_context", "skills",
        "current_action", "expected_state", "observed_state",
        "runtime", "safety",
    }
    assert set(NeuroState.model_fields.keys()) - {"schema_version"} == expected


def test_snapshot_roundtrip():
    state = NeuroState()
    state.apply(_ev("Started", 1, 100.0))
    state.apply(_ev("LoopReady", 2, 101.0))
    state.identity.loaded = True
    assert NeuroState.from_snapshot(state.to_snapshot()) == state


def test_snapshot_is_json_safe():
    import json
    state = NeuroState()
    state.apply(_ev("Started", 1, 100.0))
    json.dumps(state.to_snapshot())


def test_snapshot_rejects_unknown_top_level_key():
    data = NeuroState().to_snapshot()
    data["surprise_section"] = {}
    with pytest.raises(Exception):
        NeuroState.from_snapshot(data)


def test_snapshot_version_is_checked():
    data = NeuroState().to_snapshot()
    data["schema_version"] = 999
    with pytest.raises(ValueError, match="snapshot version"):
        NeuroState.from_snapshot(data)


def test_apply_started_uses_event_timestamp_not_wall_clock():
    state = NeuroState()
    state.apply(_ev("Started", 1, 123.0))
    assert state.runtime.started_at == 123.0
    assert state.runtime.started_at != time.time()


def test_apply_started_resets_replayed_active_state():
    state = NeuroState()
    state.apply(_ev("LoopReady", 1, 100.0))
    assert state.runtime.status == RuntimeStatus.ACTIVE
    state.apply(_ev("Started", 2, 200.0))
    assert state.runtime.status == RuntimeStatus.BOOTING
    assert state.runtime.loop_ready is False


def test_apply_full_lifecycle():
    state = NeuroState()
    state.apply(_ev("Started", 1, 100.0))
    state.apply(_ev("LoopReady", 2, 101.0))
    state.apply(_ev("SystemShutdown", 3, 200.0))
    assert state.runtime.status == RuntimeStatus.SLEEP

    replayed = NeuroState()
    for e in (_ev("Started", 1, 100.0), _ev("LoopReady", 2, 101.0),
              _ev("SystemShutdown", 3, 200.0)):
        replayed.apply(e)
    assert replayed == state


def test_apply_ignores_unknown_event_types():
    state = NeuroState()
    state.apply(_ev("SomethingFromPhaseNine", 1, 100.0))
    assert state.runtime.status == RuntimeStatus.BOOTING