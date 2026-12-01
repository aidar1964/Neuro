"""Эталонный сценарий — headless, детерминированный."""
from __future__ import annotations

import asyncio
import math

import pytest

from neuro.body.body import Body
from neuro.body.keyboard import Keyboard
from neuro.body.locator import Rect, Target
from neuro.body.mouse import Mouse
from neuro.body.sandbox import Sandbox, SandboxPolicy
from neuro.core.events import Event
from neuro.scenarios import calculator
from neuro.scenarios.base import ScenarioContext, ScenarioError
from tests.contracts.fakes import FakeMouseController, FakeScreen


class FakeTyper:
    def __init__(self):
        self.chars = []
    def __call__(self, char):
        self.chars.append(char)


class FakePresser:
    def __init__(self):
        self.keys = []
    def __call__(self, key):
        self.keys.append(key)


class FakeLocator:
    def __init__(self, rects: dict, text: str):
        self.rects = rects
        self.text = text

    def find(self, target: Target):
        return self.rects.get(target)

    def read_text(self, target: Target):
        return self.text if target is calculator.DISPLAY else None


def _mapper(name: str) -> str:
    return f"Button.{name}"


POLICY = SandboxPolicy(
    apps=frozenset({"calc.exe"}),
    mouse=frozenset({"move", "click"}),
    keyboard=frozenset({"type", "press"}),
    screen=frozenset({"capture"}),
)

EXPECTED = math.cos(math.radians(40))


def _ctx(rects: dict, events: list[Event], text: str | None = None):
    async def emit(event):
        events.append(event)

    return ScenarioContext(
        body=Body(
            screen=FakeScreen(),
            mouse=Mouse(FakeMouseController(start=(0, 0)), seed=1,
                        button_mapper=_mapper),
            keyboard=Keyboard(FakeTyper(), FakePresser(), seed=1),
            sandbox=Sandbox(POLICY, resolver=lambda a: "calc.exe"),
            emit=emit,
        ),
        find=FakeLocator(rects, text or f"Display is {EXPECTED:.15f}"),
        emit=emit,
        name="calculator_test",
    )


FULL_RECTS = {
    calculator.TOGGLE_NAV: Rect(10, 10, 60, 60),
    calculator.SCIENTIFIC: Rect(20, 120, 220, 160),
    calculator.COS: Rect(300, 300, 350, 340),
    calculator.EQUALS: Rect(600, 500, 650, 540),
    calculator.DISPLAY: Rect(400, 100, 700, 160),
}


def test_happy_path():
    events: list[Event] = []
    ctx = _ctx(FULL_RECTS, events)
    result = asyncio.run(calculator.run(ctx))
    assert abs(result - EXPECTED) < 1e-9

    types = [e.type for e in events]
    assert types[0] == "ScenarioStarted"
    assert types[-1] == "ScenarioCompleted"
    mode_event = next(e for e in events if e.type == "VisionModeSelected")
    assert mode_event.payload["target_finder"] == "FakeLocator"
    assert mode_event.payload["uia_required"] is False

    typed = [e.payload["action"]["char"] for e in events
             if e.type == "ActionExecuted"
             and e.payload["action"]["type"] == "key_type"]
    assert "".join(typed) == "калькулятор" + "40"
    assert "ActionBlocked" not in types


def test_safe_automation_fallback():
    rects = dict(FULL_RECTS)
    del rects[calculator.SCIENTIFIC]
    del rects[calculator.TOGGLE_NAV]
    events: list[Event] = []
    ctx = _ctx(rects, events)
    result = asyncio.run(calculator.run(ctx))
    assert abs(result - EXPECTED) < 1e-9
    pressed = [e.payload["action"].get("key") for e in events
               if e.type == "ActionExecuted"
               and e.payload["action"]["type"] == "key_press"]
    assert "alt+2" in pressed
    steps = [e.payload.get("step") for e in events
             if e.type == "ScenarioStep"]
    assert "switch_scientific_fallback" in steps


def test_skips_clear_action_when_display_is_already_zero():
    class ZeroDisplayLocator(FakeLocator):
        def __init__(self):
            super().__init__(dict(FULL_RECTS), f"Display is {EXPECTED:.15f}")
            self.display_reads = 0

        def read_text(self, target):
            if target is calculator.DISPLAY:
                self.display_reads += 1
                if self.display_reads == 3:
                    return "Display is 0"
            return super().read_text(target)

    events: list[Event] = []

    async def emit(event):
        events.append(event)

    ctx = _ctx(FULL_RECTS, events)
    ctx.find = ZeroDisplayLocator()

    result = asyncio.run(calculator.run(ctx))

    assert abs(result - EXPECTED) < 1e-9
    skipped = next(
        event for event in events
        if event.type == "ScenarioStep"
        and event.payload.get("step") == "clear_display"
    )
    assert skipped.payload["phase"] == "skipped"
    assert skipped.payload["reason"] == "display_already_zero"
    assert not any(
        event.type == "ActionExecuted"
        and event.payload.get("action", {}).get("key") == "esc"
        for event in events
    )


