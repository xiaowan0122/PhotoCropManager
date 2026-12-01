"""LibRaw access; rendered RGB coordinates are independent of the sensor mosaic."""

from contextlib import contextmanager
from dataclasses import dataclass, replace
from fractions import Fraction
from math import isfinite
from pathlib import Path
from threading import Lock
from struct import error as StructError

from PIL import Image, TiffImagePlugin

from .color_manager import RAW_SRGB_GAMMA
from .raw_tags import read_tiff_fields

RAW_SUFFIXES = frozenset({".arw", ".dng", ".cr2", ".cr3", ".nef", ".nrw", ".raf",
                          ".raw", ".rw2", ".orf", ".pef", ".srw", ".rwl", ".3fr"})
_MAX_PIXELS = 90_000_000
_RENDER_LOCK = Lock()
_ORIENTATION = (1, 2, 4, 3, 5, 8, 6, 7)
RAW_CONFIG_VERSION = 1
MIN_LIBRAW = (0, 22, 3)


class RawNotSupportedError(NotImplementedError):
    error_code = "unsupported"


class RawDamagedError(ValueError):
    error_code = "damaged"


class RawDecodeError(ValueError):
    error_code = "decode"


@dataclass(frozen=True, slots=True)
class RawSettings:
    white_balance: str = "camera"
    auto_bright: bool = False
    exposure_ev: float = 0.0
    quality: str = "high"
    highlights: str = "clip"
    orientation: str = "camera"
    color: str = "srgb"
    preview: str = "accurate"
    depth: int = 8
    compression: str = "deflate"
    config_version: int = RAW_CONFIG_VERSION

    def __post_init__(self):
        if (self.white_balance not in ("camera", "auto", "daylight")
                or type(self.auto_bright) is not bool
                or type(self.exposure_ev) not in (int, float) or not -2 <= self.exposure_ev <= 3
                or self.quality not in ("high", "standard")
                or self.highlights not in ("clip", "blend")
                or self.orientation != "camera" or self.color != "srgb"
                or self.preview not in ("accurate", "fast")
                or type(self.depth) is not int or self.depth not in (8, 16)
                or self.compression not in ("deflate", "none")
                or type(self.config_version) is not int or self.config_version != RAW_CONFIG_VERSION):
            raise ValueError("RAW 解码配置无效。")


@dataclass(frozen=True, slots=True)
class RawMetadata:
    sensor_size: tuple[int, int]
    active_size: tuple[int, int]
    embedded_size: tuple[int, int] | None = None
    make: str = ""
    model: str = ""
    iso: float | None = None
    shutter: float | None = None
    aperture: float | None = None
    focal_length: float | None = None
    white_balance: tuple[float, ...] = ()
    camera_bits: int | None = None
    encoding: str = ""
    backend: str = ""

    def __post_init__(self):
        for size in (self.sensor_size, self.active_size, self.embedded_size):
            if size is None:
                continue
            if (type(size) is not tuple or len(size) != 2
                    or any(type(n) is not int or not 1 <= n <= 100000 for n in size)
                    or size[0] * size[1] > _MAX_PIXELS):
                raise ValueError("RAW 几何无效。")
        if any(type(s) is not str or len(s) > 256 for s in (self.make, self.model, self.encoding, self.backend)):
            raise ValueError("RAW 文本元数据无效。")
        if any(v is not None and (type(v) not in (float, int) or not isfinite(v) or v <= 0)
               for v in (self.iso, self.shutter, self.aperture, self.focal_length)):
            raise ValueError("RAW 曝光元数据无效。")
        if self.camera_bits is not None and (type(self.camera_bits) is not int or not 1 <= self.camera_bits <= 32):
            raise ValueError("RAW 采样位深无效。")
        if len(self.white_balance) not in (0, 4) or any(type(v) not in (int, float) or not isfinite(v) or v < 0
                                                     for v in self.white_balance):
            raise ValueError("RAW 白平衡元数据无效。")


