// Game record, move grading, accuracy and PGN export.
// Port of chess_helper/review.py.
//
// Evaluations are stored per position (keyed by evalKey) as small objects,
// always from White's point of view like the engine payloads:
//
//   {cp: number|null, mate: number|null, best: uci|null, depth: number,
//    lines: [[uci, cp, mate], ...]}
//
// A move is graded by how much of the mover's winning chances it gave away
// (expected points, the same idea lichess and chess.com use): the win chance
// before the move against the win chance after it, both from the mover's side.

import { Move, STARTING_FEN, WHITE } from "./chess.js";
import { OPENINGS } from "./openings.js";

// Grades, best first. "book" is an opening-theory move.
export const BEST = "best";
export const EXCELLENT = "excellent";
export const GOOD = "good";
export const BOOK = "book";
export const INACCURACY = "inaccuracy";
export const MISTAKE = "mistake";
export const BLUNDER = "blunder";

export const GRADES = [BEST, EXCELLENT, GOOD, BOOK, INACCURACY, MISTAKE, BLUNDER];

export const LABELS = {
  [BEST]: "Best",
  [EXCELLENT]: "Excellent",
  [GOOD]: "Good",
  [BOOK]: "Book",
  [INACCURACY]: "Inaccuracy",
  [MISTAKE]: "Mistake",
  [BLUNDER]: "Blunder",
};

// Short marks drawn in the badge.
export const SYMBOLS = {
  [BEST]: "★",
  [EXCELLENT]: "!",
  [GOOD]: "✓",
  [BOOK]: "B",
  [INACCURACY]: "?!",
  [MISTAKE]: "?",
  [BLUNDER]: "??",
};

export const COLOURS = {
  [BEST]: "#81B64C",
  [EXCELLENT]: "#96BC4B",
  [GOOD]: "#95AF8A",
  [BOOK]: "#A88865",
  [INACCURACY]: "#F7C631",
  [MISTAKE]: "#FFA459",
  [BLUNDER]: "#FA412D",
};

// PGN move annotations ($6 dubious, $2 mistake, $4 blunder).
const NAGS = { [INACCURACY]: 6, [MISTAKE]: 2, [BLUNDER]: 4 };

// Upper bounds, in win-chance percentage points given away.
const EXCELLENT_MAX = 2;
const GOOD_MAX = 5;
const INACCURACY_MAX = 10;
const MISTAKE_MAX = 20;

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
  return { cp: top[1], mate: top[2], best: top[0], depth: Math.trunc(payload.depth || 0), lines: out };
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

const isBad = (grade) => grade === INACCURACY || grade === MISTAKE || grade === BLUNDER;

/** Grade ``move`` played in ``before``. Needs the eval of the position
 * before; the eval after is used unless the move is one of the searched
 * lines (same search = consistent numbers). Returns null when it can't. */
export function gradeMove(before, move, ply, evBefore, evAfter, book = OPENINGS) {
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

  const whiteBefore = whiteWin(evBefore);
  let whiteAfter = finalWinPercent(after);
  if (whiteAfter === null) whiteAfter = lineWin(evBefore, uci);
  if (whiteAfter === null && evBefore.best === uci) whiteAfter = whiteBefore; // the engine's own choice loses nothing
  if (whiteAfter === null) {
    if (!evAfter) return null;
    whiteAfter = whiteWin(evAfter);
  }
  if (whiteBefore === null || whiteAfter === null) return null;

  const mineBefore = mover === WHITE ? whiteBefore : 100 - whiteBefore;
  const mineAfter = mover === WHITE ? whiteAfter : 100 - whiteAfter;
  let loss = Math.max(0, mineBefore - mineAfter);

  const best = evBefore.best || null;
  let bestSan = "";
  if (best) {
    try {
      bestSan = before.san(Move.fromUci(best));
    } catch {
      bestSan = best;
    }
  }

  let grade;
  if (best === uci) {
    grade = BEST;
    loss = 0;
  } else if (ply < BOOK_PLIES && book && book.isBook(after)) grade = BOOK;
  else if (loss <= EXCELLENT_MAX) grade = EXCELLENT;
  else if (loss <= GOOD_MAX) grade = GOOD;
  else if (loss <= INACCURACY_MAX) grade = INACCURACY;
  else if (loss <= MISTAKE_MAX) grade = MISTAKE;
  else grade = BLUNDER;

  // Letting a forced mate slip is at least a mistake, even when the position
  // stays winning.
  const moverMate = evBefore.mate;
  if (moverMate !== null && moverMate !== undefined && moverMate > 0 === (mover === WHITE) && grade !== BEST) {
    const afterMate = evAfter ? evAfter.mate : null;
    const lw = lineWin(evBefore, uci);
    const stillMating =
      after.isCheckmate() ||
      (afterMate !== null && afterMate !== undefined && afterMate > 0 === (mover === WHITE)) ||
      lw === 0 ||
      lw === 100;
    if (!stillMating && GRADES.indexOf(grade) < GRADES.indexOf(MISTAKE)) grade = MISTAKE;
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
    accuracy: grade === BEST || grade === BOOK ? 100 : moveAccuracy(loss),
    best,
    bestSan,
    whiteAfter,
  };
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
   * moves carry their eval, and inaccuracies, mistakes and blunders their
   * mark and the better move. */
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
      if (grade && grade.bad) {
        const nag = NAGS[grade.grade];
        if (nag) tokens.push(`$${nag}`);
        if (grade.bestSan) comment.push(`${grade.label}. ${grade.bestSan} was best.`);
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