def test_fails_on_wrong_result():
    events: list[Event] = []
    ctx = _ctx(FULL_RECTS, events, text="Display is 0.123456789")
    with pytest.raises(ScenarioError, match="wrong result"):
        asyncio.run(calculator.run(ctx))
    assert "ScenarioCompleted" not in [e.type for e in events]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Display is 0,766044443118978", 0.766044443118978),
        ("1 234 567", 1234567.0),
        ("1\u00a0234\u00a0567", 1234567.0),
        ("\u22125", -5.0),
    ],
)
def test_parse_display_handles_ocr_formatting(text, expected):
    assert calculator._parse_display(text) == expected


def test_cos_in_trig_flyout():
    """cos отсутствует на панели и появляется только после открытия
    флайаута «Тригонометрия» (как в живом калькуляторе)."""
    rects = dict(FULL_RECTS)
    rects[calculator.TRIG_MENU] = Rect(30, 250, 180, 290)

    class FlyoutLocator(FakeLocator):
        def __init__(self):
            super().__init__(dict(rects), f"Display is {EXPECTED:.15f}")
            self.cos_lookups = 0

        def find(self, target):
            if target == calculator.COS:
                self.cos_lookups += 1
                if self.cos_lookups == 1:
                    return None  # флайаут закрыт
            return super().find(target)

    events: list[Event] = []

    async def emit(event):
        events.append(event)

    ctx = ScenarioContext(
        body=Body(
            screen=FakeScreen(),
            mouse=Mouse(FakeMouseController(start=(0, 0)), seed=1,
                        button_mapper=_mapper),
            keyboard=Keyboard(FakeTyper(), FakePresser(), seed=1),
            sandbox=Sandbox(POLICY, resolver=lambda a: "calc.exe"),
            emit=emit,
        ),
        find=FlyoutLocator(),
        emit=emit,
        name="calculator_flyout_test",
    )
    result = asyncio.run(calculator.run(ctx))
    assert abs(result - EXPECTED) < 1e-9
    steps = [e.payload.get("step") for e in events
             if e.type == "ScenarioStep"]
    assert "open_trig_menu" in steps
    assert "press_cos" in steps
    assert "switch_scientific_fallback" not in steps


class SporadicDisplayLocator(FakeLocator):
    """DISPLAY-чтения падают на заданных номерах вызовов (нумерация
    только DISPLAY; чтения прочих целей прозрачны) — живой кейс
    2026-11-16: OCR не видит стартовый «0» в оконной геометрии."""

    def __init__(self, fail_calls: set[int]):
        super().__init__(dict(FULL_RECTS), f"Display is {EXPECTED:.15f}")
        self.fail_calls = fail_calls
        self.display_reads = 0

    def read_text_in_foreground(self, target):
        if target is not calculator.DISPLAY:
            return self.read_text(target)
        self.display_reads += 1
        if self.display_reads in self.fail_calls:
            raise RuntimeError(
                "no OCR mode recognized the Calculator display")
        return self.read_text(target)


def _ctx_with(find, events: list[Event]) -> ScenarioContext:
    async def emit(event):
        events.append(event)

    return ScenarioContext(
        body=Body(
            screen=FakeScreen(),
            mouse=Mouse(FakeMouseController(start=(0, 0)), seed=1,
                        button_mapper=_mapper),
            keyboard=Keyboard(FakeTyper(), FakePresser(), seed=1),
            sandbox=Sandbox(POLICY, resolver=lambda a: "calc.exe"),
            emit=emit,
        ),
        find=find,
        emit=emit,
        name="calculator_test",
    )


def test_stability_loop_tolerates_transient_read_errors():
    """Фикс A: неудача чтения на проверке стабильности — не смерть
    сценария: цикл ждёт, сценарий доходит до финала."""
    events: list[Event] = []
    ctx = _ctx_with(SporadicDisplayLocator(fail_calls={1, 2}), events)

    result = asyncio.run(calculator.run(ctx))

    assert abs(result - EXPECTED) < 1e-9
    assert events[-1].type == "ScenarioCompleted"


def test_stability_loop_gives_up_after_failure_series():
    """Стойко нечитаемый дисплей — явный ScenarioError с причиной,
    а не вечное ожидание."""
    events: list[Event] = []
    ctx = _ctx_with(SporadicDisplayLocator(fail_calls=set(range(1, 20))),
                    events)

    with pytest.raises(ScenarioError, match="last read error.*no OCR mode"):
        asyncio.run(calculator.run(ctx))
    assert "ScenarioCompleted" not in [e.type for e in events]