DEFAULT_RAW = RawSettings()


def is_raw_candidate(path):
    return Path(path).suffix.lower() in RAW_SUFFIXES


def tiff_is_raw(tags):
    return 50706 in tags or tags.get(262) in (32803, 34892)


def backend():
    try:
        import rawpy
    except (ImportError, OSError) as exc:
        error = RawNotSupportedError("RAW 后端不可用（rawpy/LibRaw 未安装或无法加载）。")
        error.error_code = "raw_backend_unavailable"
        raise error from exc
    if rawpy.libraw_version < MIN_LIBRAW:
        error = RawNotSupportedError("已暂停 RAW 读取：LibRaw 缺少安全修复。请按本软件安装说明更新后端。")
        error.error_code = "raw_backend_unsafe"
        raise error
    return rawpy


def backend_version():
    lib = backend()
    return f"rawpy {lib.__version__} / LibRaw {'.'.join(map(str, lib.libraw_version))}"


def can_decode(path):
    """Perform an actual pixel decode; scans use read_metadata instead."""
    try:
        decode_full_resolution(path, depth=8)
        return True
    except (OSError, ValueError, RawNotSupportedError):
        return False


@contextmanager
def _open(path):
    path = Path(path).absolute()
    with path.open("rb") as stream:
        signature = stream.read(16)
        if signature.startswith((b"\xff\xd8", b"\x89PNG\r\n\x1a\n")):
            raise RawNotSupportedError("RAW 扩展名与实际 JPEG/PNG 内容不匹配。")
        lib = backend()
        with lib.RawPy() as raw:
            try:
                # Current rawpy uses LibRaw's wide-path API on Windows.
                raw.open_file(str(path))
            except lib.LibRawFileUnsupportedError as exc:
                raise RawNotSupportedError("LibRaw 无法识别这个 RAW 文件或相机编码。") from exc
            except lib.LibRawNotImplementedError as exc:
                raise RawNotSupportedError("当前 LibRaw 构建不支持该 RAW 编码。") from exc
            except lib.LibRawError as exc:
                known = signature.startswith((b"II", b"MM", b"FUJIFILM", b"FOVb")) or signature[4:8] == b"ftyp"
                if not known and not signature:
                    raise RawDamagedError("RAW 文件为空或不完整。") from exc
                if not known and path.stat().st_size < 32:
                    raise RawNotSupportedError("文件没有可识别的 RAW 数据。") from exc
                raise RawDamagedError(f"RAW 文件头损坏或不完整：{exc}") from exc
            yield lib, raw


def _positive(value):
    return float(value) if value is not None and isfinite(value) and value > 0 else None


def _safe_tags(path):
    try:
        return read_tiff_fields(path)
    except (OSError, ValueError, TypeError, EOFError, StructError):
        return {}


def _describe(path, raw, *, unpacked=False):
    from .photo_model import PhotoInfo
    s = raw.sizes
    if not 0 <= s.flip <= 7 or any(n <= 0 for n in (s.width, s.height, s.iwidth, s.iheight)):
        raise RawNotSupportedError("RAW 方向或渲染尺寸无法可靠判断。")
    full = (s.iwidth, s.iheight)
    tags = _safe_tags(path)
    if tags.get("truncated_payload"):
        raise RawDamagedError("RAW 实际像素数据已截断，不能用于预览或导出。")
    orientation = tags.get(274)
    orientation = orientation if type(orientation) is int and 1 <= orientation <= 8 else _ORIENTATION[s.flip]
    oriented = full[::-1] if orientation >= 5 else full
    other = raw.other if unpacked else None
    capture = other.timestamp if other else None
    captured = capture.strftime("%Y-%m-%d %H:%M:%S") if capture and capture.year > 1970 else ""
    wb = tuple(raw.camera_whitebalance or ()) if unpacked else ()
    if len(wb) != 4 or not all(isfinite(v) and v >= 0 for v in wb) or not all(v > 0 for v in wb[:3]):
        wb = ()
    # For TIFF-based RAW, only use depth/compression on the actual CFA IFD.
    meta = RawMetadata((s.raw_width, s.raw_height), (s.width, s.height),
                       make=str(tags.get(271, "")), model=str(tags.get(272, "")),
                       iso=_positive(other.iso_speed) if other else None, shutter=_positive(other.shutter_speed) if other else None,
                       aperture=_positive(other.aperture) if other else None, focal_length=_positive(other.focal_length) if other else None,
                       white_balance=wb, camera_bits=tags.get(258) if 1 <= tags.get(258, 0) <= 32 else None,
                       encoding=f"TIFF Compression {tags[259]}" if 259 in tags else "",
                       backend=backend_version())
    return PhotoInfo(path, path.name, "RAW", path.stat().st_size, *full, orientation, False, "RAW",
                     (meta.camera_bits,) if meta.camera_bits else (), *oriented, 1, captured, meta)


