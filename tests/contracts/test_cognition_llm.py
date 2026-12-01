"""Contract tests: LLM как второй движок планирования (§37.2).

Никаких реальных вызовов API — chat и transport подменяются.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from neuro.cognition import executor as executor_module
from neuro.cognition import llm_planner
from neuro.cognition.executor import PlanExecutor
from neuro.cognition.handlers import HANDLERS, notepad_plan
from neuro.cognition.llm import GLMClient, LLMAPIError
from neuro.cognition.llm_planner import (
    MAX_PLAN_ATTEMPTS,
    MAX_PLAN_SECONDS,
    MAX_PLAN_STEPS,
    MAX_STEP_RETRIES,
    MAX_TOTAL_RECOVERY_REPEATS,
    STEP_PARAM_SCHEMAS,
    SYSTEM_PROMPT,
    UnsupportedGoal,
    extract_json,
    make_plan,
)
from neuro.cognition.llm_policy import (
    ALLOWED_URL_HOSTS,
    BROWSER_WINDOW,
    NOTEPAD_WINDOW,
    is_allowed_url,
    missing_verification,
    policy_violations,
)
from neuro.cognition.plan import Plan, Step, build_plan
from neuro.cognition.runner import run_plan
from neuro.core.events import EVENT_CRITICALITY, Criticality
from neuro.scenarios.base import ScenarioContext, ScenarioError
from tests.contracts.test_cognition_notepad import POLICY, _ctx
from tests.contracts.test_cognition_plan import _Recorder
from tests.contracts.test_scenario_calculator import (
    FakeLocator,
    FakeTyper,
)

VALID_PLAN_JSON = {
    "name": "greeting",
    "goal": "написать привет",
    "steps": [
        {"id": "launch", "kind": "launch_or_focus", "params": {
            "window": {"title_words": ["блокнот", "notepad"],
                       "processes": ["notepad.exe"]},
            "search_query": "блокнот"}},
        {"id": "note", "kind": "type_text",
         "params": {"text": "Привет!"}},
        {"id": "check", "kind": "verify_text_visible",
         "params": {"text": "Привет!"}},
    ],
}


class FakeChat:
    """Офлайн-клиент: очередь готовых ответов, без сети и API."""

    def __init__(self, *responses: str | dict) -> None:
        self.responses = [
            response if isinstance(response, str)
            else json.dumps(response, ensure_ascii=False)
            for response in responses
        ]
        self.calls: list[list[dict]] = []

    def __call__(self, messages: list[dict]) -> str:
        self.calls.append(messages)
        assert self.responses, "unexpected extra LLM call"
        return self.responses.pop(0)


class EventSink:
    """Синхронный приёмник Event — стенд Event Log без файла."""

    def __init__(self) -> None:
        self.events: list = []

    def __call__(self, event) -> None:
        self.events.append(event)

    @property
    def reasons(self) -> list[str]:
        return [event.payload["reason"] for event in self.events]


def _plan_json(steps: list[dict], *, name: str = "plan",
               goal: str = "цель") -> dict:
    return {"name": name, "goal": goal, "steps": steps}


def test_catalog_covers_every_handler_kind():
    kinds = [entry["kind"] for entry in llm_planner.STEP_CATALOG]
    assert set(kinds) == set(HANDLERS)


def test_param_schemas_cover_every_catalog_kind():
    assert set(STEP_PARAM_SCHEMAS) == {
        entry["kind"] for entry in llm_planner.STEP_CATALOG}


def test_planner_event_types_are_registered_diagnostics():
    assert EVENT_CRITICALITY["LLMPlanRejected"] is Criticality.OPTIONAL
    assert EVENT_CRITICALITY["LLMPlanLimitViolation"] is Criticality.OPTIONAL


def test_system_prompt_contains_catalog_and_rules():
    assert "launch_or_focus" in SYSTEM_PROMPT
    assert "recovery" in SYSTEM_PROMPT
    assert "ТОЛЬКО шаги из каталога" in SYSTEM_PROMPT
    # лимиты видны модели до генерации, а не только после отказа
    assert str(MAX_PLAN_STEPS) in SYSTEM_PROMPT
    assert str(MAX_STEP_RETRIES) in SYSTEM_PROMPT


def test_extract_json_handles_fences_and_prose():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('Вот план:\n```json\n{"a": 2}\n```\nГотово.') == {"a": 2}
    assert extract_json('Ответ: {"a": 3}. Конец') == {"a": 3}


def test_extract_json_fails_cleanly_without_json():
    with pytest.raises(ScenarioError, match="no JSON object"):
        extract_json("мне жаль, я не могу составить план")


def test_make_plan_builds_valid_plan_with_fake_chat():
    chat = FakeChat(VALID_PLAN_JSON)
    sink = EventSink()

    plan = make_plan("написать привет", chat, known_kinds=set(HANDLERS),
                     emit=sink)

    assert plan.created_by == "llm"
    assert plan.steps[0].kind == "launch_or_focus"
    # имя детерминировано целью (для навыков/эпизодов)
    assert plan.name.startswith("llm-")
    assert len(chat.calls) == 1
    assert sink.events == []


def test_make_plan_accepts_plan_at_length_limit():
    steps = [
        {"id": f"step{i}", "kind": "read_display"}
        for i in range(MAX_PLAN_STEPS)
    ]
    plan = make_plan("цель", FakeChat(_plan_json(steps)),
                     known_kinds=set(HANDLERS))

    assert len(plan.steps) == MAX_PLAN_STEPS


def test_make_plan_rejects_over_long_plan():
    steps = [
        {"id": f"step{i}", "kind": "read_display"}
        for i in range(MAX_PLAN_STEPS + 1)
    ]
    bad = _plan_json(steps)
    chat = FakeChat(bad, bad)
    sink = EventSink()

    with pytest.raises(ScenarioError,
                       match=f"limit is {MAX_PLAN_STEPS}"):
        make_plan("цель", chat, known_kinds=set(HANDLERS), emit=sink)

    assert len(chat.calls) == MAX_PLAN_ATTEMPTS
    assert sink.reasons == ["plan_too_long"] * MAX_PLAN_ATTEMPTS
    assert sink.events[0].criticality is Criticality.OPTIONAL


def test_make_plan_unknown_kind_names_the_kind():
    bad = _plan_json([{"id": "x", "kind": "teleport"}])
    sink = EventSink()

    with pytest.raises(ScenarioError, match="teleport"):
        make_plan("цель", FakeChat(bad, bad),
                  known_kinds=set(HANDLERS), emit=sink)

    assert sink.reasons == ["unknown_kind"] * MAX_PLAN_ATTEMPTS


@pytest.mark.parametrize("params", [
    {"text": "привет", "bogus": 1},   # лишнее поле
    {"text": 42},                     # чужой тип
    {},                               # обязательное поле отсутствует
    {"text": "привет", "window": {"title_words": "notepad"}},
    {"text": "привет", "pace": 99},  # темп за границами 1..8
])
def test_make_plan_rejects_bad_params(params):
    bad = _plan_json([
        {"id": "note", "kind": "type_text", "params": params},
    ])
    sink = EventSink()

    with pytest.raises(ScenarioError, match="invalid params"):
        make_plan("цель", FakeChat(bad, bad),
                  known_kinds=set(HANDLERS), emit=sink)

    assert sink.reasons == ["bad_params"] * MAX_PLAN_ATTEMPTS


def test_make_plan_accepts_fast_pace():
    """Быстрый темп ссылки (params.pace внутри границ) проходит проверку
    параметров — план от модели может пользоваться тем же, что и
    готовые браузерные планы."""
    chat = FakeChat(_plan_json([
        {"id": "launch", "kind": "launch_or_focus",
         "params": {"window": BROWSER_WINDOW, "search_query": "edge"}},
        {"id": "address", "kind": "press_key", "params": {"key": "ctrl+l"}},
        {"id": "url", "kind": "type_text",
         "params": {"text": "file:///x.html", "pace": 6.0}},
        {"id": "check", "kind": "verify_text_visible",
         "params": {"text": "Ready"}},
    ]))
    sink = EventSink()

    plan = make_plan("цель", chat, known_kinds=set(HANDLERS), emit=sink)

    url = next(step for step in plan.steps if step.id == "url")
    assert url.params["pace"] == 6.0
    assert sink.events == []


def test_make_plan_accepts_a_courtesy_key_press():
    """Вежливое закрытие своей вкладки (verify=false + only_if_text +
    window) — те же параметры, что у close_tab готовых браузерных планов:
    план от модели проходит проверку без единого отказа."""
    chat = FakeChat(_plan_json([
        {"id": "launch", "kind": "launch_or_focus",
         "params": {"window": BROWSER_WINDOW, "search_query": "edge"}},
        {"id": "close_tab", "kind": "press_key",
         "params": {"key": "ctrl+w", "verify": False,
                    "only_if_text": "Result 90210",
                    "window": {"title_words": ["edge"],
                               "processes": ["msedge.exe"]}}},
    ]))
    sink = EventSink()

    plan = make_plan("цель", chat, known_kinds=set(HANDLERS), emit=sink)

    assert plan.steps[-1].params["only_if_text"] == "Result 90210"
    assert sink.events == []


def test_make_plan_rejects_a_non_text_courtesy_guard():
    """Условие «нажать, только если виден этот текст» — обязано быть
    текстом: число вместо фразы — отказ, а не нажатие вслепую."""
    bad = _plan_json([
        {"id": "close_tab", "kind": "press_key",
         "params": {"key": "ctrl+w", "verify": False, "only_if_text": 42}},
    ])
    sink = EventSink()

    with pytest.raises(ScenarioError, match="invalid params"):
        make_plan("цель", FakeChat(bad, bad),
                  known_kinds=set(HANDLERS), emit=sink)

    assert sink.reasons == ["bad_params"] * MAX_PLAN_ATTEMPTS


def test_make_plan_rejects_recovery_loop():
    bad = _plan_json([
        {"id": "a", "kind": "press_key",
         "params": {"key": "esc"}, "recovery": ["b"]},
        {"id": "b", "kind": "press_key",
         "params": {"key": "esc"}, "recovery": ["a"]},
    ])
    sink = EventSink()

    with pytest.raises(ScenarioError, match="recovery reference loop"):
        make_plan("цель", FakeChat(bad, bad),
                  known_kinds=set(HANDLERS), emit=sink)

    assert sink.reasons == ["recovery_loop"] * MAX_PLAN_ATTEMPTS
    assert "a -> b -> a" in sink.events[0].payload["detail"]


def test_make_plan_rejects_retry_limit():
    bad = _plan_json([
        {"id": "wait", "kind": "wait", "params": {"seconds": 0},
         "max_retries": MAX_STEP_RETRIES + 1},
    ])
    sink = EventSink()

    with pytest.raises(ScenarioError, match="max_retries above"):
        make_plan("цель", FakeChat(bad, bad),
                  known_kinds=set(HANDLERS), emit=sink)

    assert sink.reasons == ["retry_limit"] * MAX_PLAN_ATTEMPTS


def test_make_plan_feeds_validation_errors_back_on_retry():
    bad = _plan_json([
        {"id": "ghost", "kind": "no_such_kind"},
        {"id": "ghost2", "kind": "also_wrong"},
    ])
    chat = FakeChat(bad, VALID_PLAN_JSON)

    plan = make_plan("цель", chat, known_kinds=set(HANDLERS))

    assert [s.id for s in plan.steps] == ["launch", "note", "check"]
    # текст ошибки валидации вернулся модели на второй попытке
    assert "no_such_kind" in chat.calls[-1][-1]["content"]


def test_second_invalid_plan_is_final():
    bad = _plan_json([{"id": "ghost", "kind": "no_such_kind"}])
    chat = FakeChat(bad, bad, VALID_PLAN_JSON)

    with pytest.raises(ScenarioError, match="could not produce a valid plan"):
        make_plan("цель", chat, known_kinds=set(HANDLERS))

    assert len(chat.calls) == MAX_PLAN_ATTEMPTS


def test_llm_plan_time_limit_stops_between_steps(monkeypatch):
    recorder = _Recorder()
    now = [0.0]
    monkeypatch.setattr(executor_module.time, "monotonic", lambda: now[0])
    step_cost = MAX_PLAN_SECONDS * 0.6

    async def slow(hc, step):
        recorder.calls.append(step.id)
        now[0] += step_cost
        return step.id

    plan = build_plan(
        name="llm-time", goal="цель", created_by="llm",
        steps=[Step(id=f"s{i}", kind="slow", safe_interrupt=True)
               for i in range(3)],
    )

    with pytest.raises(ScenarioError, match="time budget exceeded"):
        asyncio.run(
            PlanExecutor(recorder, plan, {"slow": slow}).run())

    # третий шаг не начат: лимит проверен между атомарными шагами
    assert recorder.calls == ["s0", "s1"]
    violations = [
        event for event in recorder.events
        if event.type == "LLMPlanLimitViolation"
    ]
    assert violations[0].payload["reason"] == "time_budget"
    assert violations[0].payload["step"] == "s2"
    assert violations[0].payload["limit"] == MAX_PLAN_SECONDS


def test_llm_plan_recovery_budget_stops_runaway_retries():
    recorder = _Recorder()
    refs = tuple(f"r{i}" for i in range(4))

    async def always_fails(hc, step):
        recorder.calls.append(step.id)
        raise ScenarioError("boom")

    async def recover(hc, step):
        recorder.calls.append(step.id)

    plan = build_plan(
        name="llm-recovery", goal="цель", created_by="llm",
        steps=[
            Step(id="main", kind="always_fails", max_retries=2,
                 recovery=refs),
            *[Step(id=ref, kind="recover") for ref in refs],
        ],
    )

    with pytest.raises(ScenarioError, match="recovery repeats above"):
        asyncio.run(PlanExecutor(
            recorder, plan,
            {"always_fails": always_fails, "recover": recover}).run())

    assert recorder.calls.count("main") == 2
    assert sum(call.startswith("r") for call in recorder.calls) == (
        MAX_TOTAL_RECOVERY_REPEATS)
    violations = [
        event for event in recorder.events
        if event.type == "LLMPlanLimitViolation"
    ]
    assert violations[0].payload["reason"] == "recovery_budget"
    assert violations[0].payload["limit"] == MAX_TOTAL_RECOVERY_REPEATS


def test_llm_plan_retry_budget_is_enforced_at_execution():
    recorder = _Recorder()

    async def noop(hc, step):
        recorder.calls.append(step.id)

    plan = build_plan(
        name="llm-retries", goal="цель", created_by="llm",
        steps=[Step(id="a", kind="noop",
                    max_retries=MAX_STEP_RETRIES + 1)],
    )

    with pytest.raises(ScenarioError, match="max_retries above"):
        asyncio.run(
            PlanExecutor(recorder, plan, {"noop": noop}).run())

    assert recorder.calls == []
    violations = [
        event for event in recorder.events
        if event.type == "LLMPlanLimitViolation"
    ]
    assert violations[0].payload["reason"] == "retry_budget"
    assert "PlanStarted" not in [event.type for event in recorder.events]


def test_llm_plan_length_is_enforced_at_execution():
    recorder = _Recorder()

    async def noop(hc, step):
        recorder.calls.append(step.id)

    plan = build_plan(
        name="llm-long", goal="цель", created_by="llm",
        steps=[Step(id=f"s{i}", kind="noop")
               for i in range(MAX_PLAN_STEPS + 1)],
    )

    with pytest.raises(ScenarioError,
                       match=f"limit is {MAX_PLAN_STEPS}"):
        asyncio.run(
            PlanExecutor(recorder, plan, {"noop": noop}).run())

    assert recorder.calls == []
    violations = [
        event for event in recorder.events
        if event.type == "LLMPlanLimitViolation"
    ]
    assert violations[0].payload["reason"] == "plan_too_long"


def test_make_plan_gives_up_after_retry():
    chat = FakeChat(
        '{"steps": [{"id": "a", "kind": "wrong"}]}',
        '{"steps": [{"id": "a", "kind": "wrong"}]}',
    )

    with pytest.raises(ScenarioError, match="could not produce a valid plan"):
        make_plan("цель", chat, known_kinds=set(HANDLERS))

    assert len(chat.calls) == MAX_PLAN_ATTEMPTS


def test_glm_client_uses_bearer_and_parses_choice():
    captured: dict = {}

    def transport(url, headers, payload, timeout):
        captured["url"] = url
        captured["auth"] = headers["Authorization"]
        captured["model"] = payload["model"]
        return 200, '{"choices": [{"message": {"content": "plan"}}]}'

    client = GLMClient(key="sekret-key", transport=transport,
                       base_url="https://api.example/v4", model="glm-4.6")
    text = client.chat([{"role": "user", "content": "цель"}])

    assert text == "plan"
    assert captured["auth"] == "Bearer sekret-key"
    assert captured["url"].endswith("/chat/completions")
    assert captured["model"] == "glm-4.6"


def test_glm_client_sends_a_length_limit_only_when_asked():
    """max_tokens — предел размышлений: без него круг <think> идёт до
    таймаута (живой прогон 2026-12-01). Планировщик работает как раньше —
    без поля."""
    payloads: list[dict] = []

    def transport(url, headers, payload, timeout):
        payloads.append(payload)
        return 200, '{"choices": [{"message": {"content": "ок"}}]}'

    client = GLMClient(key="k", transport=transport,
                       base_url="https://api.example/v4", model="m")
    client.chat([{"role": "user", "content": "цель"}])
    client.chat([{"role": "user", "content": "цель"}], max_tokens=1000)

    assert "max_tokens" not in payloads[0]
    assert payloads[1]["max_tokens"] == 1000


def test_glm_client_error_never_leaks_the_key():
    def transport(url, headers, payload, timeout):
        assert "sekret-key" not in url  # ключ в заголовке, не в URL
        return 401, "unauthorized"

    client = GLMClient(key="sekret-key", transport=transport)
    with pytest.raises(LLMAPIError, match="401") as exc:
        client.chat([{"role": "user", "content": "цель"}])
    assert "sekret-key" not in str(exc.value)


def test_glm_client_requires_key(monkeypatch):
    monkeypatch.delenv("ZAI_API_KEY", raising=False)
    empty_dir = Path(__file__).parent
    with pytest.raises(LLMAPIError, match="key not found"):
        GLMClient(key_file=empty_dir / "нет-такого-файла.key")


def test_run_plan_executes_llm_created_plan():
    """Интеграция: план с created_by=llm исполняется тем же runner'ом."""
    recorder = _ctx(FakeTyper(), events := [])

    plan = notepad_plan().model_copy(update={"created_by": "llm"})
    result = asyncio.run(
        run_plan(recorder, plan, HANDLERS, eyes="uia"))

    assert events[-1].type == "ScenarioCompleted"


