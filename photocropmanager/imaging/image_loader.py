"""Read-only raster inspection and orientation-corrected image access."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
from threading import Lock
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

from .crop_model import round_pixel
from .photo_model import PhotoInfo, PhotoPreview, PreviewMap
from . import raw_decoder

RASTER_FORMATS = frozenset({"JPEG", "MPO", "PNG", "TIFF"})
SUPPORTED_MODES = frozenset({"1", "L", "LA", "P", "RGB", "RGBA"})
_OPEN_LOCK = Lock()


class ImageReadError(ValueError):
    pass


class UnsupportedImageError(ImageReadError):
    pass


@dataclass(slots=True)
class DecodedPhoto:
    info: PhotoInfo
    image: Image.Image
    warnings: tuple[str, ...] = ()


def _inspect(path, stream, image, header):
    fmt = image.format
    if fmt not in RASTER_FORMATS:
        if raw_decoder.is_raw_candidate(path):
            raw_decoder.read_metadata(path)
        raise UnsupportedImageError(f"实际图片格式 {fmt} 不受支持。")
    size = image.size
    if fmt == "TIFF":
        tags = image.tag_v2
        if raw_decoder.is_raw_candidate(path) or 50706 in tags or tags.get(262) in (32803, 34892):
            return raw_decoder.read_metadata(path)
        size = int(tags[256]), int(tags[257])  # Pillow may already swap the exposed size.
        depth = tags.get(258, (1,))
        bits = depth if isinstance(depth, tuple) else (depth,)
    elif fmt == "PNG":
        if header[12:16] != b"IHDR" or len(header) < 29:
            raise ImageReadError("PNG 缺少有效 IHDR。")
        try:
            bands = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[header[25]]
        except KeyError as exc:
            raise ImageReadError("PNG 颜色类型无效。") from exc
        bits = (header[24],) * bands
    else:
        bits = (image.bits,) * len(image.getbands())
    if any(type(n) is not int or n <= 0 for n in bits):
        raise UnsupportedImageError("无法可靠识别图片位深。")
    exif = image.getexif()
    orientation = exif.get(274, 1)
    # Some JPEG cameras and editors write 0 without an orientation transform.
    if fmt in ("JPEG", "MPO") and type(orientation) is int and orientation == 0:
        orientation = 1
    captured = ""
    try:
        raw_time = exif.get(36867) or (exif.get_ifd(34665).get(36867) if 34665 in exif else None)
        if isinstance(raw_time, str):
            captured = datetime.strptime(raw_time, "%Y:%m:%d %H:%M:%S").strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OSError, TypeError, KeyError, OverflowError, IndexError):
        pass
    if type(orientation) is not int or not 1 <= orientation <= 8:
        raise ImageReadError("EXIF Orientation 无效。")
    width, height = size[::-1] if orientation >= 5 else size
    return PhotoInfo(path, path.name, fmt, os.fstat(stream.fileno()).st_size,
                     *size, orientation, "icc_profile" in image.info, image.mode, bits,
                     width, height, getattr(image, "n_frames", 1), captured)


@contextmanager
def _open_raster(path):
    path = Path(path).absolute()
    if not path.is_file():
        raise ImageReadError("源图片不存在或不是普通文件。")
    with ExitStack() as stack:
        try:
            stream = stack.enter_context(path.open("rb"))
            header = stream.read(29)
            stream.seek(0)
            # Keep Pillow's limits; treat its decompression warning as a read error.
            with _OPEN_LOCK, warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                image = Image.open(stream)
            stack.enter_context(image)
            info = _inspect(path, stream, image, header)
        except UnidentifiedImageError as exc:
            if raw_decoder.is_raw_candidate(path):
                raw_decoder.read_metadata(path)
            raise ImageReadError("无法识别图片，文件可能损坏。") from exc
        except (Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
            raise ImageReadError("图片像素数超出安全解码限制。") from exc
        except ImageReadError:
            raise
        except (OSError, ValueError, SyntaxError, OverflowError, IndexError, TypeError, KeyError) as exc:
            raise ImageReadError(f"读取图片失败：{exc}") from exc
        yield info, image


def _load_checked(image, *, transpose=False):
    try:
        if transpose:
            ImageOps.exif_transpose(image, in_place=True)
        else:
            image.load()
    except (OSError, ValueError, SyntaxError, OverflowError, IndexError, TypeError, KeyError) as exc:
        raise ImageReadError(f"解码像素失败：{exc}") from exc


def read_metadata(path, *, validate_pixels=False):
    """Read metadata; optionally verify that the whole pixel payload decodes."""
    if raw_decoder.is_raw_candidate(path):
        if validate_pixels:
            return raw_decoder.decode_full_resolution(path, depth=8)[0]
        return raw_decoder.read_metadata(path)
    with _open_raster(path) as (info, image):
        if info.raw and validate_pixels:
            return raw_decoder.decode_full_resolution(path, depth=8)[0]
        if validate_pixels:
            _load_checked(image)
        return info


@contextmanager
def open_oriented(path, raw_settings=None, *, check=None):
    """Yield full-resolution, EXIF-oriented pixels; owned by the context."""
    if raw_settings is not None or raw_decoder.is_raw_candidate(path):
        from .color_manager import srgb_profile

        info, rgb, notes = raw_decoder.decode_full_resolution(path, raw_settings or raw_decoder.DEFAULT_RAW,
                                                               depth=8, check=check)
        with raw_decoder.rgb8_image(rgb) as image:
            del rgb
            image.info["icc_profile"] = srgb_profile()
            source = raw_decoder.source_exif(info)
            image.info["exif"] = source.tobytes()
            yield DecodedPhoto(info, image, notes)
        return
    with _open_raster(path) as (info, image):
        if info.raw:
            with open_oriented(path, raw_decoder.DEFAULT_RAW, check=check) as decoded:
                yield decoded
            return
        if info.frame_count != 1 and info.format != "MPO":
            raise UnsupportedImageError("阶段 2 暂不处理多页 TIFF 或动图。")
        if max(info.bits_per_sample) > 8 or info.mode not in SUPPORTED_MODES:
            raise UnsupportedImageError(f"阶段 2 不可靠处理 {info.mode} / {info.bits_per_sample} 位图片；未降低位深。")
        # Pillow's TIFF plugin already normalizes all eight directions.
        _load_checked(image, transpose=info.format != "TIFF")
        if image.size != info.oriented_size:
            raise ImageReadError("方向修正后的像素尺寸与源信息不一致。")
        try:
            notes = []
            if info.format == "MPO":
                notes.append("MPO 照片仅预览和导出第一张主图。")
            if info.format in ("JPEG", "MPO") and image.getexif().get(274) == 0:
                notes.append("EXIF 方向为 0，按原像素方向显示。")
            yield DecodedPhoto(info, image, tuple(notes))
        finally:
            image.close()  # Release the raster before an export encodes and verifies its output.


def generate_preview(path, max_edge=2048, raw_settings=None):
    """Create an independent display raster and map preview pixels to source pixels."""
    from .color_manager import ColorPolicy, normalize_mode, render_color

    if type(max_edge) is not int or not 1 <= max_edge <= 16384:
        raise ImageReadError("预览最长边必须是 1～16384 的整数。")
    if raw_settings is not None or raw_decoder.is_raw_candidate(path):
        return raw_decoder.decode_preview(path, max_edge, raw_settings or raw_decoder.DEFAULT_RAW)
    with open_oriented(path) as photo:
        width, height = photo.info.oriented_size
        longest = max(width, height)
        size = ((width, height) if longest <= max_edge else
                (max(1, round_pixel(width * max_edge / longest)),
                 max(1, round_pixel(height * max_edge / longest))))
        # Use full pixels for decode only; do not expose the source image to callers.
        # Expand palettes and transparency before filtering so alpha edges resample correctly.
        working = normalize_mode(photo.image)
        preview = (working.copy() if size == working.size else
                   working.resize(size, Image.Resampling.LANCZOS, reducing_gap=3.0))
        colored = render_color(preview, photo.image.info.get("icc_profile"), ColorPolicy.SRGB,
                               profile_present=photo.info.has_icc)
        colored.image.info.clear()
        return PhotoPreview(photo.info, colored.image, PreviewMap((width, height), size), photo.warnings + colored.warnings)
