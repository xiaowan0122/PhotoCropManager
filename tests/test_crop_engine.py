from dataclasses import replace
from fractions import Fraction
import json

import pytest

from photocropmanager.imaging.crop_engine import (
    Corner, Orientation, change_orientation, clamp_crop, compute_center_crop, detect_orientation,
    move_crop, plan_center_crop, reset_center_crop, resize_crop, validate_crop,
)
from photocropmanager.imaging.crop_model import CropError, NormalizedCrop, PixelCrop
from photocropmanager.imaging.photo_model import PreviewMap
from photocropmanager.imaging.size_presets import DEFAULT_PRESETS, SizePreset, Unit, load_presets, save_presets

FORMATS = [(1920, 1080), (1080, 1920), (1200, 900), (900, 1200), (1200, 800), (800, 1200),
           (1000, 1000), (16001, 107), (107, 16001)]
TARGETS = [*(p.ratio for p in DEFAULT_PRESETS), Fraction(13, 9)]


@pytest.mark.parametrize("size", FORMATS)
@pytest.mark.parametrize("ratio", TARGETS, ids=("3inch", "4inch", "5inch", "6inch", "7inch", "custom"))
def test_center_is_largest_exact_crop(size, ratio):
    width, height = size
    goal = ratio if width >= height else 1 / ratio
    a, b = goal.as_integer_ratio()
    crop = compute_center_crop(*size, ratio)
    assert Fraction(crop.crop_width, crop.crop_height) == goal
    assert crop.crop_width + a > width or crop.crop_height + b > height
    assert (width - crop.right) - crop.left in (0, 1)
    assert (height - crop.bottom) - crop.top in (0, 1)
    assert validate_crop(crop, *size, goal) == crop
    assert NormalizedCrop.from_dict(json.loads(json.dumps(crop.normalized(*size).to_dict()))).pixels(*size) == crop


def test_documented_five_inch_crop_and_tiny_error():
    crop = compute_center_crop(6000, 4000, (20, 14))
    assert crop == PixelCrop(145, 1, 5855, 3998)
    assert crop.area == 5710 * 3997
    assert crop.retained_ratio(6000, 4000) == crop.area / 24_000_000
    with pytest.raises(CropError, match="太小"):
        compute_center_crop(2, 1, "10:7")
    assert compute_center_crop(1, 1, "1:1") == PixelCrop(0, 0, 1, 1)


def test_custom_ratio_approximation_is_bounded_and_explicit():
    strict = plan_center_crop(6000, 3950, (1001, 1000))
    approximate = plan_center_crop(6000, 3950, (1001, 1000), approximate=True)
    assert not strict.approximated and approximate.approximated
    assert abs(approximate.effective_ratio / strict.requested_ratio - 1) <= Fraction(1, 200)
    assert approximate.crop.area > strict.crop.area * 1.5
    assert Fraction(approximate.crop.crop_width, approximate.crop.crop_height) == approximate.effective_ratio
    with pytest.raises(CropError):
        compute_center_crop(100, 100, "1e1000000000")


@pytest.mark.parametrize(("size", "expected"), [((9, 6), Orientation.LANDSCAPE), ((6, 9), Orientation.PORTRAIT),
                                              ((6, 6), Orientation.LANDSCAPE)])
def test_direction_modes(size, expected):
    assert detect_orientation(*size) is expected
    for direction, ratio in ((Orientation.LANDSCAPE, Fraction(3, 2)), (Orientation.PORTRAIT, Fraction(2, 3))):
        crop = change_orientation(*size, (3, 2), direction)
        assert Fraction(crop.crop_width, crop.crop_height) == ratio
    assert reset_center_crop(*size, (3, 2)) == compute_center_crop(*size, (3, 2))


@pytest.mark.parametrize(("dx", "dy", "expected"), [
    (-7, 0, (3, 10)), (5, 0, (15, 10)), (0, -4, (10, 6)), (0, 10, (10, 20)),
    (-1000, 1000, (0, 38)), (1000, -1000, (32, 0)), (2, -3, (12, 7)),
])
def test_move_retains_size_and_clamps(dx, dy, expected):
    moved = move_crop(PixelCrop(10, 10, 28, 22), dx, dy, 50, 50)
    assert moved.box == (*expected, expected[0] + 18, expected[1] + 12)
    assert clamp_crop(moved, 50, 50) == moved


