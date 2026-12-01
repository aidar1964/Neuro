from __future__ import annotations

from PIL import Image
import pytest

from neuro.body.locator import Rect
from neuro.body.visual_state import blue_fill_fraction, is_blue_highlighted


def test_blue_highlight_classifies_active_and_inactive_regions():
    active = Image.new("RGB", (20, 20), (0, 103, 192))
    inactive = Image.new("RGB", (20, 20), (252, 253, 254))
    target = Rect(0, 0, 20, 20)

    assert blue_fill_fraction(active, target) == 1.0
    assert is_blue_highlighted(active, target)
    assert blue_fill_fraction(inactive, target) == 0.0
    assert not is_blue_highlighted(inactive, target)


def test_blue_highlight_rejects_invalid_or_out_of_bounds_regions():
    image = Image.new("RGB", (10, 10), (0, 0, 0))

    with pytest.raises(ValueError, match="invalid dimensions"):
        blue_fill_fraction(image, Rect(2, 2, 2, 5))
    with pytest.raises(ValueError, match="outside image bounds"):
        blue_fill_fraction(image, Rect(0, 0, 11, 10))
