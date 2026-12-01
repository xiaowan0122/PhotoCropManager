"""Release preferences, geometry invariants and local diagnostics."""
import json
import numpy as np
import pytest
from PIL import Image
from PySide6.QtCore import QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox
from photocropmanager import diagnostics
from photocropmanager.imaging.raw_decoder import orient_rgb, rgb8_image
from photocropmanager.preferences import preference_values
from photocropmanager.themes.theme_manager import ThemeManager
from photocropmanager.ui.main_window import MainWindow
from photocropmanager.ui.release_ui import visible_geometry


def wait(predicate):
    for _ in range(850):
        if predicate():
            return
        QTest.qWait(10)
    assert predicate()


@pytest.fixture
def release(app, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    w = MainWindow(ThemeManager(tmp_path / "config"))
    w.show()
    yield w
    w.close_choice = lambda: "save"
    w.close()
    wait(lambda: not w.isVisible())


def photos(tmp_path):
    folder = tmp_path / "原图"
    folder.mkdir()
    files = [folder / f"{i}.png" for i in (1, 2)]
    for i, file in enumerate(files):
        with Image.new("RGB", (480, 320), (100, 80+i, 70)) as pic:
            pic.save(file)
    return files


def test_modes_shortcut_and_invariant(release, tmp_path):
    w = release
    w.import_paths(photos(tmp_path))
    wait(lambda: bool(w.editable))
    assert not w.professional and w.quality.isHidden()
    e = w.current
    w.mode_button.click()
    assert w.professional and w.quality.isVisible()
    w.dpi.setFocus()
    w.dpi.lineEdit().selectAll()
    QTest.keyClicks(w.dpi.lineEdit(), "345")
    QTest.keyClick(w.dpi.lineEdit(), Qt.Key.Key_Tab)
    assert e.edit.options.dpi == 345 and e.edit.preset.id == "3inch"
    snapshot = e.revision, e.edit, tuple(e.undo), w.preview_token, w.cache.bytes
    w.mode_button.click()
    assert w.quality.isHidden() and w.advanced_notice.isVisible()
    assert (e.revision, e.edit, tuple(e.undo), w.preview_token, w.cache.bytes) == snapshot
    w.shortcut_help().reject()


def test_settings_persist_and_preserve_photo(release, tmp_path):
    w = release
    source = photos(tmp_path)
    w.import_paths(source)
    wait(lambda: bool(w.editable))
    edit = w.editable.edit
    dialog = w.open_settings()
    dialog.fields["quality"].setValue(81)
    dialog.fields["orientation"].setCurrentIndex(2)
    dialog.fields["next_photo"].setChecked(False)
    dialog.fields["autosave"].setChecked(False)
    dialog.fields["thumbnail_workers"].setValue(1)
    dialog.apply()
    assert w.editable.edit == edit and not w.autosaver.isActive()
    assert w.jobs.pools["thumbnail"].maxThreadCount() == 1
    other = MainWindow(ThemeManager(w.manager.root))
    assert other.prefs["quality"] == 81 and other.prefs["orientation"] == "portrait"
    assert not other.prefs["next_photo"] and not other.prefs["autosave"]
    other.close()
    dlg = w.open_settings()
    dlg.restore_defaults()
    dlg.apply()
    assert w.prefs["quality"] == 100 and w.entries[0].edit == edit and all(p.exists() for p in source)


@pytest.mark.parametrize("save", [QRect(4200, 600, 1000, 630), QRect(-20, 5, 900, 650)])
def test_window_clamped_to_available_screen(save):
    main = QRect(0, 0, 1920, 1040)
    side = QRect(-1280, 0, 1280, 680)
    box = visible_geometry(save, [main, side], main)
    assert main.contains(box) or side.contains(box)
    assert box.size() == save.size()


def test_layout_saved_and_restored(release):
    w = release
    w.set_release_panel(0, False)
    w.set_release_panel(2, False)
    w.save_release_layout()
    other = MainWindow(ThemeManager(w.manager.root))
    other.show()
    assert other.layout_panels[0].isHidden() and other.layout_panels[2].isHidden()
    other.reset_release_layout()
    assert all(not child.isHidden() for child in other.layout_panels)
    other.focus_release_canvas()
    assert all(child.isHidden() for child in other.layout_panels)
    other.close()


def test_success_advances_but_failed_export_keeps_current(release, tmp_path):
    w = release
    originals = photos(tmp_path)
    w.import_paths(originals)
    wait(lambda: bool(w.editable))
    first = w.editable
    w.destination = originals[0].parent
    assert w.confirm_save()
    wait(lambda: bool(first.export_error))
    assert w.current is first
    w.destination = tmp_path / "输出"
    w.destination.mkdir()
    assert w.confirm_save()
    wait(lambda: w.current and w.current.path == originals[1])
    assert first.output and first.output.exists()


def test_bad_settings_recover_without_overwriting_custom_themes(app, tmp_path):
    (tmp_path / "stage4-settings.json").write_text("{broken", encoding="utf-8")
    manager = ThemeManager(tmp_path)
    custom = manager.save(manager.default, new=True)
    w = MainWindow(manager)
    assert w.prefs["mode"] == "simple" and w.destination is None
    assert "settings" in diagnostics.contents(tmp_path)
    w.close()
    assert ThemeManager(tmp_path).custom[0].id == custom.id
    invalid = {"quality": True, "edge": -1, "output_dir": "/bad\x00name", "raw": 3}
    assert preference_values(invalid) == preference_values({})


def test_diagnostics_rotates_and_refuses_hardlink(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnostics, "LIMIT", 720)
    for i in range(30):
        diagnostics.record(tmp_path, "tests", "failed", "result "*40, str(i))
    logs = tmp_path / "logs"
    files = sorted(logs.glob("*.log"))
    assert len(files) == 2 and all(p.stat().st_size <= 720 for p in files)
    rows = [json.loads(line) for line in diagnostics.contents(tmp_path).splitlines()]
    assert rows[-1]["task_id"] == "29"
    protected = tmp_path / "existing.txt"
    protected.write_bytes(b"keep")
    current = logs / diagnostics.NAMES[0]
    current.unlink()
    current.hardlink_to(protected)
    diagnostics.record(tmp_path, "tests", "failed", "do not follow the log hardlink")
    assert protected.read_bytes() == b"keep"


@pytest.mark.parametrize("orientation", range(1, 9))
def test_raw_rgb8_strips_match_pillow_reference(orientation):
    rgb = np.random.default_rng(32).integers(0, 256, size=(338, 445, 3), dtype=np.uint8)
    view = orient_rgb(rgb, orientation)
    for part in (view, view[17:-24, 11:-29]):
        with rgb8_image(part) as actual, Image.fromarray(part) as expected:
            assert actual.tobytes() == expected.tobytes()



def test_old_libraw_is_blocked_without_disabling_raster(release, tmp_path, monkeypatch):
    import rawpy
    from photocropmanager.imaging.raw_decoder import RawNotSupportedError, backend
    from photocropmanager.ui.release_ui import _about_text

    monkeypatch.setattr(rawpy, "libraw_version", (0, 22, 2))
    with pytest.raises(RawNotSupportedError, match="缺少安全修复"):
        backend()
    assert "缺少安全修复" in _about_text()
    release.import_paths(photos(tmp_path))
    wait(lambda: bool(release.editable))


def test_dark_settings_page_uses_theme_surface(release):
    w = release
    w.manager.preview(next(t for t in w.manager.builtins if t.id == "starry_blue"))
    panel = w.open_settings()
    wait(panel.isVisible)
    page = panel.tabs.currentWidget().widget()
    shot = page.grab().toImage()
    rgb = shot.pixelColor(max(0, shot.width()-5), max(0, shot.height()-5))
    assert max(rgb.red(), rgb.green(), rgb.blue()) < 105
    panel.reject()