def read_metadata(path):
    path = Path(path).absolute()
    with _open(path) as (_, raw):
        return _describe(path, raw)


def orient_rgb(rgb, orientation):
    if orientation >= 5:
        rgb = rgb.swapaxes(0, 1)
    if orientation in (3, 4, 7, 8):
        rgb = rgb[::-1]
    if orientation in (2, 3, 6, 7):
        rgb = rgb[:, ::-1]
    return rgb


def source_exif(info):
    meta = info.raw
    exif = Image.Exif()
    tags = _safe_tags(info.path)
    for tag in (271, 272, 306, 315, 33432):
        if tags.get(tag):
            exif[tag] = tags[tag]
    nested = {}
    if info.captured_at:
        nested[36867] = info.captured_at[:10].replace("-", ":") + info.captured_at[10:]
    if meta.iso and meta.iso < 65536:
        nested[34855] = int(meta.iso)
    for tag, value in ((33434, meta.shutter), (33437, meta.aperture), (37386, meta.focal_length)):
        if value and value < 2**20:
            nested[tag] = TiffImagePlugin.IFDRational(Fraction(value).limit_denominator(1_000_000))
    if nested:
        exif[34665] = nested
    # Reload the generated bytes so Pillow can read the synthesized nested IFD.
    safe = Image.Exif()
    safe.load(exif.tobytes())
    return safe


def decode_full_resolution(path, settings=DEFAULT_RAW, *, depth=None, check=None, describe_thumbnail=False):
    import numpy as np

    path = Path(path).absolute()
    depth = settings.depth if depth is None else depth
    if depth not in (8, 16):
        raise ValueError("RAW RGB 输出只支持 8 或 16 位。")
    notes = []
    with _RENDER_LOCK:
        if check:
            check()
        with _open(path) as (lib, raw):
            header = _describe(path, raw)
            try:
                raw.unpack()
            except lib.LibRawError as exc:
                raise RawDecodeError(f"RAW 像素解包失败：{exc}") from exc
            info = _describe(path, raw, unpacked=True)
            if info.oriented_size != header.oriented_size:
                raise RawDecodeError("RAW 解包后尺寸变化，已停止以保护裁剪坐标。")
            wb = settings.white_balance
            if wb == "camera" and not info.raw.white_balance:
                wb = "daylight"
                notes.append("未找到可用的相机白平衡；已使用日光白平衡。")
            try:
                rgb = raw.postprocess(
                    output_bps=depth, half_size=False, user_flip=0, use_camera_wb=wb == "camera",
                    use_auto_wb=wb == "auto", no_auto_bright=not settings.auto_bright,
                    exp_shift=2.0**settings.exposure_ev, output_color=lib.ColorSpace.sRGB,
                    gamma=RAW_SRGB_GAMMA, demosaic_algorithm=(lib.DemosaicAlgorithm.AHD if settings.quality == "high"
                                                             else lib.DemosaicAlgorithm.LINEAR),
                    highlight_mode=lib.HighlightMode.Clip if settings.highlights == "clip" else lib.HighlightMode.Blend)
            except (lib.LibRawNotImplementedError, lib.LibRawFileUnsupportedError) as exc:
                raise RawNotSupportedError(f"当前 LibRaw 无法渲染该 RAW 编码：{exc}") from exc
            except lib.LibRawError as exc:
                raise RawDecodeError(f"RAW 像素解码失败：{exc}") from exc
        if check:
            check()
    if describe_thumbnail:
        embedded = _jpeg_thumbnail(path)
        if embedded is not None:
            with embedded:
                info = replace(info, raw=replace(info.raw, embedded_size=embedded.size))
    if rgb.dtype != (np.uint16 if depth == 16 else np.uint8) or rgb.shape != (*info.original_size[::-1], 3):
        raise RawDecodeError("RAW 渲染几何或位深与头部信息不一致，已停止以保护裁剪坐标。")
    return info, orient_rgb(rgb, info.exif_orientation), tuple(notes)


