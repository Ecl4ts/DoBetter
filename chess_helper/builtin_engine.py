from __future__ import annotations

import math
import threading
import time
from collections import Counter
from typing import Callable, Optional

import chess

MATE = 100000
MATE_THRESHOLD = 90000
INF = 1_000_000

PIECE_VALUE = {
    chess.PAWN: 100,
    chess.KNIGHT: 320,
    chess.BISHOP: 330,
    chess.ROOK: 500,
    chess.QUEEN: 900,
    chess.KING: 0,
}

PST_PAWN = [
    0, 0, 0, 0, 0, 0, 0, 0,
    50, 50, 50, 50, 50, 50, 50, 50,
    10, 10, 20, 30, 30, 20, 10, 10,
    5, 5, 10, 25, 25, 10, 5, 5,
    0, 0, 0, 20, 20, 0, 0, 0,
    5, -5, -10, 0, 0, -10, -5, 5,
    5, 10, 10, -20, -20, 10, 10, 5,
    0, 0, 0, 0, 0, 0, 0, 0,
]
PST_KNIGHT = [
    -50, -40, -30, -30, -30, -30, -40, -50,
    -40, -20, 0, 0, 0, 0, -20, -40,
    -30, 0, 10, 15, 15, 10, 0, -30,
    -30, 5, 15, 20, 20, 15, 5, -30,
    -30, 0, 15, 20, 20, 15, 0, -30,
    -30, 5, 10, 15, 15, 10, 5, -30,
    -40, -20, 0, 5, 5, 0, -20, -40,
    -50, -40, -30, -30, -30, -30, -40, -50,
]
PST_BISHOP = [
    -20, -10, -10, -10, -10, -10, -10, -20,
    -10, 0, 0, 0, 0, 0, 0, -10,
    -10, 0, 5, 10, 10, 5, 0, -10,
    -10, 5, 5, 10, 10, 5, 5, -10,
    -10, 0, 10, 10, 10, 10, 0, -10,
    -10, 10, 10, 10, 10, 10, 10, -10,
    -10, 5, 0, 0, 0, 0, 5, -10,
    -20, -10, -10, -10, -10, -10, -10, -20,
]
PST_ROOK = [
    0, 0, 0, 0, 0, 0, 0, 0,
    5, 10, 10, 10, 10, 10, 10, 5,
    -5, 0, 0, 0, 0, 0, 0, -5,
    -5, 0, 0, 0, 0, 0, 0, -5,
    -5, 0, 0, 0, 0, 0, 0, -5,
    -5, 0, 0, 0, 0, 0, 0, -5,
    -5, 0, 0, 0, 0, 0, 0, -5,
    0, 0, 0, 5, 5, 0, 0, 0,
]
PST_QUEEN = [
    -20, -10, -10, -5, -5, -10, -10, -20,
    -10, 0, 0, 0, 0, 0, 0, -10,
    -10, 0, 5, 5, 5, 5, 0, -10,
    -5, 0, 5, 5, 5, 5, 0, -5,
    0, 0, 5, 5, 5, 5, 0, -5,
    -10, 5, 5, 5, 5, 5, 0, -10,
    -10, 0, 5, 0, 0, 0, 0, -10,
    -20, -10, -10, -5, -5, -10, -10, -20,
]
PST_KING_MID = [
    -30, -40, -40, -50, -50, -40, -40, -30,
    -30, -40, -40, -50, -50, -40, -40, -30,
    -30, -40, -40, -50, -50, -40, -40, -30,
    -30, -40, -40, -50, -50, -40, -40, -30,
    -20, -30, -30, -40, -40, -30, -30, -20,
    -10, -20, -20, -20, -20, -20, -20, -10,
    20, 20, 0, 0, 0, 0, 20, 20,
    20, 30, 10, 0, 0, 10, 30, 20,
]
PST_KING_END = [
    -50, -40, -30, -20, -20, -30, -40, -50,
    -30, -20, -10, 0, 0, -10, -20, -30,
    -30, -10, 20, 30, 30, 20, -10, -30,
    -30, -10, 30, 40, 40, 30, -10, -30,
    -30, -10, 30, 40, 40, 30, -10, -30,
    -30, -10, 20, 30, 30, 20, -10, -30,
    -30, -30, 0, 0, 0, 0, -30, -30,
    -50, -30, -30, -30, -30, -30, -30, -50,
]
PST = {
    chess.PAWN: PST_PAWN,
    chess.KNIGHT: PST_KNIGHT,
    chess.BISHOP: PST_BISHOP,
    chess.ROOK: PST_ROOK,
    chess.QUEEN: PST_QUEEN,
    chess.KING: PST_KING_MID,
}


