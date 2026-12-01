"""Six-area crop editing window backed by the Stage 2 imaging engine."""

from collections import OrderedDict, deque
from dataclasses import replace
from fractions import Fraction
from functools import partial
from itertools import count
from pathlib import Path
import os
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QModelIndex, QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLineEdit, QListView, QListWidget, QListWidgetItem, QMainWindow, QMenu,
    QMessageBox, QPushButton, QSizePolicy, QSlider, QSpinBox, QSplitter, QStackedWidget, QVBoxLayout, QWidget, QWidgetAction,
)

from .. import RELEASE_LABEL, __version__
from ..imaging.color_manager import ColorPolicy, MetadataPolicy
from ..imaging.crop_engine import Orientation, move_crop
from ..imaging.crop_model import CropError
from ..imaging.export_engine import ExportFormat, ExportMode, expected_output_size
from ..imaging.size_presets import DEFAULT_PRESETS, SizePreset, Unit, load_presets, save_presets
from ..projects.edit_session import PhotoEntry
from ..themes.gradient_widget import GradientWidget
from ..themes.theme_editor import ThemeEditor
from ..themes.theme_generator import apply_style, make_shadow, set_shadow
from ..themes.theme_manager import ThemeManager
from ..workers.decode_budget import preview_weight
from ..workers.photo_jobs import PhotoJobs, PreviewCache, SUFFIXES, decode, run_export, scan_paths
from .components import button, label, panel, scroll_area, set_icon, svg_pixmap, title_font
from .crop_canvas import CropCanvas, LEVELS
from .batch_manager import BatchManager
from .stage4 import Stage4
from .library_actions import LibraryActions
from .release_ui import EMPTY_MESSAGE, ReleaseUI
from .raw_panel import RawPanel, render_key
from ..projects.project_store import identifier, source_status
from ..projects.task_model import TaskStatus
from ..projects.recovery import managed


def stack(widget, margins=9):
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(*[margins] * 4)
    layout.setSpacing(5)
    return layout


def combo(options=()):
    control = QComboBox()
    for name, value in options:
        control.addItem(name, value)
    return control


def spin(low, high):
    control = QSpinBox()
    control.setRange(low, high)
    control.setKeyboardTracking(False)
    return control


def select_data(widget, value):
    with QSignalBlocker(widget):
        widget.setCurrentIndex(widget.findData(value))


def size_text(size):
    return f"{size[0]}×{size[1]}"


