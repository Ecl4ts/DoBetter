// Game record, move grading, accuracy and PGN export.
// Port of chess_helper/review.py.
//
// Evaluations are stored per position (keyed by evalKey) as small objects,
// always from White's point of view like the engine payloads:
//
//   {cp: number|null, mate: number|null, best: uci|null, depth: number,
//    lines: [[uci, cp, mate], ...], pv: [uci, ...]}
//
// A move is graded by how much of the mover's winning chances it gave away
// (expected points, the same idea lichess and chess.com use): the win chance
// before the move against the win chance after it, both from the mover's side.

import { KING, Move, PAWN, QUEEN, STARTING_FEN, WHITE, codeColor, codeType, pieceCode } from "./chess.js";
import { OPENINGS } from "./openings.js";

// Grades, best first. "book" is an opening-theory move, "miss" a chance the
// opponent gave (or a forced mate) that was let go.
export const BRILLIANT = "brilliant";
export const GREAT = "great";
export const BEST = "best";
export const EXCELLENT = "excellent";
export const GOOD = "good";
export const BOOK = "book";
export const INACCURACY = "inaccuracy";
export const MISTAKE = "mistake";
export const MISS = "miss";
export const BLUNDER = "blunder";

export const GRADES = [BRILLIANT, GREAT, BEST, EXCELLENT, GOOD, BOOK, INACCURACY, MISTAKE, MISS, BLUNDER];

export const LABELS = {
  [BRILLIANT]: "Brilliant",
  [GREAT]: "Great",
  [BEST]: "Best",
  [EXCELLENT]: "Excellent",
  [GOOD]: "Good",
  [BOOK]: "Book",
  [INACCURACY]: "Inaccuracy",
  [MISTAKE]: "Mistake",
  [MISS]: "Miss",
  [BLUNDER]: "Blunder",
};

// Plain-text marks, for places that can't draw the icons.
export const SYMBOLS = {
  [BRILLIANT]: "!!",
  [GREAT]: "!",
  [BEST]: "★",
  [EXCELLENT]: "👍",
  [GOOD]: "✓",
  [BOOK]: "📖",
  [INACCURACY]: "?!",
  [MISTAKE]: "?",
  [MISS]: "✕",
  [BLUNDER]: "??",
};

export const COLOURS = {
  [BRILLIANT]: "#1FB5A5",
  [GREAT]: "#4A90D9",
  [BEST]: "#81B64C",
  [EXCELLENT]: "#96BC4B",
  [GOOD]: "#95AF8A",
  [BOOK]: "#A88865",
  [INACCURACY]: "#F7C631",
  [MISTAKE]: "#FFA459",
  [MISS]: "#E2557B",
  [BLUNDER]: "#FA412D",
};

