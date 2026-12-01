"""neuro.memory.consolidation — переписыватель сырого лога (Phase 4.2).

Читает Event Log, находит ПОВТОРЯЮЩИЕСЯ паттерны падений (кластеры
одинаковых сигнатур) и складывает выводы в Semantic Memory (§8).
Не изменяет и не удаляет Event Log (он append-only, §9).

Сигнатура ошибки: регистр стёрт, цифры -> #, содержимое скобок [..] ->
[...] — разные цифры/слова в скобках дают одну сигнатуру, разные ТИПЫ
падений — разные.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from neuro.memory.semantic import SemanticStore

FAILURE_TYPES = ("ScenarioFailed", "PlanStepFailed")
MIN_REPETITIONS = 2


def error_signature(error: str) -> str:
    """Сигнатура ошибки: цифры -> #, скобки [..] -> [...], пробелы
    схлопнуты, регистр стёрт. «digit_4: partial (in=0.0003)» и
    «digit_7: partial (in=0.0001)» -> одна сигнатура."""
    text = (error or "").strip().casefold()
    text = re.sub(r"\[[^\]]*\]", "[...]", text)
    text = re.sub(r"\d+", "#", text)
    text = re.sub(r"\s+", " ", text)
    return text[:200]


def _load_failures(log_path: Path) -> list[tuple[float, str]]:
    failures: list[tuple[float, str]] = []
    if not log_path.exists():
        return failures
    with log_path.open("r", encoding="utf-8") as stream:
        for line in stream:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("type") not in FAILURE_TYPES:
                continue
            error = event.get("payload", {}).get("error") or ""
            timestamp = float(event.get("timestamp", 0.0))
            failures.append((timestamp, error))
    return failures


def consolidate(store: SemanticStore, log_path: Path, *,
                min_repeats: int = MIN_REPETITIONS,
                now: float | None = None) -> list[dict[str, Any]]:
    """Найти повторяющиеся паттерны падений и записать их в знания.
    Возвращает список фактов, созданных/обновлённых при этом прогоне."""
    now = time.time() if now is None else now
    failures = _load_failures(log_path)

    clusters: dict[str, dict] = {}
    for timestamp, error in failures:
        signature = error_signature(error)
        if not signature:
            continue
        cluster = clusters.setdefault(signature, {
            "count": 0,
            "example": error,
            "first": timestamp,
            "last": timestamp,
        })
        cluster["count"] += 1
        cluster["first"] = min(cluster["first"], timestamp)
        cluster["last"] = max(cluster["last"], timestamp)
        if len(cluster["example"]) > len(error):
            cluster["example"] = error  # самый информативный пример

    created: list[dict[str, Any]] = []
    for signature, cluster in clusters.items():
        if cluster["count"] < min_repeats:
            continue
        fact = store.upsert_fact(signature, {
            "topic": "recurring_failure",
            "text": (f"повторяющийся сбой (×{cluster['count']}): "
                     f"{cluster['example'][:180]}"),
            "count": cluster["count"],
            "first_seen": cluster["first"],
            "last_seen": cluster["last"],
            "source": "consolidator",
            "confidence": min(0.9, 0.5 + cluster["count"] * 0.1),
            "timestamp": now,
        })
        created.append(fact)
    return created
