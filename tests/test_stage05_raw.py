"""Stage 5: mathematical/contract checks and clearly separated real-camera integration."""
from dataclasses import asdict, replace
from hashlib import file_digest
from pathlib import Path
from shutil import copyfile
from uuid import uuid4

import numpy as np
import pytest
import tifffile
from PIL import Image, JpegImagePlugin

from photocropmanager.imaging import raw_decoder as raw
from photocropmanager.imaging.color_manager import MetadataPolicy, srgb_profile
from photocropmanager.imaging.crop_engine import plan_center_crop
from photocropmanager.imaging.crop_model import PixelCrop
from photocropmanager.imaging.export_engine import ExportFormat, ExportMode, ExportOptions, export_photo
from photocropmanager.imaging.high_depth import resize_rgb16
from photocropmanager.imaging.image_loader import generate_preview, read_metadata
from photocropmanager.imaging.size_presets import DEFAULT_PRESETS
from photocropmanager.projects.edit_session import ExportJob, PhotoEntry
from photocropmanager.projects.file_identity import FileStamp
from photocropmanager.projects.project_store import Project, load_project, parse, save_project
from photocropmanager.projects.task_model import Task, TaskStatus
from photocropmanager.workers.batch_preflight import preflight
from photocropmanager.workers.photo_jobs import run_export, scan_paths

FIXTURES = Path(__file__).parent / "fixtures" / "raw"


def real(name):
    path = FIXTURES / name
    if not path.is_file():
        pytest.skip(f"Missing licensed camera fixture: {name}")
    return path


def sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


@pytest.mark.parametrize("suffix", "ARW DNG CR2 CR3 NEF NRW RAF RW2 ORF PEF SRW RAW".split())
def test_candidate_suffix(suffix):
    assert raw.is_raw_candidate("相机." + suffix) and not raw.is_raw_candidate("raster.jpg")


@pytest.mark.parametrize("orientation,op", list(enumerate((None, Image.Transpose.FLIP_LEFT_RIGHT,
    Image.Transpose.ROTATE_180, Image.Transpose.FLIP_TOP_BOTTOM, Image.Transpose.TRANSPOSE,
    Image.Transpose.ROTATE_270, Image.Transpose.TRANSVERSE, Image.Transpose.ROTATE_90), 1)))
def test_all_orientation_transforms_against_pillow(orientation, op):
    rgb = np.arange(60, dtype=np.uint8).reshape(4, 5, 3)
    with Image.fromarray(rgb) as original:
        assert np.array_equal(raw.orient_rgb(rgb, orientation), original if op is None else original.transpose(op))


@pytest.mark.parametrize("settings", [dict(depth=12), dict(exposure_ev=float("nan")), dict(color="prophoto"),
    dict(config_version=2), dict(quality="invalid"), dict(auto_bright=1), dict(orientation="wrong")])
def test_reject_unverified_or_invalid_settings(settings):
    with pytest.raises(ValueError):
        raw.RawSettings(**settings)


def test_wrong_format_backend_missing_and_v1_migration(tmp_path, monkeypatch):
    path = tmp_path / "伪装.ARW"
    with Image.new("RGB", (12, 9)) as src:
        src.save(path, "JPEG")
    with pytest.raises(raw.RawNotSupportedError, match="JPEG"):
        read_metadata(path)
    unsupported = tmp_path / "unknown.nef"
    unsupported.write_bytes(b"no image")
    assert not raw.can_decode(unsupported)
    monkeypatch.setattr(raw, "backend", lambda: (_ for _ in ()).throw(raw.RawNotSupportedError("RAW 后端不可用")))
    with pytest.raises(raw.RawNotSupportedError, match="后端"):
        read_metadata(unsupported)
    data = Project().snapshot()
    data["schema_version"] = 1
    target = tmp_path / "旧项目.cropjob"
    import json
    target.write_text(json.dumps(data), encoding="utf-8")
    upgraded = load_project(target)[0].snapshot()
    assert upgraded["schema_version"] == 2
    save_project(target, upgraded)
    assert json.loads(target.with_suffix(".cropjob.bak").read_text("utf-8"))["schema_version"] == 1


def test_rgb16_planar_lanczos_preserves_low_bits():
    ramp = np.arange(17*23, dtype=np.uint16).reshape(17, 23)
    rgb = np.stack((ramp*7 + 2001, ramp*61 + 4011, 65001 - ramp*121), axis=-1)
    output = resize_rgb16(rgb, (11, 8))
    assert output.shape == (8, 11, 3) and output.dtype == np.uint16
    assert not np.all(output % 257 == 0)
    assert output[1, 1, 0] < output[1, 1, 1] < output[1, 1, 2]
    assert output[1, 1, 0] < output[6, 6, 0] and output[1, 1, 2] > output[6, 6, 2]


