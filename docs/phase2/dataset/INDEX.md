# Phase 2 dataset index

This index covers 34 captured frame pairs: 33 planned-state captures
(30 planned states, two extra saved repeats and one replacement capture) and
one probe frame.
The `*_anchors.png` files are derived visual overlays, not additional captures.
Every capture reported a stable `pre/grab/post consistent` state and
`scale_match=true`.

## Captures

| State | Scale / DPI | Display value | Capture files | Notes |
|---|---:|---|---|---|
| Probe frame | 100% / 96 | `0` | [PNG](./probe-frame_20261003_01.png) · [JSON](./probe-frame_20261003_01.json) | Initial pipeline probe. |
| Base, panels closed | 100% / 96 | `0` | [PNG](./base_closed_disp0_20261003_01.png) · [JSON](./base_closed_disp0_20261003_01.json) | Anchor bbox manually checked. |
| Base, panels closed | 125% / 120 | `0` | [PNG](./base_closed_disp0_20261003_02.png) · [JSON](./base_closed_disp0_20261003_02.json) | Anchor bbox manually checked. |
| Navigation open | 100% / 96 | `0` | [PNG](./nav-open_disp0_20261003_01.png) · [JSON](./nav-open_disp0_20261003_01.json) | Anchor bbox manually checked. |
| Navigation open | 125% / 120 | `0` | [PNG](./nav-open_disp0_20261003_02.png) · [JSON](./nav-open_disp0_20261003_02.json) | |
| Trigonometry flyout open | 100% / 96 | `0` | [PNG](./flyout-open_disp0_20261003_01.png) · [JSON](./flyout-open_disp0_20261003_01.json) | |
| Trigonometry flyout open | 125% / 120 | `0` | [PNG](./flyout-open_disp0_20261003_02.png) · [JSON](./flyout-open_disp0_20261003_02.json) | Calibration and relevant flyout bbox manually checked. |
| Fraction display, panels closed | 100% / 96 | `0,76604444311897803520239265055542` | [PNG](./disp-frac_closed_20261003_01.png) · [JSON](./disp-frac_closed_20261003_01.json) | |
| Fraction display, panels closed | 125% / 120 | `0,76604444311897803520239265055542` | [PNG](./disp-frac_closed_20261003_02.png) · [JSON](./disp-frac_closed_20261003_02.json) | |
| Negative display, panels closed | 100% / 96 | `-5` | [PNG](./disp-neg_closed_20261003_01.png) · [JSON](./disp-neg_closed_20261003_01.json) | |
| Negative display, panels closed | 125% / 120 | `-5` | [PNG](./disp-neg_closed_20261003_02.png) · [JSON](./disp-neg_closed_20261003_02.json) | |
| Large display, panels closed | 100% / 96 | `1 234 567` (displayed); `1234567` (normalized JSON value) | [PNG](./disp-big_closed_20261003_01.png) · [JSON](./disp-big_closed_20261003_01.json) | |
| Large display, panels closed (extra repeat) | 100% / 96 | `1 234 567` (displayed); `1234567` (normalized JSON value) | [PNG](./disp-big_closed_20261003_02.png) · [JSON](./disp-big_closed_20261003_02.json) | Additional saved capture. |
| Large display, panels closed | 125% / 120 | `1 234 567` (displayed); `1234567` (normalized JSON value) | [PNG](./disp-big_closed_20261003_03.png) · [JSON](./disp-big_closed_20261003_03.json) | |
| Window left, panels closed | 100% / 96 | `0` | [PNG](./pos-left_closed_20261003_01.png) · [JSON](./pos-left_closed_20261003_01.json) | |
| Window left, panels closed | 125% / 120 | `0` | [PNG](./pos-left_closed_20261003_02.png) · [JSON](./pos-left_closed_20261003_02.json) | |
| Window right, panels closed | 100% / 96 | `0` | [PNG](./pos-right_closed_20261003_01.png) · [JSON](./pos-right_closed_20261003_01.json) | |
| Window right, panels closed | 125% / 120 | `0` | [PNG](./pos-right_closed_20261003_02.png) · [JSON](./pos-right_closed_20261003_02.json) | |
| 2nd enabled, flyout open | 100% / 96 | `0` | [PNG](./2nd-on_flyout_20261003_01.png) · [JSON](./2nd-on_flyout_20261003_01.json) | |
| 2nd enabled, flyout open | 125% / 120 | `0` | [PNG](./2nd-on_flyout_20261003_02.png) · [JSON](./2nd-on_flyout_20261003_02.json) | |
| Hyp enabled, flyout open | 100% / 96 | `0` | [PNG](./hyp-on_flyout_20261003_01.png) · [JSON](./hyp-on_flyout_20261003_01.json) | |
| Hyp enabled, flyout open | 125% / 120 | `0` | [PNG](./hyp-on_flyout_20261003_02.png) · [JSON](./hyp-on_flyout_20261003_02.json) | |
| Hyp and 2nd disabled, flyout open | 100% / 96 | `0` | [PNG](./hyp-off-flyout_20261004_01.png) · [JSON](./hyp-off-flyout_20261004_01.json) | Both UIA ToggleState values are 0; target boxes visually checked. |
| Hyp and 2nd disabled, flyout open | 125% / 120 | `0` | [PNG](./hyp-off-flyout_20261004_02.png) · [JSON](./hyp-off-flyout_20261004_02.json) | Both UIA ToggleState values are 0; target boxes visually checked. |
| Radians, panels closed | 100% / 96 | `0` | [PNG](./rad-on_closed_20261003_01.png) · [JSON](./rad-on_closed_20261003_01.json) | |
| Radians, panels closed | 125% / 120 | `0` | [PNG](./rad-on_closed_20261003_02.png) · [JSON](./rad-on_closed_20261003_02.json) | |
| Radians, panels closed (extra repeat) | 125% / 120 | `0` | [PNG](./rad-on_closed_20261003_03.png) · [JSON](./rad-on_closed_20261003_03.json) | Additional saved capture. |
| Fraction display, flyout open | 100% / 96 | `0,76604444311897803520239265055542` | [PNG](./flyout-open_disp-frac_20261003_01.png) · [JSON](./flyout-open_disp-frac_20261003_01.json) | |
| Fraction display, flyout open | 125% / 120 | `0,76604444311897803520239265055542` | [PNG](./flyout-open_disp-frac_20261003_02.png) · [JSON](./flyout-open_disp-frac_20261003_02.json) | |
| Navigation open, flyout closed (initial capture) | 100% / 96 | UIA reports `0,76604444311897803520239265055542`; screenshot is visually clipped by the navigation pane | [PNG](./panel-open_flyout-closed_20261003_01.png) · [JSON](./panel-open_flyout-closed_20261003_01.json) | Invalid OCR ground truth; excluded from OCR benchmark. |
| Navigation open, flyout closed (replacement) | 100% / 96 | `0` | [PNG](./panel-open_flyout-closed_20261003_03.png) · [JSON](./panel-open_flyout-closed_20261003_03.json) | Replaces the clipped capture for OCR benchmark. |
| Navigation open, flyout closed | 125% / 120 | `0` | [PNG](./panel-open_flyout-closed_20261003_02.png) · [JSON](./panel-open_flyout-closed_20261003_02.json) | |
| Navigation open, large display | 100% / 96 | `1234567` | [PNG](./panel-open_disp-big_20261003_01.png) · [JSON](./panel-open_disp-big_20261003_01.json) | Used instead of the impossible both-panels-open state. |
| Navigation open, large display | 125% / 120 | `1234567` | [PNG](./panel-open_disp-big_20261003_02.png) · [JSON](./panel-open_disp-big_20261003_02.json) | Used instead of the impossible both-panels-open state. |

