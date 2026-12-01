"""Live sample of the same UI tokens consumed by the real main window."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QProgressBar, QSlider, QVBoxLayout, QWidget

from ..ui.components import button, label, panel, svg_pixmap, title_font
from .gradient_widget import GradientWidget
from .palette_utils import contrast, foreground
from .theme_generator import apply_style, make_shadow, set_shadow


class ThemePreview(GradientWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(238)
        base = QVBoxLayout(self)
        base.setContentsMargins(12, 12, 12, 12)
        card = panel()
        base.addWidget(card)
        self.shadow = make_shadow(card)
        form = QVBoxLayout(card)
        form.setContentsMargins(10, 10, 10, 10)
        self.title = label("照片工作台")
        form.addWidget(self.title)
        self.canvas = QWidget()
        self.canvas.setProperty("classRole", "canvas")
        canvas_layout = QHBoxLayout(self.canvas)
        self.photo = label("")
        self.photo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        canvas_layout.addWidget(self.photo)
        form.addWidget(self.canvas)
        controls = QHBoxLayout()
        combo = QComboBox()
        combo.addItems(["三寸", "四寸", "五寸"])
        controls.addWidget(combo, 1)
        form.addLayout(controls)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setAccessibleName("样例滑块")
        slider.setValue(65)
        form.addWidget(slider)
        grid = QCheckBox("辅助线")
        grid.setChecked(True)
        form.addWidget(grid)
        progress = QProgressBar()
        progress.setTextVisible(False)
        progress.setValue(63)
        form.addWidget(progress)
        form.addWidget(button("强调按钮", primary=True))
        self.notice = label("", "warning", wrap=True)
        form.addWidget(self.notice)

    def set_theme(self, theme):
        if self.theme == theme:
            return
        colors = apply_style(self, theme)
        set_shadow(self.shadow, theme.shadow_strength)
        title_font(self.title, theme)
        self.photo.setPixmap(svg_pixmap("photo", foreground((theme.canvas_background,)), 23,
                                        self.devicePixelRatioF()))
        self.notice.setText("自定义文字可能不够清晰，建议切换为自动。"
                            if theme.text_color_mode == "custom"
                            and contrast(colors.text, colors.surface) < 4.5 else "")
        self.notice.setVisible(bool(self.notice.text()))
        super().set_theme(theme)
