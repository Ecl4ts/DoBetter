"""End-to-end smoke test for the controller without touching the screen.

The capture layer is replaced with a synthetic board so the whole pipeline
(capture -> warp -> vision -> legal-move matching -> engine -> overlay state)
can run in a normal Qt event loop.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

# Isolate configuration and learned templates from the developer profile.
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="dobetter-smoke-")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

import chess

from dobetter.app import Controller
from dobetter.config import Config
from dobetter.theme import apply_theme
from tools.synthetic import render_screen


class FakeCapture:
    def __init__(self, screen, rect):
        self.screen = screen
        self.rect = rect
        self.calls = 0

    def grab(self, rect):
        self.calls += 1
        x, y, w, h = (int(v) for v in rect)
        return self.screen[y : y + h, x : x + w].copy()


def main() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)

    cfg = Config()
    cfg.first_run = False
    cfg.capture.auto_follow = False
    cfg.capture.settle_ms = 0
    cfg.overlay.enabled = False
    cfg.overlay.only_my_turn = False
    cfg.engine.kind = "builtin"
    cfg.engine.depth = 3
    cfg.engine.movetime_ms = 600

    start = chess.Board()
    screen, rect = render_screen(start, 600, (1600, 1000))
    cfg.board.rect = list(rect)

    controller = Controller(app, cfg)
    fake = FakeCapture(screen, rect)
    controller.capture.grab = fake.grab

    deadline = time.time() + 15.0
    steps = ["start", "e4", "e4e5", "king", "done"]
    step = 0
    failures: list[str] = []

    def set_screen(board: chess.Board) -> None:
        nonlocal screen
        screen, _ = render_screen(board, 600, (1600, 1000))
        fake.screen = screen

    def fail(text: str) -> None:
        failures.append(text)
        print("FAIL:", text)
        finish()

    def finish() -> None:
        controller.quit()

    def tick() -> None:
        nonlocal step
        name = steps[step]

        if time.time() > deadline:
            fail(f"timeout at step {name}; status={controller.status_text!r}")
            return

        if name == "start":
            if controller.board is not None:
                if controller.board.fen() != chess.STARTING_FEN:
                    fail(f"start board FEN {controller.board.fen()}")
                    return
                print("step start OK", controller.classification.unknown, "unknown")
                set_screen_after("e2e4")
                step += 1
            return

        if name == "e4":
            if controller.last_move is not None:
                if controller.last_move.uci() != "e2e4":
                    fail(f"e4 matched {controller.last_move.uci()}")
                    return
                print("step e4 OK", controller.board.fen())
                before = controller.board.copy()
                before.push_uci("e7e5")
                set_screen(before)
                controller.last_move = None
                controller.force_scan()
                step += 1
            return

        if name == "e4e5":
            if controller.last_move is not None:
                if controller.last_move.uci() != "e7e5":
                    fail(f"e5 matched {controller.last_move.uci()}")
                    return
                print("step e4e5 OK", controller.board.fen())
                before = controller.board.copy()
                before.push_uci("e1e2")
                set_screen(before)
                controller.last_move = None
                controller.force_scan()
                step += 1
            return

        if name == "king":
            if controller.last_move is not None:
                if controller.last_move.uci() != "e1e2":
                    fail(f"king matched {controller.last_move.uci()}")
                    return
                if "K" in controller.tracker.lost or "Q" in controller.tracker.lost:
                    print("step king OK, castling lost:", sorted(controller.tracker.lost))
                else:
                    fail(f"castling rights not revoked: {sorted(controller.tracker.lost)}")
                    return
                step += 1
            return

        if name == "done":
            if controller.thinking:
                return
            move = controller.best_move()
            if move is None:
                fail(f"no best move; status={controller.status_text!r}")
                return
            print(
                "engine OK:",
                move.uci(),
                controller.best_info.get("engine"),
                "depth",
                controller.best_info.get("depth"),
                "status",
                controller.status_text,
            )
            if fake.calls < 4:
                fail(f"capture called only {fake.calls} times")
                return
            finish()

    def set_screen_after(uci: str) -> None:
        board = chess.Board()
        board.push_uci(uci)
        set_screen(board)
        controller.last_move = None
        controller.force_scan()

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(40)
    QTimer.singleShot(0, controller.force_scan)
    app.exec()
    timer.stop()

    if failures:
        print("SMOKE FAILED")
        return 1
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
