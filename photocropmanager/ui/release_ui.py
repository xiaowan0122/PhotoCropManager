"""Release controls backed by the existing edit session and settings store."""
from dataclasses import asdict
from importlib.metadata import PackageNotFoundError, version
import platform
from pathlib import Path

from PySide6.QtCore import QRect, QSignalBlocker, Qt, QUrl, QTimer
from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QScrollArea,
    QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from .. import RELEASE_LABEL, __version__
from ..diagnostics import contents, record
from ..imaging.crop_engine import Orientation
from ..imaging.size_presets import DEFAULT_PRESETS
from ..preferences import DEFAULTS, RANGES, default_options, destination, preference_values, raw_defaults
from ..workers.image_cache import MIB
from ..storage_paths import writable
from .raw_panel import RawPanel

from ..resources import ASSETS
EMPTY_MESSAGE = "将照片或文件夹拖到这里，或者点击「导入照片」。"
SHORTCUTS = """Enter：确认并按设置进入下一张
Ctrl+Enter：确认并导出　 Ctrl+S：保存项目
Ctrl+Z / Ctrl+Shift+Z：撤销 / 重做
方向键 / Shift+方向键：移动 / 快速移动裁剪框
3 / 4 / 5：三寸 / 四寸 / 五寸
Page Up / Page Down：上一张 / 下一张
R：恢复居中　 G：九宫格　 H：遮罩　 F：适应窗口
F1：快捷键说明"""
LAYOUT = (True, True, True)


