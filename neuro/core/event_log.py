"""neuro.core.event_log — append-only Event Log (§9.1, §9.4, §39.3).

Event Log — источник истины. Формат JSONL, один непрерывный файл
на всю жизнь инсталляции; ротация не раньше, чем станет проблемой.

Правила чтения:
- обрезанная последняя строка (crash посреди записи) → пропуск:
  ожидаемое последствие падения;
- повреждённая строка в СЕРЕДИНЕ → EventLogError: молчаливый пропуск
  mid-log события = тихое переписывание истории (§9.1);
- schema_version > текущего → пропуск ТОЛЬКО если criticality явно
  OPTIONAL; STATE_CRITICAL, missing или unrecognized → EventLogError
  (§39.3: нельзя доказать, что событие безопасно пропустить);
- current-schema событие без criticality (historical) → значение из
  реестра EVENT_CRITICALITY; неизвестный current-schema type →
  EventLogError; для новых событий значение из конверта главнее.

Boot обязан вызвать seed_event_ids(log.max_event_id()) до первой
эмиссии. fsync нет (Phase 0 компромисс); точка расширения durable=True.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from neuro.core.events import (
    EVENT_CRITICALITY,
    SCHEMA_VERSION,
    Criticality,
    Event,
)


class EventLogError(Exception):
    """Ошибка целостности или доступа к Event Log."""


class EventLog:
    """Append-only writer + reader для JSONL-лога."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._fh = None

    # ─── Открытие / закрытие ───

    def open(self) -> None:
        """Идемпотентно; создаёт файл и родителей."""
        if self._fh is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("a", encoding="utf-8", newline="\n")

    def close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.flush()
            finally:
                self._fh.close()
                self._fh = None

    def __enter__(self) -> "EventLog":
        self.open()
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # ─── Запись ───

    def append(self, event: Event) -> None:
        if self._fh is None:
            raise EventLogError(
                "EventLog is not open; call .open() or use as context manager")
        if event.criticality is None:
            raise EventLogError(
                f"refusing to append {event.type!r} without criticality (§39.3)")
        if event.criticality not in (Criticality.STATE_CRITICAL,
                                     Criticality.OPTIONAL):
            raise EventLogError(
                f"refusing to append {event.type!r} with unrecognized "
                f"criticality {event.criticality!r}")
        if event.type not in EVENT_CRITICALITY:
            raise EventLogError(
                f"refusing to append unregistered event type {event.type!r}; "
                f"add it to EVENT_CRITICALITY first")
        self._fh.write(event.model_dump_json() + "\n")
        self._fh.flush()

    # ─── Чтение ───

    def read_all(self) -> Iterator[Event]:
        if not self.path.is_file():
            return

        bad: tuple[int, str] | None = None  # (номер строки, причина)

        with self.path.open("r", encoding="utf-8") as fh:
            for lineno, raw in enumerate(fh, start=1):
                if bad is not None:
                    raise EventLogError(
                        f"event log damaged mid-file: line {bad[0]} "
                        f"({bad[1]}), after it there is more data. "
                        f"Refusing to silently skip mid-log events "
                        f"(append-only, §9.1)."
                    )
                raw = raw.rstrip("\n")
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                except Exception as exc:
                    bad = (lineno, f"invalid JSON: {str(exc)[:80]}")
                    continue
                if not isinstance(obj, dict):
                    bad = (lineno, "not a JSON object")
                    continue
                sv = obj.get("schema_version")
                if isinstance(sv, int) and sv > SCHEMA_VERSION:
                    if "criticality" not in obj:
                        raise EventLogError(
                            f"event log line {lineno}: future "
                            f"schema_version={sv} without criticality; "
                            f"cannot prove it is safe to skip (§39.3)")
                    try:
                        future_criticality = Criticality(obj["criticality"])
                    except (TypeError, ValueError) as exc:
                        raise EventLogError(
                            f"event log line {lineno}: future "
                            f"schema_version={sv} has unrecognized "
                            f"criticality {obj['criticality']!r}") from exc
                    if future_criticality is Criticality.OPTIONAL:
                        print(f'{{"event":"EventLogFutureSchemaSkipped",'
                              f'"line":{lineno},"schema_version":{sv},'
                              f'"criticality":"OPTIONAL"}}')
                        continue
                    raise EventLogError(
                        f"event log line {lineno}: future "
                        f"schema_version={sv} is "
                        f"{future_criticality.value}; refusing to skip a "
                        f"state-critical event (§39.3)")

                event_type = obj.get("type")
                registered = (EVENT_CRITICALITY.get(event_type)
                              if isinstance(event_type, str) else None)
                if registered is None:
                    raise EventLogError(
                        f"event log line {lineno}: event type "
                        f"{event_type!r} is not in EVENT_CRITICALITY; "
                        f"register the historical type before replay")
                if "criticality" in obj:
                    try:
                        obj["criticality"] = Criticality(
                            obj["criticality"]).value
                    except (TypeError, ValueError) as exc:
                        raise EventLogError(
                            f"event log line {lineno}: unrecognized "
                            f"criticality {obj['criticality']!r} for "
                            f"type {event_type!r}") from exc
                else:
                    # Historical record: поле появилось позже, значение
                    # берём из реестра.
                    obj["criticality"] = registered.value
                try:
                    yield Event.model_validate(obj)
                except Exception as exc:
                    bad = (lineno, f"event validation: {str(exc)[:80]}")
                    continue

        if bad is not None:
            # Повреждение в самом конце файла — ожидаемое последствие
            # crash посреди записи. Пропуск безопасен.
            print(f'{{"event":"EventLogTruncatedTail",'
                  f'"line":{bad[0]},"error":"{bad[1]}"}}')

    def max_event_id(self) -> int:
        """Максимальный id среди ВСЕХ парсабельных строк, включая
        события будущей схемы. Raw JSON до Event-валидации: откат кода
        на версию назад не должен приводить к коллизии live-id."""
        max_id = 0
        if not self.path.is_file():
            return max_id
        with self.path.open("r", encoding="utf-8") as fh:
            for raw in fh:
                raw = raw.rstrip("\n")
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                except Exception:
                    continue  # обрезанный хвост
                if isinstance(obj, dict) and isinstance(obj.get("id"), int):
                    if obj["id"] > max_id:
                        max_id = obj["id"]
        return max_id

    def read_after(self, event_id: int) -> Iterator[Event]:
        """События с id > event_id. Replay хвоста после restore."""
        for event in self.read_all():
            if event.id > event_id:
                yield event