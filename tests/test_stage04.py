"""Phase 4 safety, recovery, persistence and Qt workflows with isolated fixtures."""

from dataclasses import replace
import errno
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from photocropmanager.imaging.crop_engine import Orientation
from photocropmanager.imaging.export_engine import ExportFormat, ExportMode, ExportOptions
from photocropmanager.imaging.image_loader import read_metadata
from photocropmanager.imaging.size_presets import DEFAULT_PRESETS
from photocropmanager.projects.edit_session import ExportJob, PhotoEntry
from photocropmanager.projects.file_identity import FileStamp, SourceChanged
from photocropmanager.projects.project_store import (Project, inspect_relocation, load_project, relocate,
                                                     report_rows, save_project, save_report)
from photocropmanager.projects.recovery import run_with_receipt
from photocropmanager.projects.task_model import Task, TaskStatus as S
from photocropmanager.themes.theme_manager import ThemeManager
from photocropmanager.ui import main_window, stage4
from photocropmanager.ui.main_window import MainWindow
from photocropmanager.workers.batch_preflight import preflight
from photocropmanager.workers.export_queue import ExportQueue
from photocropmanager.workers.image_cache import DiskThumbnails
from photocropmanager.workers.photo_jobs import PhotoJobs, decode, run_export, scan_paths


def wait(test, timeout=12):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if test():
            return
        QApplication.processEvents()
        sleep(0.006)
    assert test(), "Qt 后台任务未在预期时间内完成"


def image(path, size=(480, 320), mode="RGB"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with Image.new(mode, size, (72, 89, 137)) as im:
        im.save(path)
    return path


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def assets(tmp_path):
    a = image(tmp_path / "素材 一" / "鸟.png", (620, 400))
    b = image(tmp_path / "素材 二" / "子目录" / "猫.JPG", (450, 670))
    c = image(tmp_path / "素材 二" / "花.TIFF", (400, 400))
    out = tmp_path / "输出"
    out.mkdir()
    return a, b, c, out


@pytest.fixture
def win(app, tmp_path):
    w = MainWindow(ThemeManager(tmp_path / "配置"))
    w.ask = lambda *a: True
    w.close_choice = lambda: "save"
    w.show()
    yield w
    w.ask = lambda *a: True
    w.close()
    wait(lambda: not w.isVisible())
    QApplication.processEvents()


def project_for(source, out, count=1):
    project = Project()
    entry = PhotoEntry("stable", source, source.parent, read_metadata(source), stamp=FileStamp.read(source))
    entry.initialize(DEFAULT_PRESETS[0])
    entry.confirm()
    entry.edit = replace(entry.edit, options=ExportOptions(format=ExportFormat.PNG, mode=ExportMode.ORIGINAL))
    project.entries.append(entry)
    project.destination, project.current = out, entry.key
    for _ in range(count):
        job = ExportJob(entry.key, entry.revision, source, entry.root, out, entry.edit,
                        uuid4().hex, entry.stamp, entry.pixels, project.project_id)
        project.tasks.append(Task(job))
    return project, entry


def test_progressive_scan_multi_root_exclusion_and_dedup(assets):
    a, b, c, output = assets
    hidden = image(output / "hidden.png")
    cache = output.parent / "缓存"
    image(cache / "cache.png")
    bad = a.parent / "broken.png"
    bad.write_bytes(b"broken")
    (a.parent / "raw.dng").write_bytes(b"unimplemented")
    (a.parent / "notes.txt").write_text("not a photo")
    image(a.parent / ".photocrop-fake.tmp.png")
    batches = []
    counts, _ = scan_paths([a.parent, c.parent, output, cache, a], output, True, Event(),
                           lambda batch, progress: batches.extend(batch), (cache,))
    assert {r.path for r in batches} == {a, b, c, bad, a.parent / "raw.dng"}
    assert counts["repeated"] == 1 and counts["unreadable"] == 1 and counts["unsupported"] == 2
    assert hidden not in {r.path for r in batches}
    files, _ = scan_paths([c.parent], recursive=False)
    assert [r.path for r in files] == [c]


def test_scanner_cancellation_at_first_batch(tmp_path):
    src = tmp_path / "source"
    base = image(src / "000.png", (8, 8))
    for n in range(1, 202):
        (src / f"{n:03}.png").write_bytes(base.read_bytes())
    stop, seen = Event(), []
    def progress(batch, counters):
        seen.extend(batch)
        stop.set()
    counts, _ = scan_paths([src], stop=stop, emit=progress)
    assert len(seen) == counts["scanned"] == 96


def test_directory_link_is_not_scanned(tmp_path):
    real = tmp_path / "real"
    item = image(real / "a.png")
    linked = real / "循环"
    if os.name == "nt":
        process = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(linked), str(real)],
                                 capture_output=True)
        if process.returncode:
            pytest.skip("主机不允许建立 NTFS 目录联接")
    else:
        linked.symlink_to(real, target_is_directory=True)
    try:
        records, _ = scan_paths([real, linked])
        assert [record.path for record in records] == [item]
    finally:
        if os.name == "nt":
            linked.rmdir()
        else:
            linked.unlink()


