"""One reusable HEX/RGB/visual color editor and a bounded recent palette."""

from PySide6.QtCore import Qt, Signal, QSignalBlocker
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractSpinBox, QColorDialog, QGridLayout, QHBoxLayout, QLineEdit, QSizePolicy,
    QSpinBox, QVBoxLayout, QWidget,
)

from ..ui.components import button, label
from .palette_utils import foreground, rgb
from .theme_validator import ThemeError, ThemeValidator


def paint_swatch(widget, color):
    widget.setStyleSheet(f"background: {color}; color: {foreground((color,))};")


class ColorPicker(QWidget):
    color_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.color = "#FFFFFF"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        line = QHBoxLayout()
        self.hex = QLineEdit()
        self.hex.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.hex.setMinimumWidth(72)
        self.hex.setAccessibleName("HEX 颜色")
        self.hex.setMaxLength(7)
        self.hex.editingFinished.connect(self._hex_edited)
        line.addWidget(self.hex, 1)
        self.visual = button("选色…")
        self.visual.clicked.connect(self._pick)
        line.addWidget(self.visual)
        layout.addLayout(line)
        channels = QGridLayout()
        self.channels = []
        for index, channel in enumerate("RGB"):
            spin = QSpinBox()
            spin.setRange(0, 255)
            spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            spin.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            spin.setMinimumWidth(45)
            spin.setAccessibleName(f"{channel} 通道")
            spin.valueChanged.connect(self._rgb_edited)
            channels.addWidget(label(channel), 0, index)
            channels.addWidget(spin, 1, index)
            self.channels.append(spin)
        layout.addLayout(channels)
        self.error = label("", "error", wrap=True)
        self.error.hide()
        layout.addWidget(self.error)
        self.set_color(self.color)

    def set_color(self, color, *, notify=False):
        color = ThemeValidator.color(color)
        changed = color != self.color
        self.color = color
        self.hex.setText(color)
        for spin, value in zip(self.channels, rgb(color), strict=True):
            with QSignalBlocker(spin):
                spin.setValue(value)
        paint_swatch(self.visual, color)
        self.error.hide()
        if changed and notify:
            self.color_changed.emit(color)

    def _hex_edited(self):
        try:
            self.set_color(self.hex.text().strip(), notify=True)
        except ThemeError:
            self.error.setText("请输入 6 位 HEX，例如 #71AD96。")
            self.error.show()

    def _rgb_edited(self):
        self.set_color([spin.value() for spin in self.channels], notify=True)

    def _pick(self):
        picked = QColorDialog.getColor(QColor(self.color), self, "选择颜色",
                                      QColorDialog.ColorDialogOption.DontUseNativeDialog)
        if picked.isValid():
            self.set_color(picked.name(), notify=True)


class RecentColors(QWidget):
    chosen = Signal(str)

    def __init__(self):
        super().__init__()
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.swatches = []
        for index in range(12):
            item = button(" ")
            item.setFixedWidth(26)
            item.clicked.connect(lambda _=False, target=item: self.chosen.emit(target.property("hex")))
            layout.addWidget(item, index // 6, index % 6)
            self.swatches.append(item)
        self.empty = label("还没有记录", "muted")
        layout.addWidget(self.empty, 0, 0, 1, 6)

    def populate(self, colors):
        self.empty.setVisible(not colors)
        for index, item in enumerate(self.swatches):
            item.setVisible(index < len(colors))
            if index < len(colors):
                color = colors[index]
                item.setProperty("hex", color)
                item.setToolTip(color)
                item.setAccessibleName(f"最近使用 {color}")
                paint_swatch(item, color)
