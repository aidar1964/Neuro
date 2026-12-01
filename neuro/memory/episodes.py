"""neuro.memory.episodes — Episodic Memory (§8).

Append-only журнал итогов прогонов: одна строка JSONL = один эпизод
(запуск задачи). Читается глазами и кодом; битые строки пропускаются.
"""
from __future__ import annotations

from typing import Any

from neuro.memory.store import MemoryStore


def record_episode(store: MemoryStore, *, episode_id: str, timestamp: float,
                   plan: str, outcome: str, error: str | None = None,
                   duration_s: float | None = None,
                   route: list[str] | None = None,
                   result: Any = None) -> dict[str, Any]:
    episode = {
        "id": episode_id,
        "timestamp": timestamp,
        "plan": plan,
        "outcome": outcome,  # success | failure
        "error": error,
        "duration_s": duration_s,
        "route": route,
        "result": result,
        "source": "plan_executor",  # §8.1 provenance
    }
    store.append_episode(episode)
    return episode


def recent_episodes(store: MemoryStore, limit: int = 20) -> list[dict[str, Any]]:
    return store.read_episodes(limit=limit)