def visible_geometry(rect, areas, primary):
    areas = [area for area in areas if area.isValid()] or [primary]
    candidate = max(areas, key=lambda area: (i := area.intersected(rect)).width() * i.height())
    i = candidate.intersected(rect)
    if i.width() < 100 or i.height() < 45:
        candidate = primary
        rect = QRect(candidate.center().x() - rect.width() // 2,
                     candidate.center().y() - rect.height() // 2, rect.width(), rect.height())
    w, h = min(rect.width(), candidate.width()), min(rect.height(), candidate.height())
    return QRect(min(max(rect.x(), candidate.left()), candidate.right() - w + 1),
                 min(max(rect.y(), candidate.top()), candidate.bottom() - h + 1), w, h)


def _about_text():
    names = ("PySide6", "Pillow", "rawpy", "numpy", "tifffile", "PyInstaller")
    installed = []
    for name in names:
        try:
            installed.append(f"{name} {version(name)}")
        except PackageNotFoundError:
            installed.append(f"{name} 未安装")
    from ..imaging.raw_decoder import RawNotSupportedError, backend_version
    try:
        raw = backend_version()
    except RawNotSupportedError as exc:
        raw = str(exc)
    return (f"照片裁剪助手 · PhotoCropManager\n{RELEASE_LABEL}\n"
            f"{platform.system()} {platform.release()} · Python {platform.python_version()}\n"
            + " · ".join(installed) + f"\nRAW 后端：{raw}"
            "\n主要许可证：Qt LGPL/GPL，Pillow HPND，rawpy MIT，LibRaw LGPL/CDDL，"
            "NumPy BSD，tifffile BSD，PyInstaller GPL 与分发例外。详见发布清单。")


class SettingsDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("软件设置")
        screen = self.screen().availableGeometry()
        self.resize(min(690, screen.width() - 30), min(580, screen.height() - 55))
        self.values = window.prefs
        self.fields = {}
        outer = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("releaseTabs")
        outer.addWidget(self.tabs)
        f = self.tab("常规")
        self.field(f, "启动和当前界面", "mode", (("简洁", "simple"), ("专业", "professional")))
        self.field(f, "确认后进入下一张", "next_photo")
        self.field(f, "仅确认时也排入导出", "auto_export")
        self.field(f, "编辑后自动保存恢复副本", "autosave")
        self.field(f, "关闭前提示未保存编辑", "confirm_close")
        recent = window.settings.get("recent", [])
        note = QLabel("\n".join(str(path) for path in recent[:10]) if isinstance(recent, list) and recent else "暂无")
        note.setTextFormat(Qt.TextFormat.PlainText)
        note.setWordWrap(True)
        f.addRow("最近项目", note)
        f = self.tab("裁剪")
        self.field(f, "默认尺寸", "preset", [(p.name, p.id) for p in (*DEFAULT_PRESETS, *window.custom_presets)])
        self.field(f, "默认方向", "orientation", (("自动横竖", "auto"), ("横向", "landscape"), ("竖向", "portrait")))
        self.field(f, "白色遮罩不透明度", "opacity")
        self.field(f, "显示九宫格", "grid")
        self.field(f, "预览长边", "edge", [(f"{n} px", n) for n in (2048, 3072, 4096)])
        self.field(f, "默认缩放", "zoom", (("适应窗口", 0), ("100%", 100)))
        f = self.tab("画质")
        self.field(f, "默认格式", "format", [(n, n) for n in ("JPEG", "PNG", "TIFF")])
        self.field(f, "JPEG 质量", "quality")
        self.field(f, "DPI（0 为规格默认）", "dpi")
        self.field(f, "输出分辨率", "resolution", (("原始像素", "original"), ("标准冲印", "print"), ("自定义像素", "custom")))
        self.field(f, "自定义宽度", "width")
        self.field(f, "自定义高度", "height")
        self.field(f, "色彩空间", "color", (("保留来源配置 / RAW sRGB", "preserve"), ("转换到 sRGB", "srgb")))
        self.field(f, "元数据", "metadata", (("移除隐私", "remove_private"), ("保留安全拍摄信息", "preserve"), ("清除非必要信息", "strip")))
        self.raw = RawPanel(batch=True)
        self.raw._set_values(raw_defaults(self.values["raw"]))
        f.addRow(self.raw)
        f = self.tab("性能")
        self.field(f, "普通照片导出并发", "concurrency")
        self.field(f, "缩略图并发", "thumbnail_workers")
        f.addRow("RAW 并发安全限制", QLabel("1，预览和导出共享"))
        self.field(f, "预览内存上限（MiB）", "preview_mib")
        self.field(f, "缩略图磁盘上限（MiB）", "disk_mib")
        self.usage = QLabel()
        f.addRow("缓存使用", self.usage)
        self.refresh_usage()
        clear = QPushButton("清理软件缓存…")
        clear.clicked.connect(window.clear_release_cache)
        self.refresh_timer = QTimer(self, interval=350)
        self.refresh_timer.timeout.connect(self.refresh_usage)
        self.refresh_timer.start()
        f.addRow(clear)
        f = self.tab("外观")
        f.addRow("当前主题", QLabel(window.manager.current.name))
        theme = QPushButton("打开主题编辑器…")
        theme.clicked.connect(window.open_editor)
        f.addRow(theme)
        self.field(f, "主题切换动画", "animations")
        self.field(f, "字体像素（0 跟随主题）", "font_points")
        layout = QPushButton("恢复默认布局")
        layout.clicked.connect(window.reset_release_layout)
        f.addRow(layout)
        f = self.tab("存储路径")
        storage = window.manager.storage
        intro = QLabel(f"数据目录  {storage.anchor}\n路径改动在重启后生效。留空使用默认路径。"
                       "已有文件保留在原目录，新目录会读取其中已有的配置。")
        intro.setTextFormat(Qt.TextFormat.PlainText)
        intro.setWordWrap(True)
        f.addRow(intro)
        self.path_fields = {}
        for key, caption in (("config", "软件配置"), ("themes", "自定义主题"), ("logs", "日志"),
                             ("cache", "缓存"), ("recovery", "自动恢复和导出记录"),
                             ("projects", "项目默认保存位置"), ("reports", "报告默认保存位置"),
                             ("temporary", "替换处理中间文件")):
            field = QLineEdit(str(storage.overrides[key]) if key in storage.overrides else "")
            field.setPlaceholderText(str(storage.default(key)))
            field.setAccessibleName(caption)
            self.path_fields[key] = field
            controls = QHBoxLayout()
            controls.addWidget(field, 1)
            browse = QPushButton("浏览…")
            browse.clicked.connect(lambda _=False, e=field, k=key: self.browse(e, storage.directory(k)))
            controls.addWidget(browse)
            current = QPushButton("打开")
            current.clicked.connect(lambda _=False, k=key: window.open_storage_folder(k))
            controls.addWidget(current)
            f.addRow(caption, controls)
        output = self.field(f, "照片默认输出目录", "output_dir")
        output.setPlaceholderText(str(storage.directory("output")))
        choose = QPushButton("选择照片输出目录…")
        choose.clicked.connect(lambda: self.browse(output, storage.directory("output")))
        f.addRow(choose)
        f = self.tab("关于")
        about = QLabel(_about_text())
        about.setWordWrap(True)
        about.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        f.addRow(about)
        for text, action in (("打开配置目录", lambda: window.open_release_directory()),
                             ("打开日志目录", lambda: window.open_release_directory(True)),
                             ("导出诊断报告…", window.export_diagnostics)):
            button = QPushButton(text)
            button.clicked.connect(action)
            f.addRow(button)
        footer = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        footer.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        footer.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        restore = footer.addButton("恢复默认设置", QDialogButtonBox.ButtonRole.ResetRole)
        restore.clicked.connect(self.restore_defaults)
        footer.accepted.connect(self.apply)
        footer.rejected.connect(self.reject)
        outer.addWidget(footer)

    def refresh_usage(self):
        w = self.window
        self.usage.setText(f"预览 {w.cache.bytes/MIB:.1f} MiB · 缩略图内存 {sum(w.thumbnails.values())/MIB:.1f} MiB · "
                           f"磁盘 {w.disk_cache.bytes/MIB:.1f} MiB")

    def tab(self, title):
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body.setObjectName("releaseSettingsPage")
        form = QFormLayout(body)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        area.setWidget(body)
        self.tabs.addTab(area, title)
        return form

    def field(self, form, caption, key, options=None):
        value = self.values[key]
        if options is not None:
            control = QComboBox()
            for label, data in options:
                control.addItem(label, data)
            control.setCurrentIndex(max(0, control.findData(value)))
        elif type(value) is bool:
            control = QCheckBox()
            control.setChecked(value)
        elif key in RANGES:
            control = QSpinBox()
            control.setRange(*RANGES[key])
            control.setValue(value)
        else:
            control = QLineEdit(value)
            control.setMaxLength(2048)
        control.setAccessibleName(caption)
        form.addRow(caption, control)
        self.fields[key] = control
        return control

    def browse(self, output, fallback=None):
        picked = QFileDialog.getExistingDirectory(self, "选择目录", output.text() or str(fallback or ""))
        if picked:
            output.setText(picked)

    def restore_defaults(self):
        for key, control in self.fields.items():
            value = DEFAULTS[key]
            if isinstance(control, QComboBox):
                control.setCurrentIndex(max(0, control.findData(value)))
            elif isinstance(control, QCheckBox):
                control.setChecked(value)
            elif isinstance(control, QSpinBox):
                control.setValue(value)
            else:
                control.setText(value)
        self.raw.reset()
        for field in self.path_fields.values():
            field.clear()

    def apply(self):
        values = {}
        for key, control in self.fields.items():
            values[key] = (control.currentData() if isinstance(control, QComboBox) else
                           control.isChecked() if isinstance(control, QCheckBox) else
                           control.value() if isinstance(control, QSpinBox) else control.text().strip())
        values["raw"] = asdict(self.raw.value())
        if values["output_dir"] and not Path(values["output_dir"]).is_absolute():
            self.window._message("默认输出目录必须使用绝对路径。")
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "默认输出目录", "请选择文件夹或输入绝对路径。")
            return
        try:
            moved = self.window.manager.storage.save({key: field.text() for key, field in self.path_fields.items()})
        except (OSError, ValueError, RuntimeError) as exc:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "无法保存存储路径", str(exc))
            return
        if self.window.apply_release_preferences(values):
            if moved:
                self.window._message("存储路径已保存，重启软件后生效。")
            self.accept()


