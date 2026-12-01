"""neuro.cognition.llm_planner — LLM как второй движок планирования
(§37.2).

Модель получает цель человека и каталог шагов-LEGO (только существующие
kind'ы из HANDLERS) и возвращает план в нашем JSON-формате. Дальше —
строгая валидация build_plan + реестр kinds + схема params; ошибки
валидации отправляются модели на исправление ОДИН раз, вторая
невалидная попытка окончательная. LLM не управляет компьютером: она
может только скомпоновать чек-лист из готовых блоков — песочница и
Guardian остаются без изменений.

Границы композиции жёсткие: длина плана, max_retries шага и число
recovery-повторов ограничены именованными константами; превышение —
явный отказ с событием в Event Log, а не тихий цикл. Исполнение
LLM-плана ограничено по wall-clock (проверка между атомарными шагами,
§27.1 — внутрь шага таймер не лезет).
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from neuro.cognition.llm_policy import (
    missing_verification,
    policy_violations,
    rules_text,
)
from neuro.cognition.plan import (
    Plan,
    PlanValidationError,
    build_plan,
    find_recovery_loop,
    validate_plan_kinds,
)
from neuro.core.events import Event, Priority, new_event
from neuro.scenarios.base import ScenarioError

# ─── Жёсткие границы LLM-композиции (§37.2) ───
# Значения — осознанные потолки, не результаты настройки под прогон.
MAX_PLAN_STEPS = 30
MAX_STEP_RETRIES = 3
MAX_TOTAL_RECOVERY_REPEATS = 6
MAX_PLAN_SECONDS = 300.0
MAX_PLAN_ATTEMPTS = 2  # одна исправляющая попытка, вторая ошибка финальна

# Event Log принимает Event синхронно (EventLog.append); None — валидный
# план можно собрать и без журнала, отказы тогда просто не пишутся.
EventSink = Callable[[Event], None]


class _Params(BaseModel):
    """Строгая схема params шага: лишние поля и чужие типы — отказ.

    strict=True сознательно: "3" вместо 3.0 — ошибка композиции, а не
    повод для pydantic-коэрции.
    """
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class _WindowParams(_Params):
    title_words: list[str] = Field(min_length=1)
    processes: list[str] = Field(default_factory=list)


class _LaunchOrFocusParams(_Params):
    window: _WindowParams | None = None
    search_query: str = "калькулятор"
    settle_seconds: float = Field(default=2.0, ge=0)


class _TypeTextParams(_Params):
    text: str = Field(min_length=1)
    window: _WindowParams | None = None
    pace: float = Field(default=1.0, ge=1.0, le=8.0)


class _TypeCharParams(_Params):
    char: str = Field(min_length=1, max_length=1)


class _PressKeyParams(_Params):
    key: str = Field(min_length=1)
    verify: bool = True
    window: _WindowParams | None = None
    only_if_text: str | None = None


class _WaitParams(_Params):
    seconds: float = Field(ge=0)


class _FocusWindowParams(_Params):
    window: _WindowParams


class _ClickTextParams(_Params):
    text: str = Field(min_length=1)
    window: _WindowParams | None = None
    upscale: float = Field(default=2.0, gt=0)
    anchor: str | None = Field(default=None, min_length=1)


class _PressTargetParams(_Params):
    target_aid: str = Field(min_length=1)
    names: list[str] = Field(default_factory=list)


class _VerifyTextVisibleParams(_Params):
    text: str = Field(min_length=1)
    expect_words: list[str] | None = None
    window: _WindowParams | None = None


class _ScrollToTextParams(_Params):
    text: str = Field(min_length=1)
    expect_words: list[str] | None = None
    window: _WindowParams | None = None
    max_pages: int = Field(default=12, ge=1, le=40)


class _EmptyParams(_Params):
    pass


# Публичный контракт params — ровно то, что описано в STEP_CATALOG.
# Внутренние debug-ручки обработчиков (fail_dir, capture_retries,
# locate_budget_ms) сюда не входят: модели их задавать нельзя.
STEP_PARAM_SCHEMAS: dict[str, type[_Params]] = {
    "launch_or_focus": _LaunchOrFocusParams,
    "ensure_mode": _EmptyParams,
    "stabilize_display": _EmptyParams,
    "ensure_angle_unit": _EmptyParams,
    "clear_display": _EmptyParams,
    "type_char": _TypeCharParams,
    "type_text": _TypeTextParams,
    "press_key": _PressKeyParams,
    "wait": _WaitParams,
    "focus_window": _FocusWindowParams,
    "click_text": _ClickTextParams,
    "press_target": _PressTargetParams,
    "open_trig_and_cos": _EmptyParams,
    "read_display": _EmptyParams,
    "verify_text_visible": _VerifyTextVisibleParams,
    "scroll_to_text": _ScrollToTextParams,
}


class _Rejection(PlanValidationError):
    """Отказ композиции с машинным reason для Event Log."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


