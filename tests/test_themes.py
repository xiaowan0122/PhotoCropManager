from dataclasses import replace
from itertools import cycle, islice
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QMessageBox, QWidget

from photocropmanager.themes.gradient_widget import gradient_points, paint_background
from photocropmanager.themes.palette_utils import build_palette, contrast, foreground
from photocropmanager.themes.theme_manager import ThemeManager, config_root
from photocropmanager.themes.theme_validator import MAX_JSON_BYTES, ThemeError, ThemeValidator, read_json
from photocropmanager.ui.main_window import MainWindow


def test_builtins_and_serialization(tmp_path):
    manager = ThemeManager(tmp_path)
    assert manager.default.id == "mint_forest"
    assert [(t.name, t.start_color, t.end_color, t.accent_color) for t in manager.builtins] == [
        ("薄荷森林", "#DDF5E7", "#BBDDEB", "#71AD96"), ("樱花蜜桃", "#FCE3EC", "#FDE7D3", "#D99BA9"),
        ("晴空海岸", "#E0F3FF", "#B8D7F2", "#75A5CE"), ("薰衣草梦境", "#F0E6FF", "#D9DFF9", "#A194CF"),
        ("奶油暖阳", "#FFF5D9", "#F1DFC6", "#C5A679"), ("青柠抹茶", "#EFF5D7", "#D0E5C3", "#96B47C"),
        ("极简纯白", "#FFFFFF", "#E9EEF2", "#8296A5"), ("星夜深蓝", "#202C43", "#37475E", "#829AC8"),
    ]
    for theme in manager.builtins:
        assert ThemeValidator.validate(json.loads(json.dumps(theme.to_dict()))) == theme


@pytest.mark.parametrize(("key", "value"), [
    ("start_color", "#12G456"), ("start_color", [256, 1, 1]), ("start_color", [True, 1, 1]),
    ("panel_opacity", 1.2), ("panel_opacity", float("nan")), ("panel_opacity", False),
    ("button_radius", 25), ("panel_radius", -1), ("gradient_angle", 361), ("gradient_angle", 12.5),
    ("id", "../settings"), ("id", "C:/Windows/system32"), ("id", "custom_" + "A" * 32),
    ("font_size", 99), ("font_family", "url(https://example.test)"), ("name", "<script>"),
    ("background_mode", []), ("qss", "QWidget{color:red}"), ("schema_version", False),
    ("schema_version", 20), ("animation_enabled", 1),
])
def test_rejects_invalid_values(key, value, tmp_path):
    data = ThemeManager(tmp_path).default.to_dict()
    with pytest.raises(ThemeError):
        ThemeValidator.validate({**data, key: value})


def test_schema_migration_and_rgb(tmp_path):
    data = ThemeManager(tmp_path).default.to_dict()
    for key in ("middle_color", "animation_enabled", "canvas_background"):
        del data[key]
    data.update(schema_version=0, accent_color=[2, 251, 136])
    migrated = ThemeValidator.validate(data)
    assert migrated.schema_version == 1 and migrated.accent_color == "#02FB88"
    assert migrated.animation_enabled and migrated.canvas_background == "#808080"
    with pytest.raises(ThemeError):
        ThemeValidator.validate({**data, "schema_version": 1})


@pytest.mark.parametrize("broken", [b"{", b'{"x":1,"x":2}', b'{"n":' + b'1' * 6000 + b'}',
                                    b'{"n":NaN}', b"x" * (MAX_JSON_BYTES + 1)])
def test_malformed_import_never_creates_a_theme(tmp_path, broken):
    manager = ThemeManager(tmp_path / "data")
    file = tmp_path / "invalid.json"
    file.write_bytes(broken)
    with pytest.raises(ThemeError):
        manager.import_theme(file)
    assert not manager.custom
    assert not (manager.root / "themes").exists()


