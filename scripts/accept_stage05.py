"""Licensed RAW acceptance: native Qt workflow and separately measured decode/export."""
from dataclasses import asdict, replace
from hashlib import file_digest
import argparse
import json
from math import gcd
import os
import subprocess
import sys
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter, process_time
from uuid import uuid4

import numpy as np
import tifffile
from PIL import Image
from PySide6.QtCore import QItemSelectionModel, QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QFileDialog, QLabel, QVBoxLayout

from photocropmanager.imaging.color_manager import srgb_profile
from photocropmanager.imaging.crop_engine import plan_center_crop
from photocropmanager.imaging.crop_model import PixelCrop
from photocropmanager.imaging.export_engine import ExportFormat as F, ExportMode, ExportOptions, ExportResult, export_photo
from photocropmanager.imaging.high_depth import resize_rgb16
from photocropmanager.imaging.raw_decoder import RawSettings, backend_version, decode_full_resolution
from photocropmanager.imaging.image_loader import read_metadata
from photocropmanager.imaging.size_presets import DEFAULT_PRESETS
from photocropmanager.projects.edit_session import ExportJob, PhotoEntry
from photocropmanager.projects.file_identity import FileStamp
from photocropmanager.projects.project_store import report_rows, save_report
from photocropmanager.projects.task_model import TaskStatus as S
from photocropmanager.ui import main_window
from photocropmanager.workers.export_queue import ExportQueue
from photocropmanager.workers.photo_jobs import PhotoJobs, PreviewCache, decode, run_export
from scripts.accept_stage04 import wait, window, close, fixture_mixed, title_dialog
from scripts.benchmark_stage02 import exclusive_read, memory

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "docs" / "stage05-samples"
SHOTS = ROOT / "docs" / "screenshots" / "stage05"
WORK = ROOT / ".tools" / "stage05-acceptance"


def sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def snap(widget, name):
    QApplication.processEvents()
    assert widget.isVisible() and widget.grab().save(str(SHOTS / f"{name}.png"))
    print("capture", name, flush=True)


def click(widget):
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)


def drag(canvas, position, delta):
    view = canvas.viewport()
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=position)
    QTest.mouseMove(view, position + delta, 1)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=position + delta)


def validate_rgb16(path, source, settings, crop, validate):
    info, rgb, _ = decode_full_resolution(source, settings, depth=16)
    x1, y1, x2, y2 = crop.box
    with tifffile.TiffFile(path) as file:
        page = file.pages[0]
        data = page.asarray()
        reference = resize_rgb16(rgb[y1:y2, x1:x2], (data.shape[1], data.shape[0]))
        assert np.array_equal(data, reference) and np.any(data % 257)
        assert page.tags[34675].value == srgb_profile()
        validate.update(file=path.name, width=page.imagewidth, height=page.imagelength, dtype=str(data.dtype),
                        bits_per_sample=page.tags[258].value, samples_per_pixel=page.samplesperpixel,
                        photometric=int(page.photometric), compression=int(page.compression),
                        dpi=page.tags[282].value, orientation=page.tags[274].value, icc="sRGB",
                        camera_width=info.raw.sensor_size[0], backend=info.raw.backend, exact_pixels=True)
    return validate


