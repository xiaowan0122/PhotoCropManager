"""Consistent gradient geometry, painting and optional short crossfade."""

from math import cos, radians, sin

from PySide6.QtCore import Property, QEasingCurve, QPointF, QPropertyAnimation, QRectF
from PySide6.QtGui import QColor, QLinearGradient, QPainter
from PySide6.QtWidgets import QWidget

from .palette_utils import stops


def gradient_points(width, height, angle) -> tuple[QPointF, QPointF]:
    """0° left→right, 90° top→bottom, positive clockwise in screen coordinates."""
    direction = QPointF(cos(radians(angle % 360)), sin(radians(angle % 360)))
    extent = (width * abs(direction.x()) + height * abs(direction.y())) / 2
    center = QPointF(width / 2, height / 2)
    return center - direction * extent, center + direction * extent


def paint_background(painter, rect, theme):
    if theme.background_mode == "solid":
        painter.fillRect(rect, QColor(theme.start_color))
        return
    start, end = gradient_points(rect.width(), rect.height(), theme.gradient_angle)
    gradient = QLinearGradient(start + rect.topLeft(), end + rect.topLeft())
    for position, color in stops(theme):
        gradient.setColorAt(position, QColor(color))
    painter.fillRect(rect, gradient)


class GradientWidget(QWidget):
    def __init__(self, parent=None, *, animate=False):
        super().__init__(parent)
        self.theme = self._previous = None
        self._fraction = 1.0
        self._animate = animate
        self._animation = QPropertyAnimation(self, b"fraction", self)
        self._animation.setDuration(150)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.finished.connect(self._finish)

    def _finish(self):
        self._previous = None

    @Property(float)
    def fraction(self):
        return self._fraction

    @fraction.setter
    def fraction(self, value):
        self._fraction = value
        self.update()

    def set_theme(self, theme):
        self._animation.stop()
        self._previous, self.theme = self.theme, theme
        if self._animate and self.isVisible() and theme.animation_enabled and self._previous:
            self._animation.start()
        else:
            self._finish()
            self.fraction = 1.0

    def paintEvent(self, event):
        if self.theme is None:
            return
        painter = QPainter(self)
        rect = QRectF(self.rect())
        if self._previous:
            paint_background(painter, rect, self._previous)
            painter.setOpacity(self._fraction)
        paint_background(painter, rect, self.theme)
