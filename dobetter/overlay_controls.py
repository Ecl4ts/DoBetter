"""Clickable parts of the overlay.

The overlay itself ignores the mouse (clicks fall through to the chess site),
so its buttons live in small windows of their own: the auto-detect / swap-side / keybinds
buttons at the end of the move panel, and the Keybinds panel they open. Both
are no-activate (clicking them leaves the browser focused) and hidden from
screen capture, so they never get in the way of reading the board.
"""

from __future__ import annotations

import math
import sys
from typing import Mapping, Optional

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QAbstractButton, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .config import HOTKEY_LABELS
from .theme import BORDER, CONTROL, CONTROL_HOVER, CONTROL_PRESSED, DANGER, TEXT, TEXT_MUTED, TEXT_STRONG

_FLAGS = (
    Qt.WindowType.Tool
    | Qt.WindowType.FramelessWindowHint
    | Qt.WindowType.WindowStaysOnTopHint
    | Qt.WindowType.WindowDoesNotAcceptFocus
)


def _setup_floating(widget: QWidget) -> None:
    widget.setWindowFlags(_FLAGS)
    widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    # Tooltips normally need an active window; these never become active.
    widget.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)


def _apply_floating_styles(widget: QWidget) -> None:
    from .winutil import set_floating_panel_styles

    set_floating_panel_styles(int(widget.winId()))


