from __future__ import annotations

from PIL import Image, ImageDraw
import pytest

from neuro.body.locator import Rect
from neuro.body.visual_target import find_equals_buttons


def _equals_button() -> tuple[Image.Image, Rect]:
    image = Image.new("RGB", (320, 180), (245, 245, 245))
    draw = ImageDraw.Draw(image)
    target = Rect(80, 70, 201, 105)
    draw.rounded_rectangle(
        (target.x0, target.y0, target.x1 - 1, target.y1 - 1),
        radius=8,
        fill=(0, 103, 192),
    )
    center_x = (target.x0 + target.x1) // 2
    for y in (target.y0 + 15, target.y0 + 20):
        draw.line((center_x - 7, y, center_x + 7, y), fill=(240, 243, 249))
    return image, target


def test_equals_detector_localizes_blue_button_with_double_line_glyph():
    image, target = _equals_button()

    assert find_equals_buttons(image) == [target]


def test_equals_detector_rejects_blue_button_with_text_label():
    image = Image.new("RGB", (320, 180), (245, 245, 245))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((80, 70, 200, 104), radius=8, fill=(0, 103, 192))
    draw.text((124, 80), "sin", fill=(240, 243, 249))

    assert find_equals_buttons(image) == []


@pytest.mark.parametrize(
    ("strokes", "x_offset"),
    [
        ((87,), 0),
        ((82, 87, 92), 0),
        ((82, 87), -30),
    ],
    ids=("single-line", "three-line-menu", "off-center-equals"),
)
def test_equals_detector_rejects_similar_blue_button_glyphs(
    strokes: tuple[int, ...],
    x_offset: int,
):
    image = Image.new("RGB", (320, 180), (245, 245, 245))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((80, 70, 200, 104), radius=8, fill=(0, 103, 192))
    center_x = 140 + x_offset
    for y in strokes:
        draw.line((center_x - 7, y, center_x + 7, y), fill=(240, 243, 249))

    assert find_equals_buttons(image) == []


def test_equals_detector_returns_no_candidates_without_blue_regions():
    image = Image.new("RGB", (320, 180), (245, 245, 245))

    assert find_equals_buttons(image) == []
