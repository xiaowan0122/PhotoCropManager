"""Optional offline package diagnostic. Requires external fixtures; none are shipped."""
from dataclasses import replace
from hashlib import file_digest, sha256
import json
from pathlib import Path
import sys
from time import perf_counter, sleep
import traceback

import numpy as np
from PIL import Image, ImageOps, JpegImagePlugin
import tifffile
from PySide6.QtCore import QBuffer, QEventLoop, QIODeviceBase

from .imaging.export_engine import ExportFormat, ExportMode, ExportOptions, ExportResult
from .imaging.raw_decoder import backend_version
from .imaging.size_presets import DEFAULT_PRESETS
from .projects.task_model import TaskStatus

NAMES = ("普通.jpg", "高清.jpeg", "方向.png", "普通.tiff", "高像素.arw", "手机.dng")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def wait(app, ready, timeout=75):
    deadline = perf_counter() + timeout
    while not ready():
        if perf_counter() > deadline:
            raise TimeoutError("Timed out waiting for the Windows Qt window or background work")
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 15)
        sleep(.008)
    app.processEvents()


def screenshot(widget, path):
    buffer = QBuffer()
    buffer.open(QIODeviceBase.OpenModeFlag.WriteOnly)
    if not widget.isVisible() or not widget.grab().save(buffer, "PNG"):
        raise RuntimeError(f"Unable to capture {path.name}")
    with path.open("xb") as stream:
        stream.write(buffer.data().data())


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def exercise(app, w, root):
    import rawpy
    from .imaging.color_manager import srgb_profile

    t0 = perf_counter()
    wait(app, lambda: w.windowHandle() and w.windowHandle().isExposed())
    require(app.platformName() == "windows", "This diagnostic requires native Windows Qt")
    raw_backend = backend_version()
    require(rawpy.libraw_version >= (0, 22, 3), "Unexpected LibRaw backend")
    src = root / "input"
    files = [src / name for name in NAMES]
    require(all(f.is_file() and f.resolve().parent == src.resolve() for f in files), "Packaged diagnostics require the external fixture set")
    before = {f: digest(f) for f in files}
    out = root / "outputs"
    out.mkdir()
    images = root / "screenshots"
    images.mkdir()
    existing = out / "保留文件.jpg"
    with existing.open("xb") as stream:
        stream.write(b"fixture for file safety")
    existing_hash = digest(existing)
    w.destination = out
    screenshot(w, images / "startup.png")

    t = perf_counter()
    w.import_paths([files[0]])
    wait(app, lambda: len(w.entries) == 1 and w.editable is not None)
    timings = {"jpeg_preview_s": perf_counter() - t}
    w.import_paths(files[1:3])
    wait(app, lambda: len(w.entries) == 3)
    w.import_paths([src])
    wait(app, lambda: len(w.entries) == len(files))

    by_name = {e.path.name: e for e in w.entries}

    def select(name):
        expected = by_name[name]
        w.select(w.entries.index(expected))
        wait(app, lambda: w.editable is expected and w.displayed == expected.key)
        return expected

    w.change_preset(DEFAULT_PRESETS[1])
    w.center()
    w.opacity.setValue(47)
    for mode in ("original", "result", "edit"):
        w.canvas.set_mode(mode)
    screenshot(w, images / "crop-preview.png")
    w.mode_button.click()
    require(w.professional, "Professional mode failed")
    t = perf_counter()
    select(files[1].name)
    timings["large_jpeg_preview_s"] = perf_counter() - t
    t = perf_counter()
    arw = select(files[4].name)
    timings["arw_preview_s"] = perf_counter() - t
    require(arw.info.raw and arw.info.width > 9000, "Real ARW preview unavailable")
    w.raw_panel.setChecked(True)
    screenshot(w, images / "raw-preview.png")
    dng = select(files[5].name)
    require(dng.info.raw and dng.info.raw.model, "Real DNG preview unavailable")

    for e, preset in zip(w.entries, (DEFAULT_PRESETS[i % 3] for i in range(len(w.entries)))):
        w.apply_batch([e], preset=preset, center=True, include_protected=False, options={})
    specs = [(by_name[files[0].name], ExportFormat.PNG, 8),
             (by_name[files[1].name], ExportFormat.JPEG, 8),
             (by_name[files[2].name], ExportFormat.PNG, 8),
             (by_name[files[3].name], ExportFormat.PNG, 8),
             (arw, ExportFormat.JPEG, 8), (arw, ExportFormat.PNG, 8),
             (dng, ExportFormat.TIFF, 16)]
    jobs = []
    for e, fmt, depth in specs:
        opts = ExportOptions(format=fmt, mode=ExportMode.ORIGINAL, dpi=300, jpeg_quality=94)
        job = w.make_job(e, out, opts)
        if job.edit.raw:
            job = replace(job, edit=replace(job.edit, raw=replace(job.edit.raw, depth=depth)))
        jobs.append((job, e.size))
    later = jobs.pop(5)  # The queue deduplicates a photo revision while it is pending.
    w.show_batch()
    w.pause_queue()
    require(w.submit_jobs(jobs), "Cannot submit diagnostic export")
    wait(app, lambda: not w.pending_checkpoint)
    screenshot(w, images / "batch-paused.png")
    require(set(out.iterdir()) == {existing}, "Unexpected output while paused")
    runner = w.queue.runner
    failed_id = jobs[0][0].task_id

    def inject(job):
        if job.task_id == failed_id:
            return ExportResult(error_code="permission", error_message="Package diagnostic only")
        return runner(job)

    w.queue.runner = inject
    t = perf_counter()
    w.resume_queue()
    wait(app, lambda: not w.queue.active, 180)
    require(any(task.status == TaskStatus.FAILED for task in w.queue.tasks), "Failure was not reported")
    w.queue.runner = runner
    w.batch.table.selectAll()
    w.retry_queue()
    wait(app, lambda: not w.queue.active)
    timings["batch_including_retry_s"] = perf_counter() - t
    t = perf_counter()
    require(w.submit_jobs([later]), "Cannot queue the second format for the ARW")
    wait(app, lambda: not w.queue.active, 120)
    timings["arw_png_s"] = perf_counter() - t
    jobs.insert(5, later)
    tasks = {task.job.task_id: task for task in w.queue.tasks}
    require(len(tasks) == len(jobs) and all(task.status == TaskStatus.DONE for task in tasks.values()),
            "Packaged exports failed: " + str([(str(x.status), x.error) for x in tasks.values()]))
    screenshot(w, images / "batch-complete.png")
    output_rows = []
    for (job, _), (entry, fmt, depth) in zip(jobs, specs):
        task = tasks[job.task_id]
        val = task.output
        crop = job.pixels
        dims = (crop.right - crop.left, crop.bottom - crop.top)
        if depth == 16:
            with tifffile.TiffFile(val) as tif:
                page = tif.pages[0]
                pixels = page.asarray()
                require(pixels.dtype == np.uint16 and pixels.shape == (dims[1], dims[0], 3)
                        and np.any(pixels % 257) and page.tags[34675].value == srgb_profile(), "16-bit TIFF or ICC mismatch")
                pixel_hash = sha256(pixels.tobytes()).hexdigest()
                icc = page.tags[34675].value
        else:
            with Image.open(val) as im:
                require(im.size == dims and im.getexif().get(274, 1) == 1, "Export geometry/orientation mismatch")
                if fmt == ExportFormat.PNG and not entry.info.raw:
                    with Image.open(entry.path) as source:
                        with ImageOps.exif_transpose(source).crop(crop.box).convert(im.mode) as expected:
                            require(im.tobytes() == expected.tobytes(), "PNG crop disagrees with oriented source pixels")
                if entry.info.raw:
                    require(im.info.get("icc_profile") == srgb_profile(), "RAW ICC is missing or different")
                pixel_hash = sha256(im.tobytes()).hexdigest()
                icc = im.info.get("icc_profile", b"")
                sampling = JpegImagePlugin.get_sampling(im) if fmt == ExportFormat.JPEG else None
        output_rows.append(dict(source=entry.path.name, output=val.name, crop=crop.box, size=dims,
                                format=fmt.value, depth=depth, pixel_sha256=pixel_hash, sha256=digest(val),
                                icc_sha256=sha256(icc).hexdigest(),
                                jpeg_sampling=sampling if fmt == ExportFormat.JPEG else None))
    w.show_crop()
    select(dng.path.name)
    screenshot(w, images / "tiff16-export.png")
    for theme in w.manager.builtins:
        w.manager.apply(theme)
        app.processEvents()
    theme = replace(w.manager.applied, name="验收三色主题", background_mode="gradient_three",
                    start_color="#18243F", middle_color="#265A6B", end_color="#573762")
    custom = w.manager.save(theme, new=True)
    w.manager.apply(custom)
    editor = w.open_editor()
    wait(app, editor.isVisible)
    screenshot(editor, images / "theme-editor.png")
    editor.reject()
    settings = w.open_settings()
    wait(app, settings.isVisible)
    screenshot(settings, images / "settings.png")
    settings.fields["quality"].setValue(91)
    settings.apply()
    about = w.open_settings(True)
    wait(app, about.isVisible)
    screenshot(about, images / "about.png")
    about.reject()
    project = root / "验证项目.cropjob"
    w.project.file = project
    require(w.save_formal(), "Unable to save diagnostic project")
    wait(app, lambda: project.is_file() and not w.jobs.tasks and not w.pending_checkpoint)
    require(w.open_project(project), "Unable to reopen diagnostic project")
    wait(app, lambda: len(w.entries) == len(files) and not w.changing_project and not w.jobs.tasks)
    require(all(task.status == TaskStatus.DONE for task in w.queue.tasks), "Reopen changed task state")
    require([digest(out / row["output"]) for row in output_rows] == [row["sha256"] for row in output_rows],
            "Reopen changed output")
    require({f: digest(f) for f in files} == before and digest(existing) == existing_hash, "Source or prior output was modified")
    return dict(version=app.applicationVersion(), frozen=bool(getattr(sys, "frozen", False)),
                backend=raw_backend, exe=str(sys.executable), elapsed_s=perf_counter()-t0,
                timings=timings, outputs=output_rows, hashes_unchanged=True, theme=custom.id,
                reopened_project=True, project=project.name)