def _catalog_text() -> str:
    """Каталог шагов человеческим языком — «набор LEGO» для модели."""
    lines = []
    for entry in STEP_CATALOG:
        lines.append(f"- kind: {entry['kind']} — {entry['when']}")
        for key, value in entry["params"].items():
            lines.append(f"    {key}: {value}")
    return "\n".join(lines)


STEP_CATALOG: tuple[dict[str, Any], ...] = (
    {"kind": "launch_or_focus",
     "when": "открыть приложение через поиск Windows или сфокусировать уже открытое окно приложения",
     "params": {
         "window": {"title_words": ["слова заголовка окна"],
                    "processes": ["процессы приложения"]},
         "search_query": "что печатать в поиске Windows",
         "settle_seconds": "пауза после запуска в секундах (например 1.2)"}},
    {"kind": "ensure_mode",
     "when": "Калькулятор: убедиться, что режим «Инженерный» (если уже там — ничего не делать)",
     "params": {}},
    {"kind": "stabilize_display",
     "when": "Калькулятор: дождаться стабильного дисплея перед следующими шагами",
     "params": {}},
    {"kind": "ensure_angle_unit",
     "when": "Калькулятор: переключить единицы угла на градусы (DEG)",
     "params": {}},
    {"kind": "clear_display",
     "when": "Калькулятор: очистить дисплей",
     "params": {}},
    {"kind": "type_char",
     "when": "нажать один символ клавиатурой",
     "params": {"char": "один символ"}},
    {"kind": "type_text",
     "when": "набрать строку текста по символам (одна проверка в конце)",
     "params": {"text": "строка",
                "pace": "темп набора: 1 — как человек (по умолчанию), 6 — быстро (адресная строка)",
                "window": {"title_words": ["слова заголовка окна"],
                           "processes": ["процессы приложения"]}}},
    {"kind": "press_key",
     "when": "нажать клавишу или сочетание (в браузере работать только "
             "в своей вкладке: сначала ctrl+t, в конце закрыть её)",
     "params": {"key": "enter | esc | win | ctrl+a | ctrl+l | ctrl+t "
                       "| ctrl+w | delete",
                "verify": "false для идемпотентной подготовки фокуса (ctrl+l)",
                "only_if_text": "с verify=false: нажать, только если эта фраза "
                                "видна в окне (ctrl+w — закрыть свою вкладку, "
                                "когда виден её результат)"}},
    {"kind": "wait",
     "when": "подождать загрузки страницы или приложения",
     "params": {"seconds": "длительность паузы в секундах (например 3.0)"}},
    {"kind": "focus_window",
     "when": "поднять окно приложения по заголовку и процессу (после потери фокуса)",
     "params": {"window": {"title_words": ["слова заголовка окна"],
                           "processes": ["процессы приложения"]}}},
    {"kind": "click_text",
     "when": "найти текст в окне приложения (OCR) и кликнуть по нему — для окон без UIA",
     "params": {"text": "видимая надпись цели",
                "anchor": "фраза-ориентир в том же блоке, что и цель (карточка, строка таблицы), если одинаковых надписей несколько (например «Item 3»)",
                "window": {"title_words": ["слова заголовка окна"],
                           "processes": ["процессы приложения"]},
                "upscale": "увеличение перед OCR (по умолчанию 2)"}},
    {"kind": "press_target",
     "when": "найти элемент по automation_id и кликнуть (только для известных целей)",
     "params": {"target_aid": "aid элемента", "names": ["варианты имён"]}},
    {"kind": "open_trig_and_cos",
     "when": "Калькулятор: открыть меню «Тригонометрия» и нажать cos",
     "params": {}},
    {"kind": "read_display",
     "when": "Калькулятор: прочитать число с дисплея — результат задачи",
     "params": {}},
    {"kind": "verify_text_visible",
     "when": "проверить, что текст виден в окне приложения (OCR)",
     "params": {
         "text": "ожидаемый текст целиком",
         "expect_words": ["ключевые слова по отдельности"],
         "window": {"title_words": ["слова заголовка окна"],
                    "processes": ["процессы"]}}},
    {"kind": "scroll_to_text",
     "when": "листать страницу вниз (PageDown), пока фраза не появится на "
             "экране — нужное место ниже первого экрана, а где именно, "
             "неизвестно",
     "params": {
         "text": "фраза, которую нужно найти",
         "expect_words": ["ключевые слова по отдельности"],
         "window": {"title_words": ["слова заголовка окна"],
                    "processes": ["процессы"]},
         "max_pages": "сколько раз листать, прежде чем признать, что фразы "
                      "нет (по умолчанию 12)"}},
)

