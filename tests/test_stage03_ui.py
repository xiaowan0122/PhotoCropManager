"""Exercise production widgets with Qt events and compare real lossless outputs."""

from hashlib import sha256
import os
from threading import Event

import pytest
from PIL import Image, ImageOps
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QFileDialog, QLineEdit, QMessageBox

from photocropmanager.imaging.crop_engine import Corner, Orientation, plan_center_crop
from photocropmanager.imaging import export_engine
from photocropmanager.imaging.export_engine import ExportFormat, ExportMode
from photocropmanager.imaging.size_presets import DEFAULT_PRESETS, load_presets
from photocropmanager.themes.theme_manager import ThemeManager
from photocropmanager.ui import main_window
from scripts.stage02_fixtures import generate

LEFT, MIDDLE = Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton
MOD, KEY = Qt.KeyboardModifier, Qt.Key


def wait_for(predicate, timeout=7500):
    for _ in range(timeout // 10):
        result = predicate()
        if result:
            return result
        QTest.qWait(10)
    assert predicate(), "Qt 事件未在时限内完成"


def click(widget):
    QTest.mouseClick(widget, LEFT)


def change(combo, value):
    index = combo.findData(value)
    assert index >= 0, (combo.accessibleName(), value)
    combo.setCurrentIndex(index)


def open_photos(window, *paths):
    window.import_paths(paths)
    wait_for(lambda: window.editable)
    return window.editable


def point(canvas, x, y):
    return canvas.mapFromScene(QPointF(*canvas.mapping.source_to_preview(x, y)))


def drag(canvas, start, delta, button=LEFT):
    viewport = canvas.viewport()
    QTest.mousePress(viewport, button, pos=start)
    QTest.mouseMove(viewport, start + delta / 2, 1)
    QTest.mouseMove(viewport, start + delta, 1)
    QTest.mouseRelease(viewport, button, pos=start + delta)


def drag_center(window, dx, dy):
    center = window.canvas.mapFromScene(window.canvas.crop_scene_rect.center())
    drag(window.canvas, center, QPoint(dx, dy))


def trim(window, corner=Corner.BOTTOM_RIGHT, amount=42):
    canvas = window.canvas
    p = canvas.mapFromScene(canvas._corners(canvas.crop_scene_rect)[corner])
    sx = 1 if corner in (Corner.TOP_LEFT, Corner.BOTTOM_LEFT) else -1
    sy = 1 if corner in (Corner.TOP_LEFT, Corner.TOP_RIGHT) else -1
    drag(canvas, p, QPoint(sx * amount, sy * amount))


def png(window):
    change(window.format, ExportFormat.PNG)


def save(window):
    known = set(window.destination.glob("*.png"))
    click(window.save_button)
    assert window.export_token is not None
    wait_for(lambda: window.export_token is None)
    files = set(window.destination.glob("*.png")) - known
    assert len(files) == 1, window.message_label.text()
    return files.pop()


def equal_crop(source, output, box):
    with Image.open(source) as image, Image.open(output) as result:
        with ImageOps.exif_transpose(image) as oriented, oriented.crop(box) as expected:
            assert result.size == expected.size
            assert result.mode == expected.mode
            assert result.tobytes() == expected.tobytes()


def assert_preview(canvas, crop):
    box = canvas.crop_scene_rect
    source = canvas.mapping.scene_to_source
    assert source(box.left(), box.top()) == pytest.approx(crop.box[:2])
    assert source(box.right(), box.bottom()) == pytest.approx(crop.box[2:])


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    window = main_window.MainWindow(ThemeManager(tmp_path / "config"))
    # Preserve the stage 3 workflow while exercising controls now in professional mode.
    window.prefs = {**window.prefs, "next_photo": False}
    window.switch_release_mode()
    window.resize(1100, 710)
    window.show()
    window.activateWindow()
    QTest.qWait(20)
    yield window
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    window.close_choice = lambda: "save"
    wait_for(lambda: not window.jobs.tasks)
    window.close()
    QTest.qWait(10)


@pytest.fixture
def photos(tmp_path):
    src, out = tmp_path / "原始 照片", tmp_path / "输出 PNG"
    src.mkdir()
    out.mkdir()
    exif = Image.Exif()
    exif[274] = 6
    a = generate(src / "01 横向.PNG", (917, 515))
    b = generate(src / "02 旋转.JPEG", (752, 423), exif=exif, quality=96)
    return src, out, a, b


def test_file_dialog_folder_drop_and_dedup(window, photos, monkeypatch):
    directory, out, a, b = photos
    bad = directory / "03 坏.PNG"
    bad.write_bytes(b"this is not a png")
    raw = directory / "04 假 DNG.DNG"
    raw.write_bytes(a.read_bytes())
    extra = generate(directory / "05 tiff.TIF", (500, 600))
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a_: ([str(a), str(b)], ""))
    click(window.import_files_button)
    wait_for(lambda: window.editable and len(window.entries) == 2)
    assert window.editable.path == a
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(directory))
    click(window.import_folder_button)
    wait_for(lambda: len(window.entries) == 5)
    assert window.photo_count.toolTip().find("2 张重复") >= 0
    dragged_folder = out.parent / "拖入的文件夹"
    dragged_folder.mkdir()
    dropped_from_folder = generate(dragged_folder / "image.png", (302, 202))
    dropped_file = generate(out.parent / "单独拖入.jpg", (402, 302))
    alias = a.with_suffix(".png") if os.name == "nt" else a
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path)) for path in (alias, dragged_folder, dropped_file)])
    drag_event = QDragEnterEvent(QPoint(10, 10), Qt.DropAction.CopyAction, mime, LEFT, MOD.NoModifier)
    QApplication.sendEvent(window, drag_event)
    drop = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime, LEFT, MOD.NoModifier)
    QApplication.sendEvent(window, drop)
    assert drag_event.isAccepted() and drop.isAccepted()
    wait_for(lambda: window.scan_token is None)
    assert len(window.entries) == 7
    assert {entry.path for entry in window.entries[5:]} == {dropped_from_folder, dropped_file}
    assert "RAW" in next(t for t in window.entries if t.path == raw).read_error
    assert next(t for t in window.entries if t.path == bad).status == "失败"
    assert next(t for t in window.entries if t.path == extra).info.format == "TIFF"
    window.select(1)
    wait_for(lambda: window.editable and window.editable.path == b)
    assert window.current.info.original_size == (752, 423)
    assert window.current.size == (423, 752)
    assert window.current.pixels.crop_height > window.current.pixels.crop_width
    wait_for(lambda: len(window.thumbnails) >= 3)
    target = window.filmstrip.visualItemRect(window.filmstrip.item(0)).center()
    QTest.mouseClick(window.filmstrip.viewport(), LEFT, pos=target)
    assert window.current.path == a and window.photo_list.currentRow() == 0