def test_disk_cache_hit_invalidation_budget_and_clear(app, assets, tmp_path):
    a, b, _, out = assets
    disk = DiskThumbnails(tmp_path / "cache", 1024**2)
    calls = []
    def load(path, edge, **kw):
        calls.append(path)
        return decode(path, edge, **kw)
    first = FileStamp.read(a)
    for _ in range(2):
        assert disk.load(a, first, 1, 256, load).width() == 256
    assert calls == [a] and disk.bytes > 0
    (tmp_path / "cache" / "unowned.png").write_bytes(b"keep")
    image(a, (500, 500))
    with pytest.raises(SourceChanged):
        disk.load(a, first, 1, 256, load)
    assert disk.load(a, FileStamp.read(a), 1, 256, load).height() == 256
    disk.load(b, FileStamp.read(b), 1, 256, load)
    old = disk.bytes
    assert disk.trim(old - 1) < old and len(disk.index) == 2
    assert disk.clear() == 0 and (tmp_path / "cache" / "unowned.png").read_bytes() == b"keep"
    assert a.is_file() and b.is_file() and out.exists()


def test_virtual_table_search_filter_multiselect_and_identity(win, assets):
    a, b, c, _ = assets
    win.import_paths([a.parent, c.parent])
    wait(lambda: win.scan_token is None)
    win.show_batch()
    pane = win.batch
    pane.table.selectAll()
    assert len(pane.selected()) == 3
    pane.invert()
    assert not pane.selected()
    pane.search.setText("猫")
    assert pane.proxy.rowCount() == 1
    cat = pane.proxy.index(0, 0).data(Qt.ItemDataRole.UserRole)
    pane.types.setCurrentIndex(pane.types.findData(".png"))
    assert pane.proxy.rowCount() == 0
    pane.types.setCurrentIndex(0)
    pane.search.clear()
    pane.sort.setCurrentIndex(pane.sort.findData(4))
    pane.reverse.setChecked(True)
    assert cat in pane.filtered()
    win.open_batch_photo(cat)
    assert win.current.path == b and win.pages.currentWidget() == win.crop_page
    win.show_batch()
    assert pane.reverse.isChecked() and pane.sort.currentData() == 4


def test_fast_scroll_discards_stale_thumbs(win, tmp_path, monkeypatch):
    root = tmp_path / "100"
    for n in range(100):
        image(root / f"{n:03}.png", (32, 24))
    start, release = Event(), Event()
    base = win.disk_cache.load
    def blocking(*args):
        start.set()
        assert release.wait(5)
        return base(*args)
    monkeypatch.setattr(win.disk_cache, "load", blocking)
    win.show_batch()
    win.import_paths([root])
    try:
        wait(lambda: win.scan_token is None and start.is_set())
        initial = set(win.thumbnail_active.values())
        win.batch.table.scrollToBottom()
        wait(lambda: not any(k in win.thumbnail_keys() for k in initial))
    finally:
        release.set()
    wait(lambda: all(k in win.thumbnails for k in win.thumbnail_keys()))
    assert not initial.intersection(win.thumbnails)
    assert len(win.thumbnail_active) <= 2