@pytest.mark.parametrize("name", ["sony-a6000.arw", "iphone-se.dng", "pixel4-xl.dng", "canon-7d.cr2",
    "canon.cr3", "nikon.nef", "fujifilm.raf", "panasonic.rw2", "olympus.orf", "pentax.pef", "samsung.srw",
    "nikon.nrw", "generic-camera.raw"])
def test_real_decoder_matrix(name):
    path = real(name)
    header = read_metadata(path)
    info, rgb, _ = raw.decode_full_resolution(path, depth=8)
    assert header.format == info.format == "RAW" and header.oriented_size == info.oriented_size
    assert rgb.shape == (info.height, info.width, 3) and rgb.dtype == np.uint8
    assert info.raw.backend == raw.backend_version()
    assert info.raw.sensor_size and info.raw.active_size
    if name == "samsung.srw":
        assert info.exif_orientation in (5, 6, 7, 8) and info.width < info.height
        with raw._open(path) as (_, original):
            original.unpack()
            native = original.postprocess(use_camera_wb=True, no_auto_bright=True, exp_shift=1,
                gamma=(2.4, 12.92), demosaic_algorithm=raw.backend().DemosaicAlgorithm.AHD)
        assert np.array_equal(rgb, native)


@pytest.fixture(scope="module")
def real_dng_reference():
    return raw.decode_full_resolution(real("iphone-se.dng"), depth=8)[1]


@pytest.fixture(scope="module")
def real_dng_16_reference():
    return raw.decode_full_resolution(real("iphone-se.dng"), depth=16)[1]


@pytest.mark.parametrize("fmt", tuple(ExportFormat))
def test_real_raster_outputs_exact_crop_and_privacy(tmp_path, fmt, real_dng_reference):
    source = real("iphone-se.dng")
    crop = PixelCrop(101, 103, 501, 403)
    old = tmp_path / ("iphone-se_crop" + {ExportFormat.PNG: ".png", ExportFormat.JPEG: ".jpg", ExportFormat.TIFF: ".tiff"}[fmt])
    old.write_bytes(b"must not overwrite")
    before, existing = sha(source), sha(old)
    result = export_photo(source, tmp_path, crop=crop, options=ExportOptions(format=fmt))
    assert result.success, result.error_message
    assert (result.bit_depth, result.color_space) == (8, "sRGB")
    with Image.open(result.output_path) as image:
        assert image.size == (400, 300) and image.info["icc_profile"] == srgb_profile()
        assert tuple(image.info["dpi"]) == pytest.approx((300, 300), abs=.01)
        exif = image.getexif()
        assert exif.get(274, 1) == 1 and not exif.get_ifd(34853) and 37500 not in exif
        assert exif.get(272) == "iPhone SE"
        assert exif.get_ifd(34665)[34855] == 160
        expected = real_dng_reference[103:403, 101:501]
        if fmt == ExportFormat.JPEG:
            assert JpegImagePlugin.get_sampling(image) == 0
            assert np.abs(np.asarray(image).astype(int) - expected).mean() < 1.5
        else:
            assert np.array_equal(np.asarray(image), expected)
    assert sha(source) == before and sha(old) == existing and old != result.output_path


@pytest.mark.parametrize("compression", ["none", "deflate"])
@pytest.mark.parametrize("resample", [False, True])
def test_real_tiff16_samples_tags_and_bit_depth(tmp_path, compression, resample, real_dng_16_reference):
    source = real("iphone-se.dng")
    crop = PixelCrop(101, 103, 501, 403)
    options = ExportOptions(format=ExportFormat.TIFF, dpi=360, metadata=MetadataPolicy.STRIP)
    settings = raw.RawSettings(depth=16, compression=compression)
    ref = real_dng_16_reference[103:403, 101:501]
    if resample:
        options = replace(options, mode=ExportMode.CUSTOM, width=200, height=150)
        ref = resize_rgb16(ref, (200, 150))
    result = export_photo(source, tmp_path, crop=crop, options=options, raw_settings=settings)
    assert result.success, result.error_message
    with tifffile.TiffFile(result.output_path) as opened:
        page = opened.pages[0]
        out = page.asarray()
        assert out.dtype == np.uint16 and np.array_equal(out, ref) and np.any(out % 257)
        assert (page.tags[258].value, page.samplesperpixel, int(page.photometric)) == ((16, 16, 16), 3, 2)
        assert page.tags[34675].value == srgb_profile() and page.tags[274].value == 1
        assert page.tags[282].value == (360, 1) and page.tags[283].value == (360, 1)
        assert all(tag not in page.tags for tag in (271, 272, 315, 34853, 700, 37500, 33432))


