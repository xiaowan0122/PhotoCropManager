"""Full-resolution photo export with lossless options and checked publication."""

from dataclasses import asdict, dataclass
from enum import StrEnum
import errno
from fractions import Fraction
import os
from pathlib import Path
from time import perf_counter

from PIL import Image

from .color_manager import ColorPolicy, MetadataPolicy, export_exif, normalize_mode, render_color
from .crop_engine import Orientation, oriented_ratio, plan_center_crop, validate_crop
from .crop_model import CropError, NormalizedCrop, PixelCrop, validate_size
from .image_loader import ImageReadError, UnsupportedImageError, open_oriented
from . import raw_decoder
from .raw_decoder import RawNotSupportedError
from .safety_manager import SafetyError, SafetyManager
from .size_presets import Unit, validate_dpi


class ExportFormat(StrEnum):
    JPEG = "JPEG"
    PNG = "PNG"
    TIFF = "TIFF"


class ExportMode(StrEnum):
    ORIGINAL = "original"
    PRINT = "print"
    CUSTOM = "custom"


EXTENSIONS = {ExportFormat.JPEG: ".jpg", ExportFormat.PNG: ".png", ExportFormat.TIFF: ".tiff"}


@dataclass(frozen=True, slots=True)
class ExportOptions:
    format: ExportFormat = ExportFormat.JPEG
    mode: ExportMode = ExportMode.ORIGINAL
    width: int | None = None
    height: int | None = None
    dpi: int | None = None  # preset default, or 300 when no preset is supplied
    jpeg_quality: int = 100
    jpeg_background: tuple[int, int, int] = (255, 255, 255)
    color: ColorPolicy = ColorPolicy.PRESERVE
    metadata: MetadataPolicy = MetadataPolicy.REMOVE_PRIVATE
    allow_upscale: bool = False
    approximate_ratio: bool = False


@dataclass(slots=True)
class ExportResult:
    success: bool = False
    source_path: Path | None = None
    output_path: Path | None = None
    original_width: int | None = None
    original_height: int | None = None
    oriented_width: int | None = None
    oriented_height: int | None = None
    cropped_width: int | None = None
    cropped_height: int | None = None
    output_width: int | None = None
    output_height: int | None = None
    output_format: str | None = None
    crop_coordinates: PixelCrop | None = None
    retained_pixel_ratio: float | None = None
    requested_ratio: str | None = None
    effective_ratio: str | None = None
    duration_ms: float = 0.0
    warnings: tuple[str, ...] = ()
    error_message: str | None = None
    error_code: str | None = None
    bit_depth: int | None = None
    color_space: str | None = None
    raw_backend: str | None = None

    def to_dict(self):
        data = asdict(self)
        for key in ("source_path", "output_path"):
            data[key] = str(data[key]) if data[key] is not None else None
        return data


def _options(options, preset):
    fmt, mode = ExportFormat(options.format), ExportMode(options.mode)
    dpi = options.dpi if options.dpi is not None else (preset.default_dpi if preset else 300)
    validate_dpi(dpi)
    ColorPolicy(options.color)
    MetadataPolicy(options.metadata)
    if type(options.jpeg_quality) is not int or not 1 <= options.jpeg_quality <= 100:
        raise CropError("JPEG 质量必须是 1～100 的整数。")
    if (type(options.jpeg_background) is not tuple or len(options.jpeg_background) != 3
            or any(type(n) is not int or not 0 <= n <= 255 for n in options.jpeg_background)):
        raise CropError("JPEG 背景要求三个 0～255 的 RGB 整数。")
    if type(options.allow_upscale) is not bool or type(options.approximate_ratio) is not bool:
        raise CropError("放大和近似比例开关必须为布尔值。")
    if mode is ExportMode.CUSTOM:
        validate_size(options.width, options.height)
    elif options.width is not None or options.height is not None:
        raise CropError("输出宽高只适用于自定义像素模式。")
    if mode is ExportMode.PRINT and (preset is None or preset.unit in (Unit.PIXEL, Unit.RATIO)):
        raise CropError("标准冲印模式需要毫米、厘米或英寸预设。")
    return fmt, mode, dpi