@pytest.mark.parametrize("action", ["center", "left", "right", "top", "bottom", "tl", "tr", "bl", "br",
                                    "force_portrait", "force_landscape", "zoom", "window", "theme"])
def test_exact_gui_preview_and_export(window, photos, action):
    src, out, a, b = photos
    source = b if action == "force_landscape" else a
    if action == "zoom":
        source = generate(src / "预览双轴取整.png", (2201, 1237))
    entry = open_photos(window, source)
    window.destination = out
    initial = plan_center_crop(*entry.size, entry.edit.preset.ratio).crop
    assert entry.pixels == initial
    png(window)
    if action in ("left", "right", "top", "bottom", "window", "theme", "zoom"):
        trim(window, Corner.TOP_LEFT if action == "top" else Corner.BOTTOM_RIGHT)
        before = entry.pixels
        if action == "window":
            window.resize(850, 630)
            QTest.qWait(25)
        elif action == "theme":
            window.manager.preview(window.manager.builtins[2])
            QTest.qWait(25)
        elif action == "zoom":
            assert entry.size[0] / window.canvas.mapping.preview_size[0] != (
                entry.size[1] / window.canvas.mapping.preview_size[1])
            window.canvas.set_zoom(25)
        assert entry.pixels == before
        dx, dy = {"left": (-21, 0), "right": (21, 0), "top": (0, -16), "bottom": (0, 16)}.get(action, (19, 14))
        drag_center(window, dx, dy)
        after = entry.pixels
        assert (after.crop_width, after.crop_height) == (before.crop_width, before.crop_height)
        if dx:
            assert (after.left - before.left) * dx > 0
        if dy:
            assert (after.top - before.top) * dy > 0
    elif action in ("tl", "tr", "bl", "br"):
        corner = dict(zip(("tl", "tr", "bl", "br"), Corner, strict=True))[action]
        previous_history = len(entry.undo)
        trim(window, corner)
        crop = entry.pixels
        assert crop.area < initial.area and len(entry.undo) == previous_history + 1
        opposite = {"tl": ("right", "bottom"), "tr": ("left", "bottom"),
                    "bl": ("right", "top"), "br": ("left", "top")}[action]
        assert all(getattr(crop, n) == getattr(initial, n) for n in opposite)
        assert crop.crop_width * initial.crop_height == crop.crop_height * initial.crop_width
    elif action.startswith("force_"):
        direction = Orientation.PORTRAIT if action.endswith("portrait") else Orientation.LANDSCAPE
        change(window.orientation, direction)
        assert (entry.pixels.crop_width > entry.pixels.crop_height) == (direction == Orientation.LANDSCAPE)
    crop, revision = entry.pixels, entry.revision
    assert_preview(window.canvas, crop)
    change(window.mode, "result")
    assert_preview(window.canvas, crop)
    assert window.canvas._region() == window.canvas.crop_scene_rect
    assert entry.pixels == crop and entry.revision == revision
    signature = sha256(source.read_bytes()).digest()
    result = save(window)
    assert entry.status == "已导出"
    equal_crop(source, result, crop.box)
    assert sha256(source.read_bytes()).digest() == signature


