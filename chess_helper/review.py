"""Game record, move grading, accuracy and PGN export.

Evaluations are stored per position (keyed by ``eval_key``) as small dicts, always from
White's point of view like the engine payloads:

    {"cp": int | None, "mate": int | None, "best": uci | None,
     "depth": int, "lines": [(uci, cp, mate), ...]}

A move is graded by how much of the mover's winning chances it gave away
(expected points, the same idea lichess and chess.com use): the win chance
before the move against the win chance after it, both from the mover's side.
"""

from __future__ import annotations

import datetime as _dt
import io
import math
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

import chess
import chess.pgn

from . import opening_names

# Grades, best first. "book" is an opening-theory move.
BEST = "best"
EXCELLENT = "excellent"
GOOD = "good"
BOOK = "book"
INACCURACY = "inaccuracy"
MISTAKE = "mistake"
BLUNDER = "blunder"

GRADES = (BEST, EXCELLENT, GOOD, BOOK, INACCURACY, MISTAKE, BLUNDER)

LABELS = {
    BEST: "Best",
    EXCELLENT: "Excellent",
    GOOD: "Good",
    BOOK: "Book",
    INACCURACY: "Inaccuracy",
    MISTAKE: "Mistake",
    BLUNDER: "Blunder",
}

# Short marks drawn in the badge.
SYMBOLS = {
    BEST: "★",  # star
    EXCELLENT: "!",
    GOOD: "✓",  # check mark
    BOOK: "B",
    INACCURACY: "?!",
    MISTAKE: "?",
    BLUNDER: "??",
}

COLOURS = {
    BEST: "#81B64C",
    EXCELLENT: "#96BC4B",
    GOOD: "#95AF8A",
    BOOK: "#A88865",
    INACCURACY: "#F7C631",
    MISTAKE: "#FFA459",
    BLUNDER: "#FA412D",
}

# PGN move annotations.
NAGS = {INACCURACY: chess.pgn.NAG_DUBIOUS_MOVE, MISTAKE: chess.pgn.NAG_MISTAKE, BLUNDER: chess.pgn.NAG_BLUNDER}

# Upper bounds, in win-chance percentage points given away.
EXCELLENT_MAX = 2.0
GOOD_MAX = 5.0
INACCURACY_MAX = 10.0
MISTAKE_MAX = 20.0

# A position counts as "book" only in the first moves of a game.
BOOK_PLIES = 30


def eval_key(board: chess.Board) -> str:
    """Key for stored evals: pieces and side to move. Castling rights are
    left out on purpose, because the screen reader may infer them
    differently from a board built by playing the moves."""
    return f"{board.board_fen()} {'w' if board.turn == chess.WHITE else 'b'}"


def eval_key_fen(fen: str) -> str:
    return " ".join((fen or "").split()[:2])


def win_percent(cp: Optional[int], mate: Optional[int]) -> float:
    """White's chance of winning (0..100) for a White-POV score."""
    if mate is not None:
        if mate > 0:
            return 100.0
        if mate < 0:
            return 0.0
        return 50.0
    if cp is None:
        return 50.0
    cp = max(-1500, min(1500, int(cp)))
    return 50.0 + 50.0 * (2.0 / (1.0 + math.exp(-0.00368208 * cp)) - 1.0)


def final_win_percent(board: chess.Board) -> Optional[float]:
    """White's result for a finished game (None while it goes on)."""
    if board.is_checkmate():
        return 0.0 if board.turn == chess.WHITE else 100.0
    if (
        board.is_stalemate()
        or board.is_insufficient_material()
        or board.is_fifty_moves()
        or board.is_repetition(3)
    ):
        return 50.0
    return None


def eval_from_payload(payload: dict) -> Optional[dict]:
    """Turn an engine payload (best line plus ``lines``) into a stored eval."""
    lines = payload.get("lines") or [payload]
    out_lines = []
    for line in lines:
        move = line.get("best_move")
        if not move:
            continue
        out_lines.append((str(move), line.get("score_cp"), line.get("mate")))
    if not out_lines:
        return None
    top = out_lines[0]
    return {
        "cp": top[1],
        "mate": top[2],
        "best": top[0],
        "depth": int(payload.get("depth", 0) or 0),
        "lines": out_lines,
    }