def test_batch_protection_undo_and_crop_identity(win, assets):
    a, b, c, _ = assets
    win.import_paths([a, b, c])
    wait(lambda: win.scan_token is None)
    rows = list(win.prepare_entries(win.entries))
    manual, confirmed, untouched = rows
    manual.reframe(orientation=Orientation.PORTRAIT)
    confirmed.confirm()
    original = {e.key: e.edit for e in rows}
    assert win.apply_batch(rows, DEFAULT_PRESETS[1], None, True, {"format": ExportFormat.PNG}) == 1
    assert [e.edit == original[e.key] for e in rows] == [True, True, False]
    assert confirmed.confirmed == confirmed.revision
    win.batch_undo()
    assert all(e.edit == original[e.key] for e in rows)
    win.ask = lambda *_: False
    assert win.apply_batch(rows, DEFAULT_PRESETS[2], include_protected=True) == 0


def test_preflight_confirmed_only_and_low_resolution(assets):
    a, b, c, out = assets
    project, first = project_for(a, out)
    p, second = project_for(b, out)
    second.key, second.confirmed = "second", None
    first.edit = replace(first.edit, options=replace(first.edit.options, mode=ExportMode.PRINT))
    def records():
        return [(e.key, e.revision, e.path, e.root, e.stamp, e.size, e.pixels, e.edit,
                 e.confirmed == e.revision, e.read_error) for e in (first, second)]
    fake = out / "鸟_3inch.png"
    fake.write_bytes(b"existing")
    data = preflight(records(), out)
    assert data["eligible"] == [("stable", 0)] and data["low"] == {"stable"}
    assert data["counts"]["未确认"] == 1 and data["required"] > 0
    assert len(preflight(records(), out, True)["eligible"]) == 2
    assert fake.read_bytes() == b"existing"


def test_mixed_export_checkpoint_versions_theme_reports_and_hashes(win, assets, tmp_path, monkeypatch):
    a, b, c, out = assets
    source_hashes = [sha256(x.read_bytes()).digest() for x in (a, b, c)]
    initial = out / "已存在.png"
    initial.write_bytes(a.read_bytes())
    baseline = sha256(initial.read_bytes()).digest()
    win.import_paths([a, b, c])
    wait(lambda: win.scan_token is None)
    win.destination = out
    win.show_batch()
    win.batch.table.selectAll()
    for n, e in enumerate(win.entries):
        win.apply_batch([e], DEFAULT_PRESETS[n], None, True,
                        {"format": ExportFormat.PNG, "mode": ExportMode.ORIGINAL})
    win.batch_confirm(True)
    start, release = Event(), Event()
    old = main_window.run_export
    def blocked(job):
        start.set()
        assert release.wait(6)
        return old(job)
    monkeypatch.setattr(main_window, "run_export", blocked)
    monkeypatch.setattr(stage4, "summary_dialog", lambda *_: (True, False))
    win.batch_export()
    try:
        wait(start.is_set)
        assert win.pending_checkpoint is None
        assert (win.recovery_root / (win.project.project_id + ".cropjob")).is_file()
        entry = win.entries[0]
        submitted = entry.revision
        entry.reframe(orientation=Orientation.PORTRAIT)
        before = win.batch.snapshot()
        for theme in win.manager.builtins:
            win.manager.preview(theme)
        assert win.batch.snapshot() == before
    finally:
        release.set()
    wait(lambda: len(win.queue.tasks) == 3 and all(t.status == S.DONE for t in win.queue.tasks))
    assert len({t.job.edit.preset.id for t in win.queue.tasks}) == 3
    first = next(t for t in win.queue.tasks if t.job.key == entry.key)
    assert first.job.revision == submitted and entry.exported != entry.revision
    for t in win.queue.tasks:
        with Image.open(t.output) as result:
            assert result.size == (t.job.pixels.crop_width, t.job.pixels.crop_height)
    for ext in ("csv", "json"):
        target = tmp_path / ("结果." + ext)
        save_report(target, report_rows(win.queue.tasks))
        assert target.exists() and "输出" in target.read_text("utf-8-sig")
    assert [sha256(x.read_bytes()).digest() for x in (a, b, c)] == source_hashes
    assert sha256(initial.read_bytes()).digest() == baseline