def test_save_apply_export_import_reopen(tmp_path):
    manager = ThemeManager(tmp_path / "data")
    stored = manager.save(replace(manager.default, font_size=16), new=True, name="我的主题")
    assert manager.applied == manager.default
    draft = replace(stored, font_size=19)
    manager.apply(draft, ("#abcdef", "#ABCDEF"))
    reopened = ThemeManager(manager.root)
    assert reopened.applied == draft
    assert reopened.custom == (stored,)
    assert reopened.recent == ("#ABCDEF",)
    file = tmp_path / "export.json"
    manager.export_theme(draft, file)
    imported = reopened.import_theme(file)
    assert imported.id != draft.id and imported.name == "我的主题 (2)" and imported.font_size == 19
    assert read_json(file) == draft.to_dict()
    assert not list(manager.root.rglob("*.tmp"))


def test_builtin_guards_and_independent_copy(tmp_path):
    manager = ThemeManager(tmp_path)
    with pytest.raises(ThemeError):
        manager.delete(manager.default.id)
    with pytest.raises(ThemeError):
        manager.save(manager.default)
    with pytest.raises(ThemeError):
        manager.apply(replace(manager.default, font_size=21))
    custom = manager.save(manager.default, new=True)
    manager.apply(custom)
    manager.delete(custom.id)
    assert ThemeManager(tmp_path).applied == manager.default
    assert len(manager.builtins) == 8 and not manager.custom


def test_broken_settings_and_missing_active_theme_fall_back(tmp_path):
    manager = ThemeManager(tmp_path)
    stored = manager.save(manager.default, new=True)
    manager.apply(stored)
    file = tmp_path / "themes" / f"{stored.id}.json"
    file.write_text("{", encoding="utf-8")
    reopened = ThemeManager(tmp_path)
    assert reopened.applied == manager.default and not reopened.custom
    assert "恢复薄荷森林" in (tmp_path / "logs" / "themes.log").read_text(encoding="utf-8")
    (tmp_path / "settings.json").write_text("garbage", encoding="utf-8")
    assert ThemeManager(tmp_path).applied == manager.default


def test_config_paths_and_managed_export(tmp_path):
    assert config_root() == tmp_path / "PhotoCropManager-V1"
    manager = ThemeManager(config_root())
    with pytest.raises(ThemeError):
        manager.export_theme(manager.default, manager.root / "settings.json")
    with pytest.raises(ThemeError):
        manager._managed("..")
    assert not manager.root.exists()


def test_failed_atomic_replace_keeps_prior_settings(tmp_path, monkeypatch):
    manager = ThemeManager(tmp_path)
    manager.apply(manager.default)
    settings = tmp_path / "settings.json"
    content = settings.read_bytes()
    def fail(*_):
        raise PermissionError("simulated replace failure")
    monkeypatch.setattr("photocropmanager.themes.theme_manager.os.replace", fail)
    with pytest.raises(PermissionError):
        manager.apply(manager.builtins[1])
    assert settings.read_bytes() == content
    assert manager.applied == manager.default
    assert not list(tmp_path.glob(".theme-*.tmp"))


