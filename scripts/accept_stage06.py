"""Native Windows release acceptance. 3600 s is the default stability duration."""
import argparse
import ctypes
from ctypes import wintypes
from dataclasses import replace
import json
import os
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from threading import Event

from PIL import Image, ImageOps
from PySide6.QtCore import QPoint, QRect, QObject, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QFileDialog

from photocropmanager.imaging.export_engine import ExportFormat as F, ExportMode
from photocropmanager.imaging.size_presets import DEFAULT_PRESETS
from photocropmanager.projects.task_model import TaskStatus as S
from photocropmanager.projects.project_store import load_project
from photocropmanager.themes.theme_editor import ThemeEditor
from photocropmanager.ui import stage4
from scripts import accept_stage04 as four, accept_stage05 as five
from scripts.accept_stage04 import close, fixture_mixed, title_dialog, wait, window
from scripts.benchmark_stage02 import ProcessMemory, exclusive_read

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".tools" / "stage06-acceptance"
SAMPLES = ROOT / "docs" / "stage06-samples"
SHOTS = ROOT / "docs" / "screenshots" / "stage06"
FIXTURES = ROOT / "tests" / "fixtures" / "raw"
LEFT = Qt.MouseButton.LeftButton


def stats(w):
    kernel, psapi = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("psapi", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.GetProcessHandleCount.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    psapi.GetProcessMemoryInfo.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessMemory), wintypes.DWORD)
    process = kernel.GetCurrentProcess()
    m, h = ProcessMemory(), wintypes.DWORD()
    m.cb = ctypes.sizeof(m)
    assert psapi.GetProcessMemoryInfo(process, ctypes.byref(m), m.cb)
    assert kernel.GetProcessHandleCount(process, ctypes.byref(h))
    names = ("working", "peak_working", "private", "peak_pagefile")
    return {**{x + "_mib": round(getattr(m, x)/1048576, 2) for x in names}, "handles": h.value,
            "qt_objects": len(w.findChildren(QObject)),
            "qt_active_threads": sum(p.activeThreadCount() for p in w.jobs.pools.values()),
            "cache_bytes": w.cache.bytes + sum(w.thumbnails.values()), "disk_cache_bytes": w.disk_cache.bytes}


def select(w, index):
    w.select(index)
    wait(lambda: w.editable and w.editable is w.entries[index], 25)
    return w.editable


def invoke_save(w, path):
    old = QFileDialog.getSaveFileName
    QFileDialog.getSaveFileName = lambda *_: (str(path), "cropjob")
    try:
        w.save_formal()
        wait(lambda: not w.jobs.tasks, 25)
    finally:
        QFileDialog.getSaveFileName = old
    assert path.exists()


def shot(w, name):
    five.SHOTS = SHOTS
    five.snap(w, name)


def create(w, tmp, include_raw=True):
    src = tmp / "测试输入"
    src.mkdir()
    sources = fixture_mixed(src)[:3]
    if include_raw:
        sources.append(FIXTURES / "sony-a6000.arw")
        assert sources[-1].exists()
    baseline = {path: five.sha(path) for path in sources}
    w.destination = tmp / "测试输出"
    w.destination.mkdir()
    return sources, baseline