def test_ui_formal_save_autosave_reopen_and_filters(win, assets, tmp_path, monkeypatch):
    a, b, _, out = assets
    win.import_paths([a, b])
    wait(lambda: win.scan_token is None and not win.jobs.tasks)
    win.batch.search.setText("鸟")
    win.select(1)
    wait(lambda: win.editable is win.entries[1])
    win.current.reframe(orientation=Orientation.LANDSCAPE)
    pixels, key = win.current.pixels, win.current.key
    win.mark_dirty()
    recovered = win.recovery_root / (win.project.project_id + ".cropjob")
    wait(lambda: recovered.exists() and not win.pending_checkpoint)
    formal = tmp_path / "项目.cropjob"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(formal), ""))
    assert win.save_formal()
    wait(lambda: formal.exists() and not win.jobs.tasks)
    win.recent_menu.actions()[0].trigger()
    assert win.changing_project
    wait(lambda: not win.changing_project and win.current is not None)
    assert win.current.key == key and win.current.pixels == pixels
    assert win.batch.search.text() == "鸟"


def test_project_valid_backup_and_missing_relink(tmp_path, assets):
    a, _, _, out = assets
    project, entry = project_for(a, out)
    path = tmp_path / "demo.cropjob"
    save_project(path, project.snapshot())
    project.name = "new"
    save_project(path, project.snapshot())
    path.write_text("{bad")
    relocated = a.with_name("moved.png")
    a.rename(relocated)
    restored, backup, clean = load_project(path, tmp_path / "recovery")
    r = restored.entries[0]
    assert backup and not clean and r.source_state == "源文件丢失" and r.pixels == entry.pixels
    observation = inspect_relocation(r, relocated)
    assert observation[3]
    relocate(r, observation)
    assert r.key == entry.key and r.pixels == entry.pixels and not r.source_state
    image(a, (444, 666))
    with pytest.raises(ValueError):
        relocate(r, inspect_relocation(r, a))
    relocate(r, inspect_relocation(r, a), accept_change=True)
    assert r.confirmed is None and r.revision > entry.revision


@pytest.mark.parametrize("phase", ["queued", "decode", "writing", "temporary", "committed"])
def test_hard_exit_window_around_publish(tmp_path, assets, phase):
    a, _, _, out = assets
    project, entry = project_for(a, out)
    checkpoint = tmp_path / "project.cropjob"
    recovery = tmp_path / "recovery"
    project.tasks[0].status = S.WAITING if phase == "queued" else S.RUNNING
    save_project(checkpoint, project.snapshot())
    code = """
import os, sys
from pathlib import Path
from threading import Event
from PIL import Image
from photocropmanager.imaging.safety_manager import TemporaryOutput
from photocropmanager.projects.project_store import load_project
from photocropmanager.projects.recovery import run_with_receipt
from photocropmanager.workers.photo_jobs import run_export
p, root, phase = sys.argv[1:]
job = load_project(p)[0].tasks[0].job
if phase == 'queued':
    os._exit(28)
if phase == 'decode':
    from PIL import PngImagePlugin
    original_png_load = PngImagePlugin.PngImageFile.load
    def png_then_exit(self, *args, **kwargs):
        original_png_load(self, *args, **kwargs)
        os._exit(28)
    PngImagePlugin.PngImageFile.load = png_then_exit
    def jpeg_then_exit(self, *args, **kwargs):
        jpeg_load(self, *args, **kwargs)
        os._exit(28)
    from PIL import JpegImagePlugin
    jpeg_load = JpegImagePlugin.JpegImageFile.load
    JpegImagePlugin.JpegImageFile.load = jpeg_then_exit
original = TemporaryOutput.publish
def crash(self, name, callback=None):
    if phase == 'committed':
        original(self, name, callback)
    os._exit(28)
TemporaryOutput.publish = crash
if phase == 'writing':
    def cut(self, stream, **kwargs):
        stream.write(b'partial output')
        stream.flush()
        os._exit(28)
    Image.Image.save = cut
run_with_receipt(job, Path(root), Event(), run_export)
"""
    proc = subprocess.run([sys.executable, "-c", code, str(checkpoint), str(recovery), phase], capture_output=True)
    assert proc.returncode == 28, proc.stderr
    result, _, _ = load_project(checkpoint, recovery)
    task = result.tasks[0]
    assert not list(out.glob(".photocrop-*"))
    if phase == "committed":
        assert task.status == S.DONE and task.output.is_file() and task.details["recovered"]
        assert len(list(out.glob("*.png"))) == 1
        assert result.entries[0].exported == entry.revision
    else:
        assert task.status == S.RECOVERY and task.output is None and not list(out.iterdir())


