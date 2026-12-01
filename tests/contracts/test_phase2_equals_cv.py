from __future__ import annotations

import json

from PIL import Image, ImageDraw

from tools.benchmark_equals_cv import (
    _frame_result,
    _summarize_hard_negatives,
)


def _write_negative_frame(path, with_equals: bool) -> None:
    image = Image.new("RGB", (320, 180), (245, 245, 245))
    if with_equals:
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle(
            (80, 70, 200, 104), radius=8, fill=(0, 103, 192))
        draw.line((133, 85, 147, 85), fill=(240, 243, 249))
        draw.line((133, 90, 147, 90), fill=(240, 243, 249))
    image.save(path.with_suffix(".png"))
    path.write_text(
        json.dumps({
            "sample_type": "hard_negative_full_screen",
            "screen_size": [320, 180],
        }),
        encoding="utf-8",
    )


def test_equals_benchmark_scores_full_screen_hard_negative(tmp_path):
    metadata_path = tmp_path / "hard-negative.json"
    _write_negative_frame(metadata_path, with_equals=False)

    result = _frame_result(metadata_path)

    assert result is not None
    assert result["sample_type"] == "hard_negative_full_screen"
    assert result["candidate_count"] == 0
    assert result["false_positive"] is False
    assert _summarize_hard_negatives([result]) == {
        "frames": 1,
        "false_positive_frames": 0,
        "false_positive_candidates": 0,
        "false_positive_rate": 0.0,
    }


def test_equals_benchmark_counts_detector_output_on_negative_frame(tmp_path):
    metadata_path = tmp_path / "hard-negative.json"
    _write_negative_frame(metadata_path, with_equals=True)

    result = _frame_result(metadata_path)

    assert result is not None
    assert result["candidate_count"] == 1
    assert result["false_positive"] is True
    assert _summarize_hard_negatives([result])["false_positive_rate"] == 1.0