def native(app):
    with TemporaryDirectory(dir=WORK, prefix="native-") as name:
        tmp = Path(name)
        w = window(tmp / "config", False)
        shot(w, "01_final_main_window")
        sources, baseline = create(w, tmp, include_raw=False)
        source = tmp / "测试输入" / "sony-a6000.arw"
        copyfile(FIXTURES / source.name, source)
        sources.append(source)
        baseline[source] = five.sha(source)
        w.import_paths(sources)
        wait(lambda: w.editable and len(w.entries) == 4)
        w.change_preset(DEFAULT_PRESETS[1])
        w.center()
        c = w.canvas
        p = c.mapFromScene(c.crop_scene_rect.bottomRight())
        five.drag(c, p, QPoint(-25, -16))
        assert w.current.revision
        w.opacity.setValue(49)
        for mode in ("original", "result", "edit"):
            c.set_mode(mode)
        shot(w, "02_simple_mode")
        w.mode_button.click()
        assert w.professional and w.format.isVisible()
        shot(w, "03_professional_mode")
        raw = select(w, 3)
        assert raw.info.raw
        w.raw_panel.setChecked(True)
        shot(w, "05_raw_editor")
        w.show_batch()
        entries = list(w.entries)
        for e, preset in zip(entries, (*DEFAULT_PRESETS[:3], DEFAULT_PRESETS[1])):
            w.apply_batch([e], preset=preset, center=True, include_protected=True,
                          options={})
        w.apply_batch([entries[0]], options={"format": F.PNG, "mode": ExportMode.ORIGINAL}, include_protected=True)
        # Use exact integer crop output for source-pixel comparison.
        e = select(w, 0)
        e.commit(replace(e.edit, options=replace(e.edit.options, mode=ExportMode.ORIGINAL, width=None, height=None)))
        expected = e.pixels.box
        w.prefs = {**w.prefs, "next_photo": False}
        w.show_crop()
        assert w.confirm_save()
        wait(lambda: e.output is not None and not w.queue.active)
        with Image.open(e.path) as original, Image.open(e.output) as output:
            assert output.tobytes() == ImageOps.exif_transpose(original).crop(expected).tobytes()
        w.show_batch()
        shot(w, "04_batch_manager")
        w.pause_queue()
        for entry in entries[1:]:
            entry.confirm()
        old_summary = stage4.summary_dialog

        def summary(owner, data):
            def capture():
                dialog = title_dialog("确认批量导出")
                if dialog:
                    shot(dialog, "11_export_summary")
                    button = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
                    if button.isEnabled():
                        button.click()
                    else:
                        dialog.reject()
                else:
                    QTimer.singleShot(15, capture)
            QTimer.singleShot(15, capture)
            return old_summary(owner, data)
        # Exercise the full summary UI in the actual window.
        stage4.summary_dialog = summary
        preflight_called = []
        original = w.after_preflight

        def note(data):
            preflight_called.append(data)
            original(data)
        w.after_preflight = note
        try:
            w.batch_export(entries[1:])
            wait(lambda: preflight_called and not w.preflight_token, 25)
        finally:
            stage4.summary_dialog = old_summary
        assert len(w.queue.tasks) == 4
        shot(w, "10_export_queue")
        real_runner = w.queue.runner

        def fail_once(job):
            if job.key == entries[1].key:
                return five.ExportResult(error_code="permission", error_message="验收注入：目录不可写")
            return real_runner(job)

        w.queue.runner = fail_once
        w.resume_queue()
        wait(lambda: not w.queue.active, 90)
        assert any(t.status == S.FAILED for t in w.queue.tasks)
        w.queue.runner = real_runner
        w.retry_queue()
        wait(lambda: not w.queue.active, 90)
        assert all(t.status == S.DONE for t in w.queue.tasks), [(t.status, t.error) for t in w.queue.tasks]
        editor = w.open_editor()
        wait(editor.isVisible)
        shot(editor, "06_theme_editor")
        editor.reject()
        dark = next(t for t in w.manager.builtins if t.id == "starry_blue")
        w.manager.apply(dark)
        shot(w, "08_dark_theme")
        custom = replace(dark, name="发布验收三色", background_mode="gradient_three",
                         start_color="#18243F", middle_color="#265A6B", end_color="#573762",
                         accent_color="#90DED0", gradient_angle=132)
        custom = w.manager.save(custom, new=True)
        w.manager.apply(custom)
        shot(w, "07_custom_gradient")
        settings = w.open_settings()
        wait(settings.isVisible)
        shot(settings, "09_settings_center")
        settings.fields["quality"].setValue(91)
        settings.apply()
        assert w.prefs["quality"] == 91
        about = w.open_settings(True)
        shot(about, "12_about_window")
        about.reject()
        project_path = tmp / "发布验收.cropjob"
        invoke_save(w, project_path)
        hashes = {t.output: five.sha(t.output) for t in w.queue.tasks}
        counters = stats(w)
        close(w)
        new = window(tmp / "config", False)
        new.open_project(project_path)
        wait(lambda: len(new.entries) == 4 and not new.changing_project and not new.jobs.tasks)
        assert new.entries[0].pixels.box == expected and all(t.status == S.DONE for t in new.queue.tasks)
        assert hashes == {path: five.sha(path) for path in hashes}
        assert baseline == {p: five.sha(p) for p in sources}
        for p in (*sources, *hashes):
            exclusive_read(p)
        close(new)
        handoff = tmp / "restart-expectation.json"
        five.write(handoff, dict(config=str(tmp / "config"), crop=expected,
                   sources={str(p): sig for p, sig in baseline.items()},
                   outputs={str(p): sig for p, sig in hashes.items()}))
        subprocess.run([sys.executable, "-m", "scripts.accept_stage06", "reopen",
                        "--project", str(project_path), "--expected", str(handoff)],
                       cwd=ROOT, timeout=100, check=True)
        from photocropmanager.imaging.raw_decoder import backend_version
        files = SAMPLES / "native-exports"
        files.mkdir(exist_ok=True)
        for idx, path in enumerate(hashes, 1):
            copyfile(path, files / (str(idx).zfill(2) + path.suffix))
        five.write(SAMPLES / "native.json", dict(platform=app.platformName(), raw_backend=backend_version(), screens=[
            {"name": s.name(), "logical_dpi": s.logicalDotsPerInch(), "bounds": s.size().toTuple()}
            for s in app.screens()], outputs=len(hashes), source_hashes_unchanged=True,
            existing_outputs_unchanged=True, restored_exact_coordinates=True, fresh_process_restart=True, stats=counters))


