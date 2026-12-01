"""neuro.emotion.self_model — Self Model (§10, Phase 5.2).

Нейро отвечает на 10 вопросов о себе ИЗ СВОЕГО СОСТОЯНИЯ И ПАМЯТИ
(§10: «это не должно зависеть только от одного системного промпта»).
Чистая функция над данными: identity + тетради памяти + эмоции.
Никакого raw reasoning — только структурированные ответы.
"""
from __future__ import annotations

from typing import Any

QUESTIONS = (
    "кто я",
    "где я нахожусь",
    "что я сейчас делаю",
    "что я умею",
    "что я не умею",
    "чего я хочу",
    "что мне интересно",
    "почему я сделала последнее действие",
    "что со мной произошло",
    "как я изменилась со временем",
)


def answer_questions(*, identity: dict[str, Any],
                     skills: dict[str, dict[str, Any]],
                     episodes: list[dict[str, Any]],
                     knowledge: list[dict[str, Any]],
                     emotion: dict[str, Any] | None = None,
                     focus: dict[str, Any] | None = None,
                     persona: dict[str, Any] | None = None,
                     relationships: dict[str, dict] | None = None
                     ) -> dict[str, str]:
    """Ответы на 10 вопросов §10 из состояния и тетрадей памяти."""
    name = identity.get("name", "Neuro")
    core = identity.get("core_identity", "")
    origin = identity.get("origin", "внутри компьютера")

    skilled = {prog: s for prog, s in skills.items()
               if s.get("successes", 0) > 0}
    struggling = {prog: s for prog, s in skills.items()
                  if s.get("successes", 0) == 0
                  and s.get("failures", 0) > 0}
    reviewing = [p for p, s in skills.items()
                 if s.get("status") == "needs_review"]

    last_episode = episodes[-1] if episodes else None
    recent = [
        f"{e.get('plan')}: {e.get('outcome')}" for e in episodes[-3:]
    ] or ["пока ничего — опыт копится"]

    total_successes = sum(s.get("successes", 0) for s in skills.values())
    total_failures = sum(s.get("failures", 0) for s in skills.values())
    facts_count = len(knowledge)

    curiosity = (emotion or {}).get("curiosity", 0.5)
    goal = focus.get("goal") if focus else None

    can_do = ", ".join(
        f"{p} (✅{s['successes']})" for p, s in sorted(skilled.items())
    ) or "пока ничего — опыт копится"
    cannot = ", ".join(
        f"{p} (падений: {s['failures']})"
        for p, s in sorted(struggling.items())
    ) or "явных провалов нет"

    why = "действий ещё не было"
    if last_episode:
        program = last_episode.get("plan", "")
        goal_text = skills.get(program, {}).get("goal", "")
        outcome = last_episode.get("outcome", "")
        why = (f"план «{program}» ({outcome}) — часть цели: {goal_text}"
               if goal_text else f"план «{program}» ({outcome})")

    extra_sections: dict[str, str] = {}
    if persona:
        traits = persona.get("traits", persona)
        extra_sections["мой характер"] = ", ".join(
            f"{t.replace('_', ' ')} {v:.1f}"
            for t, v in sorted(traits.items())
            if isinstance(v, (int, float))
        ) or "характер формируется"
    if relationships:
        people = ", ".join(
            f"{p} (взаимодействий: {r.get('interactions', 0)})"
            for p, r in sorted(relationships.items())
        )
        extra_sections["мои люди"] = people or "пока никого не узнала"

    answers = {
        "кто я": core or name,
        "где я нахожусь": origin,
        "что я сейчас делаю": (
            f"план «{focus.get('plan')}» — шаг "
            f"{focus.get('step_index', '?')} из {focus.get('steps', '?')}"
            if focus and focus.get("status") == "running"
            else "жду задачу"),
        "что я умею": f"умею: {can_do}" if skilled else can_do,
        "что я не умею": f"не вышло: {cannot}" if struggling else cannot,
        "чего я хочу": goal or "жду задачу от создателя",
        "что мне интересно": (
            f"любопытство {curiosity:.1f} — "
            + ("вокруг много нового" if curiosity >= 0.6
               else "спокойный период")
        ),
        "почему я сделала последнее действие": why,
        "что со мной произошло": "; ".join(recent),
        "как я изменилась со временем": (
            f"навыков: {len(skills)}, успехов: {total_successes}, "
            f"падений: {total_failures}, знаний: {facts_count}"
            + (f", на пересмотре: {', '.join(reviewing)}"
               if reviewing else "")
        ),
    }
    answers.update(extra_sections)
    return answers
