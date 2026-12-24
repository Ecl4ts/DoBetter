"""End-to-end smoke test for automatic piece detection on a live screen.

Shows a mid-game position rendered with a real piece set, lets the controller
read it from the actual screen with an empty template library, and verifies that
no manual labelling dialog was needed.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["APPDATA"] = tempfile.mkdtemp(prefix="dobetter-auto-")

from PySide6.QtCore import QPoint, QTimer, Qt
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtWidgets import QApplication, QWidget

import chess

from dobetter.app import Controller
from dobetter.config import Config
from dobetter.theme import apply_theme
from dobetter.winutil import set_dpi_awareness
from tools.piece_data import CACHE
from tools.test_auto_piece import render_board
from tools.train_piece_model import _load_set


class BoardWindow(QWidget):
    def __init__(self, board: chess.Board, pieces, theme) -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setFixedSize(600, 600)
        self.image = render_board(board, pieces, 600, theme)

    def paintEvent(self, event) -> None:
        from PySide6.QtGui import QPainter

        painter = QPainter(self)
        h, w = self.image.shape[:2]
        qimage = QImage(
            self.image.data, w, h, 3 * w, QImage.Format.Format_RGB888
        ).copy()
        painter.drawImage(0, 0, qimage)
        painter.end()


def main() -> int:
    set_dpi_awareness()
    app = QApplication(sys.argv)
    apply_theme(app)

    screen = QGuiApplication.primaryScreen()
    if abs(screen.devicePixelRatio() - 1.0) > 0.01:
        print("This test expects 100% display scale; got", screen.devicePixelRatio())
        return 2

    # A normal opening position with every piece type still on the board.
    board = chess.Board()
    for uci in (
        "e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6", "b5a4", "g8f6",
        "e1g1", "f8e7", "f1e1", "b7b5", "a4b3", "d7d6", "c2c3", "e8g8",
        "h2h3", "c8b7", "d2d4",
    ):
        board.push_uci(uci)

    set_name = sys.argv[1] if len(sys.argv) > 1 else "chessnut"
    root = CACHE / "rendered" / set_name
    if set_name.startswith("cc_"):
        root = CACHE / "chesscom" / set_name[3:]
    pieces = _load_set(root)
    if not pieces:
        print("missing piece set", set_name)
        return 2
    theme = ((240, 217, 181), (181, 136, 99))

    window = BoardWindow(board, pieces, theme)
    window.move(320, 180)
    window.show()
    window.raise_()
    app.processEvents()
    top_left = window.mapToGlobal(QPoint(0, 0))
    rect = [top_left.x(), top_left.y(), window.width(), window.height()]
    print("board window rect", rect, "set", set_name)

    cfg = Config()
    cfg.first_run = False
    cfg.board.rect = rect
    cfg.board.side_to_move = "black"
    cfg.capture.auto_follow = False
    cfg.capture.settle_ms = 30
    cfg.overlay.enabled = False
    cfg.engine.kind = "builtin"
    cfg.engine.depth = 2
    cfg.engine.movetime_ms = 400

    controller = Controller(app, cfg)
    deadline = time.time() + 12.0
    state = {"fail": None}

    def fail(text: str) -> None:
        state["fail"] = text
        print("FAIL:", text)
        controller.quit()

    def tick() -> None:
        if time.time() > deadline:
            fail(
                f"timeout; modal={controller._modal_open} "
                f"status={controller.status_text!r}"
            )
            return
        if controller._modal_open:
            fail("a manual piece dialog was opened")
            return
        if controller.board is not None:
            expected = (
                board.board_fen(),
                board.turn,
                board.castling_xfen(),
            )
            got = (
                controller.board.board_fen(),
                controller.board.turn,
                controller.board.castling_xfen(),
            )
            if got != expected:
                fail(
                    "board mismatch\n"
                    f"expected {expected}\n"
                    f"got      {got}"
                )
                return
            print(
                "AUTO SMOKE OK",
                "library now", len(controller.library),
                "confidence", controller.classification.average_confidence,
            )
            controller.quit()

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(40)
    QTimer.singleShot(400, controller.force_scan)
    app.exec()
    timer.stop()
    window.close()
    if state["fail"]:
        print("AUTO SMOKE FAILED")
        return 1
    print("AUTO SMOKE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
