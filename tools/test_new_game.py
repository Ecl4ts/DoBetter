"""A new game after a resignation starts fresh: castling rights and side to move."""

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
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from dobetter import app as app_module  # noqa: E402
from dobetter.config import Config  # noqa: E402
from dobetter.vision import index_for_square  # noqa: E402
from tools.synthetic import render_board  # noqa: E402

BOTH_CASTLED = "e4 e5 Nf3 Nc6 Bc4 Bc5 O-O Nf6 d3 O-O"
CASTLED = "e4 e5 Nf3 Nc6 Bc4 Bc5 O-O Nf6"
PIECES_TRADED = "e4 e5 Nf3 Nc6 d4 exd4 Nxd4 Nxd4 Qxd4 d5 exd5 Ke7 Ke2"
# Three pieces of White's are gone, the a-pawn is on a7 and a8 is empty.
PROMOTING = (
    "a4 b5 axb5 a6 bxa6 Nc6 a7 Rb8 d4 Nxd4 Qxd4 e5 Qxe5+ Be7 Bh6 Nxh6 Nc3 O-O Qxe7 Qxe7 "
    "Nd5 Qe4 Nf6+ gxf6 Kd2 Kh8 Ke1 Kg8"
)


class Labelled:
    """The "Recalibrate" window, filled in with the pieces of ``board``."""

    def __init__(self, board: chess.Board) -> None:
        self.result_labels = [None] * 64
        for square, piece in board.piece_map().items():
            self.result_labels[index_for_square(square)] = piece.symbol()
        self.result_turn = board.turn

    def exec(self) -> QDialog.DialogCode:
        return QDialog.DialogCode.Accepted


def after(moves: str) -> chess.Board:
    board = chess.Board()
    for san in moves.split():
        board.push_san(san)
    return board


def main() -> int:
    qt = QApplication(sys.argv)

    def follow(*boards: chess.Board, relabel: bool = False) -> chess.Board:
        """What the app makes of these boards, shown one after the other.
        With ``relabel`` the last one goes through "Recalibrate" instead."""
        cfg = Config()
        cfg.first_run = False
        cfg.capture.auto_follow = False
        cfg.overlay.enabled = False
        cfg.board.rect = [0, 0, 600, 600]
        cfg.hotkeys = {action: "" for action in cfg.hotkeys}
        controller = app_module.Controller(qt, cfg)
        controller.engine.analyze = controller.engine.ponder = lambda *a, **k: None
        controller.quick.request = lambda *a, **k: None
        for board in boards[:-1] if relabel else boards:
            frame = render_board(board, 600)
            # The app looks again by itself when a frame leaves it in doubt.
            for _ in range(3):
                controller.confirm_timer.stop()
                controller._process_frame(frame)
                if not controller.confirm_timer.isActive():
                    break
        if relabel:
            controller.window = object()
            app_module.PieceLabelDialog = lambda *a, **k: Labelled(boards[-1])
            controller._label_features(controller._read_frame(render_board(boards[-1], 600)), "replace", "Recalibrate")
            controller.window = None
        seen = controller.board
        controller.quit()
        return seen

    def game(moves: str) -> list[chess.Board]:
        sans = moves.split()
        return [after(" ".join(sans[:n])) for n in range(len(sans) + 1)]

    for name, first, then in (
        ("start position, White was to move", BOTH_CASTLED, ""),
        ("start position, Black was to move", BOTH_CASTLED + " c3", ""),
        ("first moves already played", PIECES_TRADED, "e4 e5"),
        # Given up early, so no missing pieces give the new game away.
        ("given up early, another opening", BOTH_CASTLED + " c3", "d4 d5"),
        ("given up early, the same opening", CASTLED, "e4 e5 Nf3 Nc6"),
        ("given up early, only the king had moved", "e4 e5 Ke2", "e4 e5"),
    ):
        seen = follow(*game(first), after(then))
        assert seen.epd() == after(then).epd(), f"{name}: read as {seen.epd()}"

        seen = follow(*game(first), after(then), relabel=True)
        assert seen.epd() == after(then).epd(), f"{name}, recalibrated: read as {seen.epd()}"

    # Taking a move back is not a new game: the lost rights stay lost.
    kings_home = "e4 e5 Nf3 Nc6 Ke2 Ke7 Ke1 Ke8 Bb5 a6 Bxc6"
    seen = follow(*game(kings_home), after(kings_home.rsplit(" ", 1)[0]))
    assert not seen.castling_rights, f"take-back: read as {seen.epd()}"

    # Nor are a king and rook that go back home by moves the app sees.
    back_home = "e4 e5 Nf3 Nc6 Ke2 Nf6 Ke1 a6 Rg1 a5 Rh1 a4"
    seen = follow(*game(back_home))
    assert seen.epd() == after(back_home).epd(), f"back home: read as {seen.epd()}"

    # Nor is the piece picker a site opens over the board for a promotion.
    promoting = after(PROMOTING)
    picker = promoting.copy()
    for square, symbol in zip((chess.A8, chess.A7, chess.A6, chess.A5), "QNRB"):
        picker.set_piece_at(square, chess.Piece.from_symbol(symbol))
    promoted = after(PROMOTING + " a8=Q")
    seen = follow(*game(PROMOTING), picker, promoted)
    assert seen.epd() == promoted.epd(), f"promotion picker: read as {seen.epd()}"

    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