def reopen(app, project_path, expected_path):
    expected = json.loads(expected_path.read_text("utf-8"))
    w = window(Path(expected["config"]), False)
    assert w.professional
    assert w.open_project(project_path)
    wait(lambda: len(w.entries) == 4 and not w.changing_project and not w.jobs.tasks)
    assert w.entries[0].pixels.box == tuple(expected["crop"])
    assert w.entries[-1].info.raw and len(w.queue.tasks) == 4 and not w.queue.active
    assert all(task.status == S.DONE for task in w.queue.tasks)
    assert {str(task.output) for task in w.queue.tasks} == set(expected["outputs"])
    for name, digest in (expected["sources"] | expected["outputs"]).items():
        path = Path(name)
        assert five.sha(path) == digest
        exclusive_read(path)
    close(w)
    print("fresh Windows Qt process: project retained, hashes checked, export queue remained idle", flush=True)


def stable(app, seconds):
    assert seconds > 0
    from photocropmanager.imaging.raw_decoder import backend_version
    import PIL

    build = dict(pid=os.getpid(), backend=backend_version(), pillow=PIL.__version__, platform=app.platformName())
    hooks = []
    original_hook = sys.excepthook

    def hook(kind, error, tb):
        hooks.append(f"{kind.__name__}: {error}")
        original_hook(kind, error, tb)

    sys.excepthook = hook
    with TemporaryDirectory(dir=WORK, prefix="soak-") as name:
        tmp = Path(name)
        w = window(tmp / "config", False)
        sources, baseline = create(w, tmp)
        project_path = tmp / "持续测试.cropjob"
        started = perf_counter()
        initial = stats(w)
        rows = []
        cycles, exports, retries, canceled = 0, 0, 0, 0
        real_runner = w.queue.runner
        w.import_paths(sources)
        wait(lambda: len(w.entries) == 4 and w.editable)
        initial_outputs = {}
        while perf_counter()-started < seconds:
            w.show_crop()
            w.import_paths(sources)
            w.cache.items.clear()
            w.cache.bytes = 0
            for i in (3, 0, 1, 2):
                e = select(w, i)
                p = w.canvas.mapFromScene(w.canvas.crop_scene_rect.bottomRight())
                five.drag(w.canvas, p, QPoint(-17, -13))
                w.canvas.set_zoom(100)
                w.canvas.fit_photo()
                w.manager.preview(w.manager.builtins[(cycles+i) % len(w.manager.builtins)])
                QTest.qWait(30)
            for dialog in (w.open_editor(), w.open_settings()):
                wait(dialog.isVisible)
                QTest.qWait(120)
                dialog.reject()
                QApplication.processEvents()
            w.manager.cancel_preview()
            e = w.entries[0]
            opts = replace(e.edit.options, mode=ExportMode.ORIGINAL, width=None, height=None, jpeg_quality=85)
            jobs = [(w.make_job(entry, w.destination, opts), entry.size) for entry in w.entries[:2]]
            w.pause_queue()
            if cycles % 3 == 0:
                w.queue.runner = lambda job: five.ExportResult(error_code="permission", error_message="验收注入：目录不可写")
            assert w.submit_jobs(jobs)
            wait(lambda: not w.pending_checkpoint)
            if cycles % 3 == 1:
                before = len([t for t in w.queue.tasks if t.status == S.CANCELED])
                w.cancel_queue()
                canceled += len([t for t in w.queue.tasks if t.status == S.CANCELED])-before
            w.resume_queue()
            wait(lambda: not w.queue.active, 50)
            w.queue.runner = real_runner
            if cycles % 3 == 0:
                assert any(t.status == S.FAILED for t in w.queue.tasks)
                w.retry_queue()
                wait(lambda: not w.queue.active, 50)
                retries += 1
            done = [t for t in w.queue.tasks if t.status == S.DONE]
            exports = len(done)
            if not initial_outputs:
                initial_outputs.update({t.output: five.sha(t.output) for t in done})
            invoke_save(w, project_path)
            w.open_project(project_path)
            wait(lambda: not w.changing_project and not w.jobs.tasks)
            QTest.qWait(400)
            assert len(w.entries) == 4 and not hooks
            cycles += 1
            row = dict(elapsed_s=round(perf_counter()-started, 2), cycles=cycles, outputs=exports,
                       retries=retries, cancellations=canceled, exceptions=list(hooks), **stats(w))
            rows.append(row)
            five.write(SAMPLES / "stability-progress.json", dict(requested_seconds=seconds, build=build, started=initial, samples=rows))
            print(json.dumps(row, ensure_ascii=False), flush=True)
        QTest.qWait(2500)
        wait(lambda: not w.jobs.tasks, 25)
        final = stats(w)
        assert baseline == {p: five.sha(p) for p in sources}
        assert initial_outputs == {p: five.sha(p) for p in initial_outputs}
        for p in sources:
            exclusive_read(p)
        elapsed = perf_counter() - started
        close(w)
        five.write(SAMPLES / "stability.json", dict(requested_seconds=seconds, build=build, elapsed_s=elapsed, cycles=cycles,
                   outputs=exports, retries=retries, cancellations=canceled, unhandled_exceptions=len(hooks),
                   crashes=0, initial=initial, idle=final, samples=rows, hashes_unchanged=True))