@pytest.mark.parametrize(("corner", "target", "expected"), [
    (Corner.TOP_LEFT, (8, 12), PixelCrop(8, 12, 50, 40)),
    (Corner.TOP_RIGHT, (62, 12), PixelCrop(20, 12, 62, 40)),
    (Corner.BOTTOM_LEFT, (8, 48), PixelCrop(8, 20, 50, 48)),
    (Corner.BOTTOM_RIGHT, (62, 48), PixelCrop(20, 20, 62, 48)),
])
def test_four_resize_anchors(corner, target, expected):
    resized = resize_crop(PixelCrop(20, 20, 50, 40), corner, *target, 80, 80)
    assert resized == expected
    assert Fraction(resized.crop_width, resized.crop_height) == Fraction(3, 2)


def test_resize_limits_and_percent_conversion():
    base = PixelCrop(20, 20, 50, 40)
    assert resize_crop(base, Corner.BOTTOM_RIGHT, -100, -100, 80, 60, min_size=(12, 10)) == PixelCrop(20, 20, 35, 30)
    assert resize_crop(base, Corner.BOTTOM_RIGHT, 900, 900, 80, 60) == PixelCrop(20, 20, 80, 60)
    with pytest.raises(CropError, match="最小"):
        resize_crop(base, Corner.BOTTOM_RIGHT, 35, 35, 80, 60, min_size=(61, 2))
    assert NormalizedCrop(.125, .375, .5, .375).pixels(4, 4) == PixelCrop(1, 2, 3, 3)
    assert PixelCrop.from_dict(base.to_dict()) == base
    assert base.normalized(80, 80).area == base.retained_ratio(80, 80)
    with pytest.raises(CropError, match="非空"):
        NormalizedCrop(0, 0, .001, .001).pixels(4, 4)
    for values in [(.8, .5, .3, .5), (0, 0, 0, 1), (float("nan"), 0, 1, 1)]:
        with pytest.raises(CropError):
            NormalizedCrop(*values)


def test_scene_map_is_independent_from_display_zoom():
    mapping = PreviewMap((4031, 2999), (2048, 1524))
    assert mapping.preview_to_source(2048, 1524) == (4031, 2999)
    preview = mapping.source_to_preview(777, 999)
    assert mapping.scene_to_source(preview[0] + 9, preview[1] - 4, origin=(9, -4)) == pytest.approx((777, 999))


@pytest.mark.parametrize(("preset", "size", "pixels"), list(zip(DEFAULT_PRESETS,
    [("76.2", "50.8"), ("101.6", "76.2"), ("127", "88.9"), ("152.4", "101.6"), ("177.8", "127")],
    [(900, 600), (1200, 900), (1500, 1050), (1800, 1200), (2100, 1500)], strict=True)))
def test_standard_presets(preset, size, pixels):
    assert preset.physical_mm == tuple(map(Fraction, size))
    assert preset.pixels((6000, 4000)) == pixels
    assert preset.pixels((4000, 6000)) == pixels[::-1]


def test_custom_units_and_editable_json(tmp_path):
    presets = (SizePreset("mm", "毫米", "25.4", "50.8", Unit.MM),
               SizePreset("cm", "厘米", "2.54", "5.08", Unit.CM, 600),
               SizePreset("px", "像素", 1280, 720, Unit.PIXEL),
               SizePreset("ratio", "比例", 13, 9, Unit.RATIO),
               replace(DEFAULT_PRESETS[0], name="调整后", width=4))
    path = tmp_path / "尺寸.json"
    save_presets(path, presets)
    assert load_presets(path) == presets
    with pytest.raises(CropError):
        SizePreset("bad", "无效", "1e9999999999", 1, Unit.INCH)
    assert presets[0].pixels((4000, 6000)) == (300, 600)
    assert presets[1].pixels((6000, 4000)) == (1200, 600)
    assert presets[2].pixels((4000, 6000)) == (720, 1280)
    assert presets[3].ratio == Fraction(13, 9)
    with pytest.raises(CropError):
        presets[3].pixels((6000, 4000))
    with pytest.raises(CropError):
        save_presets(path, (presets[0], presets[0]))
    assert load_presets(path) == presets