def gui(fixtures):
    app = QApplication([])
    if app.platformName() != "windows":
        raise RuntimeError("This acceptance requires the native Windows Qt platform.")
    with TemporaryDirectory(dir=WORK, prefix="ui-") as temp:
        root = Path(temp)
        scene, out = root / "测试输入", root / "输出"
        scene.mkdir()
        out.mkdir()
        for name in ("sony-a6000.arw", "iphone-se.dng", "samsung.srw"):
            copyfile(fixtures / name, scene / name)
        raw_sample = scene / "sony-a6000.arw"
        normal = fixture_mixed(scene, prefix="普通")[:3]
        before = {f: sha(f) for f in scene.iterdir()}
        prior = out / "sony-a6000_3inch.jpg"
        prior.write_bytes(b"existing export fixture")
        prior_hash = sha(prior)
        w = window(root / "settings", True)
        w.resize(1320, 900)
        w.destination = out
        selector = QFileDialog.getExistingDirectory
        QFileDialog.getExistingDirectory = lambda *_: str(scene)
        try:
            click(w.import_folder_button)
        finally:
            QFileDialog.getExistingDirectory = selector
        wait(lambda: w.scan_token is None and len(w.entries) == len(before))
        entries = {e.path.name: e for e in w.entries}
        a, d, portrait = (entries[x] for x in ("sony-a6000.arw", "iphone-se.dng", "samsung.srw"))
        wait(lambda: all(e.key in w.thumbnails for e in (a, d, portrait)))
        w.batch.types.setCurrentIndex(w.batch.types.findData("raw"))
        assert w.batch.proxy.rowCount() == 3
        snap(w, "01_raw_import")
        w.batch.types.setCurrentIndex(0)

        def select(entry):
            w.open_batch_photo(entry.key)
            wait(lambda: w.editable is entry and w.displayed == entry.key and w.decode_token is None)

        switch_start = perf_counter()
        for entry in (a, d, a, portrait, d, a):
            w.open_batch_photo(entry.key)
        wait(lambda: w.displayed == a.key and w.decode_token is None)
        rapid_switch_seconds = round(perf_counter() - switch_start, 4)
        select(a)
        assert a.pixels == plan_center_crop(*a.size, a.edit.preset.ratio).crop and w.canvas.mask
        click(w.raw_panel)
        w.raw_panel.setChecked(True)
        snap(w, "02_arw_preview")
        select(d)
        snap(w, "03_dng_preview")
        select(a)
        for idx, preset in enumerate(DEFAULT_PRESETS[:3]):
            click(w.quick_buttons[idx])
            assert a.edit.preset == preset
        click(w.quick_buttons[0])
        before_crop = a.pixels
        drag(w.canvas, w.canvas.mapFromScene(w.canvas.crop_scene_rect.bottomRight()), QPoint(-51, -39))
        assert a.pixels.area < before_crop.area
        before_crop = a.pixels
        drag(w.canvas, w.canvas.mapFromScene(w.canvas.crop_scene_rect.center()), QPoint(27, 19))
        assert a.pixels != before_crop and a.pixels.area == before_crop.area
        snap(w, "04_raw_crop")
        keep = a.pixels
        panel = w.raw_panel
        old_token = w.preview_token
        panel.controls["white_balance"].setCurrentIndex(panel.controls["white_balance"].findData("auto"))
        panel.exposure.setValue(-.5)
        panel.auto.setChecked(True)
        wait(lambda: w.preview_token is not None and w.preview_token != old_token and w.decode_token is None)
        assert a.pixels == keep and a.edit.raw.white_balance == "auto" and a.edit.raw.exposure_ev == -.5
        compare_cfg = a.edit.raw
        w.parameter_scroll.ensureWidgetVisible(panel.exposure)
        snap(w, "05_raw_settings")
        click(w.save_button)
        wait(lambda: any(t.job.key == a.key and t.status == S.DONE for t in w.queue.tasks) and not w.queue.active)
        jpg = next(t for t in w.queue.tasks if t.job.key == a.key and t.status == S.DONE)
        assert jpg.job.edit.raw == compare_cfg and sha(prior) == prior_hash
        jpg_path = SAMPLES / "01_sony-a6000_crop.jpg"
        copyfile(jpg.output, jpg_path)
        w.show_batch()
        w.paint_queue()
        snap(w, "06_raw_export")

        select(d)
        w.format.setCurrentIndex(w.format.findData(F.TIFF))
        panel.controls["depth"].setCurrentIndex(panel.controls["depth"].findData(16))
        pix = d.pixels
        div = gcd(pix.crop_width, pix.crop_height)
        unit = (pix.crop_width // div, pix.crop_height // div)
        mult = max(1, min(div, 1500 // max(unit)))
        new_opts = replace(d.edit.options, mode=ExportMode.CUSTOM, width=unit[0]*mult, height=unit[1]*mult)
        d.commit(replace(d.edit, options=new_opts))
        w._edit_updated()
        click(w.save_button)
        wait(lambda: any(t.job.key == d.key and t.status == S.DONE for t in w.queue.tasks) and not w.queue.active)
        tiff = next(t for t in w.queue.tasks if t.job.key == d.key and t.status == S.DONE)
        tiff_path = SAMPLES / "02_iphone-se_RGB16.tiff"
        copyfile(tiff.output, tiff_path)
        verification = validate_rgb16(tiff_path, d.path, d.edit.raw, pix, {})
        write(SAMPLES / "rgb16-validation.json", verification)
        dialog = QDialog(w)
        dialog.setWindowTitle("实际文件验证 · 16 位 TIFF")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("已读取实际 TIFF 像素及标签：\n\n" + "\n".join(f"{k}: {v}" for k, v in verification.items())))
        dialog.show()
        snap(dialog, "07_tiff_16bit_validation")
        dialog.close()

        outcomes = {}
        gate = Event()
        original = main_window.run_export

        def controlled(job):
            outcomes[job.key] = outcomes.get(job.key, 0) + 1
            if not gate.wait(40):
                return ExportResult(error_code="worker", error_message="验收同步超时")
            if job.key == d.key and outcomes[job.key] == 1:
                return ExportResult(error_code="permission", error_message="验收注入：输出目录访问失败")
            return original(job)

        main_window.run_export = controlled
        w.queue.concurrency = 1
        w.show_batch()
        w.batch.scope.setCurrentIndex(w.batch.scope.findData("selected"))
        selection = w.batch.table.selectionModel()
        selection.clearSelection()
        chosen = [d, portrait, entries[normal[0].name], entries[normal[1].name]]
        for entry in chosen:
            index = w.batch.proxy.mapFromSource(w.batch.model.index(w.rows[entry.key], 0))
            selection.select(index, QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
            entry.initialize(DEFAULT_PRESETS[0])
            opts = replace(entry.edit.options, format=F.PNG, mode=ExportMode.ORIGINAL, width=None, height=None)
            entry.commit(replace(entry.edit, options=opts))
            entry.confirm()
        assert w.batch.selected() == {entry.key for entry in chosen}
        start_count = len(w.queue.tasks)
        poll = QTimer(w, interval=15)
        def accept():
            confirmation = title_dialog("确认批量导出")
            if confirmation:
                poll.stop()
                confirmation.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        poll.timeout.connect(accept)
        poll.start()
        w.batch_export()
        wait(lambda: len(w.queue.tasks) == start_count + len(chosen) and bool(w.queue.running), timeout=24)
        w.pause_queue()
        gate.set()
        wait(lambda: not w.queue.running)
        assert any(t.status == S.WAITING for t in w.queue.tasks[start_count:])
        gate.clear()
        w.resume_queue()
        wait(lambda: bool(w.queue.running))
        queued = next(t for t in w.queue.tasks[start_count:] if t.status == S.WAITING and t.job.key != d.key)
        w.queue.cancel(task_ids={queued.job.task_id})
        assert queued.status == S.CANCELED
        normal_edit = entries[normal[2].name]
        select(normal_edit)
        assert not w.raw_panel.isVisible()
        w.nudge(3, 0)
        for theme in w.manager.builtins:
            w.manager.preview(theme)
            QApplication.processEvents()
        assert w.queue.active
        gate.set()
        wait(lambda: not w.queue.active)
        assert any(t.job.key == d.key and t.status == S.FAILED for t in w.queue.tasks[start_count:])
        w.retry_queue()
        wait(lambda: not w.queue.active and any(t.job.key == d.key and t.status == S.DONE for t in w.queue.tasks[start_count:]))
        main_window.run_export = original
        assert not any(t.job.key == normal_edit.key for t in w.queue.tasks)
        assert any(t.status == S.DONE and t.job.edit.raw is None for t in w.queue.tasks[start_count:])
        for task in w.queue.tasks[start_count:]:
            if task.status == S.DONE and task.job.edit.raw and task.job.edit.options.format is F.PNG:
                copyfile(task.output, SAMPLES / "03_mixed_raw_crop.png")
                break
        w.show_batch()
        w.paint_queue()
        snap(w, "08_mixed_batch_export")
        select(a)
        expected = a.pixels, a.edit.raw
        formal = root / "阶段5验收.cropjob"
        w.project.file = formal
        assert w.save_formal()
        wait(lambda: formal.is_file() and not w.jobs.tasks)
        formal_ver = a.revision
        save_report(SAMPLES / "导出报告.json", report_rows(w.queue.tasks))
        # The example uses durable CC0 input paths and only the verified RAW edits,
        # without temporary paths, fixtures encoded in JSON, or runnable jobs.
        example = w.snapshot()
        raw_rows = [row for row in example["photos"] if row["info"] and row["info"]["raw"]]
        for row in raw_rows:
            p = fixtures / Path(row["path"]).name
            row["info"]["path"] = str(p)
            row.update(path=str(p), root=str(p.parent), relative=p.name, stamp=asdict(FileStamp.read(p)),
                       output=None, exported=None)
        example.update(photos=raw_rows, tasks=[], destination=str(SAMPLES))
        write(SAMPLES / "RAW项目示例.cropjob", example)
        assert all(sha(f) == digest for f, digest in before.items()) and sha(prior) == prior_hash
        for f in before:
            exclusive_read(f)
        close(w)
        handoff = root / "restore-expected.json"
        write(handoff, dict(source=str(raw_sample), crop=expected[0].to_dict(),
                            settings=asdict(expected[1]), revision=formal_ver,
                            config=str(root / "settings")))
        subprocess.run([sys.executable, "-m", "scripts.accept_stage05", "reopen",
                        "--project", str(formal), "--expected", str(handoff)],
                       cwd=ROOT, timeout=120, check=True)
        fresh = json.loads(handoff.read_text("utf-8"))["verified_after_restart"]
        final = dict(platform=app.platformName(), imports=len(before), raw_imports=3, exports=fresh["exports"],
            rapid_six_raw_switch_seconds=rapid_switch_seconds,
            existing_output_sha256_unchanged=True, all_source_hashes_unchanged=True, handles_released=True,
            working_set_mib=memory(), raw_project_restored=True, restore_in_new_process=True,
            themes=len(w.manager.builtins)+1)
        write(SAMPLES / "windows-gui.json", final)


def reopen(project, handoff):
    app = QApplication([])
    assert app.platformName() == "windows"
    expected = json.loads(handoff.read_text("utf-8"))
    w = window(Path(expected["config"]), False)
    w.resize(1320, 900)
    assert w.open_project(project)
    wait(lambda: w.current and str(w.current.path) == expected["source"] and w.editable
         and w.displayed == w.current.key)
    def check():
        assert w.current.pixels.to_dict() == expected["crop"] and asdict(w.current.edit.raw) == expected["settings"]
        assert w.current.revision == expected["revision"]
    check()
    w.show_crop()
    w.raw_panel.setChecked(True)
    base = w.manager.builtins[-1]
    w.manager.preview(replace(base, id="custom-stage05", name="阶段 5 三色渐变",
                              background_mode="gradient_three", start_color="#162239", middle_color="#503865",
                              end_color="#285D62", animation_enabled=False))
    check()
    snap(w, "09_raw_project_restore")
    expected["verified_after_restart"] = {"exports": sum(t.status == S.DONE for t in w.queue.tasks)}
    write(handoff, expected)
    close(w)


def benchmark(fixtures):
    app = QApplication([])
    data = dict(backend=backend_version(), platform=app.platformName(), fixtures=[], exports=[], batches={})
    names = [row["file"] for row in json.loads((fixtures / "public-samples.json").read_text("utf-8"))
             if (fixtures / row["file"]).is_file()]
    with TemporaryDirectory(dir=WORK, prefix="bench-") as temp:
        root = Path(temp)
        out = root / "output"
        out.mkdir()
        normal = root / "raster-input" / "standard.jpg"
        normal.parent.mkdir()
        with Image.new("RGB", (1300, 975), (140, 63, 84)) as photo:
            photo.save(normal)
        hashes = {name: sha(fixtures / name) for name in names}
        cache = PreviewCache()
        start_all, start_cpu = perf_counter(), process_time()
        for name in ("sony-a6000.arw", "sony-high-res.arw"):
            source = fixtures / name
            if not source.exists():
                continue
            row = {"file": name}
            start = perf_counter()
            thumb = decode(source, 256, thumbnail_only=True, raw_settings=RawSettings())
            row["thumbnail_s"] = round(perf_counter()-start, 4)
            del thumb
            start, cpu = perf_counter(), process_time()
            info, rgb, _ = decode_full_resolution(source, depth=16)
            row.update(render16_s=round(perf_counter()-start, 4), cpu_seconds=round(process_time()-cpu, 4),
                       size=list(info.oriented_size), decoded_bytes=rgb.nbytes, process_mib=memory())
            del rgb
            start = perf_counter()
            cache.put(name, decode(source, 2048, raw_settings=RawSettings()))
            row["preview_s"] = round(perf_counter()-start, 4)
            start = perf_counter()
            assert not cache.get(name).image.isNull()
            row["preview_cache_hit_s"] = round(perf_counter()-start, 7)
            data["fixtures"].append(row)
        reference = fixtures / "sony-a6000.arw"
        if reference.exists():
            for fmt, depth in ((F.JPEG, 8), (F.PNG, 8), (F.TIFF, 16)):
                start, cpu = perf_counter(), process_time()
                result = export_photo(reference, out, options=ExportOptions(format=fmt),
                                      crop=PixelCrop(200, 200, 2600, 2000), raw_settings=RawSettings(depth=depth))
                assert result.success, result.error_message
                data["exports"].append(dict(format=fmt, depth=depth, elapsed=round(perf_counter()-start, 4),
                                            cpu_seconds=round(process_time()-cpu, 4), bytes=result.output_path.stat().st_size))
        for label, sources in (("raw_only", [fixtures / n for n in names]),
                               ("mixed", [fixtures / n for n in names[:3]] + [normal])):
            workers = PhotoJobs()
            queue = ExportQueue(workers, root / (label + "-receipts"), run_export)
            project_id = uuid4().hex
            jobs = []
            for source in sources:
                info = read_metadata(source)
                entry = PhotoEntry(source.name, source, source.parent, info, stamp=FileStamp.read(source))
                entry.initialize(DEFAULT_PRESETS[0])
                crop = entry.pixels
                divisor = gcd(crop.crop_width, crop.crop_height)
                unit = crop.crop_width // divisor, crop.crop_height // divisor
                factor = max(1, min(divisor, 800 // max(unit)))
                options = ExportOptions(format=F.JPEG, mode=ExportMode.CUSTOM,
                                        width=unit[0]*factor, height=unit[1]*factor)
                job = ExportJob(entry.key, entry.revision, source, source.parent, out,
                                replace(entry.edit, options=options), uuid4().hex, entry.stamp, crop,
                                project_id, info.raw.backend if info.raw else "")
                jobs.append((job, entry.size))
            start, cpu = perf_counter(), process_time()
            queue.add(jobs)
            queue.dispatch()
            wait(lambda: not queue.active, timeout=200)
            rows = [dict(name=task.job.path.name, success=task.status == S.DONE, error=task.error or None,
                         seconds=(task.details.get("duration_ms") or 0)/1000,
                         bytes=task.details.get("output_bytes", 0)) for task in queue.tasks]
            data["batches"][label] = dict(completed=sum(x["success"] for x in rows),
                failed=sum(not x["success"] for x in rows), elapsed=round(perf_counter()-start, 4),
                cpu_seconds=round(process_time()-cpu, 4), output="long edge near 800 px; full-resolution decode",
                queue_concurrency=queue.concurrency, jobs=rows)
        assert all(sha(fixtures / name) == digest for name, digest in hashes.items())
        for name in names:
            exclusive_read(fixtures / name)
        data.update(total_elapsed=round(perf_counter()-start_all, 4), total_cpu_seconds=round(process_time()-start_cpu, 4),
                    logical_cpus=os.cpu_count(), windows_working_set_mib=memory(), preview_cache_bytes=cache.bytes,
                    all_source_hashes_unchanged=True, handles_released=True)
        write(SAMPLES / "raw-performance.json", data)
        print(json.dumps(data, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("gui", "benchmark", "reopen"))
    parser.add_argument("--fixtures", type=Path, default=ROOT / "tests" / "fixtures" / "raw")
    parser.add_argument("--project", type=Path)
    parser.add_argument("--expected", type=Path)
    args = parser.parse_args()
    for directory in (SAMPLES, SHOTS, WORK):
        directory.mkdir(parents=True, exist_ok=True)
    if args.mode == "reopen":
        if not args.project or not args.expected:
            parser.error("reopen requires --project and --expected")
        reopen(args.project, args.expected)
    else:
        (gui if args.mode == "gui" else benchmark)(args.fixtures.resolve())


if __name__ == "__main__":
    main()

