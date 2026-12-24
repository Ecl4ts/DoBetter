from __future__ import annotations

import math
from typing import Optional

import chess
import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QFrame, QLabel, QLayout, QSizePolicy, QVBoxLayout, QWidget

from .overlay import draw_move_arrow, square_rect
from .theme import ACCENT, BORDER, CONTROL, FIELD_BG, PANEL_BG, TEXT, TEXT_MUTED, TEXT_STRONG
from .vision import Classification


def own_side(
    score_cp: Optional[int], mate: Optional[int], white: bool
) -> tuple[Optional[int], Optional[int]]:
    """An engine score (always White's) as the player of one colour sees it."""
    if white:
        return score_cp, mate
    return None if score_cp is None else -score_cp, None if mate is None else -mate


def format_eval(score_cp: Optional[int], mate: Optional[int]) -> str:
    if mate is not None:
        return f"M{abs(mate)}" if mate > 0 else f"-M{abs(mate)}"
    if score_cp is None:
        return "—"
    value = score_cp / 100.0
    if value > 0:
        return f"+{value:.2f}"
    if value < 0:
        return f"{value:.2f}"
    return "0.00"


def eval_colour(score_cp: Optional[int], mate: Optional[int]) -> str:
    if mate is not None:
        return ACCENT if mate > 0 else TEXT
    if score_cp is None:
        return TEXT_MUTED
    return ACCENT if score_cp > 0 else (TEXT if score_cp < 0 else TEXT_MUTED)