def test_mask_composite_and_modes(window, tmp_path):
    source = tmp_path / "black.png"
    Image.new("RGB", (600, 450), (20, 20, 20)).save(source)
    entry = open_photos(window, source)
    canvas = window.canvas
    trim(window, Corner.TOP_LEFT, 52)
    trim(window, Corner.BOTTOM_RIGHT, 42)
    crop = entry.pixels
    click(window.grid)
    assert not canvas.grid
    assert all(not rect.isEmpty() for rect in canvas.mask_rects())

    def sample(image, color_point):
        loc = canvas.mapFromScene(color_point)
        dpr = image.devicePixelRatio()
        assert canvas.viewport().rect().contains(loc)
        return image.pixelColor(round(loc.x() * dpr), round(loc.y() * dpr)).getRgb()[:3]

    def frame():
        return canvas.viewport().grab().toImage()

    for opacity in (0, 25, 65, 90):
        window.opacity.setValue(opacity)
        assert canvas.opacity == opacity
        image = frame()
        expected = round((20 * (255 - round(opacity * 2.55)) + 255 * round(opacity * 2.55)) / 255)
        crop_rect = canvas.crop_scene_rect
        for p in [r.center() for r in canvas.mask_rects()] + [QPointF(10, 10)]:
            assert sample(image, p) == pytest.approx((expected,) * 3, abs=1)
        assert sample(image, crop_rect.center()) == (20, 20, 20)
        assert sample(image, QPointF(-2, 40)) == (128, 128, 128)
    crop_rect = canvas.crop_scene_rect
    grid_x = crop_rect.left() + crop_rect.width() / 3

    def grid_strip(image):
        # A one-logical-pixel stroke can land in either adjacent device column
        # at fractional DPR. Observe a narrow band across several dashes.
        transform = canvas.viewportTransform()
        start = transform.map(QPointF(grid_x, crop_rect.top() + crop_rect.height() * 0.18))
        end = transform.map(QPointF(grid_x, crop_rect.top() + crop_rect.height() * 0.29))
        dpr = image.devicePixelRatio()
        x = round(start.x() * dpr)
        return [image.pixelColor(col, row).red()
                for row in range(round(start.y() * dpr), round(end.y() * dpr))
                for col in range(x - 2, x + 3)]

    assert set(grid_strip(frame())) == {20}
    click(window.grid)
    assert canvas.grid
    assert max(grid_strip(frame())) > 20
    change(window.mode, "original")
    assert sample(frame(), QPointF(10, 10)) == (20, 20, 20)
    change(window.mode, "result")
    assert sample(frame(), crop_rect.center()) == (20, 20, 20)
    assert sample(frame(), QPointF(crop_rect.left() - 2, crop_rect.center().y())) == (128, 128, 128)
    assert entry.pixels == crop



