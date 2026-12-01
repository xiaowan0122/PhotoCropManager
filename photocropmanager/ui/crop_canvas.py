"""Display and gestures for the EXIF-oriented, half-open source rectangle."""

from math import hypot

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QGraphicsScene, QGraphicsView

from ..imaging.crop_engine import Corner, move_crop, resize_crop
from ..imaging.crop_model import CropError
from ..themes.palette_utils import foreground

KEYS = Qt.Key
MODS = Qt.KeyboardModifier
BUTTON = Qt.MouseButton
LEVELS = (25, 50, 100, 200, 400)


class CropCanvas(QGraphicsView):
    crop_preview = Signal(object)
    crop_committed = Signal(object)
    mode_changed = Signal(str)
    zoom_changed = Signal(int)
    interaction_finished = Signal()

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setMinimumHeight(95)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("照片裁剪画布")
        self.setAcceptDrops(False)
        self.viewport().setAcceptDrops(False)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.mapping, self.crop = None, None
        self.pixmap = QPixmap()
        self.mode, self.zoom = "edit", 0
        self.grid, self.mask, self.opacity = True, True, 65
        self.backdrop = QColor("#808080")
        self.placeholder = "导入照片或将照片拖到此处"
        self._gesture, self._pan, self._space = None, None, False
        self._before_result = None

    @property
    def image_rect(self):
        return QRectF(0, 0, *self.mapping.preview_size) if self.mapping else QRectF()

    @property
    def interacting(self):
        return self._gesture is not None or self._pan is not None

    @property
    def crop_scene_rect(self):
        if self.crop is None or self.mapping is None:
            return QRectF()
        l, t = self.mapping.source_to_preview(self.crop.left, self.crop.top)
        r, b = self.mapping.source_to_preview(self.crop.right, self.crop.bottom)
        return QRectF(l, t, r - l, b - t)

    def source_at(self, pos):
        p = self.mapToScene(pos)
        return self.mapping.scene_to_source(p.x(), p.y())

    def set_backdrop(self, color):
        self.backdrop = QColor(color)
        self.viewport().update()

    def clear_photo(self, text):
        self._gesture = self._pan = None
        self._space = False
        self._before_result = None
        self.mapping, self.crop, self.pixmap = None, None, QPixmap()
        self.placeholder = text
        self.setSceneRect(QRectF())
        self.set_mode("edit")
        self.fit_photo()
        self.viewport().update()

    def set_photo(self, preview, crop, *, preserve_view=False):
        old_zoom = self.zoom
        center = self.viewport().rect().center()
        old_source = self.source_at(center) if preserve_view and self.mapping else None
        self._gesture = self._pan = None
        self.mapping, self.crop = preview.mapping, crop
        self.pixmap = QPixmap.fromImage(preview.image)
        if old_source is not None and old_zoom:
            p = QPointF(*self.mapping.source_to_preview(*old_source))
            self._set_view(old_zoom, p)
        else:
            self.fit_photo()

    def set_crop(self, crop):
        self._gesture = None
        self.crop = crop
        if self.mode == "result" and self.zoom == 0:
            self.fit_photo()
        self.viewport().update()

    def set_mode(self, mode):
        if mode == self.mode:
            return
        interrupted = self.interacting
        if self._gesture is not None:
            self.crop = self._gesture[0]
            self._gesture = None
            self.crop_preview.emit(self.crop)
        self._pan = None
        previous, self.mode = self.mode, mode
        if mode == "result":
            self._before_result = (self.zoom, self.mapToScene(self.viewport().rect().center()))
            self.fit_photo()
        elif previous == "result":
            zoom, center = self._before_result or (0, None)
            self._before_result = None
            self._set_view(zoom, center)
        self.mode_changed.emit(mode)
        self.viewport().update()
        if interrupted:
            self.interaction_finished.emit()

    def _region(self):
        return self.crop_scene_rect if self.mode == "result" else self.image_rect

    def _set_view(self, zoom, center=None):
        self.zoom = zoom
        if self.mapping:
            region = self._region()
            self.resetTransform()
            if zoom:
                # Percentages refer to the display raster, in Qt logical pixels.
                factor = zoom / 100
                self.scale(factor, factor)
                mx = self.viewport().width() / factor / 2
                my = self.viewport().height() / factor / 2
                self.setSceneRect(region.adjusted(-mx, -my, mx, my))
                self.centerOn(center if center is not None else region.center())
            else:
                frame = region.adjusted(-4, -4, 4, 4)
                self.setSceneRect(frame)
                self.fitInView(frame, Qt.AspectRatioMode.KeepAspectRatio)
        self.zoom_changed.emit(zoom)
        self.viewport().update()

    def fit_photo(self):
        self._set_view(0)

    def set_zoom(self, zoom, anchor=None):
        if not self.mapping:
            return
        if not zoom:
            self.fit_photo()
            return
        center = self.mapToScene(self.viewport().rect().center())
        before = self.mapToScene(anchor) if anchor is not None else None
        self._set_view(zoom, center)
        if before is not None:
            delta = self.mapFromScene(before) - anchor
            h, v = self.horizontalScrollBar(), self.verticalScrollBar()
            h.setValue(h.value() + delta.x())
            v.setValue(v.value() + delta.y())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.zoom == 0:
            self.fit_photo()
        elif self.mapping:
            self._set_view(self.zoom, self.mapToScene(self.viewport().rect().center()))

    def wheelEvent(self, event):
        if not self.mapping or self._gesture or not event.angleDelta().y():
            return
        current = self.zoom or self.transform().m11() * 100
        if event.angleDelta().y() > 0:
            level = next((z for z in LEVELS if z > current + 0.1), LEVELS[-1])
        else:
            level = next((z for z in reversed(LEVELS) if z < current - 0.1), LEVELS[0])
        self.set_zoom(level, event.position().toPoint())
        event.accept()

    def drawBackground(self, painter, rect):
        painter.fillRect(rect, self.backdrop)
        if self.pixmap.isNull():
            return
        painter.save()
        if self.mode == "result":
            painter.setClipRect(self.crop_scene_rect, Qt.ClipOperation.IntersectClip)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(QPointF(0, 0), self.pixmap)
        painter.restore()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.mapping is None:
            painter = QPainter(self.viewport())
            painter.setPen(QColor(foreground((self.backdrop.name(),))))
            painter.drawText(self.viewport().rect().adjusted(10, 4, -10, -4),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                             self.placeholder)
            painter.end()

    def mask_rects(self):
        photo, crop = self.image_rect, self.crop_scene_rect
        l, t, r, b = crop.left(), crop.top(), crop.right(), crop.bottom()
        return (QRectF(0, 0, photo.width(), t),
                QRectF(0, b, photo.width(), photo.height() - b),
                QRectF(0, t, l, crop.height()),
                QRectF(r, t, photo.width() - r, crop.height()))

    @staticmethod
    def _corners(rect):
        return dict(zip(Corner, (rect.topLeft(), rect.topRight(),
                                 rect.bottomLeft(), rect.bottomRight()), strict=True))

    def drawForeground(self, painter, rect):
        if self.mode != "edit" or not self.crop:
            return
        crop = self.crop_scene_rect
        painter.save()
        if self.mask and self.opacity:
            white = QColor(255, 255, 255, round(255 * self.opacity / 100))
            for area in self.mask_rects():
                if not area.isEmpty():
                    painter.fillRect(area, white)
        # Paired outlines remain distinguishable on both white and dark photos.
        scale = self.transform().m11()
        for color, width in ((QColor(0, 0, 0, 190), 3), (QColor("white"), 1.2)):
            pen = QPen(color)
            pen.setWidthF(width / scale)
            painter.setPen(pen)
            painter.drawRect(crop)
        if self.grid:
            pen = QPen(QColor(255, 255, 255, 188))
            pen.setWidthF(1 / scale)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            for i in (1, 2):
                x, y = crop.x() + crop.width() * i / 3, crop.y() + crop.height() * i / 3
                painter.drawLine(QPointF(x, crop.top()), QPointF(x, crop.bottom()))
                painter.drawLine(QPointF(crop.left(), y), QPointF(crop.right(), y))
        radius = 4.5 / scale
        painter.setPen(QPen(QColor("#252525"), 1 / scale))
        painter.setBrush(QColor("white"))
        for p in self._corners(crop).values():
            painter.drawRect(QRectF(p.x() - radius, p.y() - radius, radius * 2, radius * 2))
        painter.restore()

    def _corner_at(self, pos):
        def distance(corner):
            delta = self.mapFromScene(self._corners(self.crop_scene_rect)[corner]) - pos
            return hypot(delta.x(), delta.y())

        closest = min(Corner, key=distance)
        return closest if distance(closest) <= 10 else None

    def _cursor_at(self, pos):
        if not self.mapping:
            return Qt.CursorShape.ArrowCursor
        if self._space or self._pan:
            return Qt.CursorShape.ClosedHandCursor if self._pan else Qt.CursorShape.OpenHandCursor
        if self.mode == "edit" and self.crop:
            corner = self._corner_at(pos)
            if corner:
                return (Qt.CursorShape.SizeFDiagCursor if corner in (Corner.TOP_LEFT, Corner.BOTTOM_RIGHT)
                        else Qt.CursorShape.SizeBDiagCursor)
            if self.crop_scene_rect.contains(self.mapToScene(pos)):
                return Qt.CursorShape.SizeAllCursor
        return Qt.CursorShape.ArrowCursor

    def mousePressEvent(self, event):
        pos, b = event.position().toPoint(), event.button()
        self.setFocus()
        if self.mapping and (b == BUTTON.MiddleButton or (b == BUTTON.LeftButton and self._space)):
            if not self.zoom:
                # At fit, keep the current scale but create scroll room for panning.
                factor = self.transform().m11()
                view_center = self.mapToScene(self.viewport().rect().center())
                region = self._region()
                mx, my = self.viewport().width() / factor, self.viewport().height() / factor
                self.setSceneRect(region.adjusted(-mx, -my, mx, my))
                self.centerOn(view_center)
            self._pan = (b, pos, self.horizontalScrollBar().value(), self.verticalScrollBar().value())
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self.mapping and self.crop and self.mode == "edit" and b == BUTTON.LeftButton:
            corner = self._corner_at(pos)
            if corner or self.crop_scene_rect.contains(self.mapToScene(pos)):
                self._gesture = self.crop, corner, self.source_at(pos)
        event.accept()

    def _drag_to(self, pos):
        original, corner, (x0, y0) = self._gesture
        x, y = self.source_at(pos)
        dx, dy = x - x0, y - y0
        if corner:
            ox = original.left if corner in (Corner.TOP_LEFT, Corner.BOTTOM_LEFT) else original.right
            oy = original.top if corner in (Corner.TOP_LEFT, Corner.TOP_RIGHT) else original.bottom
            try:
                candidate = resize_crop(original, corner, ox + dx, oy + dy, *self.mapping.source_size,
                                        min_size=(min(12, original.crop_width), min(12, original.crop_height)))
            except CropError:
                return
        else:
            candidate = move_crop(original, dx, dy, *self.mapping.source_size)
        if self.crop != candidate:
            self.crop = candidate
            self.crop_preview.emit(candidate)
            self.viewport().update()

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if self._pan:
            _, start, x, y = self._pan
            self.horizontalScrollBar().setValue(x + start.x() - pos.x())
            self.verticalScrollBar().setValue(y + start.y() - pos.y())
        elif self._gesture:
            self._drag_to(pos)
        else:
            self.viewport().setCursor(self._cursor_at(pos))
        event.accept()

    def mouseReleaseEvent(self, event):
        interacting = self.interacting
        pos = event.position().toPoint()
        if self._pan and event.button() == self._pan[0]:
            _, start, x, y = self._pan
            self.horizontalScrollBar().setValue(x + start.x() - pos.x())
            self.verticalScrollBar().setValue(y + start.y() - pos.y())
            self._pan = None
        elif self._gesture and event.button() == BUTTON.LeftButton:
            self._drag_to(pos)
            original, _, _ = self._gesture
            self._gesture = None
            if original != self.crop:
                self.crop_committed.emit(self.crop)
        self.viewport().setCursor(self._cursor_at(pos))
        event.accept()
        if interacting and not self.interacting:
            self.interaction_finished.emit()

    def mouseDoubleClickEvent(self, event):
        if event.button() == BUTTON.LeftButton:
            interacting = self.interacting
            if self._gesture is not None:
                self.crop = self._gesture[0]
                self.crop_preview.emit(self.crop)
            self._gesture = self._pan = None
            self.fit_photo()
            event.accept()
            if interacting:
                self.interaction_finished.emit()

    def focusOutEvent(self, event):
        self._space = False
        super().focusOutEvent(event)

    def event(self, event):
        if (event.type() == QEvent.Type.KeyPress and event.key() == KEYS.Key_Tab
                and event.modifiers() == MODS.NoModifier and self.mapping):
            self.set_mode("edit" if self.mode == "result" else "result")
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == KEYS.Key_Space and event.modifiers() == MODS.NoModifier:
            self._space = True
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == KEYS.Key_Space and not event.isAutoRepeat():
            self._space = False
            self.viewport().unsetCursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

