from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import struct
import zlib

import numpy as np
import pytest
from PIL import Image, ImageChops, JpegImagePlugin
import tifffile

from photocropmanager.imaging.color_manager import ColorPolicy, MetadataPolicy, srgb_profile
from photocropmanager.imaging.crop_engine import Corner, Orientation, compute_center_crop, move_crop, resize_crop
from photocropmanager.imaging.crop_model import PixelCrop
from photocropmanager.imaging.export_engine import ExportFormat, ExportMode, ExportOptions, export_photo
from photocropmanager.imaging.image_loader import ImageReadError, generate_preview, open_oriented, read_metadata
from photocropmanager.imaging import raw_decoder
from photocropmanager.imaging.size_presets import PRESETS_BY_ID
from scripts.stage02_fixtures import chart, generate

PNG = ExportOptions(format=ExportFormat.PNG)


@pytest.fixture
def folders(tmp_path):
    source, output = tmp_path / "原始 照片", tmp_path / "导出 文件"
    source.mkdir()
    output.mkdir()
    return source, output


def _mapped(x, y, w, h, tag):
    return ((x, y), (w - 1 - x, y), (w - 1 - x, h - 1 - y), (x, h - 1 - y),
            (y, x), (h - 1 - y, x), (h - 1 - y, w - 1 - x), (y, w - 1 - x))[tag - 1]


@pytest.mark.parametrize("orientation", range(1, 9))
@pytest.mark.parametrize(("fmt", "suffix", "save_options"), [
    ("JPEG", ".JpEg", {"quality": 100, "subsampling": 0}), ("PNG", ".png", {}),
    ("TIFF", ".tif", {}), ("TIFF", ".TIFF", {"compression": "tiff_adobe_deflate"}),
], ids=("JPEG", "PNG", "TIFF_raw", "TIFF_deflate"))
def test_all_exif_orientations_by_pixel_and_export(folders, orientation, fmt, suffix, save_options):
    source, out = folders
    path = source / ("方向" + suffix)
    size = (19, 11)
    raw = Image.fromarray(np.arange(size[0] * size[1] * 3, dtype="uint8").reshape(size[1], size[0], 3))
    exif = Image.Exif()
    exif[274] = orientation
    raw.save(path, format=fmt, exif=exif, **save_options)
    if fmt == "JPEG":
        with Image.open(path) as encoded:
            raw = encoded.copy()  # Raw JPEG pixels, before EXIF orientation.
    info = read_metadata(path)
    assert info.original_size == size and info.exif_orientation == orientation
    assert info.oriented_size == (size[::-1] if orientation >= 5 else size)
    assert info.name == path.name and info.file_size == path.stat().st_size and info.format == fmt
    expected = Image.new("RGB", info.oriented_size)
    for y in range(size[1]):
        for x in range(size[0]):
            expected.putpixel(_mapped(x, y, *size, orientation), raw.getpixel((x, y)))
    with open_oriented(path) as photo:
        assert ImageChops.difference(photo.image, expected).getbbox() is None
    preview = generate_preview(path, 5)
    assert max(preview.image.size) == 5 and preview.mapping.source_size == info.oriented_size
    export = export_photo(path, out, options=PNG)
    assert export.success, export.error_message
    with Image.open(export.output_path) as image:
        assert image.size == expected.size and image.getexif().get(274, 1) == 1
        assert ImageChops.difference(image, expected).getbbox() is None


@pytest.mark.parametrize("suffix", [".JPG", ".JPEG", ".jpg", ".unrelated"])
def test_jpeg_quality_dpi_and_actual_format(folders, suffix):
    source, out = folders
    path = source / ("带 空格 " + "长" * 150 + suffix)
    raster = Image.new("RGB", (210, 140), (104, 163, 217))
    raster.save(path, format="JPEG", quality=100, subsampling=0)
    metadata = read_metadata(path, validate_pixels=True)
    assert metadata.original_ratio == Fraction(3, 2)
    assert metadata.bit_depth == 8 and metadata.bits_per_sample == (8, 8, 8)
    original = sha256(path.read_bytes()).digest()
    first = export_photo(path, out, preset=PRESETS_BY_ID["5inch"])
    second = export_photo(path, out, preset=PRESETS_BY_ID["5inch"],
                          options=ExportOptions(jpeg_quality=55))
    assert first.success and second.success, (first.error_message, second.error_message)
    assert first.output_path.name.endswith("_5inch.jpg")
    assert second.output_path.name.endswith("_5inch_001.jpg")
    with Image.open(first.output_path) as high, Image.open(second.output_path) as low:
        assert high.format == "JPEG" and high.size == (200, 140)
        assert high.info["dpi"] == (300, 300)
        assert JpegImagePlugin.get_sampling(high) == 0
        assert max(high.quantization[0]) == 1 and max(low.quantization[0]) > 1
        assert high.getpixel((30, 40)) == pytest.approx((104, 163, 217), abs=2)
    assert sha256(path.read_bytes()).digest() == original