class IconButton(QAbstractButton):
    """Small square button with a painted icon: "swap", "keys" or "close"."""

    SIZE = 26

    def __init__(self, kind: str, parent: Optional[QWidget] = None, size: int = SIZE) -> None:
        super().__init__(parent)
        self.kind = kind
        self._side: Optional[bool] = None  # swap icon: True white, False black to move
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)

    def set_side(self, white: Optional[bool]) -> None:
        if white != self._side:
            self._side = white
            self.update()

    def sizeHint(self) -> QSize:
        return self.size()

    def enterEvent(self, event) -> None:
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        hover = self.underMouse()
        down = self.isDown()
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self.kind == "close":
            if hover or down:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(CONTROL_PRESSED if down else CONTROL_HOVER))
                painter.drawRoundedRect(box, 5, 5)
        else:
            fill = QColor(CONTROL_PRESSED if down else CONTROL_HOVER if hover else CONTROL)
            if self.isChecked():
                fill = QColor(CONTROL_PRESSED)
            fill.setAlpha(245)
            painter.setPen(QPen(QColor(BORDER), 1))
            painter.setBrush(fill)
            painter.drawRoundedRect(box, 5, 5)
        ink = QColor(TEXT_STRONG if (hover or down or self.isChecked()) else TEXT)
        if self.kind == "swap":
            self._paint_swap(painter, ink)
        elif self.kind == "detect":
            self._paint_detect(painter, ink)
        elif self.kind == "keys":
            self._paint_keys(painter, ink)
        else:
            self._paint_close(painter, ink)
        painter.end()

    def _paint_swap(self, painter: QPainter, ink: QColor) -> None:
        """Two arrows chasing round a disc in the colour of the side to move."""
        c = QPointF(self.width() / 2.0, self.height() / 2.0)
        r = self.width() * 0.29
        pen = QPen(ink, 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        arc_box = QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r)
        for start in (35.0, 215.0):
            span = 110.0
            painter.setPen(pen)
            painter.drawArc(arc_box, int(start * 16), int(span * 16))
            end = math.radians(start + span)
            tip = QPointF(c.x() + r * math.cos(end), c.y() - r * math.sin(end))
            # Direction of travel (anticlockwise on screen) at the arc's end.
            dx, dy = -math.sin(end), -math.cos(end)
            nx, ny = -dy, dx
            head = 3.2
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            painter.drawPolygon(
                QPolygonF(
                    [
                        QPointF(tip.x() + dx * head, tip.y() + dy * head),
                        QPointF(tip.x() - dx * 1.2 + nx * head, tip.y() - dy * 1.2 + ny * head),
                        QPointF(tip.x() - dx * 1.2 - nx * head, tip.y() - dy * 1.2 - ny * head),
                    ]
                )
            )
        disc = 3.4
        if self._side is None:
            painter.setBrush(QColor(TEXT_MUTED))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(c, disc, disc)
            return
        painter.setPen(QPen(QColor(150, 148, 144), 1.0))
        painter.setBrush(QColor(245, 245, 245) if self._side else QColor(24, 23, 22))
        painter.drawEllipse(c, disc, disc)

    def _paint_detect(self, painter: QPainter, ink: QColor) -> None:
        """Viewfinder corners around a tiny chequerboard: "find the board"."""
        w, h = self.width(), self.height()
        frame = QRectF(w * 0.23, h * 0.23, w * 0.54, h * 0.54)
        arm = frame.width() * 0.3
        pen = QPen(ink, 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for cx, cy, sx, sy in (
            (frame.left(), frame.top(), 1, 1),
            (frame.right(), frame.top(), -1, 1),
            (frame.left(), frame.bottom(), 1, -1),
            (frame.right(), frame.bottom(), -1, -1),
        ):
            painter.drawPolyline(
                QPolygonF([QPointF(cx + sx * arm, cy), QPointF(cx, cy), QPointF(cx, cy + sy * arm)])
            )
        cell = frame.width() * 0.22
        c = frame.center()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        painter.drawRect(QRectF(c.x() - cell, c.y() - cell, cell, cell))
        painter.drawRect(QRectF(c.x(), c.y(), cell, cell))
        dim = QColor(ink)
        dim.setAlphaF(0.35)
        painter.setBrush(dim)
        painter.drawRect(QRectF(c.x(), c.y() - cell, cell, cell))
        painter.drawRect(QRectF(c.x() - cell, c.y(), cell, cell))

    def _paint_keys(self, painter: QPainter, ink: QColor) -> None:
        """A little keyboard."""
        w, h = self.width(), self.height()
        body = QRectF(w * 0.2, h * 0.31, w * 0.6, h * 0.4)
        painter.setPen(QPen(ink, 1.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(body, 2.2, 2.2)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        key = 1.7
        for row, count in ((0, 4), (1, 4)):
            y = body.top() + body.height() * (0.3 + row * 0.25)
            for i in range(count):
                x = body.left() + body.width() * (0.2 + i * 0.2)
                painter.drawRect(QRectF(x - key / 2, y - key / 2, key, key))
        space = QRectF(body.left() + body.width() * 0.3, body.top() + body.height() * 0.74, body.width() * 0.4, 1.6)
        painter.drawRect(space)

    def _paint_close(self, painter: QPainter, ink: QColor) -> None:
        c = QPointF(self.width() / 2.0, self.height() / 2.0)
        s = self.width() * 0.19
        pen = QPen(ink, 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(QPointF(c.x() - s, c.y() - s), QPointF(c.x() + s, c.y() + s))
        painter.drawLine(QPointF(c.x() - s, c.y() + s), QPointF(c.x() + s, c.y() - s))


class OverlayButtons(QWidget):
    """Auto-detect, swap-side and Keybinds buttons at the end of the move panel."""

    detect_clicked = Signal()
    swap_clicked = Signal()
    keybinds_clicked = Signal()

    GAP = 4

    def __init__(self) -> None:
        super().__init__(None)
        _setup_floating(self)
        self._styled = False
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(self.GAP)
        self.detect_button = IconButton("detect", self)
        self.detect_button.clicked.connect(self.detect_clicked)
        layout.addWidget(self.detect_button)
        self.swap_button = IconButton("swap", self)
        self.swap_button.clicked.connect(self.swap_clicked)
        layout.addWidget(self.swap_button)
        self.keys_button = IconButton("keys", self)
        self.keys_button.setCheckable(True)
        # The panel's own state drives the checked look, not the click.
        self.keys_button.clicked.connect(lambda _checked: self.keybinds_clicked.emit())
        layout.addWidget(self.keys_button)
        self.setFixedSize(self.total_size())
        self.set_hotkeys({})

    @classmethod
    def total_size(cls) -> QSize:
        return QSize(IconButton.SIZE * 3 + cls.GAP * 2, IconButton.SIZE)

    def set_turn(self, white: Optional[bool]) -> None:
        self.swap_button.set_side(white)
        side = {True: "White", False: "Black"}.get(white) if white is not None else None
        self._turn_text = f"{side} to move now. " if side else ""
        self._refresh_tooltips()

    def set_hotkeys(self, hotkeys: Mapping[str, str]) -> None:
        self._swap_key = hotkeys.get("toggle_turn", "")
        self._detect_key = hotkeys.get("auto_detect", "")
        self._refresh_tooltips()

    def _refresh_tooltips(self) -> None:
        detect_key = getattr(self, "_detect_key", "")
        self.detect_button.setToolTip(
            "Auto-detect board\nFind the chessboard on screen and watch it."
            + (f"  ({detect_key})" if detect_key else "")
        )
        turn = getattr(self, "_turn_text", "")
        key = getattr(self, "_swap_key", "")
        self.swap_button.setToolTip(
            f"Swap side to move\n{turn}Click to make it the other side's move." + (f"  ({key})" if key else "")
        )
        self.keys_button.setToolTip("Show all keybinds")

    def set_keybinds_open(self, open_: bool) -> None:
        self.keys_button.setChecked(bool(open_))
        self.keys_button.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._styled:
            _apply_floating_styles(self)
            self._styled = True


def _split_hotkey(key: str) -> list[str]:
    parts = [p.strip() for p in key.split("+")]
    # "Ctrl+Alt++" style keys: an empty last part means the plus key itself.
    if key.endswith("+") and parts and not parts[-1]:
        parts = [p for p in parts if p] + ["+"]
    return [p for p in parts if p]


_KEYCAP_STYLE = (
    f"background: {CONTROL}; color: {TEXT_STRONG}; border: 1px solid {BORDER};"
    f" border-bottom: 2px solid {BORDER}; border-radius: 4px; padding: 1px 6px;"
    " font-size: 12px; font-weight: 600;"
)


class KeybindsPanel(QWidget):
    """Every global hotkey, shown over the board. Closed with its X button."""

    closed = Signal()

    def __init__(self) -> None:
        super().__init__(None)
        _setup_floating(self)
        self._styled = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 12, 10, 16)
        outer.setSpacing(4)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        title = QLabel("Keybinds")
        title.setStyleSheet(f"color: {TEXT_STRONG}; font-size: 16px; font-weight: 700; background: transparent;")
        header.addWidget(title)
        header.addStretch(1)
        self.close_button = IconButton("close", self, size=28)
        self.close_button.setToolTip("Close")
        self.close_button.clicked.connect(self.close_panel)
        header.addWidget(self.close_button)
        outer.addLayout(header)

        note = "Global hotkeys: they work while any window is focused."
        if sys.platform != "win32":
            note = "Global hotkeys only work on Windows for now."
        subtitle = QLabel(note)
        subtitle.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px; background: transparent;")
        subtitle.setContentsMargins(0, 0, 8, 6)
        outer.addWidget(subtitle)

        self._grid_host = QWidget(self)
        self._grid_host.setStyleSheet("background: transparent;")
        self._grid_host.setContentsMargins(0, 0, 8, 0)
        outer.addWidget(self._grid_host)

        footer = QLabel("Change them in Settings → Global hotkeys.")
        footer.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px; background: transparent;")
        footer.setContentsMargins(0, 8, 8, 0)
        outer.addWidget(footer)
        self.set_hotkeys({}, {})

    def set_hotkeys(self, hotkeys: Mapping[str, str], failed: Mapping[str, str]) -> None:
        old = self._grid_host.layout()
        if old is not None:
            while old.count():
                item = old.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()
                elif item.layout() is not None:
                    inner = item.layout()
                    while inner.count():
                        child = inner.takeAt(0).widget()
                        if child is not None:
                            child.deleteLater()
            QWidget().setLayout(old)  # detach the old layout so a new one can be set
        grid = QGridLayout(self._grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(7)
        for row, (action, name) in enumerate(HOTKEY_LABELS.items()):
            label = QLabel(name)
            label.setStyleSheet(f"color: {TEXT}; font-size: 13px; background: transparent;")
            grid.addWidget(label, row, 0)
            key = hotkeys.get(action, "")
            caps = QHBoxLayout()
            caps.setContentsMargins(0, 0, 0, 0)
            caps.setSpacing(3)
            if key:
                for part in _split_hotkey(key):
                    cap = QLabel(part)
                    cap.setStyleSheet(_KEYCAP_STYLE)
                    caps.addWidget(cap)
            else:
                none = QLabel("Not set")
                none.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px; font-style: italic; background: transparent;")
                caps.addWidget(none)
            if action in failed:
                taken = QLabel("in use by another app")
                taken.setStyleSheet(f"color: {DANGER}; font-size: 11px; background: transparent;")
                caps.addSpacing(6)
                caps.addWidget(taken)
            caps.addStretch(1)
            grid.addLayout(caps, row, 1)
        grid.setColumnStretch(1, 1)
        self._grid_host.adjustSize()
        self.adjustSize()

    def close_panel(self) -> None:
        if self.isVisible():
            self.hide()
            self.closed.emit()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(box, 8, 8)
        painter.setPen(QPen(QColor(74, 71, 66, 230), 1))
        painter.setBrush(QColor(43, 41, 38, 246))
        painter.drawPath(path)
        painter.end()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._styled:
            _apply_floating_styles(self)
            self._styled = True