def test_read_failure_on_clear_display_presses_escape():
    """Нечитаемый дисплей перед вводом: Esc безопаснее молчания —
    остаток выражения даёт cos(1°) (диагностировано в Phase 1).
    Сбой на 4-м чтении — это ровно чтение в _clear_display."""
    events: list[Event] = []
    ctx = _ctx_with(SporadicDisplayLocator(fail_calls={1, 4}), events)

    result = asyncio.run(calculator.run(ctx))

    assert abs(result - EXPECTED) < 1e-9
    pressed = [e.payload.get("action", {}).get("key") for e in events
               if e.type == "ActionExecuted"
               and e.payload["action"]["type"] == "key_press"]
    assert "esc" in pressed


class UnitStateHolder:
    """Состояние единицы угла, продвигаемое кликами мыши."""

    def __init__(self, cycle: tuple[str, ...]):
        self.cycle = cycle
        self.index = 0

    def advance(self) -> None:
        self.index = min(self.index + 1, len(self.cycle) - 1)

    @property
    def state(self) -> str:
        return self.cycle[self.index]


class ClickAdvancingController(FakeMouseController):
    def __init__(self, holder: UnitStateHolder, **kwargs):
        super().__init__(**kwargs)
        self.holder = holder

    def press(self, button) -> None:
        super().press(button)
        self.holder.advance()


class AngleUnitLocator(FakeLocator):
    """Видима только АКТИВНАЯ вкладка единицы (инвариант датасета)."""

    is_live = True

    def __init__(self, holder: UnitStateHolder):
        super().__init__(dict(FULL_RECTS), f"Display is {EXPECTED:.15f}")
        # Уже в Scientific: trigButton видим — ветка переключения режима
        # пропускается, и клик по Scientific не двигает состояние единицы.
        self.rects[calculator.TRIG_MENU] = Rect(30, 250, 180, 290)
        self.holder = holder

    def find(self, target):
        visible = {
            "DEG": calculator.DEG_BUTTON,
            "GRAD": calculator.GRAD_BUTTON,
            "RAD": calculator.RAD_BUTTON,
        }[self.holder.state]
        if target is visible:
            return Rect(500, 250, 560, 280)
        return super().find(target)


def _ctx_live(find, events: list[Event],
              holder: UnitStateHolder) -> ScenarioContext:
    async def emit(event):
        events.append(event)

    return ScenarioContext(
        body=Body(
            screen=FakeScreen(),
            mouse=Mouse(ClickAdvancingController(holder, start=(0, 0)),
                        seed=1, button_mapper=_mapper),
            keyboard=Keyboard(FakeTyper(), FakePresser(), seed=1),
            sandbox=Sandbox(POLICY, resolver=lambda a: "calc.exe"),
            emit=emit,
        ),
        find=find,
        emit=emit,
        name="calculator_test",
    )


def _patch_live_guards(monkeypatch):
    """Live-фикстуры вне Windows: фокус всегда успешен, открытых окон нет
    (иначе headless-тест найдёт НАСТОЯЩИЙ калькулятор на столе)."""
    async def _focused(ctx):
        return True

    monkeypatch.setattr(calculator, "_ensure_calculator_focus", _focused)
    monkeypatch.setattr(calculator, "_find_existing_calculator", lambda: None)


def test_calculator_title_matches_whole_word_only():
    """Существующее окно ищется по целому слову: заголовок VS Code с
    «calculator.py» — не калькулятор (кейс дампа 2026-11-16)."""
    assert calculator._calculator_title_match("Калькулятор")
    assert calculator._calculator_title_match("My Calculator")
    assert calculator._calculator_title_match("Калькулятор — Блокнот")
    assert not calculator._calculator_title_match(
        "calculator.py - neuro - Visual Studio Code")
    assert not calculator._calculator_title_match("Калькуляторы Windows")
    assert not calculator._calculator_title_match("")


def test_clamp_rect_moves_offscreen_window_onto_monitor():
    """Кейс 2026-11-18 (матрица №3): окно свисало за левый край на
    ~164px — кламп захвата терял левую полосу UI (Тригонометрия/DEG
    «не найдены»). Окно целиком сдвигается на монитор."""
    rect, changed = calculator._clamp_rect_to_monitor(
        (-164, 111, 966, 787), (0, 0, 1920, 1080))
    assert changed
    assert rect == (0, 111, 1130, 787)


