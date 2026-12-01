"""Contract tests для Runtime (§39.1)."""
from __future__ import annotations

import asyncio
from pathlib import Path

import yaml

from neuro.core.event_log import EventLog
from neuro.core.events import EventBus, new_event
from neuro.core.identity import IdentityCore, IdentityValidationError
from neuro.core.loop import Runtime
from neuro.core.snapshot import SnapshotStore

VALID_IDENTITY = {
    "name": "Neuro", "creator": "Айдар", "creator_role": "создатель",
    "origin": "локальный компьютер",
    "core_identity": "искусственная личность", "identity_version": 1,
}


def _prepare_identity(tmp_path: Path) -> Path:
    config = tmp_path / "identity.yaml"
    config.write_text(yaml.safe_dump(VALID_IDENTITY, allow_unicode=True),
                      encoding="utf-8")
    IdentityCore(**VALID_IDENTITY).reseed(tmp_path / "identity.sha256")
    return config


def _make_runtime(tmp_path: Path, **kw) -> Runtime:
    _prepare_identity(tmp_path)
    return Runtime(
        log=EventLog(tmp_path / "events.jsonl"),
        snapshot_store=SnapshotStore(tmp_path / "snapshots"),
        identity_config=tmp_path / "identity.yaml",
        identity_integrity=tmp_path / "identity.sha256",
        bus=EventBus(),
        snapshot_every_n_events=kw.get("snapshot_every_n_events", 1000),
        snapshot_every_seconds=kw.get("snapshot_every_seconds", 3600.0),
    )


def _run_briefly(rt: Runtime, settle: float = 0.3) -> None:
    async def _runner() -> None:
        task = asyncio.create_task(rt.run())
        await asyncio.sleep(settle)
        rt.request_stop()
        await task
    asyncio.run(_runner())


