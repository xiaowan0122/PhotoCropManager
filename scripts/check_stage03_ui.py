"""Measure and capture the production crop window using Qt's Windows platform."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
from shutil import copy2
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from PIL import Image, ImageOps
from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from photocropmanager.imaging.crop_engine import Corner
from photocropmanager.imaging.export_engine import ExportFormat
from photocropmanager.themes.theme_manager import ThemeManager
from photocropmanager.themes.theme_validator import ThemeValidator
from photocropmanager.ui.main_window import MainWindow
from .check_theme_ui import memory_mib
from .stage02_fixtures import generate

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / ".tools" / "stage03-input"
OUTPUT = PROJECT / "docs" / "screenshots" / "stage03"
LEFT = Qt.MouseButton.LeftButton
SOURCES = (("01 横版16x9.png", (1600, 900)), ("02 竖版9x16.jpg", (900, 1600)),
           ("03 横版4x3.tif", (1200, 900)), ("04 竖版3x4.png", (900, 1200)),
           ("05 横版3x2.jpg", (1350, 900)), ("06 竖版2x3.png", (900, 1350)),
           ("07 正方形.png", (1024, 1024)), ("08 EXIF旋转.jpg", (1600, 900)),
           ("09 2400万.jpg", (6000, 4000)), ("10 4800万.jpg", (8000, 6000)))


def prepare():
    SOURCE.mkdir(parents=True, exist_ok=True)
    for index, (name, size) in enumerate(SOURCES):
        path = SOURCE / name
        options = {"quality": 95, "subsampling": 0} if path.suffix == ".jpg" else {}
        if index == 7:
            exif = Image.Exif()
            exif[274] = 6
            options["exif"] = exif
        generate(path, size, **options)


def wait_for(predicate, seconds=25):
    end = perf_counter() + seconds
    while not predicate():
        assert perf_counter() < end, "Qt action timed out"
        QTest.qWait(5)


def screenshot(window, output, name):
    QTest.qWait(180)
    assert window.isVisible() and window.windowHandle().isExposed()
    assert window.grab().save(str(output / (name + ".png")))


def drag(canvas, start, delta, button=LEFT):
    view = canvas.viewport()
    QTest.mousePress(view, button, pos=start)
    for i in range(1, 5):
        QTest.mouseMove(view, start + delta * i / 4)
    QTest.mouseRelease(view, button, pos=start + delta)


def select(window, n):
    window.select(n)
    wait_for(lambda: window.editable is window.entries[n])


def check_mapping(window):
    canvas = window.canvas
    entry = window.current
    view = canvas.viewport()
    before = entry.pixels
    viewport_p = view.rect().center()
    scene = canvas.mapToScene(viewport_p)
    source = canvas.source_at(viewport_p)
    assert source == canvas.mapping.preview_to_source(scene.x(), scene.y())

    p = canvas.mapFromScene(canvas._corners(canvas.crop_scene_rect)[Corner.BOTTOM_RIGHT])
    drag(canvas, p, QPoint(-37, -32))
    trimmed = entry.pixels
    assert (trimmed.left, trimmed.top) == (before.left, before.top)
    assert trimmed.area < before.area
    center = canvas.mapFromScene(canvas.crop_scene_rect.center())
    delta = QPoint(15, 10)
    s0 = canvas.source_at(center)
    s1 = canvas.source_at(center + delta)
    drag(canvas, center, delta)
    moved = entry.pixels
    assert abs(moved.left - trimmed.left - (s1[0] - s0[0])) <= 1
    assert abs(moved.top - trimmed.top - (s1[1] - s0[1])) <= 1
    box = canvas.crop_scene_rect
    assert all(abs(a - b) < 1e-8 for a, b in zip(
        (*canvas.mapping.scene_to_source(box.left(), box.top()),
         *canvas.mapping.scene_to_source(box.right(), box.bottom())), moved.box, strict=True))
    return moved


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def elapsed_ms(start):
    return round((perf_counter() - start) * 1000, 2)


def timing(samples):
    return {"samples": len(samples), "p50_ms": round(median(samples), 2),
            "p95_ms": round(quantiles(samples, n=100, method="inclusive")[94], 2),
            "p99_ms": round(quantiles(samples, n=100, method="inclusive")[98], 2), "max_ms": round(max(samples), 2)}


def run(dpi_only, evidence_dir=None):
    app = QApplication([])
    assert app.platformName() == "windows", app.platformName()
    base = memory_mib()
    with TemporaryDirectory(dir=PROJECT / ".tools", prefix="stage03-run-") as temp:
        temp = Path(temp)
        window = MainWindow(ThemeManager(temp / "config"))
        window.prefs = {**window.prefs, "next_photo": False}
        if hasattr(window, "professional") and not window.professional:
            window.switch_release_mode()
        window.show()
        wait_for(lambda: window.windowHandle().isExposed())
        metrics = {"platform": app.platformName(), "dpr": window.devicePixelRatioF(),
                   "window": [window.width(), window.height()]}
        sources = [SOURCE / name for name, _ in SOURCES]
        full = []
        output = evidence_dir or OUTPUT
        if not dpi_only:
            output.mkdir(parents=True, exist_ok=True)
            (output / "exports").mkdir(exist_ok=True)
            input_hash = {path: digest(path) for path in sources}
        window.import_paths(sources if not dpi_only else sources[:1])
        wait_for(lambda: window.editable is not None)
        if dpi_only:
            metrics["crop_pixels"] = check_mapping(window).box
            print(json.dumps(metrics), flush=True)
        else:
            canvas = window.canvas
            dest = temp / "out"
            dest.mkdir()
            window.destination = dest
            wait_for(lambda: len(window.thumbnails) >= 5)
            screenshot(window, output, "01_import_photos")
            QTest.mouseClick(window.quick_buttons[1], LEFT)
            screenshot(window, output, "02_landscape_crop")
            QTest.mouseClick(window.quick_buttons[0], LEFT)
            select(window, 1)
            screenshot(window, output, "03_portrait_crop")
            select(window, 0)
            center = canvas.mapFromScene(canvas.crop_scene_rect.center())
            drag(canvas, center, QPoint(25, 0))
            screenshot(window, output, "04_drag_crop")
            moved = check_mapping(window)
            screenshot(window, output, "05_resize_crop")
            change = lambda combo, value: combo.setCurrentIndex(combo.findData(value))
            change(window.mode, "result")
            screenshot(window, output, "06_final_preview")
            change(window.mode, "edit")
            theme = window.manager.save(ThemeValidator.validate({
                **window.manager.current.to_dict(), "name": "紫霞 · 裁剪验收",
                "background_mode": "gradient_three", "start_color": "#F4DAFB", "middle_color": "#D9DCFC",
                "end_color": "#92ADC8", "accent_color": "#7667AC",
            }), new=True)
            window.manager.apply(theme)
            assert window.current.pixels == moved
            screenshot(window, output, "07_custom_theme_crop")

            def export_artifact(name, fmt=ExportFormat.PNG):
                entry = window.current
                change(window.format, fmt)
                before = set(dest.iterdir())
                begin = perf_counter()
                QTest.mouseClick(window.save_button, LEFT)
                assert window.export_token is not None
                wait_for(lambda: window.export_token is None)
                elapsed = elapsed_ms(begin)
                assert entry.status == "已导出", window.message_label.text()
                file, = set(dest.iterdir()) - before
                assert digest(entry.path) == input_hash[entry.path]
                with Image.open(file) as final:
                    assert final.size == (entry.pixels.crop_width, entry.pixels.crop_height)
                    if fmt is ExportFormat.PNG:
                        with Image.open(entry.path) as source, ImageOps.exif_transpose(source) as corrected:
                            with corrected.crop(entry.pixels.box) as expected:
                                assert final.tobytes() == expected.tobytes()
                copy2(file, output / "exports" / (name + file.suffix))
                return elapsed

            export_artifact("01_landscape_edited")
            change(window.mode, "result")
            screenshot(window, output, "08_export_success")
            select(window, 1)
            export_artifact("02_portrait")
            for index, (name, size) in enumerate(SOURCES):
                if index == 9:
                    break
                select(window, index)
                expected = size[::-1] if index == 7 else size
                assert window.canvas.mapping.source_size == expected, name
            export_artifact("03_24mp", ExportFormat.JPEG)
            select(window, 7)
            export_artifact("04_exif_rotated")

            # Exercise latest-request wins before cold loading the 48 MP preview.
            for i in range(60):
                window.select(i % 9)
                QTest.qWait(1)
            window.select(0)
            wait_for(lambda: window.editable is window.entries[0])
            assert window.canvas.mapping.source_size == SOURCES[0][1]
            wait_for(lambda: window.decode_token is None)
            ticks, previous = [], perf_counter()

            def tick():
                nonlocal previous
                now = perf_counter()
                ticks.append((now - previous) * 1000)
                previous = now

            heartbeat = QTimer()
            heartbeat.setTimerType(Qt.TimerType.PreciseTimer)
            heartbeat.timeout.connect(tick)
            heartbeat.start(10)
            begin = perf_counter()
            select(window, 9)
            metrics["load_48mp_ms"] = elapsed_ms(begin)
            assert window.canvas.mapping.source_size == (8000, 6000)
            metrics["load_timer"] = {"ticks": len(ticks), "max_gap_ms": round(max(ticks, default=0), 2)}
            ticks.clear()
            previous = perf_counter()
            current = window.current
            change(window.format, ExportFormat.JPEG)
            earlier = set(dest.iterdir())
            begin = perf_counter()
            QTest.mouseClick(window.save_button, LEFT)
            assert window.export_token is not None
            # Operate on a cached neighbour while the full-resolution encode runs.
            select(window, 8)
            QTest.keyClick(canvas, Qt.Key.Key_F)
            p = canvas.mapFromScene(canvas._corners(canvas.crop_scene_rect)[Corner.BOTTOM_RIGHT])
            drag(canvas, p, QPoint(-20, -20))
            assert window.current is not current and window.current.status == "已编辑"
            edited_during_export = window.export_token is not None
            wait_for(lambda: window.export_token is None)
            metrics["export_48mp_ms"] = elapsed_ms(begin)
            metrics["export_timer"] = {"ticks": len(ticks), "max_gap_ms": round(max(ticks, default=0), 2)}
            heartbeat.stop()
            assert current.status == "已导出"
            file, = set(dest.iterdir()) - earlier
            with Image.open(file) as image:
                assert image.size == (current.pixels.crop_width, current.pixels.crop_height)
            copy2(file, output / "exports" / "05_48mp.jpg")
            metrics["edited_during_export"] = edited_during_export

            select(window, 0)
            stage, end = [], []
            for batch in range(3):
                for i in range(40):
                    center = canvas.mapFromScene(canvas.crop_scene_rect.center())
                    start = perf_counter()
                    drag(canvas, center, QPoint(4 if i % 2 == 0 else -4, 0))
                    canvas.viewport().repaint()
                    full.append(elapsed_ms(start))
                    start = perf_counter()
                    window.opacity.setValue((i * 7) % 91)
                    canvas.viewport().repaint()
                    stage.append(elapsed_ms(start))
                end.append(memory_mib())
            stable = (window.current.edit, window.current.status, len(window.current.undo), window.preview_token)
            canvas.set_zoom(50)
            for i in range(120):
                window.manager.preview(window.manager.builtins[i % 8])
                QTest.qWait(2)
                assert (window.current.edit, window.current.status, len(window.current.undo), window.preview_token) == stable
                assert canvas.zoom == 50
            assert all(digest(path) == input_hash[path] for path in sources)
            metrics.update({"drag": timing(full), "opacity": timing(stage), "memory_base": base,
                            "memory_after_drag_batches": end, "memory_end": memory_mib(),
                            "cache_mib": round(window.cache.bytes / 1024**2, 2), "cache_entries": len(window.cache.items),
                            "rapid_selections": 60, "theme_switches": 120, "sources_checked": len(sources),
                            "sha256_unchanged": True})
            data = json.dumps(metrics)
            benchmark = (output if evidence_dir else PROJECT / "docs") / "stage03-benchmark.json"
            benchmark.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
            print(data, flush=True)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            window.close()
            wait_for(lambda: not window.isVisible())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--dpi-only", action="store_true")
    parser.add_argument("--evidence-dir", type=Path, help="write screenshots, exports and timings here")
    args = parser.parse_args()
    prepare() if args.prepare else run(args.dpi_only, args.evidence_dir)