## Manual bbox checks

Only the listed elements have been visually checked against the screenshots.
Other element boxes in the capture JSON files remain preliminary and
unverified.

| Frame | Elements visually confirmed | Overlay |
|---|---|---|
| `base_closed_disp0_20261003_01` | `TogglePaneButton`, `Close`, `logBaseEButton`, `equalButton`, `expButton`, `Minimize`, `Maximize`, `degButton`, `Header` | [Overlay](./base_closed_disp0_20261003_01_anchors.png) |
| `base_closed_disp0_20261003_02` | `TogglePaneButton`, `Close`, `logBaseEButton`, `equalButton`, `expButton`, `Minimize`, `Maximize`, `degButton`, `Header` | [Overlay](./base_closed_disp0_20261003_02_anchors.png) |
| `nav-open_disp0_20261003_01` | `TogglePaneButton`, `Close`, `clearButton`, `equalButton`, `absButton`, `Minimize`, `Maximize`, `Scientific` | [Overlay](./nav-open_disp0_20261003_01_anchors.png) |
| `nav-open_disp0_20261003_02` | `Scientific` | [Sheet](./nav-open_disp0_20261003_02_targets_sheet.png) |
| `flyout-open_disp0_20261003_01` | `hypShiftButton` | [Sheet](./flyout-open_disp0_20261003_01_targets_sheet.png) |
| `flyout-open_disp0_20261003_02` | Calibration anchors plus `Trigflyout`, `cosButton`, `trigShiftButton`, `hypShiftButton` | [Overlay](./flyout-open_disp0_20261003_02_anchors.png) |
| `rad-on_closed_20261003_01` | `radButton` | [Sheet](./rad-on_closed_20261003_01_targets_sheet.png) |
| `hyp-on_flyout_20261003_01` | `hypShiftButton` (highlighted blue while hyp is active) | [Sheet](./hyp-on_flyout_20261003_01_targets_sheet.png) |
| `hyp-off-flyout_20261004_01` | `trigShiftButton`, `hypShiftButton` (both inactive) | [Target sheet](./hyp-off-flyout_20261004_01_targets_sheet.png) |
| `hyp-off-flyout_20261004_02` | `trigShiftButton`, `hypShiftButton` (both inactive) | [Target sheet](./hyp-off-flyout_20261004_02_targets_sheet.png) |

