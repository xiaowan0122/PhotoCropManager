"""Exercise and capture the production Qt widgets with the Windows backend."""

import argparse
import ctypes
from ctypes import wintypes
from itertools import cycle, islice
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from PySide6.QtCore import QTimer, Qt, qInstallMessageHandler
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QColorDialog, QFileDialog, QInputDialog, QScrollArea, QWidget

from photocropmanager.themes.theme_manager import ThemeManager
from photocropmanager.themes.theme_editor import ThemeEditor
from photocropmanager.ui.main_window import MainWindow

PROJECT = Path(__file__).resolve().parents[1]


class MemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
        *((field, ctypes.c_size_t) for field in (
            "peak_working", "working", "peak_paged", "paged", "peak_nonpaged",
            "nonpaged", "pagefile", "peak_pagefile", "private")),
    ]


def memory_mib():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    process = kernel.GetCurrentProcess
    process.restype = wintypes.HANDLE
    query = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    query.argtypes = [wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD]
    query.restype = wintypes.BOOL
    counters = MemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    if not query(process(), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return {key: round(getattr(counters, key) / 1048576, 2)
            for key in ("working", "peak_working", "private")}


def screenshot(window, output, name):
    if output is None:
        return
    QTest.qWait(190)
    assert window.isVisible() and window.windowHandle().isExposed(), name
    frame = window.grab()
    assert not frame.isNull() and frame.save(str(output / name)), name


def geometry_check(app, window):
    screen = window.screen().availableGeometry()
    original = window.size()
    window.resize(window.minimumSize())
    QTest.qWait(50)
    assert window.canvas.width() > 120 and window.canvas.height() >= 95
    assert window.centralWidget().rect().contains(window.theme_button.mapTo(window.centralWidget(),
                                                                           window.theme_button.rect().bottomRight()))
    QTest.mouseClick(window.theme_button, Qt.MouseButton.LeftButton)
    editor = window.findChild(ThemeEditor)
    editor.resize(editor.minimumSize())
    QTest.qWait(80)
    assert editor.isVisible() and editor.windowHandle().isExposed()
    assert editor.sample.width() > 160
    for scroll in editor.findChildren(QScrollArea):
        assert scroll.horizontalScrollBar().maximum() == 0, scroll.widget().minimumSizeHint()
    result = {
        "dpr": window.devicePixelRatioF(), "logical_screen": [screen.width(), screen.height()],
        "window_min": [window.width(), window.height()], "editor_min": [editor.width(), editor.height()],
        "window_fits_screen": screen.contains(window.frameGeometry()),
        "editor_fits_screen": screen.contains(editor.frameGeometry()),
    }
    editor.reject()
    window.resize(original)
    app.processEvents()
    return result


def exercise_editor(app, window, manager, output, scratch):
    screenshot(window, output, "01_main_mint.png")
    editor = window.open_editor()
    QTest.qWait(80)
    screenshot(editor, output, "02_theme_editor.png")
    assert manager.current == manager.default
    for theme in manager.builtins:
        editor._cards[theme.id].click()
        for _ in range(20):
            QTest.qWait(25)
            if window.background.theme == theme:
                break
        assert window.background.theme == theme, (theme.id, editor.draft.id, window.background.theme.id)
    editor._cards[manager.builtins[1].id].click()
    editor.flush_preview()
    screenshot(window, output, "03_sakura_theme.png")
    mode = editor.controls["background_mode"]
    mode.setCurrentIndex(mode.findData("gradient_three"))

    def change_visual_color():
        dialog = app.activeModalWidget()
        assert isinstance(dialog, QColorDialog)
        dialog.setCurrentColor(QColor("#FFE3B9"))
        dialog.accept()

    editor._focus_color("start_color")
    QTimer.singleShot(80, change_visual_color)
    editor.picker.visual.click()
    assert editor.draft.start_color == "#FFE3B9"
    editor._focus_color("middle_color")
    editor.picker.hex.selectAll()
    QTest.keyClicks(editor.picker.hex, "#F4CDEA")
    QTest.keyClick(editor.picker.hex, Qt.Key.Key_Return)
    assert editor.draft.middle_color == "#F4CDEA"
    editor._focus_color("end_color")
    for widget, value in zip(editor.picker.channels, (173, 216, 248), strict=True):
        widget.setValue(value)
    assert editor.draft.end_color == "#ADD8F8"
    editor._focus_color("canvas_background")
    editor.picker.set_color("#70859B", notify=True)
    editor.angles.itemAt(0).widget().click()
    assert editor.draft.gradient_angle == 0
    editor.angles.itemAt(1).widget().click()
    assert editor.draft.gradient_angle == 90
    editor.angles.itemAt(2).widget().click()
    assert editor.draft.gradient_angle == 135
    editor.controls["gradient_angle"].setValue(117)
    editor.controls["panel_radius"].setValue(19)
    editor.controls["button_radius"].setValue(13)
    editor.controls["panel_opacity"].setValue(65)
    editor.controls["animation_enabled"].setChecked(False)
    editor.flush_preview()
    assert window.background.theme == editor.draft
    assert window.background.fraction == 1.0
    assert editor.draft.panel_opacity == .65
    screenshot(editor, output, "04_custom_gradient.png")

    def name_theme():
        dialog = app.activeModalWidget()
        assert isinstance(dialog, QInputDialog)
        dialog.setTextValue("验收三色主题")
        dialog.accept()

    QTimer.singleShot(80, name_theme)
    editor.save_theme()
    custom = editor.draft
    assert custom in manager.custom and manager.applied == manager.default
    editor.apply_theme()
    assert ThemeManager(manager.root).applied == custom
    path = scratch / "exported.json"
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
        editor.export_theme()
    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
        editor.import_theme()
    assert path.is_file() and len(manager.custom) == 2 and editor.draft.id != custom.id
    editor._cards[manager.builtins[-1].id].click()
    editor.flush_preview()
    screenshot(window, output, "05_dark_theme.png")
    editor.close()
    assert manager.current == custom and ThemeManager(manager.root).applied == custom
    return custom


def stability(app, window, manager):
    for theme in manager.builtins:
        manager.preview(theme)
        app.processEvents()
    managed = len(window.findChildren(QWidget))
    measurements = [memory_mib()]
    started = perf_counter()
    for index, theme in enumerate(islice(cycle(manager.builtins), 120), 1):
        manager.preview(theme)
        app.processEvents()
        assert window.background.theme == theme
        if index % 40 == 0:
            measurements.append(memory_mib())
    assert managed == len(window.findChildren(QWidget))
    return {"switches": 120, "seconds": round(perf_counter() - started, 3),
            "widget_count": managed, "memory_mib_at_0_40_80_120": measurements}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dpi-only", action="store_true")
    parser.add_argument("--capture", action="store_true")
    args = parser.parse_args()
    messages = []
    qInstallMessageHandler(lambda _kind, _context, message: messages.append(message))
    app = QApplication([])
    assert app.platformName() == "windows"
    app.setQuitOnLastWindowClosed(False)
    output = PROJECT / "docs" / "screenshots" / "stage01" if args.capture else None
    if output:
        output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=PROJECT / ".tools", prefix="stage1-ui-") as temp:
        scratch = Path(temp)
        manager = ThemeManager(scratch / "PhotoCropManager")
        window = MainWindow(manager)
        window.show()
        QTest.qWait(160)
        result = {"backend": app.platformName(), "geometry": geometry_check(app, window)}
        if not args.dpi_only:
            theme = exercise_editor(app, window, manager, output, scratch)
            result["stability"] = stability(app, window, manager)
            window.close()
            reopened = MainWindow(ThemeManager(manager.root))
            reopened.show()
            QTest.qWait(100)
            assert reopened.manager.applied == theme and reopened.windowHandle().isExposed()
            result["editor_and_reopen"] = "PASS"
            reopened.close()
        else:
            window.close()
        result["qt_messages"] = messages
        print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
