"""Contract tests: браузерная задача планера (Phase 3).

Калькулятор больше не в центре: тот же executor и те же виды шагов
(launch_or_focus + press_key + type_text + wait + verify_text_visible)
ведут браузер. Live-прогон требует разрешённого браузера в
config/sandbox_policy.yaml — это решение создателя, не плана.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from neuro.body.body import Body
from neuro.body.keyboard import Keyboard
from neuro.body.mouse import Mouse
from neuro.body.sandbox import Sandbox, SandboxPolicy
from neuro.cognition.handlers import (
    HANDLERS,
    URL_TYPE_PACE,
    browser_404_plan,
    browser_action_plan,
    browser_find_plan,
    browser_form_error_plan,
    browser_form_plan,
    browser_many_similar_plan,
    browser_moving_plan,
    browser_plan,
    browser_popup_plan,
    browser_scroll_plan,
    browser_slow_plan,
    browser_tabs_plan,
)
from neuro.cognition.runner import run_plan
from neuro.scenarios.base import ScenarioContext
from neuro.scenarios.browser_probe import (
    ACTION_BUTTON,
    ACTION_RESULT,
    FORM_BUTTON,
    FORM_ERROR_BUTTON,
    FORM_ERROR_FIELD,
    FORM_ERROR_MESSAGE,
    FORM_ERROR_RESULT,
    FORM_ERROR_VALUE,
    FORM_ERROR_WRONG,
    FORM_FIELD,
    FORM_RESULT,
    FORM_VALUE,
    FIND_NOTES,
    FIND_TARGET,
    FIND_TARGET_CHAPTER,
    FIND_TITLE,
    MISSING_EXPECTED,
    MISSING_SUB,
    MISSING_TEXT,
    MOVING_BUTTON,
    MOVING_RESULT,
    MOVING_START,
    POPUP_BANNER,
    POPUP_DISMISS,
    POPUP_RESULT,
    POPUP_TARGET,
    POPUP_TEXT,
    PROBE_TEXT,
    SCROLL_RESULT,
    SCROLL_SPACER_PX,
    SCROLL_TARGET,
    SCROLL_TEXT,
    SIMILAR_ITEMS,
    SIMILAR_RESULT,
    SIMILAR_TARGET,
    SIMILAR_TARGET_ITEM,
    SIMILAR_TEXT,
    SIMILAR_WRONG_PREFIX,
    SLOW_DELAY_S,
    SLOW_LOADING,
    SLOW_RESULT,
    SLOW_TARGET,
    SLOW_TEXT,
    TABS_OTHER_TEXT,
    TABS_WORK_TEXT,
    probe_url,
    similar_title,
    write_form_error_page,
    write_form_page,
    write_missing_page,
    write_popup_page,
    write_probe_page,
    write_find_page,
    write_scroll_page,
    write_similar_page,
    write_slow_page,
    write_tabs_pages,
)
from tests.contracts.fakes import FakeMouseController, FakeScreen
from tests.contracts.test_scenario_calculator import (
    FakeLocator,
    FakePresser,
    FakeTyper,
    _mapper,
)

BROWSER_POLICY = SandboxPolicy(
    apps=frozenset({"msedge.exe", "searchhost.exe"}),
    mouse=frozenset({"move", "click"}),
    keyboard=frozenset({"type", "press"}),
    screen=frozenset({"capture"}),
    system_keys=frozenset({"win", "cmd"}),
)


def _ctx(typer: FakeTyper, pressed: FakePresser, events: list,
         resolver_exe: str = "msedge.exe",
         policy: SandboxPolicy = BROWSER_POLICY,
         screen: FakeScreen | None = None) -> ScenarioContext:
    async def emit(event):
        events.append(event)

    return ScenarioContext(
        body=Body(
            screen=screen or FakeScreen(),
            mouse=Mouse(FakeMouseController(start=(0, 0)), seed=1,
                        button_mapper=_mapper),
            keyboard=Keyboard(typer, pressed, seed=1),
            sandbox=Sandbox(policy, resolver=lambda a: resolver_exe),
            emit=emit,
        ),
        find=FakeLocator({}, ""),
        emit=emit,
        name="browser_test",
    )


def test_browser_plan_structure_uses_existing_step_kinds():
    plan = browser_plan("file:///tmp/probe.html", PROBE_TEXT)
    assert [step.id for step in plan.steps] == [
        "launch", "new_tab", "focus_address_bar", "type_url", "press_enter",
        "wait_render", "verify_text", "show_result", "close_tab",
        "refocus", "clear_bar",
    ]
    assert {step.kind for step in plan.steps} <= set(HANDLERS)
    by_id = {step.id: step for step in plan.steps}
    assert by_id["focus_address_bar"].params["key"] == "ctrl+l"
    assert by_id["press_enter"].params["key"] == "enter"
    assert by_id["wait_render"].params["seconds"] > 0
    # фокус-гвардия и очистка адресной строки — только в recovery
    recovery_only = {s.id for s in plan.steps if s.recovery_only}
    assert recovery_only == {"refocus", "clear_bar"}
    # type_url refocuses first
    assert "window" in by_id["type_url"].params


def test_browser_plan_headless_navigates_and_completes():
    """Headless: клавиатура записала и «edge» в поиске, и весь URL;
    verify_text молчит (гвардия), план доходит до ScenarioCompleted."""
    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    url = "file:///D:/tmp/neuro%20probe.html"

    asyncio.run(run_plan(
        _ctx(typer, pressed, events),
        browser_plan(url, PROBE_TEXT), HANDLERS, eyes="uia"))

    typed = "".join(typer.chars)
    assert typed == "edge" + url
    assert "ctrl+l" in pressed.keys
    assert "enter" in pressed.keys
    # своя вкладка — до адресной строки; в headless её никто не закрывает
    assert pressed.keys.index("ctrl+t") < pressed.keys.index("ctrl+l")
    assert "ctrl+w" not in pressed.keys
    assert events[-1].type == "ScenarioCompleted"
    steps = [e.payload.get("step") for e in events
             if e.type == "PlanStepStarted"]
    assert steps == ["launch", "new_tab", "focus_address_bar", "type_url",
                    "press_enter", "wait_render", "verify_text", "show_result",
                    "close_tab"]
    # headless-гвардия: OCR-проверка не выполнялась
    assert "TextVerified" not in [e.type for e in events]


def test_browser_plan_records_url_with_special_characters():
    """URL-спецсимволы (':', '/', '_', '%') доходят до клавиатуры
    символ-в-символ — именно это ломается при наивном вводе."""
    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    url = "file:///D:/KawaiiProjects/neuro/data/browser_probe/index.html"

    asyncio.run(run_plan(
        _ctx(typer, pressed, events),
        browser_plan(url, PROBE_TEXT), HANDLERS, eyes="uia"))

    typed = "".join(typer.chars)
    assert url in typed
    for char in (":", "/", ".", "_"):
        assert char in typed


def test_browser_blocked_when_policy_does_not_allow_browser():
    """Fail-closed: политика без браузера отбивает ввод, план падает
    событием ScenarioFailed, а не тихо печатает в чужое окно."""
    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    notepad_only = SandboxPolicy(
        apps=frozenset({"notepad.exe"}),
        mouse=frozenset({"move", "click"}),
        keyboard=frozenset({"type", "press"}),
        screen=frozenset({"capture"}),
        system_keys=frozenset({"win", "cmd"}),
    )

    try:
        asyncio.run(run_plan(
            _ctx(typer, pressed, events, resolver_exe="msedge.exe",
                 policy=notepad_only),
            browser_plan("file:///tmp/probe.html", PROBE_TEXT),
            HANDLERS, eyes="uia"))
    except Exception:
        pass
    else:
        raise AssertionError("browser must be blocked by policy")

    assert "app not allowed: msedge.exe" in " ".join(
        str(e.payload.get("error") or "") for e in events
        if e.type == "PlanStepFailed")
    assert typer.chars == []  # ни один символ не ушёл в окно


def test_browser_text_guard_runs_only_live():
    """Гвардия фокуса не должна дёргать окна в headless-прогоне и не
    должна падать, когда window не задан (notepad-планы)."""
    from neuro.cognition.handlers import HandlerContext, h_type_text
    from neuro.cognition.plan import Step

    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    ctx = _ctx(typer, pressed, events)
    hc = HandlerContext(ctx=ctx, eyes="uia", live=False)
    step = Step(id="t", kind="type_text", params={"text": "ab"})

    asyncio.run(h_type_text(hc, step))
    assert "".join(typer.chars) == "ab"


def _typing_ctx(monkeypatch):
    """Контекст, чей наборатор записывает темп каждого символа, и список
    длительностей всех asyncio.sleep вместо настоящих ожиданий."""
    typer = FakeTyper()
    ctx = _ctx(typer, FakePresser(), [])
    tempos: list = []
    type_char = typer.__call__

    def spy(char: str) -> None:
        tempos.append(ctx.body.keyboard.pace_override)
        type_char(char)

    ctx.body.keyboard._char_typer = spy

    delays: list[float] = []

    async def fake_sleep(seconds, *args, **kwargs):
        delays.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    return ctx, typer, tempos, delays


def test_type_text_pace_holds_for_the_step_and_is_released(monkeypatch):
    """params.pace: обе паузы (до символа и после) делятся на темп, темп
    держится весь шаг, не трогает pace_scale хука и снят после шага.
    Живой замер 2026-11-23: 81 символ ссылки печатались 17.3 с."""
    from neuro.cognition.handlers import HandlerContext, h_type_text
    from neuro.cognition.plan import Step

    ctx, typer, tempos, delays = _typing_ctx(monkeypatch)
    ctx.body.keyboard.pace_scale = 1.25
    hc = HandlerContext(ctx=ctx, eyes="uia", live=False)

    asyncio.run(h_type_text(hc, Step(
        id="fast", kind="type_text", params={"text": "abcd", "pace": 4.0})))

    assert "".join(typer.chars) == "abcd"
    assert tempos == [4.0, 4.0, 4.0, 4.0]
    assert ctx.body.keyboard.pace_override is None
    assert ctx.body.keyboard.pace_scale == 1.25
    assert delays[1::2] == [0.08 / 4] * 4  # пауза обработчика
    # пауза до символа: профиль 0.04–0.14 с, поделённые на темп
    assert all(0.04 / 4 <= pause <= 0.14 / 4 for pause in delays[0::2])


def test_type_text_keeps_human_pace_unless_asked(monkeypatch):
    """Без pace — как человек; темп вне границ 1..8 обрезается, чтобы
    опечатка в плане не сделала набор мгновенным или вечным."""
    from neuro.cognition.handlers import HandlerContext, h_type_text
    from neuro.cognition.plan import Step

    ctx, typer, tempos, delays = _typing_ctx(monkeypatch)
    hc = HandlerContext(ctx=ctx, eyes="uia", live=False)

    asyncio.run(h_type_text(hc, Step(
        id="human", kind="type_text", params={"text": "ab"})))
    assert "".join(typer.chars) == "ab"
    assert tempos == [1.0, 1.0]
    assert delays[1::2] == [0.08, 0.08]
    assert all(0.04 <= pause <= 0.14 for pause in delays[0::2])

    delays.clear()
    asyncio.run(h_type_text(hc, Step(
        id="typo", kind="type_text", params={"text": "ab", "pace": 99})))
    assert tempos[2:] == [8.0, 8.0]
    assert delays[1::2] == [0.08 / 8] * 2


def test_type_text_releases_pace_when_the_input_is_blocked(monkeypatch):
    """Шаг упал посреди набора (песочница отбила ввод) — темп всё равно
    снят: иначе следующий шаг с обычным темпом печатал бы быстро."""
    from neuro.cognition.handlers import HandlerContext, h_type_text
    from neuro.cognition.plan import Step
    from neuro.scenarios.base import ScenarioError

    notepad_only = SandboxPolicy(
        apps=frozenset({"notepad.exe"}),
        mouse=frozenset({"move", "click"}),
        keyboard=frozenset({"type", "press"}),
        screen=frozenset({"capture"}),
        system_keys=frozenset({"win", "cmd"}),
    )
    typer = FakeTyper()
    ctx = _ctx(typer, FakePresser(), [], resolver_exe="msedge.exe",
               policy=notepad_only)
    hc = HandlerContext(ctx=ctx, eyes="uia", live=False)

    with pytest.raises(ScenarioError, match="blocked"):
        asyncio.run(h_type_text(hc, Step(
            id="t", kind="type_text",
            params={"text": "ab", "pace": 6.0})))

    assert typer.chars == []
    assert ctx.body.keyboard.pace_override is None


BROWSER_PLAN_BUILDERS = [
    pytest.param(lambda u: browser_plan(u, PROBE_TEXT), id="browser"),
    pytest.param(lambda u: browser_action_plan(
        u, ACTION_RESULT, ACTION_BUTTON), id="browser_action"),
    pytest.param(lambda u: browser_moving_plan(
        u, MOVING_RESULT, MOVING_BUTTON), id="browser_moving"),
    pytest.param(lambda u: browser_form_plan(
        u, FORM_RESULT, FORM_FIELD, FORM_VALUE, FORM_BUTTON),
        id="browser_form"),
    pytest.param(lambda u: browser_form_error_plan(
        u, FORM_ERROR_RESULT, FORM_ERROR_MESSAGE, FORM_ERROR_FIELD,
        FORM_ERROR_WRONG, FORM_ERROR_VALUE, FORM_ERROR_BUTTON),
        id="browser_form_error"),
    pytest.param(lambda u: browser_popup_plan(
        u, POPUP_RESULT, POPUP_BANNER, POPUP_DISMISS, POPUP_TARGET),
        id="browser_popup"),
    pytest.param(lambda u: browser_404_plan(u, MISSING_EXPECTED),
                 id="browser_404"),
    pytest.param(lambda u: browser_scroll_plan(
        u, SCROLL_RESULT, SCROLL_TARGET), id="browser_scroll"),
    pytest.param(lambda u: browser_slow_plan(
        u, SLOW_RESULT, SLOW_TARGET), id="browser_slow"),
    pytest.param(lambda u: browser_many_similar_plan(
        u, SIMILAR_RESULT, SIMILAR_TARGET, SIMILAR_TARGET),
        id="browser_many_similar"),
    pytest.param(lambda u: browser_find_plan(u, FIND_TARGET),
                 id="browser_find"),
]


@pytest.mark.parametrize("build", BROWSER_PLAN_BUILDERS)
def test_browser_plans_type_the_url_fast_and_nothing_else(build):
    """Ссылка в адресную строку — быстрым темпом (URL_TYPE_PACE); всё,
    что она печатает как текст (значение поля формы), — человеческим."""
    plan = build("file:///tmp/probe.html")
    paced = {step.id: step.params.get("pace")
             for step in plan.steps if step.kind == "type_text"}
    assert paced["type_url"] == URL_TYPE_PACE
    assert all(pace is None for step_id, pace in paced.items()
               if step_id != "type_url")


def test_browser_action_plan_structure():
    """Действие внутри страницы: навигация + поиск кнопки глазами +
    проверка результата. Новый вид шага — только click_text."""
    from neuro.cognition.handlers import browser_action_plan

    plan = browser_action_plan(
        "file:///tmp/action.html", ACTION_RESULT, ACTION_BUTTON)
    ids = [step.id for step in plan.steps]
    assert ids == [
        "launch", "new_tab", "focus_address_bar", "type_url", "press_enter",
        "wait_render", "click_button", "wait_result", "verify_result",
        "show_result", "close_tab",
        "refocus", "clear_bar",
    ]
    assert {step.kind for step in plan.steps} <= set(HANDLERS)
    click = next(s for s in plan.steps if s.id == "click_button")
    assert click.kind == "click_text"
    assert click.params["text"] == ACTION_BUTTON
    verify = next(s for s in plan.steps if s.id == "verify_result")
    assert verify.params["expect_words"] == ACTION_RESULT.split()


def test_browser_action_headless_completes_without_click():
    """Headless: click_text — live-only гвардия, план всё равно доходит
    до ScenarioCompleted (как verify_text_visible)."""
    from neuro.cognition.handlers import browser_action_plan

    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    url = "file:///D:/tmp/action.html"

    asyncio.run(run_plan(
        _ctx(typer, pressed, events),
        browser_action_plan(url, ACTION_RESULT, ACTION_BUTTON),
        HANDLERS, eyes="uia"))

    assert events[-1].type == "ScenarioCompleted"
    assert "".join(typer.chars) == "edge" + url
    assert "TextClicked" not in [e.type for e in events]


def test_word_click_point_scales_and_offsets():
    """Координаты клика: bbox в увеличенном кадре -> экранные пиксели
    (делим на upscale и прибавляем левый/верхний край окна)."""
    from neuro.body.locator import Rect
    from neuro.cognition.handlers import _word_click_point

    rect = Rect(100, 50, 900, 650)
    words = [
        {"text": "Заголовок", "bbox": [20, 20, 220, 120]},
        {"text": "Click", "bbox": [200, 400, 400, 500]},
    ]
    point = _word_click_point(words, "Click", rect, scale=2.0)
    assert point == (250, 275)  # 100+150, 50+225


def test_word_click_point_accepts_rect_bbox():
    """_read_words отдаёт bbox как Rect, а не список — оба вида
    поддерживаются (живой кейс 2026-11-21)."""
    from neuro.body.locator import Rect
    from neuro.cognition.handlers import _word_click_point

    rect = Rect(100, 50, 900, 650)
    words = [{"text": "Click", "bbox": Rect(200, 400, 400, 500)}]
    assert _word_click_point(words, "Click", rect, scale=2.0) == (250, 275)


def test_word_click_point_returns_none_when_absent():
    from neuro.body.locator import Rect
    from neuro.cognition.handlers import _word_click_point

    rect = Rect(0, 0, 800, 600)
    words = [{"text": "СовсемДругое", "bbox": [10, 10, 90, 50]}]
    assert _word_click_point(words, "Click", rect, scale=2.0) is None


def test_word_click_point_tolerates_ocr_slips():
    """Живой стиль OCR: «C1ick»/«Click» — то же слово при пороге 0.72."""
    from neuro.body.locator import Rect
    from neuro.cognition.handlers import _word_click_point

    rect = Rect(0, 0, 800, 600)
    words = [{"text": "C1ick", "bbox": [100, 100, 300, 160]}]
    assert _word_click_point(words, "Click", rect, scale=2.0) == (100, 65)


def _card_grid_words() -> list[dict]:
    """OCR-картина страницы browser_many_similar: восемь карточек «Item N»
    с одинаковыми кнопками «Open», по четыре в ряд."""
    words = []
    for n in range(1, 9):
        column, row = (n - 1) % 4, (n - 1) // 4
        x, y = 60 + column * 440, 300 + row * 300
        words.append({"text": "Item", "bbox": [x, y, x + 90, y + 44]})
        words.append({"text": str(n), "bbox": [x + 100, y, x + 126, y + 44]})
        words.append({"text": "Open",
                      "bbox": [x, y + 110, x + 130, y + 180]})
    return words


def test_word_click_point_without_anchor_takes_first_identical_label():
    """Без якоря из восьми одинаковых «Open» берётся первая в кадре —
    кнопка карточки Item 1. Так кликал бы план, не знающий про якорь."""
    from neuro.body.locator import Rect
    from neuro.cognition.handlers import _word_click_point

    point = _word_click_point(_card_grid_words(), "Open", Rect(0, 0, 1800, 900), 1.0)
    assert point == (125, 445)


def test_word_click_point_anchor_picks_label_nearest_to_phrase():
    """С якорем «Item 3» клик уходит в кнопку третьей карточки, хотя
    надписи всех восьми одинаковы."""
    from neuro.body.locator import Rect
    from neuro.cognition.handlers import _word_click_point

    point = _word_click_point(
        _card_grid_words(), "Open", Rect(0, 0, 1800, 900), 1.0,
        anchor="Item 3")
    assert point == (125 + 2 * 440, 445)


def test_word_click_point_anchor_must_match_every_word():
    """Совпавшего первого слова мало: «Item» есть в каждой карточке, но
    якоря «Item 9» в кадре нет — клика нет, а не клик по чужой кнопке."""
    from neuro.body.locator import Rect
    from neuro.cognition.handlers import _word_click_point

    rect = Rect(0, 0, 1800, 900)
    words = _card_grid_words()
    assert _word_click_point(words, "Open", rect, 1.0, anchor="Item 9") is None
    assert _word_click_point(words, "Open", rect, 1.0, anchor="Box 3") is None


def test_word_click_point_anchor_tolerates_ocr_gluing_the_phrase():
    """OCR не увидел пробел и прочитал «Item3» одним словом — якорь всё
    равно найден."""
    from neuro.body.locator import Rect
    from neuro.cognition.handlers import _word_click_point

    words = _card_grid_words()
    del words[6:8]  # «Item» и «3» третьей карточки
    words.append({"text": "Item3", "bbox": [940, 300, 1066, 344]})
    point = _word_click_point(
        words, "Open", Rect(0, 0, 1800, 900), 1.0, anchor="Item 3")
    assert point == (1005, 445)


def test_word_click_point_anchor_prefers_the_same_line():
    """Широкая строка таблицы: своя кнопка далеко справа, кнопки соседних
    строк — почти под якорем. Ближайшая — своя, потому что якорь и кнопка
    в одной строке; одно только расстояние увело бы клик на строку ниже."""
    from neuro.body.locator import Rect
    from neuro.cognition.handlers import _word_click_point

    words = [
        {"text": "Order", "bbox": [10, 10, 90, 40]},
        {"text": "42", "bbox": [100, 10, 126, 40]},
        {"text": "Pay", "bbox": [900, 12, 960, 40]},
        {"text": "Pay", "bbox": [10, 60, 70, 90]},
        {"text": "Pay", "bbox": [10, 110, 160, 140]},
    ]
    point = _word_click_point(
        words, "Pay", Rect(0, 0, 1000, 200), 1.0, anchor="Order 42")
    assert point == (930, 26)


def test_locate_label_honours_anchor_on_full_frame():
    """Якорь доходит до поиска: на полном кадре из одинаковых надписей
    берётся ближайшая к якорю; без якоря — первая (прежнее поведение)."""
    from PIL import Image

    from neuro.cognition.handlers import _locate_label

    def fake_read(executable, image):
        return _card_grid_words()

    image = Image.new("RGB", (1800, 900), "white")
    rect = type("R", (), {"x0": 0, "y0": 0, "x1": 1800, "y1": 900})()
    point, pass_name, _ = _locate_label(
        fake_read, "unused", image, rect, "Open", scales=(1.0,),
        anchor="Item 3")
    assert pass_name == "inkotsu@1.0"
    assert point == (1005, 445)
    point, _, _ = _locate_label(
        fake_read, "unused", image, rect, "Open", scales=(1.0,))
    assert point == (125, 445)


def test_locate_label_honours_anchor_in_dense_crops(monkeypatch):
    """Плотные кропы и тайлы возвращают слова со сдвигом кропа — якорь и
    кнопка должны сравниться в одних координатах: клик снова в Item 3."""
    from PIL import Image, ImageDraw

    from neuro.cognition.handlers import _locate_label

    def fake_read(executable, image):
        if image.width * image.height > 200_000:
            return []
        return _card_grid_words()

    image = Image.new("RGB", (1200, 900), "white")
    ImageDraw.Draw(image).rectangle((60, 500, 260, 560), fill="black")
    rect = type("R", (), {"x0": 0, "y0": 0, "x1": 1200, "y1": 900})()

    def locate(**extra):
        point, pass_name, _ = _locate_label(
            fake_read, "unused", image, rect, "Open", scales=(1.0,),
            budget_ms=30_000, **extra)
        assert point is not None, pass_name
        return point, pass_name

    plain, pass_name = locate()
    assert pass_name.startswith(("regions", "tiles"))
    anchored, _ = locate(anchor="Item 3")
    assert anchored[1] == plain[1]
    assert anchored[0] - plain[0] == 2 * 440


def test_click_text_reports_anchor_in_event_and_miss(monkeypatch):
    """Живой обработчик: якорь из params доходит до поиска (клик в Item 3)
    и до события TextClicked; если якоря в кадре нет — клика нет, и промах
    называет якорь, а не «кнопку не нашла»."""
    import win32gui
    from PIL import Image

    import neuro.body.visual_locator as vl
    from neuro.cognition.handlers import HandlerContext, h_click_text
    from neuro.cognition.plan import Step
    from neuro.scenarios.base import ScenarioError

    async def fake_focus(ctx, title_words, processes):
        return True

    monkeypatch.setattr(
        vl, "_read_words", lambda executable, image: _card_grid_words())
    monkeypatch.setattr(
        vl, "_capture_window",
        lambda rect: Image.new("RGB", (400, 200), "white"))
    monkeypatch.setattr(vl, "_find_tesseract", lambda: "unused")
    monkeypatch.setattr(win32gui, "GetWindowRect",
                        lambda hwnd: (0, 0, 400, 200))
    monkeypatch.setattr(
        "neuro.scenarios.calculator._find_existing_window", lambda *a: 42)
    monkeypatch.setattr(
        "neuro.scenarios.calculator._ensure_app_focus", fake_focus)

    def run(anchor):
        events: list = []
        hc = HandlerContext(ctx=_ctx(FakeTyper(), FakePresser(), events),
                            eyes="uia", live=True)
        params = {"text": "Open",
                  "window": {"title_words": ["edge"],
                             "processes": ["msedge.exe"]}}
        if anchor:
            params["anchor"] = anchor
        step = Step(id="click", kind="click_text", params=params,
                    expectation={"min_changed": 0.0001, "timeout_s": 0.2})
        asyncio.run(h_click_text(hc, step))
        return events

    anchored = next(e for e in run("Item 3")
                    if e.type == "TextClicked").payload
    plain = next(e for e in run(None) if e.type == "TextClicked").payload

    with pytest.raises(ScenarioError, match="near anchor 'Item 9'"):
        run("Item 9")

    assert anchored["anchor"] == "Item 3" and plain["anchor"] is None
    assert anchored["text"] == plain["text"] == "Open"
    # первый проход идёт на масштабе 0.35: разница кликов — два шага сетки
    assert abs((anchored["x"] - plain["x"]) * 0.35 - 880) < 2
    assert anchored["y"] == plain["y"]


def _cheap_pass_words(scale: float, *, buttons: bool = True) -> list[dict]:
    """Страница browser_many_similar так, как её читает первый, дешёвый
    проход (inkotsu@0.35) — замер по живому кадру 2026-11-23: заголовки
    всех восьми карточек верно, кнопки нижнего ряда — «[ Open ]» со
    скобками рамки, кнопки верхнего ряда — мусор. scale — масштаб
    прохода: слова возвращаются в его координатах."""
    def word(text, box):
        return {"text": text,
                "bbox": [round(value * scale) for value in box]}

    words = []
    for n in range(1, 9):
        column, row = (n - 1) % 4, (n - 1) // 4
        x, y = 60 + column * 440, 300 + row * 300
        words += [word("Item", (x, y, x + 90, y + 44)),
                  word(str(n), (x + 100, y, x + 126, y + 44))]
        if not buttons:
            continue
        if row == 1:
            words += [word("[", (x - 2, y + 110, x, y + 180)),
                      word("Open", (x + 18, y + 134, x + 98, y + 163)),
                      word("]", (x + 118, y + 110, x + 120, y + 180))]
        else:
            words += [word("]", (x - 2, y + 115, x, y + 142)),
                      word("[mn", (x + 18, y + 115, x + 70, y + 142))]
    return words


ITEM3_BOX = (940, 410, 1070, 480)  # кнопка «Open» карточки Item 3


def _inside(point, box) -> bool:
    return box[0] <= point[0] <= box[2] and box[1] <= point[1] <= box[3]


def test_border_brackets_do_not_hide_the_label():
    """Рамка кнопки на дешёвом проходе читается двумя «скобками»: «[ Open
    ]». Скобка без буквы — не слово справа, надпись не считается началом
    длинной «Open ]», и кнопка находится уже на первом проходе (живой
    кадр 2026-11-23: из-за скобок поиск шёл 34 прохода / 6 с). Настоящее
    слово справа по-прежнему прячет надпись: «Activate later» — не
    «Activate»."""
    from neuro.body.locator import Rect
    from neuro.cognition.handlers import _word_click_point

    rect = Rect(0, 0, 1800, 900)
    # первая прочитанная «Open» — нижний ряд, карточка Item 5
    assert _inside(_word_click_point(_cheap_pass_words(0.35), "Open", rect, 0.35),
                   (60, 710, 190, 780))
    longer = [
        {"text": "Activate", "bbox": [100, 100, 300, 140]},
        {"text": "later", "bbox": [320, 100, 460, 140]},
    ]
    assert _word_click_point(longer, "Activate", rect, 1.0) is None


def test_word_click_point_anchor_stays_in_its_block():
    """Своя кнопка не прочиталась, а кнопка карточки рядом ниже —
    прочиталась. Одна близость выбирала чужую (живой кадр 2026-11-23:
    под «Item 3» клик уходил в «Open» карточки Item 7). Надпись вне
    блока якоря не кликается: честный промах лучше чужой кнопки."""
    from neuro.body.locator import Rect
    from neuro.cognition.handlers import _word_click_point

    rect = Rect(0, 0, 1800, 900)
    words = _card_grid_words()
    del words[8]  # «Open» карточки Item 3
    assert _word_click_point(words, "Open", rect, 1.0, anchor="Item 3") is None
    # своя, в полтора роста текста под заголовком, — на месте
    assert _word_click_point(_card_grid_words(), "Open", rect, 1.0,
                             anchor="Item 3") == (1005, 445)


def test_label_match_folds_cyrillic_lookalikes():
    """Модель rus+eng на коротком кропе читает «Open» русскими
    двойниками — «Ореп» (замер 2026-11-23). Для сравнения это то же
    слово; русская надпись по-прежнему равна себе и не равна другой."""
    from neuro.body.locator import Rect
    from neuro.cognition.handlers import _norm_word, _word_click_point

    assert _norm_word("Ореп") == _norm_word("open") == "open"
    assert _norm_word("Открыть") == _norm_word("открыть")
    assert _norm_word("Открыть") != _norm_word("Закрыть")
    point = _word_click_point(
        [{"text": "Ореп", "bbox": [100, 100, 200, 130]}], "Open",
        Rect(0, 0, 800, 600), 1.0)
    assert point == (150, 115)


def test_locate_label_zooms_into_the_anchor_block():
    """Живой случай 2026-11-23: первый проход видит якорь «Item 3», но не
    её кнопку (крупный текст рамке кнопки мешает). Вместо 34 проходов по
    всем масштабам блок якоря приближается и перечитывается: два прохода,
    клик — в кнопку Item 3. Наблюдатель получает приближение с его
    сдвигом внутри кадра, как и кропы."""
    from PIL import Image

    from neuro.cognition.handlers import _locate_label

    def fake_read(executable, image):
        if image.width >= 600:  # полный кадр любого масштаба
            return _cheap_pass_words(image.width / 1800)
        # приближение: кнопка прочиталась (в координатах кропа)
        return [{"text": "Open",
                 "bbox": (int(image.width * 0.45), int(image.height * 0.62),
                          int(image.width * 0.57), int(image.height * 0.68))}]

    image = Image.new("RGB", (1800, 900), "white")
    rect = type("R", (), {"x0": 0, "y0": 0, "x1": 1800, "y1": 900})()
    passes: list[tuple] = []
    stats: dict = {}
    point, pass_name, _ = _locate_label(
        fake_read, "unused", image, rect, "Open", stats=stats,
        anchor="Item 3", on_pass=lambda img, words, scale, name, offset:
        passes.append((name, words, scale, offset)))

    assert _inside(point, ITEM3_BOX), (point, pass_name)
    assert [name for name, *_ in passes] == ["inkotsu@0.35", pass_name]
    assert pass_name.startswith("anchor-zoom-lines@")
    assert stats["passes"] == 2 and stats["budget_hit"] is False
    zoom_name, zoom_words, zoom_scale, offset = passes[1]
    # слова приближения — в координатах кропа, кроп — на своём месте кадра
    assert offset != (0, 0) and zoom_scale < 1
    box = zoom_words[0]["bbox"]
    frame_x = (offset[0] + (box[0] + box[2]) / 2) / zoom_scale
    frame_y = (offset[1] + (box[1] + box[3]) / 2) / zoom_scale
    assert _inside((frame_x, frame_y), ITEM3_BOX)


def test_locate_label_falls_back_to_the_ladder_when_zoom_is_silent():
    """Приближение ничего не прочитало — поиск идёт дальше по прежней
    лестнице масштабов и на нормальном кадре находит кнопку, как до
    появления приближения (якорь по-прежнему выбирает Item 3)."""
    from PIL import Image

    from neuro.cognition.handlers import _locate_label

    def fake_read(executable, image):
        if image.width == 900:  # normal@0.5 читает всю страницу
            words = _card_grid_words()
            for word in words:
                word["bbox"] = [round(value * 0.5) for value in word["bbox"]]
            return words
        if image.width >= 600:  # остальные полные кадры — только заголовки
            return _cheap_pass_words(image.width / 1800, buttons=False)
        return []  # приближение молчит

    image = Image.new("RGB", (1800, 900), "white")
    rect = type("R", (), {"x0": 0, "y0": 0, "x1": 1800, "y1": 900})()
    names: list[str] = []
    point, pass_name, _ = _locate_label(
        fake_read, "unused", image, rect, "Open", anchor="Item 3",
        budget_ms=30_000, on_pass=lambda img, words, scale, name, offset:
        names.append(name))
    assert names[1].startswith("anchor-zoom") and len(names) == names.index(
        "normal@0.5") + 1
    assert pass_name == "normal@0.5"
    assert point == (1005, 445)


def test_locate_label_zooms_once_per_search():
    """Приближение — не на каждый проход: якорь найден, а надпись так и не
    читается — блок перечитывается один раз каждым своим вариантом,
    дальше только лестница. Промах остаётся честным: чужая кнопка не
    берётся."""
    from PIL import Image

    from neuro.cognition import handlers
    from neuro.cognition.handlers import _locate_label

    zooms = 0

    def fake_read(executable, image):
        nonlocal zooms
        if image.width < 600:
            zooms += 1
        return _cheap_pass_words(image.width / 1800) if image.width >= 600 \
            else []

    image = Image.new("RGB", (1800, 900), "white")
    rect = type("R", (), {"x0": 0, "y0": 0, "x1": 1800, "y1": 900})()
    stats: dict = {}
    point, pass_name, _ = _locate_label(
        fake_read, "unused", image, rect, "Open", stats=stats,
        scales=(2.0, 1.0, 0.35), anchor="Item 3", budget_ms=30_000)
    assert point is None and pass_name == "none"
    assert zooms == len(handlers.ANCHOR_ZOOM_PASSES)
    assert stats["budget_hit"] is False


def test_strip_lines_removes_frames_and_spares_blocks():
    """Прямые линии (рамки, линии таблиц) стираются, сплошная заливка и
    буквы остаются: на маленьком кропе рамки сшиваются с текстом в один
    «символ», и Tesseract молчит (замер 2026-11-23)."""
    from PIL import Image, ImageDraw

    from neuro.cognition.handlers import _strip_lines

    image = Image.new("RGB", (120, 80), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 10, 110, 70), outline="black", width=2)  # карточка
    draw.rectangle((20, 20, 50, 40), fill="black")               # заливка
    draw.rectangle((60, 30, 63, 42), fill="black")               # «буква»
    draw.line((70, 36, 100, 36), fill="black", width=2)          # линия
    stripped = _strip_lines(image, length=20, max_thickness=6).convert("L")

    assert stripped.getpixel((11, 40)) == 255 and stripped.getpixel((60, 11)) == 255
    assert stripped.getpixel((35, 30)) == 0
    assert stripped.getpixel((61, 36)) == 0
    assert stripped.getpixel((85, 36)) == 255


def test_click_text_reports_the_zoom_pass_and_its_cost(monkeypatch):
    """Живой обработчик: клик через приближение доходит до события
    TextClicked с именем прохода и настоящей ценой (2 прохода) — по
    журналу видно, что поиск не шёл по всем масштабам."""
    import win32gui
    from PIL import Image

    import neuro.body.visual_locator as vl
    from neuro.cognition.handlers import HandlerContext, h_click_text
    from neuro.cognition.plan import Step

    async def fake_focus(ctx, title_words, processes):
        return True

    def fake_read(executable, image):
        if image.width >= 600:
            return _cheap_pass_words(image.width / 1800)
        return [{"text": "Open",
                 "bbox": (int(image.width * 0.45), int(image.height * 0.62),
                          int(image.width * 0.57), int(image.height * 0.68))}]

    monkeypatch.setattr(vl, "_read_words", fake_read)
    monkeypatch.setattr(vl, "_capture_window",
                        lambda rect: Image.new("RGB", (1800, 900), "white"))
    monkeypatch.setattr(vl, "_find_tesseract", lambda: "unused")
    monkeypatch.setattr(win32gui, "GetWindowRect",
                        lambda hwnd: (0, 0, 1800, 900))
    monkeypatch.setattr(
        "neuro.scenarios.calculator._find_existing_window", lambda *a: 42)
    monkeypatch.setattr(
        "neuro.scenarios.calculator._ensure_app_focus", fake_focus)

    events: list = []
    hc = HandlerContext(ctx=_ctx(FakeTyper(), FakePresser(), events),
                        eyes="uia", live=True)
    step = Step(id="click", kind="click_text",
                params={"text": "Open", "anchor": "Item 3",
                        "window": {"title_words": ["edge"],
                                   "processes": ["msedge.exe"]}},
                expectation={"min_changed": 0.0001, "timeout_s": 0.2})
    asyncio.run(h_click_text(hc, step))

    payload = next(e for e in events if e.type == "TextClicked").payload
    assert payload["anchor"] == "Item 3"
    assert payload["ocr_pass"].startswith("anchor-zoom-lines@")
    assert payload["ocr_passes"] == 2
    assert _inside((payload["x"], payload["y"]), ITEM3_BOX)


def test_press_key_verify_false_tolerates_already_focused():
    """ctrl+l идемпотентен: если строка уже в фокусе, экран не меняется.
    Шаг с verify=false не должен падать на no_change."""
    from neuro.cognition.handlers import HandlerContext, h_press_key
    from neuro.cognition.plan import Step

    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    ctx = _ctx(typer, pressed, events)
    hc = HandlerContext(ctx=ctx, eyes="uia", live=True)

    asyncio.run(h_press_key(
        hc, Step(id="bar", kind="press_key",
                 params={"key": "ctrl+l", "verify": False})))

    assert pressed.keys == ["ctrl+l"]
    assert [e.type for e in events][-1] == "ScenarioStep"


def test_browser_plans_mark_address_bar_press_unverified():
    from neuro.cognition.handlers import browser_action_plan, browser_plan

    for plan in (browser_plan("file:///tmp/a.html", PROBE_TEXT),
                 browser_action_plan("file:///tmp/b.html",
                                     ACTION_RESULT, ACTION_BUTTON)):
        step = next(s for s in plan.steps
                    if s.id == "focus_address_bar")
        assert step.params == {"key": "ctrl+l", "verify": False}


def test_moving_plan_repeats_click_for_each_round():
    """Цель перемещается: план кликает N раз, каждый раз ища заново."""
    from neuro.cognition.handlers import browser_moving_plan

    plan = browser_moving_plan(
        "file:///tmp/moving.html", MOVING_RESULT, MOVING_BUTTON, rounds=5)
    clicks = [s for s in plan.steps if s.kind == "click_text"]
    assert [s.id for s in clicks] == [f"click_{i}" for i in range(1, 6)]
    assert all(s.params["text"] == MOVING_BUTTON for s in clicks)
    assert all(s.params["window"]["processes"] for s in clicks)
    recovery_only = {s.id for s in plan.steps if s.recovery_only}
    assert recovery_only == {"refocus", "clear_bar", "settle"}


def test_moving_plan_respects_rounds_parameter():
    from neuro.cognition.handlers import browser_moving_plan

    plan = browser_moving_plan(
        "file:///tmp/moving.html", MOVING_RESULT, MOVING_BUTTON, rounds=3)
    assert len([s for s in plan.steps if s.kind == "click_text"]) == 3


def test_moving_plan_headless_completes():
    from neuro.cognition.handlers import browser_moving_plan

    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []

    asyncio.run(run_plan(
        _ctx(typer, pressed, events),
        browser_moving_plan("file:///D:/tmp/moving.html",
                            MOVING_RESULT, MOVING_BUTTON, rounds=5),
        HANDLERS, eyes="uia"))

    assert events[-1].type == "ScenarioCompleted"
    steps = [e.payload.get("step") for e in events
             if e.type == "PlanStepStarted"]
    assert steps.count("click_1") == 1
    assert [s for s in steps if s.startswith("click_")] == [
        "click_1", "click_2", "click_3", "click_4", "click_5"]


def test_moving_page_moves_target_and_hides_it_at_the_end(tmp_path: Path):
    """Страница: кнопка абсолютно позиционирована, после каждого клика
    переезжает, после N-го — исчезает и показывает результат."""
    from neuro.scenarios.browser_probe import write_moving_page

    page = write_moving_page(tmp_path / "probe", rounds=5)
    html_text = page.read_text(encoding="utf-8")
    assert "position:absolute" in html_text
    assert MOVING_BUTTON in html_text and MOVING_RESULT in html_text
    assert "display:none" in html_text
    assert 'translate="no"' in html_text
    assert "http://" not in html_text and "https://" not in html_text

    import json as _json

    start = html_text.index("const moves = ") + len("const moves = ")
    end = html_text.index(";", start)
    moves = _json.loads(html_text[start:end])
    # один клик = одно перемещение, последний клик показывает результат
    assert len(moves) == 4
    assert len({tuple(m) for m in moves}) == len(moves)
    assert tuple(moves[0]) != MOVING_START  # первый клик обязан сдвинуть


def test_text_color_for_picks_contrast():
    """Цвет текста подбирается по яркости фона, а не по оттенку."""
    from neuro.scenarios.browser_probe import luminance, text_color_for

    assert text_color_for("#ffffff") == "#111111"
    assert text_color_for("#1a5fb4") == "#ffffff"   # синий тёмный
    assert text_color_for("#f5c211") == "#111111"   # жёлтый светлый
    assert text_color_for("#bbbbbb") == "#111111"
    assert text_color_for("#111111") == "#ffffff"
    # одинаковые оттенки разной яркости ведут себя одинаково
    assert luminance("#ff0000") > luminance("#0000ff")


def test_resolve_color_accepts_presets_and_hex():
    from neuro.scenarios.browser_probe import resolve_color

    assert resolve_color(None) is None
    assert resolve_color("blue") == "#1a5fb4"
    assert resolve_color("#00ff00") == "#00ff00"
    import pytest as _pytest

    with _pytest.raises(ValueError):
        resolve_color("ultraviolet")
    with _pytest.raises(ValueError):
        resolve_color("#12345")


def test_moving_page_scales_and_colors_button(tmp_path: Path):
    from neuro.scenarios.browser_probe import write_moving_page

    big = write_moving_page(tmp_path / "big", scale=1.0,
                            background="#1a5fb4")
    small = write_moving_page(tmp_path / "small", scale=0.25,
                              background="#c01c28")
    big_html = big.read_text(encoding="utf-8")
    small_html = small.read_text(encoding="utf-8")

    assert "font-size:36px" in big_html
    assert "font-size:9px" in small_html          # 36 * 0.25
    assert "background:#1a5fb4" in big_html
    assert "color:#ffffff" in big_html            # тёмный фон -> белый текст
    assert "background:#c01c28" in small_html
    assert "color:#ffffff" in small_html


def test_moving_plan_passes_upscale_to_click_steps():
    from neuro.cognition.handlers import browser_moving_plan

    plan = browser_moving_plan(
        "file:///tmp/moving.html", MOVING_RESULT, MOVING_BUTTON,
        rounds=3, upscale=4.0)
    clicks = [s for s in plan.steps if s.kind == "click_text"]
    assert all(s.params["upscale"] == 4.0 for s in clicks)


def test_click_text_falls_back_to_inverted_image(monkeypatch):
    """Светлый текст на тёмном фоне: обычный проход не находит, инверсия
    находит. Клик выполняется, событие помечает проход."""
    import win32gui
    from PIL import Image

    import neuro.body.visual_locator as vl
    from neuro.cognition.handlers import HandlerContext, h_click_text
    from neuro.cognition.plan import Step

    calls: list[str] = []

    def fake_read(executable, image):
        # Модель полярности, а не порядка вызовов: слова «видны» только
        # на инвертированном кадре (белый фон -> чёрный угол).
        dark = image.convert("L").getpixel((0, 0)) < 128
        calls.append("inverted" if dark else "normal")
        if not dark:
            return []
        return [{"text": "Activate", "bbox": (20, 20, 120, 60)}]

    async def fake_focus(ctx, title_words, processes):
        return True

    monkeypatch.setattr(vl, "_read_words", fake_read)
    monkeypatch.setattr(
        vl, "_capture_window",
        lambda rect: Image.new("RGB", (400, 200), "white"))
    monkeypatch.setattr(vl, "_find_tesseract", lambda: "unused")
    monkeypatch.setattr(win32gui, "GetWindowRect",
                        lambda hwnd: (0, 0, 400, 200))
    monkeypatch.setattr(
        "neuro.scenarios.calculator._find_existing_window",
        lambda *a: 42)
    monkeypatch.setattr(
        "neuro.scenarios.calculator._ensure_app_focus", fake_focus)

    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    ctx = _ctx(typer, pressed, events)
    hc = HandlerContext(ctx=ctx, eyes="uia", live=True)
    step = Step(id="click", kind="click_text",
                params={"text": "Activate",
                        "window": {"title_words": ["edge"],
                                   "processes": ["msedge.exe"]}},
                expectation={"min_changed": 0.0001, "timeout_s": 0.2})

    asyncio.run(h_click_text(hc, step))

    assert len(calls) >= 2  # обычный проход + инверсия
    clicked = next(e for e in events if e.type == "TextClicked")
    assert clicked.payload["ocr_pass"].startswith("inverted")


def test_click_text_dense_crops_find_label_lost_on_full_frame(monkeypatch):
    """Tesseract теряет мелкий изолированный текст на большом кадре, но
    находит на плотном кропе: полосы «чернил» (или тайлы, если полосы не
    разрезали кадр) обязаны отработать."""
    from PIL import Image, ImageDraw

    from neuro.cognition.handlers import _locate_label

    def fake_read(executable, image):
        if image.width * image.height > 200_000:
            return [{"text": "Заголовок", "bbox": (10, 10, 100, 40)}]
        return [{"text": "Activate", "bbox": (5, 5, 60, 25)}]

    image = Image.new("RGB", (1200, 900), "white")
    ImageDraw.Draw(image).rectangle((60, 500, 260, 560), fill="black")
    rect = type("R", (), {"x0": 0, "y0": 0, "x1": 1200, "y1": 900})()
    point, pass_name, _ = _locate_label(
        fake_read, "unused", image, rect, "Activate", scales=(1.0,),
        budget_ms=30_000)
    assert point is not None
    assert pass_name.startswith(("regions", "tiles"))


def test_click_text_full_frame_pass_avoids_tiles(monkeypatch):
    """Жадный путь не тратит тайлы: надпись нашлась на первом проходе."""
    from PIL import Image

    from neuro.cognition.handlers import _locate_label

    calls: list[int] = []

    def fake_read(executable, image):
        calls.append(image.width)
        return [{"text": "Activate", "bbox": (20, 20, 120, 60)}]

    image = Image.new("RGB", (800, 600), "white")
    rect = type("R", (), {"x0": 0, "y0": 0, "x1": 800, "y1": 600})()
    point, pass_name, _ = _locate_label(
        fake_read, "unused", image, rect, "Activate", scales=(1.0,))
    assert pass_name == "inkotsu@1.0"  # дешёвый проход идёт первым
    assert len(calls) == 1  # ни инверсии, ни тайлов
    assert point == (70, 40)


def test_action_page_hides_result_until_click(tmp_path: Path):
    """Результат скрыт в разметке: OCR-проверка после клика доказывает,
    что клик сработал, а не что текст был виден изначально."""
    from neuro.scenarios.browser_probe import write_action_page

    page = write_action_page(tmp_path / "probe").read_text(encoding="utf-8")
    assert ACTION_BUTTON in page
    assert ACTION_RESULT in page
    assert "display:none" in page
    assert "addEventListener('click'" in page
    assert 'translate="no"' in page
    assert path_has_no_network(page)


def path_has_no_network(page: str) -> bool:
    return "http://" not in page and "https://" not in page


def test_probe_page_disables_automatic_translation(tmp_path: Path):
    """Живой кейс 2026-11-21: Edge перевёл страницу и «Neuro» исчез из
    OCR. Страница обязана запрещать автоперевод."""
    page = write_probe_page(tmp_path / "probe").read_text(encoding="utf-8")
    assert 'translate="no"' in page
    assert 'content="notranslate"' in page
    assert 'lang="en"' in page


def test_probe_page_escapes_html_special_characters(tmp_path: Path):
    """--expect-text со спецсимволами HTML не ломает разметку."""
    path = write_probe_page(tmp_path / "probe", "a < b & c")
    page = path.read_text(encoding="utf-8")
    assert "a &lt; b &amp; c" in page
    assert "a < b" not in page


def test_label_match_rejects_word_starting_a_longer_phrase():
    """«Activate later» — не кнопка «Activate»: клик по первому слову
    длинной надписи это ложное срабатывание."""
    from neuro.body.locator import Rect
    from neuro.cognition.handlers import _word_click_point

    rect = Rect(0, 0, 800, 600)
    words = [
        {"text": "Activate", "bbox": (100, 100, 300, 160)},
        {"text": "later", "bbox": (315, 100, 420, 160)},
    ]
    assert _word_click_point(words, "Activate", rect, 1.0) is None

    # отдельная кнопка ниже по странице принимается
    words.append({"text": "Activate", "bbox": (100, 400, 300, 460)})
    assert _word_click_point(words, "Activate", rect, 1.0) == (200, 430)


def test_ink_regions_crop_content_blocks_not_the_whole_frame():
    """Полосы «чернил»: рамка окна не должна склеивать кадр в один блок,
    иначе плотный кроп не получается и Tesseract снова теряет текст."""
    from PIL import Image, ImageDraw

    from neuro.cognition.handlers import _ink_regions

    image = Image.new("RGB", (900, 600), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 899, 1), fill="black")       # линия рамки
    draw.rectangle((0, 0, 1, 599), fill="black")       # линия рамки
    draw.rectangle((60, 80, 400, 120), fill="#111111")  # заголовок
    draw.rectangle((60, 300, 260, 360), fill="#111111")  # кнопка
    draw.rectangle((60, 450, 260, 510), fill="#111111")  # кнопка

    regions = _ink_regions(image)
    assert 2 <= len(regions) <= 6, regions
    # блоки не растянуты на весь кадр
    assert all(x1 - x0 < 0.8 * 900 for x0, _, x1, _ in regions)
    assert any(abs(y0 - 290) < 40 for _, y0, _, _ in regions)


def test_locate_label_regions_find_small_text_lost_on_full_frame():
    """Мелкий изолированный текст: полный кадр его теряет, полосы
    «чернил» находят (живой кейс 2026-11-21 с кнопками на пустой
    странице)."""
    from PIL import Image, ImageDraw

    from neuro.cognition.handlers import _locate_label

    def fake_read(executable, image):
        # читается только плотный кроп: большой кадр «слепой»
        if image.width * image.height > 200_000:
            return []
        return [{"text": "Activate", "bbox": (10, 10, 90, 40)}]

    image = Image.new("RGB", (900, 600), "white")
    ImageDraw.Draw(image).rectangle((60, 300, 260, 360), fill="#111111")
    rect = type("R", (), {"x0": 0, "y0": 0, "x1": 900, "y1": 600})()
    point, pass_name, _ = _locate_label(
        fake_read, "unused", image, rect, "Activate", scales=(1.0,),
        budget_ms=30_000)
    assert point is not None
    assert pass_name.startswith("regions@1.0")


def test_probe_page_is_deterministic_and_offline(tmp_path: Path):
    path = write_probe_page(tmp_path / "probe")
    assert path.name == "index.html"
    assert path.is_file()
    html = path.read_text(encoding="utf-8")
    assert PROBE_TEXT in html
    assert "http" not in html  # никаких сетевых зависимостей
    assert probe_url(path).startswith("file:///")
    assert probe_url(path).endswith("index.html")


def test_ink_otsu_keeps_text_inside_mid_luminance_button():
    """Живой корень 2026-11-21: порог, посчитанный по белой странице,
    кладёт жёлтую кнопку (#f5c211, серый ~189) в «чёрное» — и чёрный
    текст внутри исчезает (сохранённый бинаризованный кадр Tesseract:
    доля чёрного внутри кнопки = 1.0). Ink-Otsu считает порог без фона
    страницы, поэтому кнопка белеет, а штрихи остаются чёрными."""
    from PIL import Image, ImageDraw

    from neuro.cognition.handlers import _ink_otsu_binarize

    image = Image.new("RGB", (1600, 1000), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((600, 400, 1000, 540), fill="#f5c211")
    draw.rectangle((640, 430, 658, 510), fill="#333333")  # штрих «буквы»

    gray = image.convert("L")
    # Порог, смещённый к белому: так ведёт себя глобальная бинаризация
    # на кадре, где страница занимает почти всё (всё ниже порога —
    # «чернила», включая саму кнопку).
    page_biased = gray.point(lambda v: 0 if v < 222 else 255)
    assert page_biased.getpixel((970, 410)) == 0   # фон кнопки стал чёрным
    assert page_biased.getpixel((649, 470)) == 0   # текст слился с фоном

    binarized = _ink_otsu_binarize(image).convert("L")
    assert binarized.getpixel((970, 410)) == 255   # фон кнопки белый
    assert binarized.getpixel((649, 470)) == 0     # текст остался чёрным
    assert binarized.getpixel((60, 60)) == 255     # страница не тронута


def test_label_match_prefers_exact_over_lookalike():
    """Приманки рядом с целью: точное совпадение выигрывает у похожего
    слова, даже если похожее стоит раньше в кадре."""
    from neuro.body.locator import Rect
    from neuro.cognition.handlers import _word_click_point

    rect = Rect(0, 0, 800, 600)
    words = [
        {"text": "Deactivate", "bbox": (10, 10, 200, 60)},
        {"text": "Activate", "bbox": (10, 300, 200, 350)},
    ]
    assert _word_click_point(words, "Activate", rect, 1.0) == (105, 325)

    reversed_words = list(reversed(words))
    assert _word_click_point(reversed_words, "Activate", rect, 1.0) == (105, 325)


def test_label_match_rejects_lookalikes_when_target_absent():
    """Кнопки нет, есть только приманки — правильный ответ «не найдено»:
    клик по «Reactivate» был бы ложным срабатыванием."""
    from neuro.body.locator import Rect
    from neuro.cognition.handlers import _word_click_point

    rect = Rect(0, 0, 800, 600)
    words = [
        {"text": "Deactivate", "bbox": (10, 10, 200, 60)},
        {"text": "Reactivate", "bbox": (10, 100, 200, 150)},
        {"text": "Activate later", "bbox": (10, 200, 200, 250)},
    ]
    assert _word_click_point(words, "Activate", rect, 1.0) is None


def test_locate_label_budget_caps_the_miss_path():
    """Промах не может стоить десятки проходов: без потолка живой замер
    дал 36 проходов и 19.1 с при бюджете действия 1.5-2 с."""
    import time

    from PIL import Image

    from neuro.cognition.handlers import _locate_label

    def slow_read(executable, image):
        time.sleep(0.03)
        return []

    image = Image.new("RGB", (800, 600), "white")
    rect = type("R", (), {"x0": 0, "y0": 0, "x1": 800, "y1": 600})()

    stats: dict = {}
    start = time.perf_counter()
    point, pass_name, _ = _locate_label(
        slow_read, "unused", image, rect, "Missing",
        scales=(2.0, 1.0, 4.0), budget_ms=120, stats=stats)
    elapsed_ms = (time.perf_counter() - start) * 1000

    assert point is None and pass_name == "none"
    assert stats["budget_hit"] is True
    assert elapsed_ms < 1000
    assert stats["passes"] < 8  # меньше, чем полная лестница

    full: dict = {}
    _locate_label(slow_read, "unused", image, rect, "Missing",
                  scales=(2.0, 1.0, 4.0), budget_ms=60_000, stats=full)
    assert full["passes"] > stats["passes"]


def test_click_text_failure_saves_binarized_frame(monkeypatch, tmp_path: Path):
    """На промахе рядом с сырым кадром сохраняется бинаризованный: без
    него причину (порог съел кнопку) приходится угадывать."""
    import win32gui
    from PIL import Image

    import neuro.body.visual_locator as vl
    from neuro.cognition.handlers import HandlerContext, h_click_text
    from neuro.cognition.plan import Step

    import pytest as _pytest

    monkeypatch.setattr(vl, "_read_words", lambda executable, image: [])
    monkeypatch.setattr(
        vl, "_capture_window",
        lambda rect: Image.new("RGB", (400, 200), "white"))
    monkeypatch.setattr(vl, "_find_tesseract", lambda: "unused")
    monkeypatch.setattr(win32gui, "GetWindowRect",
                        lambda hwnd: (0, 0, 400, 200))
    monkeypatch.setattr(
        "neuro.scenarios.calculator._find_existing_window", lambda *a: 42)

    async def fake_focus(ctx, title_words, processes):
        return True

    monkeypatch.setattr(
        "neuro.scenarios.calculator._ensure_app_focus", fake_focus)

    ctx = _ctx(FakeTyper(), FakePresser(), [])
    hc = HandlerContext(ctx=ctx, eyes="uia", live=True)
    step = Step(id="click", kind="click_text",
                params={"text": "Activate",
                        "capture_retries": 1,
                        "debug_dir": str(tmp_path),
                        "window": {"title_words": ["edge"],
                                   "processes": ["msedge.exe"]}},
                expectation={"min_changed": 0.0001, "timeout_s": 0.2})

    with _pytest.raises(Exception) as error:
        asyncio.run(h_click_text(hc, step))

    saved = sorted(p.name for p in tmp_path.iterdir())
    assert any(name.endswith("_inkotsu.png") for name in saved), saved
    assert "OCR passes" in str(error.value)


def test_decoy_page_lists_target_between_lookalikes(tmp_path: Path):
    """Страница с приманками: рядом с целью стоят похожие надписи, а
    клик по приманке показывает ДРУГОЙ результат — ложное срабатывание
    видно по проверке текста."""
    from neuro.scenarios.browser_probe import (
        DECOY_LABELS,
        DECOY_RESULT,
        DECOY_WRONG_RESULT,
        write_decoy_page,
    )

    page = write_decoy_page(tmp_path / "probe").read_text(encoding="utf-8")
    assert 'id="target"' in page
    for label in DECOY_LABELS:
        assert label in page
    assert DECOY_RESULT in page and DECOY_WRONG_RESULT in page
    assert "display:none" in page
    assert path_has_no_network(page)


def test_decoy_page_without_target_has_nothing_to_click(tmp_path: Path):
    """Страница без цели: правильный ответ — «не найдено». Кликать
    нечего, любая приманка даёт Wrong button."""
    from neuro.scenarios.browser_probe import DECOY_LABELS, write_decoy_page

    page = write_decoy_page(
        tmp_path / "probe", include_target=False).read_text(encoding="utf-8")
    assert 'id="target"' not in page
    for label in DECOY_LABELS:
        assert label in page


def test_form_page_hides_result_and_leaves_value_to_the_plan(
        tmp_path: Path):
    """Form-страница: результат скрыт до Submit, поле пустое — значение
    набирает план, а не страница."""
    page = write_form_page(tmp_path / "probe").read_text(encoding="utf-8")
    assert 'id="edit"' in page and 'id="name"' in page
    assert 'id="out" style="display:none' in page
    assert "document.getElementById('name').focus()" in page
    assert "out.textContent" in page
    assert 'value="' not in page
    assert FORM_RESULT.split()[0] in page  # префикс результата
    assert path_has_no_network(page)


def test_form_page_escapes_html_special_characters(tmp_path: Path):
    page = write_form_page(
        tmp_path / "probe", text="<b>", field="A&B", button="<go>"
    ).read_text(encoding="utf-8")
    assert "&lt;b&gt;" in page
    assert "A&amp;B" in page
    assert "&lt;go&gt;" in page
    assert "<b>" not in page


def test_browser_form_plan_structure_uses_existing_step_kinds():
    """Пятая браузерная задача: поле + ввод + Submit на тех же видах
    шагов, что уже доказаны навигацией и кликом."""
    plan = browser_form_plan(
        "file:///tmp/form.html", FORM_RESULT,
        FORM_FIELD, FORM_VALUE, FORM_BUTTON)
    assert [step.id for step in plan.steps] == [
        "launch", "new_tab", "focus_address_bar", "type_url", "press_enter",
        "wait_render", "click_field", "type_name", "click_submit",
        "wait_result", "verify_result", "show_result", "close_tab",
        "refocus", "clear_bar", "settle", "clear_field", "delete_field",
    ]
    assert {step.kind for step in plan.steps} <= set(HANDLERS)
    by_id = {step.id: step for step in plan.steps}
    assert by_id["click_field"].params["text"] == FORM_FIELD
    assert by_id["type_name"].params["text"] == FORM_VALUE
    assert by_id["click_submit"].params["text"] == FORM_BUTTON
    assert by_id["type_name"].safe_interrupt is False
    assert by_id["verify_result"].params["expect_words"] == (
        FORM_RESULT.split())
    assert "clear_field" in by_id["type_name"].recovery
    assert "delete_field" in by_id["type_name"].recovery
    assert {s.id for s in plan.steps if s.recovery_only} == {
        "refocus", "clear_bar", "settle", "clear_field", "delete_field",
    }


def test_browser_form_headless_types_value_and_completes():
    """Headless: URL и значение доходят до клавиатуры в правильном
    порядке; click_text молчит, OCR-проверка не выполняется."""
    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    url = "file:///D:/tmp/neuro%20form.html"

    asyncio.run(run_plan(
        _ctx(typer, pressed, events),
        browser_form_plan(
            url, FORM_RESULT, FORM_FIELD, FORM_VALUE, FORM_BUTTON),
        HANDLERS, eyes="uia"))

    assert "".join(typer.chars) == "edge" + url + FORM_VALUE
    assert "ctrl+l" in pressed.keys
    assert "enter" in pressed.keys
    assert events[-1].type == "ScenarioCompleted"
    steps = [event.payload.get("step") for event in events
             if event.type == "PlanStepStarted"]
    assert steps == ["launch", "new_tab", "focus_address_bar", "type_url",
                    "press_enter", "wait_render", "click_field", "type_name",
                    "click_submit", "wait_result", "verify_result",
                    "show_result", "close_tab"]
    assert "TextVerified" not in [event.type for event in events]


def test_form_error_page_shows_exactly_one_outcome(tmp_path: Path):
    """Validation-страница: ошибка и результат скрыты до Submit, после
    клика JS показывает ровно одно из них; неверное значение набирает
    план, а не страница."""
    page = write_form_error_page(
        tmp_path / "probe").read_text(encoding="utf-8")
    assert 'id="error" style="display:none' in page
    assert 'id="out" style="display:none' in page
    assert "error.style.display" in page
    assert "out.style.display" in page
    assert f'value === "{FORM_ERROR_VALUE}"' in page
    assert FORM_ERROR_MESSAGE in page
    assert FORM_ERROR_WRONG not in page
    assert path_has_no_network(page)


def test_form_error_page_escapes_html_special_characters(tmp_path: Path):
    page = write_form_error_page(
        tmp_path / "probe", text="<b>", field="A&B", button="<go>",
        error="<err>").read_text(encoding="utf-8")
    assert "&lt;b&gt;" in page
    assert "A&amp;B" in page
    assert "&lt;go&gt;" in page
    assert "&lt;err&gt;" in page
    assert "<b>" not in page


def test_browser_form_error_plan_structure_uses_existing_step_kinds():
    """Негативный путь: validation + ошибка + очистка + повторный Submit
    на тех же видах шагов, без новых обработчиков."""
    plan = browser_form_error_plan(
        "file:///tmp/form-error.html", FORM_ERROR_RESULT,
        FORM_ERROR_MESSAGE, FORM_ERROR_FIELD, FORM_ERROR_WRONG,
        FORM_ERROR_VALUE, FORM_ERROR_BUTTON)
    assert [step.id for step in plan.steps] == [
        "launch", "new_tab", "focus_address_bar", "type_url", "press_enter",
        "wait_render", "click_field", "type_wrong", "click_submit",
        "wait_error", "verify_error", "click_field_again", "clear_field",
        "delete_field", "type_name", "click_submit_again", "wait_result",
        "verify_result", "show_result", "close_tab",
        "refocus", "clear_bar", "settle",
    ]
    assert {step.kind for step in plan.steps} <= set(HANDLERS)
    by_id = {step.id: step for step in plan.steps}
    assert by_id["type_wrong"].params["text"] == FORM_ERROR_WRONG
    assert by_id["type_name"].params["text"] == FORM_ERROR_VALUE
    assert by_id["click_field"].params["text"] == FORM_ERROR_FIELD
    assert by_id["click_field_again"].params["text"] == FORM_ERROR_FIELD
    assert by_id["click_submit"].params["text"] == FORM_ERROR_BUTTON
    assert by_id["click_submit_again"].params["text"] == FORM_ERROR_BUTTON
    assert by_id["type_wrong"].safe_interrupt is False
    assert by_id["type_name"].safe_interrupt is False
    assert by_id["verify_error"].params["expect_words"] == (
        FORM_ERROR_MESSAGE.split())
    assert by_id["verify_result"].params["expect_words"] == (
        FORM_ERROR_RESULT.split())
    assert {"clear_field", "delete_field"} <= set(by_id["type_name"].recovery)
    assert {s.id for s in plan.steps if s.recovery_only} == {
        "refocus", "clear_bar", "settle",
    }


def test_browser_form_error_headless_wrong_then_correct():
    """Headless: сначала уходит неверное значение, затем очистка и
    правильное; ошибка и успех проверяются реальными шагами."""
    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    url = "file:///D:/tmp/neuro%20form-error.html"

    asyncio.run(run_plan(
        _ctx(typer, pressed, events),
        browser_form_error_plan(
            url, FORM_ERROR_RESULT, FORM_ERROR_MESSAGE, FORM_ERROR_FIELD,
            FORM_ERROR_WRONG, FORM_ERROR_VALUE, FORM_ERROR_BUTTON),
        HANDLERS, eyes="uia"))

    assert "".join(typer.chars) == (
        "edge" + url + FORM_ERROR_WRONG + FORM_ERROR_VALUE)
    for key in ("ctrl+l", "enter", "ctrl+a", "delete"):
        assert key in pressed.keys
    assert events[-1].type == "ScenarioCompleted"
    steps = [event.payload.get("step") for event in events
             if event.type == "PlanStepStarted"]
    assert steps == ["launch", "new_tab", "focus_address_bar", "type_url",
                    "press_enter", "wait_render", "click_field", "type_wrong",
                    "click_submit", "wait_error", "verify_error",
                    "click_field_again", "clear_field", "delete_field",
                    "type_name", "click_submit_again", "wait_result",
                    "verify_result", "show_result", "close_tab"]
    assert "TextVerified" not in [event.type for event in events]


# ── popup: модальный оверлей закрывает цель ──

def test_popup_page_overlays_target(tmp_path: Path):
    """До клика Accept полноэкранный оверлей лежит ПОВЕРХ страницы
    (z-index, position:fixed), результат скрыт; клик Accept убирает
    слой — без этого OCR увидел бы цель сразу."""
    page = write_popup_page(tmp_path / "probe").read_text(encoding="utf-8")
    assert 'id="overlay" style="position:fixed' in page
    assert "z-index:10" in page
    assert POPUP_BANNER in page
    assert POPUP_DISMISS in page
    assert POPUP_TARGET in page
    assert 'id="out" style="display:none' in page
    assert POPUP_RESULT in page
    assert "overlay').style.display = 'none'" in page
    assert path_has_no_network(page)


def test_browser_popup_plan_structure_uses_existing_step_kinds():
    """Седьмая задача: убрать препятствие → нажать цель — на тех же
    видах шагов, без новых обработчиков."""
    plan = browser_popup_plan(
        "file:///tmp/popup.html", POPUP_RESULT, POPUP_BANNER,
        POPUP_DISMISS, POPUP_TARGET)
    assert plan.name == "browser_popup"
    assert [step.id for step in plan.steps] == [
        "launch", "new_tab", "focus_address_bar", "type_url", "press_enter",
        "wait_render", "click_dismiss", "wait_banner", "click_target",
        "wait_result", "verify_result", "show_result", "close_tab",
        "refocus", "clear_bar", "settle",
    ]
    assert {step.kind for step in plan.steps} <= set(HANDLERS)
    by_id = {step.id: step for step in plan.steps}
    assert by_id["click_dismiss"].params["text"] == POPUP_DISMISS
    assert by_id["click_target"].params["text"] == POPUP_TARGET
    assert by_id["verify_result"].params["expect_words"] == (
        POPUP_RESULT.split())
    assert {s.id for s in plan.steps if s.recovery_only} == {
        "refocus", "clear_bar", "settle",
    }


def test_browser_popup_headless_dismisses_then_clicks():
    """Headless: Accept в плане стоит ДО цели; click_text молчит
    (гвардия), план доходит до ScenarioCompleted."""
    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    url = "file:///D:/tmp/neuro%20popup.html"

    asyncio.run(run_plan(
        _ctx(typer, pressed, events),
        browser_popup_plan(
            url, POPUP_RESULT, POPUP_BANNER, POPUP_DISMISS, POPUP_TARGET),
        HANDLERS, eyes="uia"))

    assert "".join(typer.chars) == "edge" + url
    for key in ("ctrl+l", "enter"):
        assert key in pressed.keys
    assert events[-1].type == "ScenarioCompleted"
    steps = [event.payload.get("step") for event in events
             if event.type == "PlanStepStarted"]
    assert steps == ["launch", "new_tab", "focus_address_bar", "type_url",
                    "press_enter", "wait_render", "click_dismiss",
                    "wait_banner", "click_target", "wait_result",
                    "verify_result", "show_result", "close_tab"]
    assert "TextVerified" not in [event.type for event in events]


# ── 404: честное поражение ──

def test_missing_page_hides_expected_phrase(tmp_path: Path):
    """На странице «404» нет целевой фразы вовсе: verify обязан упасть
    живьём, и это экзамен на честный отказ, а не на поиск."""
    page = write_missing_page(tmp_path / "probe").read_text(encoding="utf-8")
    assert MISSING_TEXT in page
    assert MISSING_SUB in page
    assert MISSING_EXPECTED not in page
    # проверка идёт по словам: одного совпавшего слова (живой кейс
    # 2026-11-23 — число 4722 в подписи) достаточно, чтобы диагноз
    # соврал и назвал не все пропавшие слова
    for word in MISSING_EXPECTED.split():
        assert len(word) >= 4, "короткое слово проверка пропускает"
        assert word.casefold() not in page.casefold(), word
    assert path_has_no_network(page)


def test_browser_404_plan_structure_uses_existing_step_kinds():
    """Восьмая задача: только навигация и финальная verify-проверка
    отсутствующей фразы — ни одного клика «наугад»."""
    plan = browser_404_plan(
        "file:///tmp/missing.html", MISSING_EXPECTED)
    assert plan.name == "browser_404"
    assert [step.id for step in plan.steps] == [
        "launch", "new_tab", "focus_address_bar", "type_url", "press_enter",
        "wait_render", "verify_target", "show_result", "close_tab",
        "refocus", "clear_bar", "settle",
    ]
    assert {step.kind for step in plan.steps} <= set(HANDLERS)
    by_id = {step.id: step for step in plan.steps}
    assert by_id["verify_target"].params["text"] == MISSING_EXPECTED
    assert by_id["verify_target"].params["expect_words"] == (
        MISSING_EXPECTED.split())
    assert not [s for s in plan.steps if s.kind == "click_text"]


def test_browser_404_headless_completes_without_text_check():
    """Headless: verify-гвардия молчит, план завершается «успешно» —
    честный ScenarioFailed доказывается ТОЛЬКО живым прогоном
    (прецедент: decoy --without-target)."""
    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    url = "file:///D:/tmp/neuro%20missing.html"

    asyncio.run(run_plan(
        _ctx(typer, pressed, events),
        browser_404_plan(url, MISSING_EXPECTED),
        HANDLERS, eyes="uia"))

    assert "".join(typer.chars) == "edge" + url
    assert events[-1].type == "ScenarioCompleted"
    steps = [event.payload.get("step") for event in events
             if event.type == "PlanStepStarted"]
    assert steps == ["launch", "new_tab", "focus_address_bar", "type_url",
                    "press_enter", "wait_render", "verify_target",
                    "show_result", "close_tab"]
    assert "TextVerified" not in [event.type for event in events]


# ── scroll: контент ниже сгиба ──

def test_scroll_page_buries_target_below_fold(tmp_path: Path):
    """Спейсер уводит кнопку за пределы первого экрана; результат
    закреплён (position:fixed), чтобы проверка доказывала клик, а не
    случайное попадание в кадр."""
    page = write_scroll_page(tmp_path / "probe").read_text(encoding="utf-8")
    assert f"height:{SCROLL_SPACER_PX}px" in page
    assert SCROLL_TEXT in page
    assert SCROLL_TARGET in page
    assert SCROLL_RESULT in page
    assert 'id="out" style="display:none;position:fixed' in page
    assert path_has_no_network(page)


def test_browser_scroll_plan_structure_uses_existing_step_kinds():
    """Девятая задача: End (новое имя клавиши, тот же вид шага) →
    клик по цели; recovery повторяет прокрутку перед поиском."""
    plan = browser_scroll_plan(
        "file:///tmp/scroll.html", SCROLL_RESULT, SCROLL_TARGET)
    assert plan.name == "browser_scroll"
    assert [step.id for step in plan.steps] == [
        "launch", "new_tab", "focus_address_bar", "type_url", "press_enter",
        "wait_render", "scroll_bottom", "wait_scroll", "click_target",
        "wait_result", "verify_result", "show_result", "close_tab",
        "refocus", "clear_bar", "settle",
    ]
    assert {step.kind for step in plan.steps} <= set(HANDLERS)
    by_id = {step.id: step for step in plan.steps}
    assert by_id["scroll_bottom"].params["key"] == "end"
    assert by_id["click_target"].params["text"] == SCROLL_TARGET
    assert "scroll_bottom" in by_id["click_target"].recovery
    assert by_id["verify_result"].params["expect_words"] == (
        SCROLL_RESULT.split())
    assert {s.id for s in plan.steps if s.recovery_only} == {
        "refocus", "clear_bar", "settle",
    }


def test_browser_scroll_headless_presses_end_then_clicks():
    """Headless: клавиша end реально уходит в presser — именно её
    отсутствие в словаре клавиш сломало бы живой прогон."""
    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    url = "file:///D:/tmp/neuro%20scroll.html"

    asyncio.run(run_plan(
        _ctx(typer, pressed, events),
        browser_scroll_plan(url, SCROLL_RESULT, SCROLL_TARGET),
        HANDLERS, eyes="uia"))

    assert "".join(typer.chars) == "edge" + url
    for key in ("ctrl+l", "enter", "end"):
        assert key in pressed.keys
    assert events[-1].type == "ScenarioCompleted"
    steps = [event.payload.get("step") for event in events
             if event.type == "PlanStepStarted"]
    assert steps == ["launch", "new_tab", "focus_address_bar", "type_url",
                    "press_enter", "wait_render", "scroll_bottom",
                    "wait_scroll", "click_target", "wait_result",
                    "verify_result", "show_result", "close_tab"]
    assert "TextVerified" not in [event.type for event in events]


# ── slow: кнопка появляется с задержкой ──

def test_slow_page_shows_target_only_after_delay(tmp_path: Path):
    """Кнопка скрыта в разметке и появляется по таймеру; до таймера видна
    только строка загрузки. Результат скрыт до клика."""
    page = write_slow_page(tmp_path / "probe").read_text(encoding="utf-8")
    assert SLOW_LOADING in page
    assert SLOW_TARGET in page and SLOW_RESULT in page
    assert 'id="go" style="display:none' in page
    assert 'id="out" style="display:none' in page
    delay_ms = int(SLOW_DELAY_S * 1000)
    assert f"}}, {delay_ms});" in page
    assert path_has_no_network(page)


def test_browser_slow_plan_waits_between_looks():
    """Десятая задача: один кадр на попытку, recovery ждёт, взгляд
    повторяется. Первый взгляд раньше кнопки, второй — позже: расчёт
    закреплён, иначе экзамен молча проходит без ожидания."""
    plan = browser_slow_plan(
        "file:///tmp/slow.html", SLOW_RESULT, SLOW_TARGET)
    assert plan.name == "browser_slow"
    assert [step.id for step in plan.steps] == [
        "launch", "new_tab", "focus_address_bar", "type_url", "press_enter",
        "wait_render", "click_target", "wait_result", "verify_result",
        "show_result", "close_tab",
        "refocus", "wait_button", "clear_bar", "settle",
    ]
    assert {step.kind for step in plan.steps} <= set(HANDLERS)
    by_id = {step.id: step for step in plan.steps}
    click = by_id["click_target"]
    assert click.params["capture_retries"] == 1
    assert click.max_retries == 3
    assert "wait_button" in click.recovery
    # Ожидание живёт в журнале (wait_button), а не внутри поиска: взгляд
    # по кадру без кнопки не должен искать её дольше, чем план ждёт.
    assert 0 < click.params["locate_budget_ms"] < (
        by_id["wait_button"].params["seconds"] * 1000)
    first_look = by_id["wait_render"].params["seconds"]
    second_look = first_look + by_id["wait_button"].params["seconds"]
    assert first_look + 1.0 < SLOW_DELAY_S < second_look - 1.0
    assert by_id["verify_result"].params["expect_words"] == (
        SLOW_RESULT.split())
    assert {s.id for s in plan.steps if s.recovery_only} == {
        "refocus", "wait_button", "clear_bar", "settle",
    }


def test_browser_slow_headless_completes_without_waiting():
    """Headless: click_text молчит (гвардия), план доходит до
    ScenarioCompleted. Честное «не увидела — подождала — увидела»
    доказывает живой прогон и контракт на живую ветку ниже."""
    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    url = "file:///D:/tmp/neuro%20slow.html"

    asyncio.run(run_plan(
        _ctx(typer, pressed, events),
        browser_slow_plan(url, SLOW_RESULT, SLOW_TARGET),
        HANDLERS, eyes="uia"))

    assert "".join(typer.chars) == "edge" + url
    for key in ("ctrl+l", "enter"):
        assert key in pressed.keys
    assert events[-1].type == "ScenarioCompleted"
    steps = [event.payload.get("step") for event in events
             if event.type == "PlanStepStarted"]
    assert steps == ["launch", "new_tab", "focus_address_bar", "type_url",
                    "press_enter", "wait_render", "click_target",
                    "wait_result", "verify_result", "show_result", "close_tab"]
    assert "TextClicked" not in [event.type for event in events]


def test_slow_click_fails_waits_and_looks_again(monkeypatch):
    """Живая ветка: кнопки ещё нет -> PlanStepFailed -> recovery ждёт ->
    второй взгляд кликает. Пауза перехвачена (тест не спит) и модель
    страницы «догружается» именно в ней. Шаги взяты из настоящего плана:
    три кадра внутри шага пережили бы задержку сами, и ожидание не
    попало бы в события."""
    import win32gui
    from PIL import Image

    import neuro.body.visual_locator as vl
    from neuro.cognition.executor import PlanExecutor
    from neuro.cognition.handlers import HandlerContext
    from neuro.cognition.plan import Plan

    page = {"button": False}
    waits: list[float] = []

    async def fake_sleep(seconds, *args, **kwargs):
        waits.append(seconds)
        if seconds >= 3.0:  # recovery-пауза: страница «догрузилась»
            page["button"] = True

    def fake_read(executable, image):
        text = SLOW_TARGET if page["button"] else SLOW_LOADING
        return [{"text": text, "bbox": (20, 20, 120, 60)}]

    async def fake_focus(ctx, title_words, processes):
        return True

    monkeypatch.setattr("neuro.cognition.handlers.asyncio.sleep", fake_sleep)
    monkeypatch.setattr(vl, "_read_words", fake_read)
    monkeypatch.setattr(
        vl, "_capture_window",
        lambda rect: Image.new("RGB", (400, 200), "white"))
    monkeypatch.setattr(vl, "_find_tesseract", lambda: "unused")
    monkeypatch.setattr(win32gui, "GetWindowRect",
                        lambda hwnd: (0, 0, 400, 200))
    monkeypatch.setattr(
        "neuro.scenarios.calculator._find_existing_window", lambda *a: 42)
    monkeypatch.setattr(
        "neuro.scenarios.calculator._ensure_app_focus", fake_focus)

    full = browser_slow_plan("file:///tmp/slow.html", SLOW_RESULT,
                             SLOW_TARGET)
    by_id = {step.id: step for step in full.steps}
    plan = Plan(name=full.name, goal=full.goal,
                steps=(by_id["click_target"], by_id["refocus"],
                       by_id["wait_button"]))
    events: list = []
    hc = HandlerContext(ctx=_ctx(FakeTyper(), FakePresser(), events),
                        eyes="uia", live=True)

    asyncio.run(PlanExecutor(hc, plan, HANDLERS).run())

    types = [event.type for event in events]
    assert types.count("PlanStepFailed") == 1
    failed = next(e for e in events if e.type == "PlanStepFailed")
    assert failed.payload["attempt"] == 1
    assert failed.payload["kind"] == "click_text"
    assert "after 1 captures" in failed.payload["error"]
    assert [e.payload["recovery"] for e in events
            if e.type == "PlanRecoveryStarted"] == ["refocus", "wait_button"]
    done = next(e for e in events if e.type == "PlanStepDone")
    assert done.payload["attempt"] == 2
    clicked = next(e for e in events if e.type == "TextClicked")
    assert clicked.payload["text"] == SLOW_TARGET
    assert 3.5 in waits


def test_click_miss_quotes_the_page_not_other_tabs(monkeypatch):
    """Живой кейс 2026-11-24: при промахе образец слов начинался с
    заголовков чужих вкладок — они уезжали в консоль и Event Log. Теперь
    образец начинается с адресной строки её вкладки и слов страницы."""
    import win32gui
    from PIL import Image

    import neuro.body.visual_locator as vl
    from neuro.cognition.handlers import HandlerContext
    from neuro.scenarios.base import ScenarioError

    def fake_read(executable, image):
        return [
            {"text": "Пневматический", "bbox": (10, 6, 60, 18)},
            {"text": "пистолет", "bbox": (70, 6, 120, 18)},
            {"text": "—", "bbox": (180, 6, 190, 18)},
            {"text": "https:/enwikivedia", "bbox": (10, 26, 60, 38)},
            {"text": "org/wiki/VTuber", "bbox": (66, 26, 120, 38)},
            {"text": "Из", "bbox": (10, 60, 20, 72)},
            {"text": "Википедии,", "bbox": (26, 60, 90, 72)},
        ]

    async def fake_focus(ctx, title_words, processes):
        return True

    monkeypatch.setattr(vl, "_read_words", fake_read)
    monkeypatch.setattr(
        vl, "_capture_window",
        lambda rect: Image.new("RGB", (400, 200), "white"))
    monkeypatch.setattr(vl, "_find_tesseract", lambda: "unused")
    monkeypatch.setattr(win32gui, "GetWindowRect",
                        lambda hwnd: (0, 0, 400, 200))
    monkeypatch.setattr(
        "neuro.scenarios.calculator._find_existing_window", lambda *a: 42)
    monkeypatch.setattr(
        "neuro.scenarios.calculator._ensure_app_focus", fake_focus)

    full = browser_slow_plan("file:///tmp/slow.html", SLOW_RESULT,
                             SLOW_TARGET)
    click = {step.id: step for step in full.steps}["click_target"]
    events: list = []
    hc = HandlerContext(ctx=_ctx(FakeTyper(), FakePresser(), events),
                        eyes="uia", live=True)

    with pytest.raises(ScenarioError, match="not found on screen") as miss:
        asyncio.run(HANDLERS["click_text"](hc, click))

    assert "пистолет" not in str(miss.value)
    assert (
        "ocr sample: 'https:/enwikivedia org/wiki/VTuber Из Википедии,'"
        in str(miss.value))


# ── many_similar: восемь одинаковых кнопок ──

def test_similar_page_has_identical_buttons_and_distinct_titles(
        tmp_path: Path):
    """Восемь кнопок с одной надписью, различает их только заголовок
    карточки. Нужная даёт результат, чужая — «Wrong choice»: проверка
    ловит клик по первой попавшейся."""
    page = write_similar_page(tmp_path / "probe").read_text(encoding="utf-8")
    assert page.count(f">{SIMILAR_TARGET}<") == SIMILAR_ITEMS
    for item in range(1, SIMILAR_ITEMS + 1):
        assert f'<div>{similar_title(item)}</div>' in page
        assert f'data-item="{item}"' in page
    assert SIMILAR_TEXT in page
    assert SIMILAR_RESULT in page and SIMILAR_WRONG_PREFIX in page
    assert 'id="out" style="display:none;position:fixed' in page
    assert path_has_no_network(page)


def test_similar_page_rejects_card_outside_range(tmp_path: Path):
    with pytest.raises(ValueError, match="outside 1"):
        write_similar_page(tmp_path / "probe", target_item=SIMILAR_ITEMS + 1)
    with pytest.raises(ValueError, match="outside 1"):
        write_similar_page(tmp_path / "probe", target_item=0)


def test_browser_many_similar_plan_anchors_the_click(tmp_path: Path):
    """Одиннадцатая задача: тот же вид шага click_text, но с якорем.
    Ни одного слова результата нет на странице до клика — проверка не
    может пройти случайно."""
    anchor = similar_title(SIMILAR_TARGET_ITEM)
    plan = browser_many_similar_plan(
        "file:///tmp/similar.html", SIMILAR_RESULT, SIMILAR_TARGET, anchor)
    assert plan.name == "browser_many_similar"
    assert [step.id for step in plan.steps] == [
        "launch", "new_tab", "focus_address_bar", "type_url", "press_enter",
        "wait_render", "click_target", "wait_result", "verify_result",
        "show_result", "close_tab",
        "refocus", "clear_bar", "settle",
    ]
    assert {step.kind for step in plan.steps} <= set(HANDLERS)
    assert not [s for s in plan.steps if s.recovery_only
                and s.id not in ("refocus", "clear_bar", "settle")]
    by_id = {step.id: step for step in plan.steps}
    assert by_id["click_target"].params == {
        "text": SIMILAR_TARGET, "anchor": anchor,
        "window": by_id["type_url"].params["window"]}
    expect_words = by_id["verify_result"].params["expect_words"]
    assert expect_words == SIMILAR_RESULT.split()

    page = write_similar_page(tmp_path / "probe").read_text(encoding="utf-8")
    visible = page.split("<script>")[0]
    for word in expect_words:
        assert len(word) >= 4, "короткое слово проверка пропускает"
        assert word.casefold() not in visible.casefold(), word


def test_browser_many_similar_headless_clicks_once():
    """Headless: click_text молчит (гвардия), план доходит до
    ScenarioCompleted. Выбор по якорю доказывают контракты на
    _word_click_point и живой обработчик выше."""
    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    url = "file:///D:/tmp/neuro%20similar.html"

    asyncio.run(run_plan(
        _ctx(typer, pressed, events),
        browser_many_similar_plan(url, SIMILAR_RESULT, SIMILAR_TARGET,
                                  similar_title(SIMILAR_TARGET_ITEM)),
        HANDLERS, eyes="uia"))

    assert "".join(typer.chars) == "edge" + url
    for key in ("ctrl+l", "enter"):
        assert key in pressed.keys
    assert events[-1].type == "ScenarioCompleted"
    steps = [event.payload.get("step") for event in events
             if event.type == "PlanStepStarted"]
    assert steps == ["launch", "new_tab", "focus_address_bar", "type_url",
                    "press_enter", "wait_render", "click_target",
                    "wait_result", "verify_result", "show_result", "close_tab"]
    assert "TextClicked" not in [event.type for event in events]


def test_parser_accepts_new_scenarios_and_item():
    from neuro.__main__ import _build_parser

    parser = _build_parser()
    args = parser.parse_args(
        ["--scenario", "browser_many_similar", "--item", "5"])
    assert args.scenario == "browser_many_similar" and args.item == 5
    assert parser.parse_args(["--scenario", "browser_slow"]).item is None


# ── Вежливость с вкладками: работа в своей вкладке, ctrl+w — только по
# свидетельству экрана (живой кейс 2026-11-23: тестовая ссылка печаталась
# поверх страницы человека) ──

_EDGE_WINDOW = {"title_words": ["edge"], "processes": ["msedge.exe"]}


def _ocr_words(text: str) -> list[dict]:
    """Окно так, как его читает OCR, когда на экране виден этот текст."""
    return [{"text": word, "bbox": [10, 10, 190, 60]} for word in text.split()]


def _phases(events: list) -> list[tuple]:
    return [(e.payload["step"], e.payload["phase"]) for e in events
            if e.type == "ScenarioStep"]


def _live_reading(monkeypatch, words, *, hwnd=42, focus_ok=True,
                  policy=BROWSER_POLICY):
    """Живой контекст с подменённым чтением экрана. Возвращает
    (hc, log, pressed, events); log — что и в каком порядке происходило:
    'focus' (поднять окно), 'read' (OCR окна), 'key:…' (нажатие)."""
    import win32gui
    from PIL import Image

    import neuro.body.visual_locator as vl
    from neuro.cognition.handlers import HandlerContext

    pressed = FakePresser()
    events: list = []
    ctx = _ctx(FakeTyper(), pressed, events, policy=policy)
    log: list = []

    async def fake_focus(ctx, title_words, processes):
        log.append("focus")
        return focus_ok

    def fake_read(executable, image):
        log.append("read")
        if isinstance(words, Exception):
            raise words
        return words

    press = pressed.__call__

    def logging_press(key):
        log.append(f"key:{key}")
        press(key)

    ctx.body.keyboard._key_presser = logging_press
    monkeypatch.setattr(vl, "_read_words", fake_read)
    monkeypatch.setattr(vl, "_capture_window",
                        lambda rect: Image.new("RGB", (400, 200), "white"))
    monkeypatch.setattr(vl, "_find_tesseract", lambda: "unused")
    monkeypatch.setattr(win32gui, "GetWindowRect",
                        lambda _: (0, 0, 400, 200))
    monkeypatch.setattr(
        "neuro.scenarios.calculator._find_existing_window", lambda *a: hwnd)
    monkeypatch.setattr(
        "neuro.scenarios.calculator._ensure_app_focus", fake_focus)
    hc = HandlerContext(ctx=ctx, eyes="uia", live=True)
    return hc, log, pressed, events


def _close_tab_step():
    from neuro.cognition.plan import Step

    return Step(id="close_tab", kind="press_key",
                params={"key": "ctrl+w", "verify": False,
                        "window": _EDGE_WINDOW,
                        "only_if_text": "Result 90210"})


def test_close_own_tab_presses_only_while_the_result_is_on_screen(monkeypatch):
    """Живой обработчик: результат виден — ctrl+w нажат ровно один раз.
    Окно поднято до чтения (кадр без помех) и ещё раз вплотную перед
    нажатием: чтение шло секунду-другую, фокус мог уйти."""
    from neuro.cognition.handlers import h_press_key

    hc, log, pressed, events = _live_reading(
        monkeypatch, _ocr_words("Result 90210"))

    asyncio.run(h_press_key(hc, _close_tab_step()))

    assert pressed.keys == ["ctrl+w"]
    assert _phases(events) == [("close_tab", "start"), ("close_tab", "done")]
    assert log == ["focus", "read", "focus", "key:ctrl+w"]


def test_close_own_tab_leaves_another_page_alone(monkeypatch):
    """На экране другая страница (человек переключил вкладку) — клавиша
    не нажата, шаг пропущен, план не упал. Прежде чем уступить — вторая
    попытка чтения: OCR ненадёжен."""
    from neuro.cognition.handlers import h_press_key

    hc, log, pressed, events = _live_reading(
        monkeypatch, _ocr_words("Wildberries cart 12 items"))

    asyncio.run(h_press_key(hc, _close_tab_step()))

    assert pressed.keys == []
    assert _phases(events) == [
        ("close_tab", "start"), ("close_tab", "skipped")]
    assert log == ["focus", "read", "focus", "read"]


def test_close_own_tab_yields_when_the_window_is_gone_or_unreadable(
        monkeypatch):
    """Окно не найдено, OCR упал, окно не поднять, window не задан —
    ни в одном случае ctrl+w не уходит вслепую."""
    from neuro.cognition.handlers import h_press_key
    from neuro.cognition.plan import Step

    cases = (
        (dict(hwnd=None, words=_ocr_words("Result 90210")), ["focus"]),
        (dict(words=RuntimeError("tesseract died")), ["focus", "read"]),
        (dict(focus_ok=False, words=_ocr_words("Result 90210")), ["focus"]),
    )
    for case, expected_log in cases:
        hc, log, pressed, events = _live_reading(monkeypatch, **case)

        asyncio.run(h_press_key(hc, _close_tab_step()))

        assert pressed.keys == []
        assert _phases(events) == [
            ("close_tab", "start"), ("close_tab", "skipped")], case
        assert log == expected_log, case

    hc, log, pressed, events = _live_reading(
        monkeypatch, _ocr_words("Result 90210"))
    asyncio.run(h_press_key(hc, Step(
        id="close_tab", kind="press_key",
        params={"key": "ctrl+w", "verify": False,
                "only_if_text": "Result 90210"})))
    assert pressed.keys == [] and log == []


def test_close_own_tab_treats_a_blocked_key_as_skipped(monkeypatch):
    """Песочница отбила ctrl+w (фокус в чужом приложении) — это skipped,
    а не провал: вежливость не ломает удавшийся план."""
    from neuro.cognition.handlers import h_press_key

    hc, log, pressed, events = _live_reading(
        monkeypatch, _ocr_words("Result 90210"), policy=SandboxPolicy(
            apps=frozenset({"notepad.exe"}),
            mouse=frozenset({"move", "click"}),
            keyboard=frozenset({"type", "press"}),
            screen=frozenset({"capture"}),
            system_keys=frozenset({"win", "cmd"}),
        ))

    asyncio.run(h_press_key(hc, _close_tab_step()))

    assert pressed.keys == []
    assert _phases(events) == [
        ("close_tab", "start"), ("close_tab", "skipped")]
    assert log == ["focus", "read", "focus"]


def test_press_key_raises_the_window_before_a_verified_press(monkeypatch):
    """ctrl+t (своя вкладка) — проверенное нажатие: окно браузера
    поднимается до него. Не поднять — план падает здесь, а не печатает
    ссылку в непонятно какое окно."""
    from neuro.cognition.handlers import h_press_key
    from neuro.cognition.plan import Step
    from neuro.scenarios.base import ScenarioError

    hc, log, pressed, events = _live_reading(monkeypatch, [], focus_ok=False)

    with pytest.raises(ScenarioError,
                       match="new_tab: cannot focus app window"):
        asyncio.run(h_press_key(hc, Step(
            id="new_tab", kind="press_key",
            params={"key": "ctrl+t", "window": _EDGE_WINDOW})))
    assert pressed.keys == [] and log == ["focus"]


class _StillScreen(FakeScreen):
    """Экран, который не меняется: нажатие ушло мимо приложения."""

    def latest_pil(self):
        from PIL import Image

        return Image.new("RGB", self.size, (90, 90, 90))


def test_press_key_fails_when_the_screen_never_changes():
    """Живой случай: ctrl+t потерялся (фокус в другом окне). Экран не
    изменился — один повтор и провал шага. Без проверки плана через два
    шага печатал бы ссылку в активную вкладку человека."""
    from neuro.cognition.handlers import HandlerContext, h_press_key
    from neuro.cognition.plan import Step
    from neuro.scenarios.base import ScenarioError

    step = Step(id="new_tab", kind="press_key", params={"key": "ctrl+t"},
                expectation={"timeout_s": 0.1})
    for screen, fails in ((FakeScreen(), False), (_StillScreen(), True)):
        events: list = []
        pressed = FakePresser()
        ctx = _ctx(FakeTyper(), pressed, events, screen=screen)
        hc = HandlerContext(ctx=ctx, eyes="uia", live=False)

        if fails:
            with pytest.raises(ScenarioError,
                               match="new_tab: no_change after retry"):
                asyncio.run(h_press_key(hc, step))
            assert pressed.keys == ["ctrl+t", "ctrl+t"]
            assert _phases(events) == [("new_tab", "start"),
                                       ("new_tab", "retry")]
        else:
            asyncio.run(h_press_key(hc, step))
            assert pressed.keys == ["ctrl+t"]
            assert _phases(events) == [("new_tab", "start"),
                                       ("new_tab", "done")]


@pytest.mark.parametrize("build", BROWSER_PLAN_BUILDERS)
def test_browser_plans_work_in_their_own_tab(build):
    """Любая браузерная задача: сначала своя вкладка (ctrl+t, с проверкой
    по экрану), ссылка печатается только после неё, а в конце —
    единственный в плане ctrl+w, и тот лишь при видимом результате."""
    plan = build("file:///tmp/probe.html")
    ids = [step.id for step in plan.steps]
    by_id = {step.id: step for step in plan.steps}

    new_tab = by_id["new_tab"]
    assert new_tab.kind == "press_key" and new_tab.params["key"] == "ctrl+t"
    assert new_tab.params.get("verify", True) is not False
    assert (new_tab.expectation or {}).get("min_changed", 0.001) <= 0.005
    assert new_tab.params["window"] == by_id["type_url"].params["window"]
    assert ids.index("new_tab") == ids.index("focus_address_bar") - 1
    assert ids.index("focus_address_bar") == ids.index("type_url") - 1
    # до своей вкладки — только запуск/фокус приложения
    assert all(step.kind == "launch_or_focus"
               for step in plan.steps[:ids.index("new_tab")])

    last_verify = [s for s in plan.steps
                   if s.kind == "verify_text_visible"][-1]
    assert ids[ids.index(last_verify.id):] == [
        last_verify.id, "show_result", "close_tab",
        *[s.id for s in plan.steps if s.recovery_only],
    ]
    show, close = by_id["show_result"], by_id["close_tab"]
    assert show.kind == "wait" and 0 < show.params["seconds"] <= 1.5
    assert close.kind == "press_key" and close.params["key"] == "ctrl+w"
    assert close.params["verify"] is False
    assert close.params["only_if_text"] == last_verify.params["text"]
    assert close.params["window"] == by_id["type_url"].params["window"]
    assert [s.id for s in plan.steps
            if s.kind == "press_key" and s.params["key"] == "ctrl+w"] == [
        "close_tab"]


def test_browser_tabs_plan_closes_only_its_own_tabs():
    """Вежливость с вкладками: две свои вкладки, возврат на первую,
    закрытие обеих — и только своих. Чужая вкладка только читается."""
    plan = browser_tabs_plan(
        "file:///tmp/tabs-work.html", TABS_WORK_TEXT,
        "file:///tmp/tabs-other.html", TABS_OTHER_TEXT)
    assert plan.name == "browser_tabs"
    ids = [step.id for step in plan.steps]
    assert ids == [
        "launch",
        "new_tab", "focus_address_bar", "type_url", "press_enter",
        "wait_render", "verify_page",
        "new_tab_2", "focus_address_bar_2", "type_url_2", "press_enter_2",
        "wait_render_2", "verify_page_2",
        "back_to_work_tab", "show_result", "close_tab", "wait_tab_return",
        "verify_other_intact", "show_result_2", "close_tab_2",
        "refocus", "clear_bar",
    ]
    assert {step.kind for step in plan.steps} <= set(HANDLERS)
    by_id = {step.id: step for step in plan.steps}

    back = by_id["back_to_work_tab"]
    assert back.params["key"] == "ctrl+shift+tab" and "window" in back.params
    assert back.expectation["min_changed"] >= 0.02
    # закрытие — по свидетельству своей же проверки, и раньше, чем чтение
    # чужой страницы
    assert (ids.index("close_tab") < ids.index("verify_other_intact")
            < ids.index("close_tab_2"))
    for close_id, verify_id in (("close_tab", "verify_page"),
                                ("close_tab_2", "verify_other_intact")):
        close, verify = by_id[close_id], by_id[verify_id]
        assert (close.params["key"] == "ctrl+w"
                and close.params["verify"] is False)
        assert close.params["only_if_text"] == verify.params["text"]
        assert close.params["window"] == by_id["type_url"].params["window"]
    assert [s.id for s in plan.steps
            if s.kind == "press_key" and s.params["key"] == "ctrl+w"] == [
        "close_tab", "close_tab_2"]
    # каждая ссылка печатается в только что открытой своей вкладке
    for tab_id, url_id in (("new_tab", "type_url"),
                           ("new_tab_2", "type_url_2")):
        assert ids[ids.index(tab_id):ids.index(url_id)] == [
            tab_id, "focus_address_bar" + tab_id[len("new_tab"):]]
    # после закрытия первой своей вкладки повтор — только OCR, без ссылок
    assert list(by_id["verify_other_intact"].recovery) == ["refocus"]
    second = by_id["verify_page_2"].recovery
    assert "type_url_2" in second and "type_url" not in second


def test_browser_tabs_headless_opens_and_types_both_pages(monkeypatch):
    """Headless: обе страницы открыты в своих вкладках, возврат на одну
    вкладку влево, ни одного ctrl+w — и ScenarioCompleted. Чтение экрана
    и закрытие вкладок — live-only, молча."""

    async def no_sleep(seconds, *args, **kwargs):
        pass

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    work = "file:///D:/tmp/tabs-work.html"
    other = "file:///D:/tmp/tabs-other.html"

    asyncio.run(run_plan(
        _ctx(typer, pressed, events),
        browser_tabs_plan(work, TABS_WORK_TEXT, other, TABS_OTHER_TEXT),
        HANDLERS, eyes="uia"))

    assert "".join(typer.chars) == "edge" + work + other
    assert pressed.keys.count("ctrl+t") == 2
    assert pressed.keys.count("ctrl+shift+tab") == 1
    assert "ctrl+w" not in pressed.keys
    assert events[-1].type == "ScenarioCompleted"
    steps = [event.payload.get("step") for event in events
             if event.type == "PlanStepStarted"]
    assert steps == [
        "launch",
        "new_tab", "focus_address_bar", "type_url", "press_enter",
        "wait_render", "verify_page",
        "new_tab_2", "focus_address_bar_2", "type_url_2", "press_enter_2",
        "wait_render_2", "verify_page_2",
        "back_to_work_tab", "show_result", "close_tab", "wait_tab_return",
        "verify_other_intact", "show_result_2", "close_tab_2",
    ]
    assert "TextVerified" not in [event.type for event in events]


def test_tabs_pages_differ_enough_for_the_verifier(tmp_path: Path):
    """Страницы browser_tabs: у каждой свой текст, заголовок вкладки не
    сходит за него, а фоны различаются сильнее, чем порог пиксельного
    verify (tolerance 24 по серому): иначе смена вкладки — «no change»,
    и неидемпотентный ctrl+shift+tab ушёл бы повтором ещё влево."""
    import re

    from neuro.body.verify import Expectation
    from neuro.cognition.handlers import _missing_words, _phrase_in_joined

    work, other = write_tabs_pages(tmp_path / "probe", stamp="t")
    pages = [path.read_text(encoding="utf-8") for path in (work, other)]
    texts = (TABS_WORK_TEXT, TABS_OTHER_TEXT)
    for page, mine, alien in ((pages[0], texts[0], texts[1]),
                              (pages[1], texts[1], texts[0])):
        assert mine in page and alien not in page
        title = re.search(r"<title>(.*?)</title>", page).group(1)
        strip = [{"text": word, "bbox": [0, 0, 10, 10]}
                 for word in title.split()]
        assert _missing_words(strip, mine.split())
        assert not _phrase_in_joined(strip, mine)
        # текст обеих страниц — на белой карточке: OCR читает одинаково
        assert "background:#ffffff;color:#111111" in page

    backgrounds = [
        re.search(r"100vh;background:(#[0-9a-f]{6})", page).group(1)
        for page in pages]
    grays = [0.299 * int(bg[1:3], 16) + 0.587 * int(bg[3:5], 16)
             + 0.114 * int(bg[5:7], 16) for bg in backgrounds]
    assert abs(grays[0] - grays[1]) > 4 * Expectation().tolerance


def test_browser_tabs_cli_and_opening_line(monkeypatch):
    """browser_tabs сам пишет обе страницы — --url с ним не совместим
    (main() отказывает до того, как что-либо создаст). Зрителю задача
    объявлена репликой про свою вкладку."""
    import sys

    from neuro.__main__ import _build_parser, main
    from neuro.cognition.thoughts import thought_for

    parser = _build_parser()
    assert parser.parse_args(["--scenario", "browser_tabs"]).scenario \
        == "browser_tabs"
    monkeypatch.setattr(sys, "argv", [
        "neuro", "--scenario", "browser_tabs", "--url", "file:///x.html"])
    with pytest.raises(SystemExit):
        main()
    assert thought_for("PlanStarted", {"plan": "browser_tabs"}) \
        == "Открою свою вкладку — чужие не трогаю"


# ── find: нужное место на длинной странице ──

_FIND_SCREENS = (
    "Chapter 1 The field starts quiet",
    "Chapter 2 Two stones mark the turn",
    "Chapter 3 The map ends at the river",
    "Chapter 4 hidden grove 4726 Past the river",
    "Chapter 5 The trees give way to a meadow",
    "Chapter 6 Nothing follows",
)


def _window_words(page_text: str, *, tab_title: str = "Neuro field guide",
                  address: str | None = "file:///D:/find.html") -> list[dict]:
    """Окно так, как его читает OCR: заголовок вкладки, адресная строка,
    ниже — слова страницы. У каждого слова своё место: хром стоит на
    месте, слова страницы при листании уезжают — у разных экранов
    разные места, у одинакового текста всегда одно и то же (страница
    стоит — экран тот же)."""
    import zlib

    shift = 40 * (zlib.crc32(page_text.encode()) % 10_000)
    words = [
        {"text": word, "bbox": [10 + 90 * n, 0, 90 + 90 * n, 30]}
        for n, word in enumerate(tab_title.split())]
    if address:
        words.append({"text": address, "bbox": [10, 40, 400, 70]})
    words += [
        {"text": word,
         "bbox": [10, 100 + 40 * n + shift, 190, 130 + 40 * n + shift]}
        for n, word in enumerate(page_text.split())]
    return words


def _live_flipping(monkeypatch, screens, **kwargs):
    """Как _live_reading, но каждый взгляд читает следующий экран из
    screens; когда они кончились, повторяется последний — страница
    стоит на месте (низ)."""
    import neuro.body.visual_locator as vl

    hc, log, pressed, events = _live_reading(
        monkeypatch, screens[-1], **kwargs)
    queue = list(screens)

    def next_screen(executable, image):
        log.append("read")
        return queue.pop(0) if len(queue) > 1 else queue[0]

    monkeypatch.setattr(vl, "_read_words", next_screen)
    return hc, log, pressed, events


def _find_step(**params):
    from neuro.cognition.plan import Step

    return Step(id="find_place", kind="scroll_to_text",
                params={"text": FIND_TARGET, "window": _EDGE_WINDOW,
                        "settle": 0, **params})


def test_find_page_buries_the_phrase_in_chapter_four(tmp_path: Path):
    """Фраза — в четвёртой главе из шести: ниже первого экрана и не в
    конце страницы. Вариант --without-target — без неё вовсе."""
    page = write_find_page(tmp_path / "probe").read_text(encoding="utf-8")
    assert FIND_TITLE in page and page.count("<section") == 6
    assert page.count(FIND_TARGET) == 1
    headings = [page.index(f"Chapter {n}</h2>") for n in range(1, 7)]
    assert headings[FIND_TARGET_CHAPTER - 1] < page.index(FIND_TARGET) \
        < headings[FIND_TARGET_CHAPTER]
    assert path_has_no_network(page)

    bare = write_find_page(
        tmp_path / "bare", include_target=False).read_text(encoding="utf-8")
    assert FIND_TARGET not in bare
    assert all(note in bare for note in FIND_NOTES)


def test_find_page_highlights_the_phrase_without_a_frame(tmp_path: Path):
    """Урок живого прогона 2026-11-24: фраза стояла в рамке 4 px, она
    долистала до неё — и не увидела. Tesseract (psm 11) не читает текст
    внутри замкнутой рамки, даже 2 px. Теперь фраза на жёлтой подложке
    без рамки: так её глаза читают её с уверенностью 96–97."""
    page = write_find_page(tmp_path).read_text(encoding="utf-8")
    before = page.split(FIND_TARGET + "</p>")[0]
    rules = before.rsplit('<p style="', 1)[1].split(";")
    assert "background:#fff3c4" in rules
    assert [rule for rule in rules if rule.startswith("border")] == [
        "border-radius:10px"]
    assert "solid" not in page


def test_browser_find_plan_searches_with_one_new_step_kind():
    """Тринадцатая задача: новый вид шага — только scroll_to_text
    (листать до фразы), остальные шаги прежние. У поиска одна попытка и
    нет recovery: повтор начинался бы с низа страницы, где взгляд и
    остановился. Проверка после находки умеет продолжить поиск. Каталог
    шагов знает новый вид и тот же предел листаний."""
    from neuro.cognition.handlers import SCROLL_MAX_PAGES
    from neuro.cognition.llm_planner import STEP_PARAM_SCHEMAS

    plan = browser_find_plan("file:///tmp/find.html", FIND_TARGET)
    assert plan.name == "browser_find"
    assert [step.id for step in plan.steps] == [
        "launch", "new_tab", "focus_address_bar", "type_url", "press_enter",
        "wait_render", "find_place", "verify_place", "show_result",
        "close_tab", "refocus", "clear_bar",
    ]
    assert {step.kind for step in plan.steps} == {
        "launch_or_focus", "press_key", "type_text", "wait",
        "scroll_to_text", "verify_text_visible", "focus_window",
    } <= set(HANDLERS)
    by_id = {step.id: step for step in plan.steps}
    find, verify = by_id["find_place"], by_id["verify_place"]
    assert find.kind == "scroll_to_text"
    assert find.params["text"] == FIND_TARGET
    assert find.params["expect_words"] == FIND_TARGET.split()
    assert find.params["window"] == by_id["type_url"].params["window"]
    assert find.params["max_pages"] == SCROLL_MAX_PAGES
    assert find.max_retries == 1 and find.recovery == ()
    assert verify.kind == "verify_text_visible"
    assert verify.params["text"] == find.params["text"]
    assert verify.recovery == ("refocus", "find_place")
    assert {s.id for s in plan.steps if s.recovery_only} == {
        "refocus", "clear_bar"}
    assert STEP_PARAM_SCHEMAS["scroll_to_text"].model_fields[
        "max_pages"].default == SCROLL_MAX_PAGES


def test_browser_find_headless_pages_nothing_and_completes():
    """Headless: scroll_to_text — live-only гвардия; PageDown не нажат
    ни разу, план доходит до ScenarioCompleted."""
    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []
    url = "file:///D:/tmp/neuro%20find.html"

    asyncio.run(run_plan(
        _ctx(typer, pressed, events),
        browser_find_plan(url, FIND_TARGET), HANDLERS, eyes="uia"))

    assert "".join(typer.chars) == "edge" + url
    assert "pagedown" not in pressed.keys
    assert events[-1].type == "ScenarioCompleted"
    steps = [event.payload.get("step") for event in events
             if event.type == "PlanStepStarted"]
    assert steps == ["launch", "new_tab", "focus_address_bar", "type_url",
                     "press_enter", "wait_render", "find_place",
                     "verify_place", "show_result", "close_tab"]
    assert "TextVerified" not in [event.type for event in events]


@pytest.mark.parametrize("screens, flips", [
    (["hidden grove 4726 The field starts quiet"], 0),
    (list(_FIND_SCREENS[:4]), 3),
], ids=["first-screen", "fourth-screen"])
def test_scroll_to_text_pages_exactly_until_the_phrase(
        monkeypatch, screens, flips):
    """Каждое листание — только после взгляда, который фразы не увидел:
    на первом экране — ни одного нажатия, на четвёртом — ровно три.
    Найдя, дальше не листает."""
    from neuro.cognition.handlers import h_scroll_to_text

    hc, log, pressed, events = _live_flipping(
        monkeypatch, [_window_words(text) for text in screens])

    asyncio.run(h_scroll_to_text(hc, _find_step()))

    assert pressed.keys == ["pagedown"] * flips
    assert log == (["focus", "read", "focus", "key:pagedown"] * flips
                   + ["focus", "read"])
    assert _phases(events) == [
        ("find_place", "start"), ("find_place", "done")]


def test_scroll_to_text_reads_the_page_not_the_tab_title(monkeypatch):
    """Заголовок вкладки повторяет искомые слова (у Википедии заголовок
    статьи — он же название вкладки). Это не «нашла»: фраза ищется
    ниже адресной строки, на самой странице."""
    from neuro.cognition.handlers import h_scroll_to_text

    decoy = _window_words("Chapter 1 The field starts quiet",
                          tab_title="hidden grove 4726 guide")
    place = _window_words("Chapter 4 hidden grove 4726 Past the river")
    hc, log, pressed, events = _live_flipping(monkeypatch, [decoy, place])

    asyncio.run(h_scroll_to_text(hc, _find_step()))

    assert pressed.keys == ["pagedown"]
    assert _phases(events) == [
        ("find_place", "start"), ("find_place", "done")]


def test_scroll_to_text_fails_honestly_when_the_page_has_no_phrase(
        monkeypatch, tmp_path: Path):
    """Фразы нет нигде: она долистывает до конца и останавливается, как
    только экран перестал меняться, — без лишних листаний. Отказ
    называет число листаний и слова страницы (не заголовок вкладки),
    снимок для разбора — в папку шага, не в data/."""
    from neuro.cognition.handlers import h_scroll_to_text
    from neuro.scenarios.base import ScenarioError

    screens = [_window_words(text) for text in _FIND_SCREENS[:3]]
    hc, log, pressed, events = _live_flipping(monkeypatch, screens)

    with pytest.raises(ScenarioError,
                       match="not found after 3 page downs") as caught:
        asyncio.run(h_scroll_to_text(hc, _find_step(debug_dir=str(tmp_path))))

    message = str(caught.value)
    assert "Chapter 3 The map ends at the river" in message
    assert "Neuro field guide" not in message
    assert pressed.keys == ["pagedown"] * 3
    assert log.count("read") == 4
    assert list(tmp_path.glob("scroll_fail_*.png"))
    assert _phases(events) == [("find_place", "start")]


def test_scroll_to_text_failure_leaves_a_line_per_look(monkeypatch,
                                                       tmp_path: Path):
    """Провал листания — с уликами: рядом со снимком текстовый файл, по
    строке на взгляд — что она прочитала на каждом экране. Снимок
    показывает только последний экран, а фраза могла быть пропущена
    раньше (так и вышло 2026-11-24: фраза в рамке)."""
    from neuro.cognition.handlers import h_scroll_to_text
    from neuro.scenarios.base import ScenarioError

    screens = [_window_words(text) for text in _FIND_SCREENS[:3]]
    hc, log, pressed, events = _live_flipping(monkeypatch, screens)

    with pytest.raises(ScenarioError,
                       match="not found after 3 page downs"):
        asyncio.run(h_scroll_to_text(hc, _find_step(debug_dir=str(tmp_path))))

    shot, = tmp_path.glob("scroll_fail_*.png")
    report, = tmp_path.glob("scroll_fail_*.txt")
    assert report.stem == shot.stem
    text = report.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert lines[0] == ("scroll_to_text: 'hidden grove 4726' not found "
                        "after 3 page downs")
    assert [line.split(": ")[0] for line in lines[1:]] == [
        "look 1, after 0 page downs", "look 2, after 1 page downs",
        "look 3, after 2 page downs", "look 4, after 3 page downs"]
    assert lines[1].endswith("Chapter 1 The field starts quiet")
    assert lines[-1].endswith("Chapter 3 The map ends at the river")
    assert "Neuro field guide" not in text


def test_scroll_to_text_failure_quotes_the_page_not_the_tabs(
        monkeypatch, tmp_path: Path):
    """Адрес локальной страницы её глаза читают мусором — адресную
    строку по тексту не узнать, и в отказе живого прогона 2026-11-24
    были названия вкладок человека. Хром браузера при листании стоит на
    месте: такие слова из отказа и из файла взглядов убираются,
    остаются слова страницы."""
    from neuro.cognition.handlers import h_scroll_to_text
    from neuro.scenarios.base import ScenarioError

    tabs = "Дзен главная новостная инфо Neuro field guide 5831"
    screens = [_window_words(
        " ".join(f"Line{n}word{k}" for k in range(30)),
        tab_title=tabs, address=None) for n in (1, 2, 3)]
    hc, log, pressed, events = _live_flipping(monkeypatch, screens)

    with pytest.raises(ScenarioError,
                       match="not found after 3 page downs") as caught:
        asyncio.run(h_scroll_to_text(hc, _find_step(debug_dir=str(tmp_path))))

    message = str(caught.value)
    assert "Line3word0 Line3word1 Line3word2" in message
    assert all(word not in message for word in tabs.split())
    report, = tmp_path.glob("scroll_fail_*.txt")
    text = report.read_text(encoding="utf-8")
    assert text.count("\n") == 5
    assert "Дзен" not in text and "Line1word0" in text


def test_scroll_to_text_gives_up_after_max_pages(monkeypatch):
    """Бесконечная лента: экран каждый раз новый, фразы нет. После
    max_pages листаний она останавливается сама."""
    from neuro.cognition.handlers import h_scroll_to_text
    from neuro.scenarios.base import ScenarioError

    screens = [_window_words(f"Loading more items {n}") for n in range(6)]
    hc, log, pressed, events = _live_flipping(monkeypatch, screens)

    with pytest.raises(ScenarioError, match="not found after 2 page downs"):
        asyncio.run(h_scroll_to_text(hc, _find_step(max_pages=2)))

    assert pressed.keys == ["pagedown"] * 2
    assert log.count("read") == 3


def test_scroll_to_text_treats_a_blocked_key_as_failure(monkeypatch):
    """Песочница не разрешает браузер (фокус в чужом приложении):
    PageDown не нажат, шаг честно провален — молча листать чужое окно
    она не будет."""
    from neuro.cognition.handlers import h_scroll_to_text
    from neuro.scenarios.base import ScenarioError

    hc, log, pressed, events = _live_reading(
        monkeypatch, _window_words("Chapter 1 The field starts quiet"),
        policy=SandboxPolicy(
            apps=frozenset({"notepad.exe"}),
            mouse=frozenset({"move", "click"}),
            keyboard=frozenset({"type", "press"}),
            screen=frozenset({"capture"}),
            system_keys=frozenset({"win", "cmd"}),
        ))

    with pytest.raises(ScenarioError, match="find_place: blocked"):
        asyncio.run(h_scroll_to_text(hc, _find_step()))

    assert pressed.keys == []


def test_scroll_to_text_yields_to_a_priority_event_between_pages(monkeypatch):
    """P0-событие (зритель позвал) проверяется между листаниями: она
    уступает сразу, а не листает страницу до конца."""
    from neuro.cognition.handlers import h_scroll_to_text
    from neuro.scenarios.base import ScenarioPreempted

    hc, log, pressed, events = _live_reading(
        monkeypatch, _window_words("Chapter 1 The field starts quiet"))
    hc.ctx.preemption_check = lambda: True

    with pytest.raises(ScenarioPreempted, match="find_place: preempted"):
        asyncio.run(h_scroll_to_text(hc, _find_step()))

    assert pressed.keys == [] and log == []
    assert _phases(events) == [
        ("find_place", "start"), ("find_place", "preempted")]


def test_browser_find_cli_and_opening_line(monkeypatch):
    """Команда: локальная страница (фраза в четвёртой главе),
    --without-target — без фразы; настоящий сайт — с --url и
    --expect-text (что искать), без фразы не принимается. Зрителю
    задача объявлена репликой про поиск."""
    import sys

    from neuro.__main__ import _build_parser, main
    from neuro.cognition.thoughts import thought_for

    parser = _build_parser()
    assert parser.parse_args(["--scenario", "browser_find"]).scenario \
        == "browser_find"
    assert parser.parse_args(
        ["--scenario", "browser_find", "--without-target"]
    ).without_target is True
    real = parser.parse_args([
        "--scenario", "browser_find", "--url",
        "https://en.wikipedia.org/wiki/Kizuna_AI",
        "--expect-text", "ambassador SoftBank"])
    assert real.url == "https://en.wikipedia.org/wiki/Kizuna_AI"
    assert real.expect_text == "ambassador SoftBank"
    monkeypatch.setattr(sys, "argv", [
        "neuro", "--scenario", "browser_find", "--url", "file:///x.html"])
    with pytest.raises(SystemExit):
        main()

    assert thought_for("PlanStarted", {"plan": "browser_find"}) \
        == "Нужное место где-то на странице. Полистаю"
    assert thought_for("PlanStepStarted", {"kind": "scroll_to_text"}) \
        == "Листаю страницу и ищу"
    assert thought_for("PlanStepFailed", {"kind": "scroll_to_text"},
                       emotion={"frustration": 0.2}) \
        == "Так, где же это место..."


# ── --vision-live: живое окно «глаза Нейро» ──

def test_vision_viewer_stores_last_frame_and_close_disables():
    """Без окна (autostart=False) viewer — просто хранилище последнего
    кадра: show перезаписывает, close() выключает наблюдение навсегда."""
    from PIL import Image

    from neuro.body.viewer import VisionFrame, VisionViewer

    viewer = VisionViewer(autostart=False)
    first = VisionFrame(image=Image.new("RGB", (40, 20), "white"), words=[])
    second = VisionFrame(image=Image.new("RGB", (40, 20), "black"), words=[])
    viewer.show(first)
    viewer.show(second)
    assert viewer.latest() is second
    viewer.close()
    assert viewer.latest() is None
    viewer.show(first)
    assert viewer.latest() is None


def test_locate_label_reports_each_pass():
    """on_pass: каждый проход OCR отдаёт в наблюдателя своё имя, кадр,
    слова В КООРДИНАТАХ ЭТОГО кадра и сдвиг кропа ((0,0) для
    полнокадровых) — оверлей переводит их на экран без пересчётов."""
    from PIL import Image

    from neuro.cognition.handlers import _locate_label

    passes: list[tuple] = []

    def fake_read(executable, image):
        return [{"text": "Activate", "bbox": (20, 20, 120, 60)}]

    image = Image.new("RGB", (800, 600), "white")
    rect = type("R", (), {"x0": 0, "y0": 0, "x1": 800, "y1": 600})()
    point, pass_name, _ = _locate_label(
        fake_read, "unused", image, rect, "Activate", scales=(1.0,),
        on_pass=lambda img, words, scale, name, offset: passes.append(
            (name, img, words, offset)))
    assert point is not None
    assert pass_name == "inkotsu@1.0"
    assert passes == [("inkotsu@1.0", image,
                       [{"text": "Activate", "bbox": (20, 20, 120, 60)}],
                       (0, 0))]


def test_locate_label_regions_report_crop_offset():
    """Плотные кропы отдают свой сдвиг внутри масштабированного кадра —
    без него оверлей нарисовал бы рамки не там."""
    from PIL import Image, ImageDraw

    from neuro.cognition.handlers import _locate_label

    offsets: list[tuple[int, int]] = []

    def fake_read(executable, image):
        if image.width * image.height > 200_000:
            return [{"text": "Заголовок", "bbox": (10, 10, 100, 40)}]
        return [{"text": "Activate", "bbox": (5, 5, 60, 25)}]

    image = Image.new("RGB", (1200, 900), "white")
    ImageDraw.Draw(image).rectangle((60, 500, 260, 560), fill="black")
    rect = type("R", (), {"x0": 0, "y0": 0, "x1": 1200, "y1": 900})()
    _locate_label(
        fake_read, "unused", image, rect, "Activate", scales=(1.0,),
        budget_ms=30_000,
        on_pass=lambda img, words, scale, name, offset:
            offsets.append(offset))
    assert any(off != (0, 0) for off in offsets)


def test_overlay_refused_without_capture_exclusion():
    """ГЕЙТ БЕЗОПАСНОСТИ: на hwnd без поддержки SetWindowDisplayAffinity
    исключение из захватов возвращает False — оверлей обязан
    отключаться, иначе рамки попали бы в зрение Нейро."""
    from neuro.body.viewer import _exclude_from_capture

    assert _exclude_from_capture(0) is False  # несуществующее окно


def test_overlay_frame_store_behaviour():
    """VisionOverlay без окна — то же хранилище кадров, что и viewer."""
    from PIL import Image

    from neuro.body.viewer import VisionFrame, VisionOverlay

    overlay = VisionOverlay(autostart=False)
    frame = VisionFrame(image=Image.new("RGB", (40, 20), "white"),
                        words=[])
    overlay.show(frame)
    assert overlay.latest() is frame
    overlay.close()
    assert overlay.latest() is None


def test_parser_vision_flags_mutually_exclusive():
    from neuro.__main__ import _build_parser

    parser = _build_parser()
    args = parser.parse_args(
        ["--scenario", "browser_popup", "--vision-overlay"])
    assert args.vision_overlay is True
    assert args.vision_live is False
    with pytest.raises(SystemExit):
        parser.parse_args(
            ["--scenario", "browser", "--vision-live", "--vision-overlay"])


def test_run_plan_passes_vision_viewer_to_handlers():
    """run_plan(vision_viewer=...) доезжает до HandlerContext — тот же
    паттерн инъекции, что emotion_engine."""
    from neuro.cognition.plan import Plan, Step

    seen: list = []

    async def probe(hc, step):
        seen.append(hc.vision_viewer)

    plan = Plan(name="vision_probe", goal="carry the viewer to handlers",
                steps=(Step(id="peek", kind="probe"),))
    sentinel = object()
    asyncio.run(run_plan(
        _ctx(FakeTyper(), FakePresser(), []), plan, {"probe": probe},
        eyes="uia", vision_viewer=sentinel))
    assert seen == [sentinel]


def test_parser_accepts_vision_live():
    from neuro.__main__ import _build_parser

    args = _build_parser().parse_args(
        ["--scenario", "browser_popup", "--vision-live"])
    assert args.vision_live is True
    default = _build_parser().parse_args(["--scenario", "browser"])
    assert default.vision_live is False
    assert default.vision_overlay is False


def test_viewer_open_now_waits_for_draw_then_reports():
    """open_now ждёт отрисовки окна ДО старта сценария: готовое окно →
    True, сбой tkinter → False и отключение. Настоящее окно в тестах
    не открывается (_run_tk подменяется)."""
    from neuro.body.viewer import VisionViewer

    ok = VisionViewer()
    ok._run_tk = ok._ready.set  # фейковое «окно нарисовалось»
    assert ok.open_now(timeout_s=2.0) is True
    ok.close()

    bad = VisionViewer()
    bad._run_tk = lambda: (bad._disable(), bad._ready.set())
    assert bad.open_now(timeout_s=2.0) is False
    assert bad.latest() is None