@pytest.mark.parametrize("fmt", (ExportFormat.PNG, ExportFormat.TIFF))
def test_lossless_rgba_and_jpeg_composite(folders, fmt):
    source, out = folders
    path = source / "alpha.png"
    image = Image.new("RGBA", (42, 28), (250, 1, 70, 0))
    image.paste((2, 91, 220, 255), (20, 0, 42, 28))
    image.paste((230, 20, 120, 128), (10, 0, 20, 28))
    image.save(path)
    lossless = export_photo(path, out, options=ExportOptions(format=fmt))
    assert lossless.success, lossless.error_message
    with Image.open(lossless.output_path) as actual:
        assert actual.mode == "RGBA" and actual.tobytes() == image.tobytes()
        if fmt == ExportFormat.TIFF:
            assert actual.tag_v2[259] in (8, 32946) and actual.tag_v2[258] == (8, 8, 8, 8)
    jpg = export_photo(path, out, options=ExportOptions(jpeg_background=(11, 22, 33)))
    assert jpg.success, jpg.error_message
    with Image.open(jpg.output_path) as actual:
        assert actual.mode == "RGB"
        assert actual.getpixel((4, 12)) == pytest.approx((11, 22, 33), abs=3)
        assert actual.getpixel((14, 12)) == pytest.approx((121, 21, 77), abs=4)
        assert actual.getpixel((32, 12)) == pytest.approx((2, 91, 220), abs=3)


@pytest.mark.parametrize("mode", ["L", "LA"])
def test_gray_modes(folders, mode):
    source, out = folders
    path = source / f"{mode}.png"
    pixel = 171 if mode == "L" else (171, 207)
    Image.new(mode, (48, 32), pixel).save(path)
    assert read_metadata(path).mode == mode
    result = export_photo(path, out, options=PNG)
    assert result.success, result.error_message
    with Image.open(result.output_path) as actual:
        assert actual.mode == mode and actual.getpixel((13, 5)) == pixel


def test_indexed_png_transparency(folders):
    source, out = folders
    path = source / "indexed.png"
    image = Image.new("P", (21, 14), 0)
    image.putpalette([0, 0, 255, 255, 20, 60] + [0] * 762)
    image.paste(1, (10, 0, 21, 14))
    image.save(path, transparency=0, bits=1)
    result = export_photo(path, out, options=PNG)
    assert result.success, result.error_message
    with Image.open(result.output_path) as actual:
        assert actual.getpixel((0, 0)) == (0, 0, 255, 0)
        assert actual.getpixel((20, 0)) == (255, 20, 60, 255)


def test_original_mode_ignores_preview_and_preserves_edited_pixel_location(folders):
    source, out = folders
    path = generate(source / "Test.png", (4025, 2301))
    preview = generate_preview(path)
    assert preview.image.size == (2048, 1171)
    assert preview.mapping.preview_to_source(*preview.image.size) == (4025, 2301)
    preview.image.paste("black", (0, 0, *preview.image.size))
    initial = compute_center_crop(4025, 2301, "3:2")
    moved = move_crop(initial, 280, 0, 4025, 2301)
    edited = resize_crop(moved, Corner.BOTTOM_RIGHT, moved.right - 300, moved.bottom - 200, 4025, 2301)
    result = export_photo(path, out, crop=edited.normalized(4025, 2301), options=PNG)
    assert result.success, result.error_message
    assert result.crop_coordinates == edited
    assert (result.output_width, result.output_height) == (edited.crop_width, edited.crop_height)
    with Image.open(path) as raw, Image.open(result.output_path) as output:
        assert output.size[0] > 2048
        assert ImageChops.difference(raw.crop(edited.box), output).getbbox() is None


