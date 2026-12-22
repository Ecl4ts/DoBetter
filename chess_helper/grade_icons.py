"""Grade badges: a disc in the grade's colour with a white glyph.

The glyphs are simple shapes (star, thumb, check, book, cross) or annotation
marks ("!!", "?!", ...) described in ``review.ICONS`` on a 24 x 24 box, so
the desktop app and the extension draw the same thing. QtSvg is left out of
the build, so the small path parser below turns the SVG path data into
QPainterPaths itself.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap

from . import review

_TOKEN = re.compile(r"[MLHVCZmlhvcz]|-?\d*\.?\d+(?:[eE][-+]?\d+)?")
_ARGS = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "Z": 0}


@lru_cache(maxsize=64)
def path_from_svg(data: str) -> QPainterPath:
    """QPainterPath for SVG path data with absolute M, L, H, V, C and Z."""
    path = QPainterPath()
    tokens = _TOKEN.findall(data)
    i = 0
    command = ""
    x = y = 0.0
    while i < len(tokens):
        token = tokens[i]
        if token.isalpha():
            command = token.upper()
            i += 1
            if command == "Z":
                path.closeSubpath()
                continue
        count = _ARGS.get(command)
        if not count or i + count > len(tokens):
            break
        values = [float(t) for t in tokens[i:i + count]]
        i += count
        if command == "M":
            x, y = values
            path.moveTo(x, y)
            command = "L"  # further pairs are lines
        elif command == "L":
            x, y = values
            path.lineTo(x, y)
        elif command == "H":
            x = values[0]
            path.lineTo(x, y)
        elif command == "V":
            y = values[0]
            path.lineTo(x, y)
        elif command == "C":
            path.cubicTo(values[0], values[1], values[2], values[3], values[4], values[5])
            x, y = values[4], values[5]
    return path


def draw_glyph(painter: QPainter, grade: str, rect: QRectF, colour: QColor = QColor(255, 255, 255)) -> bool:
    """Draw the glyph of ``grade`` filling ``rect``; False for an unknown grade."""
    shapes = review.ICONS.get(grade)
    if not shapes:
        return False
    scale = min(rect.width(), rect.height()) / 24.0
    painter.save()
    painter.translate(rect.center().x() - 12 * scale, rect.center().y() - 12 * scale)
    painter.scale(scale, scale)
    for shape in shapes:
        kind = shape[0]
        if kind == "fill":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour)
            painter.drawPath(path_from_svg(shape[1]))
        elif kind == "stroke":
            pen = QPen(colour, shape[2])
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path_from_svg(shape[1]))
        elif kind == "rect":
            _kind, x, y, w, h, r = shape
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour)
            painter.drawRoundedRect(QRectF(x, y, w, h), r, r)
        elif kind == "text":
            text = shape[1]
            font = QFont("Segoe UI")
            font.setBold(True)
            font.setPixelSize(16 if len(text) < 2 else 13)
            font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -0.6 if len(text) > 1 else 0)
            painter.setFont(font)
            painter.setPen(colour)
            painter.drawText(QRectF(0, 0.5, 24, 24), Qt.AlignmentFlag.AlignCenter, text)
    painter.restore()
    return True


def paint_badge(
    painter: QPainter,
    centre: QPointF,
    radius: float,
    grade: str,
    colour: Optional[QColor] = None,
    outline: bool = True,
) -> None:
    """A badge disc of ``radius`` at ``centre`` with the glyph of ``grade``
    (an unknown grade is drawn as plain text)."""
    fill = colour if colour is not None else QColor(review.COLOURS.get(grade, "#81B64C"))
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    if outline:
        painter.setPen(QPen(QColor(255, 255, 255, 235), max(1.0, radius * 0.12)))
    else:
        painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(fill)
    painter.drawEllipse(centre, radius, radius)
    inner = radius * 1.56
    box = QRectF(centre.x() - inner / 2, centre.y() - inner / 2, inner, inner)
    if not draw_glyph(painter, grade, box):
        text = review.SYMBOLS.get(grade, grade)
        font = QFont("Segoe UI")
        font.setBold(True)
        font.setPixelSize(max(6, int(radius * (1.15 if len(text) < 2 else 0.95))))
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(
            QRectF(centre.x() - radius, centre.y() - radius, radius * 2, radius * 2),
            Qt.AlignmentFlag.AlignCenter,
            text,
        )
    painter.restore()


def badge_pixmap(grade: str, size: int = 16, dpr: float = 1.0) -> QPixmap:
    """A ``size`` x ``size`` (logical pixels) badge picture."""
    pixmap = QPixmap(max(1, round(size * dpr)), max(1, round(size * dpr)))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        paint_badge(painter, QPointF(size / 2, size / 2), size / 2 - 0.5, grade, outline=False)
    finally:
        painter.end()
    return pixmap


@lru_cache(maxsize=32)
def badge_icon(grade: str, size: int = 16) -> QIcon:
    icon = QIcon()
    for dpr in (1.0, 1.5, 2.0):
        icon.addPixmap(badge_pixmap(grade, size, dpr))
    return icon