def test_boot_sequence_matches_exit_criteria(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    _run_briefly(rt)
    events = [e.type for e in EventLog(tmp_path / "events.jsonl").read_all()]
    assert events == ["Started", "IdentityLoaded", "SnapshotSaved",
                      "LoopReady", "SystemShutdown", "SnapshotSaved"]


def test_state_reflects_lifecycle(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    _run_briefly(rt)
    assert rt.state.identity.loaded is True
    assert rt.state.identity.name == "Neuro"
    assert rt.state.runtime.status.value == "sleep"
    assert rt.state.runtime.loop_ready is False
    assert rt.state.runtime.last_snapshot_at is not None


def test_snapshot_file_matches_snapshot_saved_event_id(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    _run_briefly(rt)
    events = list(EventLog(tmp_path / "events.jsonl").read_all())
    boot_snap = next(
        e for e in events
        if e.type == "SnapshotSaved" and e.payload["reason"] == "boot")
    ids = {int(p.stem.split("-")[1])
           for p in (tmp_path / "snapshots").glob("snapshot-*.json")}
    assert boot_snap.id in ids


def test_snapshot_saved_applied_to_state_before_save(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    _run_briefly(rt)
    state = SnapshotStore(tmp_path / "snapshots").restore(
        EventLog(tmp_path / "events.jsonl"))
    assert state.runtime.last_snapshot_at is not None


def test_two_boots_append_to_log_without_id_collision(tmp_path: Path):
    rt1 = _make_runtime(tmp_path)
    _run_briefly(rt1)
    first_max = EventLog(tmp_path / "events.jsonl").max_event_id()

    rt2 = _make_runtime(tmp_path)
    _run_briefly(rt2)

    ids = [e.id for e in EventLog(tmp_path / "events.jsonl").read_all()]
    assert len(ids) == len(set(ids))
    assert max(ids) > first_max


def test_second_boot_replays_without_reapplying_boot_snapshot(tmp_path: Path):
    rt1 = _make_runtime(tmp_path)
    _run_briefly(rt1)

    log = EventLog(tmp_path / "events.jsonl")
    log.open()
    from neuro.core.events import seed_event_ids
    seed_event_ids(log.max_event_id())
    state = SnapshotStore(tmp_path / "snapshots").restore(log)
    assert state.runtime.last_snapshot_at is not None
    log.close()


def test_periodic_snapshot_on_event_count(tmp_path: Path):
    rt = _make_runtime(tmp_path, snapshot_every_n_events=3)

    async def _runner() -> None:
        task = asyncio.create_task(rt.run())
        await asyncio.sleep(0.2)
        for i in range(5):
            await rt.emit(new_event("FocusTrace", payload={"i": i}))
            await asyncio.sleep(0.05)
        rt.request_stop()
        await task
    asyncio.run(_runner())

    events = [e.type for e in EventLog(tmp_path / "events.jsonl").read_all()]
    assert len([t for t in events if t == "SnapshotSaved"]) >= 3


def test_shutdown_is_idempotent(tmp_path: Path):
    rt = _make_runtime(tmp_path)

    async def _runner() -> None:
        await rt.boot()
        await rt.shutdown()
        await rt.shutdown()
    asyncio.run(_runner())

    events = [e.type for e in EventLog(tmp_path / "events.jsonl").read_all()]
    assert events.count("SystemShutdown") == 1


def test_shutdown_without_boot_does_not_crash(tmp_path: Path):
    asyncio.run(_make_runtime(tmp_path).shutdown())


def test_boot_fails_on_tampered_identity(tmp_path: Path):
    """§6, §33.4: подмена identity.yaml роняет boot, не предупреждает."""
    import pytest

    config = _prepare_identity(tmp_path)
    config.write_text(
        yaml.safe_dump({**VALID_IDENTITY, "creator": "Кто-то другой"},
                       allow_unicode=True),
        encoding="utf-8",
    )

    # НЕ _make_runtime — он затрёт подмену через _prepare_identity.
    rt = Runtime(
        log=EventLog(tmp_path / "events.jsonl"),
        snapshot_store=SnapshotStore(tmp_path / "snapshots"),
        identity_config=tmp_path / "identity.yaml",
        identity_integrity=tmp_path / "identity.sha256",
        bus=EventBus(),
    )
    with pytest.raises(IdentityValidationError, match="integrity"):
        try:
            asyncio.run(rt.boot())
        finally:
            rt.log.close()  # boot открыл лог до падения identity


def _run_scenario(tmp_path: Path, scenario_fn) -> list:
    """Runtime со сценарием-заглушкой; возвращает события лога."""
    import pytest

    from neuro.scenarios.base import ScenarioError

    rt = _make_runtime(tmp_path)
    rt._body_factory = lambda _runtime: object()
    rt._scenario_hook = (scenario_fn, object(), "calc_stub")

    async def _runner() -> None:
        task = asyncio.create_task(rt.run())
        with pytest.raises(ScenarioError):
            await task
    asyncio.run(_runner())
    return list(EventLog(tmp_path / "events.jsonl").read_all())


def test_scenario_failure_is_logged_as_event(tmp_path: Path):
    """Фикс 2026-11-16: падение сценария — событие в логе, не только
    исключение; replay обязан воспроизводить провал (§39.2)."""
    from neuro.scenarios.base import ScenarioError

    async def scenario_fn(ctx):
        raise ScenarioError("boom: display unreadable")

    events = _run_scenario(tmp_path, scenario_fn)

    failed = [e for e in events if e.type == "ScenarioFailed"]
    assert len(failed) == 1
    assert failed[0].payload["scenario"] == "calc_stub"
    assert "boom" in failed[0].payload["error"]
    # shutdown после падения — штатный и единственный
    assert events[-1].type == "SnapshotSaved"
    assert sum(1 for e in events if e.type == "SystemShutdown") == 1


def test_scenario_preemption_is_logged_not_failed(tmp_path: Path):
    """Прерывание P0 — контролируемый исход: своё событие, без
    ScenarioFailed."""
    from neuro.scenarios.base import ScenarioPreempted

    async def scenario_fn(ctx):
        raise ScenarioPreempted("interrupted by P0")

    events = _run_scenario(tmp_path, scenario_fn)

    assert sum(1 for e in events if e.type == "ScenarioPreempted") == 1
    assert "ScenarioFailed" not in [e.type for e in events]