def test_ambiguous_output_does_not_resume(tmp_path, assets, app):
    a, _, _, out = assets
    project, entry = project_for(a, out)
    task = project.tasks[0]
    result = run_with_receipt(task.job, tmp_path / "recovery", Event(), run_export)
    assert result.success
    result.output_path.write_bytes(b"changed by another program")
    checkpoint = tmp_path / "test.cropjob"
    save_project(checkpoint, project.snapshot())
    loaded, _, _ = load_project(checkpoint, tmp_path / "recovery")
    item = loaded.tasks[0]
    assert item.status == S.RECOVERY and item.category == "ambiguous"
    jobs = PhotoJobs()
    q = ExportQueue(jobs, tmp_path / "recovery", run_export)
    q.load(loaded.tasks)
    q.resume()
    assert not q.active


@pytest.mark.parametrize(("code", "exception"), [("permission", PermissionError(errno.EACCES, "denied")),
                                                 ("disk_full", OSError(errno.ENOSPC, "space"))])
def test_output_error_categories_and_safe_retry(tmp_path, assets, monkeypatch, code, exception, app):
    from photocropmanager.imaging import export_engine
    a, _, _, out = assets
    project, entry = project_for(a, out)
    job = project.tasks[0].job
    q = ExportQueue(PhotoJobs(), tmp_path / "recovery", run_export)
    q.add([(job, entry.size)])
    with monkeypatch.context() as ctx:
        def stop(*a, **kw):
            raise exception
        ctx.setattr(export_engine, "_write", stop)
        q.dispatch()
        wait(lambda: not q.active)
    task = q.tasks[0]
    assert task.status == S.FAILED and task.category == code and not list(out.iterdir())
    assert q.retry({"stable"}) == 1
    if code == "disk_full":
        assert q.state == "已暂停"
        q.resume()
    else:
        q.dispatch()
    wait(lambda: not q.active)
    assert task.status == S.DONE and task.output.exists()


def test_queue_pause_continue_and_cooperative_cancel(tmp_path, assets, app):
    a, b, c, out = assets
    projects = [project_for(p, out) for p in (a, b, c)]
    start, release = Event(), Event()
    def runner(job):
        start.set()
        assert release.wait(5)
        return run_export(job)
    q = ExportQueue(PhotoJobs(), tmp_path / "recovery", runner)
    q.concurrency = 1
    q.add([(replace(project.tasks[0].job, key=str(i)), entry.size)
           for i, (project, entry) in enumerate(projects)])
    q.dispatch()
    try:
        wait(start.is_set)
        q.pause()
        assert q.state == "正在暂停" and [t.status for t in q.tasks] == [S.RUNNING, S.WAITING, S.WAITING]
    finally:
        release.set()
    wait(lambda: q.state == "已暂停")
    assert q.tasks[0].status == S.DONE
    release.clear()
    start.clear()
    q.resume()
    try:
        wait(start.is_set)
        q.cancel()
        assert q.state == "正在取消"
        assert q.tasks[1].status == S.RUNNING and q.tasks[2].status == S.CANCELED
    finally:
        release.set()
    wait(lambda: not q.active)
    assert [t.status for t in q.tasks] == [S.DONE, S.CANCELED, S.CANCELED]
    assert len(list(out.iterdir())) == 1