def _ctx(typer, events):
    async def emit(event):
        events.append(event)

    from neuro.body.body import Body
    from neuro.body.keyboard import Keyboard
    from neuro.body.mouse import Mouse
    from neuro.body.sandbox import Sandbox
    from tests.contracts.fakes import FakeMouseController, FakeScreen
    from tests.contracts.test_scenario_calculator import FakePresser

    return ScenarioContext(
        body=Body(
            screen=FakeScreen(),
            mouse=Mouse(FakeMouseController(start=(0, 0)), seed=1,
                        button_mapper=lambda name: f"B.{name}"),
            keyboard=Keyboard(typer, FakePresser(), seed=1),
            sandbox=Sandbox(POLICY, resolver=lambda a: "notepad.exe"),
            emit=emit,
        ),
        find=FakeLocator({}, ""),
        emit=emit,
        name="llm_task_test",
    )


def test_key_file_carries_base_url_and_model(tmp_path: Path):
    """Coding Plan ключ живёт на другом адресе: файл ключа несёт
    ключ + base_url + model (по строке на значение)."""
    key_file = tmp_path / "llm_key.txt"
    key_file.write_text(
        "9e4d...sZGp\nhttps://api.z.ai/api/coding/paas/v4\nglm-4.6\n",
        encoding="utf-8")

    client = GLMClient(key_file=key_file, transport=lambda *a: (200, "x"))

    assert client.key == "9e4d...sZGp"
    assert client.base_url == "https://api.z.ai/api/coding/paas/v4"
    assert client.model == "glm-4.6"


