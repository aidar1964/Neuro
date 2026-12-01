"""Read a rectangular screen region with the local Tesseract executable."""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

from PIL import Image

from neuro.body.locator import Rect


class DisplayOcrError(RuntimeError):
    """The display could not be captured or recognized."""


class DisplayOcrNoTextError(DisplayOcrError):
    """OCR completed successfully but found no display text."""


def _find_tesseract() -> str:
    configured = os.environ.get("TESSERACT_CMD")
    if configured:
        executable = Path(configured)
        if not executable.is_file():
            raise DisplayOcrError(
                f"TESSERACT_CMD does not point to a file: {configured}"
            )
        return str(executable)

    on_path = shutil.which("tesseract")
    if on_path:
        return on_path

    if os.name == "nt":
        candidates = (
            Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            / "Tesseract-OCR"
            / "tesseract.exe",
            Path(os.environ.get("ProgramFiles(x86)",
                                r"C:\Program Files (x86)"))
            / "Tesseract-OCR"
            / "tesseract.exe",
        )
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)

    raise DisplayOcrError(
        "Tesseract executable not found; install Tesseract or set "
        "TESSERACT_CMD to its executable path."
    )


def _capture_region(rect: Rect) -> Image.Image:
    width = rect.x1 - rect.x0
    height = rect.y1 - rect.y0
    if width <= 0 or height <= 0:
        raise DisplayOcrError(
            f"display rectangle has invalid dimensions: {rect}"
        )

    import mss

    try:
        with mss.MSS() as capture:
            raw = capture.grab({
                "left": rect.x0,
                "top": rect.y0,
                "width": width,
                "height": height,
            })
    except Exception as exc:
        raise DisplayOcrError(
            f"could not capture display rectangle {rect}: {exc}"
        ) from exc

    return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")


class TesseractDisplayReader:
    """Read a numeric Calculator display crop; never falls back to UIA text."""

    def __init__(
        self,
        executable: str | None = None,
        capture_region: Callable[[Rect], Image.Image] | None = None,
        page_segmentation_mode: int = 7,
    ) -> None:
        self._executable = executable or _find_tesseract()
        self._capture_region = capture_region or _capture_region
        self._page_segmentation_mode = page_segmentation_mode

    def check_capabilities(
        self, required_languages: tuple[str, ...] = ("eng",),
    ) -> None:
        """Fail early unless Tesseract 5+ and requested traineddata are ready."""
        try:
            version = subprocess.run(
                [self._executable, "--version"],
                capture_output=True,
                check=False,
                timeout=5,
            )
            languages = subprocess.run(
                [self._executable, "--list-langs"],
                capture_output=True,
                check=False,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DisplayOcrError(
                f"could not check Tesseract capabilities at "
                f"{self._executable!r}: {exc}"
            ) from exc

        version_output = (
            version.stdout.decode("utf-8", errors="replace").strip()
        )
        version_output += "\n" + version.stderr.decode(
            "utf-8", errors="replace").strip()
        match = re.search(
            r"tesseract\s+v?(\d+)", version_output, re.IGNORECASE)
        if version.returncode or match is None or int(match.group(1)) < 5:
            details = version_output or "version output unavailable"
            raise DisplayOcrError(
                f"Tesseract 5+ is required; received {details!r}"
            )

        language_output = languages.stdout.decode(
            "utf-8", errors="replace"
        ).splitlines()
        missing_languages = [
            language for language in required_languages
            if language not in language_output
        ]
        if languages.returncode or missing_languages:
            details = languages.stderr.decode(
                "utf-8", errors="replace").strip()
            raise DisplayOcrError(
                "Tesseract language data missing: "
                + ", ".join(missing_languages)
                + (f": {details}" if details else "")
            )

    def read(self, rect: Rect) -> str:
        if rect.x1 <= rect.x0 or rect.y1 <= rect.y0:
            raise DisplayOcrError(
                f"display rectangle has invalid dimensions: {rect}"
            )
        image = self._capture_region(rect)
        image_buffer = io.BytesIO()
        image.save(image_buffer, format="PNG")
        try:
            process = subprocess.run(
                [
                    self._executable,
                    "stdin",
                    "stdout",
                    "--oem",
                    "1",
                    "--psm",
                    str(self._page_segmentation_mode),
                    "-l",
                    "eng",
                    "-c",
                    "tessedit_char_whitelist=0123456789.,-+ ",
                ],
                input=image_buffer.getvalue(),
                capture_output=True,
                check=False,
            )
        except OSError as exc:
            raise DisplayOcrError(
                f"could not start Tesseract at {self._executable!r}: {exc}"
            ) from exc
        finally:
            image.close()

        if process.returncode:
            details = process.stderr.decode("utf-8", errors="replace").strip()
            raise DisplayOcrError(
                f"Tesseract exited with code {process.returncode}: "
                f"{details or 'no error details'}"
            )

        text = process.stdout.decode("utf-8", errors="replace").strip()
        if not text:
            raise DisplayOcrNoTextError(
                "Tesseract returned no text for the Calculator display."
            )
        return text