class Card(QFrame):
    """Rounded panel used for every section in the main window and settings.

    ``body`` is the card's vertical layout; ``add`` appends a widget or layout.
    """

    def __init__(
        self,
        title: str = "",
        subtitle: str = "",
        parent: Optional[QWidget] = None,
        margins: tuple[int, int, int, int] = (14, 12, 14, 12),
        spacing: int = 8,
        title_role: str = "subheading",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(*margins)
        self.body.setSpacing(spacing)
        self.title_label: Optional[QLabel] = None
        self.subtitle_label: Optional[QLabel] = None
        if title:
            self.title_label = QLabel(title)
            self.title_label.setProperty("role", title_role)
            self.body.addWidget(self.title_label)
        if subtitle:
            self.subtitle_label = QLabel(subtitle)
            self.subtitle_label.setProperty("role", "small")
            self.subtitle_label.setWordWrap(True)
            self.body.addWidget(self.subtitle_label)

    def add(self, item, stretch: int = 0):
        if isinstance(item, QLayout):
            self.body.addLayout(item, stretch)
        else:
            self.body.addWidget(item, stretch)
        return item


def divider() -> QWidget:
    line = QWidget()
    line.setObjectName("separator")
    line.setFixedHeight(1)
    line.setStyleSheet("background: #3A3733; border: none;")
    return line


def label(text: str, role: str = "muted") -> QLabel:
    widget = QLabel(text)
    widget.setProperty("role", role)
    widget.setWordWrap(False)
    return widget


def micro(text: str) -> QLabel:
    return label(text.upper(), "micro")


class Spinner(QWidget):
    def __init__(self, parent: Optional[QWidget] = None, size: int = 16) -> None:
        super().__init__(parent)
        self._size = size
        self._angle = 0
        self.setFixedSize(size, size)
        self._timer = QTimer(self)
        self._timer.setInterval(45)
        self._timer.timeout.connect(self._tick)
        self._running = False

    def start(self) -> None:
        if not self._running:
            self._running = True
            self.show()
            self._timer.start()

    def stop(self) -> None:
        self._running = False
        self._timer.stop()
        self.hide()

    def _tick(self) -> None:
        self._angle = (self._angle + 28) % 360
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.rect().adjusted(2, 2, -2, -2)
        painter.setPen(QPen(QColor(74, 71, 66), 2))
        painter.drawArc(rect, 0, 360 * 16)
        pen = QPen(QColor(ACCENT), 2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(rect, -self._angle * 16, 110 * 16)
        painter.end()


class EvalBar(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(8)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._cp: Optional[int] = 0
        self._mate: Optional[int] = None

    def set_eval(self, score_cp: Optional[int], mate: Optional[int]) -> None:
        self._cp = score_cp
        self._mate = mate
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0, 1, 0, -1)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(CONTROL))
        painter.drawRoundedRect(rect, 4, 4)

        if self._mate is not None:
            value = 1.0 if self._mate > 0 else -1.0
        else:
            cp = 0 if self._cp is None else max(-900, min(900, self._cp))
            value = cp / 900.0
        value = max(-1.0, min(1.0, value))
        mid = rect.center().x()
        if abs(value) > 0.005:
            if value > 0:
                bar = QRectF(mid, rect.top(), (rect.width() / 2 - 1) * value, rect.height())
                colour = QColor(ACCENT)
            else:
                bar = QRectF(mid + (rect.width() / 2 - 1) * value, rect.top(), (rect.width() / 2 - 1) * -value, rect.height())
                colour = QColor(TEXT_MUTED)
            painter.setBrush(colour)
            painter.drawRoundedRect(bar, 3, 3)
        painter.setPen(QPen(QColor(140, 138, 134), 1))
        painter.drawLine(QPointF(mid, rect.top()), QPointF(mid, rect.bottom()))
        painter.end()


class BoardPreview(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(300, 300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._image: Optional[np.ndarray] = None
        self._classification: Optional[Classification] = None
        self._best_move: Optional[chess.Move] = None
        self._last_move: Optional[chess.Move] = None
        self._accent = QColor(ACCENT)
        self._thinking = False
        self._show_unknown = True
        self._show_coords = False

    def sizeHint(self) -> QSize:
        return QSize(480, 480)

    def set_image(self, image: np.ndarray | None) -> None:
        self._image = image
        self.update()

    def set_show_coords(self, show: bool) -> None:
        self._show_coords = show
        self.update()

    def set_show_unknown(self, show: bool) -> None:
        """Outline squares the recogniser could not read (red boxes)."""
        self._show_unknown = show
        self.update()

    def set_state(
        self,
        classification: Optional[Classification],
        best_move: Optional[chess.Move],
        last_move: Optional[chess.Move] = None,
        thinking: bool = False,
    ) -> None:
        self._classification = classification
        self._best_move = best_move
        self._last_move = last_move
        self._thinking = thinking
        self.update()

    def _board_rect(self) -> QRectF:
        side = min(self.width(), self.height()) - 4
        if side < 10:
            return QRectF()
        return QRectF(
            (self.width() - side) / 2.0,
            (self.height() - side) / 2.0,
            side,
            side,
        )

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        area = self._board_rect()
        if area.isNull():
            painter.end()
            return

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(FIELD_BG))
        painter.drawRoundedRect(area, 6, 6)

        if self._image is None:
            painter.setPen(QColor(TEXT_MUTED))
            font = QFont("Segoe UI Symbol", 54)
            painter.setFont(font)
            painter.drawText(
                area.adjusted(0, 0, 0, -70),
                Qt.AlignmentFlag.AlignCenter,
                "\u265e",
            )
            font = QFont("Segoe UI", 11)
            painter.setFont(font)
            painter.setPen(QColor(TEXT_MUTED))
            painter.drawText(
                area.adjusted(24, 70, -24, 0),
                Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter,
                "Select your chess board to begin",
            )
            painter.end()
            return

        from PySide6.QtGui import QImage

        rgb = np.ascontiguousarray(self._image[:, :, :3])
        h, w = rgb.shape[:2]
        qimg = QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
        painter.drawImage(area, qimg)

        # subtle board grid
        painter.setPen(QPen(QColor(0, 0, 0, 46), 1))
        cell = area.width() / 8.0
        for i in range(1, 8):
            x = area.left() + i * cell
            y = area.top() + i * cell
            painter.drawLine(QRectF(x, area.top(), 0, area.height()).topLeft(), QRectF(x, area.top(), 0, area.height()).bottomLeft())
            painter.drawLine(QRectF(area.left(), y, area.width(), 0).topLeft(), QRectF(area.left(), y, area.width(), 0).topRight())

        if self._last_move is not None:
            tint = QColor(self._accent)
            tint.setAlpha(24)
            painter.fillRect(square_rect(self._last_move.from_square, area), tint)
            painter.fillRect(square_rect(self._last_move.to_square, area), tint)

        if self._classification and self._show_unknown:
            for c in self._classification.cells:
                if c.label == "?":
                    idx = c.index
                    row, col = divmod(idx, 8)
                    cell_rect = QRectF(area.left() + col * cell, area.top() + row * cell, cell, cell)
                    painter.setPen(QPen(QColor("#FF7272"), 1.5))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRect(cell_rect.adjusted(1, 1, -1, -1))

        if self._best_move is not None and not self._thinking:
            draw_move_arrow(
                painter,
                area,
                self._best_move.from_square,
                self._best_move.to_square,
                self._accent,
                9,
                False,
            )

        if self._show_coords:
            painter.setPen(QColor(255, 255, 255, 150))
            font = QFont("Segoe UI", 8)
            font.setBold(True)
            painter.setFont(font)
            for i in range(8):
                painter.drawText(
                    QRectF(area.left() + i * cell + 3, area.bottom() - cell + 3, cell - 6, cell - 6),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
                    chr(ord("a") + i),
                )
                painter.drawText(
                    QRectF(area.left() + 3, area.top() + i * cell + 3, cell - 6, cell - 6),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                    str(8 - i),
                )
        painter.end()
