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

test("letting a short forced mate slip is a miss", () => {
  // White mates with Qh5xf7; Qh5-e2 keeps an edge but no mate.
  const board = new Board("r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4");
  const before = { cp: null, mate: 1, best: "h5f7", depth: 20, lines: [["h5f7", null, 1]] };
  const after = { cp: 150, mate: null, best: "f6g4", depth: 20, lines: [["f6g4", 150, null]] };
  const g = R.gradeMove(board, Move.fromUci("h5e2"), 40, before, after);
  assert.equal(g.grade, "miss");
  assert.ok(g.bad);
  // Even a "small" loss counts when the mate is gone.
  const stillWinning = { cp: 1500, mate: null, best: "x", depth: 20, lines: [] };
  const g2 = R.gradeMove(board, Move.fromUci("h5h4"), 40, { ...before, lines: [["h5f7", null, 1], ["h5h4", 1500, null]] }, stillWinning);
  assert.equal(g2.grade, "miss");
});

// The same scenarios as the desktop app's grading checks.
const ev = (cp = null, mate = null, best = null, lines = null) => ({
  cp, mate, best, depth: 14, lines: lines !== null ? lines : best ? [[best, cp, mate]] : [],
});
function grade(fen, uci, before, after, prev = null, ply = 40) {
  const g = R.gradeMove(new Board(fen), Move.fromUci(uci), ply, before, after, prev);
  return g ? g.grade : null;
}

test("allowing a forced mate is a blunder, even when well ahead", () => {
  // White is a queen up and plays Rd7??; Black mates on e1.
  const fen = "4r1k1/5ppp/8/8/Q7/8/5PPP/3R2K1 w - - 0 1";
  assert.equal(grade(fen, "d1d7", ev(900, null, "g2g3"), ev(null, -1)), R.BLUNDER);
  // Also when a shallow search thought the move was best.
  assert.equal(grade(fen, "d1d7", ev(900, null, "d1d7"), ev(null, -1)), R.BLUNDER);
  // Black, already lost, walks into a mate.
  const fenb = "6k1/5ppp/8/8/8/8/5PPP/3RQ1K1 b - - 0 1";
  assert.equal(grade(fenb, "g8f8", ev(950, null, "h7h6"), ev(null, 2)), R.BLUNDER);
});

test("being mated anyway only costs for hurrying it", () => {
  const fenb = "6k1/5ppp/8/8/8/8/5PPP/3RQ1K1 b - - 0 1";
  assert.equal(grade(fenb, "h7h6", ev(null, 5, "h7h6"), ev(null, 5)), R.BEST);
  assert.equal(grade(fenb, "g7g6", ev(null, 5, "h7h6"), ev(null, 4)), R.GOOD);
  assert.equal(grade(fenb, "g8f8", ev(null, 5, "h7h6"), ev(null, 1)), R.MISTAKE);
});

test("letting a mate go", () => {
  const fen = "4r1k1/5ppp/8/8/Q7/8/5PPP/3R2K1 w - - 0 1";
  assert.equal(grade(fen, "g2g3", ev(null, 1, "a4e8"), ev(900)), R.MISS);
  assert.equal(grade(fen, "g2g3", ev(null, 7, "a4e8"), ev(1400)), R.INACCURACY);
  assert.equal(grade(fen, "g2g3", ev(null, 2, "a4e8"), ev(0)), R.BLUNDER);
  assert.equal(grade(fen, "g2g3", ev(null, 1, "a4e8"), ev(null, 3)), R.EXCELLENT);
});

test("ordinary grades and a miss after a gift", () => {
  const start = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
  assert.equal(grade(start, "e2e4", ev(30, null, "e2e4"), ev(30)), R.BEST);
  assert.equal(grade(start, "d2d4", ev(30, null, "e2e4"), ev(25), null, 0), R.BOOK);
  assert.equal(grade(start, "a2a3", ev(30, null, "e2e4"), ev(10)), R.EXCELLENT);
  assert.equal(grade(start, "a2a3", ev(30, null, "e2e4"), ev(-400)), R.BLUNDER);
  // The opponent's last move gave ~35 points; the reply gave it all back.
  const prev = ev(0, null, "x");
  assert.equal(grade(start, "a2a3", ev(400, null, "e2e4"), ev(10), prev), R.MISS);
  assert.equal(grade(start, "a2a3", ev(400, null, "e2e4"), ev(-300), prev), R.BLUNDER);
  assert.equal(grade(start, "a2a3", ev(120, null, "e2e4"), ev(-20), ev(110)), R.MISTAKE);
});

