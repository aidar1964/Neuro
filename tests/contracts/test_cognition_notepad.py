"""Contract tests: задача «Блокнот» — вторая задача планера (Phase 3 и.2)."""
from __future__ import annotations

import asyncio

from neuro.body.body import Body
from neuro.body.keyboard import Keyboard
from neuro.body.mouse import Mouse
from neuro.body.sandbox import Sandbox, SandboxPolicy
from neuro.cognition.handlers import (
    HANDLERS,
    _text_present,
    notepad_note_plan,
    notepad_plan,
)
from neuro.cognition.runner import run_plan
from neuro.scenarios.base import ScenarioContext
from tests.contracts.fakes import FakeMouseController, FakeScreen
from tests.contracts.test_scenario_calculator import (
    FakeLocator,
    FakePresser,
    FakeTyper,
    _mapper,
)

POLICY = SandboxPolicy(
    apps=frozenset({"notepad.exe", "searchhost.exe"}),
    mouse=frozenset({"move", "click"}),
    keyboard=frozenset({"type", "press"}),
    screen=frozenset({"capture"}),
)


def _ctx(typer: FakeTyper, events: list) -> ScenarioContext:
    async def emit(event):
        events.append(event)

    from tests.contracts.test_scenario_calculator import FakeLocator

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
        name="notepad_test",
    )


def test_notepad_plan_headless_types_and_completes():
    """Общность планера: тот же executor, другой чек-лист. Headless:
    verify_text молчит (гвардия), клавиатура записала всё."""
    typer = FakeTyper()
    events: list = []
    ctx = _ctx(typer, events)

    result = asyncio.run(
        run_plan(ctx, notepad_plan(), HANDLERS, eyes="uia"))

    assert "".join(typer.chars) == "блокнотПривет,Neuro!"
    assert events[-1].type == "ScenarioCompleted"
    steps = [e.payload.get("step") for e in events
             if e.type == "PlanStepStarted"]
    assert steps == ["launch", "type_0", "type_1", "verify_text"]
    # headless-гвардия: OCR-проверка текста не выполняется
    assert "TextVerified" not in [e.type for e in events]


def test_notepad_plan_search_query_from_params():
    """Поисковый запрос берётся из параметров шага (блокнот), а не
    захардкожен — обобщение launch_or_focus."""
    typer = FakeTyper()
    events: list = []
    ctx = _ctx(typer, events)

    asyncio.run(run_plan(ctx, notepad_plan(), HANDLERS, eyes="uia"))

    typed = "".join(typer.chars)
    assert typed.startswith("блокнот")


def test_title_matches_words_generic():
    from neuro.scenarios.calculator import _title_matches_words

    assert _title_matches_words("Безымянный — Блокнот", ("блокнот", "notepad"))
    assert _title_matches_words("*Безымянный - Notepad",
                                ("блокнот", "notepad"))
    assert not _title_matches_words("блокнотик", ("блокнот",))
    assert not _title_matches_words("ЖОПА и еще 1 страница — Edge",
                                    ("блокнот", "notepad"))


def test_process_matches_casefold():
    from neuro.scenarios.calculator import _process_matches

    assert _process_matches("Notepad.EXE", ("notepad.exe",))
    assert not _process_matches("Code.exe", ("notepad.exe",))


def test_text_present_ignores_spaces_and_case():
    words = [{"text": word} for word in ("Привет,", "Neuro!")]
    assert _text_present(words, "привет, neuro!")
    assert not _text_present(words, "пока")


def test_missing_words_reports_only_absent_ones():
    from neuro.cognition.handlers import _missing_words

    words = [{"text": w} for w in ("Привет,", "Neuro!")]
    missing = _missing_words(words, ["Привет,", "Neuro!"])
    assert missing == []
    missing = _missing_words(words, ["Привет,", "Пока!"])
    assert missing == ["Пока!"]
    # хвостовая пунктуация остаётся на слове OCR
    missing = _missing_words([{"text": "привет,"}], ["Привет,"])
    assert missing == []


def test_word_visible_tolerates_ocr_letter_slips():
    """Живой кейс 2026-11-18 (прогон 4461): OCR мелкого текста читал
    «Привет,» как «Привех,» и «Neuro!» как «Менсо!». Нечёткий порог
    0.72: одна-две буквы мимо — то же слово; совсем другое — не оно."""
    from neuro.cognition.handlers import _word_visible

    assert _word_visible([{"text": "Привех,"}], "Привет,")
    assert _word_visible([{"text": "Npuro!"}], "Neuro!")
    assert not _word_visible([{"text": "Менсо!"}], "Neuro!")
    assert not _word_visible([{"text": "87222111345052"}], "Привет,")


def test_calculator_expression_plan_judges_six():
    """Вторая вариация той же программы: другая цель -> другой план и
    другой судья (2+2*2 = 6). Headless-дисплей читает «Display is 6»."""
    import math

    from neuro.cognition.runner import run_plan
    from tests.contracts.test_scenario_calculator import (
        FULL_RECTS,
        _ctx_with,
    )

    events: list = []
    ctx = _ctx_with(FakeLocator(dict(FULL_RECTS), "Display is 6"), events)

    from neuro.cognition.handlers import calculator_expression_plan
    result = asyncio.run(run_plan(
        ctx, calculator_expression_plan(), HANDLERS, eyes="uia"))

    assert result == 6.0
    assert events[-1].type == "ScenarioCompleted"
    completed = events[-1].payload
    assert completed["expected"] == 6.0
    assert math.isclose(completed["result"], 6.0)