def _geometry(size, crop, target_ratio, preset, orientation, options, mode, dpi, notes):
    width, height = size
    orientation = Orientation(orientation)
    if target_ratio is not None and preset and (
            oriented_ratio(preset.ratio, *size, orientation) != oriented_ratio(target_ratio, *size, orientation)):
        raise CropError("显式目标比例与尺寸预设不一致。")
    target = target_ratio if target_ratio is not None else (preset.ratio if preset else None)
    plan = None
    if target is not None:
        plan = plan_center_crop(width, height, target, orientation, approximate=options.approximate_ratio)
        if plan.approximated:
            notes.append(f"复杂比例 {plan.requested_ratio} 已近似为 {plan.effective_ratio}。")
    elif orientation is not Orientation.AUTO:
        raise CropError("强制方向时须指定目标比例或尺寸预设。")
    if crop is None:
        crop = plan.crop if plan else PixelCrop(0, 0, width, height)
    if isinstance(crop, NormalizedCrop):
        crop = crop.pixels(width, height)
    validate_crop(crop, width, height, plan.effective_ratio if plan else None)
    ratio = Fraction(crop.crop_width, crop.crop_height)
    requested = plan.requested_ratio if plan else ratio
    if mode is ExportMode.PRINT:
        output = preset.pixels(size, orientation, dpi=dpi, ratio=ratio)
        desired = preset.desired_pixels(size, orientation, dpi=dpi)
        if output != desired:
            notes.append(f"物理尺寸换算对齐到等比例整数像素：{output[0]} × {output[1]}。")
    elif mode is ExportMode.CUSTOM:
        output = options.width, options.height
        if Fraction(*output) != ratio:
            raise CropError(f"自定义输出像素与裁剪比例 {ratio} 冲突；不会拉伸。")
    else:
        output = crop.crop_width, crop.crop_height
    return crop, requested, ratio, output


def expected_output_size(size, crop, preset, orientation, options):
    """Resolve the UI's output dimensions with the same rules as publication."""
    _, mode, dpi = _options(options, preset)
    _, _, _, output = _geometry(size, crop, None, preset, orientation, options, mode, dpi, [])
    if output[0] * output[1] > (Image.MAX_IMAGE_PIXELS or 89_478_485):
        raise CropError("输出像素数超出安全限制。")
    return output


def _verify_output(temp, fmt, size):
    temp.validate_identity()
    if fmt is ExportFormat.PNG:
        with Image.open(temp.path) as png:
            png.verify()
    with Image.open(temp.path) as image:
        if image.format != fmt.value or image.size != size:
            raise SafetyError("临时输出的格式或尺寸验证未通过。")
        if image.getexif().get(274, 1) != 1:
            raise SafetyError("临时输出方向未规范化。")
        image.load()  # Detect actual decoder errors, not just a matching header.


def _write(guard, filename, image, fmt, dpi, exif, icc, quality, notes, control=None):
    params = {"dpi": (dpi, dpi)}
    if exif:
        params["exif"] = exif
    if icc:
        params["icc_profile"] = icc
    if fmt is ExportFormat.JPEG:
        params.update(quality=quality, subsampling=0)
    if fmt is ExportFormat.TIFF:
        tags = Image.Exif()
        if exif:
            tags.load(exif)
        nested = 34665 in tags or 34853 in tags
        params["compression"] = "raw" if nested else "tiff_adobe_deflate"
        if nested:
            notes.append("此 TIFF 以无损未压缩方式保留嵌套 EXIF/GPS。")
    image.info.clear()  # Encoder fallbacks must not re-inject source EXIF/ICC/PNG text.
    if control:
        control.check()
    with guard.temporary_file(control.prefix if control else ".photocrop-") as (stream, temp):
        if control:
            control.allocated(temp)
        image.save(stream, format=fmt.value, **params)
        stream.flush()
        os.fsync(stream.fileno())
        stream.close()  # Windows publication requires releasing the encoder handle first.
        if control:
            control.check()
        try:
            _verify_output(temp, fmt, image.size)
        except (ValueError, OSError) as exc:
            if isinstance(exc, PermissionError):
                raise
            raise OutputVerificationError(str(exc)) from exc
        return temp.publish(filename, control.before_publish) if control else temp.publish(filename)