def test_real_preview_coordinates_exposure_and_fallback(real_dng_reference, monkeypatch):
    source = real("iphone-se.dng")
    preview = generate_preview(source, 513)
    assert preview.info.raw.iso and preview.info.raw.shutter and preview.info.raw.white_balance
    assert preview.info.raw.embedded_size is None or len(preview.info.raw.embedded_size) == 2
    assert preview.mapping.source_size == (4032, 3024)
    assert preview.mapping.preview_to_source(*preview.mapping.preview_size) == (4032, 3024)
    with Image.fromarray(real_dng_reference) as image, preview.image:
        assert np.array_equal(np.asarray(preview.image),
            np.asarray(image.resize(preview.image.size, Image.Resampling.LANCZOS, reducing_gap=3)))
    _, darker, _ = raw.decode_full_resolution(source, raw.RawSettings(exposure_ev=-1.0))
    assert darker.mean() < real_dng_reference.mean()
    del darker
    _, auto, _ = raw.decode_full_resolution(source, raw.RawSettings(white_balance="auto", auto_bright=True))
    assert not np.array_equal(auto, real_dng_reference)
    del auto
    original = raw._describe
    def no_wb(*args, **kwargs):
        info = original(*args, **kwargs)
        return replace(info, raw=replace(info.raw, white_balance=()))
    monkeypatch.setattr(raw, "_describe", no_wb)
    fallback = generate_preview(source, 256, raw.RawSettings(preview="fast"))
    daylight = generate_preview(source, 256, raw.RawSettings(white_balance="daylight"))
    with fallback.image, daylight.image:
        assert np.array_equal(fallback.image, daylight.image)
        assert len(fallback.warnings) == 2


def test_real_damaged_raw_unicode_probe_and_safe_failure(tmp_path):
    source = real("iphone-se.dng")
    folder = tmp_path / "源 目录"
    folder.mkdir()
    exact = folder / "汉字 DNG.dng"
    copyfile(source, exact)
    assert read_metadata(exact).raw
    truncated = folder / "截断.dng"
    with source.open("rb") as inp:
        truncated.write_bytes(inp.read(4096))
    output = tmp_path / "导出"
    output.mkdir()
    result = export_photo(truncated, output)
    assert not result.success and result.error_code in ("damaged", "decode", "unsupported")
    assert not list(output.iterdir())
    discovered, _ = scan_paths((folder,))
    assert {e.path for e in discovered} == {exact, truncated}


@pytest.mark.parametrize("preset", DEFAULT_PRESETS[:3], ids=lambda preset: preset.id)
def test_real_crop_presets_and_frozen_job(tmp_path, preset):
    source = real("sony-a6000.arw")
    info = read_metadata(source)
    stamp = FileStamp.read(source)
    photo = PhotoEntry("raw-stable-id", source, source.parent, info, stamp=stamp)
    photo.initialize(preset)
    assert photo.pixels == plan_center_crop(*info.oriented_size, preset.ratio).crop
    photo.confirm()
    model = Project(entries=[photo], destination=tmp_path)
    selected = photo.edit
    snap = ExportJob(photo.key, photo.revision, source, source.parent, tmp_path, selected, uuid4().hex,
                     stamp, photo.pixels, model.project_id, info.raw.backend)
    task = Task(snap, status=TaskStatus.RUNNING)
    model.tasks.append(task)
    assert photo.commit(replace(selected, raw=replace(selected.raw, exposure_ev=-.5, depth=16)))
    assert snap.edit.raw.depth == 8 and snap.revision != photo.revision
    path = tmp_path / "项目.cropjob"
    save_project(path, model.snapshot())
    loaded, _, _ = load_project(path, tmp_path / "recovery")
    assert loaded.entries[0].edit.raw.depth == 16 and loaded.tasks[0].job == snap
    assert loaded.tasks[0].status == TaskStatus.RECOVERY
    assert run_export(replace(snap, raw_backend="other")).error_code == "raw_backend_changed"
    cat = (photo.key, photo.revision, photo.path, photo.root, stamp, photo.size, photo.pixels,
           replace(photo.edit, options=ExportOptions(format=ExportFormat.TIFF)), True, "")
    assert preflight([cat], tmp_path)["formats"]["TIFF RGB16"] == 1


