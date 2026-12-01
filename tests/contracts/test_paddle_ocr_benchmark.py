"""Contract tests for tools.benchmark_paddle_ocr.

Run in the main venv WITHOUT paddle installed: the module imports
paddleocr lazily, these tests inject a fake engine.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image

from tools import benchmark_paddle_ocr as bp


class FakeEngine:
    """PaddleOCR 3.x Result-style predict; records every call."""

    def __init__(self, texts: dict[str, str], style: str = "3x") -> None:
        self._texts = texts
        self._style = style
        self.calls: list[str] = []

    def predict(self, path):
        key = str(path)
        self.calls.append(key)
        text = self._texts.get(Path(key).name, self._texts.get(key, ""))
        if self._style == "3x":
            return [{"rec_texts": [text], "rec_scores": [0.98]}]
        # PaddleOCR 2.x style: result[0] is a list of [box, (text, score)]
        return [[[[[0, 0], [10, 0], [10, 10], [0, 10]], (text, 0.9)]]]


def _make_crop(path: Path, blank: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (48, 24), (255, 255, 255))
    if not blank:
        for x in range(8, 40):
            for y in range(6, 18):
                image.putpixel((x, y), (20, 20, 20))
    image.save(path)
    return path


def _record(tmp_path: Path, stem: str, glyph: str, blank: bool = False) -> dict:
    path = _make_crop(tmp_path / "crops" / f"{stem}.png", blank=blank)
    return {
        "frame": stem,
        "scale": "100%",
        "automation_id": f"{stem}Button",
        "expected_glyph": glyph,
        "crop": f"crops/{stem}.png",
        "path": path,
    }


def test_exact_match_and_cer_scored(tmp_path):
    good = _record(tmp_path, "zero", "0")
    bad = _record(tmp_path, "one", "1")
    engines = {"en": FakeEngine({"zero.png": "0", "one.png": "7"})}
    results, blank = bp.score_records([good, bad], engines, "rec_only")
    assert blank == []
    assert [item["exact_match"] for item in results] == [True, False]
    assert results[1]["character_error_rate"] == 1.0
    summary = bp.summarize(results, blank)
    assert summary["total"] == 2
    assert summary["exact_match_count"] == 1
    assert summary["exact_match_rate"] == 0.5
    assert summary["mean_character_error_rate"] == 0.5


def test_blank_crops_excluded_from_scoring(tmp_path):
    visible = _record(tmp_path, "vis", "5")
    hidden = _record(tmp_path, "hid", "5", blank=True)
    engines = {"en": FakeEngine({"vis.png": "5", "hid.png": "5"})}
    results, blank = bp.score_records([visible, hidden], engines, "det+rec")
    assert len(results) == 1
    assert [item["automation_id"] for item in blank] == ["hidButton"]
    assert results[0]["exact_match"] is True


def test_cyrillic_glyph_routed_to_cyrillic_engine(tmp_path):
    record = _record(tmp_path, "trig", "Тригонометрия")
    en = FakeEngine({})
    cyrillic = FakeEngine({"trig.png": "тригонометрия"})
    results, _ = bp.score_records(
        [record], {"en": en, "cyrillic": cyrillic}, "rec_only")
    assert results[0]["language"] == "cyrillic"
    assert results[0]["exact_match"] is True
    assert en.calls == []
    assert cyrillic.calls


def test_cyrillic_falls_back_to_en_when_model_unavailable(tmp_path):
    record = _record(tmp_path, "trig", "Тригонометрия")
    en = FakeEngine({"trig.png": "trig"})
    results, _ = bp.score_records(
        [record], {"en": en, "cyrillic": None}, "rec_only")
    assert results[0]["language"] == "en"


def test_warmup_runs_untimed_then_every_crop_scored_once(tmp_path):
    records = [
        _record(tmp_path, f"c{i}", "1") for i in range(bp.WARMUP_CROPS + 3)
    ]
    engines = {"en": FakeEngine({f"c{i}.png": "1" for i in range(8)})}
    results, _ = bp.score_records(records, engines, "det+rec")
    assert len(results) == len(records)
    assert [item["frame"] for item in results] == [
        f"c{i}" for i in range(bp.WARMUP_CROPS + 3)]
    # прогрев (5) + тайминговый проход (8): каждый кроп ровно по разу
    assert len(engines["en"].calls) == len(records) + bp.WARMUP_CROPS


def test_glyph_found_in_output_substring(tmp_path):
    record = _record(tmp_path, "log", "log")
    engines = {"en": FakeEngine({"log.png": "xlogy"})}
    results, _ = bp.score_records([record], engines, "rec_only")
    assert results[0]["exact_match"] is False
    assert results[0]["glyph_found_in_output"] is True


def test_predict_text_parses_2x_style_result():
    engine = FakeEngine({"a.png": "1"}, style="2x")
    text, score = bp.predict_text(engine, Path("a.png"))
    assert text == "1"
    assert score == 0.9


def test_summarize_schema_keys_complete(tmp_path):
    record = _record(tmp_path, "z", "2")
    engines = {"en": FakeEngine({"z.png": "2"})}
    results, blank = bp.score_records([record], engines, "rec_only")
    summary = bp.summarize(results, blank)
    for key in (
        "total", "exact_match_count", "exact_match_rate",
        "glyph_found_count", "glyph_found_rate",
        "mean_character_error_rate", "mean_elapsed_ms",
        "summary_by_target", "summary_by_scale",
        "invalid_blank", "failures", "results",
    ):
        assert key in summary, f"missing schema key: {key}"
    assert summary["summary_by_target"]["zButton"]["count"] == 1
    assert "path" not in summary["results"][0]