class ReleaseUI:
    def ready_release(self):
        self.setWindowIcon(QIcon(str(ASSETS / "app.ico")))
        self.apply_view_preferences()
        self.restore_release_layout()
        self.canvas.clear_photo(EMPTY_MESSAGE)
        self.help_shortcut = QShortcut(QKeySequence("F1"), self)
        self.help_shortcut.activated.connect(self.shortcut_help)

    def init_release(self):
        self.prefs = preference_values(self.settings)
        self.preview_edge = self.prefs["edge"]
        self.default_preset = next((p for p in (*DEFAULT_PRESETS, *self.custom_presets)
                                    if p.id == self.prefs["preset"]), DEFAULT_PRESETS[0])
        self.default_options = default_options(self.prefs)
        self.destination = destination(self.prefs)
        self.photo_defaults = (Orientation(self.prefs["orientation"]), raw_defaults(self.prefs["raw"]))
        self.jobs.pools["thumbnail"].setMaxThreadCount(self.prefs["thumbnail_workers"])

    def init_entry(self, entry):
        entry.initialize(self.default_preset, self.default_options, *self.photo_defaults)

    @property
    def professional(self):
        return self.prefs["mode"] == "professional"

    def switch_release_mode(self):
        self.prefs = {**self.prefs, "mode": "simple" if self.professional else "professional"}
        self.settings["mode"] = self.prefs["mode"]
        self._sync()
        self.save_settings()
        self._message(f"已切换为{self.mode_button.text().split(' · ')[0]}。")

    def sync_release_mode(self, entry):
        pro = self.professional
        self.mode_button.setText(("专业模式" if pro else "简洁模式") + " · 切换")
        if not pro:
            self.raw_panel.hide()
        for control in (self.format, self.output_mode, self.quality, self.dpi, self.preview_quality, self.metadata, self.color):
            self.output_form.setRowVisible(control, pro)
        self.auto_export.setVisible(pro)
        altered = entry and (entry.edit.options != self.release_base_options or
                             entry.edit.raw not in (None, raw_defaults({})))
        self.advanced_notice.setVisible(bool(not pro and altered))

    def apply_view_preferences(self):
        self.release_base_options = default_options(DEFAULTS)
        self.background._animate = self.prefs["animations"]
        self.grid.setChecked(self.prefs["grid"])
        self.opacity.setValue(self.prefs["opacity"])
        self.auto_export.setChecked(self.prefs["auto_export"])
        self.output_folder_button.setToolTip(str(self.destination or "点击选择输出文件夹"))
        self.preview_quality.setCurrentIndex(self.preview_quality.findData(self.prefs["edge"]))

    def apply_release_preferences(self, values):
        old = self.settings.copy()
        self.settings.update(preference_values(values))
        if not self.save_settings():
            self.settings = old
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self.release_settings, "无法保存设置", "请检查配置目录权限或磁盘空间。")
            return False
        current_defaults = (self.default_preset, self.default_options, self.destination)
        unopened = self.project.file is None
        self.init_release()
        new_destination = self.destination
        if not unopened:
            self.default_preset, self.default_options, self.destination = current_defaults
        if current_defaults[2] is not None and current_defaults[2] != destination(preference_values(old)):
            self.destination = current_defaults[2]
        elif unopened:
            self.destination = new_destination
        self.queue.concurrency = self.prefs["concurrency"]
        with QSignalBlocker(self.batch.concurrency):
            self.batch.concurrency.setValue(self.queue.concurrency)
        self.jobs.start("storage", ("cache", next(self.serial)), self.disk_cache.trim, self.prefs["disk_mib"] * MIB)
        self.cache.capacity = self.prefs["preview_mib"] * MIB
        self.cache.trim()
        if not self.prefs["autosave"]:
            self.autosaver.stop()
        elif self.formal_dirty:
            self.mark_dirty()
        self.apply_view_preferences()
        self.set_theme(self.manager.current)
        self._sync()
        self.queue.dispatch()
        self._message("软件设置已保存。")
        return True

    def open_settings(self, about=False):
        dialog = SettingsDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.release_settings = dialog
        if about:
            dialog.tabs.setCurrentIndex(dialog.tabs.count() - 1)
        dialog.open()
        return dialog

    def release_menu(self, button):
        menu = QMenu(button)
        self.layout_actions = []
        for index, text in enumerate(("显示左侧照片列表", "显示右侧裁剪参数", "显示底部胶片带")):
            action = menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(True)
            action.toggled.connect(lambda state, i=index: self.set_release_panel(i, state))
            self.layout_actions.append(action)
        menu.addAction("最大化照片预览", self.focus_release_canvas)
        menu.addAction("恢复默认布局", self.reset_release_layout)
        menu.addSeparator()
        menu.addAction("快捷键说明 · F1", self.shortcut_help)
        menu.addAction("关于软件", lambda: self.open_settings(True))
        button.setMenu(menu)

    def set_release_panel(self, index, visible):
        self.layout_panels[index].setVisible(visible)
        with QSignalBlocker(self.layout_actions[index]):
            self.layout_actions[index].setChecked(visible)
        if index == 2 and visible:
            self.refresh_thumbnails()

    def focus_release_canvas(self):
        self.show_crop()
        for i in range(3):
            self.set_release_panel(i, False)

    def reset_release_layout(self):
        for i in range(3):
            self.set_release_panel(i, True)
        self.split.setSizes([210, 710, 248])

    def restore_release_layout(self):
        saved = self.settings.get("window", {})
        if not isinstance(saved, dict):
            return
        geometry = saved.get("rect")
        if isinstance(geometry, list) and len(geometry) == 4 and all(type(n) is int and abs(n) < 100000 for n in geometry):
            screens = QApplication.screens()
            if screens and geometry[2] >= self.minimumWidth() and geometry[3] >= self.minimumHeight():
                main = QApplication.primaryScreen().availableGeometry()
                rect = visible_geometry(QRect(*geometry), [s.availableGeometry() for s in screens], main)
                self.setGeometry(rect)
        sizes = saved.get("split")
        if isinstance(sizes, list) and len(sizes) == 3 and all(type(n) is int and 0 <= n <= 20000 for n in sizes):
            self.split.setSizes([n or d for n, d in zip(sizes, (210, 710, 248))])
        panels = saved.get("panels", LAYOUT)
        if isinstance(panels, (tuple, list)) and len(panels) == 3 and all(type(v) is bool for v in panels):
            for i, value in enumerate(panels):
                self.set_release_panel(i, value)
        if saved.get("maximized") is True:
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

    def save_release_layout(self):
        g = self.normalGeometry() if self.isMaximized() else self.geometry()
        self.settings["window"] = dict(rect=[g.x(), g.y(), g.width(), g.height()],
                                       split=self.split.sizes(), maximized=self.isMaximized(),
                                       panels=[a.isChecked() for a in self.layout_actions])
        self.save_settings()

    def shortcut_help(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("快捷键说明")
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(dialog)
        help_text = QLabel(SHORTCUTS)
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        close.rejected.connect(dialog.reject)
        layout.addWidget(close)
        dialog.open()
        return dialog

    def clear_release_cache(self):
        if not self.ask("清理缓存", "仅清理软件生成的预览和缩略图。继续？"):
            return
        for key in tuple(self.thumbnails):
            self.invalidate_thumb(key)
        self.cache.items.clear()
        self.cache.bytes = 0
        self.jobs.start("storage", ("cache", next(self.serial)), self.disk_cache.clear)

    def storage_suggestion(self, key, name=""):
        folder = self.manager.storage.directory(key)
        try:
            folder = writable(folder)
        except (OSError, ValueError, RuntimeError):
            return name
        return str(folder / name)

    def record_event(self, module, category, details="", task_id=""):
        record(self.manager.root, module, category, details, task_id,
               logs=self.manager.storage.directory("logs"))

    def open_release_directory(self, logs=False):
        self.open_storage_folder("logs" if logs else "config")

    def open_storage_folder(self, key):
        try:
            path = writable(self.manager.storage.directory(key))
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                self._message("系统无法打开目录。")
        except (OSError, ValueError):
            self._message("无法打开软件目录，请检查权限。")

    def export_diagnostics(self):
        if not self.ask("导出诊断报告", "报告可能包含本地文件路径，只会保存到你选择的位置。继续？"):
            return
        name, _ = QFileDialog.getSaveFileName(self, "保存诊断报告", self.storage_suggestion("reports", "PhotoCropManager-diagnostic.txt"), "文本 (*.txt)")
        if not name:
            return
        try:
            path = Path(name).absolute()
            if path.suffix.lower() != ".txt" or path.resolve() != path or path.exists():
                raise ValueError("请使用未被占用的 .txt 路径。")
            # Exclusive creation also protects against a file appearing after the chooser.
            data = (_about_text() + "\n\n" + contents(self.manager.root, logs=self.manager.storage.directory("logs"))).encode("utf-8")
            with path.open("xb") as stream:
                stream.write(data)
            self._message("诊断报告已保存。")
        except (OSError, ValueError) as exc:
            self.record_event("release_ui", "diagnostics", exc)
            self._message("无法保存诊断报告，请选择新的文件名及可写目录。")

