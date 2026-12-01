from __future__ import annotations

from PIL import Image, ImageDraw
import pytest

from neuro.body.locator import Rect
from neuro.body.visual_target import find_calculator_menu_icons


@pytest.mark.parametrize(
    ("size", "line_x", "line_y", "line_width", "gaps"),
    [
        ((959, 541), 25, 52, 14, (5, 4)),
        ((1136, 676), 30, 65, 18, (6, 5)),
        ((1136, 676), 25, 52, 14, (5, 4)),
        ((1420, 845), 30, 66, 18, (6, 5)),
    ],
    ids=(
        "100-percent",
        "125-percent",
        "100-percent-resized-window",
        "125-percent-resized-window",
    ),
)
def test_menu_icon_detector_finds_calculator_hamburger(
    size: tuple[int, int],
    line_x: int,
    line_y: int,
    line_width: int,
    gaps: tuple[int, int],
):
    image = Image.new("RGB", size, (238, 244, 249))
    draw = ImageDraw.Draw(image)
    for y in (line_y, line_y + gaps[0], line_y + gaps[0] + gaps[1]):
        draw.line(
            (line_x, y, line_x + line_width - 1, y),
            fill=(52, 54, 55),
        )

    assert find_calculator_menu_icons(image) == [
        Rect(line_x, line_y, line_x + line_width,
             line_y + sum(gaps) + 1)
    ]


def test_menu_icon_detector_rejects_dark_background():
    image = Image.new("RGB", (959, 541), (30, 30, 30))
    draw = ImageDraw.Draw(image)
    for y in (52, 57, 61):
        draw.line((25, y, 38, y), fill=(230, 230, 230))

    assert find_calculator_menu_icons(image) == []


def test_menu_icon_detector_rejects_two_lines():
    image = Image.new("RGB", (959, 541), (238, 244, 249))
    draw = ImageDraw.Draw(image)
    for y in (52, 57):
        draw.line((25, y, 38, y), fill=(52, 54, 55))

    assert find_calculator_menu_icons(image) == []


def test_menu_icon_detector_returns_no_candidates_on_blank_image():
    image = Image.new("RGB", (959, 541), (238, 244, 249))

    assert find_calculator_menu_icons(image) == []
