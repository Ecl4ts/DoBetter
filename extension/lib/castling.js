// Irreversible castling rights. Port of chess_helper/castling.py.

import { BLACK, KING, ROOK, WHITE, codeColor, codeType, pieceCode, RIGHT_BITS } from "./chess.js";

export const RIGHT_SQUARES = { K: 7, Q: 0, k: 63, q: 56 };
const SIDE_RIGHTS = { true: ["K", "Q"], false: ["k", "q"] };
export const HOME_KING = { true: 4, false: 60 };
const HOME_ROOKS = {
  true: [
    [0, "Q"],
    [7, "K"],
  ],
  false: [
    [56, "q"],
    [63, "k"],
  ],
};

export class CastlingTracker {
  constructor() {
    this.lost = new Set();
  }

  reset() {
    this.lost.clear();
  }

  noteMove(before, move) {
    const piece = before.pieceAt(move.from);
    if (!piece) return;
    const type = codeType(piece);
    const color = codeColor(piece);
    if (type === KING) for (const right of SIDE_RIGHTS[color]) this.lost.add(right);
    else if (type === ROOK) {
      for (const [sq, right] of HOME_ROOKS[color]) if (move.from === sq) this.lost.add(right);
    }
    const captured = before.pieceAt(move.to);
    if (captured && codeType(captured) === ROOK) {
      for (const [sq, right] of HOME_ROOKS[codeColor(captured)]) if (move.to === sq) this.lost.add(right);
    }
  }

  /** Revoke rights whose king or rook is no longer on its home square. */
  notePosition(board) {
    for (const color of [WHITE, BLACK]) {
      if (board.pieceAt(HOME_KING[color]) !== pieceCode(KING, color)) {
        for (const right of SIDE_RIGHTS[color]) this.lost.add(right);
      }
      for (const [sq, right] of HOME_ROOKS[color]) {
        if (board.pieceAt(sq) !== pieceCode(ROOK, color)) this.lost.add(right);
      }
    }
  }

  apply(board) {
    for (const right of this.lost) board.castling &= ~RIGHT_BITS[right];
  }
}

export function rightsFromBoard(board) {
  return board.castlingText();
}

export function setRights(board, text) {
  board.castling = 0;
  for (const letter of text) if (RIGHT_BITS[letter]) board.castling |= RIGHT_BITS[letter];
}

/** Rights implied by kings and rooks standing on their home squares. */
export function homeRights(board) {
  let out = "";
  for (const color of [WHITE, BLACK]) {
    if (board.pieceAt(HOME_KING[color]) !== pieceCode(KING, color)) continue;
    for (const [sq, right] of HOME_ROOKS[color]) {
      if (board.pieceAt(sq) === pieceCode(ROOK, color)) out += right;
    }
  }
  const order = { K: 0, Q: 1, k: 2, q: 3 };
  return [...out].sort((a, b) => order[a] - order[b]).join("");
}
