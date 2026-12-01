"""Contract tests: обработчик verify_text_visible + фильтр красных
подчёркиваний (корень №12). Живая логика без реального Tesseract."""
from __future__ import annotations

import asyncio

import pytest
from PIL import Image, ImageDraw

from neuro.cognition.handlers import (
    HandlerContext,
    _page_sample,
    _remove_red_ink,
    h_verify_text_visible,
)
from neuro.cognition.plan import Step
from neuro.scenarios.base import ScenarioError


def _image_with_text_and_squiggle() -> Image.Image:
    image = Image.new("RGB", (200, 120), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 50, 160, 80), fill=(30, 30, 30))
    for x in range(40, 160, 6):
        draw.line((x, 65, x + 3, 68), fill=(229, 62, 62), width=2)
    return image


def test_remove_red_ink_clears_squiggles_keeps_black_text():
    red_dominant = lambda px: px[0] > px[1] + 30 and px[0] > px[2] + 30
    image = _image_with_text_and_squiggle()

    cleaned = _remove_red_ink(image)

    pixels = list(cleaned.getdata())
    assert not any(red_dominant(px) for px in pixels)
    assert (30, 30, 30) in pixels
    assert (229, 62, 62) in list(image.getdata())


class _StubBody:
    def __init__(self, image):
        self._image = image

    def snapshot(self):
        return self._image


class _StubCtx:
    def __init__(self, image):
        self.body = _StubBody(image)
        self.events: list[dict] = []

    async def emit_event(self, type_, **payload):
        self.events.append({"type": type_, **payload})


def _hc(image, *, live=True):
    ctx = _StubCtx(image)
    return HandlerContext(ctx=ctx, eyes="vision", live=True), ctx


def _patch_window(monkeypatch, hwnd=42):
    import win32gui

    monkeypatch.setattr(
        "neuro.scenarios.calculator._find_existing_window",
        lambda *a, **k: hwnd)
    monkeypatch.setattr(
        win32gui, "GetWindowRect", lambda h: (0, 0, 200, 120))


def _verify_step(debug_dir=None):
    from neuro.cognition.plan import Step

    params = {"text": "Задача выполнена!",
              "expect_words": ["Задача", "выполнена!"],
              "window": {"title_words": ["блокнот"],
                         "processes": ["notepad.exe"]}}
    if debug_dir is not None:
        params["debug_dir"] = str(debug_dir)
    return Step(id="verify_text", kind="verify_text_visible",
                params=params, safe_interrupt=True)


def test_verify_passes_when_all_words_visible(monkeypatch):
    image = Image.new("RGB", (200, 120), "white")

    def read_words(executable, image_):
        return [{"text": "Задача", "confidence": 95},
                {"text": "выполнена!", "confidence": 95}]

    monkeypatch.setattr(
        "neuro.body.visual_locator._read_words", read_words)
    monkeypatch.setattr(
        "neuro.body.visual_locator._find_tesseract", lambda: "t")
    _patch_window(monkeypatch)
    hc, ctx = _hc(image, live=True)

    asyncio.run(h_verify_text_visible(hc, _verify_step()))

    assert [e["type"] for e in ctx.events] == ["TextVerified"]


def test_verify_fails_when_word_is_shredded_and_not_in_stream(monkeypatch):
    image = Image.new("RGB", (200, 120), "white")

    def read_words(executable, image_):
        return [{"text": "За", "confidence": 90},
                {"text": "чужое", "confidence": 90},
                {"text": "да", "confidence": 90}]

    monkeypatch.setattr(
        "neuro.body.visual_locator._read_words", read_words)
    monkeypatch.setattr(
        "neuro.body.visual_locator._find_tesseract", lambda: "t")
    _patch_window(monkeypatch)
    hc, ctx = _hc(image, live=True)

    with pytest.raises(ScenarioError, match="words not visible"):
        asyncio.run(h_verify_text_visible(hc, _verify_step()))