// The badge icons, drawn in white on a disc of the grade's colour. Shapes in
// a 24 x 24 box, the same data as ICONS in chess_helper/review.py:
//   ["fill", path] / ["stroke", path, width] / ["rect", x, y, w, h, radius]
// The "!" and "?" marks are shapes too, so they don't depend on fonts.
export const ICONS = {
  [BRILLIANT]: [["rect", 7.86, 5.43, 2.88, 8.91, 1.44], ["rect", 7.59, 16.05, 3.42, 3.42, 1.71], ["rect", 13.26, 5.43, 2.88, 8.91, 1.44], ["rect", 12.99, 16.05, 3.42, 3.42, 1.71]],
  [GREAT]: [["rect", 10.4, 4.7, 3.2, 9.9, 1.6], ["rect", 10.1, 16.5, 3.8, 3.8, 1.9]],
  [BEST]: [["fill", "M12 3.6 L14.2 9.4 L20.4 9.7 L15.5 13.6 L17.2 19.6 L12 16.2 L6.8 19.6 L8.5 13.6 L3.6 9.7 L9.8 9.4 Z"]],
  [EXCELLENT]: [["rect", 4.0, 10.5, 3.5, 9.0, 1.0], ["fill", "M9 19.5 V11 L12.5 5.5 C13 4.6 14.6 4.9 14.6 6.1 V9.5 H18.3 C19.4 9.5 20.2 10.5 19.9 11.6 L18.4 18 C18.2 18.9 17.4 19.5 16.5 19.5 Z"]],
  [GOOD]: [["stroke", "M6 12.5 L10 16.5 L18 7.5", 3.0]],
  [BOOK]: [["fill", "M11.3 7.2 C9.4 5.9 6.7 5.5 4 5.8 V17.8 C6.7 17.5 9.4 17.9 11.3 19.1 Z"], ["fill", "M12.7 7.2 C14.6 5.9 17.3 5.5 20 5.8 V17.8 C17.3 17.5 14.6 17.9 12.7 19.1 Z"]],
  [INACCURACY]: [["stroke", "M6.51 9.11 C6.51 7.24 7.79 6.05 9.49 6.05 C11.27 6.05 12.46 7.24 12.46 8.86 C12.46 10.38 11.44 11.06 10.51 11.66 C9.74 12.17 9.4 12.68 9.4 13.7", 2.55], ["rect", 7.79, 15.82, 3.23, 3.23, 1.61], ["rect", 14.74, 5.79, 2.72, 8.42, 1.36], ["rect", 14.49, 15.82, 3.23, 3.23, 1.61]],
  [MISTAKE]: [["stroke", "M8.6 8.6 C8.6 6.4 10.1 5 12.1 5 C14.2 5 15.6 6.4 15.6 8.3 C15.6 10.1 14.4 10.9 13.3 11.6 C12.4 12.2 12 12.8 12 14", 3.0], ["rect", 10.1, 16.5, 3.8, 3.8, 1.9]],
  [MISS]: [["stroke", "M7.5 7.5 L16.5 16.5 M16.5 7.5 L7.5 16.5", 3.2]],
  [BLUNDER]: [["stroke", "M5.31 9.21 C5.31 7.41 6.54 6.26 8.18 6.26 C9.9 6.26 11.05 7.41 11.05 8.97 C11.05 10.44 10.07 11.1 9.17 11.67 C8.43 12.16 8.1 12.66 8.1 13.64", 2.46], ["rect", 6.54, 15.69, 3.12, 3.12, 1.56], ["stroke", "M13.11 9.21 C13.11 7.41 14.34 6.26 15.98 6.26 C17.7 6.26 18.85 7.41 18.85 8.97 C18.85 10.44 17.87 11.1 16.97 11.67 C16.23 12.16 15.9 12.66 15.9 13.64", 2.46], ["rect", 14.34, 15.69, 3.12, 3.12, 1.56]],
};

// PGN move annotations ($3 brilliant, $1 good, $6 dubious, $2 mistake, $4 blunder).
const NAGS = { [BRILLIANT]: 3, [GREAT]: 1, [INACCURACY]: 6, [MISTAKE]: 2, [MISS]: 2, [BLUNDER]: 4 };

export const BAD = [INACCURACY, MISTAKE, MISS, BLUNDER];

// Upper bounds, in win-chance percentage points given away.
const EXCELLENT_MAX = 2;
const GOOD_MAX = 5;
const INACCURACY_MAX = 10;
const MISTAKE_MAX = 20;

// Brilliant: a sound sacrifice of at least this much material (pawns), by a
// side that keeps a fair game and wasn't winning easily without it.
const BRILLIANT_SACRIFICE = 2;
const BRILLIANT_AFTER_MIN = 45;
const BRILLIANT_WITHOUT_MAX = 92;
// Great: the only good move. The engine's second choice has to be this much
// worse, and not still clearly winning.
const GREAT_GAP = 15;
const GREAT_SECOND_MAX = 80;
const GREAT_BEST_MIN = 30;
// Winning this much material (pawns) by a capture is too obvious to be Great.
const GREAT_FREE_PIECE = 2;
// Miss: the opponent's last move gave away at least this much, and the reply
// gave it back.
const MISS_GIFT_MIN = INACCURACY_MAX;
// A forced mate this short is never let go by accident of search depth.
const SHORT_MATE = 3;
// Moves of the best line kept with a stored eval (to follow a forced mate).
const PV_KEPT = 60;

// A position counts as "book" only in the first moves of a game.
export const BOOK_PLIES = 30;

/** Key for stored evals: pieces and side to move. Castling rights are left
 * out on purpose: the screen reader may infer them differently from a
 * board built by playing the moves. */
