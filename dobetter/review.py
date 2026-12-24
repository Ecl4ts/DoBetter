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

# Grades, best first. "book" is an opening-theory move, "miss" a chance the
# opponent gave (or a forced mate) that was let go.
BRILLIANT = "brilliant"
GREAT = "great"
BEST = "best"
EXCELLENT = "excellent"
GOOD = "good"
BOOK = "book"
INACCURACY = "inaccuracy"
MISTAKE = "mistake"
MISS = "miss"
BLUNDER = "blunder"

GRADES = (BRILLIANT, GREAT, BEST, EXCELLENT, GOOD, BOOK, INACCURACY, MISTAKE, MISS, BLUNDER)

LABELS = {
    BRILLIANT: "Brilliant",
    GREAT: "Great",
    BEST: "Best",
    EXCELLENT: "Excellent",
    GOOD: "Good",
    BOOK: "Book",
    INACCURACY: "Inaccuracy",
    MISTAKE: "Mistake",
    MISS: "Miss",
    BLUNDER: "Blunder",
}

# Plain-text marks, for places that can't draw the icons.
SYMBOLS = {
    BRILLIANT: "!!",
    GREAT: "!",
    BEST: "★",  # star
    EXCELLENT: "👍",  # thumbs up
    GOOD: "✓",  # check mark
    BOOK: "📖",  # open book
    INACCURACY: "?!",
    MISTAKE: "?",
    MISS: "✕",  # cross
    BLUNDER: "??",
}

COLOURS = {
    BRILLIANT: "#1FB5A5",
    GREAT: "#4A90D9",
    BEST: "#81B64C",
    EXCELLENT: "#96BC4B",
    GOOD: "#95AF8A",
    BOOK: "#A88865",
    INACCURACY: "#F7C631",
    MISTAKE: "#FFA459",
    MISS: "#E2557B",
    BLUNDER: "#FA412D",
}

# The badge icons, drawn in white on a disc of the grade's colour. Shapes in
# a 24 x 24 box (lib/review.js in the extension holds the same data):
#   ("fill", path) / ("stroke", path, width) / ("rect", x, y, w, h, radius)
# Paths use absolute M, L, H, V, C and Z only. The "!" and "?" marks are
# shapes too, so they don't depend on fonts.