@pytest.mark.parametrize("missing", [False, True])
def test_source_validated_again_when_export_starts(assets, tmp_path, missing, app):
    a, _, _, out = assets
    project, entry = project_for(a, out)
    q = ExportQueue(PhotoJobs(), tmp_path / "recovery", run_export)
    job = project.tasks[0].job
    q.add([(job, entry.size)])
    if missing:
        a.unlink()
    else:
        image(a, (500, 500))
    q.dispatch()
    wait(lambda: not q.active)
    task = q.tasks[0]
    assert task.status == S.RECOVERY and task.category == ("source_missing" if missing else "source_changed")
    assert not list(out.iterdir())


    
def test_selective_cancel_and_same_name_concurrent_export(tmp_path, app):
    a = image(tmp_path / "input-1" / "same.png")
    b = image(tmp_path / "input-2" / "same.png")
    c = image(tmp_path / "input-3" / "another.png")
    out = tmp_path / "output"
    out.mkdir()
    original = out / "same_3inch.png"
    original.write_bytes(b"keep exact bytes")
    before = {p: sha256(p.read_bytes()).digest() for p in (a, b, c, original)}
    projects = [project_for(p, out) for p in (a, b, c)]
    q = ExportQueue(PhotoJobs(), tmp_path / "recovery", run_export)
    q.add([(replace(project.tasks[0].job, key=str(i)), e.size) for i, (project, e) in enumerate(projects)])
    q.cancel({q.tasks[-1].job.task_id})
    q.dispatch()
    wait(lambda: not q.active)
    first, second, canceled = q.tasks
    assert [t.status for t in q.tasks] == [S.DONE, S.DONE, S.CANCELED]
    assert first.output != second.output and {first.output, second.output} == set(out.glob("same_3inch_*.png"))
    assert before == {p: sha256(p.read_bytes()).digest() for p in before}


def test_temporary_file_busy_uses_bounded_automatic_retry(assets, tmp_path, monkeypatch, app):
    from photocropmanager.imaging import export_engine
    a, _, _, out = assets
    project, e = project_for(a, out)
    q = ExportQueue(PhotoJobs(), tmp_path / "recovery", run_export)
    actual = export_engine._write
    attempts = []
    def busy(*args, **kw):
        attempts.append(monotonic())
        if len(attempts) < 3:
            raise OSError(errno.EBUSY, "simulated sharing violation")
        return actual(*args, **kw)
    monkeypatch.setattr(export_engine, "_write", busy)
    q.add([(project.tasks[0].job, e.size)])
    q.dispatch()
    wait(lambda: not q.active)
    assert len(attempts) == 3 and attempts[-1] - attempts[0] >= 1.4
    assert q.tasks[0].status == S.DONE and len(list(out.iterdir())) == 1


def test_close_while_running_preserves_pending_tasks(win, assets, monkeypatch):
    a, b, _, out = assets
    win.import_paths([a, b])
    wait(lambda: win.scan_token is None)
    win.destination = out
    win.queue.concurrency = 1
    start, release = Event(), Event()
    actual = main_window.run_export
    def hold(job):
        start.set()
        assert release.wait(7)
        return actual(job)
    monkeypatch.setattr(main_window, "run_export", hold)
    entries = list(win.prepare_entries(win.entries))
    for e in entries:
        e.confirm()
    assert win.submit_jobs([(win.make_job(e, out, e.edit.options), e.size) for e in entries])
    try:
        wait(start.is_set)
        win.close()
        assert win.isVisible() and win.closing and win.queue.paused
    finally:
        release.set()
    wait(lambda: not win.isVisible())
    path = win.recovery_root / (win.project.project_id + ".cropjob")
    loaded, _, _ = load_project(path, win.recovery_root)
    assert [t.status for t in loaded.tasks] == [S.DONE, S.RECOVERY]
    assert len(list(out.iterdir())) == 1


