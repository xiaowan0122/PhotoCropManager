"""Editable print sizes with rational unit conversion and JSON storage."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from .crop_engine import Orientation, as_ratio, oriented_ratio
from .crop_model import CropError, finite_fraction, validate_size


class Unit(StrEnum):
    MM = "mm"
    CM = "cm"
    INCH = "in"
    PIXEL = "px"
    RATIO = "ratio"


MM = {Unit.MM: Fraction(1), Unit.CM: Fraction(10), Unit.INCH: Fraction("25.4")}


def validate_dpi(dpi):
    if type(dpi) is not int or not 1 <= dpi <= 9600:
        raise CropError("DPI 必须是 1～9600 的整数。")
    return dpi


def _dimension(value):
    if type(value) not in (str, int, float, Fraction):
        raise CropError("尺寸必须是正数。")
    try:
        number = finite_fraction(value)
    except (ValueError, ZeroDivisionError) as exc:
        raise CropError("尺寸必须是正数。") from exc
    if not 0 < number <= 100_000 or number.denominator > 1_000_000:
        raise CropError("尺寸数值或精度超出范围。")
    return number


@dataclass(frozen=True, slots=True)
class SizePreset:
    id: str
    name: str
    width: Fraction
    height: Fraction
    unit: Unit
    default_dpi: int = 300

    def __post_init__(self):
        if type(self.id) is not str or not re.fullmatch("[a-z0-9][a-z0-9_-]{0,31}", self.id):
            raise CropError("尺寸 ID 必须是最多 32 位的小写字母、数字、横线或下划线。")
        if type(self.name) is not str or not self.name.strip() or len(self.name) > 60:
            raise CropError("尺寸名称无效。")
        object.__setattr__(self, "unit", Unit(self.unit))
        object.__setattr__(self, "width", _dimension(self.width))
        object.__setattr__(self, "height", _dimension(self.height))
        if self.unit is Unit.PIXEL and any(n.denominator != 1 for n in (self.width, self.height)):
            raise CropError("像素预设必须使用整数宽高。")
        validate_dpi(self.default_dpi)

    @property
    def ratio(self):
        return self.width / self.height

    @property
    def physical_mm(self):
        if self.unit not in MM:
            return None
        return self.width * MM[self.unit], self.height * MM[self.unit]

    def desired_pixels(self, source_size, orientation=Orientation.AUTO, *, dpi=None):
        validate_size(*source_size)
        target = oriented_ratio(self.ratio, *source_size, orientation)
        width, height = self.width, self.height
        if target != self.ratio:
            width, height = height, width
        if self.unit is Unit.PIXEL:
            return width, height
        if self.unit not in MM:
            raise CropError("仅有宽高比时无法推算冲印像素。")
        dpi = validate_dpi(self.default_dpi if dpi is None else dpi)
        scale = MM[self.unit] / MM[Unit.INCH] * dpi
        return width * scale, height * scale

    def pixels(self, source_size, orientation=Orientation.AUTO, *, dpi=None, ratio=None):
        width, height = self.desired_pixels(source_size, orientation, dpi=dpi)
        a, b = (oriented_ratio(self.ratio, *source_size, orientation)
                if ratio is None else as_ratio(ratio)).as_integer_ratio()
        # Use the smaller ideal axis, then round the common multiplier half up.
        count = (min(width / a, height / b) + Fraction(1, 2)) // 1
        if count < 1:
            raise CropError("冲印尺寸太小，无法得到目标比例的整数像素。")
        return count * a, count * b

    def to_dict(self):
        return {"id": self.id, "name": self.name, "width": str(self.width), "height": str(self.height),
                "unit": self.unit.value, "default_dpi": self.default_dpi}

    @classmethod
    def from_dict(cls, data):
        if type(data) is not dict or data.keys() != {"id", "name", "width", "height", "unit", "default_dpi"}:
            raise CropError("尺寸预设字段无效。")
        return cls(**data)


DEFAULT_PRESETS = tuple(SizePreset(id, name, width, height, Unit.INCH) for id, name, width, height in (
    ("3inch", "三寸", 3, 2), ("4inch", "四寸", 4, 3),
    ("5inch", "五寸", 5, "3.5"), ("6inch", "六寸", 6, 4), ("7inch", "七寸", 7, 5),
))
PRESETS_BY_ID = {preset.id: preset for preset in DEFAULT_PRESETS}


def _validate_collection(presets):
    items = tuple(presets)
    if len(items) > 500 or any(not isinstance(item, SizePreset) for item in items):
        raise CropError("尺寸预设列表无效。")
    if len({item.id for item in items}) != len(items):
        raise CropError("尺寸预设 ID 不得重复。")
    return items


def save_presets(path, presets):
    path = Path(path)
    items = _validate_collection(presets)
    data = json.dumps({"schema_version": 1, "presets": [p.to_dict() for p in items]}, ensure_ascii=False)
    temp = None
    try:
        with NamedTemporaryFile("w", dir=path.parent, suffix=".tmp", encoding="utf-8", delete=False) as stream:
            temp = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def load_presets(path):
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(262145)
        if len(raw) > 262144:
            raise CropError("尺寸预设文件超过 256 KiB。")
        data = json.loads(raw)
        if (type(data) is not dict or data.keys() != {"schema_version", "presets"}
                or type(data["schema_version"]) is not int or data["schema_version"] != 1
                or type(data["presets"]) is not list):
            raise CropError("不支持的尺寸预设版本或结构。")
        return _validate_collection(SizePreset.from_dict(value) for value in data["presets"])
    except (ValueError, TypeError, RecursionError) as exc:
        if isinstance(exc, CropError):
            raise
        raise CropError("无法解析尺寸预设文件。") from exc
