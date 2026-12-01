from __future__ import annotations

import json

import pytest

from tools.target_artifacts import (
    DEFAULT_CROP_AIDS,
    ArtifactError,
    GLYPHS,
    crop_targets,
    element_region,
    mark_verified,
    unique_elements,
)


def _write_frame(root, name, elements, size=(200, 100), extra=None):
    from PIL import Image

    png = root / f"{name}.png"
    png.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (30, 30, 30)).save(png)
    metadata = {
        "frame": name,
        "screen_size": list(size),
        "scale_declared": "100%",
        "dpi_measured": 96,
        "flags": {"flyout_open": False},
        "elements": elements,
        "verified_elements": [],
    }
    metadata.update(extra or {})
    (root / f"{name}.json").write_text(
        json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    return png


def _element(aid, bbox, *, in_frame=True, name="x"):
    return {
        "automation_id": aid,
        "name": name,
        "bbox": bbox,
        "bbox_local": bbox,
        "in_frame": in_frame,
    }


def test_unique_elements_keeps_first_in_frame_per_aid():
    metadata = {"elements": [
        _element("", [0, 0, 10, 10]),
        _element("equalButton", [1, 1, 5, 5]),
        _element("equalButton", [2, 2, 6, 6]),
        _element("trigButton", [7, 7, 8, 8], in_frame=False),
    ]}
    unique = unique_elements(metadata)
    assert set(unique) == {"equalButton"}
    assert unique["equalButton"]["bbox_local"] == [1, 1, 5, 5]


def test_element_region_clamps_margin_to_image():
    region = element_region(
        _element("cosButton", [0, 0, 10, 10]), (50, 40), margin=8)
    assert region == (0, 0, 18, 18)
    region = element_region(
        _element("cosButton", [45, 35, 60, 55]), (50, 40), margin=8)
    assert region == (37, 27, 50, 40)


def test_default_crop_targets_carry_glyph_status():
    assert "cosButton" in DEFAULT_CROP_AIDS
    assert GLYPHS["cosButton"] == "cos"
    assert GLYPHS["minusButton"] is None
    assert all(
        GLYPHS[f"num{digit}Button"] == str(digit) for digit in range(10)
    )


def test_angle_unit_glyphs_match_verified_visible_text():
    # UIA exposes only the active angle-unit button; visible glyphs are
    # the abbreviations DEG/RAD, not the localized words (dataset 2026-10-03).
    assert GLYPHS["degButton"] == "DEG"
    assert GLYPHS["radButton"] == "RAD"
    assert GLYPHS["Header"] == "Инженерный"


def test_crop_targets_writes_crops_and_manifest(tmp_path):
    frames = [
        _write_frame(tmp_path, "frame_a", [
            _element("equalButton", [10, 10, 30, 40], name="Равно"),
            _element("num4Button", [50, 10, 60, 40], name="Четыре"),
        ]),
        _write_frame(tmp_path, "frame_b", [
            _element("equalButton", [12, 12, 32, 42], name="Равно"),
        ]),
    ]
    manifest = crop_targets(
        frames, ("equalButton", "num4Button", "cosButton"), tmp_path / "out")

    by_frame = {entry["frame"]: entry for entry in manifest["frames"]}
    assert [c["crop"] for c in by_frame["frame_a"]["crops"]] == [
        "frame_a/equalButton.png", "frame_a/num4Button.png"]
    assert (tmp_path / "out" / "frame_a" / "equalButton.png").exists()
    assert (tmp_path / "out" / "frame_b" / "num4Button.png").exists() is False

    equal = by_frame["frame_a"]["crops"][0]
    assert equal["expected_glyph"] == "="
    assert equal["glyph_status"] == "expected"
    written = json.loads(
        (tmp_path / "out" / "manifest.json").read_text(encoding="utf-8"))
    assert written["targets"] == [
        "equalButton", "num4Button", "cosButton"]


def test_crop_records_unconfirmed_glyphs_explicitly(tmp_path):
    frame = _write_frame(tmp_path, "frame_c", [
        _element("minusButton", [10, 10, 30, 40]),
        _element("unknownTarget", [40, 10, 60, 40]),
    ])
    manifest = crop_targets(
        frame.parent and [frame],
        ("minusButton", "unknownTarget"), tmp_path / "out")
    crops = {c["automation_id"]: c for c in manifest["frames"][0]["crops"]}
    assert crops["minusButton"]["glyph_status"] == "unconfirmed"
    assert crops["minusButton"]["expected_glyph"] is None
    assert crops["unknownTarget"]["expected_glyph"] is None


def test_mark_verified_merges_and_preserves_fields(tmp_path):
    frame = _write_frame(tmp_path, "frame_d", [
        _element("equalButton", [10, 10, 30, 40]),
        _element("cosButton", [40, 10, 60, 40]),
    ], extra={"captured_at": "2026-10-03T00:00:00"})
    verified = mark_verified(frame, ["equalButton"])
    assert verified == ["equalButton"]
    verified = mark_verified(frame, ["cosButton", "equalButton"])
    assert verified == ["cosButton", "equalButton"]

    metadata = json.loads(
        (tmp_path / "frame_d.json").read_text(encoding="utf-8"))
    assert metadata["captured_at"] == "2026-10-03T00:00:00"
    assert metadata["frame"] == "frame_d"


def test_mark_verified_rejects_unknown_aids(tmp_path):
    frame = _write_frame(tmp_path, "frame_e", [
        _element("equalButton", [10, 10, 30, 40]),
    ])
    with pytest.raises(ArtifactError, match="unknown aids"):
        mark_verified(frame, ["missingButton"])
