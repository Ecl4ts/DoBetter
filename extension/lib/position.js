// Building positions from recognised squares and matching screen reads to
// legal moves. Port of dobetter/position.py.

import {
  Board,
  Move,
  PAWN,
  STARTING_BOARD_FEN,
  STATUS_OPPOSITE_CHECK,
  STATUS_VALID,
  codeSymbol,
  codeType,
  describeStatus,
} from "./chess.js";
import { homeRights, setRights } from "./castling.js";
import { PIECE_LABELS, squareForIndex } from "./vision.js";

const isPiece = (label) => PIECE_LABELS.includes(label);

export function buildBoardFromClassification(classification, turn, castlingMode = "home", tracker = null) {
  const board = new Board(null);
  board.turn = turn;
  for (const cell of classification.cells) {
    if (isPiece(cell.label)) board.setPieceAt(squareForIndex(cell.index), cell.label);
  }
  let error = "";
  if (board.king(true) < 0 || board.king(false) < 0) error = "Both kings must be visible and recognised.";
  let pawnsBack = false;
  for (const sq of [...Array(8).keys(), ...Array.from({ length: 8 }, (_, i) => 56 + i)]) {
    if (codeType(board.pieceAt(sq)) === PAWN) pawnsBack = true;
  }
  if (!error && pawnsBack) error = "Pawns cannot stand on the first or last rank.";

  let castling;
  if ((castlingMode === "start" && board.boardFen() !== STARTING_BOARD_FEN) || castlingMode === "none") castling = "";
  else castling = homeRights(board);
  setRights(board, castling);
  if (tracker) {
    tracker.notePosition(board);
    tracker.apply(board);
  }
  if (!error) {
    let status = board.status();
    if (status & STATUS_OPPOSITE_CHECK) {
      // The side in check has to be the side to move, so the given side (often
      // left over from the last game, e.g. a puzzle that opens with the
      // opponent's checking move) is wrong, not the read.
      board.turn = !board.turn;
      if (board.status() === STATUS_VALID) {
        turn = board.turn;
        status = STATUS_VALID;
      } else {
        board.turn = !board.turn;
      }
    }
    if (status !== STATUS_VALID) error = describeStatus(status);
  }
  return {
    board: error ? null : board,
    turn,
    unknown: classification.unknown,
    confidence: classification.averageConfidence,
    error,
  };
}

/** Squares where the screen plainly disagrees with ``board``. */
export function screenConflicts(board, classification) {
  const out = [];
  for (const cell of classification.cells) {
    const sq = squareForIndex(cell.index);
    const expected = board.pieceAt(sq);
    const occupied = cell.feature.occupied();
    if (!expected) {
      if (occupied) out.push(sq);
    } else if (!occupied) {
      out.push(sq);
    } else if (isPiece(cell.label) && cell.score >= 0.85) {
      const symbol = codeSymbol(expected);
      const expectedWhite = symbol === symbol.toUpperCase();
      if ((cell.label === cell.label.toUpperCase()) !== expectedWhite) out.push(sq);
    }
  }
  return out;
}

/**
 * Whether a screen that no legal move leads to shows another game than
 * ``board``: a king or rook, or any two pieces, are back where a game starts.
 * (Or moves were taken back; the lost castling rights are then usually back
 * as well.)
 */
export function startsOver(board, classification) {
  const start = new Board();
  const back = classification.cells
    .filter(({ index, label }) => {
      const sq = squareForIndex(index);
      return label && label === start.symbolAt(sq) && label !== board.symbolAt(sq);
    })
    .map(({ label }) => label.toLowerCase());
  return back.length > 1 || back.includes("k") || back.includes("r");
}

function cellScore(expected, cell) {
  if (!cell.feature.occupied()) return expected === null ? 1 : 0;
  if (cell.label === null || cell.label === undefined) return expected === null ? 1 : 0;
  if (cell.label === "?") return expected !== null ? 0.42 : 0.38;
  if (expected === null) return 0;
  if (cell.label === expected) return 1;
  const raw = cell.scores[expected] ?? 0;
  return Math.max(0, Math.min(0.92, raw));
}

// Occupant code -> column in the score table: 0 = empty, 1..12 = PIECE_LABELS.
const CODE_COLUMN = new Int8Array(16);
for (let code = 1; code < 16; code++) {
  const symbol = codeSymbol(code);
  CODE_COLUMN[code] = symbol && isPiece(symbol) ? PIECE_LABELS.indexOf(symbol) + 1 : 0;
}

/** Scores positions a move or two away from ``base`` by re-scoring only touched squares. */
class IncrementalScorer {
  constructor(base, bySquare) {
    this.table = [];
    for (let sq = 0; sq < 64; sq++) {
      const cell = bySquare.get(sq);
      const row = new Float64Array(13);
      row[0] = cellScore(null, cell);
      PIECE_LABELS.forEach((label, i) => {
        row[i + 1] = cellScore(label, cell);
      });
      this.table.push(row);
    }
    this.base = new Float64Array(64);
    this.total = 0;
    for (let sq = 0; sq < 64; sq++) {
      this.base[sq] = this.table[sq][CODE_COLUMN[base.pieceAt(sq)]];
      this.total += this.base[sq];
    }
  }

  full(board) {
    let total = 0;
    for (let sq = 0; sq < 64; sq++) total += this.table[sq][CODE_COLUMN[board.pieceAt(sq)]];
    return total / 64;
  }