def _n(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _mark(char: str, dx: float = 0.0, scale: float = 1.0) -> tuple:
    """Shapes of an "!" or "?" centred ``dx`` right of the middle."""

    def x(value: float) -> str:
        return _n(12 + dx + scale * value)

    def y(value: float) -> str:
        return _n(12 + scale * value)

    def size(value: float) -> float:
        return float(_n(scale * value))

    dot = ("rect", float(x(-1.9)), float(y(4.5)), size(3.8), size(3.8), size(1.9))
    if char == "!":
        return (("rect", float(x(-1.6)), float(y(-7.3)), size(3.2), size(9.9), size(1.6)), dot)
    hook = (
        f"M{x(-3.4)} {y(-3.4)} C{x(-3.4)} {y(-5.6)} {x(-1.9)} {y(-7)} {x(0.1)} {y(-7)} "
        f"C{x(2.2)} {y(-7)} {x(3.6)} {y(-5.6)} {x(3.6)} {y(-3.7)} "
        f"C{x(3.6)} {y(-1.9)} {x(2.4)} {y(-1.1)} {x(1.3)} {y(-0.4)} "
        f"C{x(0.4)} {y(0.2)} {x(0)} {y(0.8)} {x(0)} {y(2)}"
    )
    return (("stroke", hook, size(3.0)), dot)


_STAR = "M12 3.6 L14.2 9.4 L20.4 9.7 L15.5 13.6 L17.2 19.6 L12 16.2 L6.8 19.6 L8.5 13.6 L3.6 9.7 L9.8 9.4 Z"
_THUMB = (
    "M9 19.5 V11 L12.5 5.5 C13 4.6 14.6 4.9 14.6 6.1 V9.5 H18.3 "
    "C19.4 9.5 20.2 10.5 19.9 11.6 L18.4 18 C18.2 18.9 17.4 19.5 16.5 19.5 Z"
)
_PAGE_LEFT = "M11.3 7.2 C9.4 5.9 6.7 5.5 4 5.8 V17.8 C6.7 17.5 9.4 17.9 11.3 19.1 Z"
_PAGE_RIGHT = "M12.7 7.2 C14.6 5.9 17.3 5.5 20 5.8 V17.8 C17.3 17.5 14.6 17.9 12.7 19.1 Z"
ICONS = {
    BRILLIANT: _mark("!", -2.7, 0.9) + _mark("!", 2.7, 0.9),
    GREAT: _mark("!"),
    BEST: (("fill", _STAR),),
    EXCELLENT: (("rect", 4.0, 10.5, 3.5, 9.0, 1.0), ("fill", _THUMB)),
    GOOD: (("stroke", "M6 12.5 L10 16.5 L18 7.5", 3.0),),
    BOOK: (("fill", _PAGE_LEFT), ("fill", _PAGE_RIGHT)),
    INACCURACY: _mark("?", -2.6, 0.85) + _mark("!", 4.1, 0.85),
    MISTAKE: _mark("?"),
    MISS: (("stroke", "M7.5 7.5 L16.5 16.5 M16.5 7.5 L7.5 16.5", 3.2),),
    BLUNDER: _mark("?", -3.9, 0.82) + _mark("?", 3.9, 0.82),
}

# PGN move annotations.
NAGS = {
    BRILLIANT: chess.pgn.NAG_BRILLIANT_MOVE,
    GREAT: chess.pgn.NAG_GOOD_MOVE,
    INACCURACY: chess.pgn.NAG_DUBIOUS_MOVE,
    MISTAKE: chess.pgn.NAG_MISTAKE,
    MISS: chess.pgn.NAG_MISTAKE,
    BLUNDER: chess.pgn.NAG_BLUNDER,
}

BAD = (INACCURACY, MISTAKE, MISS, BLUNDER)

# Upper bounds, in win-chance percentage points given away.
EXCELLENT_MAX = 2.0
GOOD_MAX = 5.0
INACCURACY_MAX = 10.0
MISTAKE_MAX = 20.0

# Brilliant: a sound sacrifice of at least this much material (pawns), by a
# side that keeps a fair game and wasn't winning easily without it.
BRILLIANT_SACRIFICE = 2
BRILLIANT_AFTER_MIN = 45.0
BRILLIANT_WITHOUT_MAX = 92.0
# Great: the only good move. The engine's second choice has to be this much
# worse, and not still clearly winning.
GREAT_GAP = 15.0
GREAT_SECOND_MAX = 80.0
GREAT_BEST_MIN = 30.0
# Winning this much material (pawns) by a capture is too obvious to be Great.
GREAT_FREE_PIECE = 2
# Miss: the opponent's last move gave away at least this much, and the reply
# gave it back.
MISS_GIFT_MIN = INACCURACY_MAX
# A forced mate this short is never let go by accident of search depth.
SHORT_MATE = 3
# Moves of the best line kept with a stored eval (to follow a forced mate).
PV_KEPT = 60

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
        "pv": [str(m) for m in (lines[0].get("pv") or ())][:PV_KEPT],
    }


