"""Contract tests для EventLog (§39.1, §39.3)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from neuro.core.event_log import EventLog, EventLogError
from neuro.core.events import (
    EVENT_CRITICALITY,
    Criticality,
    Event,
    new_event,
    seed_event_ids,
)
from neuro.core.state import NeuroState


def _ev(eid: int, etype: str = "FocusTrace", **payload) -> Event:
    return Event(
        id=eid,
        timestamp=float(eid),
        type=etype,
        payload=payload,
        criticality=EVENT_CRITICALITY[etype],
    )


def test_append_and_read_back(tmp_path: Path):
    log = EventLog(tmp_path / "events.jsonl")
    with log:
        log.append(_ev(1, "Started"))
        log.append(_ev(2, "LoopReady", reason="boot"))
    events = list(EventLog(tmp_path / "events.jsonl").read_all())
    assert [e.type for e in events] == ["Started", "LoopReady"]
    assert events[1].payload == {"reason": "boot"}


def test_append_requires_open(tmp_path: Path):
    with pytest.raises(EventLogError, match="not open"):
        EventLog(tmp_path / "events.jsonl").append(_ev(1))


def test_open_is_idempotent(tmp_path: Path):
    log = EventLog(tmp_path / "events.jsonl")
    log.open(); log.open()
    log.append(_ev(1))
    log.close()


def test_creates_parent_directories(tmp_path: Path):
    with EventLog(tmp_path / "nested" / "deep" / "e.jsonl") as log:
        log.append(_ev(1))
    assert (tmp_path / "nested" / "deep" / "e.jsonl").is_file()


def test_append_is_append_only(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    with EventLog(path) as log:
        log.append(_ev(1))
    with EventLog(path) as log:
        log.append(_ev(2))
    assert [e.id for e in EventLog(path).read_all()] == [1, 2]


def test_truncated_last_line_is_skipped(tmp_path: Path, capsys):
    path = tmp_path / "events.jsonl"
    with EventLog(path) as log:
        log.append(_ev(1)); log.append(_ev(2))
    text = path.read_text(encoding="utf-8")
    path.write_text(text[: len(text) - 20], encoding="utf-8")

    events = list(EventLog(path).read_all())
    assert [e.id for e in events] == [1]
    assert "EventLogTruncatedTail" in capsys.readouterr().out


def test_mid_log_corruption_raises(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    with EventLog(path) as log:
        for i in range(1, 4):
            log.append(_ev(i))
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[1] = "{oops"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(EventLogError, match="mid-file"):
        list(EventLog(path).read_all())


def test_future_schema_event_is_skipped_not_corrupt(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    with EventLog(path) as log:
        log.append(_ev(1))
    future = json.dumps({"schema_version": 99, "id": 2, "timestamp": 2.0,
                         "type": "SomethingNew", "priority": 6,
                         "criticality": "OPTIONAL",
                         "payload": {"mystery": True}})
    with path.open("a", encoding="utf-8") as fh:
        fh.write(future + "\n")
    assert [e.id for e in EventLog(path).read_all()] == [1]


def test_empty_file_reads_as_empty(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    path.write_text("", encoding="utf-8")
    assert list(EventLog(path).read_all()) == []


def test_missing_file_reads_as_empty(tmp_path: Path):
    assert list(EventLog(tmp_path / "missing.jsonl").read_all()) == []


def test_max_event_id_empty(tmp_path: Path):
    assert EventLog(tmp_path / "events.jsonl").max_event_id() == 0


def test_max_event_id_returns_largest(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    with EventLog(path) as log:
        log.append(_ev(1)); log.append(_ev(5)); log.append(_ev(3))
    assert EventLog(path).max_event_id() == 5


def test_max_event_id_counts_future_schema_events(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    with EventLog(path) as log:
        log.append(_ev(1))
    future = json.dumps({"schema_version": 99, "id": 999, "timestamp": 2.0,
                         "type": "Future", "priority": 6,
                         "criticality": "OPTIONAL", "payload": {}})
    with path.open("a", encoding="utf-8") as fh:
        fh.write(future + "\n")
    assert EventLog(path).max_event_id() == 999


def test_read_after_returns_only_tail(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    with EventLog(path) as log:
        for i in range(1, 6):
            log.append(_ev(i))
    assert [e.id for e in EventLog(path).read_after(3)] == [4, 5]


def test_read_after_beyond_max_returns_empty(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    with EventLog(path) as log:
        log.append(_ev(1))
    assert list(EventLog(path).read_after(100)) == []


def test_seed_prevents_id_collision_after_restore(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    with EventLog(path) as log:
        log.append(_ev(1)); log.append(_ev(417))
    seed_event_ids(EventLog(path).max_event_id())
    assert new_event("FocusTrace").id > 417


def test_line_is_valid_json_with_schema_version(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    with EventLog(path) as log:
        log.append(_ev(1, "Started"))
    obj = json.loads(path.read_text(encoding="utf-8").strip())
    assert obj["schema_version"] == 1 and obj["type"] == "Started"
    assert obj["criticality"] == "STATE_CRITICAL"
    assert "criticality" not in obj["payload"]
    assert list(obj)[:2] == ["schema_version", "criticality"]


def test_unicode_payload_roundtrips(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    with EventLog(path) as log:
        log.append(_ev(1, "FocusTrace", text="Привет, Нейро"))
    assert list(EventLog(path).read_all())[0].payload["text"] == "Привет, Нейро"


# ─── criticality (§39.3) ───


def _write_raw(path: Path, obj: dict) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj) + "\n")


def test_append_refuses_event_without_criticality(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    event = Event(id=1, timestamp=1.0, type="FocusTrace")
    with EventLog(path) as log:
        with pytest.raises(EventLogError, match="without criticality"):
            log.append(event)


def test_append_refuses_unregistered_event_type(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    event = Event(id=1, timestamp=1.0, type="NotARealEvent",
                  criticality=Criticality.OPTIONAL)
    with EventLog(path) as log:
        with pytest.raises(EventLogError, match="unregistered"):
            log.append(event)


def test_historical_event_without_criticality_uses_registry(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    _write_raw(path, {"schema_version": 1, "id": 1, "timestamp": 1.0,
                      "type": "PlanStepDone", "priority": 2,
                      "payload": {}})
    event = next(EventLog(path).read_all())
    assert event.criticality is Criticality.STATE_CRITICAL


def test_envelope_criticality_wins_over_registry(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    _write_raw(path, {"schema_version": 1, "id": 1, "timestamp": 1.0,
                      "type": "FocusTrace", "priority": 6,
                      "criticality": "STATE_CRITICAL", "payload": {}})
    event = next(EventLog(path).read_all())
    assert event.criticality is Criticality.STATE_CRITICAL


def test_unknown_current_schema_type_raises(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    _write_raw(path, {"schema_version": 1, "id": 1, "timestamp": 1.0,
                      "type": "MysteryEvent", "priority": 6, "payload": {}})
    with pytest.raises(EventLogError, match="not in EVENT_CRITICALITY"):
        list(EventLog(path).read_all())


def test_unknown_current_schema_type_raises_even_with_criticality(
        tmp_path: Path):
    path = tmp_path / "events.jsonl"
    _write_raw(path, {"schema_version": 1, "id": 1, "timestamp": 1.0,
                      "type": "MysteryEvent", "priority": 6,
                      "criticality": "OPTIONAL", "payload": {}})
    with pytest.raises(EventLogError, match="not in EVENT_CRITICALITY"):
        list(EventLog(path).read_all())


def _future_event(**overrides) -> dict:
    obj = {"schema_version": 99, "id": 2, "timestamp": 2.0,
           "type": "FutureEvent", "priority": 6, "payload": {}}
    obj.update(overrides)
    return obj


def test_future_schema_critical_event_raises(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    _write_raw(path, _future_event(criticality="STATE_CRITICAL"))
    with pytest.raises(EventLogError, match="state-critical"):
        list(EventLog(path).read_all())


def test_future_schema_missing_criticality_raises(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    _write_raw(path, _future_event())
    with pytest.raises(EventLogError, match="without criticality"):
        list(EventLog(path).read_all())


def test_future_schema_unrecognized_criticality_raises(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    _write_raw(path, _future_event(criticality="MAYBE"))
    with pytest.raises(EventLogError, match="unrecognized criticality"):
        list(EventLog(path).read_all())


def test_future_optional_is_skipped_without_body_validation(tmp_path: Path):
    """Criticality читается из raw JSON до Event-валидации: тело
    future-события может быть другой формы."""
    path = tmp_path / "events.jsonl"
    _write_raw(path, _future_event(criticality="OPTIONAL", type=123,
                                   payload="future-body"))
    assert list(EventLog(path).read_all()) == []


def test_future_optional_skip_does_not_stop_later_events(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    with EventLog(path) as log:
        log.append(_ev(1, "FocusTrace"))
    _write_raw(path, _future_event(criticality="OPTIONAL"))
    with EventLog(path) as log:
        log.append(_ev(3, "FocusTrace"))
    assert [event.id for event in EventLog(path).read_all()] == [1, 3]


def test_historical_record_is_not_rewritten(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    raw = ('{"schema_version":1,"id":1,"timestamp":1.0,'
           '"type":"FocusTrace","priority":6,"payload":{}}\n')
    path.write_text(raw, encoding="utf-8")
    before = path.read_bytes()
    event = next(EventLog(path).read_all())
    assert event.criticality is Criticality.OPTIONAL
    assert path.read_bytes() == before


# ─── полный реальный лог (копия, только чтение) ───

_REAL_LOG = (Path(__file__).resolve().parents[2]
             / "data" / "event_log" / "events.jsonl")
_BASELINE_EVENT_COUNT = 15_517
_BASELINE_STATE_SHA256 = (
    "6706d7e48c56047910521add587f8afce3d4582114d52020fbe04749ccbfa4b7"
)


def _copy_real_log_prefix(tmp_path: Path) -> Path:
    if not _REAL_LOG.is_file():
        pytest.skip(f"real event log not available: {_REAL_LOG}")
    dest = tmp_path / "events-copy.jsonl"
    with _REAL_LOG.open("r", encoding="utf-8") as src, \
            dest.open("w", encoding="utf-8", newline="\n") as dst:
        for index, line in enumerate(src):
            if index >= _BASELINE_EVENT_COUNT:
                break
            dst.write(line)
    return dest


def test_real_log_copy_types_are_registered(tmp_path: Path):
    copy = _copy_real_log_prefix(tmp_path)
    types = set()
    with copy.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                types.add(json.loads(line)["type"])
    missing = types - set(EVENT_CRITICALITY)
    assert not missing, f"unregistered historical types: {sorted(missing)}"


def test_real_log_copy_replays_all_events(tmp_path: Path):
    copy = _copy_real_log_prefix(tmp_path)
    events = list(EventLog(copy).read_all())
    assert len(events) == _BASELINE_EVENT_COUNT
    assert events[0].type == "Started"
    assert events[-1].type == "SnapshotSaved"
    assert max(event.id for event in events) == _BASELINE_EVENT_COUNT
    assert all(b.id > a.id for a, b in zip(events, events[1:]))


def test_real_log_copy_state_matches_baseline(tmp_path: Path):
    """Guard historical-log compatibility, not reducer behavior.

    BASELINE_STATE_SHA256 was captured before criticality was added, by
    replaying the first BASELINE_EVENT_COUNT events into a fresh
    NeuroState and hashing model_dump_json(). Recalculate only after
    confirming count/ids/types are unchanged; otherwise the reader
    changed the event stream. Recalculation command:

        python -c "import hashlib; from pathlib import Path; from neuro.core.event_log import EventLog; from neuro.core.state import NeuroState; s=NeuroState(); [s.apply(e) for e in EventLog(Path('data/event_log/events.jsonl')).read_all()]; print(hashlib.sha256(s.model_dump_json().encode()).hexdigest())"
    """
    copy = _copy_real_log_prefix(tmp_path)
    state = NeuroState()
    for event in EventLog(copy).read_all():
        state.apply(event)
    digest = hashlib.sha256(
        state.model_dump_json().encode("utf-8")).hexdigest()
    assert digest == _BASELINE_STATE_SHA256


def test_real_log_copy_does_not_touch_original(tmp_path: Path):
    if not _REAL_LOG.is_file():
        pytest.skip(f"real event log not available: {_REAL_LOG}")
    before = hashlib.sha256(_REAL_LOG.read_bytes()).hexdigest()
    copy = _copy_real_log_prefix(tmp_path)
    list(EventLog(copy).read_all())
    after = hashlib.sha256(_REAL_LOG.read_bytes()).hexdigest()
    assert after == before