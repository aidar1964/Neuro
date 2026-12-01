"""neuro.memory.skills — Skill Memory (§8).

Форма из спеки: программа → цель → известный маршрут (маршрут = id
шагов плана) → условия → успехи → ошибки. Provenance (source, updated_at)
пишется в момент записи (§8.1). Правила §8.2: неудача снижает
confidence, три подряд — навык «требует пересмотра»; две недели без
использования — штраф confidence при recall (деградация по времени).
Навык не должен превращаться из ускорителя в источник тихих отказов.
"""
from __future__ import annotations

from typing import Any

from neuro.memory.store import MemoryStore

SECONDS_PER_DAY = 86400
DECAY_AFTER_DAYS = 14
DECAY_PENALTY = 0.3
CONFIDENCE_FLOOR = 0.3
SUCCESS_BOOST = 0.1
FAILURE_DROP = 0.3
CONSECUTIVE_FAILURE_LIMIT = 3


def _new_skill(plan_name: str, goal: str, route: list[str],
               now: float) -> dict[str, Any]:
    return {
        "program": plan_name,
        "goal": goal,
        "route": list(route),
        "successes": 0,
        "failures": 0,
        "consecutive_failures": 0,
        "confidence": 0.5,  # новый навык — осторожный оптимизм
        "last_outcome": None,
        "last_error": None,
        "status": "active",  # active | needs_review
        "source": "plan_executor",  # §8.1 provenance
        "created_at": now,
        "updated_at": now,
    }


def recall(store: MemoryStore, plan_name: str, now: float) -> dict | None:
    """Вспомнить навык задачи (с деградацией по простою, §8.2)."""
    skills = store.load_skills()
    skill = skills.get(plan_name)
    if skill is None:
        return None
    age_days = max(0.0, (now - skill.get("updated_at", now)) / SECONDS_PER_DAY)
    if (age_days >= DECAY_AFTER_DAYS
            and skill.get("confidence", 0) > CONFIDENCE_FLOOR):
        skill["confidence"] = max(
            CONFIDENCE_FLOOR, skill["confidence"] - DECAY_PENALTY)
        skill["updated_at"] = now
        skills[plan_name] = skill
        store.save_skills(skills)
    return skill


def record_success(store: MemoryStore, plan_name: str, goal: str,
                   route: list[str], now: float) -> dict[str, Any]:
    skills = store.load_skills()
    skill = skills.get(plan_name) or _new_skill(
        plan_name, goal, route, now)
    skill["successes"] += 1
    skill["consecutive_failures"] = 0
    skill["confidence"] = min(1.0, skill.get("confidence", 0.5) + SUCCESS_BOOST)
    skill["last_outcome"] = "success"
    skill["last_error"] = None
    skill["status"] = "active"
    if route:
        skill["route"] = list(route)
    skill["updated_at"] = now
    skills[plan_name] = skill
    store.save_skills(skills)
    return skill


def record_failure(store: MemoryStore, plan_name: str, goal: str,
                   route: list[str], error: str | None,
                   now: float) -> dict[str, Any]:
    skills = store.load_skills()
    skill = skills.get(plan_name) or _new_skill(
        plan_name, goal, route, now)
    skill["failures"] += 1
    skill["consecutive_failures"] += 1
    skill["confidence"] = max(
        CONFIDENCE_FLOOR, skill.get("confidence", 0.5) - FAILURE_DROP)
    skill["last_outcome"] = "failure"
    skill["last_error"] = (error or "")[:200]
    if skill["consecutive_failures"] >= CONSECUTIVE_FAILURE_LIMIT:
        # §8.2: навык не должен становиться источником тихих отказов —
        # помечаем «требует пересмотра».
        skill["status"] = "needs_review"
    skill["updated_at"] = now
    skills[plan_name] = skill
    store.save_skills(skills)
    return skill


def is_reliable(skill: dict[str, Any] | None) -> bool:
    return bool(
        skill
        and skill.get("status") == "active"
        and skill.get("confidence", 0) >= 0.5
    )
