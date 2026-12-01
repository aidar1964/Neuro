"""neuro.core.snapshot — атомарные Snapshot + restore (§9.1, §9.2).

    restore = последний целый snapshot + replay хвоста Event Log

Snapshot-запись несёт состояние И max_event_id, до которого оно
вычислено. Атомарность: temp + os.replace. Имена файлов — по
max_event_id с zero-pad: лексикографический порядок = числовой.
Retention: последние KEEP_LAST (лог append-only, snapshots чистить можно).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from neuro.core.event_log import EventLog
from neuro.core.state import NeuroState

SNAPSHOT_SCHEMA_VERSION = 1
KEEP_LAST = 10


class SnapshotRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    snapshot_schema_version: int
    max_event_id: int
    created_at: float
    state: dict[str, Any]  # NeuroState.to_snapshot()


class SnapshotStore:
    def __init__(self, directory: Path, keep: int = KEEP_LAST) -> None:
        self.directory = Path(directory)
        self.keep = keep

    def _file_for(self, max_event_id: int) -> Path:
        return self.directory / f"snapshot-{max_event_id:012d}.json"

    def _snapshots(self) -> list[Path]:
        if not self.directory.is_dir():
            return []
        return sorted(self.directory.glob("snapshot-*.json"))

    # ─── Запись ───

    def save(self, state: NeuroState, max_event_id: int,
             created_at: float) -> Path:
        """Атомарно записать snapshot состояния на момент max_event_id.

        Контракт вызывающей стороны (loop.py): SnapshotSaved эмитится
        ДО save, max_event_id = id этого события — replay хвоста его
        не задвоит.
        """
        record = SnapshotRecord(
            snapshot_schema_version=SNAPSHOT_SCHEMA_VERSION,
            max_event_id=max_event_id,
            created_at=created_at,
            state=state.to_snapshot(),
        )
        self.directory.mkdir(parents=True, exist_ok=True)
        final = self._file_for(max_event_id)
        tmp = final.with_suffix(".json.tmp")
        tmp.write_text(record.model_dump_json(), encoding="utf-8")
        os.replace(tmp, final)  # атомарно и на Windows, и на Linux
        self._prune()
        return final

    def _prune(self) -> None:
        for old in self._snapshots()[: -self.keep]:
            old.unlink(missing_ok=True)

    # ─── Чтение / Restore ───

    def load_latest(self) -> SnapshotRecord | None:
        """Новейший целый snapshot. Повреждённые/будущей версии —
        пропуск с сообщением, откат к предыдущему. None = чистое
        состояние (первый запуск или полная потеря snapshots)."""
        for path in reversed(self._snapshots()):
            try:
                record = SnapshotRecord.model_validate_json(
                    path.read_text(encoding="utf-8"))
            except Exception as exc:
                print(f'{{"event":"SnapshotDamaged","path":"{path.name}",'
                      f'"error":"{str(exc)[:80]}"}}')
                continue
            if record.snapshot_schema_version > SNAPSHOT_SCHEMA_VERSION:
                print(f'{{"event":"SnapshotFutureVersion",'
                      f'"path":"{path.name}",'
                      f'"version":{record.snapshot_schema_version}}}')
                continue
            return record
        return None

    def restore(self, log: EventLog) -> NeuroState:
        """Полный restore: snapshot + replay хвоста (§9.1).
        Без snapshot — весь лог с нуля: лог первичен, snapshot —
        оптимизация."""
        record = self.load_latest()
        if record is None:
            state = NeuroState()
        else:
            state = NeuroState.from_snapshot(record.state)
        for event in log.read_after(record.max_event_id if record else 0):
            state.apply(event)
        return state