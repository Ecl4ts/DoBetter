"""Live-screen smoke test using a real mss capture.

Shows a synthetic chess board in a frameless window, lets the controller find
and read it from the actual screen, plays a move, and checks that the overlay
becomes visible. Run on the desktop, not with the offscreen Qt platform.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ["APPDATA"] = tempfile.mkdtemp(prefix="dobetter-live-")

from PySide6.QtCore import QPoint, QTimer, Qt
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtWidgets import QApplication, QWidget

import chess

from dobetter.app import Controller
from dobetter.config import Config
from dobetter.theme import apply_theme
from dobetter.winutil import set_dpi_awareness
from tools.synthetic import render_board


class BoardWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setFixedSize(600, 600)
        self._image = self._to_image(chess.Board())
        self._board = chess.Board()

    @staticmethod
    def _to_image(board: chess.Board) -> QImage:
        arr = render_board(board, 600)
        h, w = arr.shape[:2]
        return QImage(arr.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()

    def set_board(self, board: chess.Board) -> None:
        self._board = board.copy()
        self._image = self._to_image(board)
        self.update()

    def paintEvent(self, event) -> None:
        from PySide6.QtGui import QPainter

        painter = QPainter(self)
        painter.drawImage(0, 0, self._image)
        painter.end()


def main() -> int:
    set_dpi_awareness()
    app = QApplication(sys.argv)
    apply_theme(app)

    screen = QGuiApplication.primaryScreen()
    if abs(screen.devicePixelRatio() - 1.0) > 0.01:
        print("This test expects a 100% display scale; got", screen.devicePixelRatio())
        return 2

    window = BoardWindow()
    window.move(320, 180)
    window.show()
    window.raise_()
    app.processEvents()
    top_left = window.mapToGlobal(QPoint(0, 0))
    rect = [top_left.x(), top_left.y(), window.width(), window.height()]
    print("board window rect", rect)

    cfg = Config()
    cfg.first_run = False
    cfg.board.rect = rect
    cfg.capture.auto_follow = False
    cfg.capture.settle_ms = 30
    cfg.overlay.enabled = True
    cfg.overlay.only_my_turn = False
    cfg.overlay.show_hud = True
    cfg.engine.kind = "builtin"
    cfg.engine.depth = 3
    cfg.engine.movetime_ms = 700

    controller = Controller(app, cfg)
    deadline = time.time() + 12.0
    state = {"step": 0, "fail": None, "saw_overlay": False}

    def fail(text: str) -> None:
        state["fail"] = text
        print("FAIL:", text)
        controller.quit()

    def tick() -> None:
        if time.time() > deadline:
            fail(f"timeout in step {state['step']}")
            return
        if state["step"] == 0:
            if controller.board is not None:
                if controller.board.fen() != chess.STARTING_FEN:
                    fail(f"start FEN {controller.board.fen()}")
                    return
                print("live start OK, unknown", controller.classification.unknown)
                moved = chess.Board()
                moved.push_uci("e2e4")
                window.set_board(moved)
                window.repaint()
                app.processEvents()
                state["step"] = 1
                controller.last_move = None
                QTimer.singleShot(120, controller.force_scan)
            return
        if state["step"] == 1:
            if controller.last_move is not None:
                if controller.last_move.uci() != "e2e4":
                    fail(f"e4 read as {controller.last_move.uci()}")
                    return
                print("live e4 OK", controller.board.fen())
                state["step"] = 2
            return
        if state["step"] == 2:
            if controller.overlay.isVisible():
                state["saw_overlay"] = True
            if not controller.thinking and controller.best_move() is not None:
                if not state["saw_overlay"]:
                    fail("engine finished but overlay never became visible")
                    return
                print(
                    "live engine OK:",
                    controller.best_move().uci(),
                    "overlay visible",
                    controller.overlay.isVisible(),
                )
                controller.quit()

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(40)
    QTimer.singleShot(300, controller.force_scan)
    app.exec()
    timer.stop()
    window.close()

    if state["fail"]:
        print("LIVE SMOKE FAILED")
        return 1
    print("LIVE SMOKE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