class SearchTimeout(Exception):
    pass


def _pst_index(square: int, color: chess.Color) -> int:
    rank = chess.square_rank(square)
    file = chess.square_file(square)
    if color == chess.WHITE:
        return (7 - rank) * 8 + file
    return rank * 8 + file


PHASE_WEIGHT = {chess.KNIGHT: 1, chess.BISHOP: 1, chess.ROOK: 2, chess.QUEEN: 4}
MAX_PHASE = 24


def game_phase(board: chess.Board) -> int:
    """24 = full middlegame material, 0 = bare kings and pawns."""
    phase = 0
    for piece_type, weight in PHASE_WEIGHT.items():
        phase += weight * (len(board.pieces(piece_type, chess.WHITE)) + len(board.pieces(piece_type, chess.BLACK)))
    return min(MAX_PHASE, phase)


def evaluate(board: chess.Board) -> int:
    """Centipawn score from the side to move's perspective."""
    score = 0
    phase = game_phase(board)
    for piece_type in (chess.PAWN, chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN):
        table = PST[piece_type]
        for color, sign in ((chess.WHITE, 1), (chess.BLACK, -1)):
            for square in board.pieces(piece_type, color):
                score += sign * (PIECE_VALUE[piece_type] + table[_pst_index(square, color)])
    # King placement blends from "stay safe" to "centralise" as material leaves.
    for color, sign in ((chess.WHITE, 1), (chess.BLACK, -1)):
        king = board.king(color)
        if king is not None:
            idx = _pst_index(king, color)
            score += sign * (PST_KING_MID[idx] * phase + PST_KING_END[idx] * (MAX_PHASE - phase)) // MAX_PHASE
    if len(board.pieces(chess.BISHOP, chess.WHITE)) >= 2:
        score += 25
    if len(board.pieces(chess.BISHOP, chess.BLACK)) >= 2:
        score -= 25

    # Small pawn-structure term: isolated pawns are weak, connected ones good.
    for color, sign in ((chess.WHITE, 1), (chess.BLACK, -1)):
        pawns = board.pieces(chess.PAWN, color)
        files = {chess.square_file(sq) for sq in pawns}
        for square in pawns:
            file = chess.square_file(square)
            if (file - 1) not in files and (file + 1) not in files:
                score -= sign * 12
            else:
                score += sign * 4
    score += 10 if board.turn == chess.WHITE else -10
    return score if board.turn == chess.WHITE else -score


def history_keys(board: chess.Board) -> list[tuple]:
    """Positions since the last capture, pawn move or lost castling right.

    Only these can come up again, so they are all a repetition can match.
    The last key is ``board`` itself.
    """
    replay = board.root()
    keys = [replay._transposition_key()]
    for move in board.move_stack:
        if replay.is_irreversible(move):
            keys.clear()
        replay.push(move)
        keys.append(replay._transposition_key())
    return keys


