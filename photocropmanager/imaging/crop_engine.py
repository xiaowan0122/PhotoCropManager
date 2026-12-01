"""Exact integer ratio crops, with an opt-in high-complexity approximation."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction

from .crop_model import CropError, PixelCrop, finite_coordinate, finite_fraction, round_pixel, validate_size


class Orientation(StrEnum):
    AUTO = "auto"
    LANDSCAPE = "landscape"
    PORTRAIT = "portrait"


class Corner(StrEnum):
    TOP_LEFT = "top_left"
    TOP_RIGHT = "top_right"
    BOTTOM_LEFT = "bottom_left"
    BOTTOM_RIGHT = "bottom_right"


def detect_orientation(width, height):
    validate_size(width, height)
    return Orientation.LANDSCAPE if width >= height else Orientation.PORTRAIT


def as_ratio(value):
    try:
        if type(value) is tuple and len(value) == 2 and all(type(n) is int and n > 0 for n in value):
            ratio = Fraction(*value)
        elif type(value) in (Fraction, int, float, str):
            ratio = finite_fraction(value.replace(":", "/") if type(value) is str else value)
        else:
            raise TypeError
        if ratio <= 0 or max(ratio.as_integer_ratio()) > 10**24:
            raise ValueError
    except (TypeError, ValueError, ZeroDivisionError) as exc:
        raise CropError("目标宽高比必须为正，格式如 3:2。") from exc
    return ratio


def oriented_ratio(ratio, width, height, orientation=Orientation.AUTO):
    native = detect_orientation(width, height)
    orientation = Orientation(orientation)
    direction = native if orientation is Orientation.AUTO else orientation
    value = as_ratio(ratio)
    return max(value, 1 / value) if direction is Orientation.LANDSCAPE else min(value, 1 / value)


@dataclass(frozen=True, slots=True)
class CropPlan:
    crop: PixelCrop
    requested_ratio: Fraction
    effective_ratio: Fraction

    @property
    def approximated(self):
        return self.requested_ratio != self.effective_ratio


def _area(width, height, ratio):
    a, b = ratio.as_integer_ratio()
    return (min(width // a, height // b) ** 2) * a * b


def plan_center_crop(width, height, ratio, orientation=Orientation.AUTO, *, approximate=False):
    requested = oriented_ratio(ratio, width, height, orientation)
    a, b = requested.as_integer_ratio()
    effective = requested
    exact_area = _area(width, height, requested)
    # Compare with the continuous ideal, then prioritize retained area within
    # an explicit 0.5% ratio tolerance and keep each reduced component <= 128.
    continuous = min(Fraction(width, a), Fraction(height, b)) ** 2 * a * b
    if approximate and max(a, b) > 128 and exact_area < continuous * Fraction(98, 100):
        candidates = []
        for denominator in range(1, min(height, 128) + 1):
            lower = max(1, -(-(requested * denominator * Fraction(199, 200)) // 1))
            upper = min(width, 128, (requested * denominator * Fraction(201, 200)) // 1)
            for numerator in range(lower, upper + 1):
                candidate = Fraction(numerator, denominator)
                if ((requested > 1 and candidate < 1) or (requested < 1 and candidate > 1)):
                    continue
                area = _area(width, height, candidate)
                if area > exact_area:
                    candidates.append((area, -abs(candidate - requested), candidate))
        if candidates:
            effective = max(candidates)[2]
    a, b = effective.as_integer_ratio()
    count = min(width // a, height // b)
    if count < 1:
        raise CropError(f"原图太小，无法生成 {a}:{b} 的整数像素裁剪框。")
    cw, ch = count * a, count * b
    left, top = (width - cw) // 2, (height - ch) // 2
    return CropPlan(PixelCrop(left, top, left + cw, top + ch), requested, effective)


def compute_center_crop(width, height, ratio, orientation=Orientation.AUTO, *, approximate=False):
    return plan_center_crop(width, height, ratio, orientation, approximate=approximate).crop


reset_center_crop = compute_center_crop
change_orientation = compute_center_crop


def validate_crop(crop, width, height, ratio=None):
    if not isinstance(crop, PixelCrop):
        raise CropError("需要原图像素裁剪框。")
    crop.validate(width, height)
    if ratio is not None and Fraction(crop.crop_width, crop.crop_height) != as_ratio(ratio):
        raise CropError("裁剪框宽高比与目标冲突。")
    return crop


def clamp_crop(crop, width, height, *, left=None, top=None):
    """Clip a requested origin, without changing the existing width/height."""
    validate_size(width, height)
    cw, ch = crop.crop_width, crop.crop_height
    if cw > width or ch > height:
        raise CropError("裁剪框尺寸超过原图，不能用平移修复。")
    x = crop.left if left is None else finite_coordinate(left)
    y = crop.top if top is None else finite_coordinate(top)
    x = min(width - cw, max(0, round_pixel(x)))
    y = min(height - ch, max(0, round_pixel(y)))
    return PixelCrop(x, y, x + cw, y + ch)


def move_crop(crop, dx, dy, width, height):
    validate_crop(crop, width, height)
    return clamp_crop(crop, width, height, left=crop.left + finite_coordinate(dx),
                      top=crop.top + finite_coordinate(dy))


def resize_crop(crop, corner, x, y, width, height, *, min_size=(1, 1)):
    """Project the active corner onto its ratio ray; retain the opposite corner."""
    validate_crop(crop, width, height)
    validate_size(*min_size)
    ratio = Fraction(crop.crop_width, crop.crop_height)
    a, b = ratio.as_integer_ratio()
    x, y = finite_coordinate(x), finite_coordinate(y)
    corner = Corner(corner)
    sx = -1 if corner in (Corner.TOP_LEFT, Corner.BOTTOM_LEFT) else 1
    sy = -1 if corner in (Corner.TOP_LEFT, Corner.TOP_RIGHT) else 1
    ax = crop.right if sx < 0 else crop.left
    ay = crop.bottom if sy < 0 else crop.top
    maximum = min((ax if sx < 0 else width - ax) // a,
                  (ay if sy < 0 else height - ay) // b)
    minimum = max((min_size[0] + a - 1) // a, (min_size[1] + b - 1) // b)
    if minimum > maximum:
        raise CropError("当前锚点下无法达到最小裁剪尺寸。")
    count = round_pixel((sx * (x - ax) * a + sy * (y - ay) * b) / (a * a + b * b))
    count = min(maximum, max(minimum, count))
    bx, by = ax + sx * a * count, ay + sy * b * count
    return PixelCrop(min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
