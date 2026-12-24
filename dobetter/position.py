from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import chess

from .castling import CastlingTracker, home_rights, rights_from_board, set_rights
from .vision import Classification, PIECE_LABELS, index_for_square, square_for_index

START_BOARD_FEN = chess.STARTING_BOARD_FEN


@dataclass
class MoveMatch:
    board: chess.Board
    moves: list[chess.Move] = field(default_factory=list)
    score: float = 0.0
    margin: float = 0.0
    uncertain: bool = False
    resynced: bool = False
    reason: str = ""
    # Squares where the screen clearly contradicts ``board`` (see
    # :func:`screen_conflicts`). Non-empty means the tracked game has probably
    # drifted from the real one.
    conflicts: list[int] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.moves) or self.resynced


@dataclass
class PositionRead:
    board: chess.Board | None
    turn: chess.Color
    unknown: int
    confidence: float
    error: str = ""


def symbol_at(board: chess.Board, square: int) -> Optional[str]:
    piece = board.piece_at(square)
    return piece.symbol() if piece else None


def build_board_from_classification(
    classification: Classification,
    turn: chess.Color,
    castling_mode: str = "home",
    tracker: CastlingTracker | None = None,
) -> PositionRead:
    board = chess.Board(None)
    board.turn = turn
    board.ep_square = None
    board.halfmove_clock = 0
    board.fullmove_number = 1

    for cell in classification.cells:
        if cell.label in PIECE_LABELS:
            square = square_for_index(cell.index)
            board.set_piece_at(square, chess.Piece.from_symbol(cell.label))

    error = ""
    kings = [board.king(chess.WHITE), board.king(chess.BLACK)]
    if kings[0] is None or kings[1] is None:
        error = "Both kings must be visible and recognised."
    pawns_back = any(
        board.piece_at(chess.square(file, rank)) and board.piece_at(chess.square(file, rank)).piece_type == chess.PAWN
        for rank in (0, 7)
        for file in range(8)
    )
    if not error and pawns_back:
        error = "Pawns cannot stand on the first or last rank."

    if castling_mode == "start" and board.board_fen() != START_BOARD_FEN:
        castling_text = ""
    elif castling_mode == "none":
        castling_text = ""
    else:
        castling_text = home_rights(board)
    set_rights(board, castling_text)
    if tracker is not None:
        tracker.note_position(board)
        tracker.apply(board)

    if not error:
        status = board.status()
        if status & chess.STATUS_OPPOSITE_CHECK:
            # The side in check has to be the side to move, so the given side
            # (often left over from the last game, e.g. a puzzle that opens
            # with the opponent's checking move) is wrong, not the read.
            board.turn = not board.turn
            if board.status() == chess.STATUS_VALID:
                turn = board.turn
                status = chess.STATUS_VALID
            else:
                board.turn = not board.turn
        if status != chess.STATUS_VALID:
            error = describe_status(status)

    return PositionRead(
        board=board if not error else None,
        turn=turn,
        unknown=classification.unknown,
        confidence=classification.average_confidence,
        error=error,
    )


def describe_status(status: chess.Status) -> str:
    if status == chess.STATUS_VALID:
        return ""
    # Only names python-chess actually defines (looked up defensively so a
    # library update can never turn an error message into a crash).
    names = {
        "STATUS_EMPTY": "The board is empty",
        "STATUS_NO_WHITE_KING": "White king is missing",
        "STATUS_NO_BLACK_KING": "Black king is missing",
        "STATUS_TOO_MANY_KINGS": "Too many kings",
        "STATUS_TOO_MANY_WHITE_PAWNS": "Too many white pawns",
        "STATUS_TOO_MANY_BLACK_PAWNS": "Too many black pawns",
        "STATUS_TOO_MANY_WHITE_PIECES": "Too many white pieces",
        "STATUS_TOO_MANY_BLACK_PIECES": "Too many black pieces",
        "STATUS_PAWNS_ON_BACKRANK": "Pawns on the back rank",
        "STATUS_BAD_CASTLING_RIGHTS": "Invalid castling rights",
        "STATUS_INVALID_EP_SQUARE": "Invalid en passant square",
        "STATUS_OPPOSITE_CHECK": "The side not to move is in check",
        "STATUS_TOO_MANY_CHECKERS": "Too many pieces giving check",
        "STATUS_IMPOSSIBLE_CHECK": "Position contains an impossible check",
    }
    reasons = [text for name, text in names.items() if status & getattr(chess, name, 0)]
    return ", ".join(reasons) or "Position is not legal"