The 2026-10-04 additions were verified with generated labeled-box sheets
(`*_targets_sheet.png`, `tools/target_artifacts.py overlay`) and recorded
in each frame JSON's `verified_elements`. The `degButton`, `Header`,
`Scientific`, `hypShiftButton` and `radButton` bboxes cover their visible
text exactly at both scales.

## Display-region checks for OCR

The `CalculatorResults` bbox was visually confirmed to cover the complete
displayed number in each of these examples. The initial Windows OCR benchmark
was run on these crops.

| Frame | Visible display text | Overlay |
|---|---|---|
| `base_closed_disp0_20261003_01` (100%) | `0` | [Display bbox](./base_closed_disp0_20261003_01_display_bbox.png) |
| `base_closed_disp0_20261003_02` (125%) | `0` | [Display bbox](./base_closed_disp0_20261003_02_display_bbox.png) |
| `disp-frac_closed_20261003_01` (100%) | `0,76604444311897803520239265055542` | [Display bbox](./disp-frac_closed_20261003_01_display_bbox.png) |
| `disp-frac_closed_20261003_02` (125%) | `0,76604444311897803520239265055542` | [Display bbox](./disp-frac_closed_20261003_02_display_bbox.png) |
| `disp-neg_closed_20261003_01` (100%) | `-5` | [Display bbox](./disp-neg_closed_20261003_01_display_bbox.png) |
| `disp-neg_closed_20261003_02` (125%) | `-5` | [Display bbox](./disp-neg_closed_20261003_02_display_bbox.png) |
| `disp-big_closed_20261003_01` (100%) | `1 234 567` | [Display bbox](./disp-big_closed_20261003_01_display_bbox.png) |
| `disp-big_closed_20261003_03` (125%) | `1 234 567` | [Display bbox](./disp-big_closed_20261003_03_display_bbox.png) |

Display boxes were also reviewed for the remaining UI contexts at both scales.
All values fit inside their red rectangles except the 100%
`panel-open_flyout-closed` screenshot: its long value is occluded by the
navigation pane, so it is excluded as invalid visual ground truth.

| Scale | Review sheet |
|---|---|
| 100% | [Context display boxes](./ocr_context_review_100.png) |
| 125% | [Context display boxes](./ocr_context_review_125.png) |

### Windows OCR result

Run with `python tools\benchmark_windows_ocr.py`; Windows OCR used the
installed Russian recognizer. It returned exact normalized text on 4/8 crops
(50%): both fractions and both grouped large numbers. It returned empty text
for both zero crops and both negative-number crops. Mean character error rate
was 0.5000. Whitespace is ignored for the exact-match score; digits, sign and
decimal separator are preserved. Full per-frame output is in
[windows_ocr_benchmark.json](./windows_ocr_benchmark.json). This is an initial
baseline, not a passing OCR acceptance result.

Follow-up trials with 4x enlargement, white padding, binary thresholding and
the full Calculator window as context did not recover the isolated `0` or
`-5` tokens. These tests suggest the current Windows OCR route is unsuitable
as the sole display reader without a different recognition strategy.

On the 24 visually valid crops across the other UI states, Windows OCR scored
8/24 exact normalized values (33.33%), with mean character error rate 0.6667.
The clipped initial 100% navigation-panel capture is excluded. Results:
[windows_ocr_context_benchmark.json](./windows_ocr_context_benchmark.json).

