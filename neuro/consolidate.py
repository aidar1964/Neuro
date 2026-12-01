"""Переписыватель (Phase 4.2): Event Log -> Semantic Memory.

Читает сырой Event Log, находит повторяющиеся паттерны падений и
складывает их в тетрадь знаний (data/memory/knowledge.json).
Запуск: python -m neuro.consolidate [--min-repeats 2]
"""
from __future__ import annotations

import argparse
from pathlib import Path

from neuro.memory.consolidation import consolidate
from neuro.memory.semantic import SemanticStore
from neuro.paths import project_root


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--min-repeats", type=int, default=2,
                        help="минимум повторов для факта (default 2)")
    args = parser.parse_args()

    root = project_root()
    store = SemanticStore(root / "data" / "memory")
    log_path = root / "data" / "event_log" / "events.jsonl"

    facts = consolidate(store, log_path, min_repeats=args.min_repeats)

    if not facts:
        print("Новых повторяющихся паттернов не найдено.")
        return 0
    print(f"Записано фактов: {len(facts)}")
    for fact in facts:
        print(f"  [{fact['count']}x] {fact['text']}")
    print(f"Знания: {store.knowledge_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
