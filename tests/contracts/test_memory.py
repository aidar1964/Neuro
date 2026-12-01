"""Contract tests: память Phase 4 (§8) — хранилище, навыки, эпизоды,
интеграция с планером. Память не должна ломать задачу."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from neuro.cognition.plan import Plan, Step
from neuro.cognition.runner import run_plan
from neuro.memory import episodes, skills
from neuro.memory.store import MemoryStore
from neuro.scenarios.base import ScenarioError


# ─── Store ───


def test_store_roundtrip_skills(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory")
    store.save_skills({"calculator": {"successes": 1}})
    assert store.load_skills() == {"calculator": {"successes": 1}}
    assert store.skills_path.exists()


def test_store_quarantines_corrupt_skills(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory")
    store.root.mkdir(parents=True, exist_ok=True)
    store.skills_path.write_text("{broken json", encoding="utf-8")

    skills_dict = store.load_skills()

    assert skills_dict == {}
    quarantined = list(store.root.glob("skills.json.corrupt-*"))
    assert len(quarantined) == 1


def test_store_episodes_append_only_and_skips_malformed(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory")
    store.root.mkdir(parents=True, exist_ok=True)
    store.episodes_path.write_text(
        '{"id": "e1"}\nNOT JSON AT ALL\n\n{"id": "e2"}\n',
        encoding="utf-8")

    episodes_list = store.read_episodes()

    assert [e["id"] for e in episodes_list] == ["e1", "e2"]
    store.append_episode({"id": "e3"})
    assert [e["id"] for e in store.read_episodes()] == ["e1", "e2", "e3"]


# ─── Skill Memory (§8.2) ───


def test_skill_success_builds_confidence(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory")
    now = 1000.0
    skill = None
    for _ in range(3):
        skill = skills.record_success(
            store, "notepad", "написать текст", ["launch", "type"], now)
        now += 5
    assert skill["successes"] == 3
    assert skill["confidence"] == pytest.approx(0.8)
    assert skill["status"] == "active"
    assert skills.is_reliable(skills.recall(store, "notepad", now))


def test_skill_three_failures_in_a_row_needs_review(tmp_path: Path):
    """§8.2: навык не должен становиться источником тихих отказов."""
    store = MemoryStore(tmp_path / "memory")
    now = 1000.0
    skill = None
    for _ in range(3):
        skill = skills.record_failure(
            store, "notepad", "написать текст", ["launch"],
            "verify_text: words not visible", now)
        now += 5
    assert skill["failures"] == 3
    assert skill["consecutive_failures"] == 3
    assert skill["status"] == "needs_review"
    assert not skills.is_reliable(skill)


def test_skill_success_resets_consecutive_failures(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory")
    now = 1000.0
    skills.record_failure(store, "t", "g", ["a"], "boom", now)
    skill = skills.record_success(store, "t", "g", ["a"], now + 1)
    assert skill["consecutive_failures"] == 0
    assert skill["status"] == "active"


def test_recall_decays_confidence_after_two_idle_weeks(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory")
    now = 1000.0
    skills.record_success(store, "t", "g", ["a"], now)
    before = skills.recall(store, "t", now)
    assert before["confidence"] == pytest.approx(0.6)

    two_weeks_later = now + 15 * 86400
    after = skills.recall(store, "t", two_weeks_later)
    assert after["confidence"] == pytest.approx(
        before["confidence"] - skills.DECAY_PENALTY)


# ─── Episodic Memory ───


def test_episode_record_and_recent(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory")
    episodes.record_episode(
        store, episode_id="notepad-1", timestamp=1000.0,
        plan="notepad", outcome="success", duration_s=12.5,
        route=["launch", "type"])
    episodes.record_episode(
        store, episode_id="notepad-2", timestamp=2000.0,
        plan="notepad", outcome="failure", error="boom")

    recent = episodes.recent_episodes(store, limit=1)
    assert recent[0]["outcome"] == "failure"
    lines = store.episodes_path.read_text(
        encoding="utf-8").strip().splitlines()
    assert len(lines) == 2  # append-only: обе строки на месте


# ─── Интеграция с планером ───


class _Ctx:
    """Утиная утка для run_plan: emit_event + preemption_check + find."""

    def __init__(self):
        from types import SimpleNamespace

        self.events: list[dict] = []
        self.find = SimpleNamespace(is_live=False)

    async def emit_event(self, type_, **payload):
        self.events.append({"type": type_, **payload})

    def preemption_check(self):
        return False


async def _done(hc, step):
    return "done"


async def _failing(hc, step):
    raise ScenarioError("verify_text: not visible")


def _plan(name):
    return Plan(name=name, goal="g", steps=(Step(id="only", kind="only"),))


def _handlers(fail: bool):
    return {"only": _failing} if fail else {"only": _done}


def test_run_plan_records_success_skill_and_episode(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory")
    recorder = _Ctx()
    plan = _plan("tiny_task")

    result = asyncio.run(
        run_plan(recorder, plan, _handlers(False), memory=store))

    assert result == "done"
    skill = store.load_skills()["tiny_task"]
    assert skill["successes"] == 1 and skill["status"] == "active"
    eps = store.read_episodes()
    assert len(eps) == 1 and eps[0]["outcome"] == "success"
    recorded = [e for e in recorder.events if e["type"] == "MemoryRecorded"]
    assert recorded


def test_run_plan_records_failure(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory")
    recorder = _Ctx()

    with pytest.raises(ScenarioError):
        asyncio.run(run_plan(
            recorder, _plan("sad_task"), _handlers(True), memory=store))

    skill = store.load_skills()["sad_task"]
    assert skill["failures"] == 1
    assert skill["last_error"].startswith("verify_text")
    eps = store.read_episodes()
    assert eps[0]["outcome"] == "failure"


def test_run_plan_recalls_skill_on_second_run(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory")
    recorder = _Ctx()
    plan = _plan("tiny_task")

    asyncio.run(run_plan(recorder, plan, _handlers(False), memory=store))
    asyncio.run(run_plan(recorder, plan, _handlers(False), memory=store))

    recalled = [e for e in recorder.events if e["type"] == "MemoryRecalled"]
    assert len(recalled) == 1  # первый прогон — памяти ещё нет
    assert recalled[0]["successes"] == 1


def test_memory_failure_never_breaks_the_task(tmp_path: Path, monkeypatch):
    store = MemoryStore(tmp_path / "memory")
    recorder = _Ctx()

    def exploding_save(skills_dict):
        raise OSError("disk full")

    monkeypatch.setattr(store, "save_skills", exploding_save)
    result = asyncio.run(
        run_plan(recorder, _plan("tiny_task"), _handlers(False),
                 memory=store))

    assert result == "done"  # задача завершена, несмотря на сбой памяти


def test_run_plan_without_memory_just_works(tmp_path: Path):
    recorder = _Ctx()
    result = asyncio.run(
        run_plan(recorder, _plan("tiny_task"), _handlers(False)))
    assert result == "done"
    assert "MemoryRecalled" not in [e["type"] for e in recorder.events]