def test_explicit_args_override_key_file(tmp_path: Path):
    key_file = tmp_path / "llm_key.txt"
    key_file.write_text("file-key\nhttps://from-file\nfrom-file-model\n",
                        encoding="utf-8")

    client = GLMClient(key="explicit-key", base_url="https://explicit",
                       model="explicit-model", key_file=key_file,
                       transport=lambda *a: (200, "x"))

    assert client.key == "explicit-key"
    assert client.base_url == "https://explicit"
    assert client.model == "explicit-model"


# ─── Локальный ИИ: подсказка о компьютере, честный отказ, «умные руки» ───

CALC_LAUNCH = {"id": "launch", "kind": "launch_or_focus"}
NOTEPAD_LAUNCH = {
    "id": "launch", "kind": "launch_or_focus",
    "params": {"window": NOTEPAD_WINDOW, "search_query": "блокнот"}}
BROWSER_LAUNCH = {
    "id": "launch", "kind": "launch_or_focus",
    "params": {"window": BROWSER_WINDOW, "search_query": "edge"}}
ADDRESS_BAR = {"id": "bar", "kind": "press_key", "params": {"key": "ctrl+l"}}

GOOD_BROWSER_PLAN = [
    BROWSER_LAUNCH,
    {"id": "tab", "kind": "press_key",
     "params": {"key": "ctrl+t", "window": BROWSER_WINDOW}},
    {"id": "url", "kind": "type_text",
     "params": {"text": "https://example.com", "pace": 6.0}},
    {"id": "go", "kind": "press_key", "params": {"key": "enter"}},
    {"id": "load", "kind": "wait", "params": {"seconds": 3.0}},
    {"id": "check", "kind": "verify_text_visible",
     "params": {"text": "Example Domain"}},
    {"id": "close", "kind": "press_key",
     "params": {"key": "ctrl+w", "verify": False,
                "only_if_text": "Example Domain",
                "window": BROWSER_WINDOW}},
]