### Tesseract comparison

Run with `python tools\benchmark_tesseract_ocr.py` on the same 24 visually
valid crops. Tesseract 5.5.3 (`eng`, PSM 7) achieved 24/24 exact normalized
values and mean character error rate 0.0000. Grouped-number reads sometimes
used regular spaces, which normalize to the same value. Raw output, ground
truth and crop provenance are in
[tesseract_ocr_context_benchmark.json](./tesseract_ocr_context_benchmark.json).
The earlier eight-crop baseline is in
[tesseract_ocr_benchmark.json](./tesseract_ocr_benchmark.json). These are
small benchmark samples, not a full production acceptance run.

## Coordinate calibration

Selected successful A runs:

| Frame | Verdict | Max control residual | Repeatability | Result |
|---|---|---:|---:|---|
| `base_closed_disp0_20261003_01` (100%) | A | 1.66 px | 0.00 px | [Calibration](./base_closed_disp0_20261003_01.calibration-02.json) |
| `base_closed_disp0_20261003_02` (125%) | A | 3.63 px | 1.94 px | [Calibration](./base_closed_disp0_20261003_02.calibration-02.json) |
| `nav-open_disp0_20261003_01` (100%) | A | 2.03 px | 1.94 px | [Calibration](./nav-open_disp0_20261003_01.calibration-01.json) |
| `flyout-open_disp0_20261003_02` (125%) | A | 3.53 px | 4.34 px | [Calibration](./flyout-open_disp0_20261003_02.calibration.json) |

An A verdict applies only to that frame and its held-out controls. The
flyout calibration's repeatability (4.34 px) is above the 4 px coordinate
tolerance even though its held-out residual passed.

## Button crops for the OCR benchmark

`python tools\target_artifacts.py crops docs\phase2\dataset\*.png` cuts
per-button crops by `bbox_local` from every frame and writes
[crops/manifest.json](./crops/manifest.json). Current run: 905 crops from
34 frames; 769 carry a visually confirmed `expected_glyph` (status
`expected`), 136 are `unconfirmed` (icons, superscripts, sign variants —
`minusButton`, `backSpaceButton`, `multiplyButton`, `divideButton` and
`ftoeButton` among them) and must not be used as OCR ground truth until
confirmed. The glyph table lives in `tools/target_artifacts.py` (`GLYPHS`).
Crops exist only where the element exists in that frame's state (for
example `cosButton` only in the four flyout frames), so per-target sample
counts vary by design.

### Button and screen-level OCR benchmarks

Run the localized button-crop benchmark with
`python -m tools.benchmark_button_ocr`. Results and the failure review sheet
are [tesseract_button_benchmark.json](./tesseract_button_benchmark.json) and
[tesseract_button_failures.png](./tesseract_button_failures.png). On the 741
nonblank crops with confirmed glyphs, Tesseract achieved 464 exact matches
(62.62%), mean character error rate 0.6127, and mean runtime 56.3 ms per crop.
`cosButton` was 6/6 exact; `equalButton` was 0/34, and the decimal comma was
1/34. This is a
recognition-only baseline: the glyph is already cropped, so it says nothing
about finding a target on a full screen.

Run `python -m tools.benchmark_screen_ocr` for the screen-level localization
baseline. Its [report](./tesseract_screen_ocr_benchmark.json) uses the
recorded Calculator window rectangle to crop each frame, then scores only
manually verified element boxes. It found 13/18 targets (72.22%) with two
false matches; per-frame OCR took 156–234 ms. The key `equalButton` target
was missed at both scales, and one of three `hypShiftButton` samples was
missed. `cosButton` and `trigButton` each had one successful 125% sample.
The mean OCR-box / button-box IoU is 0.1658 because OCR returns the glyph
box, not the larger clickable button; the benchmark separately checks that
the glyph-box center lands inside the verified button box.

The screen benchmark deliberately uses the recorded window rectangle, so it
does not yet prove UIA-free window discovery or a live click. Its manually
verified sample is also small. Treat both reports as diagnostic baselines,
not as a Phase 2 acceptance pass. Unconfirmed sign glyphs remain excluded
until their visual ground truth is reviewed.

### PaddleOCR comparison (2026-11-21)

PaddleOCR (PP-OCRv6, paddleocr 3.7.0 / paddlex 3.7.2 / paddlepaddle 3.3.1,
CPU, Windows) was benchmarked on the same 741 nonblank button crops and the
same screen-level target set, with criteria fixed before the runs:

- buttons: Paddle replaces Tesseract only with accuracy >= +10 pp AND
  <= 150 ms/crop; +10 pp with 150-300 ms means partial adoption;
- screen: adopt only with localization >= 90%, false matches <= Tesseract,
  <= 500 ms/frame.

Run `python -m tools.benchmark_paddle_ocr` (flags: `--rec-only`, `--mobile`,
`--tiny`, `--targets`, `--scale`, `--limit`) and
`python -m tools.benchmark_paddle_screen_ocr` in the `.venv-paddle`
environment; `python -m tools.compare_ocr_benchmarks` computes the verdict
and writes [ocr_comparison.json](./ocr_comparison.json).

Button crops (exact match rate, mean ms/crop):

| Engine | exact | mean CER | ms/crop |
|---|---:|---:|---:|
| Tesseract (fresh, 2026-11-21) | 62.62% (464/741) | 0.6127 | 57.5 |
| Paddle medium det+rec | 67.75% (502/741) | 0.3866 | 211.0 |
| Paddle medium rec-only | 67.75% (502/741) | 0.3866 | 210.9 |
| Paddle small det+rec | 64.91% (481/741) | 0.4132 | 53.4 |
| Paddle small rec-only | 65.45% (485/741) | 0.4046 | 117.8 |
| Paddle tiny det+rec | 59.11% (438/741) | 0.5676 | 20.1 |
| Paddle tiny rec-only | 65.99% (489/741) | 0.5187 | 91.1 |

Verdict (computed, not eyeballed): keep Tesseract for buttons — every
Paddle variant is below the +10 pp accuracy threshold (best +5.13 pp,
medium, at 211 ms/crop). Small det+rec is the closest runner-up: 53.4
ms/crop (faster than Tesseract) at +2.29 pp. Per-target highlights:
`equalButton` 0.97 (medium) vs Tesseract 0.00 — but `plusButton`,
`decimalSeparatorButton`, `Header` (Cyrillic) degrade; PaddleOCR 3.7 has
no Cyrillic recognition model, so Russian glyphs score 0 across all sizes.

Screen localization (49 verified targets, fresh Tesseract re-run):

| Engine | localization | false matches | mean IoU | ms/frame |
|---|---:|---:|---:|---:|
| Tesseract | 26.53% (13/49) | 27 | 0.0503 | ~200 |
| Paddle medium | 51.02% (25/49) | 0 | 0.0535 | 12924 |
| Paddle small | 20.41% (10/49) | 0 | 0.0576 | 7984 |
| Paddle tiny | 20.41% (10/49) | 0 | 0.0444 | 2372 |

Verdict: keep Tesseract for screen localization — Paddle never clears the
500 ms/frame bar (2.4 s at best) and only medium clears 90%-adjacent
localization (51%). Paddle's zero false matches vs Tesseract's 27 is the
one clear win, but the latency makes it unusable for the live loop.

Environment notes: isolated `.venv-paddle` (main venv untouched);
`enable_mkldnn=False` works around a Paddle 3.3.1 Windows oneDNN crash;
model sizes are det+rec from one tier (medium/small/tiny). Result JSONs
carry `models`, `versions` and `tool_rev` (git sha, `-dirty` when the
tool was edited mid-run).

### Equals-button CV localization

Run `python -m tools.benchmark_equals_cv` to detect the blue `=` button from
pixels, without OCR. The detector looks for a blue rectangular region with
two centered, light horizontal strokes and returns clickable-region bounds.
It requires no added dependencies and can scan an image or a cropped region.

The [benchmark report](./equals_cv_benchmark.json) scores 34 dataset captures
against their recorded UIA `equalButton` boxes at IoU >= 0.5: 33/34 detected,
with no unmatched extra candidates. The visible boxes in 33 captures have
now been manually reviewed and all 33 were detected. At 100%, it detected
17/18 (17/17 manually verified; mean IoU 0.944); at 125%, 16/16 (16/16
manually verified; mean IoU 0.991). Mean detector time was 70.9 ms at 100%
and 107.7 ms at 125%. The one miss is
`pos-right_closed_20261003_01`: the taskbar occludes the lower part of the
button, so the detector correctly refuses to return a partially visible
target.