def rgb8_image(rgb):
    """Copy a strided RGB view in strips instead of materializing the entire view."""
    if rgb.flags.c_contiguous:
        return Image.fromarray(rgb)
    height, width = rgb.shape[:2]
    image = Image.new("RGB", (width, height))
    try:
        for row in range(0, height, 128):
            with Image.fromarray(rgb[row:row + 128]) as strip:
                image.paste(strip, (0, row))
    except BaseException:
        image.close()
        raise
    return image


def decode_preview(path, max_edge=2048, settings=DEFAULT_RAW):
    from .crop_model import round_pixel
    from .photo_model import PhotoPreview, PreviewMap

    info, rgb, notes = decode_full_resolution(path, settings, depth=8, describe_thumbnail=True)
    if settings.preview == "fast":
        notes += ("此相机没有通过快速预览的几何校验；已使用精确预览。",)
    width, height = info.oriented_size
    scale = min(1, max_edge / max(info.oriented_size))
    size = max(1, round_pixel(width * scale)), max(1, round_pixel(height * scale))
    source = rgb8_image(rgb)
    del rgb
    if source.size == size:
        image = source
    else:
        with source:
            image = source.resize(size, Image.Resampling.LANCZOS, reducing_gap=3)
    return PhotoPreview(info, image, PreviewMap(info.oriented_size, size), notes)




def _jpeg_thumbnail(path):
    from io import BytesIO

    path = Path(path)
    pair = _safe_tags(path).get("jpeg")
    if pair is None:
        return None
    try:
        with path.open("rb") as stream:
            stream.seek(pair[0])
            payload = stream.read(pair[1])
        if len(payload) != pair[1]:
            return None
        image = Image.open(BytesIO(payload))
        if image.format != "JPEG" or image.width * image.height > 24_000_000:
            image.close()
            return None
        return image
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def embedded_thumbnail(path, edge):
    """An embedded JPEG is used only as a thumbnail, never as a crop reference."""
    from PIL import ImageOps
    from .color_manager import ColorPolicy, render_color

    try:
        if read_metadata(path).exif_orientation != 1:
            # Some cameras bake transforms into embedded JPEGs. Avoid guessing.
            return None
        image = _jpeg_thumbnail(path)
        if image is not None:
            with image, ImageOps.exif_transpose(image) as upright:
                exif = image.getexif()
                color_space = exif.get_ifd(34665).get(40961) if 34665 in exif else None
                icc = image.info.get("icc_profile")
                if not icc and color_space not in (None, 1):
                    return None
                upright.thumbnail((edge, edge), Image.Resampling.LANCZOS)
                colored = render_color(upright, icc, ColorPolicy.SRGB,
                                       profile_present="icc_profile" in image.info)
                return colored.image.copy() if colored.image is upright else colored.image
    except (ValueError, OSError, RuntimeError, RawNotSupportedError, Image.DecompressionBombError):
        return None
