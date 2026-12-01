"""Native Windows acceptance, captures and performance with synthetic fixtures."""

import argparse
from dataclasses import replace
from hashlib import file_digest
import json
import os
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import perf_counter, sleep
from uuid import uuid4

from PIL import Image, ImageChops
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QFileDialog

from photocropmanager.imaging.crop_engine import Orientation
from photocropmanager.imaging.export_engine import ExportFormat, ExportMode, ExportResult
from photocropmanager.imaging.size_presets import DEFAULT_PRESETS
from photocropmanager.projects.project_store import report_rows, save_report
from photocropmanager.projects.task_model import TaskStatus as S, TERMINAL
from photocropmanager.themes.theme_manager import ThemeManager
from photocropmanager.ui.main_window import MainWindow
from photocropmanager.ui import main_window
from scripts.benchmark_stage02 import exclusive_read, memory as memory_mib
from scripts.stage02_fixtures import generate

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
SHOTS = DOCS / "screenshots" / "stage04"
SAMPLES = DOCS / "stage04-samples"
WORK = ROOT / ".tools" / "stage04-acceptance"


def wait(check, timeout=160):
    until = perf_counter() + timeout
    while perf_counter() < until:
        QApplication.processEvents()
        if check():
            return
        sleep(0.004)
    raise RuntimeError(f"wait timeout: {check}")


def digest(p):
    with p.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def window(root, show):
    w = MainWindow(ThemeManager(root))
    w.ask = lambda *_: True
    w.show()
    w.resize(1200, 740)
    wait(lambda: w.windowHandle().isExposed())
    if show:
        w.show_batch()
    return w


def capture(w, name):
    QApplication.processEvents()
    wait(lambda: w.windowHandle().isExposed())
    assert w.grab().save(str(SHOTS / (name + ".png")))
    print(f"capture {name}", flush=True)


def close(w):
    w.close()
    wait(lambda: not w.isVisible())


def title_dialog(title):
    return next((w for w in QApplication.topLevelWidgets()
                 if isinstance(w, QDialog) and w.isVisible() and w.windowTitle() == title), None)


def fixture_mixed(src, prefix="素材"):
    specs = [(1000, 750, "PNG"), (700, 1030, "JPEG"), (830, 830, "TIFF"),
             (850, 500, "PNG"), (900, 1450, "JPEG"), (1110, 600, "TIFF"),
             (680, 960, "PNG"), (690, 690, "JPEG"), (1050, 710, "PNG")]
    return [generate(src / f"{prefix} {n + 1:02}.{suffix.lower()}", (w, h))
            for n, (w, h, suffix) in enumerate(specs)]


