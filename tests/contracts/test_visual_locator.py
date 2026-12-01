from __future__ import annotations

import pytest
from PIL import Image, ImageDraw

from neuro.body.display_ocr import DisplayOcrNoTextError
from neuro.body.locator import Rect, Target
from neuro.body.visual_locator import CalculatorVisualTargetFinder
from neuro.scenarios.calculator import (
    COS,
    DISPLAY,
    EQUALS,
    TOGGLE_NAV,
    TRIG_2ND,
    TRIG_HYP,
)


WINDOW = Rect(100, 200, 500, 500)


def _word(text: str, rect: Rect, confidence: float = 95.0) -> dict:
    return {"text": text, "bbox": rect, "confidence": confidence}


def _test_display_reader(executable: str, crop: Image.Image) -> str:
    if not executable or crop.width <= 0:
        raise AssertionError("display reader received an invalid fixture")
    return "0,766044"


def _finder(
    image: Image.Image,
    words: list[dict],
    display_reader=_test_display_reader,
    capture_calls: list[Rect] | None = None,
) -> CalculatorVisualTargetFinder:
    def capture_window(rect: Rect) -> Image.Image:
        if rect.x1 <= rect.x0 or rect.y1 <= rect.y0:
            raise AssertionError("window fixture has invalid bounds")
        if capture_calls is not None:
            capture_calls.append(rect)
        return image.copy()

    def read_words(executable: str, source: Image.Image) -> list[dict]:
        if not executable or source.width <= 0:
            raise AssertionError("OCR fixture received invalid input")
        return words

    return CalculatorVisualTargetFinder(
        executable="unused-in-test",
        window_provider=lambda: WINDOW,
        capture_window=capture_window,
        word_reader=read_words,
        display_reader=display_reader,
        cache_seconds=10,
    )


def test_visual_finder_maps_ocr_word_bbox_to_screen_coordinates():
    image = Image.new("RGB", (400, 300), "white")
    finder = _finder(image, [_word("cos", Rect(120, 140, 150, 160))])

    assert finder.find(COS) == Rect(220, 340, 250, 360)
    assert finder.read_text(COS) == "cos"


def test_history_cos_word_does_not_replace_flyout_cos_button():
    """Живой кейс 2026-11-18 (матрица №5): press_cos нашёл «cos» в
    строке журнала «cos(40)=…» (верх-справа), кликнул её — дисплей
    остался «40». Флайаутный cos живёт слева внизу; текст истории в
    другой зоне целью не является."""
    image = Image.new("RGB", (1136, 676), "white")
    history_cos = _word("cos(40)", Rect(724, 97, 776, 109))
    flyout_cos = _word("cos", Rect(169, 365, 185, 371))

    finder = _finder(image, [history_cos, flyout_cos])
    assert finder.find(COS) == Rect(269, 565, 285, 571)

    finder_without_flyout = _finder(image, [history_cos])
    assert finder_without_flyout.find(COS) is None


def test_visual_finder_finds_display_number_from_upper_right_region():
    image = Image.new("RGB", (960, 540), "white")
    words = [
        _word("0,766044", Rect(280, 115, 365, 138)),
        _word("4", Rect(150, 230, 160, 250)),
    ]
    finder = _finder(image, words)

    assert finder.find(DISPLAY) == Rect(108, 305, 733, 352)
    assert finder.read_text(DISPLAY) == "0,766044"


def test_visual_finder_prefers_result_row_over_expression_row():
    image = Image.new("RGB", (960, 540), "white")
    words = [
        _word("40", Rect(593, 87, 607, 111), confidence=99),
        _word("0,766044", Rect(280, 115, 365, 138), confidence=80),
    ]
    finder = _finder(image, words)

    assert finder._display_word(words, image)["text"] == "0,766044"


def test_visual_finder_finds_display_outside_windowed_calibration():
    image = Image.new("RGB", (1920, 1040), "white")
    words = [_word("0", Rect(1551, 155, 1585, 207))]
    finder = _finder(image, words)

    target = finder.find(DISPLAY)

    assert target is not None
    assert target.x0 <= 1651 < target.x1
    assert target.y0 <= 355 < target.y1