@pytest.mark.parametrize("keep_path", (True, False))
def test_saved_output_replaced_after_success_requires_confirmation(assets, tmp_path, keep_path):
    a, _, _, out = assets
    project, e = project_for(a, out)
    t = project.tasks[0]
    result = run_with_receipt(t.job, tmp_path / "recovery", Event(), run_export)
    assert result.success
    t.complete(S.DONE, output=result.output_path)
    e.exported, e.output = e.revision, t.output
    formal = tmp_path / "p.cropjob"
    save_project(formal, project.snapshot())
    if keep_path:
        t.output.write_bytes(b"replacement")
    else:
        t.output.unlink()
    loaded, _, _ = load_project(formal, tmp_path / "recovery")
    assert loaded.tasks[0].status == S.RECOVERY and loaded.tasks[0].category == "ambiguous"
    assert loaded.entries[0].exported is None
    if keep_path:
        assert t.output.read_bytes() == b"replacement"
    else:
        assert not t.output.exists()


def test_viewport_source_change_invalidates_thumbnail_and_editability(win, assets):
    a, _, _, _ = assets
    win.import_paths([a])
    wait(lambda: win.editable and bool(win.thumbnails))
    orig = win.current.pixels
    image(a, (510, 360))
    win.watch_sources()
    wait(lambda: not win.source_watch_token and bool(win.current.source_state))
    assert win.current.source_state == "源文件发生变化"
    assert win.editable is None and not win.thumbnails and win.current.pixels == orig


def test_refresh_updates_changed_photos_and_preserves_unmodified_confirmation(win, assets):
    a, b, c, out = assets
    win.import_paths([a.parent, b.parent.parent])
    wait(lambda: win.scan_token is None and win.editable)
    stable = win.current
    stable.confirm()
    old_stamp = win.entries[1].stamp
    image(b, (380, 180))
    c.unlink()
    added = image(a.parent / "新照片.png")
    backup = image(a.parent / ".photocrop-originals-fixture" / "旧照片.png")
    win.destination = a.parent
    win.refresh_button.click()
    wait(lambda: win.library_token is None)
    assert win.current is stable and stable.confirmed == stable.revision
    assert {e.path for e in win.entries} == {a, b, added}
    assert win.entries[1].info.original_size == (380, 180)
    assert win.entries[1].stamp != old_stamp and win.entries[1].confirmed is None
    assert backup.is_file()
    target = out / "刷新.cropjob"
    save_project(target, win.snapshot())
    assert load_project(target)[0].folder_roots == [a.parent, b.parent.parent]


def test_actual_selected_rows_match_checkboxes_and_state_filter(win, assets):
    from photocropmanager.ui.batch_manager import CHECK_COLUMN
    a, b, c, _ = assets
    win.import_paths([a, b, c])
    wait(lambda: win.scan_token is None and win.editable)
    first = win.current
    first.confirm()
    win._row_updated(first)
    win.show_batch()
    pane = win.batch
    pane.scope.setCurrentIndex(pane.scope.findData("confirmed"))
    assert pane.proxy.rowCount() == 1 and win.batch_scope() == [first]
    pane.scope.setCurrentIndex(pane.scope.findData("unconfirmed"))
    assert pane.proxy.rowCount() == 2
    pane.scope.setCurrentIndex(pane.scope.findData("filtered"))
    assert pane.proxy.rowCount() == 3
    col = pane.proxy.index(0, CHECK_COLUMN)
    cell = pane.proxy.index(0, 1)
    table = pane.table
    QApplication.processEvents()
    assert table.horizontalHeader().visualIndex(CHECK_COLUMN) == 0
    assert col.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualRect(cell).center())
    assert col.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualRect(col).center())
    assert col.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualRect(col).center())
    assert pane.selected() == {first.key}


def test_replace_dialog_only_changes_checked_confirmed_photo_and_backs_it_up(win, assets):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialogButtonBox, QListWidget
    a, b, c, _ = assets
    originals = {p: p.read_bytes() for p in (a, b, c)}
    win.import_paths([a, b, c])
    wait(lambda: win.scan_token is None and win.editable)
    for entry in win.prepare_entries(win.entries[:2]):
        entry.confirm()
    def choose_one():
        dialog = QApplication.activeModalWidget()
        choices = dialog.findChild(QListWidget)
        assert choices.count() == 2
        choices.item(1).setCheckState(Qt.CheckState.Unchecked)
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
    QTimer.singleShot(50, choose_one)
    win.replace_button.click()
    wait(lambda: win.library_token is None and win.editable)
    backups = list(a.parent.glob(".photocrop-originals-*/*"))
    assert len(backups) == 1 and backups[0].read_bytes() == originals[a]
    assert a.read_bytes() != originals[a]
    assert b.read_bytes() == originals[b] and c.read_bytes() == originals[c]
    assert win.current.stamp == FileStamp.read(a) and win.current.confirmed is None
    win.refresh_library()
    wait(lambda: win.library_token is None)
    assert len(win.entries) == 3


