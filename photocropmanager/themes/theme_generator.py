"""Only validated design tokens are interpolated into these Qt styles."""

from pathlib import Path

from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QGraphicsDropShadowEffect

from .palette_utils import build_palette, luminance, mix, rgb

SPACING = 10
from ..resources import ASSETS


def asset(file):
    return f'url("{(ASSETS / file).as_posix()}")'


def theme_styles(theme, p=None):
    p = p or build_palette(theme)
    panel = (p.panel_underlay or
             "rgba({}, {}, {}, {})".format(*rgb(theme.panel_color), round(theme.panel_opacity * 255)))
    radius, button_radius = theme.panel_radius, theme.button_radius
    focus = p.text if theme.text_color_mode == "auto" else p.border
    input_text = p.text if theme.text_color_mode == "custom" else (
        "#F6F8FC" if p.dark else "#182822")
    disabled_fill = mix(p.surface, p.border, .16)
    arrow_tone = "light" if p.dark else "dark"
    up = asset(f"chevron_up_{arrow_tone}.svg")
    down = asset(f"chevron_down_{arrow_tone}.svg")
    check = asset(f"check_{'dark' if luminance(p.accent_text) < .18 else 'light'}.svg")
    return f"""
    QWidget {{ color: {p.text}; }}
    QDialog {{ background: {p.surface}; }}
    QWidget#releaseSettingsPage {{ background: {p.surface}; }}
    QTabWidget#releaseTabs::pane {{ background: {p.surface}; border: 1px solid {p.border};
      border-radius: {min(radius, 8)}px; top: -1px; }}
    QTabBar::tab {{ background: {mix(p.surface, p.text, 0.07)}; color: {input_text};
      border: 1px solid {p.border}; border-top-left-radius: 5px; border-top-right-radius: 5px;
      margin-right: 3px; padding: 5px 10px; }}
    QTabBar::tab:selected {{ background: {p.accent}; color: {p.accent_text}; border-color: {p.accent}; }}
    QTabBar::tab:!selected:hover {{ background: {mix(p.surface, p.text, 0.14)}; }}
    QWidget[classRole="panel"] {{ background: {panel}; border-radius: {radius}px; }}
    QWidget[classRole="canvas"] {{ background: {theme.canvas_background}; border-radius: {min(radius, 12)}px; }}
    QWidget[classRole="scrollBody"], QScrollArea {{ background: transparent; border: none; }}
    QLabel {{ background: transparent; }}
    QLabel[tone="muted"] {{ color: {p.muted}; }}
    QLabel[tone="status"] {{ color: {p.status}; }}
    QLabel[tone="warning"] {{ color: {p.warning}; }}
    QLabel[tone="error"] {{ color: {p.error}; }}
    QPushButton, QToolButton, QLineEdit, QComboBox, QAbstractSpinBox {{
      background: {p.surface}; color: {input_text}; border: 1px solid {p.border};
      border-radius: {button_radius}px; padding: 5px 10px; min-height: 21px; }}
    QPushButton:hover, QToolButton:hover {{ background: {mix(p.surface, p.accent, 0.23)}; }}
    QPushButton:pressed, QToolButton:pressed {{ background: {mix(p.surface, p.accent, 0.38)}; }}
    QPushButton:focus, QToolButton:focus, QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus {{
      border-color: {focus}; }}
    QPushButton[primary="true"], QToolButton[primary="true"], QPushButton:checked {{
      background: {p.accent}; color: {p.accent_text}; border-color: {p.accent}; }}
    QPushButton[primary="true"]:hover, QPushButton:checked:hover {{
      background: {p.hover}; color: {p.accent_text}; }}
    QPushButton[primary="true"]:pressed, QPushButton:checked:pressed {{
      background: {p.pressed}; color: {p.accent_text}; }}
    QPushButton:disabled, QToolButton:disabled, QComboBox:disabled, QLineEdit:disabled {{
      color: {p.disabled}; background: {disabled_fill}; border-color: {mix(p.surface, p.border, .52)}; }}
    QComboBox {{ padding-right: 26px; }}
    QComboBox::drop-down {{ width: 22px; subcontrol-origin: padding; subcontrol-position: top right;
      border: none; background: transparent; }}
    QComboBox::down-arrow {{ image: {down}; width: 12px; height: 12px; }}
    QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ border: none; background: transparent; }}
    QAbstractSpinBox::up-arrow {{ image: {up}; width: 10px; height: 10px; }}
    QAbstractSpinBox::down-arrow {{ image: {down}; width: 10px; height: 10px; }}
    QComboBox QAbstractItemView {{ background: {p.surface}; color: {input_text}; border: 1px solid {p.border};
      selection-background-color: {p.accent}; selection-color: {p.accent_text}; }}
    QGroupBox {{ border: 0; }}
    QSlider::groove:horizontal {{ background: {p.border}; height: 5px; border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {p.accent}; border-radius: 2px; }}
    QSlider::handle:horizontal {{ width: 14px; margin: -5px 0; border-radius: 7px;
      background: {p.accent}; border: 1px solid {p.text}; }}
    QSlider::handle:horizontal:disabled, QSlider::sub-page:horizontal:disabled {{
      background: {p.border}; border-color: {p.disabled}; }}
    QCheckBox::indicator {{ width: 15px; height: 15px; background: {p.surface};
      border: 1px solid {p.border}; border-radius: 4px; }}
    QCheckBox::indicator:checked {{ background: {p.accent}; border: 1px solid {p.border}; image: {check}; }}
    QCheckBox::indicator:hover, QCheckBox::indicator:focus {{ border-color: {focus}; }}
    QCheckBox::indicator:disabled {{ background: {disabled_fill}; border-color: {p.border}; }}
    QCheckBox:disabled {{ color: {p.disabled}; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 1px; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 1px; }}
    QScrollBar::handle {{ background: {p.border}; border-radius: 4px; min-height: 25px; min-width: 25px; }}
    QScrollBar::handle:hover {{ background: {p.accent}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QProgressBar {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 5px;
      min-height: 9px; text-align: center; color: {input_text}; }}
    QProgressBar::chunk {{ background: {p.accent}; border-radius: 4px; }}
    QSplitter::handle {{ background: transparent; }}
    QSplitter::handle:hover {{ background: {p.accent}; border-radius: 2px; }}
    QTableView, QPlainTextEdit, QMenu {{ background: {p.surface}; color: {input_text};
      border: 1px solid {p.border}; border-radius: {min(button_radius, 5)}px;
      selection-background-color: {p.accent}; selection-color: {p.accent_text}; }}
    QTableView {{ alternate-background-color: {mix(p.surface, input_text, 0.06)};
      gridline-color: {mix(p.surface, p.border, 0.67)}; }}
    QTableView::item {{ padding-left: 4px; padding-right: 4px; }}
    QTableView::item:selected, QMenu::item:selected {{ background: {p.accent}; color: {p.accent_text}; }}
    QHeaderView, QTableCornerButton::section {{ background: {p.surface}; }}
    QHeaderView::section {{ background: {mix(p.surface, input_text, 0.09)}; color: {input_text};
      border: 0; border-right: 1px solid {p.border}; border-bottom: 1px solid {p.border}; padding: 5px; }}
    QListWidget {{ color: {input_text}; background: {p.surface}; border: 1px solid {p.border};
      border-radius: {button_radius}px; }}
    QListWidget::item {{ padding: 4px; }}
    QListWidget::item:selected {{ color: {p.accent_text}; background: {p.accent}; }}
    """


def apply_style(widget, theme):
    p = build_palette(theme)
    font = QFont(theme.font_family)
    font.setPixelSize(theme.font_size)
    widget.setFont(font)
    widget.setStyleSheet(theme_styles(theme, p))
    return p


def make_shadow(widget):
    effect = QGraphicsDropShadowEffect(widget)
    widget.setGraphicsEffect(effect)
    return effect


def set_shadow(effect, strength):
    effect.setEnabled(strength != "none")
    effect.setBlurRadius(23 if strength == "medium" else 14)
    effect.setOffset(0, 5 if strength == "medium" else 3)
    effect.setColor(QColor(15, 23, 34, 63 if strength == "medium" else 32))
