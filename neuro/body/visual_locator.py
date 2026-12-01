"""UIA-free visual localization for the Windows Calculator."""
from __future__ import annotations

import csv
import io
import re
from statistics import median
import subprocess
import time
from collections.abc import Callable

import mss
from PIL import Image

from neuro.body.display_ocr import (
    DisplayOcrError,
    DisplayOcrNoTextError,
    TesseractDisplayReader,
    _find_tesseract,
)
from neuro.body.locator import Rect, Target
from neuro.body.visual_state import is_blue_highlighted
from neuro.body.visual_target import (
    find_calculator_menu_icons,
    find_equals_buttons,
)

_LABELS: dict[str, tuple[str, ...]] = {
    "trigButton": ("тригонометрия", "trigonometry"),
    "cosButton": ("cos", "кос"),
    "Scientific": ("инженерный", "scientific"),
    "trigShiftButton": ("2nd", "2nd"),
    "hypShiftButton": ("hyp", "hyp"),
    "degButton": ("deg",),
    "gradButton": ("grad",),
    "radButton": ("rad",),
}
_NAV_LABELS = (
    "стандартный", "научный", "графический", "программист",
    "инженерный", "standard", "scientific", "graphing", "programmer",
)
_HEADER_LABELS = ("инженерный", "стандартный", "scientific", "standard")
_NUMBER = re.compile(r"[-+−]?\d[\d.,\u00a0]*")
_WINDOW_TITLES = ("калькулятор", "calculator")
_CACHE_SECONDS = 0.2
_DISPLAY_LEFT = 0.008
_DISPLAY_RIGHT = 0.658
_DISPLAY_TOP = 0.194
_DISPLAY_BOTTOM = 0.281
_FLYOUT_ROW_PITCH = 0.0885


class VisualTargetFinderError(RuntimeError):
    """A visual target lookup could not be performed reliably."""


def _normalise(text: str) -> str:
    return re.sub(r"\s+", "", text).replace("−", "-").casefold()


def _in_flyout_zone(bbox: Rect, image: Image.Image) -> bool:
    """Зона флайаута Тригонометрии: левая половина окна ниже трети
    высоты (строка «Тригонометрия» — около 0.47h, флайаут под ней)."""
    center_x = (bbox.x0 + bbox.x1) / 2
    center_y = (bbox.y0 + bbox.y1) / 2
    return (center_x < image.width * 0.5
            and image.height * 0.3 <= center_y <= image.height * 0.9)


def _calculator_window() -> Rect | None:
    try:
        import win32gui

        foreground = win32gui.GetForegroundWindow()
        if (not foreground
                or not win32gui.IsWindowVisible(foreground)
                or win32gui.IsIconic(foreground)):
            return None
        title = (win32gui.GetWindowText(foreground) or "").casefold()
        if not any(name in title for name in _WINDOW_TITLES):
            return None
        left, top, right, bottom = win32gui.GetWindowRect(foreground)
        with mss.MSS() as capture:
            monitor = capture.monitors[0]
        left = max(left, monitor["left"])
        top = max(top, monitor["top"])
        right = min(right, monitor["left"] + monitor["width"])
        bottom = min(bottom, monitor["top"] + monitor["height"])
        if right <= left or bottom <= top:
            return None
    except Exception as exc:
        raise VisualTargetFinderError(
            f"could not inspect foreground Calculator window: {exc}"
        ) from exc

    return Rect(int(left), int(top), int(right), int(bottom))


def _capture_window(rect: Rect) -> Image.Image:
    width, height = rect.x1 - rect.x0, rect.y1 - rect.y0
    if width <= 0 or height <= 0:
        raise VisualTargetFinderError(
            f"Calculator window has invalid dimensions: {rect}"
        )
    try:
        with mss.MSS() as capture:
            raw = capture.grab({
                "left": rect.x0,
                "top": rect.y0,
                "width": width,
                "height": height,
            })
    except Exception as exc:
        raise VisualTargetFinderError(
            f"could not capture Calculator window {rect}: {exc}"
        ) from exc
    return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")