export function evalKey(board) {
  return `${board.boardFen()} ${board.turn === WHITE ? "w" : "b"}`;
}

export function evalKeyFen(fen) {
  return String(fen || "")
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .join(" ");
}

/** White's chance of winning (0..100) for a White-POV score. */
export function winPercent(cp, mate) {
  if (mate !== null && mate !== undefined) {
    if (mate > 0) return 100;
    if (mate < 0) return 0;
    return 50;
  }
  if (cp === null || cp === undefined) return 50;
  const c = Math.max(-1500, Math.min(1500, Math.trunc(cp)));
  return 50 + 50 * (2 / (1 + Math.exp(-0.00368208 * c)) - 1);
}

/** White's result for a finished game (null while it goes on). */
export function finalWinPercent(board) {
  if (board.isCheckmate()) return board.turn === WHITE ? 0 : 100;
  if (board.isStalemate() || board.isInsufficientMaterial() || board.isFiftyMoves() || board.isRepetition(3)) return 50;
  return null;
}

/** Turn an engine payload (best line plus ``lines``) into a stored eval. */
export function evalFromPayload(payload) {
  if (!payload) return null;
  const lines = payload.lines && payload.lines.length ? payload.lines : [payload];
  const out = [];
  for (const line of lines) {
    const move = line.best_move;
    if (!move) continue;
    out.push([String(move), line.score_cp ?? null, line.mate ?? null]);
  }
  if (!out.length) return null;
  const top = out[0];
  const pv = (lines[0].pv || []).slice(0, PV_KEPT).map(String);
  return { cp: top[1], mate: top[2], best: top[0], depth: Math.trunc(payload.depth || 0), lines: out, pv };
}

/** The forced mate in ``ev`` (an eval of ``before``) that still stands after
 * ``move``, as a White-POV eval of the next position, or null.
 *
 * Stockfish reports a mate only once its search reaches it, so a new search of
 * the next position shows an ordinary score for a while. A forced mate stays
 * forced, though: whatever the losing side plays, the mate is still there (in
 * at most as many moves), and when the winning side plays a mating move it is
 * one move closer. */
export function carryMate(before, move, ev) {
  if (!ev) return null;
  const uci = typeof move === "string" ? move : move.uci();
  const side = before.turn === WHITE ? 1 : -1;
  const pv = (ev.pv || []).map(String);
  const rest = pv.length && pv[0] === uci ? pv.slice(1) : [];
  let mate = null;
  for (const [lineMove, , lineMate] of ev.lines || []) {
    if (lineMove === uci && lineMate) {
      mate = Math.trunc(lineMate);
      break;
    }
  }
  const top = ev.mate ? Math.trunc(ev.mate) : null;
  if (mate === null && top !== null) {
    if (top * side < 0) mate = top; // being mated: every move still loses
    else if (pv.length && pv[0] === uci) mate = top; // the mating line itself
  }
  if (mate === null) return null;
  if (mate * side > 0) {
    // The mover mates: one move fewer to go, and mate in one is the end.
    if (Math.abs(mate) <= 1) return null;
    mate -= side;
  }
  return { cp: null, mate, best: rest[0] || null, depth: Math.trunc(ev.depth || 0), lines: [], pv: rest, kept: true };
}

export function whiteWin(ev) {
  if (!ev) return null;
  return winPercent(ev.cp, ev.mate);
}

/** White's win chance after ``uci`` according to the search of the position
 * before it (its MultiPV line), when the move was one of them. */
export function lineWin(ev, uci) {
  for (const [move, cp, mate] of ev.lines || []) {
    if (move === uci) return winPercent(cp, mate);
  }
  return null;
}

/** Lichess' per-move accuracy from the win-chance points lost. */
export function moveAccuracy(loss) {
  const value = 103.1668 * Math.exp(-0.04354 * Math.max(0, loss)) - 3.1669;
  return Math.max(0, Math.min(100, value));
}

/** Average of the arithmetic and harmonic mean (a single bad move pulls it
 * down more than a plain average). */
export function gameAccuracy(values) {
  const v = values.map((x) => Math.max(0, Math.min(100, x)));
  if (!v.length) return null;
  const mean = v.reduce((a, b) => a + b, 0) / v.length;
  const harmonic = v.length / v.reduce((a, b) => a + 1 / Math.max(b, 1), 0);
  return (mean + harmonic) / 2;
}

