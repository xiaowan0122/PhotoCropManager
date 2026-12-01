"""Reusable visual building blocks and in-memory SVGs."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QLabel, QPushButton, QScrollArea, QWidget

ICONS = {
    "crop": "M6 3v13a2 2 0 0 0 2 2h13M3 6h13a2 2 0 0 1 2 2v13",
    "folder": "M3 7V5h6l2 2h10v12H3z",
    "output": "M4 14v6h16v-6M12 3v12m-4-4 4 4 4-4",
    "save": "M4 4h13l3 3v13H4zM8 4v6h8V4M8 20v-6h8v6",
    "open": "M3 19V6h7l2 2h8l-4 11zM5 19l4-8h13l-4 8z",
    "palette": "M12 3a9 9 0 1 0 0 18h1a2 2 0 0 0 1-3.7c-.7-.5-.4-1.3.4-1.3H17a4 4 0 0 0 4-4 9 9 0 0 0-9-9ZM7 12h.01M9 7.5h.01m5 0h.01M17 11h.01",
    "photo": "M3 5h18v14H3zM3 16l6-5 4 4 3-3 5 5M16 9h.01",
    "grid": "M4 5h16v14H4zM9 5v14m6-14v14M4 12h16",
}


def svg_pixmap(mark, color, size, dpr=1.0):
    xml = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
           f'<path d="{ICONS[mark]}" fill="none" stroke="{color}" stroke-width="1.65" '
           'stroke-linecap="round" stroke-linejoin="round"/></svg>')
    pixmap = QPixmap(round(size * dpr), round(size * dpr))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer = QSvgRenderer(xml.encode("ascii"))
    renderer.render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def set_icon(button, mark, color):
    button.setIcon(QIcon(svg_pixmap(mark, color, 17, button.devicePixelRatioF())))


def label(text, tone="", *, wrap=False):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setWordWrap(wrap)
    if tone:
        item.setProperty("tone", tone)
    return item


def title_font(widget, theme, amount=3):
    font = QFont(theme.font_family)
    font.setPixelSize(theme.font_size + amount)
    font.setWeight(QFont.Weight.DemiBold)
    widget.setFont(font)


def button(text, *, primary=False, enabled=True):
    item = QPushButton(text)
    item.setProperty("primary", primary)
    item.setEnabled(enabled)
    return item


def panel():
    item = QWidget()
    item.setProperty("classRole", "panel")
    return item


def scroll_area(body, vertical=True):
    item = QScrollArea()
    item.setWidgetResizable(True)
    item.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff if vertical
                                      else Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    if not vertical:
        item.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    body.setProperty("classRole", "scrollBody")
    item.setWidget(body)
    item.viewport().setAutoFillBackground(False)
    return item