def test_delete_photo_routes_to_recycle_bin_and_syncs_lists(win, assets, monkeypatch):
    from photocropmanager.ui import library_actions
    a, b, _, _ = assets
    win.import_paths([a, b])
    wait(lambda: win.scan_token is None and win.editable)
    seen = []
    def trash(path, stamp):
        stamp.check(path)
        seen.append(path)
        return path, None
    monkeypatch.setattr(library_actions, "trash_photo", trash)
    win.delete_photo(win.current)
    wait(lambda: win.library_token is None)
    assert seen == [a] and a.is_file()
    assert [e.path for e in win.entries] == [b]
    assert win.photo_list.count() == win.filmstrip.count() == win.batch.model.rowCount() == 1


def test_discard_and_exit_drops_own_autosave_but_preserves_formal_project(win, assets):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox
    a, _, _, out = assets
    win.import_paths([a])
    wait(lambda: win.editable)
    win.confirm()
    project = out / "已保存.cropjob"
    save_project(project, win.snapshot())
    original = project.read_bytes()
    win.project.file = project
    win.checkpoint()
    wait(lambda: win.pending_checkpoint is None)
    recovery = win.recovery_root / (win.project.project_id + ".cropjob")
    assert recovery.is_file()
    win.confirm()
    del win.close_choice
    def discard():
        dialog = QApplication.activeModalWidget()
        next(button for button in dialog.buttons() if button.text() == "不保存并退出").click()
    QTimer.singleShot(50, discard)
    win.close()
    wait(lambda: not win.isVisible())
    assert not recovery.exists() and project.read_bytes() == original and a.is_file()


def test_selection_queue_97_current_tasks_excludes_17_past_failures(win, assets, monkeypatch):
    a, _, _, output = assets
    info = read_metadata(a)
    entries = [PhotoEntry(uuid4().hex, a.with_name(f"photo-{i:02d}.png"), a.parent, info)
               for i in range(97)]
    for entry in entries:
        win.init_entry(entry)
    win.append_photos(entries)
    def task(entry, status, revision=None):
        job = win.make_job(entry, output, entry.edit.options)
        if revision is not None:
            job = replace(job, revision=revision)
        return Task(job, status, error="旧失败" if status == S.FAILED else "")
    history = [task(entry, S.FAILED, entry.revision - 1 if i < 8 else None)
               for i, entry in enumerate(entries[:17])]
    latest = [task(entry, S.DONE) for entry in entries]
    win.queue.load(history + latest)
    win.show_batch()
    pane = win.batch
    assert pane.task_model.rowCount() == 0
    pane.table.selectAll()
    assert pane.task_model.tasks == tuple(latest)
    assert pane.progress.format() == "97 / 97"
    assert "失败 0" in pane.queue_status.text()
    pane.table.clearSelection()
    pane.table.selectRow(50)
    assert pane.task_model.tasks == (latest[50],)
    pane.task_table.selectRow(0)
    assert win.selected_task_ids() == {latest[50].job.task_id}
    win.retry_queue()
    assert not win.queue.pending and all(t.status == S.FAILED for t in history)
    current_failure = task(entries[50], S.FAILED)
    win.queue.load(history + latest + [current_failure])
    win.paint_queue()
    assert pane.task_model.tasks == (current_failure,)
    assert "失败 1" in pane.queue_status.text()
    monkeypatch.setattr(win, "checkpoint", lambda **_: None)
    win.retry_queue()
    assert list(win.queue.pending) == [current_failure]
    assert all(t.status == S.FAILED for t in history)
    win.queue.cancel()
    win.formal_dirty = False