def dpi(app, tag):
    from scripts.check_stage03_ui import check_mapping
    from photocropmanager.ui.release_ui import visible_geometry

    with TemporaryDirectory(dir=WORK, prefix="dpi-") as name:
        root = Path(name)
        w = window(root / "config", False)
        if tag != "actual":
            # Use the 100% Windows monitor so QT_SCALE_FACTOR equals the reported effective DPR.
            target = min(app.screens(), key=lambda screen: screen.devicePixelRatio())
            area = target.availableGeometry()
            w.setGeometry(QRect(area.left()+20, area.top()+20, min(780, area.width()-25), min(600, area.height()-35)))
            wait(lambda: w.windowHandle().screen() == target, 7)
        files, _ = create(w, root, False)
        w.import_paths(files[:1])
        wait(lambda: w.editable)
        w.mode_button.click()
        checked = []
        for n in ((680, 460), (1200, 740), (1920, 1080), (2560, 1440), (3840, 2160)):
            area = w.screen().availableGeometry()
            w.resize(min(n[0], area.width()-20), min(n[1], area.height()-45))
            QTest.qWait(130)
            w.center()
            w.canvas.fit_photo()
            QTest.qWait(60)
            box = check_mapping(w).box
            controls = [w.mode_button, w.center_button, w.save_button, w.canvas, w.parameter_scroll]
            assert all(c.isVisible() and c.width() > 0 and c.height() > 0 for c in controls)
            dlg = w.open_settings()
            wait(dlg.isVisible)
            assert dlg.tabs.count() == 6
            dlg.reject()
            checked.append(dict(requested=n, actual=w.size().toTuple(), dpr=w.devicePixelRatioF(), box=box))
        monitors = []
        if tag == "actual":
            initial = w.windowHandle().screen()
            for screen in app.screens():
                area = screen.availableGeometry()
                w.setGeometry(QRect(area.left()+30, area.top()+50, min(1050, area.width()-65), min(680, area.height()-100)))
                wait(lambda: w.windowHandle().screen() == screen, 7)
                QTest.qWait(120)
                w.center()
                w.canvas.fit_photo()
                monitors.append(dict(name=screen.name(), dpr=w.devicePixelRatioF(), bounds=area.getRect(),
                                     box=check_mapping(w).box))
            w.showMaximized()
            wait(w.isMaximized, 5)
            w.showNormal()
            wait(lambda: not w.isMaximized(), 5)
        close(w)
        print(tag, checked[0]["dpr"], len(checked), flush=True)
        five.write(SAMPLES / f"dpi-{tag}.json", dict(platform=app.platformName(), qt_scale=os.environ.get("QT_SCALE_FACTOR"),
                   simulated=tag != "actual", sizes=checked, monitors=monitors))


