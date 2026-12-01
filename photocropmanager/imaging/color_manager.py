"""Basic color conversion and explicit EXIF privacy policies."""

from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from io import BytesIO
from struct import error as StructError

from PIL import Image, ImageCms


# LibRaw takes the inverse power and the linear toe slope in this parameter pair.
RAW_SRGB_GAMMA = (2.4, 12.92)


class ColorError(ValueError):
    pass


class ColorPolicy(StrEnum):
    PRESERVE = "preserve"
    SRGB = "srgb"


class MetadataPolicy(StrEnum):
    PRESERVE = "preserve"
    REMOVE_PRIVATE = "remove_private"
    STRIP = "strip"


@dataclass(slots=True)
class ColorResult:
    image: Image.Image
    icc: bytes | None
    warnings: tuple[str, ...]


@lru_cache(maxsize=1)
def srgb_profile():
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def normalize_mode(image):
    if image.mode == "P":
        return image.convert("RGBA" if image.has_transparency_data else "RGB")
    if image.mode in ("1", "L", "RGB") and image.has_transparency_data:
        rgba = image.convert("RGBA")
        if image.mode != "RGB":
            return Image.merge("LA", (image.convert("L"), rgba.getchannel("A")))
        return rgba
    if image.mode == "1":
        return image.convert("L")
    if image.mode not in ("L", "LA", "RGB", "RGBA"):
        raise ColorError(f"当前不支持 {image.mode} 颜色模式。")
    return image


def render_color(image, profile, policy, *, jpeg_background=None, profile_present=False):
    """Transform the color channels, preserving alpha independently when present."""
    image = normalize_mode(image)
    policy = ColorPolicy(policy)
    result = image
    notes = []
    grayscale = image.mode in ("L", "LA")
    alpha = image.getchannel("A") if "A" in image.getbands() else None
    flatten = jpeg_background is not None and alpha is not None
    convert = policy is ColorPolicy.SRGB or (flatten and grayscale)
    icc = profile
    if profile is not None or profile_present:
        if not isinstance(profile, bytes) or not 0 < len(profile) <= 4 * 1024 * 1024:
            raise ColorError("ICC 配置无效或过大，无法可靠处理。")
        try:
            source = ImageCms.getOpenProfile(BytesIO(profile))
            if source.profile.xcolor_space.strip() != ("GRAY" if grayscale else "RGB"):
                raise ColorError("ICC 颜色空间与像素模式不匹配。")
            if convert:
                pixels = image.getchannel("L") if image.mode == "LA" else image
                if image.mode == "RGBA":
                    pixels = image.convert("RGB")
                result = ImageCms.profileToProfile(pixels, source, BytesIO(srgb_profile()), outputMode="RGB")
                icc = srgb_profile()
                if alpha is not None:
                    result.putalpha(alpha)
                if flatten and grayscale and policy is ColorPolicy.PRESERVE:
                    notes.append("透明灰度图合成 JPEG 背景前已转换为 sRGB。")
        except (OSError, ValueError, ImageCms.PyCMSError) as exc:
            if isinstance(exc, ColorError):
                raise
            raise ColorError(f"无法可靠转换或识别 ICC 配置：{exc}") from exc
    elif not grayscale:
        icc = srgb_profile()
        notes.append("源 RGB 没有 ICC，按 sRGB 解释。")
    elif convert:
        result = image.convert("RGBA" if alpha is not None else "RGB")
        icc = srgb_profile()
        notes.append("无 ICC 的灰度按中性灰转换至 sRGB。")
    else:
        notes.append("源灰度没有 ICC，保留灰度样本。")
    if flatten:
        rgba = result.convert("RGBA")
        backdrop = Image.new("RGBA", rgba.size, (*jpeg_background, 255))
        result = Image.alpha_composite(backdrop, rgba).convert("RGB")
    return ColorResult(result, icc, tuple(notes))


# Allowlisted capture/descriptive fields only; never carry thumbnails, XMP,
# maker notes, unknown IFDs, or stale dimensions from the original.
PUBLIC_IFD0 = frozenset({270, 271, 272, 305, 306, 315, 33432})
PUBLIC_EXIF = frozenset({33434, 33437, 34850, 34855, 36867, 36868, 36880, 36881, 36882,
                         37377, 37378, 37380, 37383, 37385, 37386, 41986, 42034, 42036})
PRIVATE_IFD0 = frozenset({270, 315, 33432})
PRIVATE_EXIF = frozenset({42016, 42032, 42033, 42035, 42037, 37510})


def export_exif(source, policy, size, *, tiff=False, normalized_orientation=False):
    if MetadataPolicy(policy) is MetadataPolicy.STRIP:
        return None, ()
    keep_private = MetadataPolicy(policy) is MetadataPolicy.PRESERVE
    try:
        exif = Image.Exif()
        for tag in PUBLIC_IFD0 if keep_private else PUBLIC_IFD0 - PRIVATE_IFD0:
            if tag in source:
                exif[tag] = source[tag]
        nested = source.get_ifd(34665)
        selected = PUBLIC_EXIF | PRIVATE_EXIF if keep_private else PUBLIC_EXIF
        capture = {tag: nested[tag] for tag in selected if tag in nested}
        # TIFF structural dimensions are always written by the encoder.
        if capture or not tiff:
            capture.update({40962: size[0], 40963: size[1]})
            exif[34665] = capture
        exif[256], exif[257] = size
        if normalized_orientation:
            exif[274] = 1
        if keep_private and 34853 in source:
            gps = source.get_ifd(34853)
            if gps:
                exif[34853] = gps
        return exif.tobytes(), ()
    except (OSError, ValueError, TypeError, OverflowError, KeyError, AttributeError, StructError):
        # Keep consistent dimensions even when optional capture data is damaged.
        safe = Image.Exif()
        safe[256], safe[257] = size
        if normalized_orientation:
            safe[274] = 1
        if not tiff:
            safe[34665] = {40962: size[0], 40963: size[1]}
        return safe.tobytes(), ("部分 EXIF 数据无法安全序列化，仅保留尺寸。",)
