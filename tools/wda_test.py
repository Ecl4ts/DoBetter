"""Verify that the green overlay is excluded from screen capture.

Run this on the real desktop (not with QT_QPA_PLATFORM=offscreen). It opens the
overlay over an empty area of the primary screen, captures the area with mss,
and compares the result with the overlay hidden.
"""

from __future__ import annotations

import sys

import chess
import numpy as np
from PySide6.QtCore import QRectF, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from dobetter.capture import ScreenCapture
from dobetter.overlay import OverlayWindow
from dobetter.winutil import physical_screen_rect, set_dpi_awareness

set_dpi_awareness()
app = QApplication(sys.argv)
screen = QGuiApplication.primaryScreen()
physical = physical_screen_rect(screen)
side = 420
x = physical[0] + max(40, (physical[2] - side) // 2)
y = physical[1] + max(40, (physical[3] - side) // 2)
rect = (x, y, side, side)

overlay = OverlayWindow()
overlay.setGeometry(screen.geometry())
dpr = screen.devicePixelRatio() or 1.0
overlay.configure(
    QRectF(
        (x - physical[0]) / dpr,
        (y - physical[1]) / dpr,
        side / dpr,
        side / dpr,
    ),
    False,
    "#81B64C",
    18,
    1.0,
    True,
    True,
)
overlay.set_move(chess.E2, chess.E4, "e4", "+0.31", "WDA test", "rights KQkq", False, "BEST MOVE")
capture = ScreenCapture()
before = capture.grab(rect)

overlay.show()
QTimer.singleShot(700, lambda: after_and_report(capture, rect, before, overlay))


def after_and_report(cap, area, before_img, win) -> None:
    after = cap.grab(area)
    diff = np.abs(before_img.astype(np.int16) - after.astype(np.int16)).max(axis=2)
    changed = float((diff > 18).mean() * 100.0)
    green = int(((after[:, :, 1] > 110) & (after[:, :, 0] < 110) & (after[:, :, 2] < 100)).sum())
    print(f"changed pixels: {changed:.3f}%  green pixels: {green}")
    win.close()
    if changed < 0.05 and green < 100:
        print("WDA OK: overlay is excluded from capture")
        app.exit(0)
    else:
        print("WDA FAIL: overlay is visible in capture")
        app.exit(1)


app.exec()
