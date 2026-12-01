"""Strict allow-listed JSON boundary for both shipped and user themes."""

from dataclasses import fields
import json
from pathlib import Path
import re
import unicodedata

from .theme_model import ThemeModel

MAX_JSON_BYTES = 32 * 1024
COLOR_FIELDS = ("start_color", "middle_color", "end_color", "accent_color",
                "panel_color", "text_color", "canvas_background")
BUILTIN_IDS = (
    "mint_forest", "sakura_peach", "sunny_coast", "lavender_dream",
    "cream_sun", "lime_matcha", "minimal_white", "starry_blue",
)
USER_ID = re.compile(r"custom_[0-9a-f]{32}\Z", re.ASCII)
FIELDS = {field.name for field in fields(ThemeModel)}


class ThemeError(ValueError):
    """A configuration cannot safely be used."""


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ThemeError(f"JSON 字段重复：{key}")
        result[key] = value
    return result


def _parse_int(token):
    if len(token) > 12:
        raise ThemeError("JSON 整数超出支持范围。")
    return int(token)


def _reject_constant(token):
    raise ThemeError(f"JSON 不允许使用 {token}。")


def read_json(path: Path):
    try:
        if not path.is_file():
            raise ThemeError("请选择普通 JSON 文件。")
        with path.open("rb") as stream:
            data = stream.read(MAX_JSON_BYTES + 1)
        if len(data) > MAX_JSON_BYTES:
            raise ThemeError("JSON 文件超过 32 KiB。")
        return json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique,
                          parse_int=_parse_int, parse_constant=_reject_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ThemeError("JSON 格式无效。") from exc


class ThemeValidator:
    @staticmethod
    def color(value) -> str:
        if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            return value.upper()
        if (type(value) is list and len(value) == 3
                and all(type(part) is int and 0 <= part <= 255 for part in value)):
            return "#{:02X}{:02X}{:02X}".format(*value)
        raise ThemeError("颜色必须是 #RRGGBB 或三个 0～255 的 RGB 整数。")

    @staticmethod
    def label(value, field: str, limit: int) -> str:
        if type(value) is not str or not 1 <= len(value.strip()) <= limit:
            raise ThemeError(f"{field} 长度无效。")
        value = value.strip()
        if any(unicodedata.category(char)[0] not in "LNMPZ" or char in '/\\:;"\'' 
               or (char.isspace() and char != " ") for char in value):
            raise ThemeError(f"{field} 含不支持的字符。")
        return value

    @classmethod
    def validate(cls, value) -> ThemeModel:
        if type(value) is not dict or type(value.get("schema_version")) is not int:
            raise ThemeError("缺少有效的 schema_version。")
        data = value.copy()
        if data["schema_version"] == 0:
            # Version 0 used the same IDs and core fields, before these options.
            for key, default in (("middle_color", "#EAF6F3"), ("animation_enabled", True),
                                 ("canvas_background", "#808080")):
                data.setdefault(key, default)
            data["schema_version"] = 1
        if data["schema_version"] != 1:
            raise ThemeError("不支持此主题版本。")
        if set(data) != FIELDS:
            raise ThemeError("主题缺少必需字段，或包含不支持的字段。")
        key = data["id"]
        if type(key) is not str or (key not in BUILTIN_IDS and not USER_ID.fullmatch(key)):
            raise ThemeError("主题 ID 无效。")
        data["name"] = cls.label(data["name"], "主题名称", 40)
        data["font_family"] = cls.label(data["font_family"], "字体名称", 80)
        for field in COLOR_FIELDS:
            data[field] = cls.color(data[field])
        for field, low, high in (("gradient_angle", 0, 360), ("panel_radius", 0, 24),
                                 ("button_radius", 0, 24), ("font_size", 9, 22)):
            if type(data[field]) is not int or not low <= data[field] <= high:
                raise ThemeError(f"{field} 必须是 {low}～{high} 的整数。")
        alpha = data["panel_opacity"]
        if type(alpha) not in (int, float) or not 0 <= alpha <= 1:
            raise ThemeError("面板不透明度必须在 0～1 之间。")
        data["panel_opacity"] = float(alpha)
        for field, options in {
            "background_mode": ("solid", "gradient_two", "gradient_three"),
            "shadow_strength": ("none", "light", "medium"),
            "text_color_mode": ("auto", "custom"),
        }.items():
            if data[field] not in options:
                raise ThemeError(f"{field} 选项无效。")
        if type(data["animation_enabled"]) is not bool:
            raise ThemeError("动画开关必须是布尔值。")
        return ThemeModel(**data)
