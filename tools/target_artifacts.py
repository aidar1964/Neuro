"""Build bbox-verification overlays and OCR crops from Phase 2 frames.

overlay: draws labeled UIA bounding boxes onto a frame copy plus a zoomed
verification sheet, for manual bbox confirmation (§30 Phase 2 step 2).
mark: records confirmed automation ids in the frame JSON verified_elements.
crops: cuts per-target button crops by bbox_local across frames and writes
a provenance manifest for the Phase 2 button OCR benchmark (§30 step 3).

Tools import the project; the project never imports tools (§39.4).
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

DATASET = Path(__file__).resolve().parents[1] / "docs" / "phase2" / "dataset"
CROPS_DEFAULT = DATASET / "crops"

SHEET_MARGIN = 60
SHEET_PAD = 16
SHEET_BAR = 36

# Expected visible glyphs (RU locale) for OCR ground truth, visually
# confirmed on the 2026-10-03 dataset sheets unless marked otherwise.
# None: glyph uncertain (icon, superscript or sign variant) — must be
# visually confirmed before use as ground truth in the benchmark.
# UIA exposes only the ACTIVE angle-unit button: degButton (DEG) in
# degrees, radButton (RAD) in radians — verified across all 32 frames.
GLYPHS: dict[str, str | None] = {
    "trigButton": "Тригонометрия",
    "cosButton": "cos",
    "equalButton": "=",
    "Scientific": "Инженерный",
    "Header": "Инженерный",
    "degButton": "DEG",
    "radButton": "RAD",
    "trigShiftButton": "2nd",
    "hypShiftButton": "hyp",
    "shiftButton": "2nd",
    "num0Button": "0",
    "num1Button": "1",
    "num2Button": "2",
    "num3Button": "3",
    "num4Button": "4",
    "num5Button": "5",
    "num6Button": "6",
    "num7Button": "7",
    "num8Button": "8",
    "num9Button": "9",
    "decimalSeparatorButton": ",",
    "plusButton": "+",
    "minusButton": None,
    "multiplyButton": None,
    "divideButton": None,
    "clearButton": "C",
    "backSpaceButton": None,
    "piButton": "π",
    "eulerButton": "e",
    "logBase10Button": "log",
    "logBaseEButton": "ln",
}
DEFAULT_CROP_AIDS = tuple(GLYPHS)


class ArtifactError(RuntimeError):
    """The frame or requested targets cannot support the artifact."""


def load_frame(png_path: Path) -> tuple[dict, "object"]:
    """Frame metadata + RGB image, with the basic dataset invariants."""
    json_path = png_path.with_suffix(".json")
    try:
        metadata = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ArtifactError(f"could not read frame metadata: {exc}") from exc
    if not isinstance(metadata.get("elements"), list):
        raise ArtifactError("metadata has no elements list")
    from PIL import Image

    try:
        image = Image.open(png_path).convert("RGB")
    except OSError as exc:
        raise ArtifactError(f"could not open frame image: {exc}") from exc
    screen_size = metadata.get("screen_size")
    if (not isinstance(screen_size, list) or len(screen_size) != 2
            or image.size != tuple(screen_size)):
        raise ArtifactError(
            "PNG dimensions do not match metadata: "
            f"{image.size} != {screen_size}"
        )
    return metadata, image


def unique_elements(metadata: dict) -> dict[str, dict]:
    """First in-frame element per automation_id; unnamed containers out."""
    unique: dict[str, dict] = {}
    for element in metadata["elements"]:
        aid = element.get("automation_id")
        bounds = element.get("bbox_local")
        if (not aid or not isinstance(bounds, list) or len(bounds) != 4
                or element.get("in_frame") is not True):
            continue
        unique.setdefault(aid, element)
    return unique


def element_region(
    element: dict, image_size: tuple[int, int], margin: int
) -> tuple[int, int, int, int]:
    """Element bbox expanded by margin, clamped to the image."""
    left, top, right, bottom = element["bbox_local"]
    return (
        max(0, left - margin),
        max(0, top - margin),
        min(image_size[0], right + margin),
        min(image_size[1], bottom + margin),
    )


def _font(size: int):
    from PIL import ImageFont

    try:
        return ImageFont.truetype("consola.ttf", size)
    except OSError:
        return ImageFont.load_default()


def build_overlay(image, elements: list[dict]):
    """Full-frame copy with a labeled red box per element."""
    from PIL import ImageDraw

    overlay = image.copy()
    draw = ImageDraw.Draw(overlay)
    font = _font(16)
    for element in elements:
        left, top, right, bottom = element["bbox_local"]
        draw.rectangle(
            (left, top, right - 1, bottom - 1),
            outline=(255, 48, 48), width=3,
        )
        label = element["automation_id"]
        box = draw.textbbox((0, 0), label, font=font)
        label_w = box[2] - box[0]
        label_h = box[3] - box[1] + 6
        y = top - label_h - 6 if top - label_h - 6 >= 0 else bottom + 6
        draw.rectangle(
            (left, y, left + label_w + 10, y + label_h),
            fill=(255, 48, 48),
        )
        draw.text((left + 5, y + 1), label, font=font, fill=(255, 255, 255))
    return overlay


def build_sheet(image, elements: list[dict]):
    """Vertical stack of zoomed element neighborhoods for visual checks."""
    from PIL import Image, ImageDraw

    cells = []
    for element in elements:
        region = element_region(element, image.size, SHEET_MARGIN)
        crop = image.crop(region)
        draw = ImageDraw.Draw(crop)
        left, top, right, bottom = element["bbox_local"]
        draw.rectangle(
            (left - region[0], top - region[1],
             right - region[0] - 1, bottom - region[1] - 1),
            outline=(255, 48, 48), width=3,
        )
        cells.append((element["automation_id"], crop))

    font = _font(22)
    width = max(crop.width for _, crop in cells) + SHEET_PAD * 2
    height = (
        sum(crop.height + SHEET_BAR + SHEET_PAD for _, crop in cells)
        + SHEET_PAD
    )
    sheet = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    y = SHEET_PAD
    for aid, crop in cells:
        draw.text((SHEET_PAD, y + 5), aid, font=font, fill=(0, 0, 0))
        y += SHEET_BAR
        sheet.paste(crop, (SHEET_PAD, y))
        draw.rectangle(
            (SHEET_PAD - 1, y - 1, SHEET_PAD + crop.width, y + crop.height),
            outline=(200, 200, 200),
        )
        y += crop.height + SHEET_PAD
    return sheet


def mark_verified(png_path: Path, aids: list[str]) -> list[str]:
    """Merge aids into frame JSON verified_elements, preserving fields."""
    json_path = png_path.with_suffix(".json")
    metadata = json.loads(json_path.read_text(encoding="utf-8"))
    known = unique_elements(metadata)
    unknown = [aid for aid in aids if aid not in known]
    if unknown:
        raise ArtifactError(f"cannot verify unknown aids: {unknown}")
    verified = set(metadata.get("verified_elements") or []) | set(aids)
    metadata["verified_elements"] = sorted(verified)
    json_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return metadata["verified_elements"]


def crop_targets(
    frames: list[Path], aids: tuple[str, ...], out_dir: Path
) -> dict:
    """Cut crops by bbox_local and (re)write the full manifest."""
    manifest_frames = []
    for png_path in frames:
        metadata, image = load_frame(png_path)
        by_aid = unique_elements(metadata)
        crops = []
        for aid in aids:
            element = by_aid.get(aid)
            if element is None:
                continue
            left, top, right, bottom = element["bbox_local"]
            rel = f"{png_path.stem}/{aid}.png"
            target = out_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            image.crop((left, top, right, bottom)).save(target)
            expected = GLYPHS.get(aid)
            crops.append({
                "automation_id": aid,
                "uia_name": element.get("name", ""),
                "bbox_local": element["bbox_local"],
                "crop": rel.replace("\\", "/"),
                "expected_glyph": expected,
                "glyph_status": (
                    "expected" if expected is not None else "unconfirmed"
                ),
            })
        manifest_frames.append({
            "frame": metadata.get("frame"),
            "png": png_path.name,
            "scale_declared": metadata.get("scale_declared"),
            "dpi_measured": metadata.get("dpi_measured"),
            "flags": metadata.get("flags"),
            "crops": crops,
        })
    manifest = {
        "generated_at": (
            datetime.now().astimezone().isoformat(timespec="seconds")
        ),
        "targets": list(aids),
        "frames": manifest_frames,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return manifest


def _parse_aids(text: str) -> list[str]:
    aids = [part.strip() for part in text.split(",") if part.strip()]
    if not aids:
        raise ArtifactError("no automation ids given")
    return aids


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_overlay = sub.add_parser(
        "overlay", help="draw labeled bboxes + zoomed verification sheet")
    p_overlay.add_argument("frame", type=Path)
    p_overlay.add_argument("--aids", required=True)

    p_mark = sub.add_parser(
        "mark", help="record visually confirmed aids in frame JSON")
    p_mark.add_argument("frame", type=Path)
    p_mark.add_argument("--aids", required=True)

    p_crops = sub.add_parser(
        "crops", help="cut button crops and write manifest")
    p_crops.add_argument("frames", type=Path, nargs="+")
    p_crops.add_argument("--aids", help="default: built-in target list")
    p_crops.add_argument("--out", type=Path, default=CROPS_DEFAULT)

    args = parser.parse_args()
    try:
        if args.command == "overlay":
            png_path = args.frame.resolve()
            aids = _parse_aids(args.aids)
            metadata, image = load_frame(png_path)
            by_aid = unique_elements(metadata)
            missing = [aid for aid in aids if aid not in by_aid]
            if missing:
                raise ArtifactError(f"aids not in frame: {missing}")
            elements = [by_aid[aid] for aid in aids]
            base = png_path.with_suffix("")
            overlay_path = base.with_name(base.name + "_targets.png")
            sheet_path = base.with_name(base.name + "_targets_sheet.png")
            build_overlay(image, elements).save(overlay_path)
            build_sheet(image, elements).save(sheet_path)
            print(f"OK: {overlay_path.name} + {sheet_path.name}")
        elif args.command == "mark":
            verified = mark_verified(
                args.frame.resolve(), _parse_aids(args.aids))
            print(f"OK: {args.frame.stem} verified_elements={verified}")
        else:
            aids = (tuple(_parse_aids(args.aids))
                    if args.aids else DEFAULT_CROP_AIDS)
            frames = [path.resolve() for path in args.frames]
            manifest = crop_targets(frames, aids, args.out.resolve())
            total = sum(len(f["crops"]) for f in manifest["frames"])
            print(
                f"OK: {total} crops from {len(frames)} frames; "
                f"manifest={args.out / 'manifest.json'}"
            )
    except ArtifactError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