test("brilliant sacrifices and great moves", () => {
  // Greek gift Bxh7+: a bishop for a pawn.
  const greek = "r1bq1rk1/pppn1ppp/4p3/3pP3/1b1P4/2NB1N2/PPP2PPP/R2QK2R w KQ - 0 1";
  const board = new Board(greek);
  assert.equal(R.sacrifice(board, Move.fromUci("d3h7")), 2);
  assert.equal(R.sacrifice(board, Move.fromUci("e1g1")), 0);
  const lines = [["d3h7", 150, null], ["e1g1", 40, null]];
  assert.equal(grade(greek, "d3h7", ev(150, null, "d3h7", lines), ev(150)), R.BRILLIANT);
  const crushing = [["d3h7", 900, null], ["e1g1", 850, null]];
  assert.equal(grade(greek, "d3h7", ev(900, null, "d3h7", crushing), ev(900)), R.BEST);
  // The only good move.
  assert.equal(grade(greek, "e1g1", ev(60, null, "e1g1", [["e1g1", 60, null], ["a2a3", -250, null]]), ev(60)), R.GREAT);
  assert.equal(grade(greek, "e1g1", ev(60, null, "e1g1", [["e1g1", 60, null], ["a2a3", 30, null]]), ev(60)), R.BEST);
  // Taking a defended pawn can be Great; grabbing a hanging queen is not.
  const rec = "rnbqkbnr/ppp2ppp/8/3pp3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 0 3";
  assert.equal(R.exchangeGain(new Board(rec), 35, true), 0); // d5
  assert.equal(R.exchangeGain(new Board(rec), 36, true), 1); // e5
  assert.equal(grade(rec, "e4d5", ev(40, null, "e4d5", [["e4d5", 40, null], ["f3e5", -200, null]]), ev(40)), R.GREAT);
  const hang = "rnb1kbnr/pppp1ppp/8/4p3/4P2q/5N2/PPPP1PPP/RNBQKB1R w KQkq - 0 3";
  assert.equal(R.exchangeGain(new Board(hang), 31, true), 9); // h4
  assert.equal(R.sacrifice(new Board(hang), Move.fromUci("f3h4")), -9);
  assert.equal(grade(hang, "f3h4", ev(800, null, "f3h4", [["f3h4", 800, null], ["d2d3", -100, null]]), ev(800)), R.BEST);
});