def _ink_read_display(full_text: str, *, margin: int = 8):
    """Stub OCR for crop-coverage checks: succeeds only when the crop
    contains the drawn glyph with a white margin at the right edge —
    a right-clipped number must fail, not read."""
    from PIL import ImageOps

    from neuro.body.display_ocr import DisplayOcrNoTextError

    def read_display(executable, crop):
        ink = ImageOps.invert(crop.convert("L")).getbbox()
        if ink is None:
            raise DisplayOcrNoTextError("no glyph in crop")
        if ink[2] >= crop.width - margin:
            raise DisplayOcrNoTextError("glyph clipped at right edge")
        return full_text

    return read_display


def test_display_word_fallback_is_not_gated_by_window_width():
    """Живой кейс 2026-11-16: оконное окно 1136×676 — «0» (PSM 11,
    conf 96.6) стоит правее калиброванного дисплея [9,131,726,190].
    Фолбэк обязан работать на любой ширине окна; шапка, шум журнала,
    пады и служебные кнопки дисплей не подменяют."""
    image = Image.new("RGB", (1136, 676), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((772, 128, 794, 161), fill="black")
    words = [
        _word("5", Rect(1054, 12, 1064, 22)),    # мусор шапки
        _word("o", Rect(837, 73, 853, 76)),      # шум строки журнала
        _word("0", Rect(772, 128, 794, 161)),    # дисплей
        _word("7", Rect(300, 400, 330, 430)),    # кнопка пада
        _word("10°", Rect(82, 544, 98, 554)),    # служебная кнопка
    ]

    finder = _finder(image, words,
                     display_reader=_ink_read_display("0"))

    word = finder._display_word(words, image)
    assert word is not None
    assert word["text"] == "0"
    assert word["bbox"] == Rect(772, 128, 794, 161)
    assert finder.read_text(DISPLAY) == "0"


def test_display_read_crop_covers_number_past_calibrated_edge():
    """Второй корень 2026-11-16: длинный результат начинается внутри
    калибровки, но её правый край (x=726) отрезает хвост числа (глиф
    до x=794) — OCR читал огрызок «,00044445 110 0550». Зона чтения
    обязана покрывать найденное число целиком."""
    image = Image.new("RGB", (1136, 676), "white")
    draw = ImageDraw.Draw(image)
    # PSM-11 фрагменты длинного результата: голова внутри калибровки,
    # хвост — за её правым краем.
    draw.rectangle((549, 125, 660, 158), fill="black")
    draw.rectangle((663, 125, 794, 158), fill="black")
    words = [
        _word("0,766044443118", Rect(549, 125, 660, 158)),
        _word("97803520239265055542", Rect(663, 125, 794, 158)),
    ]

    finder = _finder(
        image,
        words,
        display_reader=_ink_read_display("0,76604444311897803520239265055542"),
    )

    assert finder.read_text(DISPLAY) == (
        "0,76604444311897803520239265055542")


def test_history_dock_numbers_do_not_poison_display_word():
    """Четвёртый корень 2026-11-16 (оконный прогон №2): после серии
    прогонов журнал заполнен записями cos(40)=0,766…; их мелкие числа
    в доке (в той же y-полосе, что дисплей) уводили display_word в
    док — OCR читал «, 049 110» вместо результата. Дискриминатор —
    высота шрифта: цифры результата ~0.5+ полосы, текст дока ~0.27."""
    image = Image.new("RGB", (1136, 676), "white")
    words = [
        # результат: голова внутри калибровки, хвост чуть за краем
        _word("0,766044443118", Rect(549, 125, 660, 158)),
        _word("97803520239265055542", Rect(663, 125, 794, 158)),
        # записи журнала в доке: числа в той же y-полосе, но мелкие
        _word("0,49110", Rect(811, 131, 868, 147)),
        _word("1100550", Rect(880, 131, 940, 147)),
    ]

    finder = _finder(image, words, display_reader=_ink_read_display("0"))

    word = finder._display_word(words, image)
    assert word is not None
    assert word["text"] == "0,76604444311897803520239265055542"
    assert word["bbox"] == Rect(549, 125, 794, 158)


def test_visual_finder_combines_display_tokens_and_sizes_crop_for_value():
    image = Image.new("RGB", (960, 540), "white")
    words = [
        _word("1234", Rect(450, 115, 510, 138)),
        _word("567", Rect(515, 115, 560, 138)),
    ]
    observed = {}

    def read_display(executable, crop):
        assert executable
        observed["size"] = crop.size
        return "1234567"

    finder = _finder(image, words, display_reader=read_display)

    assert finder.read_text(DISPLAY) == "1234567"
    assert finder._display_word(words, image)["text"] == "1234567"
    assert observed["size"] == (238, 47)


def test_visual_finder_uses_short_value_crop_when_ocr_misses_zero():
    image = Image.new("RGB", (960, 540), "white")
    observed = {}

    def read_display(executable, crop):
        assert executable
        observed["size"] = crop.size
        return "0"

    finder = _finder(image, [], display_reader=read_display)

    assert finder.read_text(DISPLAY) == "0"
    # без найденного слова кроп = калибровка с полями 12%/25%
    assert observed["size"] == (178, 71)


def test_visual_finder_retries_display_when_a_frame_has_no_ocr_text():
    image = Image.new("RGB", (960, 540), "white")
    attempts = []
    capture_calls = []

    def read_display(executable, crop):
        assert executable
        attempts.append(crop.size)
        if len(attempts) == 1:
            raise DisplayOcrNoTextError("transient blank frame")
        return "0"

    finder = _finder(
        image,
        [],
        display_reader=read_display,
        capture_calls=capture_calls,
    )

    assert finder.read_text(DISPLAY) == "0"
    assert len(attempts) == 2
    assert len(capture_calls) == 2


def test_visual_finder_uses_pixel_detectors_for_menu_and_equals():
    image = Image.new("RGB", (400, 300), (238, 244, 249))
    draw = ImageDraw.Draw(image)
    for y in (52, 57, 61):
        draw.line((25, y, 38, y), fill=(52, 54, 55))
    draw.rounded_rectangle((250, 230, 370, 270), radius=3,
                           fill=(0, 103, 192))
    draw.line((300, 245, 320, 245), fill="white", width=2)
    draw.line((300, 252, 320, 252), fill="white", width=2)
    finder = _finder(image, [])

    assert finder.find(TOGGLE_NAV) == Rect(125, 252, 139, 262)
    assert finder.find(EQUALS) == Rect(350, 430, 471, 471)


def test_visual_finder_infers_shift_buttons_from_flyout_grid():
    image = Image.new("RGB", (400, 300), "white")
    words = [
        _word("sin", Rect(90, 130, 110, 142)),
        _word("cosh", Rect(150, 130, 170, 142)),
        _word("tan", Rect(210, 130, 230, 142)),
        _word("sech", Rect(150, 178, 170, 190)),
    ]
    finder = _finder(image, words)

    assert finder.find(TRIG_2ND).center == (140, 336)
    assert finder.find(TRIG_HYP).center == (140, 384)


def test_visual_finder_reports_navigation_state_from_sidebar_text():
    image = Image.new("RGB", (400, 300), "white")
    visible_nav = [
        _word("Научный", Rect(15, 90, 95, 110)),
    ]
    finder = _finder(image, visible_nav)

    assert finder.read_text(TOGGLE_NAV) == "Close navigation"


def test_visual_finder_reports_navigation_closed_from_header_text():
    image = Image.new("RGB", (400, 300), "white")
    closed_nav = [
        _word("Инженерный", Rect(50, 35, 160, 55)),
    ]
    finder = _finder(image, closed_nav)

    assert finder.read_text(TOGGLE_NAV) == "Open navigation"


def test_visual_finder_returns_none_when_window_not_found():
    def capture_window(rect: Rect) -> Image.Image:
        if rect.x1 <= rect.x0 or rect.y1 <= rect.y0:
            raise AssertionError("window fixture has invalid bounds")
        return Image.new("RGB", (1, 1))

    def read_words(executable: str, image: Image.Image) -> list[dict]:
        if not executable or image.width <= 0:
            raise AssertionError("OCR fixture received invalid input")
        return []

    finder = CalculatorVisualTargetFinder(
        executable="unused-in-test",
        window_provider=lambda: None,
        capture_window=capture_window,
        word_reader=read_words,
    )

    assert finder.find(COS) is None


def test_visual_finder_supports_name_only_target():
    image = Image.new("RGB", (400, 300), "white")
    finder = _finder(image, [_word("cos", Rect(120, 140, 150, 160))])

    assert finder.find(Target(names=("Cos",))) == Rect(220, 340, 250, 360)


def test_display_read_falls_back_to_single_char_psm(monkeypatch):
    """Живой кейс 2026-11-16: PSM 7/8 дают пустоту на одиноком «0»
    в оконном окне — обязан добор x6 + PSM 10 (одиночный символ)."""
    from neuro.body import visual_locator
    from neuro.body.display_ocr import DisplayOcrError

    calls: list[int] = []

    class FakeReader:
        def __init__(self, *, executable=None, capture_region=None,
                     page_segmentation_mode=7):
            self.psm = page_segmentation_mode

        def read(self, rect):
            calls.append(self.psm)
            if self.psm in (7, 8):
                raise DisplayOcrNoTextError("empty")
            return "0"

    monkeypatch.setattr(visual_locator, "TesseractDisplayReader", FakeReader)
    crop = Image.new("RGB", (118, 47), "white")

    assert visual_locator._read_display("tesseract", crop) == "0"
    assert calls == [7, 8, 10]


def test_read_crop_pads_calibration_when_ocr_misses_lone_digit():
    """Корень №11 (2026-11-18, 2+2*2): PSM 11 не увидел крупный «6»,
    кроп = голая калибровка, верх глифа отрезан — все режимы OCR
    молчали. Без слова зона чтения обязана иметь поля, покрывающие
    глиф, выступающий за калибровку."""
    image = Image.new("RGB", (1136, 676), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((660, 120, 690, 158), fill="black")  # «6» над калибровкой
    seen = {}

    def read_display(executable, crop):
        from PIL import ImageOps

        ink = ImageOps.invert(crop.convert("L")).getbbox()
        seen["ink_inside"] = (
            ink is not None
            and ink[2] <= crop.width - 8 and ink[3] <= crop.height - 8
        )
        return "6"

    finder = _finder(image, [], display_reader=read_display)

    assert finder.read_text(DISPLAY) == "6"
    assert seen["ink_inside"] is True


def test_display_read_failure_names_every_attempted_mode(monkeypatch):
    from neuro.body import visual_locator

    class EmptyReader:
        def __init__(self, *, executable=None, capture_region=None,
                     page_segmentation_mode=7):
            pass

        def read(self, rect):
            raise DisplayOcrNoTextError("empty")

    monkeypatch.setattr(visual_locator, "TesseractDisplayReader", EmptyReader)
    crop = Image.new("RGB", (118, 47), "white")

    with pytest.raises(DisplayOcrNoTextError, match=r"x3/PSM 7.*x6/PSM 10"):
        visual_locator._read_display("tesseract", crop)


def test_display_read_hard_error_beats_no_text_classification(monkeypatch):
    """Реальный сбой Tesseract — не 'пусто': тип ошибки не должен
    подменяться на NoText."""
    from neuro.body import visual_locator
    from neuro.body.display_ocr import DisplayOcrError

    class BrokenReader:
        def __init__(self, *, executable=None, capture_region=None,
                     page_segmentation_mode=7):
            pass

        def read(self, rect):
            raise DisplayOcrError("tesseract exited with code 1")

    monkeypatch.setattr(visual_locator, "TesseractDisplayReader", BrokenReader)
    crop = Image.new("RGB", (118, 47), "white")

    with pytest.raises(DisplayOcrError, match="exited with code 1"):
        visual_locator._read_display("tesseract", crop)