SYSTEM_PROMPT = f"""Ты — планировщик задач компьютерного агента Neuro.
По цели человека ты составляешь план в формате JSON. Правила:
1. Используй ТОЛЬКО шаги из каталога (значения kind), не выдумывай новые.
2. id шагов уникальны (латиница, без пробелов).
3. recovery — список id СУЩЕСТВУЮЩИХ шагов (запасной план при неудаче);
   циклы recovery запрещены.
4. safe_interrupt=true там, где прерывание безопасно (границы приложений
   и разделов); false внутри неразрывных действий (набор слова).
5. confidence — твоя уверенность в шаге от 0 до 1.
6. В плане не больше {MAX_PLAN_STEPS} шагов, max_retries не больше
   {MAX_STEP_RETRIES}.
7. Верни ТОЛЬКО JSON объекта плана, без markdown и пояснений.
Формат плана:
{{"name": "короткое-имя-латиницей", "goal": "цель", "steps": [
  {{"id": "step1", "kind": "...", "params": {{}},
    "safe_interrupt": true, "max_retries": 2,
    "recovery": ["id1"], "confidence": 0.9}}]}}
Каталог шагов:
{_catalog_text()}"""

# Факты о компьютере и границы — из llm_policy: те же константы, что
# проверяет policy_violations, модель видит ДО генерации.
SYSTEM_PROMPT = SYSTEM_PROMPT + "\n" + rules_text()


class UnsupportedGoal(ScenarioError):
    """Модель честно отказалась составлять план: цель за границами
    каталога шагов и правил «умных рук». why — её причина (по-русски)."""

    def __init__(self, why: str) -> None:
        super().__init__(f"llm_planner: unsupported goal: {why}")
        self.why = why


def _user_prompt(goal: str, errors: str | None = None) -> str:
    message = f"Цель: {goal}\n\nВерни JSON плана."
    if errors:
        message += f"\n\nПредыдущий план не прошёл валидацию:\n{errors}\nИсправь план и верни JSON заново."
    return message