test("every grade has a label, colour and icon", () => {
  assert.equal(R.GRADES.length, 10);
  for (const g of R.GRADES) {
    assert.ok(R.LABELS[g] && R.COLOURS[g] && R.SYMBOLS[g], g);
    const shapes = R.ICONS[g];
    assert.ok(Array.isArray(shapes) && shapes.length, g);
    for (const s of shapes) {
      if (s[0] === "fill") assert.match(s[1], /^M[\d. MLHVCZ-]+$/);
      else if (s[0] === "stroke") assert.ok(typeof s[1] === "string" && s[2] > 0);
      else assert.ok(s[0] === "rect" && s.length === 6, g);
    }
  }
  assert.deepEqual(R.BAD, ["inaccuracy", "mistake", "miss", "blunder"]);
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

test("carryMate: a forced mate stands until the winner leaves the mating line", () => {
  const start = new Board("4k3/8/8/8/8/8/3PPP2/3QK3 w - - 0 1");
  const ev = {
    cp: null,
    mate: 11,
    best: "d1a4",
    depth: 21,
    lines: [["d1a4", null, 11], ["d1g4", null, 12], ["e1d2", 850, null]],
    pv: ["d1a4", "e8e7", "a4c6", "e7f7"],
  };
  // The winner plays the mating move: one move closer.
  const afterQa4 = R.carryMate(start, Move.fromUci("d1a4"), ev);
  assert.equal(afterQa4.mate, 10);
  assert.equal(afterQa4.best, "e8e7");
  assert.deepEqual(afterQa4.pv, ["e8e7", "a4c6", "e7f7"]);
  // Another mating line from the search: its own count, the line unknown after it.
  const afterQg4 = R.carryMate(start, Move.fromUci("d1g4"), ev);
  assert.equal(afterQg4.mate, 11);
  assert.equal(afterQg4.best, null);
  // A move that is not a mate lets it go.
  assert.equal(R.carryMate(start, Move.fromUci("e1d2"), ev), null);
  assert.equal(R.carryMate(start, Move.fromUci("e2e4"), ev), null);

  // The losing side: every move still loses, in at most as many moves.
  const b1 = new Board(start.fen());
  b1.push(Move.fromUci("d1a4"));
  const afterKe7 = R.carryMate(b1, Move.fromUci("e8e7"), afterQa4);
  assert.equal(afterKe7.mate, 10);
  assert.equal(afterKe7.best, "a4c6");
  const afterKf7 = R.carryMate(b1, Move.fromUci("e8f7"), afterQa4);
  assert.equal(afterKf7.mate, 10);
  assert.equal(afterKf7.best, null, "off the line the winner's next move is not known");

  // A kept mate (no lines) follows its line only.
  const b2 = new Board(b1.fen());
  b2.push(Move.fromUci("e8e7"));
  assert.equal(R.carryMate(b2, Move.fromUci("a4c6"), afterKe7).mate, 9);
  assert.equal(R.carryMate(b2, Move.fromUci("a4b5"), afterKe7), null);
  assert.equal(R.carryMate(b2, "a4c6", afterKf7), null);

  // Black mating: White-POV counts go the other way.
  const black = new Board("3qk3/3ppp2/8/8/8/8/8/4K3 b - - 0 1");
  const bev = { cp: null, mate: -11, best: "d8a5", depth: 20, lines: [["d8a5", null, -11]], pv: ["d8a5", "e1e2"] };
  assert.equal(R.carryMate(black, Move.fromUci("d8a5"), bev).mate, -10);

  // Mate in one played: the game is over, nothing to keep.
  const m1 = new Board("6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1");
  assert.equal(R.carryMate(m1, Move.fromUci("a1a8"), { cp: null, mate: 1, best: "a1a8", depth: 9, lines: [["a1a8", null, 1]], pv: ["a1a8"] }), null);

  // A blunder into a mate the search saw: the mate is there right after it.
  const blunder = { cp: 40, mate: null, best: "d1d2", depth: 18, lines: [["d1d2", 40, null], ["d1h5", null, -3]], pv: ["d1d2"] };
  assert.equal(R.carryMate(start, Move.fromUci("d1h5"), blunder).mate, -3);
  assert.equal(R.carryMate(start, Move.fromUci("d1d2"), blunder), null);
  assert.equal(R.carryMate(start, Move.fromUci("d1d2"), null), null);
});

test("evalFromPayload keeps the best line; GameRecord.tail walks back", () => {
  const ev = R.evalFromPayload({
    depth: 20,
    lines: [
      { best_move: "e2e4", score_cp: 30, mate: null, pv: ["e2e4", "e7e5", "g1f3"] },
      { best_move: "d2d4", score_cp: 25, mate: null, pv: ["d2d4"] },
    ],
  });
  assert.deepEqual(ev.pv, ["e2e4", "e7e5", "g1f3"]);
  const record = new R.GameRecord(new Board());
  for (const uci of ["e2e4", "e7e5", "g1f3"]) assert.ok(record.push(Move.fromUci(uci)));
  const tail = record.tail(2);
  assert.equal(tail.length, 2);
  assert.equal(tail[0][1].uci(), "e7e5");
  assert.equal(tail[1][1].uci(), "g1f3");
  assert.equal(tail[1][0].epd(), (() => { const b = new Board(); b.push(Move.fromUci("e2e4")); b.push(Move.fromUci("e7e5")); return b.epd(); })());
  assert.equal(record.tail(10).length, 3);
});