def workflow(app):
    SHOTS.mkdir(parents=True, exist_ok=True)
    SAMPLES.mkdir(parents=True, exist_ok=True)
    example = SAMPLES / "项目示例.cropjob"
    report = SAMPLES / "导出报告.json"
    with TemporaryDirectory(dir=WORK, prefix="gui-") as tmp:
        root = Path(tmp)
        src, out = root / "输入照片", root / "输出照片"
        src.mkdir()
        out.mkdir()
        sources = fixture_mixed(src)
        hashes = {p: digest(p) for p in sources}
        keep = out / "素材 01_3inch.png"
        keep.write_bytes(b"preexisting file")
        old_hash = digest(keep)
        w = window(root / "app", True)
        w.destination = out

        # Route the toolbar click through the native window and inject the selector return value.
        native = QFileDialog.getExistingDirectory
        QFileDialog.getExistingDirectory = lambda *_: str(src)
        try:
            QTest.mouseClick(w.import_folder_button, Qt.MouseButton.LeftButton)
        finally:
            QFileDialog.getExistingDirectory = native
        wait(lambda: w.scan_token is None and len(w.entries) == len(sources))
        wait(lambda: len(w.thumbnails) >= 5)
        capture(w, "01_batch_manager")
        w.batch.search.setText("素材 0")
        w.batch.types.setCurrentIndex(w.batch.types.findData(".png"))
        assert w.batch.proxy.rowCount() == 4
        w.batch.types.setCurrentIndex(0)
        w.batch.search.clear()
        w.batch.table.selectAll()
        assert len(w.batch.selected()) == len(sources)
        capture(w, "03_batch_selection")
        for n in range(3):
            assert w.apply_batch(w.entries[n:len(sources):3], DEFAULT_PRESETS[n], Orientation.AUTO, True,
                                 {"format": ExportFormat.PNG, "mode": ExportMode.ORIGINAL}) == 3
        capture(w, "02_multiple_sizes")
        w.open_batch_photo(w.entries[0].key)
        wait(lambda: w.editable is w.entries[0])
        crop = w.current.pixels
        corner = w.canvas.mapFromScene(w.canvas.crop_scene_rect.bottomRight())
        view = w.canvas.viewport()
        QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=corner)
        QTest.mouseMove(view, corner - QPoint(35, 35), 1)
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=corner - QPoint(35, 35))
        assert w.current.pixels != crop
        w.show_batch()
        w.batch.scope.setCurrentIndex(w.batch.scope.findData("all"))
        w.batch_confirm(True)
        real_run = main_window.run_export
        released = Event()
        fail_key = w.entries[0].key
        attempts = {}
        def controlled(job):
            attempts[job.key] = attempts.get(job.key, 0) + 1
            if not released.wait(15):
                return ExportResult(error_message="测试等待超时", error_code="worker")
            if job.key == fail_key and attempts[job.key] == 1:
                return ExportResult(error_message="模拟写入权限失败", error_code="permission")
            return real_run(job)
        main_window.run_export = controlled
        saved_portable = None
        try:
            poll = QTimer(w, interval=30)
            def accept_summary():
                dlg = title_dialog("确认批量导出")
                if dlg:
                    assert dlg.grab().save(str(SHOTS / "04_export_confirmation.png"))
                    poll.stop()
                    dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
            poll.timeout.connect(accept_summary)
            poll.start()
            w.batch_export()
            wait(lambda: len(w.queue.running) == 2)
            w.paint_queue()
            capture(w, "05_export_queue")
            w.open_batch_photo(w.entries[-1].key)
            wait(lambda: w.editable is w.entries[-1])
            w.nudge(5, 0)
            w.show_batch()
            w.pause_queue()
            released.set()
            wait(lambda: w.queue.state == "已暂停")
            w.paint_queue()
            capture(w, "06_paused_tasks")
            # Stop additional dispatch and verify both a running and pending job can be canceled.
            released.clear()
            w.resume_queue()
            wait(lambda: bool(w.queue.running))
            w.cancel_queue()
            released.set()
            wait(lambda: not w.queue.active)
            assert any(t.status == S.CANCELED for t in w.queue.tasks)
            assert any(t.status == S.FAILED for t in w.queue.tasks)
            w.retry_queue()
            wait(lambda: not w.queue.active and any(t.job.key == fail_key and t.status == S.DONE for t in w.queue.tasks))
            w.paint_queue()
            capture(w, "07_export_summary")
            job = next(t for t in w.queue.tasks if t.status == S.DONE and t.job.key == fail_key)
            with Image.open(job.job.path) as source, Image.open(job.output) as output:
                assert ImageChops.difference(source.crop(job.job.pixels.box).convert("RGB"), output.convert("RGB")).getbbox() is None
            assert all(digest(p) == val for p, val in hashes.items()) and digest(keep) == old_hash
            for n, task in enumerate(t for t in w.queue.tasks if t.status == S.DONE):
                copyfile(task.output, SAMPLES / f"{n + 1:02}_{task.output.name}")
            # Save the formal project and a paused waiting snapshot, then reopen in a new native window.
            released.set()
            print("GUI: preparing recoverable task", flush=True)
            w.pause_queue()
            e = next(e for e in w.entries if e.key != fail_key and not any(
                t.job.key == e.key and t.status == S.DONE for t in w.queue.tasks))
            w.open_batch_photo(e.key)
            wait(lambda: w.editable is e)
            w.nudge(4, 0)
            if any(t.job.key == e.key and t.job.revision == e.revision and t.status in (S.DONE, S.CANCELED, S.FAILED) for t in w.queue.tasks):
                e.commit(replace(e.edit, options=replace(e.edit.options, jpeg_quality=99)))
            e.confirm()
            expected = e.pixels
            w.submit_jobs([(w.make_job(e, out, e.edit.options), e.size)])
            wait(lambda: not w.pending_checkpoint)
            w.project.file = root / "正式项目.cropjob"
            w.save_formal()
            wait(lambda: w.project.file.is_file() and not w.jobs.tasks)
            saved_portable = w.project.file
            data_root = w.manager.root
            print("GUI: closing formal project", flush=True)
            close(w)
            print("GUI: opening recovery picker", flush=True)
            restored = window(data_root, False)
            # The startup recovery picker is a real Qt dialog.
            timer = QTimer(restored, interval=35)
            def open_recovery():
                d = title_dialog("发现可恢复项目")
                if d:
                    assert d.grab().save(str(SHOTS / "08_project_recovery.png"))
                    timer.stop()
                    d.accept()
            timer.timeout.connect(open_recovery)
            timer.start()
            restored.offer_recovery()
            wait(lambda: len(restored.entries) == len(sources) and not restored.changing_project, 25)
            assert restored.current.pixels == expected
            assert any(t.status == S.RECOVERY for t in restored.queue.tasks)
            assert not restored.queue.active and not restored.queue.running
            restored.show_batch()
            restored.paint_queue()
            capture(restored, "09_restored_project")
            print("GUI: resuming recovered task", flush=True)
            restored.resume_queue()
            wait(lambda: not restored.queue.active and not any(t.status == S.RECOVERY for t in restored.queue.tasks))
            theme = replace(restored.manager.builtins[-1], id="custom-stage04", name="阶段 4 三色渐变",
                            background_mode="gradient_three", start_color="#162239", middle_color="#503865",
                            end_color="#285D62", animation_enabled=False)
            for t in restored.manager.builtins:
                restored.manager.preview(t)
                QApplication.processEvents()
            restored.manager.preview(theme)
            capture(restored, "10_custom_theme_batch")
            close(restored)
            # Permanent example stays reopenable; rewrite isolated transient folder paths to the sample tree.
            portable_sources = SAMPLES / "原图（合成）"
            portable_out = SAMPLES / "示例输出"
            portable_sources.mkdir(exist_ok=True)
            portable_out.mkdir(exist_ok=True)
            from photocropmanager.projects.file_identity import FileStamp
            from photocropmanager.projects.project_store import load_project, write_json
            project, _, _ = load_project(saved_portable, data_root / "projects" / "recovery")
            for item in project.entries:
                cloned = portable_sources / item.path.name
                copyfile(item.path, cloned)
                item.path, item.root, item.stamp = cloned, portable_sources, FileStamp.read(cloned)
                if item.output and item.output.exists():
                    to = portable_out / item.output.name
                    copyfile(item.output, to)
                    item.output = to
            for task in project.tasks:
                entry = next(e for e in project.entries if e.key == task.job.key)
                task.job = replace(task.job, path=entry.path, root=entry.root, stamp=entry.stamp, destination=portable_out)
                if task.output and task.output.exists():
                    to = portable_out / task.output.name
                    copyfile(task.output, to)
                    task.output = to
            project.destination, project.file = portable_out, example
            write_json(example, project.snapshot(clean=True))
            save_report(report, report_rows(project.tasks))
            save_report(SAMPLES / "导出报告.csv", report_rows(project.tasks))
        finally:
            released.set()
            main_window.run_export = real_run
    return {"synthetic_original_count": len(sources), "original_sha256_unchanged": True,
            "existing_output_sha256_unchanged": True, "lossless_image_pixels_match": True,
            "theme_switches": 9, "native_exposed": True, "platform": app.platformName(),
            "screenshots": sorted(p.name for p in SHOTS.glob("*.png"))}