def carry_mate(before: chess.Board, move: chess.Move, ev: Optional[dict]) -> Optional[dict]:
    """The forced mate in ``ev`` (an eval of ``before``) that still stands
    after ``move``, as a White-POV eval of the next position, or None.

    Stockfish reports a mate only once its search reaches it, so a new
    search of the next position shows an ordinary score for a while. A
    forced mate stays forced, though: whatever the losing side plays, the
    mate is still there (in at most as many moves), and when the winning
    side plays a mating move it is one move closer."""
    if not ev:
        return None
    uci = move.uci()
    side = 1 if before.turn == chess.WHITE else -1
    pv = [str(m) for m in (ev.get("pv") or ())]
    rest = pv[1:] if pv and pv[0] == uci else []
    mate = None
    for line_move, _cp, line_mate in ev.get("lines") or ():
        if line_move == uci and line_mate:
            mate = int(line_mate)
            break
    top = ev.get("mate")
    top = int(top) if top else None
    if mate is None and top is not None:
        if top * side < 0:
            mate = top  # being mated: every move still loses
        elif pv and pv[0] == uci:
            mate = top  # the mating line itself
    if mate is None:
        return None
    if mate * side > 0:
        # The mover mates: one move fewer to go, and mate in one is the end.
        if abs(mate) <= 1:
            return None
        mate -= side
    return {
        "cp": None,
        "mate": mate,
        "best": rest[0] if rest else None,
        "depth": int(ev.get("depth") or 0),
        "lines": [],
        "pv": rest,
        "kept": True,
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
        return self.grade in BAD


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


# Material values for sacrifices, in pawns.
_VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}
# Order to capture with: cheapest first, the king last.
_ORDER = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 100}


def _capture(board: chess.Board, from_square: int, to_square: int) -> chess.Move:
    promotion = None
    if board.piece_type_at(from_square) == chess.PAWN and chess.square_rank(to_square) in (0, 7):
        promotion = chess.QUEEN
    return chess.Move(from_square, to_square, promotion)


def exchange_gain(board: chess.Board, square: int, side: chess.Color) -> int:
    """Material (pawns) ``side`` wins by starting a run of captures on
    ``square``, both sides capturing with their cheapest piece and stopping
    when it no longer pays; 0 when capturing doesn't pay. ``side`` must be
    the one to move in ``board``; the first capture has to be legal."""
    target = board.piece_at(square)
    if target is None or target.color == side:
        return 0
    work = board.copy(stack=False)
    gains: list[int] = []
    on_square = _VALUES[target.piece_type]
    turn = side
    first = True
    while True:
        attackers = list(work.attackers(turn, square))
        if first:
            attackers = [s for s in attackers if board.is_legal(_capture(board, s, square))]
            first = False
        if not attackers:
            break
        from_square = min(attackers, key=lambda s: _ORDER[work.piece_type_at(s)])
        kind = work.piece_type_at(from_square)
        if kind == chess.KING and work.attackers(not turn, square):
            break  # the king can't take a defended piece
        gains.append(on_square)
        on_square = _ORDER[kind]
        work.remove_piece_at(from_square)
        work.set_piece_at(square, chess.Piece(kind, turn))
        turn = not turn
    score = 0
    for gain in reversed(gains):
        score = max(0, gain - score)
    return score


def captured_value(before: chess.Board, move: chess.Move) -> int:
    """Material ``move`` takes (a promotion counts what the pawn becomes)."""
    if before.is_en_passant(move):
        value = 1
    else:
        piece = before.piece_at(move.to_square)
        value = _VALUES[piece.piece_type] if piece is not None else 0
    if move.promotion:
        value += _VALUES[move.promotion] - 1
    return value


def sacrifice(before: chess.Board, move: chess.Move) -> int:
    """Material (pawns) ``move`` offers the opponent: the most they can win
    with captures straight after it, less what the move took. Pieces that
    were already en prise before the move only count for what the move
    added to their danger."""
    if before.is_check():
        return 0
    mover = before.turn
    after = before.copy(stack=False)
    after.push(move)
    if after.is_game_over():
        return 0
    opponent = not mover
    passed = before.copy(stack=False)
    passed.push(chess.Move.null())
    offered = 0
    for square, piece in after.piece_map().items():
        if piece.color != mover or piece.piece_type == chess.KING:
            continue
        if not after.attackers(opponent, square):
            continue
        gain = exchange_gain(after, square, opponent)
        if gain <= 0:
            continue
        if square != move.to_square:
            gain -= exchange_gain(passed, square, opponent)
        offered = max(offered, gain)
    return offered - captured_value(before, move)