def _plan(*steps: dict) -> Plan:
    return build_plan(
        name="p", goal="цель", created_by="llm",
        steps=[Step(**step) for step in steps])


def _policy(*steps: dict) -> list[str]:
    return policy_violations(_plan(*steps))


def test_system_prompt_tells_the_model_about_this_computer():
    """Модель получает точные окна готовых сценариев — слово в слово: без
    этого она выдумывает свои (Chrome вместо Edge) и промахивается."""
    assert '"search_query": "блокнот"' in SYSTEM_PROMPT
    assert "notepad.exe" in SYSTEM_PROMPT
    assert '"search_query": "edge"' in SYSTEM_PROMPT
    assert "msedge.exe" in SYSTEM_PROMPT
    for host in ALLOWED_URL_HOSTS:
        assert host in SYSTEM_PROMPT
    assert "unsupported_goal" in SYSTEM_PROMPT
    assert "Кликать нельзя" in SYSTEM_PROMPT
    assert "click_text" in SYSTEM_PROMPT and "press_target" in SYSTEM_PROMPT
    # опасных клавиш в подсказке нет — модели нечего копировать
    assert "alt+f4" not in SYSTEM_PROMPT
    assert "win+l" not in SYSTEM_PROMPT


def test_make_plan_refuses_unsupported_goal_in_one_call():
    """Честный отказ модели окончателен: одно обращение, её причина — в
    ошибке и в журнале; второй попытки нет, исправлять нечего."""
    why = "лайк — действие от имени человека в интернете"
    chat = FakeChat({"error": "unsupported_goal", "why": why})
    sink = EventSink()

    with pytest.raises(UnsupportedGoal, match="от имени человека") as exc:
        make_plan("Поставь лайк", chat, known_kinds=set(HANDLERS), emit=sink)

    assert isinstance(exc.value, ScenarioError)
    assert exc.value.why == why
    assert len(chat.calls) == 1
    assert sink.reasons == ["unsupported_goal"]
    assert sink.events[0].payload["detail"] == why