def test_verify_failure_saves_crop_for_diagnosis(
        tmp_path: Path, monkeypatch):
    step = _verify_step(debug_dir=tmp_path)
    image = Image.new("RGB", (200, 120), "white")

    def read_words(executable, image_):
        return []

    monkeypatch.setattr(
        "neuro.body.visual_locator._read_words", read_words)
    monkeypatch.setattr(
        "neuro.body.visual_locator._find_tesseract", lambda: "t")
    _patch_window(monkeypatch)
    hc, ctx = _hc(image, live=True)

    with pytest.raises(ScenarioError):
        asyncio.run(h_verify_text_visible(hc, step))

    saved = list(tmp_path.glob("verify_fail_*.png"))
    assert saved, "кроп для диагностики не сохранён"


def test_verify_headless_is_silent():
    events: list[dict] = []
    image = Image.new("RGB", (200, 120), "white")

    class _Ctx:
        body = _StubBody(image)

        async def emit_event(self, type_, **payload):
            events.append({"type": type_, **payload})

    hc = HandlerContext(ctx=_Ctx(), eyes="vision", live=False)

    asyncio.run(h_verify_text_visible(hc, _verify_step()))

    assert events == []


# ── диагноз промаха: слова страницы, а не заголовки чужих вкладок ──

# Окно браузера глазами OCR (живой прогон 2026-11-24): вкладки человека,
# ниже адресная строка её вкладки, ещё ниже страница.
_TAB_TITLES = [
    {"text": "Пневматический", "bbox": (300, 60, 900, 104)},
    {"text": "пистолет", "bbox": (960, 60, 1300, 104)},
    {"text": "Borne", "bbox": (1360, 60, 1560, 104)},
    {"text": "—", "bbox": (5600, 60, 5640, 104)},
]
_ADDRESS_BAR = [
    {"text": "https:/enwikivedia", "bbox": (300, 190, 1000, 232)},
    {"text": "org/wiki/VTuber", "bbox": (1040, 190, 1700, 232)},
]
_PAGE_WORDS = [
    {"text": "Из", "bbox": (600, 430, 660, 470)},
    {"text": "Википедии,", "bbox": (690, 430, 1100, 470)},
    {"text": "свободной", "bbox": (1130, 430, 1500, 470)},
]


def _window_words():
    return [dict(word) for word in _TAB_TITLES + _ADDRESS_BAR + _PAGE_WORDS]


def test_page_sample_starts_at_the_address_bar_not_at_other_tabs():
    sample = _page_sample(_window_words())

    assert sample == (
        "https:/enwikivedia org/wiki/VTuber Из Википедии, свободной")
    # Ссылка в тексте страницы — не адресная строка: слова выше неё остаются.
    with_body_url = _window_words() + [
        {"text": "youtube.com/watch", "bbox": (600, 2600, 1200, 2640)}]
    assert _page_sample(with_body_url) == (
        "https:/enwikivedia org/wiki/VTuber Из Википедии, свободной "
        "youtube.com/watch")


def test_page_sample_keeps_everything_without_an_address_bar():
    notepad = [{"text": "Задача", "bbox": (300, 300, 700, 350)},
               {"text": "выполнена!", "bbox": (740, 300, 1400, 350)}]

    assert _page_sample(notepad) == "Задача выполнена!"
    assert _page_sample([{"text": "Блокнот"}, {"text": "Файл"}]) == (
        "Блокнот Файл")
    assert _page_sample([]) == "(no words)"


def test_verify_failure_quotes_the_page_not_other_tabs(
        tmp_path, monkeypatch):
    image = Image.new("RGB", (200, 120), "white")

    def read_words(executable, image_):
        return _window_words()

    monkeypatch.setattr(
        "neuro.body.visual_locator._read_words", read_words)
    monkeypatch.setattr(
        "neuro.body.visual_locator._find_tesseract", lambda: "t")
    _patch_window(monkeypatch)
    hc, _ = _hc(image, live=True)

    with pytest.raises(ScenarioError) as caught:
        asyncio.run(h_verify_text_visible(
            hc, _verify_step(debug_dir=tmp_path)))

    message = str(caught.value)
    assert "words not visible on screen" in message
    assert "Пневматический" not in message
    assert "Borne" not in message
    assert "Из Википедии, свободной" in message
