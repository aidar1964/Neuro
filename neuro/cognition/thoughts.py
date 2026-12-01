"""neuro.cognition.thoughts — Public Thought Generator (§23, Phase 5.2).

Мысли для зрителя: безопасная персонажная самопечь («Так... где тут
вообще этот cos?»), порождённая ТОЛЬКО из структурированного события и
эмоций. Raw reasoning и внутренние строки физически не проходят через
генератор: он — чистая функция над (event_type, payload, emotion).
Цель плана и id шага — тоже служебные строки (английский, путь к
файлу, «verify_target»): зритель слышит только реплику по имени задачи
и по kind шага.
Шаблоны в характере (§12: остроумная, дерзкая); это MVP — LLM-варианты
добавятся после подключения модели.
"""
from __future__ import annotations

from typing import Any

# Первая реплика по имени задачи (PlanStarted). Цель плана не
# проговаривается никогда: она написана для инженера, не для зрителя.
_PLAN_OPENINGS: dict[str, str] = {
    "calculator": "Нужно кое-что посчитать",
    "calculator_expression": "Ща посчитаем один примерчик",
    "notepad": "Открою Блокнот — надо кое-что написать",
    "notepad_note": "В Блокноте надо поправить заметку",
    "browser": "Открою браузер и проверю, что там на странице",
    "browser_action": "Нужно нажать одну кнопку в браузере",
    "browser_moving": "Тут кнопка убегает. Ну-ну, догоним",
    "browser_form": "Заполню формочку — дел на минуту",
    "browser_form_error": "Форма, значит. Ну, попробуем",
    "browser_popup": "Открою страницу и для начала уберу баннер",
    "browser_404": "Открою страничку и проверю, всё ли на месте",
    "browser_scroll": "Кнопка где-то внизу страницы. Найдём",
    "browser_slow": "Страница грузится. Подожду, куда спешить",
    "browser_many_similar": "Кнопки одинаковые, нужна одна. Разберёмся",
    "browser_tabs": "Открою свою вкладку — чужие не трогаю",
    "browser_find": "Нужное место где-то на странице. Полистаю",
}
_PLAN_OPENING_DEFAULT = "Берусь за задачу"

# Мысли по kind шага (PlanStepStarted)
_STEP_THOUGHTS: dict[str, str] = {
    "launch_or_focus": "Ищу окно приложения...",
    "ensure_mode": "Сверяю режим",
    "ensure_angle_unit": "Сверяю градусы",
    "stabilize_display": "Секунду, экран успокаивается",
    "clear_display": "Чищу дисплей",
    "type_text": "Печатаю",
    "press_target": "Нажимаю кнопку",
    "open_trig_and_cos": "Так... где тут вообще этот cos?",
    "read_display": "Читаю ответ с экрана",
    "verify_text_visible": "Проверяю, что текст на месте",
    "scroll_to_text": "Листаю страницу и ищу",
}

# Что не поддалось, по kind шага (PlanStepFailed): (спокойно, раздражение >= 0.6)
_FAIL_THOUGHTS: dict[str, tuple[str, str]] = {
    "launch_or_focus": ("Никак не найду окно...",
                        "Опять... окно не находится"),
    "click_text": ("Куда запропастилась эта кнопка?",
                   "Опять... эта кнопка не даётся"),
    "type_text": ("Хм, печатается что-то не то",
                  "Опять... печатается не то"),
    "press_key": ("Хм, клавиши не слушаются",
                  "Опять... клавиши не в настроении"),
    "verify_text_visible": ("Хм, тут чего-то не хватает",
                            "Опять... не вижу того, что нужно"),
    "scroll_to_text": ("Так, где же это место...",
                       "Опять... нет этого места на странице"),
}
_FAIL_THOUGHT_DEFAULT = ("Хм, что-то тут не поддаётся",
                         "Опять... этот шаг не поддаётся")


def _frustrated(emotion: dict | None) -> bool:
    return bool(emotion) and emotion.get("frustration", 0) >= 0.6


def thought_for(event_type: str, payload: dict,
                *, emotion: dict | None = None) -> str | None:
    """Мысль по событию, или None (шум не заслуживает мысли).
    Только событие и эмоции — raw reasoning не проходит (§23)."""
    frustration = (emotion or {}).get("frustration", 0.0)
    valence = (emotion or {}).get("valence", 0.5)

    if event_type == "PlanStarted":
        return _PLAN_OPENINGS.get(payload.get("plan", ""),
                                  _PLAN_OPENING_DEFAULT)

    if event_type == "MemoryRecalled":
        successes = payload.get("successes", 0)
        return (f"Помню эту задачу — делала уже {successes} раз"
                if successes else None)

    if event_type == "PlanStepStarted":
        kind = payload.get("kind", "")
        return _STEP_THOUGHTS.get(kind)

    if event_type == "PlanStepFailed":
        calm, angry = _FAIL_THOUGHTS.get(
            payload.get("kind", ""), _FAIL_THOUGHT_DEFAULT)
        return angry if frustration >= 0.6 else calm

    if event_type == "PatienceSpent":
        return "Всё, терпение кончилось"

    if event_type == "TextVerified":
        return "Текст на месте!"

    if event_type == "ScenarioCompleted":
        return ("Готово — и как красиво вышло!" if valence >= 0.7
                else "Готово!")

    return None
