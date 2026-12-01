from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from PIL import Image

from neuro.body.display_ocr import DisplayOcrError, TesseractDisplayReader
from neuro.body.locator import Rect


def test_reader_passes_captured_png_to_tesseract(monkeypatch):
    calls = {}

    def fake_run(args, **kwargs):
        calls["args"] = args
        calls["input"] = kwargs["input"]
        calls["check"] = kwargs["check"]
        return SimpleNamespace(
            returncode=0,
            stdout=b"1 234 567\n",
            stderr=b"",
        )

    monkeypatch.setattr("neuro.body.display_ocr.subprocess.run", fake_run)
    reader = TesseractDisplayReader(
        executable="tesseract-test",
        capture_region=lambda _rect: Image.new("RGB", (100, 40), "white"),
    )

    assert reader.read(Rect(10, 20, 110, 60)) == "1 234 567"
    assert calls["args"][:3] == ["tesseract-test", "stdin", "stdout"]
    assert "--psm" in calls["args"]
    assert calls["args"][calls["args"].index("--psm") + 1] == "7"
    assert calls["check"] is False
    with Image.open(io.BytesIO(calls["input"])) as image:
        assert image.size == (100, 40)


def test_reader_surfaces_tesseract_failure(monkeypatch):
    monkeypatch.setattr(
        "neuro.body.display_ocr.subprocess.run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=1,
            stdout=b"",
            stderr=b"missing language data",
        ),
    )
    reader = TesseractDisplayReader(
        executable="tesseract-test",
        capture_region=lambda _rect: Image.new("RGB", (100, 40), "white"),
    )

    with pytest.raises(DisplayOcrError, match="missing language data"):
        reader.read(Rect(0, 0, 100, 40))


def test_reader_rejects_empty_ocr_result(monkeypatch):
    monkeypatch.setattr(
        "neuro.body.display_ocr.subprocess.run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout=b" \n",
            stderr=b"",
        ),
    )
    reader = TesseractDisplayReader(
        executable="tesseract-test",
        capture_region=lambda _rect: Image.new("RGB", (100, 40), "white"),
    )

    with pytest.raises(DisplayOcrError, match="returned no text"):
        reader.read(Rect(0, 0, 100, 40))


def test_reader_rejects_invalid_rect_before_capture():
    reader = TesseractDisplayReader(
        executable="tesseract-test",
        capture_region=lambda _rect: pytest.fail("must not capture"),
    )

    with pytest.raises(DisplayOcrError, match="invalid dimensions"):
        reader.read(Rect(10, 20, 10, 60))


def test_reader_capability_check_requires_tesseract_5_and_english(
    monkeypatch,
):
    responses = iter((
        SimpleNamespace(
            returncode=0,
            stdout=b"tesseract v5.5.3\n",
            stderr=b"",
        ),
        SimpleNamespace(
            returncode=0,
            stdout=b"List of available languages (3):\neng\nrus\n",
            stderr=b"",
        ),
    ))
    monkeypatch.setattr(
        "neuro.body.display_ocr.subprocess.run",
        lambda *_args, **_kwargs: next(responses),
    )
    reader = TesseractDisplayReader(executable="tesseract-test")

    reader.check_capabilities()


def test_reader_capability_check_accepts_multiple_languages(monkeypatch):
    responses = iter((
        SimpleNamespace(
            returncode=0,
            stdout=b"tesseract v5.5.3\n",
            stderr=b"",
        ),
        SimpleNamespace(
            returncode=0,
            stdout=b"eng\nrus\n",
            stderr=b"",
        ),
    ))
    monkeypatch.setattr(
        "neuro.body.display_ocr.subprocess.run",
        lambda *_args, **_kwargs: next(responses),
    )
    reader = TesseractDisplayReader(executable="tesseract-test")

    reader.check_capabilities(("eng", "rus"))


@pytest.mark.parametrize(
    ("version_output", "languages_output", "message"),
    [
        (b"tesseract v4.1.1\n", b"eng\n", "Tesseract 5+"),
        (b"tesseract v5.5.3\n", b"rus\n", "eng"),
    ],
)
def test_reader_capability_check_rejects_missing_requirements(
    monkeypatch, version_output, languages_output, message,
):
    responses = iter((
        SimpleNamespace(
            returncode=0,
            stdout=version_output,
            stderr=b"",
        ),
        SimpleNamespace(
            returncode=0,
            stdout=languages_output,
            stderr=b"",
        ),
    ))
    monkeypatch.setattr(
        "neuro.body.display_ocr.subprocess.run",
        lambda *_args, **_kwargs: next(responses),
    )
    reader = TesseractDisplayReader(executable="tesseract-test")

    with pytest.raises(DisplayOcrError, match=message):
        reader.check_capabilities()