class OutputVerificationError(ValueError):
    pass


def _error_code(exc):
    explicit = getattr(exc, "error_code", None)
    if explicit:
        return explicit
    if getattr(exc, "winerror", None) in (32, 33) or getattr(exc, "errno", None) == errno.EBUSY:
        return "file_busy"
    if getattr(exc, "errno", None) in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)) or getattr(exc, "winerror", None) in (39, 112):
        return "disk_full"
    if isinstance(exc, PermissionError):
        return "permission"
    if isinstance(exc, FileNotFoundError):
        return "path_missing"
    if isinstance(exc, (UnsupportedImageError, RawNotSupportedError)):
        return "unsupported"
    if isinstance(exc, ImageReadError):
        return "decode" if str(exc).startswith("解码") else "damaged"
    if isinstance(exc, OutputVerificationError):
        return "verification"
    if isinstance(exc, (SafetyError, FileExistsError)):
        return "path_conflict"
    return "invalid"


def _error_text(exc):
    if isinstance(exc, PermissionError):
        return f"无法访问所选路径或输出目录不可写：{exc}"
    if isinstance(exc, FileNotFoundError):
        return f"源图片或输出目录不存在：{exc.filename or exc}"
    if isinstance(exc, OSError) and (exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1))
                                    or getattr(exc, "winerror", None) in (39, 112)):
        return "输出磁盘空间不足，未发布照片。"
    return str(exc) or type(exc).__name__


def _export_geometry(result, info, crop, target_ratio, preset, orientation, options, mode, dpi, notes):
    result.original_width, result.original_height = info.original_size
    result.oriented_width, result.oriented_height = info.oriented_size
    crop, requested, ratio, output = _geometry(
        info.oriented_size, crop, target_ratio, preset, orientation, options, mode, dpi, notes)
    result.crop_coordinates = crop
    result.requested_ratio, result.effective_ratio = str(requested), str(ratio)
    result.cropped_width, result.cropped_height = crop.crop_width, crop.crop_height
    result.retained_pixel_ratio = crop.retained_ratio(*info.oriented_size)
    if output[0] > crop.crop_width or output[1] > crop.crop_height:
        notes.append(f"裁剪区域只有 {crop.crop_width} × {crop.crop_height}，"
                     f"目标为 {output[0]} × {output[1]}，需要放大。")
        if not options.allow_upscale:
            raise CropError("分辨率不足，未获授权放大。")
    pixel_limit = Image.MAX_IMAGE_PIXELS or 89_478_485
    if output[0] * output[1] > pixel_limit:
        raise CropError("输出像素数超出安全限制。")
    return crop, output


