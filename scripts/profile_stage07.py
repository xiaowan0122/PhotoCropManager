"""Measure release RAW stages and fixed-workload memory on the Windows host."""
from hashlib import file_digest
import json
from pathlib import Path
from shutil import copyfile
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

from PIL import Image
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from photocropmanager.imaging import raw_decoder as raw
from photocropmanager.imaging.image_loader import generate_preview
from photocropmanager.workers.photo_jobs import _qimage
from scripts.accept_stage06 import FIXTURES, stats
from scripts.accept_stage04 import close, wait, window
from scripts.benchmark_stage02 import exclusive_read

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/stage07-samples/raw-and-memory-profile.json"


def measure(path):
    rows = []
    for i in range(3):
        t = perf_counter()
        proc = process_time()
        with raw._open(path) as (lib, image):
            opened = perf_counter()
            info = raw._describe(path, image)
            header = perf_counter()
            image.unpack()
            unpacked = perf_counter()
            rgb = image.postprocess(output_bps=8, half_size=False, user_flip=0, use_camera_wb=True,
                 use_auto_wb=False, no_auto_bright=True, exp_shift=1, output_color=lib.ColorSpace.sRGB,
                 gamma=raw.RAW_SRGB_GAMMA, demosaic_algorithm=lib.DemosaicAlgorithm.AHD, highlight_mode=lib.HighlightMode.Clip)
            decoded = perf_counter()
        surface = raw.rgb8_image(raw.orient_rgb(rgb, info.exif_orientation))
        copied = perf_counter()
        del rgb
        with surface as image, image.resize((2048, 1365), Image.Resampling.LANCZOS, reducing_gap=3) as scaled:
            resized = perf_counter()
            qimg = _qimage(scaled)
            render = perf_counter()
            assert qimg.size().toTuple() == (2048, 1365)
        del qimg
        cpu = process_time() - proc
        p = perf_counter()
        preview = generate_preview(path, 2048)
        exact = perf_counter() - p
        with preview.image:
            assert preview.mapping.preview_size == (2048, 1365)
        rows.append(dict(open_s=opened-t, metadata_s=header-opened, unpack_s=unpacked-header,
                         postprocess_s=decoded-unpacked, rgb_surface_s=copied-decoded,
                         resize_s=resized-copied, qimage_s=render-resized, elapsed_s=render-t,
                         cpu_s=cpu, app_exact_s=exact))
    return rows


def memory(root, application):
    inp = root / "input"
    inp.mkdir()
    raw_path, jpg = inp / "middle.arw", inp / "normal.jpg"
    copyfile(FIXTURES / "sony-a6000.arw", raw_path)
    with Image.new("RGB", (1600, 1200), (30, 140, 210)) as im:
        im.save(jpg)
    w = window(root / "config", False)
    w.import_paths([jpg, raw_path])
    wait(lambda: len(w.entries) == 2 and w.editable)
    initial = stats(w)
    rows = []
    for i in range(12):
        w.cache.items.clear()
        w.cache.bytes = 0
        for path in (raw_path, jpg):
            index = next(i for i,e in enumerate(w.entries) if e.path == path)
            w.select(index)
            wait(lambda: w.editable and w.displayed == w.entries[index].key, 40)
        wait(lambda: not w.jobs.tasks)
        QTest.qWait(180)
        row = dict(cycle=i+1, **stats(w))
        rows.append(row)
        exclusive_read(raw_path)
    close(w)
    fields = ("private_mib", "working_mib", "handles", "qt_objects", "cache_bytes")
    return dict(initial=initial, rows=rows, fixed_picture_count=2, export_history_growth=0,
                early_median={k:median(r[k] for r in rows[2:6]) for k in fields},
                late_median={k:median(r[k] for r in rows[8:12]) for k in fields},
                source_handle_released_each_cycle=True)


def main():
    app = QApplication([])
    assert app.platformName() == "windows"
    source = FIXTURES / "sony-high-res.arw"
    with TemporaryDirectory(prefix="pcm7 profile ") as name:
        root = Path(name)
        high = root / source.name
        copyfile(source, high)
        with high.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        rows = measure(high)
        fixed = memory(root, app)
    result = dict(platform=app.platformName(), backend=raw.backend_version(),
                  source_sha256=digest, profile=rows, fixed_workload=fixed)
    OUTPUT.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

