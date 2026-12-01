"""Typed preferences stored with the existing workspace settings."""
from pathlib import Path

from .imaging.color_manager import ColorPolicy, MetadataPolicy
from .imaging.crop_engine import Orientation
from .imaging.export_engine import ExportFormat, ExportMode, ExportOptions
from .imaging.raw_decoder import DEFAULT_RAW, RawSettings

DEFAULTS = dict(mode="simple", next_photo=True, auto_export=False, autosave=True, confirm_close=True,
                output_dir="", preset="3inch", orientation="auto", opacity=65, grid=True, edge=2048, zoom=0,
                format="JPEG", quality=100, dpi=0, resolution="original", width=1800, height=1200,
                color="preserve", metadata="remove_private", concurrency=2, thumbnail_workers=2,
                preview_mib=192, disk_mib=1024, animations=True, font_points=0, raw={})
RANGES = dict(opacity=(0, 90), quality=(1, 100), dpi=(0, 9600), width=(1, 100000), height=(1, 100000),
              concurrency=(1, 4), thumbnail_workers=(1, 2), preview_mib=(32, 224), disk_mib=(0, 4096),
              font_points=(0, 18))
CHOICES = dict(mode=("simple", "professional"), orientation=tuple(x.value for x in Orientation),
               edge=(2048, 3072, 4096), zoom=(0, 100),
               format=tuple(x.value for x in ExportFormat), resolution=tuple(x.value for x in ExportMode),
               color=tuple(x.value for x in ColorPolicy), metadata=tuple(x.value for x in MetadataPolicy))


def raw_defaults(values):
    try:
        return RawSettings(**values) if type(values) is dict else DEFAULT_RAW
    except (ValueError, TypeError):
        return DEFAULT_RAW


def preference_values(settings):
    values = dict(DEFAULTS)
    for key, fallback in DEFAULTS.items():
        value = settings.get(key, fallback)
        if type(value) is not type(fallback):
            continue
        if key in RANGES and not RANGES[key][0] <= value <= RANGES[key][1]:
            continue
        if key in CHOICES and value not in CHOICES[key]:
            continue
        if isinstance(value, str) and (len(value) > 2048 or "\x00" in value):
            continue
        values[key] = value
    return values


def destination(values):
    folder = Path(values["output_dir"])
    return folder if values["output_dir"] and folder.is_absolute() else None


def default_options(values):
    mode = ExportMode(values["resolution"])
    return ExportOptions(ExportFormat(values["format"]), mode, *((
        values["width"], values["height"]) if mode is ExportMode.CUSTOM else (None, None)),
        dpi=values["dpi"] or None, jpeg_quality=values["quality"], color=ColorPolicy(values["color"]),
        metadata=MetadataPolicy(values["metadata"]))