class MainWindow(QMainWindow, Stage4, ReleaseUI, LibraryActions):
    def __init__(self, manager=None):
        super().__init__()
        self.manager = manager or ThemeManager()
        self.setWindowTitle(f"照片裁剪助手 · {RELEASE_LABEL}")
        self.setMinimumSize(650, 440)
        available = self.screen().availableGeometry()
        self.resize(min(1200, available.width()), min(760, available.height() - 45))
        self.setAcceptDrops(True)
        self.background = GradientWidget(animate=True)
        self.setCentralWidget(self.background)
        base = stack(self.background, 12)
        base.setSpacing(8)
        self.headings, self.icons, self.active_controls = [], [], []
        self.entries, self.rows, self.items = [], {}, {}
        self.current = self.destination = self.displayed = None
        self.preview_edge = 2048
        self.cache, self.thumbnails = PreviewCache(), OrderedDict()
        self.serial = count()
        self.preview_token = self.decode_token = self.pending_preview = None
        self.waiting_display = None
        self.scan_batches = deque()
        self.folder_roots = {}
        self.library_token = None
        self.scan_token = self.export_token = self.advance_after_export = None
        self.closing = False
        self.close_discard = False
        self.close_keep_queue = False
        self.jobs = PhotoJobs(self)
        self.jobs.finished.connect(self._finished)
        self.presets_path = self.manager.root / "size-presets.json"
        try:
            self.custom_presets = list(load_presets(self.presets_path))
        except (OSError, CropError):
            self.custom_presets = []
        self.default_preset = DEFAULT_PRESETS[0]
        self.init_stage4(lambda job: run_export(job))
        self.init_release()
        base.addWidget(self._toolbar())
        self.pages = QStackedWidget()
        self.crop_page = QWidget()
        crop_layout = stack(self.crop_page, 0)
        self.pages.addWidget(self.crop_page)
        base.addWidget(self.pages, 1)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        crop_layout.addWidget(self.split, 1)
        photos, preview, parameters = self._photos(), self._preview(), self._parameters()
        self.layout_panels = (photos, parameters, self._filmstrip())
        for section in (photos, preview, parameters):
            self.split.addWidget(section)
        self.split.setSizes([210, 710, 248])
        self.split.setStretchFactor(1, 1)
        crop_layout.addWidget(self.layout_panels[2])
        self.batch = BatchManager(self)
        self.pages.addWidget(self.batch)
        self.setup_projects()
        self.jobs.progressed.connect(self._scan_progress)
        base.addWidget(self._status())
        self._populate_presets()
        self._setup_shortcuts()
        self.ready_release()
        self._sync()
        self.manager.theme_changed.connect(self.set_theme)
        self.set_theme(self.manager.current)

    def _action(self, name, action, mark=None, *, primary=False, needs_photo=False):
        item = button(name, primary=primary)
        item.clicked.connect(action)
        if mark:
            self.icons.append((item, mark, primary))
        if needs_photo:
            self.active_controls.append(item)
        return item

    def _strip(self, controls):
        body = QWidget()
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
        for control in controls:
            row.addWidget(control)
        row.addStretch()
        scroller = scroll_area(body, vertical=False)
        scroller.setMinimumHeight(body.sizeHint().height() + 8)
        return scroller

    def _toolbar(self):
        box = panel()
        self.header_shadow = make_shadow(box)
        layout = stack(box, 8)
        intro = QHBoxLayout()
        self.brand = label("")
        intro.addWidget(self.brand)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.title = label("照片裁剪助手")
        words.addWidget(self.title)
        words.addWidget(label(f"PHOTO CROP MANAGER  /  V{__version__}", "muted"))
        intro.addLayout(words)
        intro.addStretch()
        self.theme_name = label("", "muted")
        self.theme_name.setMaximumWidth(145)
        intro.addWidget(self.theme_name)
        self.theme_button = self._action("主题美化", self.open_editor, "palette", primary=True)
        intro.addWidget(self.theme_button)
        self.mode_button = self._action("简洁模式 · 切换", self.switch_release_mode)
        intro.addWidget(self.mode_button)
        intro.addWidget(self._action("设置", self.open_settings))
        layout_button = button("布局")
        self.release_menu(layout_button)
        intro.addWidget(layout_button)
        layout.addLayout(intro)
        self.import_folder_button = self._action("导入文件夹", self.choose_folder, "folder")
        self.import_files_button = self._action("导入照片", self.choose_files, "open")
        self.output_folder_button = self._action("输出文件夹", self.choose_destination, "output")
        self.recursive = QCheckBox("扫描子目录", checked=True)
        self.cancel_scan_button = self._action("取消扫描", self.cancel_scan)
        self.cancel_scan_button.setEnabled(False)
        self.project_button = button("项目")
        extra = button("更多")
        menu = QMenu(extra)
        menu.addAction("导入多个目录…", self.choose_multiple_folders)
        recursive = QWidgetAction(menu)
        recursive.setDefaultWidget(self.recursive)
        menu.addAction(recursive)
        menu.addSeparator()
        menu.addAction("应用当前尺寸到未编辑照片", self.apply_size_to_unedited)
        menu.addAction("确认并批量导出未编辑照片…", self.export_unedited)
        extra.setMenu(menu)
        self.cancel_scan_button.hide()
        self.refresh_button = self._action("刷新照片列表", self.refresh_library)
        self.replace_button = self._action("替换已确认的照片…", self.replace_confirmed_dialog)
        layout.addWidget(self._strip((self.import_folder_button, self.import_files_button,
                         self.output_folder_button, self._action("批量管理／导出", self.show_batch),
                         self._action("裁剪编辑", self.show_crop), self.project_button, extra,
                         self.refresh_button, self.replace_button,
                         self.cancel_scan_button,
                         self._action("自动居中", self.center, "crop", needs_photo=True))))
        return box

    def _section(self, title, width):
        box = panel()
        box.setMinimumWidth(width)
        layout = stack(box)
        heading = label(title)
        self.headings.append(heading)
        layout.addWidget(heading)
        return box, layout

    def _photos(self):
        box, layout = self._section("照片列表", 130)
        self.photo_list = QListWidget()
        self.photo_list.setAccessibleName("源照片列表")
        self.photo_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.photo_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.photo_list.currentRowChanged.connect(self.select)
        self.photo_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.photo_list.customContextMenuRequested.connect(self.photo_context_menu)
        layout.addWidget(self.photo_list, 1)
        self.photo_count = label("尚未导入", "muted")
        layout.addWidget(self.photo_count)
        return box

    def _preview(self):
        box, layout = self._section("照片预览", 205)
        self.canvas = CropCanvas()
        self.canvas.crop_preview.connect(self._metrics)
        self.canvas.crop_committed.connect(self.commit_crop)
        self.canvas.interaction_finished.connect(self._apply_waiting_preview)
        layout.addWidget(self.canvas, 1)
        self.mode = combo((("裁剪", "edit"), ("原图", "original"), ("结果", "result")))
        self.mode.setAccessibleName("预览模式")
        self.mode.currentIndexChanged.connect(lambda: self.canvas.set_mode(self.mode.currentData()))
        self.canvas.mode_changed.connect(lambda mode: select_data(self.mode, mode))
        self.zoom = combo([("适应窗口", 0)] + [(f"{v}%", v) for v in LEVELS])
        self.zoom.setAccessibleName("画布缩放")
        self.zoom.currentIndexChanged.connect(lambda: self.canvas.set_zoom(self.zoom.currentData()))
        self.zoom.activated.connect(lambda: self.canvas.fit_photo() if self.zoom.currentData() == 0 else None)
        self.canvas.zoom_changed.connect(lambda zoom: select_data(self.zoom, zoom))
        self.active_controls.extend((self.mode, self.zoom))
        self.previous_button = self._action("上一张", lambda: self.step(-1))
        self.next_button = self._action("下一张", lambda: self.step(1))
        layout.addWidget(self._strip((self.previous_button, self.next_button, self.mode, self.zoom)))
        return box

    def _parameters(self):
        self.raw_preview_state = None
        self.raw_view_info = None
        self.raw_timer = QTimer(self, singleShot=True, interval=220)
        self.raw_timer.timeout.connect(self._refresh_raw_preview)
        box, layout = self._section("裁剪参数", 182)
        body = QWidget()
        controls = stack(body, 1)
        quick = QHBoxLayout()
        quick.setSpacing(3)
        self.quick_buttons = []
        for preset in DEFAULT_PRESETS[:3]:
            item = self._action(preset.name, partial(self.change_preset, preset), needs_photo=True)
            item.setCheckable(True)
            self.quick_buttons.append(item)
            quick.addWidget(item)
        controls.addLayout(quick)
        self.preset = combo()
        self.preset.setAccessibleName("尺寸预设")
        self.preset.currentIndexChanged.connect(lambda: self.change_preset(self.preset.currentData()))
        self.active_controls.append(self.preset)
        controls.addWidget(self.preset)
        controls.addWidget(self._action("编辑自定义尺寸…", self.edit_presets))
        self.advanced_notice = label("正在使用非默认画质或 RAW 参数；切换专业模式可查看。", "muted", wrap=True)
        controls.addWidget(self.advanced_notice)
        self.raw_panel = RawPanel()
        self.raw_panel.hide()
        self.raw_panel.changed.connect(self._change_raw)
        controls.addWidget(self.raw_panel)
        form = QFormLayout()
        form.setHorizontalSpacing(4)
        form.setVerticalSpacing(4)
        self.orientation = combo([("自动横竖", Orientation.AUTO), ("强制横向", Orientation.LANDSCAPE),
                                  ("强制竖向", Orientation.PORTRAIT)])
        self.orientation.currentIndexChanged.connect(self.change_orientation)
        self.format = combo([("JPG", ExportFormat.JPEG), ("PNG", ExportFormat.PNG), ("TIFF", ExportFormat.TIFF)])
        self.metadata = combo([("移除隐私", MetadataPolicy.REMOVE_PRIVATE), ("保留安全拍摄信息", MetadataPolicy.PRESERVE),
                              ("清除非必要信息", MetadataPolicy.STRIP)])
        self.color = combo([("保留来源 ICC", ColorPolicy.PRESERVE), ("转为 sRGB", ColorPolicy.SRGB)])
        self.color.currentIndexChanged.connect(self.change_options)
        self.output_mode = combo([("原始像素", ExportMode.ORIGINAL),
                                  ("标准冲印", ExportMode.PRINT), ("自定义像素", ExportMode.CUSTOM)])
        self.output_width, self.output_height = spin(1, 100_000), spin(1, 100_000)
        self.quality, self.dpi = spin(1, 100), spin(1, 9600)
        self.preview_quality = combo([("2048 px", 2048), ("3072 px", 3072), ("4096 px", 4096)])
        self.preview_quality.currentIndexChanged.connect(self.change_preview_quality)
        for title, control in (("方向", self.orientation), ("格式", self.format), ("输出", self.output_mode),
                               ("像素宽", self.output_width), ("像素高", self.output_height),
                               ("质量", self.quality), ("DPI", self.dpi), ("预览长边", self.preview_quality),
                               ("元数据", self.metadata), ("色彩", self.color)):
            control.setAccessibleName(title)
            form.addRow(label(title, "muted"), control)
        self.active_controls.extend((self.orientation, self.format, self.output_mode, self.dpi, self.metadata, self.color))
        self.format.currentIndexChanged.connect(self.change_options)
        self.output_mode.currentIndexChanged.connect(self.change_options)
        self.metadata.currentIndexChanged.connect(self.change_options)
        for control in (self.output_width, self.output_height, self.quality, self.dpi):
            control.valueChanged.connect(self.change_options)
        self.output_form = form
        self.opacity_text = label("白色遮罩 · 65%", "muted")
        controls.addWidget(self.opacity_text)
        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setAccessibleName("白色遮罩不透明度")
        self.opacity.setRange(0, 90)
        self.opacity.setValue(65)
        self.opacity.valueChanged.connect(self.change_opacity)
        controls.addWidget(self.opacity)
        self.grid, self.show_mask = QCheckBox("九宫格"), QCheckBox("显示遮罩")
        checks = QHBoxLayout()
        checks.setSpacing(4)
        for item in (self.grid, self.show_mask):
            item.setChecked(True)
            item.toggled.connect(self.change_guides)
            checks.addWidget(item)
        controls.addLayout(checks)
        self.auto_export = QCheckBox("确认后自动导出")
        controls.addWidget(self.auto_export)
        controls.addLayout(form)
        controls.addStretch()
        self.center_button = self._action("恢复居中", self.center, needs_photo=True)
        self.confirm_button = self._action("确认当前", self.confirm_current, needs_photo=True)
        self.save_button = self._action("确认并保存", self.confirm_save, "save", primary=True, needs_photo=True)
        self.confirm_next_button = self._action("确认并进入下一张", self.confirm_next, needs_photo=True)
        row = QHBoxLayout()
        row.setSpacing(3)
        row.addWidget(self.center_button)
        row.addWidget(self.confirm_button)
        self.parameter_scroll = scroll_area(body)
        layout.addWidget(self.parameter_scroll, 1)
        layout.addLayout(row)
        layout.addWidget(self.save_button)
        layout.addWidget(self.confirm_next_button)
        return box

    def _filmstrip(self):
        box = panel()
        layout = QHBoxLayout(box)
        layout.setContentsMargins(9, 4, 9, 4)
        self.film = label("")
        layout.addWidget(self.film)
        self.filmstrip = QListWidget()
        self.filmstrip.setAccessibleName("照片缩略图胶片带")
        self.filmstrip.setViewMode(QListView.ViewMode.IconMode)
        self.filmstrip.setMovement(QListView.Movement.Static)
        self.filmstrip.setWrapping(False)
        self.filmstrip.setIconSize(QSize(82, 45))
        self.filmstrip.setGridSize(QSize(98, 65))
        self.filmstrip.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.filmstrip.setFixedHeight(79)
        self.filmstrip.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.filmstrip.setHorizontalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.filmstrip.currentRowChanged.connect(self.select)
        self.filmstrip.horizontalScrollBar().valueChanged.connect(lambda: self._schedule_decode())
        layout.addWidget(self.filmstrip, 1)
        return box

    def _status(self):
        box = panel()
        layout = stack(box, 6)
        layout.setSpacing(1)
        self.metrics_label, self.message_label = label("", "status"), label("等待导入照片", "muted")
        self.metrics_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.metrics_label)
        row = QHBoxLayout()
        self.message_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.message_label, 1)
        self.result_actions = QWidget()
        actions = QHBoxLayout(self.result_actions)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.addWidget(self._action("打开输出", self.open_output))
        actions.addWidget(self._action("导出结果", self.show_batch))
        self.result_actions.hide()
        row.addWidget(self.result_actions)
        layout.addLayout(row)
        return box

    def _message(self, text):
        self.message_label.setText(text)
        self.message_label.setToolTip(text)


    def choose_files(self):
        patterns = " ".join("*" + ext for ext in sorted(SUFFIXES))
        paths, _ = QFileDialog.getOpenFileNames(
            self, "导入照片", "", f"照片 ({patterns});;所有文件 (*)")
        self.import_paths(paths)

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "导入照片文件夹")
        if folder:
            self.import_paths([folder])

    def choose_multiple_folders(self):
        dlg = QDialog(self, windowTitle="导入多个照片文件夹")
        pane = QVBoxLayout(dlg)
        pane.addWidget(label("加入要扫描的目录，再选择导入。"))
        roots = QListWidget()
        pane.addWidget(roots)
        additions = []
        def add():
            path = QFileDialog.getExistingDirectory(dlg, "加入照片文件夹")
            if path and Path(path) not in additions:
                additions.append(Path(path))
                roots.addItem(path)
        def remove():
            index = roots.currentRow()
            if index >= 0:
                roots.takeItem(index)
                additions.pop(index)
        controls = QHBoxLayout()
        for text, callback in (("加入目录…", add), ("移除选中目录", remove)):
            btn = QPushButton(text)
            btn.clicked.connect(callback)
            controls.addWidget(btn)
        pane.addLayout(controls)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("导入列表")
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        pane.addWidget(buttons)
        dlg.resize(510, 340)
        apply_style(dlg, self.manager.current)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.import_paths(additions)

    def choose_destination(self):
        folder = QFileDialog.getExistingDirectory(self, "选择输出文件夹", str(self.destination or self.storage_suggestion("output")))
        if not folder:
            return False
        self.destination = Path(folder)
        self.output_folder_button.setToolTip(str(self.destination))
        self._message(f"输出文件夹：{self.destination}")
        self.mark_dirty()
        return True

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.import_paths(paths)
            event.acceptProposedAction()

    def import_paths(self, paths):
        paths = tuple(Path(path) for path in paths)
        if paths and not self.closing and not self.changing_project and not self.library_token:
            self.folder_roots.update((path.absolute(), None) for path in paths if path.is_dir())
            self.scan_batches.append(paths)
            self._start_scan()

    def scan_excludes(self):
        return (self.manager.storage.directory("cache"), self.recovery_root, self.manager.storage.directory("temporary"),
                *{task.job.destination for task in self.queue.tasks})

    def _start_scan(self):
        if self.scan_token is None and self.scan_batches:
            self.scan_token = token = ("scan", next(self.serial))
            self.scan_stop = Event()
            self.scan_added = self.scan_repeated = 0
            self.cancel_scan_button.setEnabled(True)
            self.cancel_scan_button.show()
            self._message("正在扫描照片…")
            self.jobs.start("scan", token, scan_paths, self.scan_batches.popleft(), self.destination,
                            self.recursive.isChecked(), self.scan_stop,
                            lambda batch, counts: self.jobs.progressed.emit(token, batch, counts),
                            self.scan_excludes())

    def cancel_scan(self):
        self.scan_batches.clear()
        self.scan_stop.set()
        self._message("正在取消扫描，保留已导入照片。")

    def _scan_progress(self, token, records, counters):
        if token != self.scan_token or self.closing:
            return
        photos = []
        for record in records:
            if record.key in self.path_keys:
                entry = self.entries[self.rows[self.path_keys[record.key]]]
                if entry.root.is_relative_to(record.root):
                    entry.root = record.root
                if entry.stamp != record.stamp:
                    entry.source_state = "源文件发生变化"
                    self.invalidate_thumb(entry.key)
                    self._row_updated(entry)
                self.scan_repeated += 1
                continue
            key = uuid4().hex
            photos.append(PhotoEntry(key, record.path, record.root, record.info, read_error=record.error, stamp=record.stamp))
        self.append_photos(photos)
        self.scan_added += len(photos)
        self._scan_summary(counters)
        if self.current is None and self.entries:
            self.select(next((i for i, entry in enumerate(self.entries) if not entry.read_error), 0))
        self._update_photo_count()
        self._sync()
        self.refresh_thumbnails()
        self.mark_dirty()

    def _scan_summary(self, counts, warnings=()):
        outcome = "扫描已取消 · " if self.scan_stop.is_set() else ""
        summary = (f"{outcome}导入 {self.scan_added} 张 · {self.scan_repeated + counts['repeated']} 张重复"
                   f" · {counts['unreadable']} 张损坏 · {counts['unsupported']} 项格式不支持"
                   f" · {counts['inaccessible']} 项访问失败 · 已检查 {counts['scanned']} 项"
                   + (f" · {warnings[0]}" if warnings else ""))
        self.photo_count.setToolTip(summary)
        self._message(summary)

    def append_photos(self, photos):
        if not photos:
            return
        self.batch.model.beginInsertRows(QModelIndex(), len(self.entries), len(self.entries) + len(photos) - 1)
        with QSignalBlocker(self.photo_list), QSignalBlocker(self.filmstrip):
            for entry in photos:
                self.rows[entry.key] = len(self.entries)
                self.path_keys[os.path.normcase(str(entry.path))] = entry.key
                self.entries.append(entry)
                line, thumb = QListWidgetItem(), QListWidgetItem(entry.path.stem)
                thumb.setIcon(self.empty_thumb)
                self.photo_list.addItem(line)
                self.filmstrip.addItem(thumb)
                self.items[entry.key] = (line, thumb)
                self._row_updated(entry, model=False)
        self.batch.model.endInsertRows()
        self.batch.refresh_stats()

    def _row_updated(self, entry, model=True):
        line, thumb = self.items[entry.key]
        dimensions = size_text(entry.info.original_size) if entry.info else "—"
        fmt = entry.info.format if entry.info else entry.path.suffix[1:].upper()
        line.setText(f"{entry.path.name}\n{fmt} · {dimensions} · {entry.status}")
        detail = entry.read_error or entry.export_error
        hint = f"{entry.path}\n{fmt} · {dimensions} · {entry.status}" + (f"\n{detail}" if detail else "")
        line.setToolTip(hint)
        thumb.setToolTip(hint)
        thumb.setText(entry.path.stem)
        if model:
            self.batch.model.refresh(self.rows[entry.key])

    def _update_photo_count(self):
        failed = sum(bool(entry.read_error) for entry in self.entries)
        text = f"{len(self.entries)} 张照片"
        self.photo_count.setText(text + (f" · {failed} 失败" if failed else ""))

    def select(self, index):
        if self.closing or not 0 <= index < len(self.entries):
            return
        entry = self.entries[index]
        if entry is self.current:
            return
        self.current = entry
        self.raw_timer.stop()
        self.raw_view_info = None
        self.displayed = self.pending_preview = self.preview_token = self.waiting_display = None
        with (QSignalBlocker(self.photo_list), QSignalBlocker(self.filmstrip),
              QSignalBlocker(self.filmstrip.horizontalScrollBar())):
            self.photo_list.setCurrentRow(index)
            self.filmstrip.setCurrentRow(index)
            self.photo_list.scrollToItem(self.photo_list.item(index))
            self.filmstrip.scrollToItem(self.filmstrip.item(index))
        if entry.read_error or entry.source_state:
            self.canvas.clear_photo(entry.source_state or entry.read_error)
            self._message(entry.source_state or entry.read_error)
        else:
            try:
                self.init_entry(entry)
            except CropError:
                entry.initialize(SizePreset("square", "正方形", 1, 1, Unit.RATIO))
            self.canvas.clear_photo("正在解码 RAW 并生成精确预览…" if entry.info.raw else "正在生成照片预览…")
            self._populate_presets()
            self._request_preview(entry)
        self._sync()
        self._schedule_decode()
        self.mark_dirty()

    def _request_preview(self, entry):
        settings = entry.edit.raw if entry.edit else None
        identity = (render_key(settings), entry.info.raw.backend) if settings else None
        self.raw_preview_state = (entry.key, render_key(settings))
        self.preview_token = ("preview", next(self.serial), entry.key, self.preview_edge, entry.stamp, identity, settings)
        self.waiting_display = None
        self.pending_preview = (self.preview_token, entry.path)
        self._message("正在解码 RAW 并生成精确预览…" if entry.info.raw else "正在生成照片预览…")
        self._schedule_decode()

    def change_preview_quality(self):
        self.preview_edge = self.preview_quality.currentData()
        if self.current and self.current.edit and not (self.current.read_error or self.current.source_state):
            self._request_preview(self.current)

    def _show_preview(self, entry, result):
        if result.mapping.source_size != entry.size:
            self._preview_error(entry, "照片尺寸已在外部更改，请重新打开会话后导入。")
            return
        retain = self.displayed == entry.key
        if retain and self.canvas.interacting:
            self.waiting_display = self.preview_token, result
            return
        self.displayed = entry.key
        self.canvas.set_photo(result, entry.pixels, preserve_view=retain)
        if not retain and self.prefs["zoom"]:
            self.canvas.set_zoom(self.prefs["zoom"])
        self.raw_view_info = (entry.key, result.info) if entry.info.raw else None
        if entry.info.raw and entry.info != result.info:
            entry.info = result.info
            self._row_updated(entry)
            self.mark_dirty()
        notes = getattr(result, "warnings", ())
        self._message(" · ".join((entry.path.name, entry.status, *notes)))
        self._sync()

    def _apply_waiting_preview(self):
        if self.waiting_display is not None:
            token, preview = self.waiting_display
            self.waiting_display = None
            if token == self.preview_token and self.editable:
                self._show_preview(self.editable, preview)

    def _preview_error(self, entry, error):
        entry.read_error = error
        self._row_updated(entry)
        self._update_photo_count()
        if entry is self.current:
            self.displayed = None
            self.canvas.clear_photo(error)
            self._message(error)
            self._sync()

    def _schedule_decode(self):
        if self.closing:
            return
        if self.decode_token is None and self.pending_preview is not None:
            token, path = self.pending_preview
            self.pending_preview = None
            self.decode_token = token
            cached = self.cache.get(token[2:6])
            size = self.entries[self.rows[token[2]]].size
            weight = preview_weight(size, token[3], raw=token[6] is not None) if cached is None else 1
            self.jobs.start("decode", token, self.jobs.budget.run_interactive, weight, checked_preview, path, token[3], token[4], cached,
                            token[6])
        self.refresh_thumbnails()

    def refresh_thumbnails(self, *_):
        if not self.closing:
            self.thumb_timer.start()

    def thumbnail_keys(self):
        if self.pages.currentWidget() is self.batch:
            return tuple(self.batch.visible())
        first = self.filmstrip.horizontalScrollBar().value() // 98
        number = max(1, self.filmstrip.viewport().width() // 98 + 3)
        selected = self.rows[self.current.key] if self.current else 0
        indices = dict.fromkeys((*range(first, min(first + number, len(self.entries))),
                                 *range(max(0, selected - 3), min(len(self.entries), selected + 4))))
        return tuple(self.entries[i].key for i in indices)

    def pump_thumbnails(self):
        if self.closing or self.changing_project:
            return
        for key in self.thumbnail_keys():
            if len(self.thumbnail_active) >= self.prefs["thumbnail_workers"]:
                break
            if key in self.thumbnails or key not in self.rows or key in self.thumbnail_active.values():
                continue
            e = self.entries[self.rows[key]]
            if e.info is None or e.read_error or e.source_state:
                continue
            token = ("thumb", next(self.serial), key, e.stamp)
            self.thumbnail_active[token] = key
            orientation_key, decoder = e.info.exif_orientation, decode
            if e.info.raw:
                from ..imaging.raw_decoder import DEFAULT_RAW
                orientation_key = ("raw-thumb-2", orientation_key, e.info.raw.backend, DEFAULT_RAW)
                decoder = partial(decode, raw_settings=DEFAULT_RAW)
            self.jobs.start("thumbnail", token, self.jobs.budget.run, preview_weight(e.size, 256, raw=bool(e.info.raw)),
                            self.disk_cache.load, e.path, e.stamp, orientation_key, 256, decoder)

    def invalidate_thumb(self, key):
        self.thumbnails.pop(key, None)
        self.thumbnail_pixmaps.pop(key, None)
        if key in self.items:
            self.items[key][1].setIcon(self.empty_thumb)
            self.batch.model.refresh(self.rows[key])

    def _set_thumb(self, key, image):
        if key not in self.rows or image.isNull():
            return
        self.thumbnails.pop(key, None)
        preview = QPixmap.fromImage(image)
        self.thumbnails[key] = preview.width() * preview.height() * max(preview.depth() // 8, 4)
        self.thumbnail_pixmaps[key] = preview.scaled(QSize(53, 40), Qt.AspectRatioMode.KeepAspectRatio,
                                                     Qt.TransformationMode.SmoothTransformation)
        self.items[key][1].setIcon(QIcon(preview))
        self.batch.model.refresh(self.rows[key])
        while len(self.thumbnails) > 96 or sum(self.thumbnails.values()) > 27 * 1024**2:
            self.invalidate_thumb(next(iter(self.thumbnails)))

    def _finished(self, token, data, error):
        kind = token[0]
        if error is not None and kind not in ("queue", "thumb"):
            self.record_event("photo_jobs", kind, error)
        if kind == "close-discard":
            if error:
                self._message(f"无法清理本次恢复副本：{error}")
        elif kind.startswith("library-"):
            self.library_finished(kind, data, error)
        elif kind == "scan":
            self.scan_token = None
            self.cancel_scan_button.setEnabled(False)
            self.cancel_scan_button.hide()
            if not self.closing:
                if error:
                    self._message(f"导入失败：{error}")
                else:
                    self._scan_summary(*data)
                self._start_scan()
        elif kind == "preview":
            self.decode_token = None
            if not self.closing and token == self.preview_token and self.current and self.current.key == token[2]:
                if data is not None:
                    self.cache.put(token[2:6], data)
                    self._show_preview(self.current, data)
                elif error:
                    self.current.source_state = source_status(self.current)
                    if self.current.source_state:
                        self.invalidate_thumb(self.current.key)
                        self.canvas.clear_photo(self.current.source_state)
                        self._row_updated(self.current)
                        self._message(self.current.source_state)
                    else:
                        self._preview_error(self.current, error)
                    self._sync()
            self._schedule_decode()
        elif kind == "source-watch":
            self.source_watch_token = None
            if not self.closing and data:
                for key, stamp, state in data:
                    if key in self.rows:
                        e = self.entries[self.rows[key]]
                        if e.stamp != stamp or not state:
                            continue
                        e.source_state = state
                        self.invalidate_thumb(key)
                        self._row_updated(e)
                        if e is self.current:
                            self.displayed = self.preview_token = self.pending_preview = None
                            self.canvas.clear_photo(state)
                            self._message(state)
                self.batch.refresh_stats()
                self._sync()
                self.mark_dirty()
        elif kind == "thumb":
            key = self.thumbnail_active.pop(token, None)
            if not self.closing and key in self.rows and key in self.thumbnail_keys():
                entry = self.entries[self.rows[key]]
                if token[3] == entry.stamp:
                    if data is not None:
                        self._set_thumb(key, data)
                    elif error and not entry.source_state:
                        entry.source_state = source_status(entry)
                        if not entry.source_state:
                            self._preview_error(entry, error)
                        else:
                            self._row_updated(entry)
            if not self.closing:
                self.pump_thumbnails()
        elif kind != "queue-export":
            self.stage4_finished(token, data, error)
        if self.closing and not self.jobs.tasks:
            QTimer.singleShot(0, self.close)

    def step(self, direction):
        if self.current:
            self.select(self.rows[self.current.key] + direction)

    @property
    def editable(self):
        return self.current if not self.library_token and self.current and self.displayed == self.current.key and not (self.current.read_error or self.current.source_state) else None

    def _populate_presets(self):
        edit = self.current.edit if self.current else None
        items = [*DEFAULT_PRESETS, *self.custom_presets]
        if edit and edit.preset not in items:
            items.append(edit.preset)
        with QSignalBlocker(self.preset):
            self.preset.clear()
            for p in items:
                self.preset.addItem(f"{p.name} · {p.width}×{p.height} {p.unit.value}", p)

    def _sync(self):
        current, entry = self.current, self.editable
        enabled = entry is not None and not self.closing
        for control in self.active_controls:
            control.setEnabled(enabled)
        index = self.rows[current.key] if current else -1
        self.previous_button.setEnabled(index > 0)
        self.next_button.setEnabled(0 <= index < len(self.entries) - 1)
        self.confirm_next_button.setEnabled(enabled and (not self.auto_export.isChecked() or self.export_token is None))
        self.save_button.setEnabled(enabled and self.export_token is None)
        self.quality.setEnabled(enabled and entry.edit.options.format == ExportFormat.JPEG)
        custom = enabled and entry.edit.options.mode == ExportMode.CUSTOM
        self.output_width.setEnabled(custom)
        self.output_height.setEnabled(custom)
        self.output_form.setRowVisible(self.output_width, custom and self.professional)
        self.output_form.setRowVisible(self.output_height, custom and self.professional)
        if enabled:
            edit = entry.edit
            if self.preset.findData(edit.preset) < 0:
                self._populate_presets()
            for control, value in ((self.preset, edit.preset), (self.orientation, edit.orientation),
                                   (self.format, edit.options.format), (self.output_mode, edit.options.mode),
                                   (self.metadata, edit.options.metadata), (self.color, edit.options.color)):
                select_data(control, value)
            for item, p in zip(self.quick_buttons, DEFAULT_PRESETS):
                with QSignalBlocker(item):
                    item.setChecked(edit.preset == p)
            for control, value in ((self.quality, edit.options.jpeg_quality),
                                   (self.dpi, edit.options.dpi or edit.preset.default_dpi),
                                   (self.output_width, edit.options.width or entry.pixels.crop_width),
                                   (self.output_height, edit.options.height or entry.pixels.crop_height)):
                with QSignalBlocker(control):
                    control.setValue(value)
        else:
            for item in self.quick_buttons:
                item.setChecked(False)
        received = self.raw_view_info[1] if entry and self.raw_view_info and self.raw_view_info[0] == entry.key else None
        if self.professional:
            self.raw_panel.sync(entry, received)
        self.sync_release_mode(entry)
        self._metrics()

    def _change_raw(self, settings):
        entry = self.editable
        if entry and entry.edit.raw and entry.commit(replace(entry.edit, raw=settings)):
            self._edit_updated()

    def _refresh_raw_preview(self):
        entry = self.editable
        if entry and entry.edit.raw:
            self._request_preview(entry)

    def _metrics(self, crop=None):
        entry = self.current
        prefix = f"{self.rows[entry.key] + 1}/{len(self.entries)} · {entry.status}" if entry else "0/0"
        if self.export_token:
            prefix += " · 后台导出中"
        if not self.editable:
            if entry and entry.info:
                prefix += f"  原图 {size_text(entry.info.original_size)} ({entry.info.original_ratio})"
            self.metrics_label.setText(prefix)
            self.metrics_label.setToolTip(prefix)
            return
        crop = crop or entry.pixels
        ratio = Fraction(crop.crop_width, crop.crop_height)
        suffix = ""
        try:
            out = expected_output_size(entry.size, crop, entry.edit.preset, entry.edit.orientation, entry.edit.options)
            dest = size_text(out)
            if out[0] > crop.crop_width or out[1] > crop.crop_height:
                suffix = " · 放大需确认"
        except CropError as exc:
            dest, suffix = "参数冲突", f" · {exc}"
        text = (f"{prefix}  原图 {size_text(entry.info.original_size)} ({entry.info.original_ratio})  "
                f"目标 {ratio}  裁剪 {crop.crop_width}×{crop.crop_height}  输出 {dest}  "
                f"保留 {crop.retained_ratio(*entry.size):.1%}{suffix}")
        self.metrics_label.setText(text)
        self.metrics_label.setToolTip(text)


    def _edit_updated(self):
        entry = self.editable
        if entry:
            if entry.edit.raw and self.raw_preview_state != (entry.key, render_key(entry.edit.raw)):
                self.preview_token = self.pending_preview = self.waiting_display = None
                self.raw_timer.start()
            self.canvas.set_crop(entry.pixels)
            self._row_updated(entry)
            self._sync()
            self.mark_dirty()

    def commit_crop(self, crop):
        if self.editable and self.canvas.mode == "edit" and self.current.set_crop(crop):
            self._edit_updated()

    def change_preset(self, preset):
        if preset is None or not self.editable:
            return
        try:
            self.current.reframe(preset=preset)
            self.default_preset = preset
        except CropError as exc:
            self._message(str(exc))
        self._edit_updated()

    def change_orientation(self):
        if not self.editable:
            return
        try:
            self.current.reframe(orientation=Orientation(self.orientation.currentData()))
        except CropError as exc:
            self._message(str(exc))
        self._edit_updated()

    def center(self):
        if self.editable:
            self.current.reframe(center=True)
            self._edit_updated()

    def history(self, redo=False):
        if self.editable and self.current.history(redo):
            self._edit_updated()

    def change_options(self):
        entry = self.editable
        if not entry:
            return
        mode = ExportMode(self.output_mode.currentData())
        width, height = (self.output_width.value(), self.output_height.value()) if mode == ExportMode.CUSTOM else (None, None)
        edit = entry.edit
        dpi = self.dpi.value()
        options = replace(edit.options, format=ExportFormat(self.format.currentData()), mode=mode,
                          width=width, height=height,
                          dpi=(None if dpi == edit.preset.default_dpi else dpi)
                          if self.sender() is self.dpi else edit.options.dpi,
                          jpeg_quality=self.quality.value(), metadata=MetadataPolicy(self.metadata.currentData()),
                          color=ColorPolicy(self.color.currentData()))
        if entry.commit(replace(edit, options=options)):
            self._edit_updated()

    def change_guides(self):
        self.canvas.grid = self.grid.isChecked()
        self.canvas.mask = self.show_mask.isChecked()
        self.canvas.viewport().update()

    def change_opacity(self, value):
        self.canvas.opacity = value
        self.opacity_text.setText(f"白色遮罩 · {value}%")
        self.canvas.viewport().update()

    def confirm(self):
        if not self.editable:
            return
        entry = self.current
        entry.confirm()
        self._row_updated(entry)
        self._sync()
        self._message(f"已确认：{entry.path.name}")
        self.mark_dirty()

    def confirm_current(self):
        if self.auto_export.isChecked():
            self.confirm_save()
        else:
            self.confirm()

    def confirm_preferred(self):
        if self.prefs["next_photo"]:
            self.confirm_next()
        elif self.auto_export.isChecked():
            self._queue_export()
        else:
            self.confirm()

    def confirm_save(self):
        return self._queue_export(advance=self.prefs["next_photo"])

    def confirm_next(self):
        if not self.editable:
            return
        if self.auto_export.isChecked() or self.batch.mode.currentData() == "fast":
            if not self._queue_export():
                return
        else:
            self.confirm()
        self.step(1)

    def _queue_export(self, *, advance=False):
        entry = self.editable
        if entry is None:
            return False
        edit = entry.edit
        options = edit.options
        try:
            output = expected_output_size(entry.size, entry.pixels, edit.preset, edit.orientation, options)
        except CropError as exc:
            self._message(f"无法导出：{exc}")
            return False
        if self.destination is None and not self.choose_destination():
            return False
        if output[0] > entry.pixels.crop_width or output[1] > entry.pixels.crop_height:
            crop_size = size_text((entry.pixels.crop_width, entry.pixels.crop_height))
            choice = QMessageBox.question(self, "确认放大", f"需把 {crop_size} 放大至 {size_text(output)}。要继续导出吗？",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                          QMessageBox.StandardButton.No)
            if choice != QMessageBox.StandardButton.Yes:
                return False
            options = replace(options, allow_upscale=True)
        entry.confirm()
        job = self.make_job(entry, self.destination, options)
        if self.submit_jobs([(job, entry.size)]):
            if advance:
                self.advance_after_export = job.task_id
            return True
        return False

    def edit_presets(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("自定义尺寸")
        form = QFormLayout(dialog)
        catalog = combo([("新增尺寸", None)] + [(p.name, p) for p in self.custom_presets])
        form.addRow("编辑", catalog)
        name, width, height = QLineEdit(), QLineEdit(), QLineEdit()
        width.setMaxLength(48)
        height.setMaxLength(48)
        unit = combo([("毫米", Unit.MM), ("厘米", Unit.CM), ("英寸", Unit.INCH),
                      ("像素", Unit.PIXEL), ("比例", Unit.RATIO)])
        dpi = spin(1, 9600)
        error = label("", wrap=True)
        for title, widget in (("名称", name), ("宽 / 比例宽", width), ("高 / 比例高", height), ("单位", unit), ("默认 DPI", dpi)):
            widget.setAccessibleName(title)
            form.addRow(title, widget)
        form.addRow(error)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        form.addRow(actions)

        def fill():
            value = catalog.currentData()
            name.setText(value.name if value else "")
            width.setText(str(value.width) if value else "3")
            height.setText(str(value.height) if value else "2")
            select_data(unit, value.unit if value else Unit.MM)
            dpi.setValue(value.default_dpi if value else 300)
            error.clear()

        def save():
            previous = catalog.currentData()
            try:
                preset = SizePreset(previous.id if previous else f"size-{uuid4().hex[:16]}",
                                    name.text().strip(), width.text(), height.text(), unit.currentData(), dpi.value())
                items = ([preset if p == previous else p for p in self.custom_presets]
                         if previous else [*self.custom_presets, preset])
                self.presets_path.parent.mkdir(parents=True, exist_ok=True)
                save_presets(self.presets_path, items)
            except (ValueError, OSError) as exc:
                error.setText(str(exc))
                return
            self.custom_presets = items
            self.default_preset = preset
            self.batch.refresh_specs()
            self.mark_dirty()
            if self.editable:
                self.change_preset(preset)
            self._populate_presets()
            self._sync()
            self._message(f"已保存尺寸预设：{preset.name}")
            dialog.accept()

        catalog.currentIndexChanged.connect(fill)
        actions.accepted.connect(save)
        actions.rejected.connect(dialog.reject)
        fill()
        apply_style(dialog, self.manager.current)
        dialog.exec()

    def _setup_shortcuts(self):
        commands = {"Return": self.confirm_preferred, "Enter": self.confirm_preferred,
                    "Ctrl+Return": self.confirm_save, "Ctrl+Enter": self.confirm_save,
                    "R": self.center, "3": partial(self.change_preset, DEFAULT_PRESETS[0]),
                    "4": partial(self.change_preset, DEFAULT_PRESETS[1]),
                    "5": partial(self.change_preset, DEFAULT_PRESETS[2]),
                    "PgUp": partial(self.step, -1), "PgDown": partial(self.step, 1),
                    "Ctrl+Z": self.history, "Ctrl+Shift+Z": partial(self.history, True),
                    "G": self.grid.toggle, "H": self.show_mask.toggle, "F": self.canvas.fit_photo}
        self.shortcuts = []
        self._shortcut(self, "F5", self.refresh_library)
        for widget in (self.canvas, self.photo_list, self.filmstrip):
            for key, action in commands.items():
                self._shortcut(widget, key, action)
        for name, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            self._shortcut(self.canvas, name, partial(self.nudge, dx, dy), repeat=True)
            self._shortcut(self.canvas, f"Shift+{name}", partial(self.nudge, dx * 10, dy * 10), repeat=True)
        self.auto_export.toggled.connect(self._sync)

    def _shortcut(self, widget, key, action, repeat=False):
        shortcut = QShortcut(QKeySequence(key), widget)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.setAutoRepeat(repeat)
        shortcut.activated.connect(action)
        self.shortcuts.append(shortcut)

    def nudge(self, dx, dy):
        if self.editable and self.canvas.mode == "edit":
            self.commit_crop(move_crop(self.current.pixels, dx, dy, *self.current.size))

    def set_theme(self, theme):
        display_theme = replace(theme, font_size=self.prefs["font_points"]) if self.prefs["font_points"] else theme
        p = apply_style(self, display_theme)
        self.background.set_theme(theme)
        set_shadow(self.header_shadow, theme.shadow_strength)
        title_font(self.title, display_theme, 8)
        for item in self.headings:
            title_font(item, display_theme)
        for widget, mark, primary in self.icons:
            set_icon(widget, mark, p.accent_text if primary else p.text)
        dpr = self.devicePixelRatioF()
        self.brand.setPixmap(svg_pixmap("crop", p.text, 34, dpr))
        self.film.setPixmap(svg_pixmap("grid", p.muted, 19, dpr))
        self.empty_thumb = QIcon(svg_pixmap("photo", p.muted, 32, dpr))
        for key in self.thumbnail_keys():
            if key in self.items and key not in self.thumbnails:
                self.items[key][1].setIcon(self.empty_thumb)
        self.canvas.set_backdrop(theme.canvas_background)
        self.theme_name.setText(self.theme_name.fontMetrics().elidedText(theme.name, Qt.TextElideMode.ElideRight, 145))
        self.theme_name.setToolTip(theme.name)

    def open_editor(self):
        editor = ThemeEditor(self.manager, self)
        editor.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        editor.open()
        return editor

    def close_choice(self):
        prompt = QMessageBox(QMessageBox.Icon.Question, "退出软件", "本次编辑尚未保存。请选择退出方式。", parent=self)
        save = prompt.addButton("保存恢复副本并退出", QMessageBox.ButtonRole.AcceptRole)
        discard = prompt.addButton("不保存并退出", QMessageBox.ButtonRole.DestructiveRole)
        cancel = prompt.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        prompt.setDefaultButton(cancel)
        prompt.setEscapeButton(cancel)
        prompt.exec()
        return "save" if prompt.clickedButton() is save else "discard" if prompt.clickedButton() is discard else "cancel"

    def closeEvent(self, event):
        if self.library_token:
            self._message("正在处理照片，完成后可以退出。")
            event.ignore()
            return
        if not self.closing:
            if self.queue.active and not self.ask("后台任务正在运行", "关闭时暂停分派，并等待已开始的任务安全结束。继续？"):
                event.ignore()
                return
            choice = "save"
            if self.prefs["confirm_close"] and self.formal_dirty and any(entry.unsaved for entry in self.entries):
                choice = self.close_choice()
                if choice == "cancel":
                    event.ignore()
                    return
            self.close_discard = choice == "discard"
            self.close_keep_queue = self.queue.active or any(
                task.status == TaskStatus.RECOVERY for task in self.queue.tasks)
            self.save_release_layout()
            self.closing = True
            self.queue.pause()
            self.scan_stop.set()
            self.autosaver.stop()
            self.thumb_timer.stop()
            self.pending_preview = None
            self.scan_batches.clear()
            self.close_checkpoint_written = False
        if self.jobs.tasks:
            self._message("正在等待后台任务安全结束…")
            event.ignore()
        elif not self.close_checkpoint_written and (self.entries or self.formal_dirty):
            self.close_checkpoint_written = True
            if self.close_discard:
                if not self.close_keep_queue:
                    self.jobs.start("storage", ("close-discard", next(self.serial)), discard_recovery,
                                    self.recovery_root, self.project.project_id)
            else:
                self.checkpoint(clean=not self.formal_dirty)
            if self.jobs.tasks:
                event.ignore()
            else:
                event.accept()
        else:
            event.accept()


def discard_recovery(root, project_id):
    if not root.exists():
        return
    root = managed(root)
    for suffix in (".cropjob.bak", ".cropjob"):
        (root / (identifier(project_id) + suffix)).unlink(missing_ok=True)


def checked_preview(path, edge, stamp, cached, raw_settings=None):
    if stamp is not None:
        stamp.check(path)
    result = cached if cached is not None else (decode(path, edge) if raw_settings is None
                                               else decode(path, edge, raw_settings=raw_settings))
    if stamp is not None:
        stamp.check(path)
    return result