def test_separate_application_process_restores_applied_custom_theme(tmp_path):
    manager = ThemeManager(tmp_path)
    custom = manager.save(manager.builtins[-1], new=True, name="重启测试")
    manager.apply(custom)
    result = subprocess.run(
        [sys.executable, "-m", "photocropmanager", "--smoke-test", "--config-dir", str(tmp_path)],
        cwd=Path(__file__).resolve().parents[1], env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode == 0 and f"theme={custom.id}" in result.stdout, (result.stdout, result.stderr)


def test_automatic_contrast_for_light_dark_and_extreme_gradient(tmp_path):
    manager = ThemeManager(tmp_path)
    for theme in manager.builtins:
        p = build_palette(theme)
        assert all(contrast(p.accent_text, background) >= 4.5
                   for background in (p.accent, p.hover, p.pressed))
    assert contrast(foreground(("#FAFFF8",)), "#FAFFF8") >= 4.5
    assert build_palette(manager.builtins[-1]).dark
    extreme = replace(manager.default, start_color="#000000", end_color="#FFFFFF", panel_opacity=0)
    p = build_palette(extreme)
    assert p.panel_underlay and contrast(p.text, p.panel_underlay) >= 4.5


@pytest.mark.parametrize(("angle", "start", "end"), [
    (0, (0, 40), (120, 40)), (90, (60, 0), (60, 80)),
    (135, (110, -10), (10, 90)), (360, (0, 40), (120, 40)),
])
def test_gradient_geometry(angle, start, end):
    a, b = gradient_points(120, 80, angle)
    assert (a.x(), a.y()) == pytest.approx(start)
    assert (b.x(), b.y()) == pytest.approx(end)


@pytest.mark.parametrize(("angle", "first", "last"), [
    (0, (1, 50), (98, 50)), (90, (50, 1), (50, 98)), (135, (98, 1), (1, 98)),
])
def test_gradient_painted_pixels(tmp_path, app, angle, first, last):
    theme = replace(ThemeManager(tmp_path).default, background_mode="gradient_three",
                    start_color="#FF0000", middle_color="#00FF00", end_color="#0000FF", gradient_angle=angle)
    image = QImage(100, 100, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    paint_background(painter, QRectF(0, 0, 100, 100), theme)
    painter.end()
    assert image.pixelColor(*first).red() > 240
    assert image.pixelColor(50, 50).green() > 240
    assert image.pixelColor(*last).blue() > 240


def test_editor_cancel_reverts_most_recent_apply_and_discards_draft(app, tmp_path):
    manager = ThemeManager(tmp_path)
    window = MainWindow(manager)
    window.show()
    editor = window.open_editor()
    mint, sakura, sea = manager.builtins[:3]
    editor._cards[sakura.id].click()
    editor.flush_preview()
    assert manager.current == sakura and window.background.theme == sakura
    editor.apply_theme()
    editor._cards[sea.id].click()
    editor.picker.set_color("#012345", notify=True)
    editor.flush_preview()
    assert manager.current.start_color == "#012345"
    editor.close()
    assert manager.current == manager.applied == sakura
    assert ThemeManager(tmp_path).applied == sakura
    assert "#012345" not in ThemeManager(tmp_path).recent
    window.close()


def test_editor_library_actions_and_reset(app, tmp_path, monkeypatch):
    manager = ThemeManager(tmp_path)
    window = MainWindow(manager)
    window.show()
    editor = window.open_editor()
    names = iter(("工作用", "工作用", "工作用 深色"))
    monkeypatch.setattr(editor, "_ask_name", lambda _: next(names))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    editor.new_theme()
    original = editor.draft
    assert original.name == "工作用" and manager.applied == manager.default
    editor.copy_theme()
    assert editor.draft.id != original.id and editor.draft.name == "工作用 (2)"
    editor.controls["panel_radius"].setValue(23)
    editor.rename_theme()
    assert editor.draft.name == "工作用 深色"
    assert editor.draft.panel_radius == 23
    assert next(item for item in manager.custom if item.id == editor.draft.id).panel_radius == 12
    editor.save_theme()
    editor.apply_theme()
    assert manager.applied == editor.draft
    assert ThemeManager(tmp_path).applied.panel_radius == 23
    editor.delete_theme()
    assert manager.applied == manager.default and manager.custom == (original,)
    editor._cards[manager.builtins[-1].id].click()
    editor.apply_theme()
    editor.restore_default()
    assert ThemeManager(tmp_path).applied == manager.default
    editor.close()
    window.close()


def test_120_switches_reuse_window_and_canvas(app, tmp_path):
    manager = ThemeManager(tmp_path)
    window = MainWindow(manager)
    window.show()
    app.processEvents()
    frame = window.centralWidget()
    canvas = window.canvas
    total = len(window.findChildren(QWidget))
    changes = []
    manager.theme_changed.connect(changes.append)
    for theme in islice(cycle((*manager.builtins[1:], manager.default)), 120):
        manager.preview(theme)
        app.processEvents()
        assert window.background.theme == theme and window.canvas is canvas
    assert len(changes) == 120 and window.centralWidget() is frame
    assert len(window.findChildren(QWidget)) == total
    assert manager.applied == manager.default
    window.close()