def white_win(ev: Optional[dict]) -> Optional[float]:
    if not ev:
        return None
    return win_percent(ev.get("cp"), ev.get("mate"))


def line_win(ev: dict, uci: str) -> Optional[float]:
    """White's win chance after ``uci`` according to the search of the
    position before it (its MultiPV line), when the move was one of them."""
    for move, cp, mate in ev.get("lines") or ():
        if move == uci:
            return win_percent(cp, mate)
    return None


@dataclass
class Grade:
    ply: int  # index of the move in the record (0 = first move)
    move: str  # uci
    san: str
    colour: chess.Color  # the side that moved
    grade: str
    loss: float  # win-chance points given away (0..100)
    accuracy: float  # 0..100
    best: Optional[str]  # engine's move in the position before (uci)
    best_san: str
    white_after: float  # White's win chance after the move (0..100)

    @property
    def label(self) -> str:
        return LABELS.get(self.grade, self.grade)

    @property
    def bad(self) -> bool:
        return self.grade in (INACCURACY, MISTAKE, BLUNDER)


def move_accuracy(loss: float) -> float:
    """Lichess' per-move accuracy from the win-chance points lost."""
    value = 103.1668 * math.exp(-0.04354 * max(0.0, loss)) - 3.1669
    return max(0.0, min(100.0, value))


def game_accuracy(values: Sequence[float]) -> Optional[float]:
    """Average of the arithmetic and harmonic mean (a single bad move
    pulls it down more than a plain average)."""
    values = [max(0.0, min(100.0, v)) for v in values]
    if not values:
        return None
    mean = sum(values) / len(values)
    harmonic = len(values) / sum(1.0 / max(v, 1.0) for v in values)
    return (mean + harmonic) / 2.0


def grade_move(
    before: chess.Board,
    move: chess.Move,
    ply: int,
    ev_before: Optional[dict],
    ev_after: Optional[dict],
) -> Optional[Grade]:
    """Grade ``move`` played in ``before``. Needs the eval of the position
    before; the eval after is used unless the move is one of the searched
    lines (same search = consistent numbers)."""
    if ev_before is None:
        return None
    after = before.copy(stack=False)
    try:
        san = before.san(move)
    except Exception:
        san = move.uci()
    after.push(move)
    mover = before.turn
    uci = move.uci()

    white_before = white_win(ev_before)
    white_after = final_win_percent(after)
    if white_after is None:
        white_after = line_win(ev_before, uci)
    if white_after is None and ev_before.get("best") == uci:
        white_after = white_before  # the engine's own choice loses nothing
    if white_after is None:
        if ev_after is None:
            return None
        white_after = white_win(ev_after)
    if white_before is None or white_after is None:
        return None

    if mover == chess.WHITE:
        mine_before, mine_after = white_before, white_after
    else:
        mine_before, mine_after = 100.0 - white_before, 100.0 - white_after
    loss = max(0.0, mine_before - mine_after)

    best = ev_before.get("best")
    try:
        best_san = before.san(chess.Move.from_uci(best)) if best else ""
    except Exception:
        best_san = best or ""

    if best == uci:
        grade = BEST
        loss = 0.0
    elif ply < BOOK_PLIES and opening_names.is_book(after):
        grade = BOOK
    elif loss <= EXCELLENT_MAX:
        grade = EXCELLENT
    elif loss <= GOOD_MAX:
        grade = GOOD
    elif loss <= INACCURACY_MAX:
        grade = INACCURACY
    elif loss <= MISTAKE_MAX:
        grade = MISTAKE
    else:
        grade = BLUNDER

    # Letting a forced mate slip is at least a mistake, even when the
    # position stays winning.
    mover_mate = ev_before.get("mate")
    if mover_mate is not None and (mover_mate > 0) == (mover == chess.WHITE) and grade not in (BEST,):
        after_mate = None
        if ev_after is not None:
            after_mate = ev_after.get("mate")
        still_mating = after.is_checkmate() or (
            after_mate is not None and (after_mate > 0) == (mover == chess.WHITE)
        ) or line_win(ev_before, uci) in (0.0, 100.0)
        if not still_mating and GRADES.index(grade) < GRADES.index(MISTAKE):
            grade = MISTAKE

    return Grade(
        ply=ply,
        move=uci,
        san=san,
        colour=mover,
        grade=grade,
        loss=loss,
        accuracy=100.0 if grade in (BEST, BOOK) else move_accuracy(loss),
        best=best,
        best_san=best_san,
        white_after=white_after,
    )