def _mover_side(cp: Optional[int], mate: Optional[int], mover: chess.Color) -> tuple[Optional[int], Optional[int]]:
    """A White-POV score from the mover's side."""
    if mover == chess.WHITE:
        return cp, mate
    return (None if cp is None else -cp), (None if mate is None else -mate)


def _mine(white: float, mover: chess.Color) -> float:
    return white if mover == chess.WHITE else 100.0 - white


def _worse(grade: str, floor: str) -> str:
    """``grade``, or ``floor`` when that is worse."""
    return grade if GRADES.index(grade) >= GRADES.index(floor) else floor


def grade_move(
    before: chess.Board,
    move: chess.Move,
    ply: int,
    ev_before: Optional[dict],
    ev_after: Optional[dict],
    ev_prev: Optional[dict] = None,
) -> Optional[Grade]:
    """Grade ``move`` played in ``before``.

    Needs the evals of the positions before and after the move (None is
    returned until both are in). The win chance after the move comes from
    the search of the position before when the move was one of its lines
    (same search = consistent numbers), except that a forced mate the
    search after the move found always counts. ``ev_prev`` is the eval of
    the position before the opponent's last move; with it a move that gives
    back what the opponent just gave away is a Miss."""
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
    best = ev_before.get("best")

    white_before = white_win(ev_before)
    if white_before is None:
        return None
    mine_before = _mine(white_before, mover)
    _cp_before, mate_before = _mover_side(ev_before.get("cp"), ev_before.get("mate"), mover)
    if mate_before == 0:
        mate_before = None

    # The mover's side of things after the move: win chance, forced mate
    # (> 0: the mover mates) and centipawns.
    cp_after: Optional[int] = None
    mate_after: Optional[int] = None
    done = final_win_percent(after)
    if done is not None:
        mine_after = _mine(done, mover)
        if after.is_checkmate():
            mate_after = 1
    else:
        if ev_after is None:
            return None
        a_cp, a_mate = _mover_side(ev_after.get("cp"), ev_after.get("mate"), mover)
        line = None
        for move_uci, l_cp, l_mate in ev_before.get("lines") or ():
            if move_uci == uci:
                line = _mover_side(l_cp, l_mate, mover)
                break
        if a_mate:
            # A mate the search after the move found is a fact; trust it
            # over a shallower look from the position before.
            mate_after = a_mate
            mine_after = 100.0 if a_mate > 0 else 0.0
        elif line is not None:
            cp_after, mate_after = line
            mine_after = win_percent(cp_after, mate_after)  # already the mover's side
        elif best == uci:
            cp_after, mate_after = _cp_before, mate_before
            mine_after = mine_before  # the engine's own choice loses nothing
        else:
            cp_after = a_cp
            mine_after = _mine(white_win(ev_after), mover)
        if mate_after == 0:
            mate_after = None
    white_after = mine_after if mover == chess.WHITE else 100.0 - mine_after
    loss = max(0.0, mine_before - mine_after)

    try:
        best_san = before.san(chess.Move.from_uci(best)) if best else ""
    except Exception:
        best_san = best or ""

    was_mated = mate_before is not None and mate_before < 0
    is_mated = mate_after is not None and mate_after < 0
    had_mate = mate_before is not None and mate_before > 0
    has_mate = mate_after is not None and mate_after > 0
    in_book = ply < BOOK_PLIES and opening_names.is_book(after)

    if best == uci and not (is_mated and not was_mated):
        grade = BEST
        loss = 0.0
    elif in_book and not is_mated:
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

    # Mates count more than the win-chance curve says: near the ends of it a
    # side that is well ahead or behind hardly moves on it.
    if is_mated and not was_mated:
        grade = BLUNDER  # walked into a forced mate
    elif is_mated and was_mated and grade != BEST:
        # Already being mated: only hurrying it along costs anything.
        held, now = -mate_before, -mate_after
        if now <= 1 and held >= 3:
            grade = _worse(grade, MISTAKE)
        elif now < held and grade == EXCELLENT:
            grade = GOOD
    elif had_mate and not has_mate and grade != BEST:
        # Let a forced mate go.
        if mine_after <= 50.0:
            grade = BLUNDER
        elif mate_before <= SHORT_MATE or cp_after is None or cp_after <= 999:
            grade = MISS
        else:
            grade = _worse(grade, INACCURACY)  # a long mate, and still crushing

    # Gave back what the opponent's last move gave away.
    if grade in (MISTAKE, BLUNDER) and ev_prev is not None and not is_mated:
        white_prev = white_win(ev_prev)
        if white_prev is not None:
            mine_prev = _mine(white_prev, mover)
            if mine_before - mine_prev > MISS_GIFT_MIN and mine_after >= mine_prev - GOOD_MAX:
                grade = MISS

    if grade in (BEST, EXCELLENT) and not in_book:
        grade = _upgrade(before, move, grade, ev_before, mover, mine_before, mine_after, after)

    return Grade(
        ply=ply,
        move=uci,
        san=san,
        colour=mover,
        grade=grade,
        loss=loss,
        accuracy=100.0 if grade in (BRILLIANT, GREAT, BEST, BOOK) else move_accuracy(loss),
        best=best,
        best_san=best_san,
        white_after=white_after,
    )


