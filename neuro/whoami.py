"""Спросить Нейро о себе: python -m neuro.whoami

Self Model (§10): 10 вопросов из §10 спеки, ответы собираются из
identity.yaml и тетрадей памяти (data/memory/). Без живого Runtime —
«спросить о себе» можно в любой момент.
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from neuro.emotion.self_model import QUESTIONS, answer_questions
from neuro.memory.relationships import RelationshipStore
from neuro.memory.semantic import SemanticStore
from neuro.memory.store import MemoryStore
from neuro.paths import project_root


def _last_emotion(log_path: Path) -> dict | None:
    """Последний снимок эмоций из хвоста Event Log (дёшево и честно)."""
    if not log_path.exists():
        return None
    emotion = None
    with log_path.open("r", encoding="utf-8") as stream:
        tail = stream.readlines()[-100:]
    for line in tail:
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "EmotionChanged":
            emotion = event.get("payload")
    return emotion


def main() -> int:
    root = project_root()
    identity_path = root / "config" / "identity.yaml"
    identity = {}
    if identity_path.exists():
        identity = yaml.safe_load(
            identity_path.read_text(encoding="utf-8")) or {}

    memory_root = root / "data" / "memory"
    skills_store = MemoryStore(memory_root)
    semantic_store = SemanticStore(memory_root)

    knowledge = semantic_store.load().get("facts", {})
    emotion = _last_emotion(root / "data" / "event_log" / "events.jsonl")
    persona = skills_store.load_persona()
    relationships = RelationshipStore(memory_root).load()

    answers = answer_questions(
        identity=identity,
        skills=skills_store.load_skills(),
        episodes=skills_store.read_episodes(limit=10),
        knowledge=list(knowledge.values()),
        emotion=emotion,
        persona=persona,
        relationships=relationships,
    )

    print(f"=== {identity.get('name', 'Neuro')} о себе ===")
    for question in QUESTIONS:
        print(f"{question}: {answers.get(question, '')}")
    for section in ("мой характер", "мои люди"):
        if answers.get(section):
            print(f"{section}: {answers[section]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