def test_print_custom_and_no_silent_upscale(folders):
    source, out = folders
    path = generate(source / "照片.png", (1920, 1200))
    preset = PRESETS_BY_ID["5inch"]
    printed = export_photo(path, out, preset=preset, options=replace(PNG, mode=ExportMode.PRINT))
    assert printed.success, printed.error_message
    with Image.open(printed.output_path) as image, Image.open(path) as original:
        assert image.info["dpi"][0] == pytest.approx(300, abs=.01)
        assert image.size == (1500, 1050)
        reduced = original.crop(printed.crop_coordinates.box).resize((1500, 1050), Image.Resampling.LANCZOS)
        assert image.tobytes() == reduced.tobytes()
    custom = replace(PNG, mode=ExportMode.CUSTOM, width=400, height=280, dpi=200)
    success = export_photo(path, out, preset=preset, options=custom)
    assert success.success and (success.output_width, success.output_height) == (400, 280)
    bad = export_photo(path, out, preset=preset, options=replace(custom, height=281))
    assert not bad.success and "比例" in bad.error_message
    small = generate(source / "Small.png", (120, 80))
    low = export_photo(small, out, preset=preset, options=replace(PNG, mode=ExportMode.PRINT))
    assert not low.success and "未获授权" in low.error_message and "放大" in low.warnings[0]
    assert low.output_path is None
    allowed = export_photo(small, out, preset=preset, options=replace(custom, allow_upscale=True))
    assert allowed.success and "放大" in allowed.warnings[0]
    forced = export_photo(path, out, preset=preset, orientation=Orientation.PORTRAIT,
                          options=replace(custom, width=280, height=400))
    assert forced.success and (forced.output_width, forced.output_height) == (280, 400)


def _linear_rgb_icc():
    """Use the stock sRGB primaries with generated, linear transfer curves."""
    profile = bytearray(srgb_profile())
    count = int.from_bytes(profile[128:132], "big")
    for index in range(132, 132 + 12 * count, 12):
        tag, offset, size = struct.unpack_from(">4sII", profile, index)
        if tag in (b"rTRC", b"gTRC", b"bTRC"):
            assert size >= 14
            profile[offset:offset + 14] = b"curv" + b"\0" * 4 + struct.pack(">IH", 1, 256)
    profile[84:100] = b"\0" * 16
    return bytes(profile)


def test_icc_preservation_and_real_conversion(folders):
    source, out = folders
    path = source / "linear.png"
    profile = _linear_rgb_icc()
    Image.new("RGBA", (37, 25), (64, 128, 192, 187)).save(path, icc_profile=profile)
    assert read_metadata(path).has_icc
    kept = export_photo(path, out, options=PNG)
    changed = export_photo(path, out, options=replace(PNG, color=ColorPolicy.SRGB))
    assert kept.success and changed.success, (kept.error_message, changed.error_message)
    with Image.open(kept.output_path) as original, Image.open(changed.output_path) as converted:
        assert original.info["icc_profile"] == profile
        assert original.getpixel((0, 0)) == (64, 128, 192, 187)
        assert converted.info["icc_profile"] == srgb_profile()
        assert converted.getpixel((0, 0)) == pytest.approx((137, 188, 225, 187), abs=2)
    bad = source / "badicc.png"
    Image.new("RGB", (20, 20)).save(bad, icc_profile=b"not a profile")
    invalid = export_photo(bad, out, options=PNG)
    assert not invalid.success and "ICC" in invalid.error_message


@pytest.mark.parametrize("fmt", list(ExportFormat))
def test_metadata_policies_and_new_dimensions(folders, fmt):
    source, out = folders
    image = source / "privacy.png"
    exif = Image.Exif()
    exif[271] = "Camera Model Maker"
    exif[315] = "Personal name"
    exif[274] = 8
    exif[34853] = {1: "N", 2: (1.0, 2.0, 3.0)}
    exif[34665] = {36867: "2026:01:01 01:00:00", 42033: "Private serial", 40962: 72, 40963: 44}
    Image.new("RGB", (72, 44)).save(image, exif=exif)
    for policy in MetadataPolicy:
        result = export_photo(image, out, target_ratio="3:2", options=ExportOptions(format=fmt, metadata=policy))
        assert result.success, result.error_message
        with Image.open(result.output_path) as saved:
            assert saved.size == (44, 66)
            tags = saved.getexif()
            assert tags.get(274, 1) == 1 and saved.info["icc_profile"] == srgb_profile()
            if policy is MetadataPolicy.STRIP:
                assert 271 not in tags and 34665 not in tags and 34853 not in tags
            else:
                assert tags[271] == "Camera Model Maker"
                capture = tags.get_ifd(34665)
                assert (capture[40962], capture[40963]) == (44, 66)
                assert capture[36867] == "2026:01:01 01:00:00"
                assert (34853 in tags) == (policy is MetadataPolicy.PRESERVE)
                assert (315 in tags) == (policy is MetadataPolicy.PRESERVE)
                assert (42033 in capture) == (policy is MetadataPolicy.PRESERVE)