class Searcher:
    def __init__(
        self,
        board: chess.Board,
        max_depth: int,
        time_ms: int,
        cancel_event: threading.Event,
        info_cb: Optional[Callable[[dict], None]] = None,
        multipv: int = 1,
        contempt: int = 0,
    ) -> None:
        self.board = board
        # A repetition is scored as a draw. With contempt, the side being
        # advised counts that draw as this many centipawns worse, so it
        # plays on unless every other move is worse than that.
        self.contempt = max(0, int(contempt))
        self.root_turn = board.turn
        # Positions already reached in the game, plus the current search path.
        self.seen: Counter = Counter(history_keys(board))
        self.max_depth = max(1, max_depth)
        self.multipv = max(1, int(multipv))
        self.deadline = time.monotonic() + max(0.1, time_ms / 1000.0) if time_ms > 0 else None
        self.cancel = cancel_event
        self.info_cb = info_cb
        self.nodes = 0
        self.tt: dict[tuple, tuple[int, int, int, Optional[chess.Move]]] = {}
        self.killers: list[list[Optional[chess.Move]]] = [[None, None] for _ in range(128)]
        self.history: dict[tuple[int, int], int] = {}

    def _check(self) -> None:
        if self.cancel.is_set():
            raise SearchTimeout
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise SearchTimeout

    def _order_moves(self, board: chess.Board, moves, tt_move, ply) -> list[chess.Move]:
        def key(move: chess.Move) -> int:
            if move == tt_move:
                return 10_000_000
            score = 0
            victim = board.piece_at(move.to_square)
            if victim is None and board.is_en_passant(move):
                victim = chess.Piece(chess.PAWN, not board.turn)
            if victim is not None:
                attacker = board.piece_at(move.from_square)
                score += 100_000 + PIECE_VALUE[victim.piece_type] * 10
                if attacker is not None:
                    score -= PIECE_VALUE[attacker.piece_type]
            if move.promotion:
                score += 80_000 + PIECE_VALUE.get(move.promotion, 0)
            for killer in self.killers[ply]:
                if move == killer:
                    score += 50_000
            score += self.history.get((move.from_square, move.to_square), 0)
            return score

        return sorted(moves, key=key, reverse=True)

    @staticmethod
    def _tt_store_score(score: int, ply: int) -> int:
        if score > MATE_THRESHOLD:
            return score + ply
        if score < -MATE_THRESHOLD:
            return score - ply
        return score

    @staticmethod
    def _tt_load_score(score: int, ply: int) -> int:
        if score > MATE_THRESHOLD:
            return score - ply
        if score < -MATE_THRESHOLD:
            return score + ply
        return score

    def quiescence(self, board: chess.Board, alpha: int, beta: int, ply: int, qdepth: int = 0) -> int:
        self.nodes += 1
        if self.nodes % 1024 == 0:
            self._check()
        in_check = board.is_check()
        if not in_check:
            stand = evaluate(board)
            if stand >= beta:
                return beta
            if stand > alpha:
                alpha = stand
            if qdepth >= 6:
                return alpha
        moves = list(board.legal_moves) if in_check else list(board.generate_legal_captures())
        if not moves:
            if in_check:
                return -MATE + ply
            return alpha
        moves = self._order_moves(board, moves, None, min(ply, 127))
        for move in moves:
            board.push(move)
            score = -self.quiescence(board, -beta, -alpha, ply + 1, qdepth + 1)
            board.pop()
            if score >= beta:
                return beta
            if score > alpha:
                alpha = score
        return alpha

    def negamax(self, board: chess.Board, depth: int, alpha: int, beta: int, ply: int) -> int:
        self.nodes += 1
        if self.nodes % 1024 == 0:
            self._check()
        if ply > 0 and board.halfmove_clock >= 100:
            return 0
        key = board._transposition_key()
        # Back to a position from the game or this line: a draw, as in other
        # engines (a single repetition counts inside the search).
        if ply > 0 and self.seen[key]:
            return self._draw_score(board)
        if depth <= 0:
            return self.quiescence(board, alpha, beta, ply)

        tt_move = None
        entry = self.tt.get(key)
        if entry is not None:
            tt_depth, tt_score, flag, move = entry
            tt_move = move
            if tt_depth >= depth:
                score = self._tt_load_score(tt_score, ply)
                if flag == 0 or (flag == 1 and score >= beta) or (flag == 2 and score <= alpha):
                    return score

        in_check = board.is_check()
        if in_check:
            depth += 1
        moves = list(board.legal_moves)
        if not moves:
            return -MATE + ply if in_check else 0
        moves = self._order_moves(board, moves, tt_move, min(ply, 127))

        best = -INF
        best_move: Optional[chess.Move] = None
        original_alpha = alpha
        self.seen[key] += 1
        try:
            best, best_move, alpha = self._search_moves(board, moves, depth, alpha, beta, ply, best, best_move)
        finally:
            self.seen[key] -= 1

        flag = 0
        if best <= original_alpha:
            flag = 2  # upper bound
        elif best >= beta:
            flag = 1  # lower bound
        self.tt[key] = (depth, self._tt_store_score(best, ply), flag, best_move)
        return best

    def _draw_score(self, board: chess.Board) -> int:
        # From the side to move: a draw costs the advised side the contempt.
        return -self.contempt if board.turn == self.root_turn else self.contempt

    def _search_moves(self, board, moves, depth, alpha, beta, ply, best, best_move):
        for move in moves:
            board.push(move)
            score = -self.negamax(board, depth - 1, -beta, -alpha, ply + 1)
            board.pop()
            if score > best:
                best = score
                best_move = move
            if score > alpha:
                alpha = score
            if alpha >= beta:
                if board.piece_at(move.to_square) is None:
                    killers = self.killers[min(ply, 127)]
                    if move not in killers:
                        killers[1] = killers[0]
                        killers[0] = move
                hist_key = (move.from_square, move.to_square)
                self.history[hist_key] = self.history.get(hist_key, 0) + depth * depth
                break
        return best, best_move, alpha

    def _line(self, move: chess.Move, score: int, depth: int, rank: int) -> dict:
        # Search score is from the side to move. A line that ends in a
        # repetition scores exactly -contempt; show it as the draw it is.
        if self.contempt and score == -self.contempt:
            score = 0
        root_white = score if self.board.turn == chess.WHITE else -score
        if abs(score) > MATE_THRESHOLD:
            plies = MATE - abs(score)
            mate_moves = max(1, (plies + 1) // 2)
            mate_white = mate_moves if root_white > 0 else -mate_moves
            score_cp = None
        else:
            mate_white = None
            score_cp = int(round(root_white))
        return {
            "multipv": rank,
            "best_move": move.uci(),
            "score_cp": score_cp,
            "mate": mate_white,
            "depth": depth,
            "nodes": self.nodes,
            "pv": [move.uci()],
            "engine": "Built-in engine",
        }

    def search(self) -> dict:
        board = self.board
        best_info: dict = {
            "best_move": None,
            "score_cp": 0,
            "mate": None,
            "depth": 0,
            "nodes": 0,
            "pv": [],
            "engine": "Built-in engine",
        }
        if not any(board.legal_moves):
            return best_info

        fallback = next(iter(board.legal_moves))
        start = time.monotonic()
        last_completed = 0
        wanted = min(self.multipv, board.legal_moves.count())
        previous: list[str] = []
        for depth in range(1, self.max_depth + 1):
            try:
                self._check()
                beta = INF
                scored: list[tuple[int, chess.Move]] = []
                moves = list(board.legal_moves)
                if previous:
                    order = {uci: i for i, uci in enumerate(previous)}
                    moves.sort(key=lambda m: order.get(m.uci(), len(order)))
                for move in moves:
                    # Multi-PV root: a move only needs an exact score when it
                    # can still make the top N, so alpha is the N-th best
                    # score found so far.
                    if len(scored) >= wanted:
                        alpha = scored[wanted - 1][0]
                    else:
                        alpha = -INF
                    board.push(move)
                    try:
                        score = -self.negamax(board, depth - 1, -beta, -alpha, 1)
                    finally:
                        board.pop()
                    if len(scored) < wanted or score > alpha:
                        scored.append((score, move))
                        scored.sort(key=lambda item: -item[0])
                        del scored[wanted:]
            except SearchTimeout:
                break
            if not scored:
                break
            last_completed = depth
            previous = [m.uci() for _, m in scored]
            lines = []
            for rank, (score, move) in enumerate(scored, start=1):
                lines.append(self._line(move, score, depth, rank))
            best_info = dict(lines[0])
            best_info["lines"] = lines
            best_info["time"] = time.monotonic() - start
            if self.info_cb:
                self.info_cb(dict(best_info))
            if self.deadline is not None and time.monotonic() >= self.deadline:
                break
            if abs(scored[0][0]) > MATE_THRESHOLD:
                break

        if best_info.get("best_move") is None:
            best_info["best_move"] = fallback.uci()
            best_info["pv"] = [fallback.uci()]
            best_info["nodes"] = self.nodes
        best_info["completed_depth"] = last_completed
        return best_info


def analyze(
    fen: str,
    max_depth: int,
    time_ms: int,
    cancel_event: threading.Event,
    info_cb: Optional[Callable[[dict], None]] = None,
    multipv: int = 1,
    game: Optional[chess.Board] = None,
    contempt: int = 0,
) -> dict:
    """Search ``fen``. ``game`` is the same position with the moves that led
    to it, so repetitions of earlier positions are seen."""
    board = chess.Board(fen)
    if game is not None and game._transposition_key() == board._transposition_key():
        board = game.copy()
    searcher = Searcher(board, max_depth, time_ms, cancel_event, info_cb, multipv, contempt)
    try:
        return searcher.search()
    except SearchTimeout:
        # The searcher already reported each completed depth. Callers keep the
        # last info they received; return a safe legal fallback here.
        fallback = next(iter(board.legal_moves), None)
        return {
            "best_move": fallback.uci() if fallback else None,
            "score_cp": 0,
            "mate": None,
            "depth": 0,
            "nodes": searcher.nodes,
            "pv": [fallback.uci()] if fallback else [],
            "engine": "Built-in engine",
        }