The partially occluded frame is intentionally excluded from
`verified_elements`; the other 33 manually inspected boxes were marked there.
The full visual check is in [equals_bbox_review_sheet.png](./equals_bbox_review_sheet.png).
The benchmark crops the Calculator using its capture metadata; it does not
prove window discovery. A separate read-only live check detected one `=` candidate
inside the foreground Calculator on 3/3 successive full-screen captures, with
the same screen bbox `[648, 809, 804, 853]` each time (window-local
`[648, 620, 804, 664]`). No clicks or input were sent. This remains a
localization baseline, not a Phase 2 acceptance pass or an integrated
`TargetFinder`.

Synthetic hard-negative tests also reject a single horizontal stroke,
three-line menu glyphs, and a two-line glyph shifted away from the button
center. Real hard-negative full-screen captures (2026-11-18, captured with
`tools/capture_negative.py`): Windows Terminal, empty desktop
(explorer/Program Manager), Telegram Web in Edge (dense blue messenger
UI), Gmail (dense mail UI), plus the earlier VS Code, File Explorer and
Edge pages — **8 frames total, 0 false-positive frames, 0 candidates**
([equals_cv_benchmark.json](./equals_cv_benchmark.json),
`hard_negative_summary`). Two capture attempts were correctly REFUSED by
the tool because the foreground actually contained a calculator: the Yandex
"калькулятор онлайн" results page and Desmos (a web scientific calculator)
— a "negative" containing a real calculator target would be dishonest.
The icon benchmark (window-scoped contract) does not scan negatives.

### Calculator menu-icon CV localization

Run `python -m tools.benchmark_icon_cv` to locate the hamburger glyph in a
known Calculator window crop. The detector searches only the upper-left
header area and matches three aligned dark horizontal strokes; it does not
discover the window or support arbitrary applications. The
[review sheet](./togglepane_icon_review_sheet.png) records the visual review
of all 34 `TogglePaneButton` boxes.

The benchmark found the icon in all 34 manually verified frames: 18/18 at
100% and 16/16 at 125%, with no unmatched candidates. Mean detection time
was 2.1 ms and 2.6 ms, respectively. Two captures with resized Calculator
windows exposed that window height is not a reliable proxy for icon size;
the detector now searches the measured stroke-width range in a fixed
header region. Synthetic contracts cover both standard and resized windows.
Results are in [togglepane_icon_cv_benchmark.json](./togglepane_icon_cv_benchmark.json).

This is a localization baseline against manually verified capture metadata,
not a no-UIA exam, full-screen search, live click, or Phase 2 acceptance pass.

### Toggle-state CV baseline

Run `python -m tools.benchmark_toggle_cv` to evaluate whether a known
button region is highlighted. The classifier measures the fraction of
Windows-blue accent pixels in the supplied rectangle; a fraction of at
least 0.5 is classified as active. On the labeled `trigShiftButton` crops,
it classified all six samples correctly (2 active / 4 inactive, split
across 100% and 125%). This is an initial, very small dataset result, not
live acceptance.

The dataset currently has four labeled `hypShiftButton` samples (2 active,
2 inactive), all classified correctly across both scales. The sample is
still small, so its false-positive rate is not established. The
classifier assumes a known target rectangle, so locating
the control still requires another detector; no production scenario uses
this helper yet. Results are in
[toggle_cv_benchmark.json](./toggle_cv_benchmark.json).

## Dataset notes

- The navigation panel and trig flyout cannot be open at the same time.
  `panel-open_disp-big` was captured instead of the impossible combined state.
- UIA exposes only the **active** angle-unit button: `degButton` (visible
  glyph `DEG`) in degrees, `radButton` (visible glyph `RAD`) in radians —
  29 and 3 frames respectively across the dataset. There is no element for
  the inactive unit. Vision must treat this as one logical target with two
  visual states; the visible glyphs are the abbreviations, not the
  localized words. The active unit is also pixel-detectable: the active
  tab carries a highlight (confirmed on `rad-on` and on `hyp-on`, where
  `hypShiftButton` is highlighted blue while active). No GRAD state exists
  in the dataset; `gradButton` (label `grad`) is handled by the finder and
  the scenario's angle-unit auto-fix on the assumption of the
  DEG→RAD→GRAD→DEG click cycle, to be confirmed live in the step-7 exam.
  Word-label caveat: `GRAD` contains `rad`, so the state reader checks
  DEG, then GRAD, then RAD.
- The `Header` element's UIA name is "Режим калькулятора Инженерный", but
  its visible text is only "Инженерный" — OCR ground truth must use the
  visible text.
