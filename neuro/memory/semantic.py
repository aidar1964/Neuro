"""neuro.memory.semantic — Semantic Memory (§8): тетрадь знаний.

Факты о мире и о себе, извлечённые консолидатором из сырого Event Log
(§8.1 provenance в момент записи). Атомарная запись, upsert по
сигнатуре — повторные прогоны консолидации не создают дубликатов.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class SemanticStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    @property
    def knowledge_path(self) -> Path:
        return self.root / "knowledge.json"

    def load(self) -> dict[str, dict[str, Any]]:
        if not self.knowledge_path.exists():
            return {}
        try:
            data = json.loads(
                self.knowledge_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
        return data if isinstance(data, dict) else {}

    def save(self, knowledge: dict[str, dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.knowledge_path.with_name("knowledge.json.tmp")
        tmp.write_text(
            json.dumps(knowledge, ensure_ascii=False, indent=2),
            encoding="utf-8")
        tmp.replace(self.knowledge_path)

    def upsert_fact(self, signature: str, fact: dict[str, Any]) -> dict:
        """Факт по сигнатуре: новый или обновлённый (count/timestamp)."""
        knowledge = self.load()
        facts: dict[str, dict] = knowledge.setdefault("facts", {})
        fact["signature"] = signature
        facts[signature] = fact
        self.save(knowledge)
        return fact

    def facts(self, topic: str | None = None) -> list[dict[str, Any]]:
        knowledge = self.load()
        all_facts = knowledge.get("facts", {})
        rows = list(all_facts.values())
        if topic is not None:
            rows = [f for f in rows if f.get("topic") == topic]
        return sorted(rows, key=lambda f: f.get("timestamp", 0), reverse=True)