def interaction(app):
    from scripts.check_stage03_ui import SOURCE, SOURCES, prepare, timing

    if not all((SOURCE/name).is_file() for name, _ in SOURCES):
        prepare()
    scenarios = [SOURCE / SOURCES[8][0], SOURCE / SOURCES[9][0], FIXTURES / "sony-high-res.arw"]
    target = SAMPLES / "interaction-performance.json"
    rows = []
    with TemporaryDirectory(dir=WORK, prefix="latency-") as name:
        root = Path(name)
        w = window(root / "config", False)
        w.prefs = {**w.prefs, "next_photo": False}
        w.destination = root / "out"
        w.destination.mkdir()
        small = root / "reference.jpg"
        with Image.new("RGB", (380, 290), "#91acb4") as image:
            image.save(small)
        w.import_paths([small])
        wait(lambda: w.editable)
        cold = perf_counter()
        w.import_paths(scenarios)
        wait(lambda: w.scan_token is None and len(w.entries) == 4)
        scan_seconds = perf_counter()-cold
        for source in scenarios:
            baseline = five.sha(source)
            i = next(j for j,e in enumerate(w.entries) if e.path == source)
            idle_before = stats(w)
            state = {"last": perf_counter(), "phase": "preview"}
            gaps = {"preview": [], "export": []}
            tick = QTimer(interval=10, timerType=Qt.TimerType.PreciseTimer)

            def beat():
                now = perf_counter()
                gaps[state["phase"]].append((now-state["last"])*1000)
                state["last"] = now

            tick.timeout.connect(beat)
            tick.start()
            start = perf_counter()
            e = select(w, i)
            first = (perf_counter()-start)*1000
            tick.stop()
            decode_token = w.decode_token
            select(w, 0)
            start = perf_counter()
            select(w, i)
            cached = (perf_counter()-start)*1000
            assert not decode_token and not w.decode_token
            c = w.canvas
            p = c.mapFromScene(c.crop_scene_rect.bottomRight())
            five.drag(c, p, QPoint(-46, -36))
            drags, masks = [], []
            for j in range(80):
                p = c.mapFromScene(c.crop_scene_rect.center())
                start = perf_counter()
                five.drag(c, p, QPoint((-1 if j % 2 else 1)*4, 0))
                c.viewport().repaint()
                drags.append((perf_counter()-start)*1000)
                start = perf_counter()
                w.opacity.setValue((j*7) % 91)
                c.viewport().repaint()
                masks.append((perf_counter()-start)*1000)
            assert not w.decode_token and w.displayed == e.key
            state.update(last=perf_counter(), phase="export")
            tick.start()
            start = perf_counter()
            assert w.confirm_save()
            max_running = 0
            while w.queue.active:
                QApplication.processEvents()
                max_running = max(max_running, len(w.queue.running))
                QTest.qWait(4)
            export = (perf_counter()-start)*1000
            tick.stop()
            assert e.output and baseline == five.sha(source)
            for file in (source, e.output):
                exclusive_read(file)
            rows.append(dict(source=source.name, pixels=e.size, cold_preview_ms=round(first, 2),
                             cache_preview_ms=round(cached, 2), drag=timing(drags), opacity=timing(masks),
                             preview_event_loop=dict(ticks=len(gaps["preview"]), max_ms=max(gaps["preview"],default=0)),
                             export_event_loop=dict(ticks=len(gaps["export"]), max_ms=max(gaps["export"],default=0)),
                             native_export_ms=round(export, 2), max_parallel=max_running,
                             source_sha256_unchanged=True, output_bytes=e.output.stat().st_size,
                             before=idle_before, after=stats(w)))
            print(rows[-1], flush=True)
            five.write(target, dict(platform=app.platformName(), dpr=w.devicePixelRatioF(), scan_seconds=scan_seconds, results=rows))
        close(w)