const isBad = (grade) => BAD.includes(grade);

// Material values for sacrifices, in pawns.
const VALUES = [0, 1, 3, 3, 5, 9, 0]; // by piece type, PAWN 1 .. KING 6
// Order to capture with: cheapest first, the king last.
const ORDER = [0, 1, 3, 3, 5, 9, 100];

function captureMove(board, from, to) {
  const rank = to >> 3;
  const promotion = codeType(board.pieceAt(from)) === PAWN && (rank === 0 || rank === 7) ? QUEEN : 0;
  return new Move(from, to, promotion);
}

/** Material (pawns) ``side`` wins by starting a run of captures on
 * ``square``, both sides capturing with their cheapest piece and stopping
 * when it no longer pays; 0 when capturing doesn't pay. ``side`` must be the
 * one to move in ``board``; the first capture has to be legal. */
export function exchangeGain(board, square, side) {
  const target = board.pieceAt(square);
  if (!target || codeColor(target) === side) return 0;
  const work = board.copy({ stack: false });
  const gains = [];
  let onSquare = VALUES[codeType(target)];
  let turn = side;
  let first = true;
  for (;;) {
    let attackers = work.attackers(turn, square);
    if (first) {
      const legal = board.legalMoves();
      attackers = attackers.filter((s) => legal.some((m) => m.equals(captureMove(board, s, square))));
      first = false;
    }
    if (!attackers.length) break;
    let from = attackers[0];
    for (const s of attackers) if (ORDER[codeType(work.pieceAt(s))] < ORDER[codeType(work.pieceAt(from))]) from = s;
    const kind = codeType(work.pieceAt(from));
    if (kind === KING && work.attackers(!turn, square).length) break; // the king can't take a defended piece
    gains.push(onSquare);
    onSquare = ORDER[kind];
    work.removePieceAt(from);
    work.setPieceAt(square, pieceCode(kind, turn));
    turn = !turn;
  }
  let score = 0;
  for (let k = gains.length - 1; k >= 0; k--) score = Math.max(0, gains[k] - score);
  return score;
}

/** Material ``move`` takes (a promotion counts what the pawn becomes). */
export function capturedValue(before, move) {
  let value;
  if (before.isEnPassant(move)) value = 1;
  else {
    const piece = before.pieceAt(move.to);
    value = piece ? VALUES[codeType(piece)] : 0;
  }
  if (move.promotion) value += VALUES[move.promotion] - 1;
  return value;
}

/** Material (pawns) ``move`` offers the opponent: the most they can win
 * with captures straight after it, less what the move took. Pieces that
 * were already en prise before the move only count for what the move added
 * to their danger. */
export function sacrifice(before, move) {
  if (before.isCheck()) return 0;
  const mover = before.turn;
  const after = before.copy({ stack: false });
  after.push(move);
  if (after.isGameOver()) return 0;
  const opponent = !mover;
  const passed = before.copy({ stack: false }); // the opponent to move, nothing played
  passed.turn = !passed.turn;
  passed.ep = -1;
  let offered = 0;
  for (const [square, code] of after.pieceMap()) {
    if (codeColor(code) !== mover || codeType(code) === KING) continue;
    if (!after.attackers(opponent, square).length) continue;
    let gain = exchangeGain(after, square, opponent);
    if (gain <= 0) continue;
    if (square !== move.to) gain -= exchangeGain(passed, square, opponent);
    offered = Math.max(offered, gain);
  }
  return offered - capturedValue(before, move);
}

const has = (x) => x !== null && x !== undefined;
/** A White-POV [cp, mate] from the mover's side. */
const moverSide = (cp, mate, mover) =>
  mover === WHITE ? [has(cp) ? cp : null, has(mate) ? mate : null] : [has(cp) ? -cp : null, has(mate) ? -mate : null];
const mine = (white, mover) => (mover === WHITE ? white : 100 - white);
/** ``grade``, or ``floor`` when that is worse. */
const worse = (grade, floor) => (GRADES.indexOf(grade) >= GRADES.indexOf(floor) ? grade : floor);