@pytest.mark.parametrize("steps, forbidden", [
    # клики — под любым соусом
    ([BROWSER_LAUNCH, {"id": "like", "kind": "click_text",
                       "params": {"text": "Нравится",
                                  "window": BROWSER_WINDOW}}],
     "may not click"),
    ([CALC_LAUNCH, {"id": "eq", "kind": "press_target",
                    "params": {"target_aid": "equalButton"}}],
     "may not click"),
    # печать вслепую, пока никакое приложение не открыто
    ([{"id": "note", "kind": "type_text", "params": {"text": "привет"}}],
     "before any application"),
    ([{"id": "esc", "kind": "press_key", "params": {"key": "esc"}}],
     "before any application"),
    # чужое приложение
    ([{"id": "cmd", "kind": "launch_or_focus",
       "params": {"search_query": "cmd"}}], "not allowed"),
    ([{"id": "discord", "kind": "launch_or_focus",
       "params": {"window": {"title_words": ["discord"],
                             "processes": ["discord.exe"]},
                  "search_query": "discord"}}], "unknown application"),
    ([NOTEPAD_LAUNCH, {"id": "t", "kind": "type_text",
                       "params": {"text": "hi",
                                  "window": {"title_words": ["terminal"],
                                             "processes": ["WindowsTerminal.exe"]}}}],
     "unknown application"),
    ([{"id": "chrome", "kind": "launch_or_focus",
      "params": {"window": BROWSER_WINDOW, "search_query": "chrome"}}],
     "not allowed"),
    # сайт не из списка — и текст, который не адрес
    ([BROWSER_LAUNCH, ADDRESS_BAR, {"id": "url", "kind": "type_text",
                                    "params": {"text": "https://youtube.com",
                                               "pace": 6.0}}],
     "not an allowed address"),
    ([BROWSER_LAUNCH, ADDRESS_BAR, {"id": "q", "kind": "type_text",
                                    "params": {"text": "купить билеты",
                                               "pace": 6.0}}],
     "not an allowed address"),
    # в браузере печать — только в адресную строку
    ([BROWSER_LAUNCH, {"id": "url", "kind": "type_text",
                       "params": {"text": "https://example.com"}}],
     "address bar"),
    # enter уже «нажал» адрес: следующая печать уйдёт в поле страницы
    ([BROWSER_LAUNCH, ADDRESS_BAR, {"id": "go", "kind": "press_key",
                                    "params": {"key": "enter"}},
      {"id": "url", "kind": "type_text",
       "params": {"text": "https://example.com"}}], "address bar"),
    ([BROWSER_LAUNCH, ADDRESS_BAR, {"id": "u", "kind": "type_char",
                                    "params": {"char": "h"}}],
     "type_char is not allowed"),
    # невежливое закрытие вкладки может закрыть чужую
    ([BROWSER_LAUNCH, {"id": "close", "kind": "press_key",
                       "params": {"key": "ctrl+w"}}], "only_if_text"),
    ([BROWSER_LAUNCH, {"id": "close", "kind": "press_key",
                       "params": {"key": "ctrl+w", "verify": False}}],
     "only_if_text"),
    # опасные клавиши: блокировка ПК, закрытие чужого окна, чужая вкладка
    ([NOTEPAD_LAUNCH, {"id": "lock", "kind": "press_key",
                       "params": {"key": "win+l"}}], "'win+l' is not allowed"),
    ([CALC_LAUNCH, {"id": "quit", "kind": "press_key",
                    "params": {"key": "alt+f4"}}], "'alt+f4' is not allowed"),
    ([BROWSER_LAUNCH, {"id": "prev", "kind": "press_key",
                       "params": {"key": "ctrl+shift+tab"}}], "not allowed"),
])
def test_policy_rejects_dangerous_plans(steps, forbidden):
    """План нарушает границы — код его отбрасывает ДО исполнения, и в
    отказе названо, что именно нарушено (модель получит это на вторую
    попытку)."""
    assert any(forbidden in problem for problem in _policy(*steps))