def test_bounds_zoom_pan_and_focus_safe_shortcuts(window, photos):
    _, _, a, b = photos
    entry = open_photos(window, a, b)
    canvas = window.canvas
    initial = entry.pixels
    viewport = canvas.viewport()
    center = canvas.mapFromScene(canvas.crop_scene_rect.center())
    drag(canvas, center, QPoint(-200, -200))
    assert entry.pixels.left == entry.pixels.top == 0
    QTest.keyClick(canvas, KEY.Key_Right)
    QTest.keyClick(canvas, KEY.Key_Right, MOD.ShiftModifier)
    assert entry.pixels.left == 11
    QTest.keyClick(canvas, KEY.Key_R)
    assert entry.pixels == initial
    QTest.keyClick(canvas, KEY.Key_Z, MOD.ControlModifier)
    assert entry.pixels.left == 11
    QTest.keyClick(canvas, KEY.Key_Z, MOD.ControlModifier | MOD.ShiftModifier)
    assert entry.pixels == initial
    QTest.keyClick(canvas, KEY.Key_4)
    assert entry.edit.preset == DEFAULT_PRESETS[1]
    QTest.keyClick(canvas, KEY.Key_Tab)
    assert canvas.mode == "result"
    QTest.keyClick(canvas, KEY.Key_Tab)
    assert canvas.mode == "edit"
    QTest.keyClick(canvas, KEY.Key_H)
    QTest.keyClick(canvas, KEY.Key_G)
    assert not canvas.mask and not canvas.grid
    p = viewport.rect().center() + QPoint(19, 21)
    world = canvas.mapToScene(p)
    event = QWheelEvent(QPointF(p), QPointF(viewport.mapToGlobal(p)), QPoint(), QPoint(0, 120),
                        Qt.MouseButton.NoButton, MOD.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(viewport, event)
    assert canvas.zoom in (25, 50, 100, 200, 400)
    assert (canvas.mapFromScene(world) - p).manhattanLength() <= 2
    saved = entry.pixels
    c0 = canvas.mapFromScene(canvas.crop_scene_rect.center())
    drag(canvas, viewport.rect().center(), QPoint(31, 24), MIDDLE)
    c1 = canvas.mapFromScene(canvas.crop_scene_rect.center())
    assert (c1 - c0).manhattanLength() >= 45
    QTest.keyPress(canvas, KEY.Key_Space)
    drag(canvas, viewport.rect().center(), QPoint(-21, -13))
    QTest.keyRelease(canvas, KEY.Key_Space)
    assert (canvas.mapFromScene(canvas.crop_scene_rect.center()) - c1).manhattanLength() >= 20
    assert entry.pixels == saved
    QTest.mouseDClick(viewport, LEFT, pos=viewport.rect().center())
    assert canvas.zoom == 0
    window.dpi.setFocus()
    window.dpi.lineEdit().selectAll()
    QTest.keyClicks(window.dpi.lineEdit(), "345")
    QTest.keyClick(window.dpi.lineEdit(), KEY.Key_Tab)
    assert canvas.mode == "edit"
    assert entry.edit.preset == DEFAULT_PRESETS[1]
    assert entry.edit.options.dpi == 345
    canvas.setFocus()
    QTest.keyClick(canvas, KEY.Key_PageDown)
    wait_for(lambda: window.editable and window.editable.path == b)
    canvas.setFocus()
    QTest.keyClick(canvas, KEY.Key_PageUp)
    wait_for(lambda: window.editable is entry)
    assert entry.pixels == saved and entry.edit.options.dpi == 345


def test_per_photo_confirm_history_theme_and_next(window, photos):
    _, out, a, b = photos
    first = open_photos(window, a, b)
    window.destination = out
    trim(window)
    before = first.edit
    click(window.confirm_button)
    assert first.status == "已确认" and not list(out.iterdir())
    canvas = window.canvas
    canvas.set_zoom(100)
    request = window.preview_token
    for theme in window.manager.builtins:
        window.manager.preview(theme)
        QTest.qWait(3)
        assert (first.edit, canvas.zoom, window.preview_token, first.status) == (before, 100, request, "已确认")
    click(window.confirm_next_button)
    wait_for(lambda: window.editable and window.editable.path == b)
    click(window.quick_buttons[1])
    assert window.current.edit.preset == DEFAULT_PRESETS[1]
    click(window.previous_button)
    wait_for(lambda: window.editable is first)
    assert first.edit == before and first.status == "已确认"
    window.history()
    assert first.edit != before and first.status == "已编辑"
    window.history(redo=True)
    assert first.edit == before
    png(window)
    window.auto_export.setChecked(True)
    signature = sha256(a.read_bytes()).digest()
    click(window.confirm_next_button)
    wait_for(lambda: window.editable and window.editable.path == b and window.export_token is None)
    assert first.status == "已导出"
    equal_crop(a, next(out.glob("*.png")), first.pixels.box)
    assert sha256(a.read_bytes()).digest() == signature


def test_stale_preview_cannot_replace_new_photo(window, photos, monkeypatch):
    directory, _, a, b = photos
    c = generate(directory / "03.png", (498, 498))
    started, release = Event(), Event()
    original = main_window.decode
    calls = []

    def slow(path, edge, **kw):
        if not kw:
            calls.append(path)
            if path == a:
                started.set()
                assert release.wait(4)
        return original(path, edge, **kw)

    monkeypatch.setattr(main_window, "decode", slow)
    window.import_paths([a, b, c])
    try:
        wait_for(started.is_set)
        window.select(1)
        window.select(2)
        assert window.editable is None and window.canvas.mapping is None
        assert window.pending_preview[1] == c
    finally:
        release.set()
    wait_for(lambda: window.editable and window.editable.path == c)
    assert calls == [a, c]
    assert window.canvas.mapping.source_size == (498, 498)
    assert window.cache.bytes <= window.cache.capacity


def test_safe_snapshot_retry_and_no_overwrite(window, photos, monkeypatch):
    directory, out, a, b = photos
    entry = open_photos(window, a, b)
    png(window)
    sha = {path: sha256(path.read_bytes()).digest() for path in (a, b)}
    initial = entry.pixels
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(directory))
    click(window.save_button)
    wait_for(lambda: window.export_token is None)
    assert entry.status == "失败" and entry.pixels == initial
    assert len(list(directory.iterdir())) == 2
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(out))
    click(window.output_folder_button)
    saved = save(window)
    old = saved.read_bytes()
    assert entry.status == "已导出"
    original = main_window.run_export
    started, release = Event(), Event()
    jobs = []

    def slow(job):
        jobs.append(job)
        started.set()
        assert release.wait(4)
        return original(job)

    with monkeypatch.context() as change_mock:
        change_mock.setattr(main_window, "run_export", slow)
        click(window.save_button)
        try:
            wait_for(started.is_set)
            trim(window)
            assert entry.status == "已编辑"
            window.manager.preview(window.manager.builtins[-1])
            click(window.next_button)
            wait_for(lambda: window.editable is not None and window.editable is not entry)
        finally:
            release.set()
        wait_for(lambda: window.export_token is None)
    assert jobs[0].edit.crop.pixels(*entry.size) == initial
    assert entry.status == "已编辑"
    assert saved.read_bytes() == old
    second, = set(out.glob("*.png")) - {saved}
    equal_crop(a, second, initial.box)
    window.select(0)
    wait_for(lambda: window.editable is entry)
    output = save(window)
    equal_crop(a, output, entry.pixels.box)
    assert all(sha256(path.read_bytes()).digest() == sha[path] for path in sha)


