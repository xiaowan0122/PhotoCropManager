"""Source metadata and a preview-to-source geometry contract."""

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from PIL import Image

from .raw_decoder import RawMetadata
from .crop_model import finite_coordinate, validate_size


@dataclass(frozen=True, slots=True)
class PhotoInfo:
    path: Path
    name: str
    format: str
    file_size: int
    original_width: int
    original_height: int
    exif_orientation: int
    has_icc: bool
    mode: str
    bits_per_sample: tuple[int, ...]
    width: int
    height: int
    frame_count: int
    captured_at: str = ""
    raw: RawMetadata | None = None

    @property
    def original_ratio(self):
        return Fraction(self.original_width, self.original_height)

    @property
    def original_size(self):
        return self.original_width, self.original_height

    @property
    def oriented_size(self):
        return self.width, self.height

    @property
    def bit_depth(self):
        return self.bits_per_sample[0] if len(set(self.bits_per_sample)) == 1 else None


@dataclass(frozen=True, slots=True)
class PreviewMap:
    source_size: tuple[int, int]
    preview_size: tuple[int, int]

    def __post_init__(self):
        validate_size(*self.source_size)
        validate_size(*self.preview_size)

    def preview_to_source(self, x, y):
        return tuple(finite_coordinate(n) * source / preview for n, source, preview
                     in zip((x, y), self.source_size, self.preview_size, strict=True))

    def source_to_preview(self, x, y):
        return tuple(finite_coordinate(n) * preview / source for n, source, preview
                     in zip((x, y), self.source_size, self.preview_size, strict=True))

    def scene_to_source(self, x, y, *, origin=(0, 0)):
        """Scene units are preview pixels; the GUI owns the view-to-scene transform."""
        return self.preview_to_source(x - origin[0], y - origin[1])


@dataclass(slots=True)
class PhotoPreview:
    info: PhotoInfo
    image: Image.Image
    mapping: PreviewMap
    warnings: tuple[str, ...] = ()