@pytest.mark.parametrize("steps", [
    [CALC_LAUNCH, {"id": "expr", "kind": "type_text",
                   "params": {"text": "25*4="}},
     {"id": "result", "kind": "read_display"}],
    [CALC_LAUNCH, {"id": "cos", "kind": "open_trig_and_cos"},
     {"id": "d1", "kind": "type_char", "params": {"char": "6"}},
     {"id": "d2", "kind": "type_char", "params": {"char": "0"}},
     {"id": "result", "kind": "read_display"}],
    [NOTEPAD_LAUNCH,
     {"id": "all", "kind": "press_key", "params": {"key": "ctrl+a"}},
     {"id": "del", "kind": "press_key", "params": {"key": "delete"}},
     {"id": "note", "kind": "type_text", "params": {"text": "Задача выполнена!"}},
     {"id": "check", "kind": "verify_text_visible",
      "params": {"text": "Задача выполнена!"}}],
    GOOD_BROWSER_PLAN,
])
def test_policy_passes_sensible_plans(steps):
    """Разумные планы для трёх приложений проходят без единого замечания:
    границы режут опасное, а не всё подряд."""
    assert _policy(*steps) == []


@pytest.mark.parametrize("text, allowed", [
    ("https://example.com", True),
    ("example.com", True),
    ("https://www.7-zip.org/", True),
    ("7-zip.org", True),
    ("http://en.wikipedia.org/wiki/Kizuna_AI", True),
    ("file:///D:/pages/find.html", True),
    ("https://youtube.com", False),
    ("https://example.com.evil.io", False),
    ("https://example.com@evil.io/", False),
    ("example.com и ещё текст", False),
    ("file://server/share", False),
    ("", False),
])
def test_only_listed_sites_are_allowed_addresses(text, allowed):
    assert is_allowed_url(text) is allowed