- Display truth was obtained using `CurrentName numeric fallback` on the
  checked zero, fraction and negative-value examples, not ValuePattern.
- For large numbers, `CurrentName` preserves the visible thousands separators
  (non-breaking spaces), while the JSON `value` intentionally removes them.
  OCR ground truth should use the displayed text, not the normalized value.
- Extra saved repeats are retained rather than removed: one `disp-big_closed`
  capture at 100% and one `rad-on_closed` capture at 125%.
- Returning the Windows scale to 100% was requested after capture, but the
  resulting setting was not confirmed in the conversation.

## Live Calculator display OCR

Run the live scenario with `python -m neuro --scenario calculator --eyes ocr`
to read the result from a direct capture of the UIA `CalculatorResults`
rectangle using Tesseract. `--eyes uia` selects UIA text for the result;
without `--eyes`, Calculator defaults to `ocr`. Startup readiness and
control localization continue to use UIA in either mode. The
`VisionModeSelected` event records the selected reader and whether UIA is
still required. This is an explicit hybrid capability mode, not a UIA-free
`TargetFinder`. Headless tests continue to use their existing fake text
reader. There is no silent fallback from OCR to UIA when live OCR fails.

For `--eyes ocr`, startup checks Tesseract 5+ and English (`eng`) traineddata
before launching the scenario. The executable is resolved from `PATH`, the
standard Windows install locations, or `TESSERACT_CMD`; no Python Tesseract
wrapper is used.
To smoke-test the current foreground Calculator display without interacting
with it, focus Calculator and run:

```powershell
.\.venv\Scripts\python.exe -m tools.read_calculator_display
```

The dataset benchmark scored 24/24 exact displayed strings. This benchmark
does not replace the live smoke test or a live calculator scenario run.

### Hybrid `--eyes ocr` integration check (2026-10-04)

The live command `python -m neuro --scenario calculator --eyes ocr`
completed successfully. Its `VisionModeSelected` event recorded
`target_finder=UiaTargetFinder`, `display_reader=tesseract`, and
`uia_required=true`; this confirms the mode is hybrid and not a no-UIA run.
The display was already zero at startup, so the scenario emitted
`clear_display` with `phase=skipped` and `reason=display_already_zero` rather
than failing a no-op Escape verification. Tesseract read
`0,76604444311897803520239265055542`; `ScenarioCompleted` recorded
`0.766044443118978` matching the expected result exactly.

### Live acceptance record (2026-10-03)

- At 100%, `python -m neuro --scenario calculator` emitted
  `DisplayOcrRead` followed by `ScenarioCompleted`.
- At 125%, the same scenario emitted `DisplayOcrRead` followed by
  `ScenarioCompleted`.
- At 125%, the standalone probe initially returned no OCR text because it
  had not enabled process DPI awareness. After it was changed to use the
  same DPI-awareness setup as the production factory, the probe returned
  `OCR='0'` with bbox `(793, 323, 1511, 382)`.
- The live scenario verifies the OCR-parsed value against `cos(40°)` with
  the configured tolerance. The captured console summaries omit event
  payloads, so the exact recognized result string is not recorded here.

This closes the live display-OCR hybrid milestone, not Phase 2 as a whole.
The later UIA-free integration exam is recorded below.

## UIA-free visual TargetFinder acceptance (2026-10-04)

The integrated visual path was exercised with:

```powershell
.\.venv\Scripts\python.exe -m neuro --scenario calculator --eyes vision
```

The live run emitted `VisionModeSelected` with
`target_finder=CalculatorVisualTargetFinder`, `uia_required=false`, and
`VisualTargetFinderReport` with `action_resolver=win32-only`. It completed
the direct Calculator workflow and emitted `ScenarioCompleted`; the event
payload recorded `result=0.766044443118978` and the same expected value.
The corresponding Event Log entries are 2760 (`VisionModeSelected`),
2808 (`ScenarioCompleted`), and 2809 (`VisualTargetFinderReport`).
The recorded run was on the foreground Calculator at 1920×1040, in DEG mode.
The report found `CalculatorResults`, `trigButton`, `cosButton`,
`trigShiftButton`, `hypShiftButton`, and `equalButton`; the display read back
as `0,76604444311897803520239265055542`.