def test_notepad_note_clears_old_content_before_typing():
    """Замена текста: ctrl+a -> delete ДО набора свежей заметки.
    (Раньше очистка была только планом Б — заметка дописывалась
    в кучу старого мусора, кейс скриншота 2026-11-18.)"""
    typer = FakeTyper()
    pressed = FakePresser()
    events: list = []

    async def emit(event):
        events.append(event)

    from neuro.body.keyboard import Keyboard
    from neuro.body.mouse import Mouse
    from neuro.body.sandbox import Sandbox
    from tests.contracts.fakes import FakeMouseController
    from tests.contracts.test_scenario_calculator import _mapper

    ctx = ScenarioContext(
        body=Body(
            screen=FakeScreen(),
            mouse=Mouse(FakeMouseController(start=(0, 0)), seed=1,
                        button_mapper=_mapper),
            keyboard=Keyboard(typer, pressed, seed=1),
            sandbox=Sandbox(POLICY, resolver=lambda a: "notepad.exe"),
            emit=emit,
        ),
        find=FakeLocator({}, ""),
        emit=emit,
        name="notepad_note_test",
    )
    result = asyncio.run(
        run_plan(ctx, notepad_note_plan(), HANDLERS, eyes="uia"))

    assert events[-1].type == "ScenarioCompleted"
    assert "ctrl+a" in pressed.keys and "delete" in pressed.keys
    typed = "".join(typer.chars)
    assert typed == "блокнотЗадачавыполнена!"


def test_notepad_note_verify_failure_triggers_rewrite_recovery(monkeypatch):
    """Живая ветка: OCR первый раз «ослеп» (не увидел текст) ->
    recovery перепечатал заметку (ctrl+a, delete, набор заново) ->
    повторная проверка успешна. Прерывание внутри шага не
    восстанавливается, recovery — восстанавливается."""
    import win32gui
    from PIL import Image

    import neuro.body.visual_locator as vl

    reads = {"n": 0}

    def flaky_read_words(executable, image):
        reads["n"] += 1
        if reads["n"] == 1:
            return [{"text": "87222111345052"}]  # OCR ослеп
        return [{"text": "Задача"}, {"text": "выполнена!"}]

    monkeypatch.setattr(vl, "_read_words", flaky_read_words)
    monkeypatch.setattr(
        vl, "_capture_window",
        lambda rect: Image.new("RGB", (90, 90), "white"))
    monkeypatch.setattr(
        vl, "_find_tesseract", lambda: "unused-in-test")
    monkeypatch.setattr(
        win32gui, "GetWindowRect", lambda hwnd: (10, 10, 100, 100))
    monkeypatch.setattr(
        "neuro.scenarios.calculator._find_existing_window", lambda *a: 42)

    async def _focused(ctx, hwnd):
        return True

    monkeypatch.setattr(
        "neuro.scenarios.calculator._focus_window", _focused)

    async def _noop_on_screen(ctx, hwnd):
        return None

    monkeypatch.setattr(
        "neuro.scenarios.calculator._ensure_window_on_screen", _noop_on_screen)

    class LiveFakeLocator(FakeLocator):
        is_live = True

    typer = FakeTyper()
    events: list = []

    async def emit(event):
        events.append(event)

    ctx = ScenarioContext(
        body=Body(
            screen=FakeScreen(),
            mouse=Mouse(FakeMouseController(start=(0, 0)), seed=1,
                        button_mapper=_mapper),
            keyboard=Keyboard(typer, FakePresser(), seed=1),
            sandbox=Sandbox(POLICY, resolver=lambda a: "notepad.exe"),
            emit=emit,
        ),
        find=LiveFakeLocator({}, ""),
        emit=emit,
        name="notepad_note_test",
    )
    result = asyncio.run(
        run_plan(ctx, notepad_note_plan(), HANDLERS, eyes="uia"))

    assert events[-1].type == "ScenarioCompleted"
    assert "PlanRecoveryStarted" in [e.type for e in events]
    assert "PlanRecoveryFailed" not in [e.type for e in events]
    assert reads["n"] == 2  # ослеп -> recovery -> увидел
    assert "".join(typer.chars).count("Задачавыполнена!") == 2


def test_phrase_in_joined_tolerates_word_merging():
    """Кейс 2026-11-18: OCR склеил «Neuro!крзно» с соседним мусором —
    пофразная склейка без пробелов всё равно находит фразу."""
    from neuro.cognition.handlers import _phrase_in_joined

    words = [{"text": w} for w in (
        "Файл", "Задачавыполнена!Привет,", "Neuro!крзно")]
    assert _phrase_in_joined(words, "Привет, Neuro!")
    assert not _phrase_in_joined(words, "Совсем другое")


def test_missing_words_accepts_shredded_letters_in_stream():
    """Корень №12 в действии: красные подчёркивания рвут слова
    («При»+«ве»+«т»), но буквы остаются в порядке — слово засчитано
    по общему потоку букв. Совсем чужие слова — не засчитаны."""
    from neuro.cognition.handlers import _missing_words

    shredded = [{"text": w} for w in ("При", "ве", "т", "Файл", "Изменить")]
    assert _missing_words(shredded, ["Привет,"]) == []
    assert _missing_words([{"text": "СовсемДругое"}], ["Привет,"]) == ["Привет,"]
