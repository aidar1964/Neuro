"""Contract tests: Phase 5.2 — Self Model (§10) + Public Thoughts (§23)."""
from __future__ import annotations

import asyncio

from neuro.cognition.thoughts import thought_for
from neuro.emotion.self_model import QUESTIONS, answer_questions


# ─── Self Model (§10: 10 вопросов из состояния и памяти) ───


def _identity():
    return {
        "name": "Neuro", "creator": "Айдар", "creator_role": "создатель",
        "origin": "локальный компьютер как дом и тело",
        "core_identity": "искусственная личность, живущая внутри компьютера",
    }


def _skills():
    return {
        "notepad": {"successes": 2, "failures": 4, "confidence": 0.3,
                    "goal": "написать текст"},
        "calculator": {"successes": 4, "failures": 1, "confidence": 0.7,
                       "goal": "считать cos"},
        "broken_thing": {"successes": 0, "failures": 3,
                         "status": "needs_review", "goal": "g"},
    }


def _episodes():
    return [
        {"plan": "calculator", "outcome": "success",
         "route": ["launch", "digit_4"], "result": 0.707},
        {"plan": "notepad", "outcome": "failure",
         "error": "verify_text: words not visible"},
    ]


def test_self_model_answers_all_ten_questions():
    answers = answer_questions(
        identity=_identity(), skills=_skills(), episodes=_episodes(),
        knowledge=[], emotion={"curiosity": 0.8})

    for question in QUESTIONS:
        assert answers.get(question), f"пустой ответ: {question}"
    assert len(answers) == len(QUESTIONS)


def test_self_model_who_am_i_from_identity():
    answers = answer_questions(identity=_identity(), skills={}, episodes=[],
                               knowledge=[])
    assert "искусственная личность" in answers["кто я"]
    assert not answers["кто я"].startswith("Neuro — Neuro")


def test_self_model_can_and_cannot_split_skills():
    answers = answer_questions(
        identity=_identity(), skills=_skills(), episodes=[], knowledge=[])
    assert "notepad" in answers["что я умею"]  # есть успехи
    assert "broken_thing" in answers["что я не умею"]  # только падения
    assert "calculator" not in answers["что я не умею"]


def test_self_model_what_happened_uses_episodes():
    answers = answer_questions(
        identity=_identity(), skills={}, episodes=_episodes(), knowledge=[])
    assert "calculator: success" in answers["что со мной произошло"]
    assert "notepad: failure" in answers["что со мной произошло"]


def test_self_model_change_trend_counts_totals():
    answers = answer_questions(
        identity=_identity(), skills=_skills(), episodes=[], knowledge=[])
    trend = answers["как я изменилась со временем"]
    assert "успехов: 6" in trend  # notepad 2 + calculator 4
    assert "падений: 8" in trend  # notepad 4 + calculator 1 + broken 3
    assert "знаний: 0" in trend


def test_self_model_curiosity_reflects_emotion():
    answers = answer_questions(
        identity=_identity(), skills={}, episodes=[],
        knowledge=[], emotion={"curiosity": 0.9})
    assert "0.9" in answers["что мне интересно"]


# ─── Public Thought Generator (§23) ───


def test_thought_for_plan_start_never_speaks_raw_goal():
    """Цель плана — служебная строка (английский, путь к файлу, «the plan
    must fail honestly»); живой прогон 2026-11-23 проговорил её целиком.
    Зрителю — реплика по имени задачи, без известного имени — общая."""
    goal = ("open the browser, navigate to file:///D:/x/missing.html, "
            "verify 'Download ready' - the plan must fail honestly")
    thought = thought_for(
        "PlanStarted", {"plan": "browser_404", "goal": goal})
    assert thought == "Открою страничку и проверю, всё ли на месте"
    for payload in ({"plan": "llm-like", "goal": goal},
                    {"goal": goal}, {}):
        assert thought_for("PlanStarted", payload) == "Берусь за задачу"