/** Grade ``move`` played in ``before``.
 *
 * Needs the evals of the positions before and after the move (null is
 * returned until both are in). The win chance after the move comes from the
 * search of the position before when the move was one of its lines (same
 * search = consistent numbers), except that a forced mate the search after
 * the move found always counts. ``evPrev`` is the eval of the position
 * before the opponent's last move; with it a move that gives back what the
 * opponent just gave away is a Miss. */
export function gradeMove(before, move, ply, evBefore, evAfter, evPrev = null, book = OPENINGS) {
  if (!evBefore) return null;
  const after = before.copy({ stack: false });
  let san;
  try {
    san = before.san(move);
  } catch {
    san = move.uci();
  }
  after.push(move);
  const mover = before.turn;
  const uci = move.uci();
  const best = evBefore.best || null;

  const whiteBefore = whiteWin(evBefore);
  if (whiteBefore === null) return null;
  const mineBefore = mine(whiteBefore, mover);
  const [cpBefore, mateBeforeRaw] = moverSide(evBefore.cp, evBefore.mate, mover);
  const mateBefore = mateBeforeRaw ? mateBeforeRaw : null;

  // The mover's side of things after the move: win chance, forced mate
  // (> 0: the mover mates) and centipawns.
  let cpAfter = null;
  let mateAfter = null;
  let mineAfter;
  const done = finalWinPercent(after);
  if (done !== null) {
    mineAfter = mine(done, mover);
    if (after.isCheckmate()) mateAfter = 1;
  } else {
    if (!evAfter) return null;
    const [aCp, aMate] = moverSide(evAfter.cp, evAfter.mate, mover);
    let line = null;
    for (const [lineUci, lCp, lMate] of evBefore.lines || []) {
      if (lineUci === uci) {
        line = moverSide(lCp, lMate, mover);
        break;
      }
    }
    if (aMate) {
      // A mate the search after the move found is a fact; trust it over a
      // shallower look from the position before.
      mateAfter = aMate;
      mineAfter = aMate > 0 ? 100 : 0;
    } else if (line) {
      [cpAfter, mateAfter] = line;
      mineAfter = winPercent(cpAfter, mateAfter); // already the mover's side
    } else if (best === uci) {
      cpAfter = cpBefore;
      mateAfter = mateBefore;
      mineAfter = mineBefore; // the engine's own choice loses nothing
    } else {
      cpAfter = aCp;
      mineAfter = mine(whiteWin(evAfter), mover);
    }
    if (mateAfter === 0) mateAfter = null;
  }
  const whiteAfter = mover === WHITE ? mineAfter : 100 - mineAfter;
  let loss = Math.max(0, mineBefore - mineAfter);

  let bestSan = "";
  if (best) {
    try {
      bestSan = before.san(Move.fromUci(best));
    } catch {
      bestSan = best;
    }
  }

  const wasMated = mateBefore !== null && mateBefore < 0;
  const isMated = mateAfter !== null && mateAfter < 0;
  const hadMate = mateBefore !== null && mateBefore > 0;
  const hasMate = mateAfter !== null && mateAfter > 0;
  const inBook = ply < BOOK_PLIES && !!book && book.isBook(after);

  let grade;
  if (best === uci && !(isMated && !wasMated)) {
    grade = BEST;
    loss = 0;
  } else if (inBook && !isMated) grade = BOOK;
  else if (loss <= EXCELLENT_MAX) grade = EXCELLENT;
  else if (loss <= GOOD_MAX) grade = GOOD;
  else if (loss <= INACCURACY_MAX) grade = INACCURACY;
  else if (loss <= MISTAKE_MAX) grade = MISTAKE;
  else grade = BLUNDER;

  // Mates count more than the win-chance curve says: near the ends of it a
  // side that is well ahead or behind hardly moves on it.
  if (isMated && !wasMated) {
    grade = BLUNDER; // walked into a forced mate
  } else if (isMated && wasMated && grade !== BEST) {
    // Already being mated: only hurrying it along costs anything.
    const held = -mateBefore;
    const now = -mateAfter;
    if (now <= 1 && held >= 3) grade = worse(grade, MISTAKE);
    else if (now < held && grade === EXCELLENT) grade = GOOD;
  } else if (hadMate && !hasMate && grade !== BEST) {
    // Let a forced mate go.
    if (mineAfter <= 50) grade = BLUNDER;
    else if (mateBefore <= SHORT_MATE || cpAfter === null || cpAfter <= 999) grade = MISS;
    else grade = worse(grade, INACCURACY); // a long mate, and still crushing
  }

  // Gave back what the opponent's last move gave away.
  if ((grade === MISTAKE || grade === BLUNDER) && evPrev && !isMated) {
    const whitePrev = whiteWin(evPrev);
    if (whitePrev !== null) {
      const minePrev = mine(whitePrev, mover);
      if (mineBefore - minePrev > MISS_GIFT_MIN && mineAfter >= minePrev - GOOD_MAX) grade = MISS;
    }
  }

  if ((grade === BEST || grade === EXCELLENT) && !inBook) {
    grade = upgrade(before, move, grade, evBefore, mover, mineBefore, mineAfter, after);
  }

  return {
    ply,
    move: uci,
    san,
    colour: mover,
    grade,
    label: LABELS[grade] || grade,
    bad: isBad(grade),
    loss,
    accuracy: grade === BRILLIANT || grade === GREAT || grade === BEST || grade === BOOK ? 100 : moveAccuracy(loss),
    best,
    bestSan,
    whiteAfter,
  };
}

