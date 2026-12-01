from __future__ import annotations

from tools.benchmark_screen_ocr import _score_frame, _summarize


def _element(aid: str, bbox: list[int], in_frame: bool = True) -> dict:
    return {
        "automation_id": aid,
        "bbox_local": bbox,
        "in_frame": in_frame,
    }


def test_screen_ocr_scores_only_verified_targets_and_checks_bbox():
    metadata = {
        "verified_elements": ["cosButton", "equalButton"],
        "elements": [
            _element("cosButton", [100, 200, 140, 230]),
            _element("equalButton", [300, 200, 340, 230]),
            _element("trigButton", [200, 200, 260, 230]),
        ],
    }
    words = [
        {"text": "COS", "bbox": [110, 207, 130, 222], "confidence": 90.0},
        {"text": "=", "bbox": [310, 210, 320, 212], "confidence": 80.0},
        {"text": "=", "bbox": [500, 210, 510, 212], "confidence": 75.0},
    ]

    results = _score_frame(metadata, words)

    assert [result["automation_id"] for result in results] == [
        "cosButton", "equalButton"]
    assert results[0]["found"] is True
    assert results[0]["false_match_count"] == 0
    assert results[1]["found"] is True
    assert results[1]["false_match_count"] == 1
    assert results[0]["best_bbox_iou"] > 0


def test_screen_ocr_summary_splits_scale_and_target():
    results = [
        {"scale": "100%", "automation_id": "cosButton", "found": True,
         "false_match_count": 0, "best_bbox_iou": 0.5, "elapsed_ms": 42.0},
        {"scale": "125%", "automation_id": "cosButton", "found": False,
         "false_match_count": 1, "best_bbox_iou": 0.0, "elapsed_ms": 38.0},
    ]

    summary = _summarize(results)

    assert summary["100%:cosButton"]["localization_rate"] == 1.0
    assert summary["125%:cosButton"]["localization_rate"] == 0.0
    assert summary["125%:cosButton"]["false_match_count"] == 1
