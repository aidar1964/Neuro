"""neuro.memory.relationships — Relationship Memory (§8/§13).

Отношения к людям меняются ПОСТЕПЕННО от повторяющихся
взаимодействий (§13: familiarity/trust/respect/affection/annoyance/
reliability/history). Создатель — особое место (§13). Provenance
(§8.1) в момент записи. Атомарная запись.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PARAMS = ("familiarity", "trust", "respect", "affection",
          "annoyance", "reliability")
HISTORY_LIMIT = 10


class RelationshipStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    @property
    def relationships_path(self) -> Path:
        return self.root / "relationships.json"

    def load(self) -> dict[str, dict[str, Any]]:
        if not self.relationships_path.exists():
            return {}
        try:
            data = json.loads(
                self.relationships_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
        return data if isinstance(data, dict) else {}

    def save(self, relationships: dict[str, dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.relationships_path.with_name("relationships.json.tmp")
        tmp.write_text(
            json.dumps(relationships, ensure_ascii=False, indent=2),
            encoding="utf-8")
        tmp.replace(self.relationships_path)

    def get(self, name: str, *, creator: bool = False,
            now: float = 0.0) -> dict[str, Any]:
        """Отношения с человеком; для нового — стартовые значения.
        Создателю (§13) — особое место: доверие и близость выше."""
        people = self.load()
        person = people.get(name)
        if person:
            return person
        starter = {
            "name": name,
            "familiarity": 0.8 if creator else 0.3,
            "trust": 0.8 if creator else 0.4,
            "affection": 0.7 if creator else 0.4,
            "respect": 0.7,
            "annoyance": 0.1,
            "reliability": 0.7 if creator else 0.4,
            "interactions": 0,
            "history": [],
            "first_seen": now,
            "last_seen": now,
            "source": "relationship_memory",  # §8.1
        }
        people[name] = starter
        self.save(people)
        return starter

    def touch(self, name: str, *, creator: bool = False,
              outcome: str | None = None, note: str | None = None,
              now: float = 0.0) -> dict[str, Any]:
        """Градуальное обновление отношений от взаимодействия (§13:
        «изменяется постепенно на основе повторяющихся взаимодействий»)."""
        person = self.get(name, creator=creator, now=now)
        person["interactions"] += 1
        person["last_seen"] = now
        if outcome == "success":
            person["familiarity"] = _clamp(
                person["familiarity"] + 0.03)
            person["affection"] = _clamp(person["affection"] + 0.02)
            person["annoyance"] = _clamp(person["annoyance"] - 0.02)
        elif outcome == "failure":
            person["annoyance"] = _clamp(person["annoyance"] + 0.03)
        if note:
            history: list = person.setdefault("history", [])
            history.append({"at": now, "note": note[:120]})
            person["history"] = history[-HISTORY_LIMIT:]
        person["updated_at"] = now
        person["source"] = "relationship_memory"
        people = self.load()
        people[name] = person
        self.save(people)
        return person


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))