def batch(app, groups):
    four.WORK = WORK
    target = SAMPLES / "batch-performance.json"
    rows = json.loads(target.read_text("utf-8")) if target.exists() else {}
    for name in groups:
        rows[name] = four.benchmark(name)
        five.write(target, rows)
        print(name, rows[name], flush=True)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("native", "stability", "raw", "dpi", "batch", "interaction", "reopen"))
    parser.add_argument("--tag", default="actual")
    parser.add_argument("--project", type=Path)
    parser.add_argument("--expected", type=Path)
    parser.add_argument("--groups", nargs="+", default=["A", "B", "C", "D", "E"])
    parser.add_argument("--seconds", default=3600, type=int)
    args = parser.parse_args()
    for directory in (WORK, SAMPLES, SHOTS):
        directory.mkdir(parents=True, exist_ok=True)
    if args.mode == "raw":
        five.SAMPLES, five.WORK = SAMPLES, WORK
        # Share fixture definitions, not actual Windows file handles with the soak process.
        with TemporaryDirectory(dir=WORK, prefix="raw-fixtures-") as directory:
            replica = Path(directory)
            sample_index = FIXTURES / "public-samples.json"
            copyfile(sample_index, replica / sample_index.name)
            for item in json.loads(sample_index.read_text("utf-8")):
                source = FIXTURES / item["file"]
                if source.is_file():
                    copyfile(source, replica / source.name)
            five.benchmark(replica)
    else:
        app = QApplication([])
        assert app.platformName() == "windows"
        if args.mode == "native":
            native(app)
        elif args.mode == "reopen":
            if not args.project or not args.expected:
                parser.error("reopen requires --project and --expected")
            reopen(app, args.project, args.expected)
        elif args.mode == "stability":
            stable(app, args.seconds)
        elif args.mode == "dpi":
            dpi(app, args.tag)
        elif args.mode == "interaction":
            interaction(app)
        else:
            batch(app, args.groups)


if __name__ == "__main__":
    main()