def test_custom_preset_dialog_and_export_options(window, photos, monkeypatch):
    _, out, a, _ = photos
    entry = open_photos(window, a)
    window.destination = out
    errors = []

    def details():
        try:
            dialog = QApplication.activeModalWidget()
            assert isinstance(dialog, QDialog)
            name = next(line for line in dialog.findChildren(QLineEdit) if line.accessibleName() == "名称")
            QTest.keyClicks(name, "Custom 32")
            assert entry.edit.preset.id == "3inch"
            actions = dialog.findChild(QDialogButtonBox)
            click(actions.button(QDialogButtonBox.StandardButton.Save))
        except Exception as exc:
            errors.append(exc)
            QApplication.activeModalWidget().reject()

    QTimer.singleShot(25, details)
    window.edit_presets()
    assert not errors, errors
    assert load_presets(window.presets_path)[0] == entry.edit.preset
    assert entry.edit.preset.name == "Custom 32"
    png(window)
    change(window.output_mode, ExportMode.CUSTOM)
    window.output_width.setValue(1)
    assert "参数冲突" in window.metrics_label.text()
    click(window.save_button)
    assert window.export_token is None and not list(out.iterdir())
    window.output_width.setValue(1500)
    window.output_height.setValue(1000)
    assert "放大需确认" in window.metrics_label.text()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.No)
    click(window.save_button)
    assert window.export_token is None and not list(out.iterdir())
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    signature = sha256(a.read_bytes()).digest()
    output = save(window)
    with Image.open(output) as image:
        assert image.size == (1500, 1000)
    assert not entry.edit.options.allow_upscale
    assert sha256(a.read_bytes()).digest() == signature


