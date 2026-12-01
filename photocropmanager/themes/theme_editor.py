"""Three-column theme editor with independent preview and commit actions."""

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFontComboBox, QFormLayout, QHBoxLayout,
    QInputDialog, QMessageBox, QPushButton, QSlider, QSpinBox, QSplitter, QVBoxLayout, QWidget,
)
from PySide6.QtGui import QFont

from ..ui.components import button, label, panel, scroll_area, title_font
from .color_picker import ColorPicker, RecentColors, paint_swatch
from .gradient_widget import GradientWidget
from .theme_generator import apply_style
from .theme_preview import ThemePreview
from .theme_validator import ThemeError, ThemeValidator

COLOR_LABELS = {
    "start_color": "起始色 / 纯色", "middle_color": "中间色", "end_color": "结束色",
    "accent_color": "强调色", "panel_color": "面板色", "text_color": "文字色",
    "canvas_background": "裁剪画布",
}


def column():
    card = panel()
    body = QWidget()
    items = QVBoxLayout(body)
    items.setContentsMargins(2, 2, 6, 2)
    items.setSpacing(8)
    outer = QVBoxLayout(card)
    outer.setContentsMargins(10, 10, 7, 10)
    scroller = scroll_area(body)
    scroller.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    outer.addWidget(scroller)
    return card, items


class ThemeCard(QPushButton):
    def __init__(self, theme):
        super().__init__()
        self.setAccessibleName(theme.name)
        self.setCheckable(True)
        self.setMinimumHeight(42)
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 4, 6, 4)
        swatch = GradientWidget()
        swatch.setFixedSize(30, 22)
        swatch.set_theme(theme)
        swatch.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(swatch)
        caption = label(theme.name, wrap=True)
        caption.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(caption, 1)
        self.caption = caption

    def set_selected(self, selected, foreground):
        self.setChecked(selected)
        self.caption.setStyleSheet(f"color: {foreground};" if selected else "")


