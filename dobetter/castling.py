from __future__ import annotations

import chess

# Rights are represented by the rook home square, like python-chess.
RIGHT_SQUARES = {
    "K": chess.H1,
    "Q": chess.A1,
    "k": chess.H8,
    "q": chess.A8,
}
SIDE_RIGHTS = {
    chess.WHITE: ("K", "Q"),
    chess.BLACK: ("k", "q"),
}
HOME_KING = {chess.WHITE: chess.E1, chess.BLACK: chess.E8}
HOME_ROOKS = {
    chess.WHITE: {chess.A1: "Q", chess.H1: "K"},
    chess.BLACK: {chess.A8: "q", chess.H8: "k"},
}


class CastlingTracker:
    """Irreversibly loses castling rights when a king/rook moves or is captured.

    python-chess already does this while pushing legal moves, but keeping our
    own lost set means a screen re-sync can never accidentally restore a right.
    """

    def __init__(self) -> None:
        self.lost: set[str] = set()

    def reset(self) -> None:
        self.lost.clear()

    def note_move(self, before: chess.Board, move: chess.Move) -> None:
        piece = before.piece_at(move.from_square)
        if piece is None:
            return
        if piece.piece_type == chess.KING:
            for right in SIDE_RIGHTS[piece.color]:
                self.lost.add(right)
        elif piece.piece_type == chess.ROOK:
            for square, right in HOME_ROOKS[piece.color].items():
                if move.from_square == square:
                    self.lost.add(right)
        captured = before.piece_at(move.to_square)
        if captured and captured.piece_type == chess.ROOK:
            for square, right in HOME_ROOKS[captured.color].items():
                if move.to_square == square:
                    self.lost.add(right)
        # Castling itself moves the king two squares; the king check above
        # already revokes both rights, but keep this explicit for custom data.
        if piece.piece_type == chess.KING and abs(move.to_square - move.from_square) == 2:
            for right in SIDE_RIGHTS[piece.color]:
                self.lost.add(right)

    def note_position(self, board: chess.Board) -> None:
        """Revoke rights whose king/rook are no longer on their home squares."""
        for color in (chess.WHITE, chess.BLACK):
            king_square = HOME_KING[color]
            king = board.piece_at(king_square)
            if not king or king.piece_type != chess.KING or king.color != color:
                for right in SIDE_RIGHTS[color]:
                    self.lost.add(right)
            for square, right in HOME_ROOKS[color].items():
                rook = board.piece_at(square)
                if not rook or rook.piece_type != chess.ROOK or rook.color != color:
                    self.lost.add(right)

    def apply(self, board: chess.Board) -> None:
        for right in self.lost:
            board.castling_rights &= ~chess.BB_SQUARES[RIGHT_SQUARES[right]]

    def rights_text(self, board: chess.Board) -> str:
        return rights_from_board(board)


def rights_mask(text: str) -> int:
    mask = 0
    for letter in text:
        square = RIGHT_SQUARES.get(letter)
        if square is not None:
            mask |= chess.BB_SQUARES[square]
    return mask


def rights_from_board(board: chess.Board) -> str:
    out = ""
    for letter, square in RIGHT_SQUARES.items():
        if board.castling_rights & chess.BB_SQUARES[square]:
            out += letter
    return out


def set_rights(board: chess.Board, text: str) -> None:
    board.castling_rights = rights_mask(text)


def home_rights(board: chess.Board) -> str:
    out = ""
    for color in (chess.WHITE, chess.BLACK):
        king = board.piece_at(HOME_KING[color])
        if not king or king.piece_type != chess.KING or king.color != color:
            continue
        for square, right in HOME_ROOKS[color].items():
            rook = board.piece_at(square)
            if rook and rook.piece_type == chess.ROOK and rook.color == color:
                out += right
    order = {"K": 0, "Q": 1, "k": 2, "q": 3}
    return "".join(sorted(out, key=lambda x: order[x]))
