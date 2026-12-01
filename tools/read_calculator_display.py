"""Read the currently focused Calculator display using UIA bounds + Tesseract."""
from __future__ import annotations

import sys
import time

from neuro.body.dpi import make_dpi_aware
from neuro.body.display_ocr import DisplayOcrError, TesseractDisplayReader
from neuro.body.locator import Target
from neuro.body.uia_locator import UiaTargetFinder


def main() -> int:
    make_dpi_aware()
    import win32gui

    print("Переключись на окно Калькулятора; проверка начнётся через 5 секунд.")
    time.sleep(5)

    foreground = win32gui.GetForegroundWindow()
    title = win32gui.GetWindowText(foreground) if foreground else ""
    if not any(name in (title or "").casefold()
               for name in ("калькулятор", "calculator")):
        print(
            "ERROR: focus the Calculator window before running this probe; "
            f"foreground is {title!r}.",
            file=sys.stderr,
        )
        return 2

    finder = UiaTargetFinder()
    rect = finder.find_in_foreground(
        Target(automation_id="CalculatorResults")
    )
    if rect is None:
        detail = getattr(finder, "_last_fg_error", "")
        print(
            "ERROR: CalculatorResults bounds were not found in the "
            f"foreground window. {detail}",
            file=sys.stderr,
        )
        return 2

    try:
        text = TesseractDisplayReader().read(rect)
    except DisplayOcrError as exc:
        print(
            f"ERROR: display OCR failed: {exc}; "
            f"foreground={title!r}; bbox="
            f"({rect.x0}, {rect.y0}, {rect.x1}, {rect.y1})",
            file=sys.stderr,
        )
        return 2

    print(
        f"OCR={text!r}; bbox=({rect.x0}, {rect.y0}, "
        f"{rect.x1}, {rect.y1})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