function lineMine(line, mover) {
  if (!Array.isArray(line) || line.length < 3) return null;
  return mine(winPercent(line[1], line[2]), mover);
}

/** Brilliant (a sound sacrifice) or Great (the only good move). */
function upgrade(before, move, grade, evBefore, mover, mineBefore, mineAfter, after) {
  if (before.isCheck() || after.isCheckmate()) return grade;
  const lines = evBefore.lines || [];
  const second = lines.length >= 2 ? lineMine(lines[1], mover) : null;

  // Brilliant: gives up material and keeps a fair game, where the side
  // wasn't winning easily anyway.
  const without = second !== null ? second : mineBefore;
  if (mineAfter >= BRILLIANT_AFTER_MIN && without <= BRILLIANT_WITHOUT_MAX) {
    if (sacrifice(before, move) >= BRILLIANT_SACRIFICE) return BRILLIANT;
  }

  // Great: the engine's move, and every other one is clearly worse.
  if (grade !== BEST || second === null) return grade;
  const top = lineMine(lines[0], mover);
  if (top === null || top < GREAT_BEST_MIN || second > GREAT_SECOND_MAX || top - second < GREAT_GAP) return grade;
  // Not when it is the obvious move: taking back on the square the opponent
  // just took on, or grabbing a piece that wasn't defended well.
  if (before.isCapture(move)) {
    const last = before.stack.length ? before.stack[before.stack.length - 1].move : null;
    if (last && last.to === move.to) return grade;
    if (capturedValue(before, move) - exchangeGain(after, move.to, !mover) >= GREAT_FREE_PIECE) return grade;
  }
  return GREAT;
}

/** Pieces and side to move: what has to agree for two reads of the board to
 * be the same point of the game (castling rights may be re-inferred). */
export function positionKey(board) {
  return `${board.boardFen()} ${board.turn === WHITE ? "w" : "b"}`;
}

const pad2 = (n) => String(n).padStart(2, "0");
const pick = (table, key) => (!table ? null : table instanceof Map ? table.get(key) || null : table[key] || null);

/** The moves seen since a known position, for review and PGN. */
export class GameRecord {
  constructor(start) {
    this.start = start.copy({ stack: false });
    this.moves = [];
    this.startedAt = new Date();
    this._end = this.start.copy({ stack: false });
  }

  get length() {
    return this.moves.length;
  }

  /** The current position, with the recorded moves on its stack. */
  end() {
    const board = this.start.copy({ stack: false });
    for (const move of this.moves) board.push(move);
    return board;
  }

  endKey() {
    return positionKey(this._end);
  }

  push(move) {
    if (!this._end.isLegal(move)) return false;
    this._end.push(move);
    this.moves.push(move);
    return true;
  }

  /** The last ``count`` moves with the position before each, oldest first:
   * [[board, move], ...]. */
  tail(count) {
    const board = this._end.copy();
    const out = [];
    for (let i = 0; i < Math.min(count, this.moves.length); i++) {
      const move = board.pop();
      out.push([board.copy({ stack: false }), move]);
    }
    return out.reverse();
  }

