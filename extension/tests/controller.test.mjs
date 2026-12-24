// End to end in Node: a fake tab shows a rendered board, the controller finds
// it, learns the start position, follows a move and asks the engine.

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { fileURLToPath } from "node:url";
import path from "node:path";

import { Controller } from "../lib/controller.js";
import { defaultConfig } from "../lib/config.js";
import { crop } from "../lib/imgproc.js";
import { Engine } from "../lib/engine.js";
import { PieceModel, AutoPieceIdentifier } from "../lib/pieceid.js";
import { TemplateLibrary, squareForIndex } from "../lib/vision.js";
import { Board, Move } from "../lib/chess.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FIX = path.join(HERE, "fixtures");

function screenOf(stem) {
  const meta = JSON.parse(readFileSync(path.join(FIX, `${stem}.json`), "utf8"));
  const rgb = gunzipSync(readFileSync(path.join(FIX, `${stem}.screen.rgb.gz`)));
  const [w, h] = meta.screen;
  return { meta, screen: { width: w, height: h, channels: 3, data: new Uint8ClampedArray(rgb) } };
}

/** Swap two squares' pixels on the screen (moves a piece onto an empty square of the same colour). */
function swapSquares(screen, rect, a, b) {
  const cell = rect[2] / 8;
  const at = (name) => {
    const file = name.charCodeAt(0) - 97;
    const rank = Number(name[1]) - 1;
    return [Math.round(rect[0] + file * cell), Math.round(rect[1] + (7 - rank) * cell)];
  };
  const [ax, ay] = at(a);
  const [bx, by] = at(b);
  const size = Math.round(cell);
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      for (let k = 0; k < 3; k++) {
        const i = ((ay + y) * screen.width + ax + x) * 3 + k;
        const j = ((by + y) * screen.width + bx + x) * 3 + k;
        const t = screen.data[i];
        screen.data[i] = screen.data[j];
        screen.data[j] = t;
      }
    }
  }
}

function fakeEngineWorker() {
  let fen = null;
  const worker = {
    onmessage: null,
    terminate() {},
    postMessage(text) {
      const reply = (line) => setTimeout(() => worker.onmessage?.({ data: line }), 0);
      if (text === "uci") reply("uciok");
      else if (text === "isready") reply("readyok");
      else if (text.startsWith("position fen ")) {
        const [start, moves] = text.slice(13).split(" moves ");
        const b = new Board(start);
        for (const uci of moves ? moves.split(" ") : []) b.push(Move.fromUci(uci));
        fen = b.fen();
      }
      else if (text.startsWith("go")) {
        const moves = new Board(fen).legalMoves();
        const best = moves.find((m) => m.uci() === "e7e5") || moves[0];
        reply(`info depth 14 multipv 1 score cp 20 nodes 9000 pv ${best.uci()}`);
        reply(`bestmove ${best.uci()}`);
      }
    },
  };
  return worker;
}

function setup(stem) {
  const { meta, screen } = screenOf(stem);
  const sent = [];
  const host = {
    sendToTab: async (msg) => {
      sent.push(msg);
      switch (msg.type) {
        case "findCandidates":
          return {
            viewport: [screen.width, screen.height],
            candidates: [
              { id: 1, rect: [0, 0, screen.width, screen.height], area: screen.width * screen.height },
              { id: 2, rect: meta.rect, area: meta.rect[2] * meta.rect[3] },
            ],
          };
        case "prepareCapture":
          return { rect: meta.rect, viewport: [screen.width, screen.height] };
        default:
          return { ok: true };
      }
    },
    capture: async () => ({ width: screen.width, height: screen.height, close() {} }),
    region: (_bitmap, rect) => crop(screen, ...rect),
    saveConfig() {},
    saveTemplates() {},
    playSound() {},
  };
  const metaModel = JSON.parse(readFileSync(path.join(HERE, "..", "model", "piece_model.json"), "utf8"));
  const buf = readFileSync(path.join(HERE, "..", "model", "piece_model.bin"));
  const model = new PieceModel(metaModel, new Float32Array(buf.buffer, buf.byteOffset, buf.byteLength / 4));
  const controller = new Controller({
    cfg: defaultConfig(),
    library: new TemplateLibrary(),
    autoPieces: new AutoPieceIdentifier(model),
    engine: new Engine(fakeEngineWorker),
    host,
  });
  controller.pageChanged({ available: true });
  return { controller, meta, screen, sent };
}