On manually verified dataset boxes, the integrated locator placed its
click/state target centers inside every checked target: `equalButton` 33/33,
`TogglePaneButton` 34/34, `trigShiftButton` 2/2, `hypShiftButton` 5/5,
`Scientific` 2/2, and the trig/cos/angle-unit targets 1–2/1–2. Its pixel
toggle reads matched the labels on all 2 `trigShiftButton` and 5
`hypShiftButton` state examples. The visual display reader returned exact
normalized strings on 8/8 zero, negative, fractional, and large-number
frames at both captured scales.

This is the first successful no-UIA integration exam, not completion of
Phase 2. Only one live screen size/state and one direct workflow were
exercised; navigation-panel switching, other window/layout conditions,
and a larger unrelated-window negative set remain to be tested. Tesseract
may return an empty first frame during Calculator startup; the visual reader
retries up to three fresh captures and still raises an explicit error if
all remain empty.

### Live user matrix (2026-11-16) and hardening fixes

Manual runs by the creator: `--eyes uia` and `--eyes ocr` passed cleanly;
`--eyes vision` passed on the maximized window (1920×1040, visual
`AngleUnitTrace` read `DEG`), but failed twice in a row on a **windowed**
Calculator (1136×676) before any button was pressed. Root cause: the lone
`0` on a fresh display is invisible to Tesseract PSM 7/8 at that geometry
(the same failure class Windows OCR showed on zero crops); the launch
stability check treated the raised read error as fatal; failures left no
trace in the event log. A `read_calculator_display` call reproduced the
empty read with the correct UIA bbox, then read `345 345 345` from a
multi-digit display — confirming recognition of long values is reliable.

Fixes (2026-11-16, full pytest 227 passed): the stability loop tolerates
read failures and gives up after a series of 8 with the cause embedded in
`ScenarioError`; `_clear_display` falls back to Escape on an unreadable
display; the result read is wrapped into `ScenarioError`; `_read_display`
adds a 6x + PSM 10 single-char fallback after PSM 7/8; `run_scenario`
emits `ScenarioFailed` / `ScenarioPreempted` into the event log; `__main__`
prints a JSON `ScenarioFailed` line instead of a raw traceback for vision
errors. Windowed geometries are now an explicit item of exam step 7.

Second root cause found the same day on a controlled re-run: the
windowed failure persisted with clean `ScenarioFailed` reporting, and a
read-only dump (`python -m tools.debug_display_crop`, saves the window
image plus the exact OCR crop under `data/debug_display/`) showed the
full-window PSM 11 pass DOES see the `0` (`bbox [772,128,794,161]`,
conf 96.6) while the calibrated display rect `[9,131,726,190]` ends at
x=726 — the number-word fallback in `_display_word` was gated to windows
wider than 1.5×959 px, so a 1136-wide window got no fallback and OCR was
handed an empty crop. The fallback is now width-independent (the y-band
0.1–0.34 h and x ≥ 0.3 w guards already exclude the header and pad
digits). After the fix the same live window yields
`display_word='0'` and all PSM modes read `0`; regression pinned by
`test_display_word_fallback_is_not_gated_by_window_width`.

Third root cause, same geometry, found via the creator's live rerun and
the `DisplayOcrRead` payload in the event log (`",00044445 110 0550"`
parsed as 444451100550): with a long result the number starts INSIDE the
calibrated rect, so the finder kept the calibrated rect as the read crop,
whose right edge (x=726) cut off the number's tail (the glyph extends to
x=794) — Tesseract recognized the clipped slice deterministically as
garbage. Localization was already correct (all six targets found), the
scenario reached `press_equals` cleanly. Fixes: `_display_word` now
collects candidates from both zones (calibrated rect ∪ display band), and
the read crop expands to cover the found word plus a margin, so it can
never be narrower than the number. Regression pinned by
`test_display_read_crop_covers_number_past_calibrated_edge` with an
ink-based stub that fails any right-clipped crop.

Fourth root cause, same day (windowed rerun №2 + a green maximized run):
with the history dock filled by previous runs, its small `cos(40)=…`
numbers sit in the same y-band as the display and poisoned `display_word`
— the read crop followed into the dock and OCR returned `", 049 110"`
(49110.0). Font height is the discriminator: result digits are ~50–57%
of the calibrated strip height, dock text ~15–27%; band candidates now
require height ≥ 0.4 × strip height. This also keeps the maximized EMPTY
display working (its lone zero sits far past the calibrated right edge,
so any bound anchored on the calibrated rect would reject it). Regression
pinned by `test_history_dock_numbers_do_not_poison_display_word`. Full
pytest 229 passed. The maximized geometry passed end-to-end in the same
session (`ScenarioCompleted`, exact 35-char result string).
