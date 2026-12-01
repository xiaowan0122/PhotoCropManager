"""Check the original Sony portrait sample linked by RawDigger (no redistribution)."""
import argparse
import json
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import rawpy
import tifffile
from PIL import Image

from photocropmanager.imaging.color_manager import srgb_profile
from photocropmanager.imaging.crop_model import PixelCrop
from photocropmanager.imaging.export_engine import ExportFormat, ExportOptions, export_photo
from photocropmanager.imaging.image_loader import generate_preview, read_metadata
from photocropmanager.imaging.raw_decoder import RawSettings, backend_version

ROOT = Path(__file__).resolve().parents[1]
SHA256 = "de2e3dcbe525c9605cbe89094dac20ed24f81d0ef499530f99db3e2bcc4d0c06"
SOURCE_PAGE = "https://www.rawdigger.com/howtouse/SonyTest"
SOURCE_DOWNLOAD = "https://www.rawdigger.com/data/SonyStarTrails/_DSC0035-startrails.ARW"


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def reference(path, depth):
    # LibRaw handles orientation natively here; the application rotates after decode.
    with rawpy.imread(str(path)) as original:
        flip = original.sizes.flip
        pixels = original.postprocess(
            output_bps=depth, half_size=False, use_camera_wb=True, no_auto_bright=True,
            exp_shift=1, output_color=rawpy.ColorSpace.sRGB, gamma=(2.4, 12.92),
            demosaic_algorithm=rawpy.DemosaicAlgorithm.AHD,
            highlight_mode=rawpy.HighlightMode.Clip,
        )
    return flip, pixels


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    args = cli.parse_args()
    source = args.source.resolve(strict=True)
    assert digest(source) == SHA256, "Different original file"
    info = read_metadata(source)
    assert info.raw.make.upper() == "SONY" and info.raw.model == "ILCE-7"
    assert info.exif_orientation == 8 and info.original_size == (6024, 4024)
    assert info.oriented_size == (4024, 6024)
    work = ROOT / ".tools"
    work.mkdir(exist_ok=True)
    crop = PixelCrop(1351, 2053, 1831, 2413)
    with TemporaryDirectory(dir=work, prefix="stage06-sonyportrait-") as tmp:
        out = Path(tmp)
        flip, rgb = reference(source, 8)
        assert flip == 5 and rgb.shape == (6024, 4024, 3) and rgb.dtype == np.uint8
        preview = generate_preview(source, 2048)
        assert preview.mapping.preview_to_source(*preview.mapping.preview_size) == info.oriented_size
        with Image.fromarray(rgb) as image, preview.image as shown:
            with image.resize(shown.size, Image.Resampling.LANCZOS, reducing_gap=3) as ref:
                assert np.array_equal(np.asarray(shown), np.asarray(ref))
        png = export_photo(source, out, crop=crop, options=ExportOptions(format=ExportFormat.PNG))
        assert png.success, png.error_message
        with Image.open(png.output_path) as image:
            assert image.size == (480, 360) and image.getexif().get(274, 1) == 1
            assert np.array_equal(np.asarray(image), rgb[2053:2413, 1351:1831])
            assert image.info["icc_profile"] == srgb_profile()
        del rgb
        _, rgb = reference(source, 16)
        expected = rgb[2053:2413, 1351:1831].copy()
        del rgb
        tiff = export_photo(source, out, crop=crop, options=ExportOptions(format=ExportFormat.TIFF),
                            raw_settings=RawSettings(depth=16))
        assert tiff.success, tiff.error_message
        with tifffile.TiffFile(tiff.output_path) as opened:
            page = opened.pages[0]
            pixels = page.asarray()
            assert pixels.dtype == np.uint16 and np.array_equal(pixels, expected)
            assert np.any(pixels % 257) and page.tags[274].value == 1
            assert page.tags[34675].value == srgb_profile()
        assert digest(source) == SHA256
    import platform
    result = dict(source_page=SOURCE_PAGE, download=SOURCE_DOWNLOAD, camera=info.raw.model,
                  source_sha256=SHA256, source_unchanged=True, redistributed=False,
                  backend=backend_version(), platform=platform.platform(),
                  raw_flip=flip, exif_orientation=info.exif_orientation,
                  original_size=info.original_size, oriented_size=info.oriented_size,
                  preview_size=preview.mapping.preview_size, preview_pixel_match=True,
                  crop=crop.box, png8_pixel_match=True, tiff16_pixel_match=True)
    body = json.dumps(result, ensure_ascii=False, indent=2)
    (ROOT / "docs" / "stage06-samples" / "sony-portrait.json").write_text(body + "\n", encoding="utf-8")
    print(body)


if __name__ == "__main__":
    main()