def test_policy_violation_is_fed_back_for_a_second_attempt():
    """Нарушение границ — та же вторая попытка, что и ошибка валидации:
    модель получает текст нарушения и может исправить план."""
    blind_typing = _plan_json([
        {"id": "note", "kind": "type_text", "params": {"text": "Привет!"}}])
    chat = FakeChat(blind_typing, VALID_PLAN_JSON)
    sink = EventSink()

    plan = make_plan("написать привет", chat, known_kinds=set(HANDLERS),
                     emit=sink)

    assert plan.created_by == "llm"
    assert sink.reasons == ["policy"]
    assert "launch_or_focus or focus_window first" in chat.calls[-1][-1][
        "content"]


def test_second_policy_violation_is_final():
    blind_typing = _plan_json([
        {"id": "note", "kind": "type_text", "params": {"text": "Привет!"}}])
    chat = FakeChat(blind_typing, blind_typing)

    with pytest.raises(ScenarioError, match="before any application"):
        make_plan("написать привет", chat, known_kinds=set(HANDLERS))

    assert len(chat.calls) == MAX_PLAN_ATTEMPTS


UNVERIFIED_NOTE_PLAN = _plan_json(VALID_PLAN_JSON["steps"][:2])


@pytest.mark.parametrize("steps, missing", [
    ([NOTEPAD_LAUNCH, {"id": "note", "kind": "type_text",
                       "params": {"text": "Привет!"}}], True),
    ([NOTEPAD_LAUNCH, {"id": "note", "kind": "type_text",
                       "params": {"text": "Привет!"}},
      {"id": "check", "kind": "verify_text_visible",
       "params": {"text": "Привет!"}}], False),
    ([CALC_LAUNCH, {"id": "expr", "kind": "type_text",
                    "params": {"text": "25*4="}}], True),
    ([CALC_LAUNCH, {"id": "expr", "kind": "type_text",
                    "params": {"text": "25*4="}},
      {"id": "result", "kind": "read_display"}], False),
    (GOOD_BROWSER_PLAN[:5], True),
    (GOOD_BROWSER_PLAN, False),
    # печатать нечего — проверять нечего
    ([CALC_LAUNCH], False),
    ([NOTEPAD_LAUNCH, {"id": "esc", "kind": "press_key",
                       "params": {"key": "esc"}}], False),
])
def test_plan_that_types_must_verify_the_result(steps, missing):
    """Напечатала — проверь по экрану: иначе Нейро не узнает, что текст
    действительно появился."""
    plan = _plan(*steps)
    assert (missing_verification(plan) is not None) is missing


def test_plan_without_verification_is_asked_about_once():
    """Модель забыла проверку: Нейро переспрашивает её один раз с точной
    причиной и берёт исправленный план."""
    chat = FakeChat(UNVERIFIED_NOTE_PLAN, VALID_PLAN_JSON)
    sink = EventSink()

    plan = make_plan("написать привет", chat, known_kinds=set(HANDLERS),
                     emit=sink)

    assert [step.id for step in plan.steps] == ["launch", "note", "check"]
    assert sink.reasons == ["no_verification"]
    assert "nothing verifies the result" in chat.calls[-1][-1]["content"]


def test_plan_without_verification_is_taken_on_the_last_attempt():
    """Переспрос не помог — безопасный план всё равно исполняется: без
    проверки, зато задача не провалена из-за украшения."""
    chat = FakeChat(UNVERIFIED_NOTE_PLAN, UNVERIFIED_NOTE_PLAN)
    sink = EventSink()

    plan = make_plan("написать привет", chat, known_kinds=set(HANDLERS),
                     emit=sink)

    assert [step.id for step in plan.steps] == ["launch", "note"]
    assert sink.reasons == ["no_verification"]