def restart(app, w, root):
    evidence = json.loads((root / "package-result.json").read_text(encoding="utf-8"))
    wait(app, lambda: w.windowHandle() and w.windowHandle().isExposed())
    require(w.manager.applied.id == evidence["theme"] and w.prefs["quality"] == 91,
            "Custom theme or settings did not survive a fresh process")
    require(w.open_project(root / evidence["project"]), "Project did not open after restart")
    wait(app, lambda: len(w.entries) == len(NAMES) and not w.changing_project and not w.jobs.tasks)
    require(len(w.queue.tasks) == len(evidence["outputs"]) and
            not w.queue.active and all(task.status == TaskStatus.DONE for task in w.queue.tasks),
            "Finished jobs unexpectedly resumed")
    for row in evidence["outputs"]:
        require(digest(root / "outputs" / row["output"]) == row["sha256"], "Output changed after restart")
    return dict(fresh_process=True, theme=True, configuration=True, restored_project=True,
                unchanged_outputs=True, queue_idle=True)


def validate(app, window, root, *, reopen=False):
    result = root / ("reopen-result.json" if reopen else "package-result.json")
    try:
        with result.open("x", encoding="utf-8") as log:
            try:
                payload = (restart if reopen else exercise)(app, window, root)
                success = True
            except Exception:
                payload = {"error": traceback.format_exc()}
                success = False
            json.dump(payload, log, indent=2, ensure_ascii=False)
        return 0 if success else 1
    except OSError:
        return 1