def test_real_published_rgb16_receipt_recovers_without_duplicate(tmp_path):
    from threading import Event
    from photocropmanager.projects.recovery import run_with_receipt

    source = real("iphone-se.dng")
    info = read_metadata(source)
    stamp = FileStamp.read(source)
    entry = PhotoEntry("raw-stable", source, source.parent, info, stamp=stamp)
    entry.initialize(DEFAULT_PRESETS[1])
    entry.commit(replace(entry.edit, raw=raw.RawSettings(depth=16), options=ExportOptions(
        format=ExportFormat.TIFF, mode=ExportMode.CUSTOM, width=400, height=300)))
    entry.confirm()
    out = tmp_path / "exports"
    out.mkdir()
    model = Project(entries=[entry], destination=out)
    job = ExportJob(entry.key, entry.revision, source, source.parent, out, entry.edit, uuid4().hex,
                    stamp, entry.pixels, model.project_id, info.raw.backend)
    model.tasks.append(Task(job, status=TaskStatus.RUNNING))
    snapshot = tmp_path / "raw.cropjob"
    recovery = tmp_path / "recovery"
    save_project(snapshot, model.snapshot())
    published = run_with_receipt(job, recovery, Event(), run_export)
    assert published.success, published.error_message
    loaded, _, _ = load_project(snapshot, recovery)
    assert loaded.tasks[0].status == TaskStatus.DONE and loaded.tasks[0].output == published.output_path
    assert list(out.iterdir()) == [published.output_path]
    assert loaded.entries[0].exported == entry.revision


def test_raw_cache_settings_and_budget_prioritize_interactive(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import sleep

    from photocropmanager.ui.raw_panel import render_key
    from photocropmanager.workers.decode_budget import DecodeBudget, preview_weight
    from photocropmanager.workers.image_cache import DiskThumbnails

    plain = raw.RawSettings()
    assert render_key(plain) == render_key(replace(plain, depth=16))
    for edit in (dict(exposure_ev=-.5), dict(white_balance="daylight"), dict(auto_bright=True),
                 dict(highlights="blend"), dict(quality="standard"), dict(preview="fast")):
        assert render_key(plain) != render_key(replace(plain, **edit))
    path = tmp_path / "raw.dng"
    path.write_bytes(b"first")
    before = DiskThumbnails.key(path, FileStamp.read(path), "raw-v1", 256)
    path.write_bytes(b"new source version")
    assert before != DiskThumbnails.key(path, FileStamp.read(path), "raw-v1", 256)
    assert preview_weight((6024, 4024), 2048, raw=True) > preview_weight((6024, 4024), 2048)

    budget = DecodeBudget(10)
    started, order = Event(), []
    def old():
        started.set()
        budget.run(10, order.append, "batch")
    with ThreadPoolExecutor(2) as workers:
        with budget.reserve(10):
            initial = workers.submit(old)
            assert started.wait(3)
            next_job = workers.submit(budget.run_interactive, 10, order.append, "preview")
            for _ in range(200):
                if budget.interactive_waiters:
                    break
                sleep(.002)
            assert budget.interactive_waiters == 1 and not order
        initial.result(3)
        next_job.result(3)
    assert order == ["preview", "batch"] and budget.bytes == 0

def test_real_raw_relocation_preserves_development_settings(tmp_path):
    from photocropmanager.projects.project_store import inspect_relocation, relocate, source_status

    path = tmp_path / "原始.dng"
    copyfile(real("iphone-se.dng"), path)
    stamp = FileStamp.read(path)
    digest = sha(path)
    entry = PhotoEntry("id", path, path.parent, read_metadata(path), stamp=stamp)
    entry.initialize(DEFAULT_PRESETS[0])
    entry.commit(replace(entry.edit, raw=raw.RawSettings(exposure_ev=.5, depth=16)))
    position = entry.pixels
    moved = path.with_name("移好.dng")
    path.rename(moved)
    assert source_status(entry) == "源文件丢失"
    relocate(entry, inspect_relocation(entry, moved))
    assert entry.path == moved and entry.pixels == position and entry.edit.raw.depth == 16
    assert entry.edit.raw.exposure_ev == .5 and sha(moved) == digest
