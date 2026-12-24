"""Maia's guess at the opponent's move has its own switch."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# Before the imports below: never touch the user's own settings or screen.
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import chess  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from dobetter import app as app_module  # noqa: E402
from dobetter.config import Config, config_path, load_config  # noqa: E402


def main() -> int:
    qt = QApplication(sys.argv)
    app_module.lc0.maia_ready = lambda rating: True
    cfg = Config()
    cfg.first_run = False
    cfg.engine.kind = "maia"
    cfg.board.user_color = "white"
    controller = app_module.Controller(qt, cfg)
    asked: list[str] = []
    shown: list[str] = []
    controller.maia.predict = lambda board, rating: asked.append(board.fen())
    controller.engine.analyze = controller.engine.ponder = lambda *a, **k: None
    controller.overlay.set_move = lambda *a, label="", **k: shown.append(label)
    controller.overlay.set_message = lambda title, *a, **k: shown.append(title)

    board = chess.Board()
    board.push_san("e4")  # Black, the opponent, to move
    controller.board = board

    # (show Maia's guess, show the opponent's best reply) -> what the overlay says
    for show_maia, show_opponent, label in (
        (False, False, "OPPONENT'S TURN"),
        (True, False, "LIKELY MOVE"),
        (False, True, "THINKING"),  # the engine's best reply, still being searched
        (True, True, "LIKELY MOVE"),
        (False, False, "OPPONENT'S TURN"),  # switched off again with a guess already known
    ):
        cfg.overlay.show_maia = show_maia
        cfg.overlay.show_opponent_best = show_opponent
        controller._likely = ("", 0, [])
        asked.clear()
        controller._begin_analysis()
        case = f"show_maia={show_maia} show_opponent_best={show_opponent}"
        assert bool(asked) == show_maia, f"{case}: asked Maia {len(asked)} times"
        controller._maia_predicted(board.fen(), cfg.engine.maia_rating, [("e7e5", 40.0)])
        shown.clear()
        controller._fill_overlay()
        assert shown == [label], f"{case}: overlay shows {shown}"
        assert bool(controller.likely_moves()) == show_maia, f"{case}: main window lists likely moves"

    controller.quit()

    # Settings saved before the switch existed keep showing (or hiding) the guess.
    for overlay, expected in (
        ({}, False),
        ({"show_opponent_best": True}, True),
        ({"only_my_turn": False}, True),
        ({"show_opponent_best": True, "show_maia": False}, False),
    ):
        config_path().write_text(json.dumps({"overlay": overlay}), encoding="utf-8")
        assert load_config().overlay.show_maia == expected, f"{overlay}: show_maia is not {expected}"
    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
