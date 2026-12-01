"""Pixel-based localization for distinctive Calculator button targets."""
from __future__ import annotations

from PIL import Image

from neuro.body.locator import Rect


BLUE_MIN_CHANNEL = 140
BLUE_GLYPH_MIN_CHANNEL = 200
EQUALS_MIN_IOU = 0.5
MENU_ICON_X_LIMIT = 70
MENU_ICON_Y_START = 25
MENU_ICON_Y_STOP = 110
MENU_ICON_MIN_STROKE_WIDTH = 12
MENU_ICON_MAX_STROKE_WIDTH = 20


def find_equals_buttons(image: Image.Image) -> list[Rect]:
    """Find blue button regions containing a centered, two-line equals glyph."""
    rgb = image.convert("RGB")
    width, height = rgb.size
    if width == 0 or height == 0:
        return []

    data = rgb.tobytes()
    minimum_width = max(70, round(width * 0.035))
    minimum_row_pixels = max(40, round(width * 0.035))
    horizontal_gap = max(8, min(24, round(width * 0.015)))
    rows: list[tuple[int, int, int]] = []

    for y in range(height):
        row_start = y * width * 3
        blue_xs = []
        for x in range(width):
            index = row_start + x * 3
            red, green, blue = data[index:index + 3]
            if (blue > BLUE_MIN_CHANNEL
                    and blue > green * 1.1
                    and blue > red * 1.5
                    and red < 90):
                blue_xs.append(x)

        if len(blue_xs) < minimum_row_pixels:
            continue

        x0 = previous_x = blue_xs[0]
        run_pixels = 1
        for x in blue_xs[1:]:
            if x - previous_x <= horizontal_gap + 1:
                previous_x = x
                run_pixels += 1
                continue
            x1 = previous_x + 1
            if (x1 - x0 >= minimum_width
                    and run_pixels / (x1 - x0) >= 0.7):
                rows.append((y, x0, x1))
            x0 = previous_x = x
            run_pixels = 1

        x1 = previous_x + 1
        if (x1 - x0 >= minimum_width
                and run_pixels / (x1 - x0) >= 0.7):
            rows.append((y, x0, x1))

    groups: list[list[tuple[int, int, int]]] = []
    for row in rows:
        group = next(
            (
                candidate for candidate in reversed(groups)
                if row[0] - candidate[-1][0] <= 8
                and max(row[1], candidate[-1][1])
                < min(row[2], candidate[-1][2])
            ),
            None,
        )
        if group is None:
            groups.append([row])
        else:
            group.append(row)

    candidates = []
    for group in groups:
        x0 = min(row[1] for row in group)
        y0 = min(row[0] for row in group)
        x1 = max(row[2] for row in group)
        y1 = max(row[0] for row in group) + 1
        candidate_width = x1 - x0
        candidate_height = y1 - y0
        if (candidate_width < minimum_width
                or candidate_height < 18
                or not 2.2 <= candidate_width / candidate_height <= 5.5):
            continue

        glyph_x0 = x0 + candidate_width // 8
        glyph_x1 = x1 - candidate_width // 8
        glyph_rows: list[tuple[int, int, int]] = []
        for y in range(y0 + candidate_height // 4,
                       y1 - candidate_height // 4):
            white_xs = []
            for x in range(glyph_x0, glyph_x1):
                index = (y * width + x) * 3
                if (data[index] > BLUE_GLYPH_MIN_CHANNEL
                        and data[index + 1] > BLUE_GLYPH_MIN_CHANNEL
                        and data[index + 2] > BLUE_GLYPH_MIN_CHANNEL):
                    white_xs.append(x)
            if len(white_xs) >= max(4, round(candidate_width * 0.05)):
                glyph_rows.append((y, white_xs[0], white_xs[-1] + 1))

        strokes: list[list[tuple[int, int, int]]] = []
        for row in glyph_rows:
            if not strokes or row[0] > strokes[-1][-1][0] + 1:
                strokes.append([row])
            else:
                strokes[-1].append(row)
        if len(strokes) == 2:
            glyph_x0 = min(row[1] for stroke in strokes for row in stroke)
            glyph_x1 = max(row[2] for stroke in strokes for row in stroke)
            if (abs((glyph_x0 + glyph_x1) / 2
                    - (x0 + x1) / 2) <= candidate_width * 0.1):
                candidates.append(Rect(x0, y0, x1, y1))

    return candidates


def find_calculator_menu_icons(image: Image.Image) -> list[Rect]:
    """Find hamburger glyphs in a known Windows Calculator window crop.

    This intentionally searches only the Calculator header's upper-left
    control area. It does not discover the application window.
    """
    rgb = image.convert("RGB")
    width, height = rgb.size
    if width == 0 or height == 0:
        return []

    data = rgb.tobytes()
    x_limit = min(width, MENU_ICON_X_LIMIT)
    y_start = min(height, MENU_ICON_Y_START)
    y_stop = min(height, MENU_ICON_Y_STOP)
    rows: dict[int, list[tuple[int, int]]] = {}

    for y in range(y_start, y_stop):
        row_start = y * width * 3
        dark_xs = []
        for x in range(x_limit):
            index = row_start + x * 3
            red, green, blue = data[index:index + 3]
            if (max(red, green, blue) < 155
                    and max(red, green, blue) - min(red, green, blue) < 60):
                dark_xs.append(x)

        runs = []
        if dark_xs:
            run_start = previous_x = dark_xs[0]
            for x in dark_xs[1:]:
                if x - previous_x <= 2:
                    previous_x = x
                    continue
                run_width = previous_x - run_start + 1
                if (MENU_ICON_MIN_STROKE_WIDTH <= run_width
                        <= MENU_ICON_MAX_STROKE_WIDTH):
                    runs.append((run_start, previous_x + 1))
                run_start = previous_x = x

            run_width = previous_x - run_start + 1
            if (MENU_ICON_MIN_STROKE_WIDTH <= run_width
                    <= MENU_ICON_MAX_STROKE_WIDTH):
                runs.append((run_start, previous_x + 1))
        if runs:
            rows[y] = runs

    candidates = []
    for y0, first_runs in rows.items():
        for x0, x1 in first_runs:
            line_width = x1 - x0
            gap1 = round(line_width * 0.36)
            gap2 = round(line_width * 0.29)
            for y_gap1 in range(max(3, gap1 - 1), gap1 + 2):
                for second_x0, second_x1 in rows.get(y0 + y_gap1, []):
                    if (abs(second_x0 - x0) > 1
                            or abs((second_x1 - second_x0) - line_width) > 1):
                        continue
                    for y_gap2 in range(max(3, gap2 - 1), gap2 + 2):
                        for third_x0, third_x1 in rows.get(
                                y0 + y_gap1 + y_gap2, []):
                            if (abs(third_x0 - x0) > 1
                                    or abs((third_x1 - third_x0)
                                           - line_width) > 1):
                                continue

                            rect = Rect(
                                min(x0, second_x0, third_x0),
                                y0,
                                max(x1, second_x1, third_x1),
                                y0 + y_gap1 + y_gap2 + 1,
                            )
                            expanded = (
                                max(0, rect.x0 - 3),
                                max(0, rect.y0 - 3),
                                min(width, rect.x1 + 3),
                                min(height, rect.y1 + 3),
                            )
                            bright_count = 0
                            pixel_count = 0
                            for y in range(expanded[1], expanded[3]):
                                for x in range(expanded[0], expanded[2]):
                                    index = (y * width + x) * 3
                                    if min(data[index:index + 3]) > 200:
                                        bright_count += 1
                                    pixel_count += 1
                            if (pixel_count
                                    and bright_count / pixel_count >= 0.65
                                    and not any(
                                        abs(rect.x0 - found.x0) <= 2
                                        and abs(rect.y0 - found.y0) <= 2
                                        for found in candidates
                                    )):
                                candidates.append(rect)

    return candidates
