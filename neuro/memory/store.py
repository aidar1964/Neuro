"""neuro.memory.store — файловое хранилище памяти (Phase 4, §8).

skills.json — словарь навыков по имени задачи; episodes.jsonl —
append-only журнал итогов прогонов (по духу §9: одна строка = один
эпизод). Запись атомарная (tmp + replace). Битый skills.json не роняет
Нейро: файл переименовывается в *.corrupt-<ts>, память начинается
с чистого листа (честнее тихой интерпретации).
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


class MemoryStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    @property
    def skills_path(self) -> Path:
        return self.root / "skills.json"

    @property
    def episodes_path(self) -> Path:
        return self.root / "episodes.jsonl"

    # ─── Skills ───

    def load_skills(self) -> dict[str, dict[str, Any]]:
        if not self.skills_path.exists():
            return {}
        try:
            data = json.loads(
                self.skills_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            self._quarantine(self.skills_path)
            return {}
        return data if isinstance(data, dict) else {}

    def save_skills(self, skills: dict[str, dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.skills_path.with_name("skills.json.tmp")
        tmp.write_text(
            json.dumps(skills, ensure_ascii=False, indent=2),
            encoding="utf-8")
        tmp.replace(self.skills_path)

    def _quarantine(self, path: Path) -> None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        try:
            path.rename(path.with_name(f"{path.name}.corrupt-{stamp}"))
        except OSError:
            pass

    # ─── Episodes ───

    # ─── Persona ───

    def load_persona(self) -> dict[str, Any] | None:
        path = self.root / "persona.json"
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None
        return data if isinstance(data, dict) else None

    def save_persona(self, persona: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.root / "persona.json.tmp"
        tmp.write_text(
            json.dumps(persona, ensure_ascii=False, indent=2),
            encoding="utf-8")
        tmp.replace(self.root / "persona.json")

    def append_episode(self, episode: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        line = json.dumps(episode, ensure_ascii=False)
        with self.episodes_path.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")

    def read_episodes(self, limit: int = 20) -> list[dict[str, Any]]:
        if not self.episodes_path.exists():
            return []
        episodes: list[dict[str, Any]] = []
        with self.episodes_path.open("r", encoding="utf-8") as stream:
            for line in stream:
                line = line.strip()
                if not line:
                    continue
                try:
                    episodes.append(json.loads(line))
                except json.JSONDecodeError:
                    continue  # битая строка — пропустить, не ронять
        return episodes[-limit:]
