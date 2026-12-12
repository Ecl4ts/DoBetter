// Move grading, accuracy, PGN and opening names. The expected numbers come
// from the desktop app's chess_helper/review.py on the same input.

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

import { Board, Move } from "../lib/chess.js";
import { OPENINGS, OpeningBook } from "../lib/openings.js";
import * as R from "../lib/review.js";

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
OPENINGS.load(readFileSync(path.join(ROOT, "data", "openings.tsv"), "utf8"));

const near = (actual, expected, eps = 1e-5) => assert.ok(Math.abs(actual - expected) < eps, `${actual} != ${expected}`);

// Scholar's mate with a stored eval for each position (White's view).
const MOVES = ["e2e4", "e7e5", "f1c4", "b8c6", "d1h5", "g8f6", "h5f7"];
const EVALS = [
  { cp: 30, mate: null, best: "e2e4", depth: 20, lines: [["e2e4", 30, null], ["d2d4", 25, null]] },
  { cp: 35, mate: null, best: "e7e5", depth: 20, lines: [["e7e5", 35, null]] },
  { cp: 30, mate: null, best: "g1f3", depth: 20, lines: [["g1f3", 30, null]] },
  { cp: 30, mate: null, best: "g8f6", depth: 20, lines: [["g8f6", 30, null], ["b8c6", 45, null]] },
  { cp: 45, mate: null, best: "g1f3", depth: 20, lines: [["g1f3", 45, null]] },
  { cp: -20, mate: null, best: "g7g6", depth: 20, lines: [["g7g6", -20, null]] },
  { cp: null, mate: 1, best: "h5f7", depth: 20, lines: [["h5f7", null, 1]] },
];

function scholar() {
  const board = new Board();
  const record = new R.GameRecord(board);
  const evals = new Map();
  const boards = [board.copy()];
  MOVES.forEach((uci, i) => {
    evals.set(R.evalKey(board), EVALS[i]);
    board.push(Move.fromUci(uci));
    record.push(Move.fromUci(uci));
    boards.push(board.copy());
  });
  const grades = new Map();
  MOVES.forEach((uci, i) => {
    const g = R.gradeMove(boards[i], Move.fromUci(uci), i, evals.get(R.evalKey(boards[i])), evals.get(R.evalKey(boards[i + 1])));
    if (g) grades.set(i, g);
  });
  return { record, evals, grades };
}

test("win chance follows the lichess curve", () => {
  const expected = [0.397749, 24.88745, 50, 54.132889, 75.11255, 99.602251];
  [-2000, -300, 0, 45, 300, 2000].forEach((cp, i) => near(R.winPercent(cp, null), expected[i]));
  assert.equal(R.winPercent(null, 3), 100);
  assert.equal(R.winPercent(500, -2), 0);
  near(R.gameAccuracy([100, 90, 20, 75]), 59.309211);
  assert.equal(R.gameAccuracy([]), null);
});

test("grades a Scholar's mate like the desktop app", () => {
  const { grades } = scholar();
  const got = MOVES.map((_, i) => grades.get(i));
  assert.deepEqual(
    got.map((g) => g.grade),
    ["best", "best", "book", "excellent", "inaccuracy", "blunder", "best"],
  );
  near(got[3].loss, 1.374133);
  near(got[4].accuracy, 76.374564);
  near(got[5].loss, 51.840208);
  assert.equal(got[5].bestSan, "g6");
  assert.equal(got[6].san, "Qxf7#");
  assert.ok(got[5].bad && !got[3].bad);

  const summary = R.summarise(grades.values());
  near(summary.white.accuracy, 93.457678);
  near(summary.black.accuracy, 43.493937);
  assert.equal(summary.black.counts.blunder, 1);
  assert.equal(summary.white.moves, 4);
});

test("needs the eval before the move", () => {
  const board = new Board();
  assert.equal(R.gradeMove(board, Move.fromUci("e2e4"), 0, null, null), null);
  // Not one of the searched lines and no eval after: can't grade yet.
  const ev = { cp: 20, mate: null, best: "d2d4", depth: 12, lines: [["d2d4", 20, null]] };
  assert.equal(R.gradeMove(board, Move.fromUci("a2a3"), 40, ev, null), null);
});

test("letting a forced mate slip is at least a mistake", () => {
  // White mates with Qh5xf7; Qh5-g4 keeps a big edge but no mate.
  const board = new Board("r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4");
  const before = { cp: null, mate: 1, best: "h5f7", depth: 20, lines: [["h5f7", null, 1]] };
  const after = { cp: 150, mate: null, best: "f6g4", depth: 20, lines: [["f6g4", 150, null]] };
  const g = R.gradeMove(board, Move.fromUci("h5e2"), 40, before, after);
  assert.equal(g.grade, "blunder");
  // Even a "small" loss counts as a mistake when the mate is gone.
  const stillWinning = { cp: 1500, mate: null, best: "x", depth: 20, lines: [] };
  const g2 = R.gradeMove(board, Move.fromUci("h5h4"), 40, { ...before, lines: [["h5f7", null, 1], ["h5h4", 1500, null]] }, stillWinning);
  assert.equal(g2.grade, "mistake");
});

test("PGN matches python-chess", () => {
  const { record, evals, grades } = scholar();
  record.startedAt = new Date(2026, 11, 12);
  const pgn = record.pgn({ grades, evals, white: "Me", black: "Them" });
  assert.equal(
    pgn,
    [
      '[Event "DoBetter game"]',
      '[Site "?"]',
      '[Date "2026.12.12"]',
      '[Round "-"]',
      '[White "Me"]',
      '[Black "Them"]',
      '[Result "1-0"]',
      '[ECO "C23"]',
      "[Opening \"Bishop's Opening\"]",
      "",
      "1. e4 { [%eval 0.35] } 1... e5 { [%eval 0.30] } 2. Bc4 { [%eval 0.30] } 2...",
      "Nc6 { [%eval 0.45] } 3. Qh5 $6 { [%eval -0.20] Inaccuracy. Nf3 was best. } 3...",
      "Nf6 $4 { [%eval #1] Blunder. g6 was best. } 4. Qxf7# 1-0",
      "",
    ].join("\n"),
  );
  // A game from a set-up position says so.
  const custom = new R.GameRecord(new Board("4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"));
  custom.push(Move.fromUci("e2e4"));
  const text = custom.pgn();
  assert.match(text, /\[SetUp "1"\]\n\[FEN "4k3\/8\/8\/8\/8\/8\/4P3\/4K3 w - - 0 1"\]/);
  assert.match(text, /\n\n1\. e4 \*\n$/);
});

test("opening names by position", () => {
  assert.ok(OPENINGS.size > 3000);
  const board = new Board();
  for (const uci of ["e2e4", "c7c5"]) board.push(Move.fromUci(uci));
  const hit = OPENINGS.lookup(board);
  assert.equal(hit.eco, "B20");
  assert.match(hit.name, /Sicilian/);
  assert.equal(OPENINGS.lookup(new Board()), null);
  assert.equal(new OpeningBook("# c\nfoo\tA00\tTest").size, 1);
  // Transposition: 1.Nf3 d5 2.d4 reaches a named 1.d4 line too.
  const a = new Board();
  for (const uci of ["g1f3", "d7d5", "d2d4"]) a.push(Move.fromUci(uci));
  assert.ok(OPENINGS.isBook(a));
});
