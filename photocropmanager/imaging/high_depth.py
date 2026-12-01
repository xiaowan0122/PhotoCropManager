"""Lossless RGB16 TIFF, with strip-wise verification before publication."""

import os

from .color_manager import MetadataPolicy, srgb_profile


def resize_rgb16(rgb, size):
    import numpy as np
    from PIL import Image

    if rgb.dtype != np.uint16 or rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("16 位采样要求三通道 uint16。")
    width, height = size
    if rgb.shape == (height, width, 3):
        return rgb
    out = np.empty((height, width, 3), dtype=np.uint16)
    for channel in range(3):
        with Image.fromarray(rgb[:, :, channel].astype(np.float32)) as plane:
            with plane.resize(size, Image.Resampling.LANCZOS) as scaled:
                values = np.array(scaled)
                np.rint(values, out=values)
                np.clip(values, 0, 65535, out=values)
                out[:, :, channel] = values
    return out


def _tags(exif, policy):
    tags = [(274, "H", 1, 1, False)]
    keep = MetadataPolicy(policy)
    if keep is MetadataPolicy.STRIP:
        return tags
    for code in (271, 272, 306, 315, 33432):
        if code in (315, 33432) and keep is not MetadataPolicy.PRESERVE:
            continue
        value = exif.get(code)
        if isinstance(value, str) and value and value.isascii() and "\0" not in value:
            tags.append((code, "s", 0, value, False))
    nested = exif.get_ifd(34665)
    for code in (33434, 33437, 37386):
        if code in nested:
            number = nested[code]
            tags.append((code, "2I", 1, (number.numerator, number.denominator), False))
    if 34855 in nested:
        tags.append((34855, "H", 1, nested[34855], False))
    if 36867 in nested:
        tags.append((36867, "s", 0, nested[36867], False))
    return tags


def _verify(temp, expected, dpi, profile, compression, control):
    import numpy as np
    import tifffile

    temp.validate_identity()
    with tifffile.TiffFile(temp.path) as opened:
        if len(opened.pages) != 1:
            raise ValueError("TIFF 输出包含意外图层。")
        page = opened.pages[0]
        tags = page.tags
        if (page.shape != expected.shape or page.dtype != np.uint16 or int(page.photometric) != 2
                or page.samplesperpixel != 3 or tags[258].value != (16, 16, 16)
                or tags[274].value != 1 or tags[296].value != 2 or tags[34675].value != profile
                or int(page.compression) != (32946 if compression == "deflate" else 1)
                or any(tags[tag].value[0] != dpi * tags[tag].value[1] for tag in (282, 283))):
            raise ValueError("TIFF RGB16、方向、压缩、DPI 或 ICC 标签验证失败。")
        row = 0
        for segment, index, _ in page.segments(maxworkers=1, sort=True):
            if control:
                control.check()
            if segment is None or index[2] != row or index[3] != 0:
                raise ValueError("TIFF 像素条带位置验证失败。")
            data = segment[0, :expected.shape[0] - row]
            if not np.array_equal(data, expected[row:row + len(data)]):
                raise ValueError("TIFF 像素与 uint16 裁剪数组不一致。")
            row += len(data)
        if row != expected.shape[0]:
            raise ValueError("TIFF 像素条带不完整。")


def write_rgb16(guard, filename, rgb, dpi, exif, metadata, compression, notes, control=None):
    from .export_engine import OutputVerificationError

    try:
        import tifffile
    except (ImportError, OSError) as exc:
        raise ValueError("未安装可用的 tifffile；不能导出 16 位 TIFF。") from exc
    if compression == "deflate":
        try:
            tifffile.TIFF.COMPRESSORS[32946]
        except KeyError:
            compression = "none"
            notes.append("Deflate 压缩不可用；已保留为未压缩的 16 位 TIFF。")
    if control:
        control.check()
    profile = srgb_profile()
    with guard.temporary_file(control.prefix if control else ".photocrop-") as (stream, temp):
        if control:
            control.allocated(temp)
        handle = tifffile.FileHandle(stream, mode="wb", name=temp.path.name)
        with tifffile.TiffWriter(handle) as tiff:
            tiff.write(rgb, photometric="rgb", planarconfig="contig", bitspersample=16,
                       rowsperstrip=64, compression=compression, maxworkers=1, buffersize=4*1024**2,
                       metadata=None, software=False, iccprofile=profile, resolution=(dpi, dpi),
                       resolutionunit="INCH", extratags=_tags(exif, metadata))
        stream.flush()
        os.fsync(stream.fileno())
        stream.close()
        if control:
            control.check()
        try:
            _verify(temp, rgb, dpi, profile, compression, control)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            if isinstance(exc, PermissionError):
                raise
            raise OutputVerificationError(str(exc)) from exc
        if control:
            control.check()
        return temp.publish(filename, control.before_publish) if control else temp.publish(filename)

