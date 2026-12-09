// The UCI wrapper, driven by a scripted stand-in for the Stockfish worker.

import test from "node:test";
import assert from "node:assert/strict";
import { Board, Move } from "../lib/chess.js";
import { Engine, ENGINE_NAMES, parseInfo } from "../lib/engine.js";

/** Answers like Stockfish: the first legal moves as lines, +30cp for the mover. */
function fakeWorker(log = []) {
  let fen = null;
  let multipv = 1;
  let pending = null;
  const worker = {
    onmessage: null,
    onerror: null,
    terminate() {},
    postMessage(text) {
      log.push(text);
      const reply = (line) => setTimeout(() => worker.onmessage?.({ data: line }), 0);
      if (text === "uci") {
        reply("id name Fake");
        reply("uciok");
      } else if (text === "isready") reply("readyok");
      else if (text.startsWith("setoption name MultiPV")) multipv = Number(text.split(" ").pop());
      else if (text.startsWith("position fen ")) fen = text.slice(13);
      else if (text.startsWith("go")) {
        const board = new Board(fen);
        const moves = board.legalMoves().slice(0, multipv);
        const finish = () => {
          moves.forEach((m, i) => {
            worker.onmessage?.({ data: `info depth 12 seldepth 15 multipv ${i + 1} score cp ${30 - i * 10} nodes 5000 nps 1 pv ${m.uci()}` });
          });
          worker.onmessage?.({ data: `bestmove ${moves[0]?.uci() ?? "(none)"}` });
          pending = null;
        };
        pending = setTimeout(finish, 5);
      } else if (text === "stop" && pending) {
        clearTimeout(pending);
        pending = null;
        setTimeout(() => worker.onmessage?.({ data: "bestmove a2a3" }), 0);
      }
    },
  };
  return worker;
}

test("parseInfo converts to White's point of view and skips bounds", () => {
  const black = parseInfo("info depth 20 seldepth 30 multipv 2 score cp 45 nodes 100 nps 9 pv e7e5 g1f3", false);
  assert.equal(black.score_cp, -45);
  assert.equal(black.multipv, 2);
  assert.deepEqual(black.pv, ["e7e5", "g1f3"]);
  assert.equal(parseInfo("info depth 3 score mate -2 pv a1a2", true).mate, -2);
  assert.equal(parseInfo("info depth 3 score cp 10 lowerbound pv a1a2", true), null);
  assert.equal(parseInfo("info string NNUE evaluation", true), null);
});

test("analyse returns MultiPV lines", async () => {
  const log = [];
  const engine = new Engine(() => fakeWorker(log));
  const result = await new Promise((resolve, reject) => {
    engine.analyze(new Board().fen(), { depth: 12, movetimeMs: 500, multipv: 3 }, { onDone: resolve, onError: reject });
  });
  assert.equal(result.final, true);
  assert.equal(result.lines.length, 3);
  assert.equal(result.score_cp, 30);
  assert.ok(new Board().isLegal(Move.fromUci(result.best_move)));
  assert.ok(log.includes("go depth 12 movetime 500"));
});

test("a new request replaces the running one", async () => {
  const engine = new Engine(() => fakeWorker());
  let firstDone = false;
  engine.analyze(new Board().fen(), { depth: 30, movetimeMs: 60000, multipv: 1 }, { onDone: () => (firstDone = true) });
  const fen = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1";
  const second = await new Promise((resolve) => engine.analyze(fen, { depth: 5, movetimeMs: 100, multipv: 1 }, { onDone: resolve }));
  assert.equal(firstDone, false);
  assert.equal(second.fen, fen);
  // Black to move: +30 for the mover is -30 for White.
  assert.equal(second.score_cp, -30);
});

test("pondered replies answer instantly", async () => {
  const log = [];
  const engine = new Engine(() => fakeWorker(log));
  const cfg = { depth: 10, movetimeMs: 200, multipv: 1 };
  const start = new Board();
  await engine.ponder(start.fen(), cfg);
  const reply = start.legalMoves()[0];
  const child = start.copy();
  child.push(reply);
  const goes = log.filter((l) => l.startsWith("go")).length;
  const result = await new Promise((resolve) => engine.analyze(child.fen(), cfg, { onDone: resolve }));
  assert.equal(result.pondered, true);
  assert.equal(log.filter((l) => l.startsWith("go")).length, goes, "no new search was needed");
});

/** A worker that never answers, like an engine that can't load its network. */
function silentWorker(log) {
  return { onmessage: null, onerror: null, terminate() { log.push("terminated"); }, postMessage(text) { log.push(`silent:${text}`); } };
}

/** A worker that fails as soon as it is created. */
function brokenWorker() {
  const worker = { onmessage: null, onerror: null, terminate() {}, postMessage() {
    setTimeout(() => worker.onerror?.({ message: "out of memory" }), 0);
  } };
  return worker;
}

function analyse(engine, fen) {
  return new Promise((resolve, reject) => {
    engine.analyze(fen, { depth: 12, movetimeMs: 100, multipv: 1 }, { onDone: resolve, onError: reject });
  });
}

const START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";

test("results carry the engine's name", async () => {
  const engine = new Engine(() => fakeWorker(), { name: ENGINE_NAMES.full });
  const result = await analyse(engine, START);
  assert.equal(result.engine, "Stockfish 19");
  engine.terminate();
});

test("an engine that never starts falls back to lite", async () => {
  const log = [];
  const engine = new Engine(() => silentWorker(log), {
    name: ENGINE_NAMES.full,
    startTimeoutMs: 30,
    fallback: { createWorker: () => fakeWorker(log), name: ENGINE_NAMES.lite },
  });
  const result = await analyse(engine, START);
  assert.equal(engine.name, "Stockfish 19 lite");
  assert.equal(result.engine, "Stockfish 19 lite");
  assert.ok(log.includes("terminated"));
  engine.terminate();
});

test("an engine that crashes on start falls back to lite", async () => {
  const engine = new Engine(brokenWorker, {
    name: ENGINE_NAMES.full,
    fallback: { createWorker: () => fakeWorker(), name: ENGINE_NAMES.lite },
  });
  const result = await analyse(engine, START);
  assert.equal(result.engine, "Stockfish 19 lite");
  engine.terminate();
});