def test_clamp_rect_keeps_onscreen_window_untouched():
    rect, changed = calculator._clamp_rect_to_monitor(
        (638, 112, 1774, 788), (0, 0, 1920, 1080))
    assert not changed
    assert rect == (638, 112, 1774, 788)


def test_clamp_rect_leaves_oversized_window_alone():
    rect, changed = calculator._clamp_rect_to_monitor(
        (-500, 0, 2500, 1100), (0, 0, 1920, 1080))
    assert not changed
    assert rect == (-500, 0, 2500, 1100)


def test_is_calculator_window_requires_title_and_process():
    """Кейс 2026-11-18: окно VS Code с «calculator» в заголовке получило
    фокус и 8 блокировок кликов (code.exe). Заголовок и процесс —
    совместно; ApplicationFrameHost валиден только с калькуляторным
    заголовком."""
    assert calculator._is_calculator_window("Калькулятор",
                                            "CalculatorApp.exe")
    assert calculator._is_calculator_window("Калькулятор",
                                            "ApplicationFrameHost.exe")
    assert not calculator._is_calculator_window(
        "test_scenario_calculator.py - neuro - Visual Studio Code",
        "Code.exe")
    assert not calculator._is_calculator_window(
        "Параметры", "ApplicationFrameHost.exe")
    assert not calculator._is_calculator_window("Калькулятор", "code.exe")


def test_existing_window_is_used_instead_of_launch(monkeypatch):
    """Жалоба 2026-11-18: при открытом калькуляторе сценарий открывал
    НОВЫЙ экземпляр через Win Search (у нового экземпляра DEG —
    предустановка единицы терялась). Приготовленное окно теперь
    фокусируется, поисковый путь пропускается целиком."""
    monkeypatch.setattr(
        calculator, "_find_existing_calculator", lambda: 4242)

    async def _focus(ctx, hwnd):
        assert hwnd == 4242
        return True

    monkeypatch.setattr(calculator, "_focus_window", _focus)

    holder = UnitStateHolder(("DEG",))
    events: list[Event] = []
    ctx = _ctx_live(AngleUnitLocator(holder), events, holder)

    result = asyncio.run(calculator.run(ctx))

    assert abs(result - EXPECTED) < 1e-9
    assert events[-1].type == "ScenarioCompleted"
    steps = [e.payload.get("step") for e in events
             if e.type == "ScenarioStep"]
    assert "open_search" not in steps
    assert "type_query" not in steps
    assert "launch_calculator" not in steps
    focused = [e for e in events if e.type == "ExistingWindowFocused"]
    assert focused and focused[0].payload["hwnd"] == 4242


def test_angle_unit_rad_cycles_back_to_deg(monkeypatch):
    """RAD ломает финальную математику — сценарий кликает видимую
    вкладку до DEG (RAD→GRAD→DEG), перечитывая состояние."""
    _patch_live_guards(monkeypatch)
    holder = UnitStateHolder(("RAD", "GRAD", "DEG"))
    events: list[Event] = []
    ctx = _ctx_live(AngleUnitLocator(holder), events, holder)

    result = asyncio.run(calculator.run(ctx))

    assert abs(result - EXPECTED) < 1e-9
    assert events[-1].type == "ScenarioCompleted"
    traces = [e.payload.get("name") for e in events
              if e.type == "AngleUnitTrace"]
    assert traces == ["RAD", "GRAD", "DEG"]
    steps = [e.payload.get("step") for e in events
             if e.type == "ScenarioStep"]
    assert "reset_angle_unit" in steps


def test_angle_unit_stuck_in_rad_fails_explicitly(monkeypatch):
    """Клик не выводит из RAD (семантика иная, чем ожидалось) — явный
    ScenarioError с последним состоянием, а не мусор в финале."""
    _patch_live_guards(monkeypatch)
    holder = UnitStateHolder(("RAD",))
    events: list[Event] = []
    ctx = _ctx_live(AngleUnitLocator(holder), events, holder)

    with pytest.raises(ScenarioError, match="did not reach DEG.*RAD"):
        asyncio.run(calculator.run(ctx))
    assert "ScenarioCompleted" not in [e.type for e in events]

def test_frame_host_requires_calculator_prefix():
    """Кейс 2026-11-18: ApplicationFrameHost-призрак (зависший фрейм
    закрытого UWP) с заголовком «Калькулятор» и окно чата с тем же
    словом получали фокус. Хост валиден только с заголовком,
    начинающимся с «Калькулятор»."""
    assert calculator._is_calculator_window(
        "Калькулятор", "ApplicationFrameHost.exe")
    assert not calculator._is_calculator_window(
        "ЖОПА и еще 1 страница — Калькулятор", "ApplicationFrameHost.exe")
    assert not calculator._is_calculator_window(
        "Параметры", "ApplicationFrameHost.exe")
