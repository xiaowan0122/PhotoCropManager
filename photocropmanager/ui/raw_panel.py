"""RAW-only controls shared by the editor and protected batch operations."""

from dataclasses import replace

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QGroupBox, QVBoxLayout)

from ..imaging.raw_decoder import DEFAULT_RAW
from ..imaging.export_engine import ExportFormat
from .components import button, label


class RawPanel(QGroupBox):
    changed = Signal(object)

    def __init__(self, *, batch=False, parent=None):
        super().__init__("RAW 解码与输出", parent)
        self.setCheckable(not batch)
        self.setChecked(batch)
        self.batch = batch
        self.info = label("", "muted")
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.controls = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 25, 8, 8)
        outer.addWidget(self.info)
        form = QFormLayout()
        outer.addLayout(form)
        for key, title, items in (
            ("white_balance", "白平衡", (("相机", "camera"), ("自动", "auto"), ("日光", "daylight"))),
            ("quality", "去马赛克", (("高质量", "high"), ("标准", "standard"))),
            ("highlights", "高光", (("裁切", "clip"), ("混合", "blend"))),
            ("preview", "预览", (("精确", "accurate"), ("快速（回退精确）", "fast"))),
            ("depth", "TIFF 位深", (("8 位", 8), ("16 位", 16))),
            ("compression", "16 位 TIFF", (("Deflate 无损", "deflate"), ("无压缩", "none"))),
        ):
            control = QComboBox()
            control.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            control.setMinimumContentsLength(5)
            control.setAccessibleName(title)
            if key == "preview":
                control.setToolTip("快速策略只有几何一致性通过验证后才会用于裁剪；否则使用精确预览。")
            for name, value in items:
                control.addItem(name, value)
            control.currentIndexChanged.connect(self._emit)
            form.addRow(label(title, "muted"), control)
            self.controls[key] = control
        self.auto = QCheckBox("自动亮度")
        self.auto.toggled.connect(self._emit)
        self.exposure = QDoubleSpinBox()
        self.exposure.setRange(-2, 3)
        self.exposure.setDecimals(2)
        self.exposure.setSingleStep(.25)
        self.exposure.setSuffix(" EV")
        self.exposure.valueChanged.connect(self._emit)
        self.exposure.setAccessibleName("线性 RAW 曝光补偿")
        form.insertRow(1, self.auto)
        form.insertRow(2, label("曝光", "muted"), self.exposure)
        self.notes = label("sRGB · 应用相机方向", "muted")
        outer.addWidget(self.notes)
        self.reset_button = button("恢复 RAW 默认")
        self.reset_button.clicked.connect(self.reset)
        outer.addWidget(self.reset_button)
        self.parts = (*self.controls.values(), self.auto, self.exposure, self.info, self.notes,
                      self.reset_button, *(form.labelForField(w) for w in (*self.controls.values(), self.exposure)))
        if not batch:
            self.toggled.connect(self._show_parts)
            self._show_parts(False)

    def _show_parts(self, show):
        for child in self.parts:
            child.setVisible(show)

    def value(self):
        return replace(DEFAULT_RAW, **{key: control.currentData() for key, control in self.controls.items()},
                       auto_bright=self.auto.isChecked(), exposure_ev=self.exposure.value())

    def _emit(self, *_):
        self.changed.emit(self.value())

    def reset(self):
        self._set_values(DEFAULT_RAW)
        self._emit()

    def _set_values(self, value):
        for key, control in self.controls.items():
            with QSignalBlocker(control):
                control.setCurrentIndex(control.findData(getattr(value, key)))
        with QSignalBlocker(self.auto), QSignalBlocker(self.exposure):
            self.auto.setChecked(value.auto_bright)
            self.exposure.setValue(value.exposure_ev)

    def sync(self, entry, decoded=None):
        settings = entry.edit.raw if entry and entry.edit else None
        self.setVisible(settings is not None)
        if settings is None:
            return
        self._set_values(settings)
        tiff = entry.edit.options.format is ExportFormat.TIFF
        self.controls["depth"].setEnabled(tiff)
        self.controls["compression"].setEnabled(tiff and settings.depth == 16)
        details = decoded if decoded is not None else entry.info
        meta = details.raw
        text = " · ".join(n for n in (meta.make, meta.model) if n) or "相机、型号未知"
        if details.captured_at:
            text += f"\n{details.captured_at}"
        if meta.iso:
            text += f" · ISO {meta.iso:g}"
        if meta.aperture:
            text += f" · f/{meta.aperture:g}"
        if meta.shutter:
            text += f" · {meta.shutter:.4g}s"
        if meta.focal_length:
            text += f" · {meta.focal_length:g}mm"
        text += f"\n传感器 {meta.sensor_size[0]}×{meta.sensor_size[1]} · 有效 {meta.active_size[0]}×{meta.active_size[1]}"
        if meta.embedded_size:
            text += f" · 内嵌 {meta.embedded_size[0]}×{meta.embedded_size[1]}"
        text += f"\nRGB {details.width}×{details.height} · 方向 {details.exif_orientation}"
        self.info.setText(text)
        self.info.setToolTip(f"{meta.backend}\nRAW 采样位深：{meta.camera_bits or '未知'}\n编码：{meta.encoding or '未知'}\n"
                             f"相机白平衡：{meta.white_balance or '未知'}")


def batch_raw_dialog(parent):
    dialog = QDialog(parent)
    dialog.setWindowTitle("批量 RAW 参数")
    layout = QVBoxLayout(dialog)
    panel = RawPanel(batch=True)
    panel.info.setText("应用到当前批量范围中的 RAW。16 位设置只对 TIFF 输出生效。")
    layout.addWidget(panel)
    protected = QCheckBox("包括已编辑、确认或导出的照片")
    layout.addWidget(protected)
    choices = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    choices.accepted.connect(dialog.accept)
    choices.rejected.connect(dialog.reject)
    layout.addWidget(choices)
    return (panel.value(), protected.isChecked()) if dialog.exec() else None


def render_key(settings):
    if settings is None:
        return None
    return (settings.config_version, settings.white_balance, settings.auto_bright, settings.exposure_ev, settings.quality,
            settings.highlights, settings.orientation, settings.color, settings.preview)

