"""Compare OCR benchmarks (Tesseract vs PaddleOCR) and print the verdict.

The decision criteria are fixed BEFORE the runs (plan.md, one source of
truth here): buttons — Paddle replaces Tesseract when accuracy is at
least +10 pp and mean time <= 150 ms/crop; partial (accuracy-critical
spots only) at +10 pp with 150–300 ms; screen localization — adopt when
localization >= 90%, false matches <= Tesseract's, <= 500 ms/frame.
The verdict is computed by code, not by eye.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

if __package__:
    from .benchmark_paddle_ocr import DATASET
else:
    from benchmark_paddle_ocr import DATASET

OUTPUT_DEFAULT = DATASET / "ocr_comparison.json"

CRITERIA = {
    "button_replace_accuracy_pp": 10.0,
    "button_replace_max_ms": 150.0,
    "button_partial_max_ms": 300.0,
    "screen_localization_rate": 0.9,
    "screen_max_false_matches": 2,
    "screen_max_frame_ms": 500.0,
}


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _median_ms(doc: dict) -> float:
    """Медиана per-crop elapsed_ms по сырым результатам (среднее шумит
    от фоновой нагрузки машины; медиана — устойчивее)."""
    results = doc.get("results") or []
    values = sorted(float(item["elapsed_ms"]) for item in results)
    if not values:
        return float(doc.get("mean_elapsed_ms", 0.0))
    mid = len(values) // 2
    return (values[mid] if len(values) % 2
            else (values[mid - 1] + values[mid]) / 2.0)


FOCUS_TARGETS = (
    "num0Button", "equalButton", "decimalSeparatorButton", "plusButton",
    "piButton", "shiftButton", "trigShiftButton", "radButton",
    "degButton", "logBaseEButton", "eulerButton", "Header", "Scientific",
    "trigButton",
)


def verdict_buttons(tess: dict, paddle: dict, criteria: dict) -> dict:
    """Решение по кнопочным кропам. paddle — уже выбранный режим
    (rec_only, если он есть — честный аналог Tesseract PSM 7/10)."""
    tess_rate = float(tess["exact_match_rate"])
    paddle_rate = float(paddle["exact_match_rate"])
    paddle_ms = float(paddle["mean_elapsed_ms"])
    delta_pp = round((paddle_rate - tess_rate) * 100, 2)
    if delta_pp >= criteria["button_replace_accuracy_pp"]:
        if paddle_ms <= criteria["button_replace_max_ms"]:
            verdict, reason = "replace", (
                f"Paddle +{delta_pp} п.п. точности при "
                f"{paddle_ms} мс/кроп (лимит "
                f"{criteria['button_replace_max_ms']} мс)")
        elif paddle_ms <= criteria["button_partial_max_ms"]:
            verdict, reason = "partial", (
                f"Paddle +{delta_pp} п.п., но {paddle_ms} мс/кроп "
                f"(лимит замены {criteria['button_replace_max_ms']} мс) — "
                f"брать там, где критична точность")
        else:
            verdict, reason = "keep_tesseract", (
                f"Paddle точнее (+{delta_pp} п.п.), но {paddle_ms} мс/кроп "
                f"слишком медленно для кнопок")
    elif paddle_rate < tess_rate:
        verdict, reason = "paddle_worse", (
            f"Paddle хуже на {abs(delta_pp)} п.п. точности — на кнопках "
            f"остаётся Tesseract")
    else:
        verdict, reason = "keep_tesseract", (
            f"Выигрыш {delta_pp} п.п. ниже порога "
            f"{criteria['button_replace_accuracy_pp']} п.п. — не менять")
    return {
        "delta_accuracy_pp": delta_pp,
        "tesseract_exact_rate": tess_rate,
        "tesseract_mean_ms": tess["mean_elapsed_ms"],
        "tesseract_median_ms": round(_median_ms(tess), 1),
        "tesseract_mean_cer": tess["mean_character_error_rate"],
        "paddle_exact_rate": paddle_rate,
        "paddle_mean_ms": paddle_ms,
        "paddle_median_ms": round(_median_ms(paddle), 1),
        "paddle_mean_cer": paddle["mean_character_error_rate"],
        "verdict": verdict,
        "reason": reason,
    }


def verdict_screen(tess: dict, paddle: dict, criteria: dict) -> dict:
    tess_rate = float(tess["localization_rate"])
    paddle_rate = float(paddle["localization_rate"])
    tess_false = int(tess["false_match_count"])
    paddle_false = int(paddle["false_match_count"])
    paddle_ms = float(paddle["mean_frame_elapsed_ms"])
    failed = []
    if paddle_rate < criteria["screen_localization_rate"]:
        failed.append(
            f"локализация {paddle_rate:.0%} < "
            f"{criteria['screen_localization_rate']:.0%}")
    if paddle_false > tess_false:
        failed.append(
            f"ложных матчей {paddle_false} > чем у Tesseract ({tess_false})")
    if paddle_ms > criteria["screen_max_frame_ms"]:
        failed.append(
            f"{paddle_ms:.0f} мс/кадр > {criteria['screen_max_frame_ms']} мс")
    adopt = not failed
    return {
        "tesseract_localization_rate": tess_rate,
        "tesseract_false_matches": tess_false,
        "tesseract_mean_iou": tess["mean_bbox_iou"],
        "paddle_localization_rate": paddle_rate,
        "paddle_false_matches": paddle_false,
        "paddle_mean_iou": paddle["mean_bbox_iou"],
        "paddle_mean_frame_ms": paddle_ms,
        "verdict": "adopt" if adopt else "keep_tesseract",
        "reason": (
            f"Paddle локализует {paddle_rate:.0%}, ложных {paddle_false} "
            f"(у Tesseract {tess_false}), {paddle_ms:.0f} мс/кадр — "
            f"проходит все пороги"
            if adopt else "Paddle не проходит экранные пороги: "
            + "; ".join(failed)
        ),
    }


def _per_target_table(tess: dict, paddle: dict) -> list[dict]:
    rows = []
    for aid, tess_stats in sorted(tess["summary_by_target"].items()):
        paddle_stats = paddle["summary_by_target"].get(aid)
        if paddle_stats is None:
            continue
        rows.append({
            "target": aid,
            "count": tess_stats["count"],
            "tesseract_exact_rate": tess_stats["exact_match_rate"],
            "paddle_exact_rate": paddle_stats["exact_match_rate"],
            "exact_delta_pp": round(
                (paddle_stats["exact_match_rate"]
                 - tess_stats["exact_match_rate"]) * 100, 2),
            "tesseract_ms": tess_stats["mean_elapsed_ms"],
            "paddle_ms": paddle_stats["mean_elapsed_ms"],
            "tesseract_cer": tess_stats["mean_character_error_rate"],
            "paddle_cer": paddle_stats["mean_character_error_rate"],
        })
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tesseract-button", type=Path,
        default=DATASET / "tesseract_button_benchmark.json")
    parser.add_argument(
        "--paddle-button", type=Path,
        default=DATASET / "paddle_button_benchmark.json")
    parser.add_argument(
        "--paddle-button-rec-only", type=Path,
        default=DATASET / "paddle_button_benchmark_rec_only.json")
    parser.add_argument(
        "--paddle-button-mobile", type=Path,
        default=DATASET / "paddle_button_benchmark_mobile.json")
    parser.add_argument(
        "--paddle-button-mobile-rec-only", type=Path,
        default=DATASET / "paddle_button_benchmark_mobile_rec_only.json")
    parser.add_argument(
        "--paddle-button-tiny", type=Path,
        default=DATASET / "paddle_button_benchmark_tiny.json")
    parser.add_argument(
        "--paddle-button-tiny-rec-only", type=Path,
        default=DATASET / "paddle_button_benchmark_tiny_rec_only.json")
    parser.add_argument(
        "--tesseract-screen", type=Path,
        default=DATASET / "tesseract_screen_ocr_benchmark.json")
    parser.add_argument(
        "--paddle-screen", type=Path,
        default=DATASET / "paddle_screen_ocr_benchmark.json")
    parser.add_argument(
        "--paddle-screen-mobile", type=Path,
        default=DATASET / "paddle_screen_ocr_benchmark_mobile.json")
    parser.add_argument(
        "--paddle-screen-tiny", type=Path,
        default=DATASET / "paddle_screen_ocr_benchmark_tiny.json")
    parser.add_argument(
        "--refresh-tesseract", action="store_true",
        help="re-run Tesseract button+screen benchmarks before comparing")
    parser.add_argument("--output", type=Path, default=OUTPUT_DEFAULT)
    args = parser.parse_args()

    if args.refresh_tesseract:
        for module in ("tools.benchmark_button_ocr",
                       "tools.benchmark_screen_ocr"):
            print(f"re-running: python -m {module}")
            subprocess.run(
                [sys.executable, "-m", module], check=True,
                cwd=str(DATASET.parents[2]))

    tess_button = _load(args.tesseract_button)

    button_variants = []
    for label, detrec_path, rec_path in (
        ("medium", args.paddle_button, args.paddle_button_rec_only),
        ("small", args.paddle_button_mobile,
         args.paddle_button_mobile_rec_only),
        ("tiny", args.paddle_button_tiny,
         args.paddle_button_tiny_rec_only),
    ):
        if not detrec_path.is_file():
            continue
        detrec = _load(detrec_path)
        rec_only = _load(rec_path) if rec_path.is_file() else None
        compared = rec_only or detrec
        button_variants.append({
            "variant": label,
            "comparison_target": "rec_only" if rec_only else "det+rec",
            "det_rec": {
                "exact_match_rate": detrec["exact_match_rate"],
                "glyph_found_rate": detrec["glyph_found_rate"],
                "mean_character_error_rate":
                    detrec["mean_character_error_rate"],
                "mean_elapsed_ms": detrec["mean_elapsed_ms"],
                "models": detrec.get("models"),
                "tool_rev": detrec.get("tool_rev"),
            },
            "rec_only": None if rec_only is None else {
                "exact_match_rate": rec_only["exact_match_rate"],
                "mean_character_error_rate":
                    rec_only["mean_character_error_rate"],
                "mean_elapsed_ms": rec_only["mean_elapsed_ms"],
            },
            "verdict": verdict_buttons(tess_button, compared, CRITERIA),
            "per_target": _per_target_table(tess_button, compared),
        })

    print("=" * 68)
    print("КНОПОЧНЫЕ КРОПЫ (Paddle vs Tesseract)")
    print("=" * 68)
    print(f"  Tesseract: exact={tess_button['exact_match_rate']:.2%}, "
          f"CER={tess_button['mean_character_error_rate']:.4f}, "
          f"{tess_button['mean_elapsed_ms']} мс/кроп (медиана "
          f"{_median_ms(tess_button):.0f})")
    for variant in button_variants:
        verdict = variant["verdict"]
        detrec = variant["det_rec"]
        print(f"  Paddle [{variant['variant']}/"
              f"{variant['comparison_target']}]: "
              f"exact={verdict['paddle_exact_rate']:.2%}, "
              f"CER={verdict['paddle_mean_cer']:.4f}, "
              f"{verdict['paddle_mean_ms']} мс/кроп (медиана "
              f"{verdict['paddle_median_ms']:.0f}) "
              f"({variant['det_rec']['models']})")
        if variant["rec_only"] is not None:
            print(f"    det+rec: exact={detrec['exact_match_rate']:.2%}, "
                  f"{detrec['mean_elapsed_ms']} мс/кроп")
        print(f"    Точность: {verdict['delta_accuracy_pp']:+} п.п. -> "
              f"ВЕРДИКТ: {verdict['verdict']} — {verdict['reason']}")

    if button_variants:
        print()
        print("  Фокусные цели (exact):")
        print(f"  {'target':<22}{'n':>4}{'tess':>9}"
              + "".join(f"{v['variant']:>14}" for v in button_variants))
        for aid in FOCUS_TARGETS:
            row = next(
                (r for variant in button_variants
                 for r in variant["per_target"] if r["target"] == aid), None)
            if row is None:
                continue
            cells = []
            for variant in button_variants:
                prow = next(
                    (r for r in variant["per_target"]
                     if r["target"] == aid), None)
                cells.append("        -" if prow is None else
                             f"{prow['paddle_exact_rate']:.2f}")
            print(f"  {aid:<22}{row['count']:>4}"
                  f"{row['tesseract_exact_rate']:>9.2f}"
                  + "".join(f"{cell:>14}" for cell in cells))

        targets = sorted(
            {row["target"]
             for variant in button_variants for row in variant["per_target"]})
        print()
        print("  По целям (exact / мс):")
        print(f"  {'target':<20}{'n':>4}{'tess':>9}"
              + "".join(f"{v['variant']:>16}" for v in button_variants))
        for aid in targets:
            row = next(
                (r for variant in button_variants
                 for r in variant["per_target"] if r["target"] == aid), None)
            cells = []
            for variant in button_variants:
                prow = next(
                    (r for r in variant["per_target"]
                     if r["target"] == aid), None)
                cells.append("        -" if prow is None else
                             f"{prow['paddle_exact_rate']:.2f} "
                             f"{prow['paddle_ms']:.0f}мс")
            print(f"  {aid:<20}{row['count']:>4}"
                  f"{row['tesseract_exact_rate']:>9.2f}"
                  + "".join(f"{cell:>16}" for cell in cells))

    screen_variants = []
    tess_screen = None
    if args.tesseract_screen.is_file() and (
            args.paddle_screen.is_file()
            or args.paddle_screen_mobile.is_file()
            or args.paddle_screen_tiny.is_file()):
        tess_screen = _load(args.tesseract_screen)
        for label, path in (("medium", args.paddle_screen),
                            ("small", args.paddle_screen_mobile),
                            ("tiny", args.paddle_screen_tiny)):
            if not path.is_file():
                continue
            paddle_screen = _load(path)
            screen_variants.append({
                "variant": label,
                "models": paddle_screen.get("models"),
                "tool_rev": paddle_screen.get("tool_rev"),
                "verdict": verdict_screen(
                    tess_screen, paddle_screen, CRITERIA),
            })

    if screen_variants:
        print()
        print("=" * 68)
        print("ЭКРАННАЯ ЛОКАЛИЗАЦИЯ (Paddle vs Tesseract)")
        print("=" * 68)
        print(f"  Tesseract: "
              f"{tess_screen['localization_rate']:.0%}, "
              f"ложных={tess_screen['false_match_count']}, "
              f"IoU={tess_screen['mean_bbox_iou']:.4f}")
        for variant in screen_variants:
            verdict = variant["verdict"]
            print(f"  Paddle [{variant['variant']}]: "
                  f"{verdict['paddle_localization_rate']:.0%}, "
                  f"ложных={verdict['paddle_false_matches']}, "
                  f"IoU={verdict['paddle_mean_iou']:.4f}, "
                  f"{verdict['paddle_mean_frame_ms']:.0f} мс/кадр "
                  f"({variant['models']})")
            print(f"    ВЕРДИКТ: {verdict['verdict']} — {verdict['reason']}")

    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "created_at": datetime.now().astimezone().isoformat(
            timespec="seconds"),
        "criteria": CRITERIA,
        "note": (
            "criteria fixed before the runs (plan.md); verdict is "
            "computed, not eyeballed. Tesseract baselines refreshed "
            "2026-11-21 on the current dataset revision."
        ),
        "button": {
            "tesseract": {
                "exact_match_rate": tess_button["exact_match_rate"],
                "mean_character_error_rate":
                    tess_button["mean_character_error_rate"],
                "mean_elapsed_ms": tess_button["mean_elapsed_ms"],
            },
            "variants": button_variants,
        },
        "screen": {
            "tesseract": (
                None if tess_screen is None else {
                    "localization_rate": tess_screen["localization_rate"],
                    "false_match_count": tess_screen["false_match_count"],
                    "mean_bbox_iou": tess_screen["mean_bbox_iou"],
                }),
            "variants": screen_variants,
        },
    }
    output.write_text(
        json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\ncomparison: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
