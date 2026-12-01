"""Pixel-based visual-state checks for known UI target regions."""
from __future__ import annotations

from PIL import Image

from neuro.body.locator import Rect

BLUE_HIGHLIGHT_THRESHOLD = 0.5


def blue_fill_fraction(image: Image.Image, rect: Rect) -> float:
    """Return the fraction of a rectangle occupied by Windows blue accent."""
    if rect.x0 < 0 or rect.y0 < 0 or rect.x1 > image.width or rect.y1 > image.height:
        raise ValueError(f"rectangle {rect} is outside image bounds {image.size}")
    if rect.x1 <= rect.x0 or rect.y1 <= rect.y0:
        raise ValueError(f"rectangle has invalid dimensions: {rect}")

    pixels = image.crop((rect.x0, rect.y0, rect.x1, rect.y1)).convert("RGB")
    data = pixels.tobytes()
    blue_count = sum(
        data[index + 2] > data[index] * 1.4
        and data[index + 2] > data[index + 1] * 1.12
        and data[index + 2] > 100
        for index in range(0, len(data), 3)
    )
    return blue_count / (pixels.width * pixels.height)


def is_blue_highlighted(image: Image.Image, rect: Rect) -> bool:
    """Classify a target as active when most of its region is blue-filled."""
    return blue_fill_fraction(image, rect) >= BLUE_HIGHLIGHT_THRESHOLD