def test_high_bit_and_special_images_are_not_silently_converted(folders):
    source, out = folders
    tiff = source / "high_rgb.tiff"
    png = source / "high_gray.png"
    rgb_png = source / "high_rgb.png"
    cmyk = source / "cmyk.jpg"
    tifffile.imwrite(tiff, np.full((12, 18, 3), 1921, dtype=np.uint16), photometric="rgb")
    Image.fromarray(np.full((12, 18), 60000, dtype=np.uint16)).save(png)
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    rgb_png.write_bytes(b"\x89PNG\r\n\x1a\n"
                        + chunk(b"IHDR", struct.pack(">IIBBBBB", 3, 2, 16, 2, 0, 0, 0))
                        + chunk(b"IDAT", zlib.compress((b"\0" + b"\x12\x98" * 9) * 2))
                        + chunk(b"IEND", b""))
    Image.new("CMYK", (18, 12)).save(cmyk)
    assert read_metadata(tiff).bits_per_sample == (16, 16, 16)
    assert read_metadata(png).bit_depth == 16
    assert read_metadata(rgb_png).mode == "RGB" and read_metadata(rgb_png).bits_per_sample == (16,) * 3
    assert read_metadata(cmyk).mode == "CMYK"
    for path in (tiff, png, rgb_png, cmyk):
        result = export_photo(path, out, options=PNG)
        assert not result.success and "不可靠处理" in result.error_message
    assert not list(out.iterdir())


def test_raw_stub_corruption_and_decompression_limit(folders, monkeypatch):
    source, out = folders
    raw = source / "DSC.ARW"
    raw.write_bytes(b"not raw pixel data")
    assert raw_decoder.is_raw_candidate(raw) and not raw_decoder.can_decode(raw)
    for fn in (raw_decoder.read_metadata, raw_decoder.decode_preview, raw_decoder.decode_full_resolution):
        with pytest.raises(raw_decoder.RawNotSupportedError):
            fn(raw)
    assert "RAW" in export_photo(raw, out).error_message
    broken = source / "broken.jpg"
    broken.write_bytes(b"not a jpeg")
    with pytest.raises(ImageReadError, match="损坏"):
        read_metadata(broken)
    ok = generate(source / "size.jpg", (240, 160))
    truncated = source / "truncated.jpg"
    truncated.write_bytes(ok.read_bytes()[:800])
    assert not export_photo(truncated, out).success
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 35000)
    with pytest.raises(ImageReadError, match="安全解码"):
        read_metadata(ok)
    assert Image.MAX_IMAGE_PIXELS == 35000 and not list(out.iterdir())

@pytest.mark.parametrize(("fmt", "orientation", "effective"), [
    ("JPEG", 0, 1), ("MPO", 0, 1), ("MPO", 6, 6), ("MPO", 8, 8),
])
def test_jpeg_family_primary_image_import_preview_and_export(folders, fmt, orientation, effective):
    from PIL import ImageOps
    from photocropmanager.workers.photo_jobs import scan_paths

    source, out = folders
    path = source / "相机照片.jpg"
    exif = Image.Exif()
    exif[274] = orientation
    original = Image.fromarray(np.arange(19 * 11 * 3, dtype="uint8").reshape(11, 19, 3))
    options = {"save_all": True, "append_images": [Image.new("RGB", (9, 7), "red")]} if fmt == "MPO" else {}
    original.save(path, format=fmt, exif=exif, **options)
    original_digest = sha256(path.read_bytes()).hexdigest()

    found, warnings = scan_paths([source])
    assert not warnings and len(found) == 1 and not found[0].error
    info = found[0].info
    assert info.format == fmt and info.exif_orientation == effective
    assert info.frame_count == (2 if fmt == "MPO" else 1)
    with Image.open(path) as encoded:
        expected = ImageOps.exif_transpose(encoded)
    preview = generate_preview(path)
    assert preview.image.size == expected.size and preview.warnings
    assert ImageChops.difference(preview.image, expected).getbbox() is None
    exported = export_photo(path, out, options=PNG)
    assert exported.success, exported.error_message
    assert exported.warnings
    with Image.open(exported.output_path) as image:
        assert image.getexif().get(274, 1) == 1
        assert ImageChops.difference(image, expected).getbbox() is None
    assert sha256(path.read_bytes()).hexdigest() == original_digest