def _read_words(executable: str, image: Image.Image) -> list[dict]:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    try:
        process = subprocess.run(
            [
                executable, "stdin", "stdout", "--oem", "1", "--psm", "11",
                "-l", "rus+eng", "tsv",
            ],
            input=buffer.getvalue(),
            capture_output=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VisualTargetFinderError(
            f"could not run Tesseract for Calculator localization: {exc}"
        ) from exc
    if process.returncode:
        details = process.stderr.decode("utf-8", errors="replace").strip()
        raise VisualTargetFinderError(
            "Tesseract failed during Calculator localization: "
            f"{details or f'exit code {process.returncode}'}"
        )

    words = []
    output = process.stdout.decode("utf-8", errors="replace")
    for row in csv.DictReader(io.StringIO(output), delimiter="\t"):
        text = row.get("text", "").strip()
        if row.get("level") != "5" or not text:
            continue
        left, top = int(row["left"]), int(row["top"])
        width, height = int(row["width"]), int(row["height"])
        words.append({
            "text": text,
            "bbox": Rect(left, top, left + width, top + height),
            "confidence": float(row["conf"]),
        })
    return words


def _read_display(executable: str, crop: Image.Image) -> str:
    """Базовые режимы: 3x + PSM 7 (строка) и PSM 8 (слово). Одинокий
    «0» стартового дисплея они пропускают в части геометрий окна
    (живой кейс 2026-11-16: оконное 1136x676, два падения подряд) —
    добор: 6x + PSM 10 (одиночный символ) с тем же whitelist цифр."""
    attempts: tuple[tuple[int, int], ...] = ((3, 7), (3, 8), (6, 10))
    failures: list[str] = []
    no_text_only = True
    for upscale, psm in attempts:
        scaled = crop.resize(
            (crop.width * upscale, crop.height * upscale),
            Image.Resampling.LANCZOS,
        )
        capture = lambda rect, scaled=scaled: scaled.crop((  # noqa: E731
            rect.x0, rect.y0, rect.x1, rect.y1))
        try:
            reader = TesseractDisplayReader(
                executable=executable,
                capture_region=capture,
                page_segmentation_mode=psm,
            )
            return reader.read(Rect(
                0, 0, scaled.width, scaled.height))
        except DisplayOcrError as exc:
            no_text_only = no_text_only and isinstance(
                exc, DisplayOcrNoTextError)
            failures.append(f"x{upscale}/PSM {psm}: {exc}")
        finally:
            scaled.close()
    error_type = (
        DisplayOcrNoTextError if no_text_only else DisplayOcrError
    )
    raise error_type(
        "no OCR mode recognized the Calculator display ("
        + "; ".join(failures)
        + ")"
    )


class CalculatorVisualTargetFinder:
    """Locate reviewed Calculator targets from pixels and OCR, without UIA.

    Top-level window bounds are obtained through Win32 title enumeration;
    target boxes themselves are inferred from screenshot pixels/OCR.
    """

    is_live = True

    def __init__(
        self,
        *,
        executable: str | None = None,
        window_provider: Callable[[], Rect | None] = _calculator_window,
        capture_window: Callable[[Rect], Image.Image] = _capture_window,
        word_reader: Callable[[str, Image.Image], list[dict]] = _read_words,
        display_reader: Callable[[str, Image.Image], str] = _read_display,
        cache_seconds: float = _CACHE_SECONDS,
    ) -> None:
        self._executable = executable or _find_tesseract()
        self._window_provider = window_provider
        self._capture_window = capture_window
        self._word_reader = word_reader
        self._display_reader = display_reader
        self._cache_seconds = cache_seconds
        self._frame_at = 0.0
        self._window_rect: Rect | None = None
        self._image: Image.Image | None = None
        self._words: list[dict] = []
        self.observations: dict[str, dict] = {}

    def _frame(self) -> tuple[Rect, Image.Image, list[dict]] | None:
        now = time.monotonic()
        if (self._image is not None
                and now - self._frame_at <= self._cache_seconds
                and self._window_rect is not None):
            return self._window_rect, self._image, self._words

        rect = self._window_provider()
        if rect is None:
            return None
        image = self._capture_window(rect)
        words = self._word_reader(self._executable, image)

        if self._image is not None:
            self._image.close()
        self._window_rect = rect
        self._image = image
        self._words = words
        self._frame_at = time.monotonic()
        return rect, image, words

    @staticmethod
    def _target_key(target: Target) -> str | None:
        if target.automation_id:
            return target.automation_id
        names = {_normalise(name) for name in target.names}
        for key, labels in _LABELS.items():
            if names.intersection(_normalise(label) for label in labels):
                return key
        return None

    @staticmethod
    def _matching_word(words: list[dict], labels: tuple[str, ...]) -> dict | None:
        import difflib

        expected = tuple(_normalise(label) for label in labels)

        def matches_label(word_text: str, label: str) -> bool:
            word_n = _normalise(word_text)
            label_n = _normalise(label)
            if label_n == word_n:
                return True
            if len(label_n) >= 3 and label_n in word_n:
                return True
            # OCR мелкого шрифта теряет буквы («Тригонометрия» ->
            # «Трионометрия», кейс 2026-11-19) — длинные метки
            # сравниваем нечётко.
            if len(label_n) >= 6 and len(word_n) >= len(label_n) - 2:
                ratio = difflib.SequenceMatcher(
                    None, label_n, word_n).ratio()
                if ratio >= 0.75:
                    return True
            return False

        matches = [
            word for word in words
            if any(matches_label(word["text"], label)
                   for label in expected)
        ]
        return max(matches, key=lambda word: word["confidence"], default=None)

    @classmethod
    def _target_word(
        cls,
        key: str,
        words: list[dict],
        image: Image.Image,
    ) -> dict | None:
        if key == "cosButton":
            # «cos» встречается ВНЕ флайаута: записи журнала «cos(40)=…»
            # (живой кейс 2026-11-18: press_cos кликнул строку истории
            # с высоким confidence — дисплей остался «40»). Гейт ДО
            # ранжирования: иначе строка истории затеняет флайаутный
            # cos. Флайаут раскрывается слева под строкой Тригонометрии.
            words = [
                word for word in words
                if _in_flyout_zone(word["bbox"], image)
            ]
        candidate = cls._matching_word(words, _LABELS[key])
        if candidate is None:
            return None
        if key == "Scientific":
            box = candidate["bbox"]
            if ((box.x0 + box.x1) / 2 >= image.width * 0.35
                    or box.y0 <= image.height * 0.15):
                return None
        return candidate

    @classmethod
    def _flyout_shift_cell(
        cls,
        key: str,
        words: list[dict],
        image: Image.Image,
    ) -> Rect | None:
        """Infer the left flyout cells when OCR misses the small 2nd glyph."""
        top_labels = (
            (1, ("sin", "sinh")),
            (2, ("cos", "cosh")),
            (3, ("tan", "tanh")),
        )
        top_row = []
        for column, labels in top_labels:
            word = cls._matching_word(words, labels)
            if word is None:
                continue
            box = word["bbox"]
            center_y = (box.y0 + box.y1) / 2
            if image.height * 0.4 < center_y < image.height * 0.75:
                top_row.append((
                    column,
                    (box.x0 + box.x1) / 2,
                    center_y,
                ))
        if len(top_row) < 2:
            return None

        top_row.sort()
        pitches = [
            (right[1] - left[1]) / (right[0] - left[0])
            for left, right in zip(top_row, top_row[1:])
        ]
        column_pitch = median(pitches)
        top_center_y = median(item[2] for item in top_row)
        row_pitch = image.height * _FLYOUT_ROW_PITCH
        for column, labels in (
            (1, ("sec", "sech")),
            (2, ("csc", "csch")),
            (3, ("cot", "coth")),
        ):
            word = cls._matching_word(words, labels)
            if word is None:
                continue
            box = word["bbox"]
            center_y = (box.y0 + box.y1) / 2
            if (top_center_y + image.height * 0.04
                    < center_y <= top_center_y + image.height * 0.16):
                row_pitch = center_y - top_center_y
                break

        left_column_center = (
            top_row[0][1] - top_row[0][0] * column_pitch)
        center_y = (
            top_center_y
            + (row_pitch if key == "hypShiftButton" else 0)
        )
        half_width = max(1, round(column_pitch * 0.47))
        half_height = max(1, round(row_pitch * 0.47))
        return Rect(
            round(left_column_center) - half_width,
            round(center_y) - half_height,
            round(left_column_center) + half_width,
            round(center_y) + half_height,
        )

    @staticmethod
    def _display_rect(image: Image.Image) -> Rect:
        scale = image.height / 541
        return Rect(
            round(image.width * _DISPLAY_LEFT),
            round(image.height * _DISPLAY_TOP),
            image.width - round((1 - _DISPLAY_RIGHT) * 959 * scale),
            round(image.height * _DISPLAY_BOTTOM),
        )

    @staticmethod
    def _display_word(words: list[dict], image: Image.Image) -> dict | None:
        calibrated = CalculatorVisualTargetFinder._display_rect(image)
        candidates = []
        for word in words:
            bbox = word["bbox"]
            center_x = (bbox.x0 + bbox.x1) / 2
            center_y = (bbox.y0 + bbox.y1) / 2
            if not _NUMBER.fullmatch(word["text"].replace(" ", "")):
                continue
            in_calibrated = (
                calibrated.x0 <= center_x < calibrated.x1
                and calibrated.y0 <= center_y < calibrated.y1
            )
            # Полоса дисплея — второй источник кандидатов, БЕЗ гейта по
            # ширине окна: калибровка дрейфует на других геометриях
            # (2026-11-16: оконное 1136x676, «0» при x=772 правее
            # калибровки до x=726). Числа журнала/памяти в доке
            # отсекаются ВЫСОТОЙ ШРИФТА: цифры результата занимают
            # ~0.5 высоты калиброванной полосы, мелкий текст дока —
            # ~0.15–0.27 (числа журнала уводили display_word в док,
            # OCR читал «, 049 110» вместо результата). x >= 0.3w и
            # y в [0.1h, 0.34h] отсекают шапку и кнопки пада.
            min_height = (calibrated.y1 - calibrated.y0) * 0.4
            in_band = (
                center_x >= image.width * 0.3
                and (bbox.y1 - bbox.y0) >= min_height
                and image.height * 0.1 <= center_y <= image.height * 0.34
            )
            if in_calibrated or in_band:
                candidates.append(dict(word))
        if not candidates:
            return None

        candidates.sort(key=lambda word: (
            (word["bbox"].y0 + word["bbox"].y1) / 2,
            word["bbox"].x0,
        ))
        rows: list[list[dict]] = []
        for word in candidates:
            center_y = (word["bbox"].y0 + word["bbox"].y1) / 2
            row = next((
                existing for existing in rows
                if abs(
                    center_y
                    - (existing[-1]["bbox"].y0
                       + existing[-1]["bbox"].y1) / 2
                ) <= max(3, round(image.height * 0.015))
            ), None)
            if row is None:
                rows.append([word])
            else:
                row.append(word)

        row = min(
            rows,
            key=lambda items: abs(
                (items[0]["bbox"].y0 + items[0]["bbox"].y1) / 2
                - image.height * 0.24
            ),
        )
        row.sort(key=lambda word: word["bbox"].x0)
        joined = [row[0]]
        for word in row[1:]:
            previous = joined[-1]
            gap = word["bbox"].x0 - previous["bbox"].x1
            if gap <= max(8, round((previous["bbox"].y1
                                    - previous["bbox"].y0) * 1.5)):
                previous["text"] += word["text"]
                previous["bbox"] = Rect(
                    previous["bbox"].x0,
                    min(previous["bbox"].y0, word["bbox"].y0),
                    word["bbox"].x1,
                    max(previous["bbox"].y1, word["bbox"].y1),
                )
                previous["confidence"] = min(
                    previous["confidence"], word["confidence"])
            else:
                joined.append(word)
        return max(
            joined,
            key=lambda word: (
                -abs((word["bbox"].y0 + word["bbox"].y1) / 2
                     - image.height * 0.24),
                word["confidence"],
                len(word["text"]),
            ),
        )

    @classmethod
    def _display_target_rect(
        cls,
        image: Image.Image,
        words: list[dict],
    ) -> Rect:
        word = cls._display_word(words, image)
        calibrated = cls._display_rect(image)
        if word is None:
            return calibrated
        center_x = (word["bbox"].x0 + word["bbox"].x1) / 2
        center_y = (word["bbox"].y0 + word["bbox"].y1) / 2
        if (calibrated.x0 <= center_x < calibrated.x1
                and calibrated.y0 <= center_y < calibrated.y1):
            return calibrated

        height = max(round(image.height * 0.087), word["bbox"].y1
                     - word["bbox"].y0)
        center_y = (word["bbox"].y0 + word["bbox"].y1) / 2
        top = max(0, round(center_y - height / 2))
        bottom = min(image.height, top + height)
        text = re.sub(r"\s+", "", word["text"])
        width = max(
            round(height * 2.5),
            round(len(text) * height * 0.58 + height),
        )
        right = min(
            image.width,
            word["bbox"].x1 + max(2, round(height * 0.04)),
        )
        return Rect(max(0, right - width), top, right, bottom)

    def find(self, target: Target) -> Rect | None:
        key = self._target_key(target)
        frame = self._frame()
        if frame is None:
            self._record(key, None, "foreground Calculator window not found")
            return None
        window_rect, image, words = frame

        local: Rect | None = None
        if key == "equalButton":
            local = next(iter(find_equals_buttons(image)), None)
        elif key == "TogglePaneButton":
            local = next(iter(find_calculator_menu_icons(image)), None)
        elif key == "CalculatorResults":
            local = self._display_target_rect(image, words)
        elif key in ("trigShiftButton", "hypShiftButton"):
            local = self._flyout_shift_cell(key, words, image)
        elif key in _LABELS:
            word = self._target_word(key, words, image)
            local = word["bbox"] if word else None
        if local is None:
            self._record(key, None, "visual target not detected")
            return None
        screen_rect = Rect(
            local.x0 + window_rect.x0,
            local.y0 + window_rect.y0,
            local.x1 + window_rect.x0,
            local.y1 + window_rect.y0,
        )
        self._record(key, screen_rect, "detected")
        return screen_rect

    def _record(
        self, key: str | None, rect: Rect | None, reason: str,
    ) -> None:
        if key is None:
            return
        self.observations[key] = {
            "found": rect is not None,
            "reason": reason,
            "bbox": (
                [rect.x0, rect.y0, rect.x1, rect.y1]
                if rect is not None else None
            ),
        }

    def read_text(self, target: Target) -> str | None:
        key = self._target_key(target)
        if key == "CalculatorResults":
            last_empty: DisplayOcrNoTextError | None = None
            for attempt in range(3):
                frame = self._frame()
                if frame is None:
                    return None
                image, words = frame[1], frame[2]
                word = self._display_word(words, image)
                display = self._display_target_rect(image, words)
                if word is not None:
                    # Зона чтения не может быть уже найденного числа:
                    # калибровка снята с одной геометрии окна и на других
                    # отрезает правый край результата (2026-11-16:
                    # «0,766…» обрезался по x=726, OCR читал огрызок
                    # «,00044445 110 0550»). Расширяем на глиф с полем.
                    word_box = word["bbox"]
                    pad = max(4, round((word_box.y1 - word_box.y0) * 0.3))
                    display = Rect(
                        min(display.x0, word_box.x0 - pad),
                        min(display.y0, word_box.y0 - pad),
                        max(display.x1, word_box.x1 + pad),
                        max(display.y1, word_box.y1 + pad),
                    )
                else:
                    # PSM 11 иногда не видит крупный одиночный глиф
                    # внутри рамки дисплея (кейс 2026-11-18: результат
                    # «6» после 2+2*2) — тогда кроп = голая калибровка,
                    # у которой верх/право уже глифа. Поля 12%/25%
                    # покрывают выступы без найденного слова.
                    pad_x = round((display.x1 - display.x0) * 0.12)
                    pad_y = round((display.y1 - display.y0) * 0.25)
                    display = Rect(
                        max(0, display.x0 - pad_x),
                        max(0, display.y0 - pad_y),
                        min(image.width, display.x1 + pad_x),
                        min(image.height, display.y1 + pad_y),
                    )
                visible_text = word["text"] if word else ""
                normalized_text = re.sub(r"\s+", "", visible_text)
                expected_width = max(
                    round((display.y1 - display.y0) * 2.5),
                    round(
                        len(normalized_text) * (display.y1 - display.y0)
                        * 0.58 + (display.y1 - display.y0)
                    ),
                )
                crop_left = max(display.x0, display.x1 - expected_width)
                crop = image.crop((
                    crop_left, display.y0, display.x1, display.y1))
                try:
                    return self._display_reader(self._executable, crop)
                except DisplayOcrNoTextError as exc:
                    last_empty = exc
                    if attempt < 2:
                        self._frame_at = 0
                        time.sleep(0.12)
                except DisplayOcrError as exc:
                    raise VisualTargetFinderError(
                        f"could not read Calculator display visually: {exc}"
                    ) from exc
                finally:
                    crop.close()
            raise VisualTargetFinderError(
                "could not read Calculator display visually after three "
                f"fresh captures: {last_empty}"
            ) from last_empty

        frame = self._frame()
        if frame is None:
            return None
        image, words = frame[1], frame[2]
        if key == "TogglePaneButton":
            left_limit = image.width * 0.28
            nav_visible = any(
                (word["bbox"].x0 + word["bbox"].x1) / 2 < left_limit
                and word["bbox"].y0 > image.height * 0.15
                and any(
                    _normalise(label) in _normalise(word["text"])
                    for label in _NAV_LABELS
                )
                for word in words
            )
            if nav_visible:
                return "Close navigation"
            header_visible = any(
                (word["bbox"].x0 + word["bbox"].x1) / 2 < left_limit
                and word["bbox"].y0 < image.height * 0.15
                and any(
                    _normalise(label) in _normalise(word["text"])
                    for label in _HEADER_LABELS
                )
                for word in words
            )
            return "Open navigation" if header_visible else None
        if key in _LABELS:
            word = self._target_word(key, words, image)
            return word["text"] if word else None
        return None

    def find_in_foreground(self, target: Target) -> Rect | None:
        return self.find(target)

    def read_text_in_foreground(self, target: Target) -> str | None:
        return self.read_text(target)

    def read_toggle_in_foreground(self, target: Target) -> bool | None:
        rect = self.find(target)
        frame = self._frame()
        if rect is None or frame is None:
            return None
        window_rect = frame[0]
        image = frame[1]
        local = Rect(
            max(0, rect.x0 - window_rect.x0 - 6),
            max(0, rect.y0 - window_rect.y0 - 6),
            min(image.width, rect.x1 - window_rect.x0 + 6),
            min(image.height, rect.y1 - window_rect.y0 + 6),
        )
        if local.x1 <= local.x0 or local.y1 <= local.y0:
            return None
        return is_blue_highlighted(image, local)

    def debug_state(self) -> str:
        frame = self._frame()
        if frame is None:
            return "Calculator window not found by Win32 title"
        rect, image, words = frame
        return (
            f"window={rect}; title-source=Win32; "
            f"image={image.size}; ocr-words={len(words)}; "
            "locator=visual-no-uia"
        )
