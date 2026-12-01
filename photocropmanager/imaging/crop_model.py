"""Half-open pixel rectangles and their normalized serialization."""

from dataclasses import asdict, dataclass
from fractions import Fraction
from math import floor, isfinite, ulp
import re


class CropError(ValueError):
    """The requested crop cannot be represented in the source image."""


def finite_fraction(value):
    # Bound user-entered exponents before Fraction can allocate a giant integer.
    if type(value) not in (Fraction, str, int, float):
        raise CropError("需要有限数值。")
    if type(value) is Fraction:
        return value
    if type(value) is int:
        return Fraction(value)
    token = str(value).strip()
    exponent = re.search(r"[eE]([+-]?[0-9]+)$", token)
    if len(token) > 48 or (exponent and abs(int(exponent[1])) > 12):
        raise CropError("尺寸或比例精度超出范围。")
    return Fraction(token)


def validate_size(width: int, height: int) -> None:
    if any(type(n) is not int or n < 1 for n in (width, height)):
        raise CropError("图像宽高必须是正整数。")


def round_pixel(value: float) -> int:
    # Repair a few ULPs at a half-pixel when reversing normalization.
    return floor(value + 0.5 + 4 * ulp(value))


@dataclass(frozen=True, slots=True)
class PixelCrop:
    left: int
    top: int
    right: int
    bottom: int

    def __post_init__(self):
        if (any(type(n) is not int for n in (self.left, self.top, self.right, self.bottom))
                or not (0 <= self.left < self.right and 0 <= self.top < self.bottom)):
            raise CropError("裁剪框必须是非空的半开整数坐标。")

    @property
    def crop_width(self):
        return self.right - self.left

    @property
    def crop_height(self):
        return self.bottom - self.top

    @property
    def area(self):
        return self.crop_width * self.crop_height

    @property
    def box(self):
        return self.left, self.top, self.right, self.bottom

    def validate(self, width, height):
        validate_size(width, height)
        if self.right > width or self.bottom > height:
            raise CropError("裁剪框超出方向修正后的原图。")
        return self

    def retained_ratio(self, width, height):
        self.validate(width, height)
        return self.area / (width * height)

    def normalized(self, width, height):
        self.validate(width, height)
        return NormalizedCrop(self.left / width, self.top / height,
                              self.crop_width / width, self.crop_height / height)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        return _from_dict(cls, data, {"left", "top", "right", "bottom"})


@dataclass(frozen=True, slots=True)
class NormalizedCrop:
    x: float
    y: float
    width: float
    height: float

    def __post_init__(self):
        values = (self.x, self.y, self.width, self.height)
        if (any(type(n) not in (int, float) or not 0 <= n <= 1 for n in values)
                or self.width <= 0 or self.height <= 0
                or self.x + self.width > 1 + 4 * ulp(1.0)
                or self.y + self.height > 1 + 4 * ulp(1.0)):
            raise CropError("归一化裁剪框必须非空且位于 0～1 之间。")

    @property
    def area(self):
        return self.width * self.height

    def pixels(self, width, height):
        validate_size(width, height)
        return PixelCrop(round_pixel(self.x * width), round_pixel(self.y * height),
                         min(width, round_pixel((self.x + self.width) * width)),
                         min(height, round_pixel((self.y + self.height) * height))).validate(width, height)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        return _from_dict(cls, data, {"x", "y", "width", "height"})


def _from_dict(model, data, keys):
    if type(data) is not dict or data.keys() != keys:
        raise CropError("裁剪坐标字段无效。")
    return model(**data)


def finite_coordinate(value):
    if type(value) not in (int, float) or abs(value) > 10**15 or not isfinite(value):
        raise CropError("坐标必须是有限数值。")
    return value