def screen_conflicts(board: chess.Board, classification: Classification) -> list[int]:
    """Squares where the screen plainly disagrees with ``board``.

    Only strong evidence counts: a piece on screen where the board has an
    empty square, an empty square where the board has a piece, or a piece
    confidently read as the other colour. A piece of the right colour read as
    the wrong type is a recognition problem, not a tracking problem, and is
    left to the template library.
    """
    out: list[int] = []
    for cell in classification.cells:
        square = square_for_index(cell.index)
        expected = board.piece_at(square)
        occupied = cell.feature.occupied()
        if expected is None:
            if occupied:
                out.append(square)
        elif not occupied:
            out.append(square)
        elif (
            cell.label in PIECE_LABELS
            and cell.score >= 0.85
            and cell.label.isupper() != (expected.color == chess.WHITE)
        ):
            out.append(square)
    return out


def starts_over(board: chess.Board, classification: Classification) -> bool:
    """Whether a screen that no legal move leads to shows another game than
    ``board``: a king or rook, or any two pieces, are back where a game
    starts. (Or moves were taken back; the lost castling rights are then
    usually back as well.)"""
    start = chess.Board()
    back = []
    for cell in classification.cells:
        square = square_for_index(cell.index)
        piece = start.piece_at(square)
        if piece is not None and cell.label == piece.symbol() and board.piece_at(square) != piece:
            back.append(piece.piece_type)
    return len(back) > 1 or chess.KING in back or chess.ROOK in back


def _cell_score(expected: Optional[str], cell) -> float:
    if not cell.feature.occupied():
        return 1.0 if expected is None else 0.0
    if cell.label is None:
        return 1.0 if expected is None else 0.0
    if cell.label == "?":
        return 0.42 if expected is not None else 0.38
    if expected is None:
        return 0.0
    if cell.label == expected:
        return 1.0
    raw = cell.scores.get(expected, 0.0)
    return max(0.0, min(0.92, raw))


def _score_board(board: chess.Board, by_square: dict[int, object]) -> float:
    total = 0.0
    for square in range(64):
        total += _cell_score(symbol_at(board, square), by_square[square])
    return total / 64.0


_SYMBOLS: list[Optional[str]] = [None] + list(PIECE_LABELS)
_SYMBOL_CODE = {symbol: i for i, symbol in enumerate(_SYMBOLS)}


def _score_table(by_square: dict[int, object]) -> list[list[float]]:
    """Score of every possible occupant (empty + 12 pieces) of every square."""
    return [[_cell_score(symbol, by_square[sq]) for symbol in _SYMBOLS] for sq in range(64)]


def _code(board: chess.Board, square: int) -> int:
    piece = board.piece_at(square)
    return 0 if piece is None else _SYMBOL_CODE[piece.symbol()]


def _touched(board: chess.Board, move: chess.Move) -> set[int]:
    """Squares whose occupant can change when ``move`` is played on ``board``."""
    squares = {move.from_square, move.to_square}
    if board.is_castling(move):
        rank = chess.square_rank(move.from_square)
        squares.update(chess.square(f, rank) for f in range(8))
    elif board.is_en_passant(move):
        squares.add(chess.square(chess.square_file(move.to_square), chess.square_rank(move.from_square)))
    return squares


class _IncrementalScorer:
    """Scores positions a move or two away from ``base`` by only re-scoring
    the squares those moves touch (same result as :func:`_score_board`)."""

    def __init__(self, base: chess.Board, by_square: dict[int, object]) -> None:
        self.table = _score_table(by_square)
        self.base = [self.table[sq][_code(base, sq)] for sq in range(64)]
        self.total = sum(self.base)

    def score(self, board: chess.Board, touched: set[int]) -> float:
        total = self.total
        table = self.table
        for sq in touched:
            total += table[sq][_code(board, sq)] - self.base[sq]
        return total / 64.0


def _candidate_key(board: chess.Board) -> tuple:
    return board._transposition_key()


def raw_fallback_board(
    classification: Classification,
    preferred_turn: chess.Color,
    castling_mode: str,
    tracker: CastlingTracker | None,
) -> chess.Board | None:
    if classification.unknown:
        return None
    for turn in (preferred_turn, not preferred_turn):
        read = build_board_from_classification(classification, turn, castling_mode, tracker)
        if read.board is not None:
            return read.board
    return None