  score(board, touched) {
    let total = this.total;
    for (const sq of touched) total += this.table[sq][CODE_COLUMN[board.pieceAt(sq)]] - this.base[sq];
    return total / 64;
  }
}

/** Squares whose occupant can change when ``move`` is played on ``board``. */
function touchedSquares(board, move) {
  const squares = new Set([move.from, move.to]);
  if (board.isCastling(move)) {
    const rank = move.from & 56;
    for (let f = 0; f < 8; f++) squares.add(rank + f);
  } else if (board.isEnPassant(move)) {
    squares.add((move.from & 56) + (move.to & 7));
  }
  return squares;
}

export function rawFallbackBoard(classification, preferredTurn, castlingMode, tracker) {
  if (classification.unknown) return null;
  for (const turn of [preferredTurn, !preferredTurn]) {
    const read = buildBoardFromClassification(classification, turn, castlingMode, tracker);
    if (read.board) return read.board;
  }
  return null;
}

function makeMatch(fields) {
  return {
    moves: [],
    score: 0,
    margin: 0,
    uncertain: false,
    resynced: false,
    reason: "",
    conflicts: [],
    ...fields,
    get changed() {
      return this.moves.length > 0 || this.resynced;
    },
  };
}

export function matchObservedPosition(previous, classification, castlingMode = "home", tracker = null, acceptScore = 0.7) {
  const bySquare = new Map(classification.cells.map((c) => [squareForIndex(c.index), c]));
  const noMove = previous.copy({ stack: false });
  const scorer = new IncrementalScorer(previous, bySquare);
  const noMoveScore = scorer.full(noMove);

  if (noMoveScore >= 0.985 && !screenConflicts(noMove, classification).length) {
    return makeMatch({ board: noMove, score: noMoveScore, margin: 1 });
  }
  const legal = previous.legalMoves();
  if (!legal.length) return makeMatch({ board: noMove, score: noMoveScore, uncertain: true, reason: "Game over" });

  let candidates = [{ score: noMoveScore, moves: [], board: noMove }];
  const seen = new Set([previous.transpositionKey()]);
  const firstPly = new Map();
  const touchedFirst = new Map();
  for (const move of legal) {
    const touched = touchedSquares(previous, move);
    touchedFirst.set(move, touched);
    const board = previous.copy({ stack: false });
    board.push(move);
    const key = board.transpositionKey();
    if (seen.has(key)) continue;
    seen.add(key);
    const score = scorer.score(board, touched);
    firstPly.set(move, score);
    candidates.push({ score, moves: [move], board });
  }
  candidates.sort((a, b) => b.score - a.score);
  let best = candidates[0];
  let secondScore = candidates.length > 1 ? candidates[1].score : 0;

  // A scan can land after the opponent already replied: try two-move sequences.
  if (best.score < 0.999) {
    const bar = candidates[0].score - 0.02;
    let sequences = 0;
    const ordered = [...legal].sort((a, b) => (firstPly.get(b) ?? -1) - (firstPly.get(a) ?? -1));
    outer: for (const move1 of ordered) {
      const after1 = previous.copy({ stack: false });
      after1.push(move1);
      const touched1 = touchedFirst.get(move1) || touchedSquares(previous, move1);
      for (const move2 of after1.legalMoves()) {
        sequences += 1;
        if (sequences > 2500) break outer;
        const touched = new Set(touched1);
        for (const sq of touchedSquares(after1, move2)) touched.add(sq);
        after1.push(move2);
        const key = after1.transpositionKey();
        let score = null;
        if (!seen.has(key)) {
          seen.add(key);
          score = scorer.score(after1, touched) - 0.003;
        }
        after1.pop();
        if (score !== null && score > bar) {
          const board = previous.copy({ stack: false });
          board.push(move1);
          board.push(move2);
          candidates.push({ score, moves: [move1, move2], board });
        }
      }
    }
    candidates.sort((a, b) => b.score - a.score);
    best = candidates[0];
    secondScore = candidates.length > 1 ? candidates[1].score : 0;
  }

  const margin = best.score - secondScore;
  const accepted = best.score >= acceptScore;
  const uncertain = !accepted || best.score < 0.82 || margin < 0.012;
  if (!accepted) {
    const fallback = rawFallbackBoard(classification, previous.turn, castlingMode, tracker);
    if (fallback) {
      return makeMatch({
        board: fallback,
        score: best.score,
        margin,
        uncertain: true,
        resynced: true,
        reason: "Resynchronised from screen",
      });
    }
  }
  return makeMatch({
    board: best.board,
    moves: best.moves,
    score: best.score,
    margin,
    uncertain,
    reason: accepted ? "" : "Position did not match a legal move",
    conflicts: screenConflicts(best.board, classification),
  });
}

export function moveSan(board, uci) {
  try {
    const move = Move.fromUci(uci);
    return board.isLegal(move) ? board.san(move) : uci;
  } catch {
    return uci;
  }
}

export function pvSan(board, ucis, limit = 9) {
  const b = board.copy({ stack: false });
  const parts = [];
  for (const uci of ucis.slice(0, limit)) {
    let move;
    try {
      move = Move.fromUci(uci);
    } catch {
      break;
    }
    if (!b.isLegal(move)) break;
    parts.push(b.san(move));
    b.push(move);
  }
  return parts.join(" ");
}