def export_photo(source, output_dir, *, preset=None, target_ratio=None, orientation=Orientation.AUTO,
                 crop=None, options=ExportOptions(), source_dir=None, filename=None, control=None, raw_settings=None):
    """Never accepts preview pixels. Returns an ExportResult even for input or I/O failures."""
    started = perf_counter()
    notes = []
    result = ExportResult()
    try:
        if control:
            control.check()
        result.source_path = Path(source).absolute()
        fmt, mode, dpi = _options(options, preset)
        result.output_format = fmt.value
        guard = SafetyManager.prepare(source, output_dir, source_dir=source_dir)
        result.source_path = guard.source
        name = SafetyManager.filename(guard.source, EXTENSIONS[fmt], label=preset.id if preset else "crop",
                                      filename=filename)
        check = control.check if control else None
        if raw_settings is None and raw_decoder.is_raw_candidate(guard.source):
            raw_settings = raw_decoder.DEFAULT_RAW
        high = raw_settings is not None and raw_settings.depth == 16 and fmt is ExportFormat.TIFF
        if high:
            from .high_depth import resize_rgb16, write_rgb16

            info, rgb, warnings = raw_decoder.decode_full_resolution(guard.source, raw_settings, depth=16, check=check)
            notes.extend(warnings)
            crop, output = _export_geometry(result, info, crop, target_ratio, preset, orientation, options, mode, dpi, notes)
            left, top, right, bottom = crop.box
            pixels = resize_rgb16(rgb[top:bottom, left:right], output)
            if pixels.nbytes < rgb.nbytes // 2 and pixels.base is not None:
                pixels = pixels.copy()  # Release a large sensor buffer before encoding a small crop.
            del rgb
            result.output_path = write_rgb16(guard, name, pixels, dpi, raw_decoder.source_exif(info), options.metadata,
                                             raw_settings.compression, notes, control)
            result.bit_depth, result.color_space, result.raw_backend = 16, "sRGB", info.raw.backend
        else:
            if raw_settings is not None:
                from .color_manager import srgb_profile

                info, rgb, warnings = raw_decoder.decode_full_resolution(
                    guard.source, raw_settings, depth=8, check=check)
                notes.extend(warnings)
                crop, output = _export_geometry(result, info, crop, target_ratio, preset, orientation, options, mode, dpi, notes)
                left, top, right, bottom = crop.box
                pixels = raw_decoder.rgb8_image(rgb[top:bottom, left:right])
                del rgb
                profile = srgb_profile()
                exif, metadata_notes = export_exif(raw_decoder.source_exif(info), options.metadata, output,
                                                    tiff=fmt is ExportFormat.TIFF, normalized_orientation=True)
                notes.extend(metadata_notes)
                if raw_settings.depth == 16:
                    notes.append("JPEG 和 PNG 按 8 位输出；16 位设置仅用于 TIFF。")
            else:
                with open_oriented(guard.source) as photo:
                    info = photo.info
                    notes.extend(photo.warnings)
                    crop, output = _export_geometry(result, info, crop, target_ratio, preset, orientation, options, mode, dpi, notes)
                    profile = photo.image.info.get("icc_profile")
                    exif, metadata_notes = export_exif(photo.image.getexif(), options.metadata, output,
                                                        tiff=fmt is ExportFormat.TIFF, normalized_orientation=bool(info.raw))
                    notes.extend(metadata_notes)
                    pixels = photo.image.crop(crop.box)
            pixels = normalize_mode(pixels)
            if pixels.size != output:
                pixels = pixels.resize(output, Image.Resampling.LANCZOS, reducing_gap=3.0)
            if info.raw:
                # The decoder already made these pixels in the embedded sRGB space.
                result.color_space, result.raw_backend = "sRGB", info.raw.backend
                color_policy = ColorPolicy.PRESERVE
            else:
                color_policy = options.color
            colors = render_color(pixels, profile, color_policy, profile_present=info.has_icc,
                                  jpeg_background=options.jpeg_background if fmt is ExportFormat.JPEG else None)
            notes.extend(colors.warnings)
            result.output_path = _write(guard, name, colors.image, fmt, dpi, exif, colors.icc, options.jpeg_quality, notes, control)
            result.bit_depth = 8
        result.output_width, result.output_height = output
        result.success = True
    except (ValueError, OSError, RawNotSupportedError, TypeError, AttributeError,
            Image.DecompressionBombError, RuntimeError, MemoryError) as exc:
        result.error_message = _error_text(exc)
        result.error_code = _error_code(exc)
    finally:
        result.warnings = tuple(notes)
        result.duration_ms = round((perf_counter() - started) * 1000, 3)
    return result