const settle = () => new Promise((r) => setTimeout(r, 50));

test("finds the board, learns the start position and follows 1.e4", async () => {
  const { controller, meta, screen, sent } = setup("start");
  controller.cfg.overlay.show_opponent_best = true; // analyse Black's reply too
  assert.equal(await controller.autoDetect(), true);
  const anchor = sent.find((m) => m.type === "setAnchor");
  assert.equal(anchor.id, 2, "the real board wins over the whole page");
  assert.deepEqual(anchor.rect.map(Math.round), meta.rect);
  await controller._busyPromise;
  assert.ok(controller.board, `${controller.status.text}: ${controller.footer}`);
  assert.equal(controller.board.fen(), new Board().fen());
  assert.equal(controller.library.length, 32);

  swapSquares(screen, meta.rect, "e2", "e4");
  await controller._scan("activity");
  assert.equal(controller.lastMove.uci(), "e2e4");
  assert.equal(controller.board.turn, false);
  await settle();
  const model = controller.overlayModel();
  assert.equal(model.hud.label, "OPPONENT'S BEST");
  assert.equal(model.hud.headline, "e5");
  assert.deepEqual(model.best, { from: 52, to: 36 });
  controller.dispose();
});

test("reads a middlegame with the bundled model", async () => {
  const { controller, meta } = setup("middlegame");
  assert.equal(await controller.autoDetect(), true);
  await controller._busyPromise;
  if (controller.board) {
    assert.equal(controller.board.boardFen(), new Board(meta.fen).boardFen());
  } else {
    // A synthetic theme the model is unsure of asks the user to check.
    assert.ok(controller.labelRequest, "either a position or a labelling request");
    assert.ok(controller.labelRequest.groups.length > 0);
  }
  controller.dispose();
});

test("a new game after a resignation starts with full castling rights", async () => {
  const { controller, meta, screen } = setup("start");
  await controller.autoDetect();
  await controller._busyPromise;
  // Neither side may castle any more, Black is to move, and pieces were traded.
  const unfinished = "3r2k1/5ppp/8/8/8/8/5PPP/3R2K1 b - - 0 30";
  const scan = async () => {
    // A doubtful frame is looked at again.
    for (let i = 0; i < 3; i++) {
      clearTimeout(controller._confirmTimer);
      await controller._scan("force");
    }
  };
  assert.equal(controller.loadFen(unfinished), "");
  await scan();
  assert.equal(controller.board.epd(), new Board().epd());

  // The first moves are already on the board when it is first seen.
  assert.equal(controller.loadFen(unfinished), "");
  swapSquares(screen, meta.rect, "e2", "e4");
  swapSquares(screen, meta.rect, "e7", "e5");
  await scan();
  assert.equal(controller.board.epd(), "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq -");

  // The game was given up early: no missing pieces give the new one away.
  assert.equal(controller.loadFen("r1bq1rk1/pppp1ppp/2n2n2/2b1p3/2B1P3/3P1N2/PPP2PPP/RNBQ1RK1 b - - 0 6"), "");
  await scan();
  assert.equal(controller.board.epd(), "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq -");

  // Recalibrating on the new game's board starts it afresh too.
  assert.equal(controller.loadFen("r1bq1rk1/pppp1ppp/2n2n2/2b1p3/2B1P3/3P1N2/PPP2PPP/RNBQ1RK1 w - - 0 6"), "");
  await controller.recalibrate();
  const labels = Array.from({ length: 64 }, (_, i) => new Board("rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w").symbolAt(squareForIndex(i)));
  controller.applyLabels(labels, "white");
  assert.equal(controller.board.castlingText(), "KQkq");

  // Three new pieces are no new game: a site's promotion picker adds as many.
  swapSquares(screen, meta.rect, "b1", "c4");
  swapSquares(screen, meta.rect, "g1", "f4");
  assert.equal(controller.loadFen("rnbqkbnr/pppp1ppp/8/8/4P3/8/PPPP1PPP/R1BQKB1R w - - 0 30"), "");
  await scan();
  assert.equal(controller.board.castling, 0);
  controller.dispose();
});
