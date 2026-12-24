"""What the window and the overlay show: hints that keep the move secret, and
scores from the side of the colour you play."""

from __future__ import annotations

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
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from dobetter import overlay as overlay_module  # noqa: E402
from dobetter.app import Controller  # noqa: E402
from dobetter.config import Config  # noqa: E402
from dobetter.main_window import MainWindow  # noqa: E402
from dobetter.review import GameRecord, eval_key  # noqa: E402
from dobetter.review_ui import ReviewDialog  # noqa: E402

START = chess.Board()
AFTER_E4 = chess.Board()
AFTER_E4.push_san("e4")


def main() -> int:
    qt = QApplication(sys.argv)
    cfg = Config()
    cfg.first_run = False
    cfg.capture.auto_follow = False
    cfg.hotkeys = {action: "" for action in cfg.hotkeys}
    controller = Controller(qt, cfg)
    controller.engine.analyze = controller.engine.ponder = lambda *a, **k: None
    controller.quick.request = lambda *a, **k: None
    window = MainWindow(controller, cfg)
    controller.attach_window(window)
    overlay = controller.overlay

    def advise(board: chess.Board, moves: list[str], cp=None, mate=None) -> str:
        """The engine's answer arrives; everything the window then says."""
        cfg.board.user_color = "white" if board.turn == chess.WHITE else "black"
        controller._reset_game_state()
        controller.board = board.copy()
        controller._begin_analysis()
        lines = [{"best_move": move, "score_cp": cp, "mate": mate} for move in moves]
        controller._engine_finished(
            {"fen": board.fen(), "final": True, "depth": 18, "engine": "Stockfish", "engine_kind": "stockfish",
             "pv": moves[:1], "lines": lines, **lines[0]}
        )
        controller._fill_overlay()
        window.refresh_all()
        return " | ".join(label.text() for label in window.findChildren(QLabel))

    # Hint mode never gives the move away; the score is the user's choice.
    for mode, hint in (("piece", "Move your knight"), ("tactic", "No tactic: play a solid move")):
        for with_score in (True, False):
            cfg.overlay.hint_mode, cfg.overlay.hint_score = mode, with_score
            case = f"hint mode {mode}, score {'on' if with_score else 'off'}"
            text = advise(START, ["g1f3", "e2e4"], cp=30)
            for secret in ("Nf3", "g1f3", "e4"):
                assert secret not in text, f"{case}: the window says {secret}: {text}"
            assert window.board_preview._best_move is None, f"{case}: the window's board has the arrow"
            assert hint in window.pv_label.text() and hint in window.footer_status.text(), f"{case}: {text}"
            assert overlay._headline == hint, f"{case}: the overlay says {overlay._headline}"
            assert overlay._eval_text == ("+0.30" if with_score else ""), f"{case}: overlay score {overlay._eval_text}"
            assert (overlay._bar_white is not None) == with_score, f"{case}: overlay bar at {overlay._bar_white}"
            assert ("0.30" in text) == with_score, f"{case}: {text}"
            assert (window.eval_bar._cp == 30) == with_score, f"{case}: the window's bar is at {window.eval_bar._cp}"
    cfg.overlay.hint_mode = "off"

    # Engines score from White's side; + is what is good for you.
    for board, moves, cp, mate, shown, good in (
        (START, ["g1f3", "e2e4"], 30, None, "+0.30", True),
        (START, ["g1f3", "e2e4"], None, 3, "M3", True),
        (AFTER_E4, ["e7e5", "c7c5"], 30, None, "-0.30", False),
        (AFTER_E4, ["e7e5", "c7c5"], -30, None, "+0.30", True),
        (AFTER_E4, ["e7e5", "c7c5"], None, 3, "-M3", False),
        (AFTER_E4, ["e7e5", "c7c5"], None, -3, "M3", True),
    ):
        text = advise(board, moves, cp, mate)
        case = f"{cfg.board.user_color}, engine says cp={cp} mate={mate}"
        assert window.eval_value.text() == shown, f"{case}: the window says {window.eval_value.text()}"
        assert ("#81b64c" in window.eval_value.styleSheet().lower()) == good, f"{case}: wrong colour in the window"
        assert window.lines_label.text().endswith(f"  {shown}"), f"{case}: {window.lines_label.text()}"
        assert f" · {shown} · " in window.footer_status.text(), f"{case}: {window.footer_status.text()}"
        assert overlay._eval_text == overlay._alternatives[0][3] == shown, f"{case}: the overlay says {overlay._eval_text}"
        assert (overlay_module._eval_colour(shown).name() == "#81b64c") == good, f"{case}: wrong colour on the overlay"
        # The bar beside the board is a picture of White's share, whoever you are.
        white_better = (mate or cp) > 0
        assert (overlay._bar_white > 50) == white_better, f"{case}: the overlay's bar is at {overlay._bar_white}"

    # The review too.
    record = GameRecord(START)
    record.push(chess.Move.from_uci("e2e4"))
    evals = {eval_key(board): {"cp": 30, "mate": None, "best": "e2e4", "lines": []} for board in record.boards()}
    for colour, shown in ((chess.WHITE, "+0.30"), (chess.BLACK, "-0.30")):
        review = ReviewDialog(window, record, evals, controller.quick, user_colour=colour)
        assert review.table.item(0, 4).text() == shown, f"review: {review.table.item(0, 4).text()}"
        review.close()

    controller.quit()
    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