def extract_json(text: str) -> dict[str, Any]:
    """Вынуть JSON-объект из ответа модели: без обёрток, из ```json
    fences или из фигурных скобок."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced:
        try:
            return json.loads(fenced.group(1))
        except json.JSONDecodeError:
            pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            pass
    raise ScenarioError(
        "llm_planner: model response contains no JSON object")


def _plan_slug(goal: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", goal.casefold()).strip("-")
    slug = re.sub(r"[^a-z0-9-]", "", slug)[:40].strip("-")
    return f"llm-{slug or 'task'}"


def _raw_recovery_edges(
    data: Mapping[str, Any],
) -> dict[str, tuple[str, ...]] | None:
    """recovery-граф из сырого JSON до build_plan (для reason-кода).

    None — структура не наша забота: пусть build_plan скажет точнее.
    """
    steps = data.get("steps")
    if not isinstance(steps, list):
        return None
    edges: dict[str, tuple[str, ...]] = {}
    for step in steps:
        if not isinstance(step, dict):
            return None
        step_id = step.get("id")
        recovery = step.get("recovery", ())
        if not isinstance(step_id, str):
            return None
        if not isinstance(recovery, (list, tuple)):
            return None
        if not all(isinstance(ref, str) for ref in recovery):
            return None
        edges[step_id] = tuple(recovery)
    return edges


def _validate_params(plan: Plan) -> None:
    """params каждого шага против его схемы: лишнее и чужой тип — отказ."""
    for step in plan.steps:
        schema = STEP_PARAM_SCHEMAS.get(step.kind)
        if schema is None:
            raise _Rejection(
                "unknown_kind",
                f"step {step.id!r}: no parameter schema for kind "
                f"{step.kind!r}")
        try:
            schema.model_validate(step.params)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(part) for part in error['loc']) or 'params'}"
                f": {error['msg']}"
                for error in exc.errors()
            )
            raise _Rejection(
                "bad_params",
                f"step {step.id!r} ({step.kind}): invalid params: "
                f"{problems}") from exc


def _validate_llm_plan(
    data: Mapping[str, Any], known_kinds: set[str],
) -> Plan:
    """Проверки границ композиции LLM.

    Порядок важен: длина и recovery-цикл проверяются по сырому JSON,
    чтобы отказ назвал причину до pydantic-ошибок; unknown kind — до
    params, чтобы ошибка называла именно kind; «умные руки» (llm_policy)
    — последними, по собранному плану: они смотрят на последовательность
    шагов, а не на один параметр.
    """
    steps = data.get("steps")
    if isinstance(steps, list) and len(steps) > MAX_PLAN_STEPS:
        raise _Rejection(
            "plan_too_long",
            f"plan has {len(steps)} steps; limit is {MAX_PLAN_STEPS}")

    edges = _raw_recovery_edges(data)
    if edges is not None:
        loop = find_recovery_loop(edges)
        if loop is not None:
            raise _Rejection(
                "recovery_loop",
                f"recovery reference loop: {' -> '.join(loop)}")

    plan = build_plan(**data)

    try:
        validate_plan_kinds(plan, known_kinds)
    except PlanValidationError as exc:
        raise _Rejection("unknown_kind", str(exc)) from exc

    _validate_params(plan)

    violations = policy_violations(plan)
    if violations:
        raise _Rejection("policy", "; ".join(violations))

    over_retries = [
        (step.id, step.max_retries) for step in plan.steps
        if step.max_retries > MAX_STEP_RETRIES
    ]
    if over_retries:
        raise _Rejection(
            "retry_limit",
            f"max_retries above {MAX_STEP_RETRIES}: {over_retries}")

    return plan


def _record_rejection(
    emit: EventSink | None,
    *,
    goal: str,
    attempt: int,
    reason: str,
    detail: str,
) -> None:
    if emit is None:
        return
    emit(new_event(
        "LLMPlanRejected",
        payload={
            "goal": goal[:200],
            "attempt": attempt,
            "reason": reason,
            "detail": detail[:500],
        },
        priority=Priority.P2_TASK,
    ))


def make_plan(goal: str, chat: Callable[[list[dict]], str],
              *, known_kinds: set[str],
              emit: EventSink | None = None) -> Plan:
    """Составить план через LLM: до MAX_PLAN_ATTEMPTS попыток (вторая —
    с текстом ошибок валидации). Вторая невалидная попытка окончательна:
    третьего вызова chat не будет. Не валидировалось — не исполняется.

    emit — синхронный приёмник Event (например EventLog.append): каждый
    отказ пишется в Event Log как LLMPlanRejected.
    """
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": _user_prompt(goal)},
    ]
    errors = ""
    for attempt in range(1, MAX_PLAN_ATTEMPTS + 1):
        prompt = messages if attempt == 1 else messages + [
            {"role": "user",
             "content": _user_prompt(goal, errors=errors)}]
        response = chat(prompt)
        try:
            data = extract_json(response)
        except ScenarioError as exc:
            errors = str(exc)[:500]
            _record_rejection(
                emit, goal=goal, attempt=attempt,
                reason="invalid_json", detail=errors)
            continue
        if not isinstance(data, dict):
            errors = "response is not a JSON object"
            _record_rejection(
                emit, goal=goal, attempt=attempt,
                reason="not_object", detail=errors)
            continue
        if "steps" not in data and "error" in data:
            # Честный отказ модели — окончательный и в один вызов:
            # второй попытке нечего исправлять.
            why = str(data.get("why") or data.get("error"))[:300]
            _record_rejection(
                emit, goal=goal, attempt=attempt,
                reason="unsupported_goal", detail=why)
            raise UnsupportedGoal(why)
        try:
            plan = _validate_llm_plan(data, known_kinds)
        except _Rejection as exc:
            errors = exc.detail[:500]
            _record_rejection(
                emit, goal=goal, attempt=attempt,
                reason=exc.reason, detail=exc.detail)
            continue
        except PlanValidationError as exc:
            errors = str(exc)[:500]
            _record_rejection(
                emit, goal=goal, attempt=attempt,
                reason="invalid_plan", detail=errors)
            continue
        missing = missing_verification(plan)
        if missing and attempt < MAX_PLAN_ATTEMPTS:
            # Границы пройдены — план безопасен, но без проверки результата.
            # Один переспрос; с последней попытки план принимается как есть.
            _record_rejection(
                emit, goal=goal, attempt=attempt,
                reason="no_verification", detail=missing)
            errors = missing
            continue
        return plan.model_copy(update={
            "name": _plan_slug(goal), "created_by": "llm"})
    raise ScenarioError(
        f"llm_planner: model could not produce a valid plan "
        f"after {MAX_PLAN_ATTEMPTS} attempts: {errors}")