def _line_mine(line, mover: chess.Color) -> Optional[float]:
    try:
        _move, cp, mate = line
    except (TypeError, ValueError):
        return None
    return _mine(win_percent(cp, mate), mover)


def _upgrade(
    before: chess.Board,
    move: chess.Move,
    grade: str,
    ev_before: dict,
    mover: chess.Color,
    mine_before: float,
    mine_after: float,
    after: chess.Board,
) -> str:
    """Brilliant (a sound sacrifice) or Great (the only good move)."""
    if before.is_check() or after.is_checkmate():
        return grade
    lines = list(ev_before.get("lines") or ())
    second = _line_mine(lines[1], mover) if len(lines) >= 2 else None

    # Brilliant: gives up material and keeps a fair game, where the side
    # wasn't winning easily anyway.
    without = second if second is not None else mine_before
    if mine_after >= BRILLIANT_AFTER_MIN and without <= BRILLIANT_WITHOUT_MAX:
        if sacrifice(before, move) >= BRILLIANT_SACRIFICE:
            return BRILLIANT

    # Great: the engine's move, and every other one is clearly worse.
    if grade != BEST or second is None:
        return grade
    top = _line_mine(lines[0], mover)
    if top is None or top < GREAT_BEST_MIN or second > GREAT_SECOND_MAX or top - second < GREAT_GAP:
        return grade
    # Not when it is the obvious move: taking back on the square the
    # opponent just took on, or grabbing a piece that wasn't defended well.
    if before.is_capture(move):
        if before.move_stack and before.peek().to_square == move.to_square:
            return grade
        if captured_value(before, move) - exchange_gain(after, move.to_square, not mover) >= GREAT_FREE_PIECE:
            return grade
    return GREAT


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

    def tail(self, count: int) -> list[tuple[chess.Board, chess.Move]]:
        """The last ``count`` moves with the position before each, oldest
        first."""
        board = self._end.copy()
        out: list[tuple[chess.Board, chess.Move]] = []
        for _ in range(min(count, len(self.moves))):
            move = board.pop()
            out.append((board.copy(stack=False), move))
        out.reverse()
        return out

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
        """PGN text; with ``grades`` and ``evals``, moves carry their eval,
        brilliant and great moves their mark, and inaccuracies, mistakes,
        misses and blunders their mark and the better move."""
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
            if grade is not None:
                nag = NAGS.get(grade.grade)
                if nag:
                    node.nags.add(nag)
                if grade.bad and grade.best_san:
                    comment.append(f"{grade.label}. {grade.best_san} was best.")
                elif grade.grade in (BRILLIANT, GREAT):
                    comment.append(f"{grade.label} move.")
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