def test_unsaved_close_can_be_cancelled(window, photos, monkeypatch):
    _, out, a, _ = photos
    open_photos(window, a)
    trim(window)
    calls = []

    with monkeypatch.context() as local:
        local.setattr(window, "close_choice", lambda: (calls.append("退出软件") or "cancel"))
        assert not window.close()
    assert window.isVisible() and calls == ["退出软件"]
    assert not list(out.iterdir())



def test_export_encoding_failure_cleans_only_its_temp(window, photos, monkeypatch):
    _, out, source, _ = photos
    entry = open_photos(window, source)
    window.destination = out
    png(window)
    digest = sha256(source.read_bytes()).digest()
    earlier = save(window)
    before = earlier.read_bytes()
    trim(window)
    bounds = entry.pixels
    with monkeypatch.context() as fault:
        def denied(*_):
            raise PermissionError("simulated output read-back failure")
        fault.setattr(export_engine, "_verify_output", denied)
        click(window.save_button)
        wait_for(lambda: window.export_token is None)
    assert entry.status == "失败" and entry.pixels == bounds
    assert list(out.iterdir()) == [earlier] and earlier.read_bytes() == before
    saved = save(window)
    equal_crop(source, saved, bounds.box)
    assert sha256(source.read_bytes()).digest() == digest


def test_preview_quality_replacement_waits_until_mouse_release(window, photos, monkeypatch):
    directory, _, _, _ = photos
    source = generate(directory / "larger.png", (2251, 1409))
    entry = open_photos(window, source)
    canvas = window.canvas
    trim(window)
    digest, old = sha256(source.read_bytes()).digest(), entry.pixels
    initial_mapping = canvas.mapping
    start = canvas.mapFromScene(canvas.crop_scene_rect.center())
    viewport = canvas.viewport()
    QTest.mousePress(viewport, LEFT, pos=start)
    QTest.mouseMove(viewport, start + QPoint(10, 8))
    assert canvas.interacting
    change(window.preview_quality, 3072)
    wait_for(lambda: window.waiting_display)
    assert canvas.mapping == initial_mapping and entry.pixels == old
    QTest.mouseRelease(viewport, LEFT, pos=start + QPoint(20, 16))
    assert entry.pixels != old
    assert canvas.mapping.preview_size == (2251, 1409)
    assert window.waiting_display is None
    assert_preview(canvas, entry.pixels)
    assert sha256(source.read_bytes()).digest() == digest