def position_key(board: chess.Board) -> tuple[str, bool]:
    """Pieces and side to move: what has to agree for two reads of the
    board to be the same point of the game (castling rights may be
    re-inferred between reads)."""
    return board.board_fen(), board.turn


class GameRecord:
    """The moves seen since a known position, for review and PGN."""

    def __init__(self, start: chess.Board) -> None:
        self.start = start.copy(stack=False)
        self.moves: list[chess.Move] = []
        self.started_at = _dt.datetime.now()
        self._end = self.start.copy(stack=False)

    def __len__(self) -> int:
        return len(self.moves)

    def end(self) -> chess.Board:
        """The current position, with the recorded moves on its stack."""
        board = self.start.copy(stack=False)
        for move in self.moves:
            board.push(move)
        return board

    def end_key(self) -> tuple[str, bool]:
        return position_key(self._end)

    def push(self, move: chess.Move) -> bool:
        if move not in self._end.legal_moves:
            return False
        self._end.push(move)
        self.moves.append(move)
        return True

    def boards(self) -> list[chess.Board]:
        """Every position from the start to the end (n + 1 boards), each
        with the moves before it on its stack."""
        board = self.start.copy(stack=False)
        out = [board.copy()]
        for move in self.moves:
            board.push(move)
            out.append(board.copy())
        return out

    def is_standard_start(self) -> bool:
        return self.start.fen() == chess.STARTING_FEN

    def opening(self) -> Optional[tuple[str, str]]:
        return opening_names.deepest(self.boards()[: BOOK_PLIES + 1])

    def result(self) -> str:
        end = self.end()
        outcome = end.outcome(claim_draw=True)
        return outcome.result() if outcome is not None else "*"

    def pgn(
        self,
        grades: Optional[dict[int, Grade]] = None,
        evals: Optional[dict[str, dict]] = None,
        white: str = "?",
        black: str = "?",
    ) -> str:
        """PGN text; with ``grades`` and ``evals``, moves carry their eval
        and inaccuracies, mistakes and blunders their mark and the better move."""
        game = chess.pgn.Game()
        game.headers["Event"] = "DoBetter game"
        game.headers["Site"] = "?"
        game.headers["Date"] = self.started_at.strftime("%Y.%m.%d")
        game.headers["Round"] = "-"
        game.headers["White"] = white
        game.headers["Black"] = black
        game.headers["Result"] = self.result()
        if not self.is_standard_start():
            game.setup(self.start)
        name = self.opening()
        if name is not None:
            game.headers["ECO"] = name[0]
            game.headers["Opening"] = name[1]
        node = game
        board = self.start.copy(stack=False)
        for ply, move in enumerate(self.moves):
            node = node.add_variation(move)
            board.push(move)
            grade = (grades or {}).get(ply)
            ev = (evals or {}).get(eval_key(board))
            comment = []
            if ev is not None and final_win_percent(board) is None:
                if ev.get("mate") is not None:
                    comment.append(f"[%eval #{int(ev['mate'])}]")
                elif ev.get("cp") is not None:
                    comment.append(f"[%eval {int(ev['cp']) / 100:.2f}]")
            if grade is not None and grade.bad:
                nag = NAGS.get(grade.grade)
                if nag:
                    node.nags.add(nag)
                if grade.best_san:
                    comment.append(f"{grade.label}. {grade.best_san} was best.")
            if comment:
                node.comment = " ".join(comment)
        out = io.StringIO()
        exporter = chess.pgn.FileExporter(out)
        game.accept(exporter)
        return out.getvalue().strip() + "\n"


def summarise(grades: Iterable[Grade]) -> dict[chess.Color, dict]:
    """Accuracy and grade counts per side."""
    grades = list(grades)
    out: dict[chess.Color, dict] = {}
    for colour in (chess.WHITE, chess.BLACK):
        mine = [g for g in grades if g.colour == colour]
        counts = {grade: 0 for grade in GRADES}
        for g in mine:
            counts[g.grade] += 1
        out[colour] = {
            "accuracy": game_accuracy([g.accuracy for g in mine]),
            "counts": counts,
            "moves": len(mine),
        }
    return out
