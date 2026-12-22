import test from "node:test";
import assert from "node:assert/strict";
import { Board, Move } from "../lib/chess.js";
import { CastlingTracker, homeRights } from "../lib/castling.js";
import { buildBoardFromClassification, matchObservedPosition, pvSan } from "../lib/position.js";
import { indexForSquare } from "../lib/vision.js";

// A classification that reads ``board`` perfectly, optionally with overrides
// (square name -> label or null for empty).
function readOf(board, overrides = {}) {
  const labels = new Array(64).fill(null);
  for (let sq = 0; sq < 64; sq++) labels[indexForSquare(sq)] = board.symbolAt(sq);
  for (const [name, label] of Object.entries(overrides)) {
    const sq = (Number(name[1]) - 1) * 8 + name.charCodeAt(0) - 97;
    labels[indexForSquare(sq)] = label;
  }
  const cells = labels.map((label, index) => ({
    index,
    label,
    score: label ? 0.97 : 1,
    margin: 0.5,
    scores: label ? { [label]: 0.97 } : {},
    feature: { occupied: () => label !== null },
  }));
  return { cells, unknown: 0, averageConfidence: 0.97 };
}

test("one legal move is found", () => {
  const before = new Board();
  const after = before.copy();
  after.push(Move.fromUci("e2e4"));
  const match = matchObservedPosition(before, readOf(after));
  assert.deepEqual(match.moves.map((m) => m.uci()), ["e2e4"]);
  assert.equal(match.uncertain, false);
  assert.equal(match.board.fen(), after.fen());
});

test("unchanged position is not a move", () => {
  const board = new Board();
  const match = matchObservedPosition(board, readOf(board));
  assert.equal(match.moves.length, 0);
  assert.equal(match.changed, false);
});

test("two plies when the opponent already replied", () => {
  const before = new Board();
  const after = before.copy();
  after.push(Move.fromUci("g1f3"));
  after.push(Move.fromUci("d7d5"));
  const match = matchObservedPosition(before, readOf(after));
  assert.deepEqual(match.moves.map((m) => m.uci()), ["g1f3", "d7d5"]);
});

test("castling and en passant", () => {
  const before = new Board("r3k2r/pppq1ppp/2npbn2/4p3/2B1P3/2NP1N2/PPP2PPP/R2QK2R w KQkq - 0 8");
  const after = before.copy();
  after.push(Move.fromUci("e1g1"));
  const match = matchObservedPosition(before, readOf(after));
  assert.deepEqual(match.moves.map((m) => m.uci()), ["e1g1"]);
  const tracker = new CastlingTracker();
  tracker.noteMove(before, match.moves[0]);
  assert.deepEqual([...tracker.lost].sort(), ["K", "Q"]);

  const ep = new Board("rnbqkbnr/ppp2ppp/4p3/3pP3/8/8/PPPP1PPP/RNBQKBNR w KQkq d6 0 3");
  const epAfter = ep.copy();
  epAfter.push(Move.fromUci("e5d6"));
  assert.deepEqual(matchObservedPosition(ep, readOf(epAfter)).moves.map((m) => m.uci()), ["e5d6"]);
});

test("a jump resyncs from the screen", () => {
  const before = new Board();
  const far = new Board("2r2rk1/1b2qppp/p3pn2/1p6/3P4/P1NB1Q2/1P3PPP/2R2RK1 w - - 0 18");
  const match = matchObservedPosition(before, readOf(far));
  assert.equal(match.resynced, true);
  assert.equal(match.board.boardFen(), far.boardFen());
});

test("board from labels: castling from home squares, invalid positions rejected", () => {
  const read = buildBoardFromClassification(readOf(new Board()), true);
  assert.equal(read.error, "");
  assert.equal(homeRights(read.board), "KQkq");
  const noKing = new Board("8/8/8/8/8/8/8/4K3 w - - 0 1");
  assert.match(buildBoardFromClassification(readOf(noKing), true).error, /kings/);
});

test("board from labels: the side in check is the side to move", () => {
  // A RoChess puzzle that opens with Black's f5-f4 check: whatever side was
  // saved from the last game, White is to move.
  const shown = new Board("5r2/3k1p1R/p3N3/1p2P3/5p1Q/P2PKb2/5P2/3q4 w - - 0 1");
  for (const saved of [true, false]) {
    const read = buildBoardFromClassification(readOf(shown), saved);
    assert.equal(read.error, "");
    assert.equal(read.turn, true);
    assert.equal(read.board.turn, true);
    assert.equal(read.board.fen(), shown.fen());
  }
  // Both kings in check is still not a position.
  const read = buildBoardFromClassification(readOf(new Board("4k3/4R3/8/8/8/8/4r3/4K3 w - - 0 1")), false);
  assert.equal(read.board, null);
  assert.match(read.error, /not to move is in check/);
});

test("PV in SAN", () => {
  assert.equal(pvSan(new Board(), ["e2e4", "e7e5", "g1f3", "zz"]), "e4 e5 Nf3");
});