def match_observed_position(
    previous: chess.Board,
    classification: Classification,
    castling_mode: str = "home",
    tracker: CastlingTracker | None = None,
    accept_score: float = 0.70,
) -> MoveMatch:
    by_square = {square_for_index(c.index): c for c in classification.cells}
    no_move = previous.copy(stack=False)
    no_move_score = _score_board(no_move, by_square)

    if no_move_score >= 0.985 and not screen_conflicts(no_move, classification):
        return MoveMatch(board=no_move, moves=[], score=no_move_score, margin=1.0, uncertain=False)

    legal = list(previous.legal_moves)
    if not legal:
        return MoveMatch(board=no_move, moves=[], score=no_move_score, uncertain=True, reason="Game over")

    candidates: list[tuple[float, list[chess.Move], chess.Board]] = [
        (no_move_score, [], no_move)
    ]
    seen: set[tuple] = {_candidate_key(previous)}
    first_ply_score: dict[chess.Move, float] = {}
    scorer = _IncrementalScorer(previous, by_square)
    touched_first: dict[chess.Move, set[int]] = {}

    for move in legal:
        touched = _touched(previous, move)
        touched_first[move] = touched
        board = previous.copy(stack=False)
        board.push(move)
        key = _candidate_key(board)
        if key in seen:
            continue
        seen.add(key)
        score = scorer.score(board, touched)
        first_ply_score[move] = score
        candidates.append((score, [move], board))

    candidates.sort(key=lambda item: item[0], reverse=True)
    best_score = candidates[0][0]
    second_score = candidates[1][0] if len(candidates) > 1 else 0.0
    best_moves = candidates[0][1]
    best_board = candidates[0][2]

    # A scan can land after the opponent replied to our move. In that case the
    # board is two plies ahead, so search a capped set of two-move sequences.
    # A one-move board scores 1.0 when recognition is clean, so this branch is
    # only needed when the best single move does not explain every square.
    if best_score < 0.999:
        sequences = 0
        # Most plausible first moves first, so the sequence cap never cuts
        # off the real continuation in positions with many legal moves.
        ordered = sorted(legal, key=lambda m: first_ply_score.get(m, -1.0), reverse=True)
        for move1 in ordered:
            after1 = previous.copy(stack=False)
            after1.push(move1)
            touched1 = touched_first.get(move1) or _touched(previous, move1)
            for move2 in list(after1.legal_moves):
                sequences += 1
                if sequences > 2500:
                    break
                touched = touched1 | _touched(after1, move2)
                after1.push(move2)
                key = _candidate_key(after1)
                try:
                    if key in seen:
                        continue
                    seen.add(key)
                    score = scorer.score(after1, touched) - 0.003
                finally:
                    after1.pop()
                if score > candidates[0][0] - 0.02:
                    board = previous.copy(stack=False)
                    board.push(move1)
                    board.push(move2)
                    candidates.append((score, [move1, move2], board))
            if sequences > 2500:
                break
        candidates.sort(key=lambda item: item[0], reverse=True)
        best_score, best_moves, best_board = candidates[0]
        second_score = candidates[1][0] if len(candidates) > 1 else 0.0

    margin = best_score - second_score
    accepted = best_score >= accept_score
    uncertain = (not accepted) or best_score < 0.82 or margin < 0.012
    reason = ""
    if not accepted:
        reason = "Position did not match a legal move"

    if not accepted:
        fallback = raw_fallback_board(classification, previous.turn, castling_mode, tracker)
        if fallback is not None:
            return MoveMatch(
                board=fallback,
                moves=[],
                score=best_score,
                margin=margin,
                uncertain=True,
                resynced=True,
                reason="Resynchronised from screen",
            )

    return MoveMatch(
        board=best_board,
        moves=best_moves,
        score=best_score,
        margin=margin,
        uncertain=uncertain,
        reason=reason,
        conflicts=screen_conflicts(best_board, classification),
    )


def move_san(board: chess.Board, uci: str) -> str:
    try:
        move = chess.Move.from_uci(uci)
        if move in board.legal_moves:
            return board.san(move)
        return uci
    except Exception:
        return uci


def pv_san(board: chess.Board, uci_moves: list[str], limit: int = 9) -> str:
    b = board.copy(stack=False)
    parts: list[str] = []
    for uci in uci_moves[:limit]:
        try:
            move = chess.Move.from_uci(uci)
        except Exception:
            break
        if move not in b.legal_moves:
            break
        parts.append(b.san(move))
        b.push(move)
    return " ".join(parts)


def game_over(board: chess.Board) -> bool:
    """Whether the game has ended on ``board``.

    Threefold repetition needs ``board`` to carry the moves that led to it.
    Unlike ``is_game_over(claim_draw=True)``, a repetition the side to move
    could still reach with a move does not count: they need advice then.
    """
    return board.is_game_over() or board.is_fifty_moves() or board.is_repetition(3)


def extend_line(line: Optional[chess.Board], previous: chess.Board, moves, board: chess.Board) -> chess.Board:
    """The game since its last irreversible move, after ``moves`` took
    ``previous`` to ``board``.

    ``line`` is the result for ``previous`` (or None). Only moves since the
    last capture, pawn move or lost castling right are kept, since earlier
    positions cannot come back. When the moves do not add up, the line
    starts again from ``board``.
    """
    if line is None or line.fen() != previous.fen():
        line = previous.copy(stack=False)
    else:
        line = line.copy()
    for move in moves:
        if not line.is_legal(move):
            return board.copy(stack=False)
        irreversible = line.is_irreversible(move)
        line.push(move)
        if irreversible:
            line = line.copy(stack=False)
    if line.fen() != board.fen():
        return board.copy(stack=False)
    return line

