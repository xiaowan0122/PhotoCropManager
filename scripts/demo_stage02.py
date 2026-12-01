"""Generate visual evidence from the Phase 2 engine, without launching Qt."""

from dataclasses import replace
from hashlib import file_digest
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageFont, ImageOps

from photocropmanager.imaging.crop_engine import Corner, compute_center_crop, move_crop, resize_crop
from photocropmanager.imaging.export_engine import ExportFormat, ExportMode, ExportOptions, export_photo
from photocropmanager.imaging.size_presets import PRESETS_BY_ID
from .stage02_fixtures import generate

PROJECT = Path(__file__).resolve().parents[1]
DESTINATION = PROJECT / "docs" / "screenshots" / "stage02"
PNG = ExportOptions(format=ExportFormat.PNG)


def comparison(source, result, path):
    """The overlay exists only in this evidence image, never in exported photos."""
    dashboard = Image.new("RGB", (1560, 720), "#EAF0F4")
    draw = ImageDraw.Draw(dashboard)
    heading = ImageFont.load_default(size=41)
    label = ImageFont.load_default(size=25)
    small = ImageFont.load_default(size=19)
    draw.text((55, 42), "PhotoCropManager  /  Stage 02", font=heading, fill="#202F41")
    draw.text((57, 103), "Center crop  /  5 x 3.5 in  /  10:7  /  Original pixels", font=label, fill="#43586C")
    for x in (42, 790):
        draw.rounded_rectangle((x, 160, x + 728, 665), radius=20, fill="#FFFFFF")
    left, right = (62, 222), (810, 222)
    with Image.open(source) as original, Image.open(result.output_path) as exported:
        a = ImageOps.contain(original, (688, 380), Image.Resampling.LANCZOS).convert("RGBA")
        b = ImageOps.contain(exported, (688, 380), Image.Resampling.LANCZOS)
        scale_x, scale_y = a.width / original.width, a.height / original.height
        x0, y0, x1, y1 = [round(n * scale) for n, scale in zip(result.crop_coordinates.box,
                                                                  (scale_x, scale_y) * 2, strict=True)]
        veil = Image.new("RGBA", a.size, (255, 255, 255, 166))
        overlay = ImageDraw.Draw(veil)
        overlay.rectangle((x0, y0, x1 - 1, y1 - 1), fill=(255, 255, 255, 0))
        overlay.rectangle((x0, y0, x1 - 1, y1 - 1), outline=(255, 255, 255, 255), width=2)
        dashboard.paste(Image.alpha_composite(a, veil).convert("RGB"), (left[0] + (688 - a.width) // 2, left[1]))
        dashboard.paste(b, (right[0] + (688 - b.width) // 2, right[1]))
        draw.text((left[0], 178), f"SOURCE  /  {original.width} x {original.height} px", font=label, fill="#283C50")
        draw.text((right[0], 178), f"EXPORT  /  {exported.width} x {exported.height} px", font=label, fill="#283C50")
    draw.text((left[0], 625), f"Half-open source box: {result.crop_coordinates.box}", font=small, fill="#526777")
    draw.text((right[0], 625), "Actual exported pixels  /  No guide or overlay", font=small, fill="#526777")
    dashboard.save(path)


def _destination():
    DESTINATION.mkdir(parents=True, exist_ok=True)
    if not any(DESTINATION.iterdir()):
        return DESTINATION
    for index in range(1, 10000):
        path = DESTINATION / f"run_{index:03}"
        try:
            path.mkdir()
            return path
        except FileExistsError:
            continue
    raise RuntimeError("演示运行编号已用尽。")


def _digest(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def main():
    with TemporaryDirectory(dir=PROJECT / ".tools", prefix="stage02-demo-") as scratch:
        scratch = Path(scratch)
        sources, outputs = scratch / "sources", scratch / "exports"
        sources.mkdir()
        outputs.mkdir()
        landscape = generate(sources / "01_original_16x9.png", (1920, 1080))
        portrait = generate(sources / "02_original_9x16.png", (1080, 1920))
        hd = generate(sources / "full_source.png", (6000, 4000))
        originals = {path: _digest(path) for path in (landscape, portrait, hd)}
        artifacts = [landscape, portrait]

        def emit(source, name, id, *, crop=None, options=PNG):
            result = export_photo(source, outputs, preset=PRESETS_BY_ID[id], crop=crop, filename=name, options=options)
            if not result.success:
                raise RuntimeError(result.error_message)
            artifacts.append(result.output_path)
            print(f"{name}: {result.output_width} x {result.output_height}; {result.crop_coordinates.box}")
            return result

        emit(landscape, "03_center_3inch.png", "3inch")
        emit(portrait, "04_center_4inch.png", "4inch")
        basic = emit(landscape, "05_center_5inch.png", "5inch")
        base = compute_center_crop(1920, 1080, "3:2")
        emit(landscape, "06_manual_offset.png", "3inch", crop=move_crop(base, 115, 0, 1920, 1080))
        reduced = resize_crop(base, Corner.BOTTOM_RIGHT, base.right - 450, base.bottom - 300,
                              1920, 1080).normalized(1920, 1080)
        emit(landscape, "07_resize_anchored.png", "3inch", crop=reduced)
        emit(hd, "08_full_resolution.png", "5inch")
        emit(hd, "09_print_300dpi.png", "5inch", options=replace(PNG, mode=ExportMode.PRINT))
        sheet = scratch / "10_comparison.png"
        comparison(landscape, basic, sheet)
        artifacts.append(sheet)
        if any(_digest(path) != digest for path, digest in originals.items()):
            raise RuntimeError("合成原图 SHA-256 验证失败。")
        output = _destination()
        for file in artifacts:
            with file.open("rb") as source, (output / file.name).open("xb") as target:
                shutil.copyfileobj(source, target)
        print(f"Source SHA-256 unchanged. Evidence: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