class ThemeEditor(QDialog):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.setWindowTitle("主题美化 · PhotoCropManager")
        self.resize(1035, 740)
        self.setMinimumSize(730, 450)
        self.manager = manager
        self.snapshot = manager.applied
        self.draft = self.snapshot
        self._loading = False
        self._recent = []
        self._cards = {}
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(42)
        self.timer.timeout.connect(self.flush_preview)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(9)
        self.heading = label("主题美化")
        root.addWidget(self.heading)
        self.hint = label("选择主题立即预览。保存更新主题库；应用决定下次启动的外观。", "muted", wrap=True)
        root.addWidget(self.hint)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        root.addWidget(split, 1)

        library, self.library = column()
        library.setMinimumWidth(150)
        split.addWidget(library)
        settings, self.settings = column()
        settings.setMinimumWidth(232)
        split.addWidget(settings)
        right, preview = column()
        right.setMinimumWidth(254)
        split.addWidget(right)
        split.setSizes([192, 422, 370])
        split.setStretchFactor(1, 2)
        split.setStretchFactor(2, 1)

        self._build_settings()
        preview.addWidget(label("实时界面预览"))
        self.sample = ThemePreview()
        preview.addWidget(self.sample)
        preview.addWidget(label("颜色选择器"))
        self.target = QComboBox()
        for field, name in COLOR_LABELS.items():
            self.target.addItem(name, field)
        self.target.currentIndexChanged.connect(self._target_changed)
        preview.addWidget(self.target)
        self.picker = ColorPicker()
        self.picker.color_changed.connect(self._color_changed)
        preview.addWidget(self.picker)
        preview.addWidget(label("最近使用颜色"))
        self.recent_widget = RecentColors()
        self.recent_widget.chosen.connect(lambda color: self.picker.set_color(color, notify=True))
        preview.addWidget(self.recent_widget)
        preview.addStretch()

        self.info = label("", "status", wrap=True)
        root.addWidget(self.info)
        library_ops = QHBoxLayout()
        for name, method in (("新建", self.new_theme), ("复制", self.copy_theme),
                             ("重命名", self.rename_theme), ("删除", self.delete_theme),
                             ("导入 JSON", self.import_theme), ("导出 JSON", self.export_theme)):
            control = self._action(name, method)
            if method == self.rename_theme:
                self.rename_button = control
            if method == self.delete_theme:
                self.delete_button = control
            library_ops.addWidget(control)
        library_ops.addStretch()
        root.addLayout(library_ops)
        commit = QHBoxLayout()
        commit.addWidget(self._action("恢复默认", self.restore_default))
        commit.addStretch()
        commit.addWidget(self._action("保存到主题库", self.save_theme))
        commit.addWidget(self._action("应用", self.apply_theme, primary=True))
        commit.addWidget(self._action("关闭 / 取消修改", self.reject))
        root.addLayout(commit)
        self._set_chrome()
        self._build_catalog()
        self._load(self.draft)
        self.resize(min(1035, self.screen().availableGeometry().width()),
                    min(740, self.screen().availableGeometry().height() - 45))

    def _action(self, name, method, *, primary=False):
        control = button(name, primary=primary)
        control.setAutoDefault(False)
        control.clicked.connect(method)
        return control

    def _set_chrome(self):
        self.chrome = apply_style(self, self.manager.applied)
        title_font(self.heading, self.manager.applied, 9)

    def _build_settings(self):
        self.settings.addWidget(label("外观参数"))
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.settings.addLayout(form)
        self.controls = {}

        def add(title, key, control, signal):
            self.controls[key] = control
            control.setAccessibleName(title)
            form.addRow(title, control)
            signal.connect(self._fields_changed)

        def combo(title, key, options):
            widget = QComboBox()
            for caption, value in options:
                widget.addItem(caption, value)
            add(title, key, widget, widget.currentIndexChanged)

        def spin(title, key, lo, hi, suffix=""):
            widget = QSpinBox()
            widget.setRange(lo, hi)
            widget.setSuffix(suffix)
            add(title, key, widget, widget.valueChanged)

        combo("背景模式", "background_mode", (("纯色", "solid"), ("双色渐变", "gradient_two"),
                                            ("三色渐变", "gradient_three")))
        spin("渐变角度", "gradient_angle", 0, 360, "°")
        angles = QHBoxLayout()
        for name, angle in (("水平", 0), ("垂直", 90), ("对角", 135)):
            angles.addWidget(self._action(name, lambda _=False, n=angle: self.controls["gradient_angle"].setValue(n)))
        form.addRow("角度预设", angles)
        self.angles = angles
        self.swatches = {}
        for field, name in COLOR_LABELS.items():
            swatch = self._action("", lambda _=False, f=field: self._focus_color(f))
            swatch.setAccessibleName(name)
            self.swatches[field] = swatch
            form.addRow(name, swatch)
        alpha = QSlider(Qt.Orientation.Horizontal)
        alpha.setRange(0, 100)
        self.alpha_label = label("80%")
        alpha.valueChanged.connect(lambda value: self.alpha_label.setText(f"{value}%"))
        alpha_line = QHBoxLayout()
        alpha_line.addWidget(alpha, 1)
        alpha_line.addWidget(self.alpha_label)
        form.addRow("面板不透明度", alpha_line)
        alpha.setAccessibleName("面板不透明度")
        self.controls["panel_opacity"] = alpha
        alpha.valueChanged.connect(self._fields_changed)
        spin("面板圆角", "panel_radius", 0, 24, " px")
        spin("按钮圆角", "button_radius", 0, 24, " px")
        combo("阴影强度", "shadow_strength", (("关闭", "none"), ("轻微", "light"), ("中等", "medium")))
        combo("文字颜色", "text_color_mode", (("自动适配", "auto"), ("自定义", "custom")))
        fonts = QFontComboBox()
        fonts.setMinimumContentsLength(8)
        fonts.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        add("字体", "font_family", fonts, fonts.currentFontChanged)
        spin("字号", "font_size", 9, 22, " px")
        animated = QCheckBox("启用过渡动画")
        add("动画", "animation_enabled", animated, animated.toggled)
        self.settings.addStretch()

    def _build_catalog(self):
        while self.library.count():
            item = self.library.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        self._cards.clear()
        for title, collection in (("内置主题", self.manager.builtins), ("自定义主题", self.manager.custom)):
            self.library.addWidget(label(title))
            if not collection:
                self.library.addWidget(label("还没有自定义主题", "muted", wrap=True))
            for theme in collection:
                card = ThemeCard(theme)
                card.clicked.connect(lambda _=False, selected=theme: self._select(selected))
                self.library.addWidget(card)
                self._cards[theme.id] = card
        self.library.addStretch()

    def _select(self, theme):
        self._recent.clear()
        self._load(theme)

    def _load(self, theme):
        self._loading = True
        self.draft = theme
        try:
            for key, widget in self.controls.items():
                value = getattr(theme, key)
                if isinstance(widget, QFontComboBox):
                    widget.setCurrentFont(QFont(value))
                elif isinstance(widget, QComboBox):
                    widget.setCurrentIndex(widget.findData(value))
                elif isinstance(widget, QCheckBox):
                    widget.setChecked(value)
                else:
                    widget.setValue(round(value * 100) if key == "panel_opacity" else value)
            for key, widget in self.swatches.items():
                color = getattr(theme, key)
                widget.setText(color)
                paint_swatch(widget, color)
            self._target_changed()
            self._update_recent()
            self._mark_cards()
            self.info.setText(f"正在预览：{theme.name} · 已应用：{self.manager.applied.name}")
        finally:
            self._loading = False
        self._availability()
        self._schedule()

    def _mark_cards(self):
        for key, card in self._cards.items():
            card.set_selected(key == self.draft.id, self.chrome.accent_text)
        custom = self.draft.id in {item.id for item in self.manager.custom}
        self.rename_button.setEnabled(custom)
        self.delete_button.setEnabled(custom)

    def _availability(self):
        mode = self.draft.background_mode
        self.controls["gradient_angle"].setEnabled(mode != "solid")
        for index in range(self.angles.count()):
            self.angles.itemAt(index).widget().setEnabled(mode != "solid")
        for key, enabled in (("middle_color", mode == "gradient_three"), ("end_color", mode != "solid"),
                             ("text_color", self.draft.text_color_mode == "custom")):
            self.swatches[key].setEnabled(enabled)
            self.target.model().item(self.target.findData(key)).setEnabled(enabled)
        current = self.target.model().item(self.target.currentIndex())
        if current is not None and not current.isEnabled():
            self.target.setCurrentIndex(0)

    def _fields_changed(self, *_):
        if self._loading:
            return
        updates = {}
        trigger = self.sender()
        for key, widget in self.controls.items():
            if isinstance(widget, QFontComboBox):
                if trigger is widget:
                    updates[key] = widget.currentFont().family()
            elif isinstance(widget, QComboBox):
                updates[key] = widget.currentData()
            elif isinstance(widget, QCheckBox):
                updates[key] = widget.isChecked()
            elif key == "panel_opacity":
                if trigger is widget:
                    updates[key] = widget.value() / 100
            else:
                updates[key] = widget.value()
        try:
            self.draft = ThemeValidator.validate(replace(self.draft, **updates).to_dict())
        except ThemeError as exc:
            self.info.setText(str(exc))
            return
        self._availability()
        self._schedule()

    def _target_changed(self, *_):
        current = self.target.currentData()
        if current is not None:
            self.picker.set_color(getattr(self.draft, current))

    def _focus_color(self, field):
        self.target.setCurrentIndex(self.target.findData(field))
        self.picker.hex.setFocus()
        self.picker.hex.selectAll()

    def _color_changed(self, color):
        key = self.target.currentData()
        self.draft = replace(self.draft, **{key: color})
        self.swatches[key].setText(color)
        paint_swatch(self.swatches[key], color)
        self._recent = [color, *(item for item in self._recent if item != color)][:12]
        self._update_recent()
        self._schedule()

    def _update_recent(self):
        self.recent_widget.populate(tuple(dict.fromkeys((*self._recent, *self.manager.recent)))[:12])

    def _schedule(self):
        self.timer.start()

    def flush_preview(self):
        self.timer.stop()
        self.sample.set_theme(self.draft)
        self.manager.preview(self.draft)

    def _perform(self, method):
        try:
            return method()
        except (OSError, ThemeError, RuntimeError) as exc:
            QMessageBox.warning(self, "主题操作未完成", str(exc))
            return None

    def _ask_name(self, suggested):
        name, ok = QInputDialog.getText(self, "主题名称", "输入名称（重名时自动编号）", text=suggested)
        return name if ok else None

    def _save(self, *, new=False, name=None, theme=None):
        if new and name is None:
            return
        item = self._perform(lambda: self.manager.save(theme or self.draft, new=new, name=name))
        if item is not None:
            self._build_catalog()
            self._load(item)
            self.info.setText(f"已保存「{item.name}」到主题库。启动主题仍为「{self.manager.applied.name}」。")

    def new_theme(self):
        self._save(new=True, name=self._ask_name("新主题"), theme=self.manager.default)

    def copy_theme(self):
        self._save(new=True, name=self._ask_name(self.draft.name[:37] + " 副本"))

    def rename_theme(self):
        name = self._ask_name(self.draft.name)
        if name is not None:
            stored = next((item for item in self.manager.custom if item.id == self.draft.id), None)
            if stored is None:
                return
            draft = self.draft
            renamed = self._perform(lambda: self.manager.save(stored, name=name))
            if renamed is not None:
                self._build_catalog()
                self._load(replace(draft, name=renamed.name))
                self.info.setText(f"已经重命名为「{renamed.name}」。")

    def save_theme(self):
        if self.draft.id in {item.id for item in self.manager.custom}:
            answer = QMessageBox.question(self, "覆盖已保存主题", f"更新主题库中的「{self.draft.name}」？")
            if answer == QMessageBox.StandardButton.Yes:
                self._save()
        else:
            self.copy_theme()

    def _apply(self, theme):
        def apply():
            self.manager.apply(theme, self._recent)
            return True

        if self._perform(apply):
            self._recent.clear()
            self._set_chrome()
            self._load(theme)
            self.info.setText(f"已应用「{theme.name}」。下次启动将恢复此主题。")

    def apply_theme(self):
        self._apply(self.draft)

    def restore_default(self):
        self._recent.clear()
        self._apply(self.manager.default)

    def delete_theme(self):
        key = self.draft.id
        note = " 正在使用此主题，删除后将恢复默认。" if key == self.manager.applied.id else ""
        answer = QMessageBox.question(self, "删除自定义主题", f"删除「{self.draft.name}」？{note}")
        if answer == QMessageBox.StandardButton.Yes:
            def delete():
                self.manager.delete(key)
                return True
            if self._perform(delete):
                self._set_chrome()
                self._build_catalog()
                self._load(self.manager.applied)
                self.info.setText("已删除自定义主题。")

    def import_theme(self):
        filename, _ = QFileDialog.getOpenFileName(self, "导入主题", "", "主题 JSON (*.json)")
        if filename:
            item = self._perform(lambda: self.manager.import_theme(Path(filename)))
            if item is not None:
                self._build_catalog()
                self._load(item)
                self.info.setText(f"已将「{item.name}」导入为独立主题。")

    def export_theme(self):
        filename, _ = QFileDialog.getSaveFileName(self, "导出当前草稿", str(self.manager.storage.directory("themes") / "theme.json"), "主题 JSON (*.json)")
        if filename:
            path = Path(filename)
            if not path.suffix:
                path = path.with_suffix(".json")
            def export():
                self.manager.export_theme(self.draft, path)
                return True
            if self._perform(export):
                self.info.setText(f"已导出「{self.draft.name}」。")

    def done(self, result):
        self.timer.stop()
        self.manager.cancel_preview()
        super().done(result)
