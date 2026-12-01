from tools.benchmark_windows_ocr import (
    _canonical_text,
    _character_error_rate,
    _display_ground_truth,
)


def test_display_ground_truth_preserves_visible_thousands_separators():
    metadata = {
        "elements": [{
            "automation_id": "CalculatorResults",
            "name": "Отображать как 1\u00a0234\u00a0567",
        }],
    }

    assert _display_ground_truth(metadata, "large-number") == "1\u00a0234\u00a0567"


def test_display_ground_truth_preserves_decimal_comma_and_negative_sign():
    metadata = {
        "elements": [{
            "automation_id": "CalculatorResults",
            "name": "Отображать как −0,766",
        }],
    }

    assert _display_ground_truth(metadata, "signed-decimal") == "−0,766"


def test_normalization_ignores_grouping_spaces_but_keeps_numeric_symbols():
    assert _canonical_text("1\u00a0234 567") == "1234567"
    assert _canonical_text("−0,766") == "-0,766"


def test_character_error_rate_uses_normalized_strings():
    assert _character_error_rate("1234567", "1234567") == 0
    assert _character_error_rate("-0,766", "-0,76") == 1 / 6