def test_every_plan_in_handlers_has_an_opening_line():
    """Новая задача без реплики начинала бы общими словами: таблица
    реплик не должна отставать от планов в handlers.py."""
    import re
    from pathlib import Path

    import neuro.cognition.handlers as handlers
    from neuro.cognition.thoughts import _PLAN_OPENINGS

    source = Path(handlers.__file__).read_text(encoding="utf-8")
    names = set(re.findall(r'name="([a-z_0-9]+)",\s+goal=', source))
    assert {"calculator", "notepad", "browser_404"} <= names
    assert not names - set(_PLAN_OPENINGS), (
        f"нет первой реплики: {sorted(names - set(_PLAN_OPENINGS))}")


def test_thought_for_step_kind_uses_character_voice():
    assert thought_for("PlanStepStarted", {"kind": "open_trig_and_cos"}) == \
        "Так... где тут вообще этот cos?"
    assert thought_for("PlanStepStarted",
                       {"kind": "read_display"}) == "Читаю ответ с экрана"


def test_thought_for_unknown_step_kind_is_silent():
    assert thought_for("PlanStepStarted", {"kind": "совершенно_чужой"}) is None


def test_thought_for_failure_reflects_frustration_without_step_ids():
    """Живой прогон 2026-11-23: «Хм, verify_target заупрямился» — зритель
    услышал служебное имя шага. Реплика строится по kind шага."""
    calm = {"frustration": 0.2}
    angry = {"frustration": 0.9}
    payload = {"step": "verify_target", "kind": "verify_text_visible"}
    calm_thought = thought_for("PlanStepFailed", payload, emotion=calm)
    angry_thought = thought_for("PlanStepFailed", payload, emotion=angry)
    assert calm_thought == "Хм, тут чего-то не хватает"
    assert angry_thought == "Опять... не вижу того, что нужно"

    # вид шага без своей реплики и событие без kind — общие слова
    unknown_kind = thought_for(
        "PlanStepFailed", {"step": "press_cos", "kind": "press_target"},
        emotion=calm)
    no_kind = thought_for(
        "PlanStepFailed", {"step": "verify_target"}, emotion=angry)
    assert unknown_kind == "Хм, что-то тут не поддаётся"
    assert no_kind == "Опять... этот шаг не поддаётся"
    for thought in (calm_thought, angry_thought, no_kind):
        assert "verify_target" not in thought


def test_thought_for_text_verified_and_completion():
    assert thought_for("TextVerified", {}) == "Текст на месте!"
    done = thought_for("ScenarioCompleted", {}, emotion={"valence": 0.9})
    assert "Готово" in done


def test_thought_for_ignores_noise_events():
    assert thought_for("ActionExecuted", {}) is None
    assert thought_for("FocusTrace", {}) is None
    assert thought_for("SnapshotSaved", {}) is None


# ─── Интеграция: прокси-контекст порождает PublicThought ───


def test_runner_emits_public_thoughts(tmp_path):
    from neuro.cognition.handlers import HANDLERS
    from neuro.cognition.plan import Plan, Step
    from neuro.cognition.runner import run_plan

    thoughts_path = tmp_path / "public_thoughts.txt"
    recorder_events: list = []

    async def emit(event, **payload):
        recorder_events.append(event)

    from types import SimpleNamespace

    ctx = SimpleNamespace(
        find=__import__("types").SimpleNamespace(is_live=False),
        emit_event=emit,
        preemption_check=lambda: False,
    )
    plan = Plan(name="llm-like", goal="тестовая цель", steps=(
        Step(id="read_result", kind="read_display"),
    ))

    async def fake_read(hc, step):
        return "42"

    handlers = {"read_display": fake_read}

    result = asyncio.run(run_plan(
        ctx, plan, handlers, eyes="uia", thoughts_path=thoughts_path))

    assert result == "42"
    thoughts = [e for e in recorder_events if e == "PublicThought"]
    assert thoughts, "PublicThought не появился"
    file_text = thoughts_path.read_text(encoding="utf-8")
    assert "Читаю ответ с экрана" in file_text