  /** Every position from the start to the end (n + 1 boards), each with the
   * moves before it on its stack. */
  boards() {
    const board = this.start.copy({ stack: false });
    const out = [board.copy()];
    for (const move of this.moves) {
      board.push(move);
      out.push(board.copy());
    }
    return out;
  }

  isStandardStart() {
    return this.start.fen() === STARTING_FEN;
  }

  opening(book = OPENINGS) {
    return book ? book.deepest(this.boards().slice(0, BOOK_PLIES + 1)) : null;
  }

  result() {
    return this.end().result({ claimDraw: true });
  }

  /** PGN text; with ``grades`` (ply -> grade) and ``evals`` (evalKey -> eval)
   * moves carry their eval, brilliant and great moves their mark, and
   * inaccuracies, mistakes, misses and blunders their mark and the better
   * move. */
  pgn({ grades = null, evals = null, white = "?", black = "?", book = OPENINGS } = {}) {
    const d = this.startedAt;
    const result = this.result();
    const headers = [
      ["Event", "DoBetter game"],
      ["Site", "?"],
      ["Date", `${d.getFullYear()}.${pad2(d.getMonth() + 1)}.${pad2(d.getDate())}`],
      ["Round", "-"],
      ["White", white],
      ["Black", black],
      ["Result", result],
    ];
    if (!this.isStandardStart()) {
      headers.push(["SetUp", "1"], ["FEN", this.start.fen()]);
    }
    const name = this.opening(book);
    if (name) headers.push(["ECO", name.eco], ["Opening", name.name]);
    const quote = (v) => String(v).replace(/\\/g, "\\\\").replace(/"/g, '\\"');
    const lines = headers.map(([k, v]) => `[${k} "${quote(v)}"]`);

    const tokens = [];
    const board = this.start.copy({ stack: false });
    let needNumber = true;
    this.moves.forEach((move, ply) => {
      const san = board.san(move);
      if (board.turn === WHITE) tokens.push(`${board.fullmove}.`);
      else if (needNumber) tokens.push(`${board.fullmove}...`);
      tokens.push(san);
      board.push(move);
      needNumber = false;
      const grade = pick(grades, ply);
      const ev = pick(evals, evalKey(board));
      const comment = [];
      if (ev && finalWinPercent(board) === null) {
        if (ev.mate !== null && ev.mate !== undefined) comment.push(`[%eval #${Math.trunc(ev.mate)}]`);
        else if (ev.cp !== null && ev.cp !== undefined) comment.push(`[%eval ${(Math.trunc(ev.cp) / 100).toFixed(2)}]`);
      }
      if (grade) {
        const nag = NAGS[grade.grade];
        if (nag) tokens.push(`$${nag}`);
        if (grade.bad && grade.bestSan) comment.push(`${grade.label}. ${grade.bestSan} was best.`);
        else if (grade.grade === BRILLIANT || grade.grade === GREAT) comment.push(`${grade.label} move.`);
      }
      if (comment.length) {
        tokens.push("{", ...comment.join(" ").replace(/[{}]/g, "").split(" "), "}");
        needNumber = true;
      }
    });
    tokens.push(result);

    // Wrap the movetext at 80 columns like python-chess does.
    const text = [];
    let current = "";
    for (const token of tokens) {
      // python-chess writes "token " and breaks when that would pass column 80.
      if (current && current.length + 1 + token.length + 1 > 80) {
        text.push(current);
        current = token;
      } else {
        current = current ? `${current} ${token}` : token;
      }
    }
    if (current) text.push(current);
    return `${lines.join("\n")}\n\n${text.join("\n")}\n`;
  }
}

/** Accuracy and grade counts per side: {white: {...}, black: {...}}. */
export function summarise(grades) {
  const list = Array.from(grades);
  const out = {};
  for (const [name, colour] of [
    ["white", WHITE],
    ["black", !WHITE],
  ]) {
    const mine = list.filter((g) => g.colour === colour);
    const counts = Object.fromEntries(GRADES.map((g) => [g, 0]));
    for (const g of mine) counts[g.grade] += 1;
    out[name] = { accuracy: gameAccuracy(mine.map((g) => g.accuracy)), counts, moves: mine.length };
  }
  return out;
}