def generate_group(root, group):
    src = root / "输入"
    src.mkdir()
    if group in ("A", "B"):
        total, image_size = (1000, (1280, 960)) if group == "A" else (5000, (96, 72))
        originals = [generate(src / f"照片 {j:05}.jpg", image_size, quality=87) for j in range(4)]
        for i in range(4, total):
            copyfile(originals[i % 4], src / f"照片 {i:05}.jpg")
    elif group == "C":
        total = 20
        sizes = [(6000, 4000), (8000, 6000)]
        originals = [generate(src / f"高清 {i:02}.jpg", size, quality=86) for i, size in enumerate(sizes)]
        for i in range(2, total):
            copyfile(originals[i % 2], src / f"高清 {i:02}.jpg")
    elif group == "E":
        total = 36
        initial = generate(src / "切换 00.jpg", (3000, 2000), quality=88)
        for i in range(1, total):
            copyfile(initial, src / f"切换 {i:02}.jpg")
    else:
        total = len(fixture_mixed(src))
    return src, total


def benchmark(group):
    with TemporaryDirectory(dir=WORK, prefix=f"perf-{group}-") as tmp:
        root = Path(tmp)
        src, total = generate_group(root, group)
        out = root / "输出"
        out.mkdir()
        w = window(root / "app", True)
        w.destination = out
        stopped = Event()
        peak = [memory_mib()[0]]
        def sample():
            while not stopped.wait(0.045):
                peak[0] = max(peak[0], memory_mib()[0])
        monitor = Thread(target=sample, daemon=True)
        monitor.start()
        measurements = {"imported_target": total}
        try:
            start = perf_counter()
            w.import_paths([src])
            def importer_ready():
                now = perf_counter() - start
                for key, ready in (("first_rows_s", w.batch.proxy.rowCount() > 0),
                                   ("first_thumbnail_s", bool(w.thumbnails)),
                                   ("scan_total_s", w.scan_token is None)):
                    if ready:
                        measurements.setdefault(key, now)
                return all(key in measurements for key in ("first_rows_s", "first_thumbnail_s", "scan_total_s"))
            wait(importer_ready, 180)
            assert len(w.entries) == total
            scroll_costs = []
            for step in range(1, 13):
                scroll = w.batch.table.verticalScrollBar()
                a = perf_counter()
                scroll.setValue(scroll.maximum() * step // 12)
                QApplication.processEvents()
                sleep(0.006)
                scroll_costs.append((perf_counter() - a) * 1000 - 6)
            stamp = perf_counter()
            wait(lambda: all(k in w.thumbnails for k in w.thumbnail_keys()), 180)
            measurements["final_view_thumbnail_s"] = perf_counter() - stamp
            measurements["scroll_max_ms"] = max(scroll_costs)
            measurements["scroll_median_ms"] = sorted(scroll_costs)[len(scroll_costs)//2]
            stamp = perf_counter()
            entries = list(w.prepare_entries(w.entries))
            for i in range(3):
                fmt = (ExportFormat.JPEG, ExportFormat.PNG, ExportFormat.TIFF)[i] if group == "D" else ExportFormat.JPEG
                w.apply_batch(entries[i::3], DEFAULT_PRESETS[i], None, True,
                              {"format": fmt, "mode": ExportMode.ORIGINAL})
            measurements["batch_settings_s"] = perf_counter() - stamp
            for e in entries:
                e.confirm()
            original_hash = {p: digest(p) for p in src.iterdir()} if group in ("C", "D") else {}
            before = perf_counter()
            assert w.submit_jobs([(w.make_job(e, out, e.edit.options), e.size) for e in entries])
            wait(lambda: any(t.status in (S.RUNNING, S.DONE) for t in w.queue.tasks), 180)
            if group in ("C", "E"):
                def cycle():
                    if w.queue.active:
                        i = measurements.get("theme_photo_switches", 0)
                        w.manager.preview(w.manager.builtins[i % len(w.manager.builtins)])
                        w.select(i % len(entries))
                        measurements["theme_photo_switches"] = i + 1
                        QTimer.singleShot(105, cycle)
                cycle()
            wait(lambda: not w.queue.active and all(t.status in TERMINAL for t in w.queue.tasks), 1000)
            measurements["export_total_s"] = perf_counter() - before
            measurements["success"] = sum(t.status == S.DONE for t in w.queue.tasks)
            measurements["failed"] = sum(t.status == S.FAILED for t in w.queue.tasks)
            measurements["errors"] = [t.error for t in w.queue.tasks if t.error][:8]
            from collections import Counter
            measurements["output_formats"] = dict(Counter(p.suffix for p in out.iterdir() if not p.name.startswith(".")))
            measurements["actual_outputs"] = sum(measurements["output_formats"].values())
            measurements["avg_wall_s_per_job"] = measurements["export_total_s"] / len(w.queue.tasks)
            measurements["avg_worker_s_per_job"] = sum((t.details.get("duration_ms") or 0) for t in w.queue.tasks) / len(w.queue.tasks) / 1000
            wait(lambda: not w.thumbnail_active and w.decode_token is None, 60)
            checks = [e.path for e in entries[:8]] + [t.output for t in w.queue.tasks[:8] if t.output]
            for p in checks:
                exclusive_read(p)
            measurements["exclusive_handle_checks_passed"] = len(checks)
            if original_hash:
                assert all(digest(p) == value for p, value in original_hash.items())
            measurements.update(peak_working_set_mib=memory_mib()[1],
                                sampled_peak_working_set_mib=peak[0],
                                final_working_set_mib=memory_mib()[0],
                                preview_cache_bytes=w.cache.bytes,
                                thumbnail_ram_bytes=sum(w.thumbnails.values()),
                                disk_thumbnail_cache_bytes=w.disk_cache.bytes)
            assert measurements["success"] == total == measurements["actual_outputs"], measurements
        finally:
            stopped.set()
            monitor.join()
            close(w)
        return measurements


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("groups", nargs="+", choices=["GUI", "A", "B", "C", "D", "E"])
    args = parser.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    if len(args.groups) > 1:
        for group in args.groups:
            subprocess.run([sys.executable, "-m", "scripts.accept_stage04", group], cwd=ROOT, check=True)
        return
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    assert app.platformName() == "windows"
    for group in args.groups:
        result = workflow(app) if group == "GUI" else benchmark(group)
        path = DOCS / f"stage04-{group.lower()}-acceptance.json"
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{group}: {json.dumps(result, ensure_ascii=False)}", flush=True)


if __name__ == "__main__":
    main()

