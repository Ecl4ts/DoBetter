import test from "node:test";
import assert from "node:assert/strict";
import { Board, Move, STARTING_FEN, describeStatus, parseSquare } from "../lib/chess.js";

// Reference perft counts from the Chess Programming Wiki.
const PERFT = [
  [STARTING_FEN, [20, 400, 8902, 197281]],
  ["r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1", [48, 2039, 97862]],
  ["8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1", [14, 191, 2812, 43238]],
  ["r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1", [6, 264, 9467]],
  ["rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8", [44, 1486, 62379]],
  ["r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10", [46, 2079, 89890]],
];

for (const [fen, counts] of PERFT) {
  test(`perft ${fen}`, () => {
    const board = new Board(fen);
    counts.forEach((expected, i) => {
      assert.equal(board.perft(i + 1), expected, `depth ${i + 1}`);
    });
    assert.equal(board.fen(), new Board(fen).fen(), "push/pop restores the position");
  });
}

test("FEN round trip and legal en passant only", () => {
  const board = new Board();
  board.push(Move.fromUci("e2e4"));
  // No black pawn can take on e3, so python-chess prints "-".
  assert.equal(board.fen(), "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1");
  const ep = new Board("rnbqkbnr/ppp1pppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 3");
  assert.equal(ep.fen(), "rnbqkbnr/ppp1pppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 3");
});

test("SAN", () => {
  const board = new Board("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1");
  assert.equal(board.san(Move.fromUci("e1g1")), "O-O");
  assert.equal(board.san(Move.fromUci("e1c1")), "O-O-O");
  assert.equal(board.san(Move.fromUci("e5f7")), "Nxf7");
  assert.equal(board.san(Move.fromUci("d5e6")), "dxe6");
  const promo = new Board("8/P6k/8/8/8/8/8/K7 w - - 0 1");
  assert.equal(promo.san(Move.fromUci("a7a8q")), "a8=Q");
  const mate = new Board("6k1/5ppp/8/8/8/8/8/K3R3 w - - 0 1");
  assert.equal(mate.san(Move.fromUci("e1e8")), "Re8#");
  const twoKnights = new Board("k7/8/8/8/8/8/8/KN3N2 w - - 0 1");
  assert.equal(twoKnights.san(Move.fromUci("b1d2")), "Nbd2");
});

test("status and game end", () => {
  assert.equal(new Board().status(), 0);
  // White to move while the black king is already in check.
  assert.match(describeStatus(new Board("4k3/4R3/8/8/8/8/8/4K3 w - - 0 1").status()), /not to move is in check/);
  const pawnOnBackRank = new Board("4k3/8/8/8/8/8/8/4K3 w - - 0 1");
  pawnOnBackRank.setPieceAt(parseSquare("a1"), "P");
  assert.match(describeStatus(pawnOnBackRank.status()), /back rank/);
  assert.match(describeStatus(new Board("8/8/8/8/8/8/8/4K3 w - - 0 1").status()), /Black king/);
  assert.equal(new Board("6k1/5ppp/8/8/8/8/8/K3R3 b - - 0 1").isCheckmate(), false);
  const mated = new Board("4R1k1/5ppp/8/8/8/8/8/K7 b - - 0 1");
  assert.equal(mated.isCheckmate(), true);
  assert.equal(mated.isGameOver(), true);
  assert.equal(new Board("8/8/8/8/8/8/8/k1K1B3 w - - 0 1").isInsufficientMaterial(), true);
  assert.equal(new Board("8/8/8/8/8/8/8/k1K1BB2 w - - 0 1").isInsufficientMaterial(), false);
});

test("repetition with a move stack", () => {
  const board = new Board();
  for (let i = 0; i < 2; i++) {
    for (const uci of ["g1f3", "g8f6", "f3g1", "f6g8"]) board.push(Move.fromUci(uci));
  }
  assert.equal(board.isRepetition(3), true);
  assert.equal(board.isGameOver({ claimDraw: true }), true);
});
