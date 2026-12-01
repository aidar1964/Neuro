from __future__ import annotations

import pytest

from neuro.__main__ import _build_parser


def test_eyes_option_selects_ocr_mode():
    args = _build_parser().parse_args(
        ["--scenario", "calculator", "--eyes", "ocr"])

    assert args.scenario == "calculator"
    assert args.eyes == "ocr"


def test_eyes_option_selects_uia_mode():
    args = _build_parser().parse_args(
        ["--scenario", "calculator", "--eyes", "uia"])

    assert args.eyes == "uia"


def test_eyes_option_selects_vision_mode():
    args = _build_parser().parse_args(
        ["--scenario", "calculator", "--eyes", "vision"])

    assert args.eyes == "vision"


def test_eyes_option_rejects_unknown_mode():
    with pytest.raises(SystemExit):
        _build_parser().parse_args(
            ["--scenario", "calculator", "--eyes", "vlm"])
