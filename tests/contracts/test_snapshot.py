"""Contract tests для SnapshotStore (§39.1)."""
from __future__ import annotations

from pathlib import Path

from neuro.core.event_log import EventLog
from neuro.core.events import EVENT_CRITICALITY, Event
from neuro.core.snapshot import SnapshotStore
from neuro.core.state import NeuroState


def _ev(eid: int, etype: str) -> Event:
    return Event(id=eid, timestamp=float(eid), type=etype,
                 criticality=EVENT_CRITICALITY[etype])


def _build(events: list[Event]) -> NeuroState:
    state = NeuroState()
    for e in events:
        state.apply(e)
    return state


def test_save_and_load_roundtrip(tmp_path: Path):
    store = SnapshotStore(tmp_path / "snapshots")
    state = _build([_ev(1, "Started")])
    store.save(state, max_event_id=1, created_at=100.0)
    record = store.load_latest()
    assert record is not None and record.max_event_id == 1
    assert NeuroState.from_snapshot(record.state) == state


def test_save_leaves_no_tmp_files(tmp_path: Path):
    store = SnapshotStore(tmp_path / "snapshots")
    store.save(NeuroState(), max_event_id=1, created_at=100.0)
    assert list((tmp_path / "snapshots").glob("*.tmp")) == []


def test_leftover_tmp_is_ignored(tmp_path: Path):
    store = SnapshotStore(tmp_path / "snapshots")
    store.save(NeuroState(), max_event_id=5, created_at=100.0)
    (tmp_path / "snapshots" / "snapshot-000000000009.json.tmp").write_text(
        "мусор", encoding="utf-8")
    assert store.load_latest().max_event_id == 5


def test_load_latest_picks_newest(tmp_path: Path):
    store = SnapshotStore(tmp_path / "snapshots")
    store.save(NeuroState(), max_event_id=1, created_at=100.0)
    store.save(NeuroState(), max_event_id=42, created_at=200.0)
    assert store.load_latest().max_event_id == 42


def test_restore_replays_log_tail(tmp_path: Path):
    log_path = tmp_path / "events.jsonl"
    events = [_ev(i, "FocusTrace") for i in range(1, 6)]
    with EventLog(log_path) as log:
        for e in events[:3]:
            log.append(e)
    store = SnapshotStore(tmp_path / "snapshots")
    store.save(_build(events[:3]), max_event_id=3, created_at=100.0)
    with EventLog(log_path) as log:
        for e in events[3:]:
            log.append(e)

    restored = store.restore(EventLog(log_path))
    expected = _build(events)
    restored.runtime.last_snapshot_at = None
    expected.runtime.last_snapshot_at = None
    assert restored == expected


def test_restore_without_snapshot_replays_everything(tmp_path: Path):
    log_path = tmp_path / "events.jsonl"
    with EventLog(log_path) as log:
        log.append(_ev(1, "Started"))
        log.append(_ev(2, "LoopReady"))
    assert SnapshotStore(tmp_path / "empty").restore(
        EventLog(log_path)).runtime.loop_ready is True


def test_restore_with_nothing_is_fresh(tmp_path: Path):
    restored = SnapshotStore(tmp_path / "empty").restore(
        EventLog(tmp_path / "nope.jsonl"))
    assert restored.runtime.status.value == "booting"


def test_corrupted_latest_falls_back_to_previous(tmp_path: Path):
    store = SnapshotStore(tmp_path / "snapshots")
    store.save(NeuroState(), max_event_id=1, created_at=100.0)
    store.save(NeuroState(), max_event_id=10, created_at=200.0)
    (tmp_path / "snapshots" / "snapshot-000000000010.json").write_text(
        "{обрыв", encoding="utf-8")
    assert store.load_latest().max_event_id == 1


def test_future_version_snapshot_falls_back(tmp_path: Path):
    store = SnapshotStore(tmp_path / "snapshots")
    store.save(NeuroState(), max_event_id=1, created_at=100.0)
    (tmp_path / "snapshots" / "snapshot-000000000050.json").write_text(
        '{"snapshot_schema_version": 99, "max_event_id": 50, '
        '"created_at": 1.0, "state": {}}', encoding="utf-8")
    assert store.load_latest().max_event_id == 1


def test_prune_keeps_last_n(tmp_path: Path):
    store = SnapshotStore(tmp_path / "snapshots", keep=3)
    for i in range(1, 8):
        store.save(NeuroState(), max_event_id=i, created_at=float(i))
    remaining = list((tmp_path / "snapshots").glob("*.json"))
    assert len(remaining) == 3
    assert store.load_latest().max_event_id == 7