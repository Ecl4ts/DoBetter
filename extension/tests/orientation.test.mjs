// Which side of the board is at the bottom: the coordinate reader, the pawn
// rule for boards without coordinates, and the controller's turning policy
// (coordinates decide either way, pieces once, hand turns are held).
// Fixtures come from tools/export_js_fixtures.py.

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { fileURLToPath } from "node:url";
import path from "node:path";

import { Board, WHITE } from "../lib/chess.js";
import { Controller } from "../lib/controller.js";
import { defaultConfig } from "../lib/config.js";
import { readCoordinates, coordinateVotes } from "../lib/coordinates.js";
import { crop } from "../lib/imgproc.js";
import { Engine } from "../lib/engine.js";
import { PieceModel, AutoPieceIdentifier } from "../lib/pieceid.js";
import { TemplateLibrary, pawnOrientationScore, piecesLookUpsideDown } from "../lib/vision.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FIX = path.join(HERE, "fixtures");

function screenOf(stem) {
  const meta = JSON.parse(readFileSync(path.join(FIX, `${stem}.json`), "utf8"));
  const rgb = gunzipSync(readFileSync(path.join(FIX, `${stem}.screen.rgb.gz`)));
  const [w, h] = meta.screen;
  return { meta, screen: { width: w, height: h, channels: 3, data: new Uint8ClampedArray(rgb) } };
}

function boardOf(stem) {
  const { meta, screen } = screenOf(stem);
  return crop(screen, ...meta.rect);
}

/** Labels in screen order (index 0 = top left) of a FEN seen from White's side. */
function labelsOf(fen) {
  const labels = [];
  for (const row of fen.split(" ")[0].split("/")) {
    for (const ch of row) {
      if (/\d/.test(ch)) for (let i = 0; i < Number(ch); i++) labels.push(null);
      else labels.push(ch);
    }
  }
  return labels;
}

const rotated = (labels) => [...labels].reverse();

/** A fixture board with the edges of pieces standing on labelled squares
 * painted into the label corners: specks above the short letters of the
 * bottom row (making them look tall) and beside the "1" (making it wide). */
function withPieceEdges(stem, black) {
  const img = boardOf(stem);
  const sq = img.width / 8;
  const colourAt = (x, y) => Array.from(img.data.subarray((y * img.width + x) * 3, (y * img.width + x) * 3 + 3));
  const light = colourAt(sq / 2, 2);
  const dark = colourAt(sq + sq / 2, 2);
  const paint = (x0, y0, colour) => {
    for (let y = y0; y < y0 + 3; y++) for (let x = x0; x < x0 + 3; x++) img.data.set(colour, (y * img.width + x) * 3);
  };
  // A label is drawn in the colour of the other kind of square.
  const labelColour = (r, c) => ((r + c) % 2 === 0 ? dark : light);
  for (const c of black ? [3, 5, 7] : [0, 2, 4]) paint(c * sq + 48, 7 * sq + 40, labelColour(7, c));
  const one = black ? 0 : 7;
  paint(10, one * sq + 4, labelColour(one, 0));
  return img;
}

function fakeEngineWorker() {
  const worker = {
    onmessage: null,
    terminate() {},
    postMessage(text) {
      const reply = (line) => queueMicrotask(() => worker.onmessage?.({ data: line }));
      if (text === "uci") reply("uciok");
      else if (text === "isready") reply("readyok");
      else if (text.startsWith("go")) reply("bestmove 0000");
    },
  };
  return worker;
}

function setup(stem, { bottom = null, flipped = false } = {}) {
  const { meta, screen } = screenOf(stem);
  const page = { bottom };
  const host = {
    sendToTab: async (msg) => {
      switch (msg.type) {
        case "findCandidates":
          return {
            viewport: [screen.width, screen.height],
            candidates: [{ id: 1, rect: meta.rect, area: meta.rect[2] * meta.rect[3] }],
          };
        case "prepareCapture":
          return { rect: meta.rect, viewport: [screen.width, screen.height], bottom: page.bottom };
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
  const cfg = defaultConfig();
  cfg.board.flipped = flipped;
  cfg.board.user_color = flipped ? "black" : "white";
  const controller = new Controller({
    cfg,
    library: new TemplateLibrary(),
    autoPieces: new AutoPieceIdentifier(model),
    engine: new Engine(fakeEngineWorker),
    host,
  });
  controller.pageChanged({ available: true });
  const turns = [];
  const turn = controller._turnBoardAround.bind(controller);
  controller._turnBoardAround = (reason) => {
    turns.push(reason);
    turn(reason);
  };
  /** Show another fixture's page in the same tab (the site turned the board). */
  const show = (other) => screen.data.set(screenOf(other).screen.data);
  return { controller, page, show, turns };
}

// A real endgame, and what the old check read when it was shown from Black's
// side with White set at the bottom (white pawns above black ones).
const ENDGAME = "8/5p2/5p2/5P2/5KP1/7k/8/8";
const MISREAD = "8/8/k7/1PK5/2P5/2p5/2p5/8";
const ROOK_ENDING = "8/8/3k4/8/8/2KR4/8/8";

test("reads the side at the bottom from the board's coordinates", () => {
  assert.equal(readCoordinates(boardOf("endgame_white")), true);
  assert.equal(readCoordinates(boardOf("endgame_black")), false);
  assert.equal(coordinateVotes(boardOf("endgame_white")), 3, "the files and the ranks both agree");
  assert.equal(coordinateVotes(boardOf("endgame_black")), -3);
  // Boards without coordinates give no answer rather than a guess.
  assert.equal(readCoordinates(boardOf("flipped")), null);
  // Neither does a plain checkerboard or a picture too small to read.
  const plain = { width: 400, height: 400, channels: 3, data: new Uint8ClampedArray(400 * 400 * 3) };
  for (let y = 0; y < 400; y++) {
    for (let x = 0; x < 400; x++) {
      const v = (((x / 50) | 0) + ((y / 50) | 0)) % 2 ? 120 : 230;
      plain.data.set([v, v, v], (y * 400 + x) * 3);
    }
  }
  assert.equal(readCoordinates(plain), null);
  assert.equal(readCoordinates(crop(boardOf("endgame_white"), 0, 0, 120, 120)), null);
});

test("pawns tell which side is at the bottom of a mixed endgame", () => {
  const labels = labelsOf(ENDGAME);
  assert.ok(pawnOrientationScore(labels) < 0);
  assert.equal(piecesLookUpsideDown(labels), false);
  // The same game read from Black's side: white pawns above black ones.
  assert.deepEqual(rotated(labels), labelsOf(MISREAD));
  assert.ok(pawnOrientationScore(labelsOf(MISREAD)) >= 2);
  assert.equal(piecesLookUpsideDown(labelsOf(MISREAD)), true);
  // Without pawns and with little material the pieces say nothing either way.
  assert.equal(piecesLookUpsideDown(labelsOf(ROOK_ENDING)), false);
  assert.equal(piecesLookUpsideDown(rotated(labelsOf(ROOK_ENDING))), false);
});

test("pieces standing on labelled squares don't change the reading", () => {
  // Each label is the mark nearest its corner; bits of a piece beside it are
  // not part of it. (Merged in, they once read a board from Black's side as
  // White's and turned it against the user's own setup.)
  assert.equal(readCoordinates(withPieceEdges("endgame_black", true)), false);
  assert.equal(readCoordinates(withPieceEdges("endgame_white", false)), true);
});

test("an endgame shown from Black's side turns the board by its coordinates", async (t) => {
  const { controller, turns } = setup("endgame_black");
  t.after(() => controller.dispose());
  assert.equal(await controller.autoDetect(), true);
  await controller._busyPromise;
  assert.deepEqual(turns, ["coordinates"]);
  assert.equal(controller.cfg.board.flipped, true);
  assert.equal(controller.cfg.board.user_color, "black");
  assert.match(controller.footer, /coordinates show Black at the bottom/);
  // Scanning again keeps it there.
  await controller._scan("force");
  await controller._scan("force");
  assert.deepEqual(turns, ["coordinates"]);
  assert.equal(controller.cfg.board.flipped, true);
});

test("a board set to Black is turned back when the coordinates show White", async (t) => {
  const { controller, turns } = setup("endgame_white", { flipped: true });
  t.after(() => controller.dispose());
  assert.equal(await controller.autoDetect(), true);
  await controller._busyPromise;
  assert.deepEqual(turns, ["coordinates"]);
  assert.equal(controller.cfg.board.flipped, false);
});

test("a hand turn is held until the site itself turns the board", async (t) => {
  const { controller, show, turns } = setup("endgame_black");
  t.after(() => controller.dispose());
  assert.equal(await controller.autoDetect(), true);
  await controller._busyPromise;
  assert.equal(controller.cfg.board.flipped, true);

  controller.flipBoard();
  await controller._busyPromise;
  await controller._scan("force");
  await controller._scan("force");
  assert.equal(controller.cfg.board.flipped, false, "the user's choice stands");
  assert.deepEqual(turns, ["coordinates"]);

  // The site turns the board round: the hold ends and auto turning resumes.
  show("endgame_white");
  await controller._scan("force");
  assert.equal(controller.cfg.board.flipped, false);
  show("endgame_black");
  await controller._scan("force");
  assert.equal(controller.cfg.board.flipped, true);
  assert.deepEqual(turns, ["coordinates", "coordinates"]);
});

test("the page's own orientation wins over the pieces", async (t) => {
  // The "flipped" page has no coordinates on the board and its pieces show
  // Black at the bottom, but the site says White is: the site decides.
  const { controller, page, turns } = setup("flipped", { bottom: "white" });
  t.after(() => controller.dispose());
  assert.equal(await controller.autoDetect(), true);
  await controller._busyPromise;
  assert.deepEqual(turns, []);
  assert.equal(controller.cfg.board.flipped, false);

  page.bottom = "black";
  await controller._scan("force");
  assert.deepEqual(turns, ["coordinates"]);
  assert.equal(controller.cfg.board.flipped, true);
});

test("without coordinates the pieces turn the board once", async (t) => {
  const { controller, turns } = setup("flipped");
  t.after(() => controller.dispose());
  assert.equal(await controller.autoDetect(), true);
  await controller._busyPromise;
  assert.deepEqual(turns, ["pieces"]);
  assert.equal(controller.cfg.board.flipped, true);
  // A hand turn back is kept: the pieces had their say.
  controller.flipBoard();
  await controller._busyPromise;
  await controller._scan("force");
  await controller._scan("force");
  assert.deepEqual(turns, ["pieces"]);
  assert.equal(controller.cfg.board.flipped, false);
});

// Finished games: once a game is mated, the next one on the screen (a new
// puzzle, a rematch) replaces it instead of "Checkmate" staying up.
const BLACK_MATED = "7k/6Q1/6K1/8/8/8/8/8 b - - 0 40";
const WHITE_MATED = "8/8/8/8/8/5k2/6q1/7K w - - 0 40";

test("a new game after checkmate replaces the finished one", async (t) => {
  const { controller, turns } = setup("endgame_white");
  t.after(() => controller.dispose());
  assert.equal(await controller.autoDetect(), true);
  await controller._busyPromise;
  // The game being tracked ended in mate; the screen shows the next puzzle,
  // which still matches most (empty) squares of the final position.
  controller.board = new Board(BLACK_MATED);
  controller._conflictStreak = 0;
  await controller._scan("force");
  await controller._scan("force");
  clearTimeout(controller._confirmTimer);
  assert.equal(controller.board.boardFen(), ENDGAME);
  assert.equal(controller.board.turn, WHITE, "the player (White) is to move");
  assert.notEqual(controller.status.text, "Game over");
  assert.deepEqual(turns, []);
  // Scanning again keeps the new game.
  await controller._scan("force");
  clearTimeout(controller._confirmTimer);
  assert.equal(controller.board.boardFen(), ENDGAME);
});

test("a new game seen from the other side after checkmate starts on the player's move", async (t) => {
  const { controller, show, turns } = setup("endgame_white");
  t.after(() => controller.dispose());
  assert.equal(await controller.autoDetect(), true);
  await controller._busyPromise;
  // White was mated; the next puzzle is played as Black.
  controller.board = new Board(WHITE_MATED);
  controller.cfg.board.side_to_move = "white";
  show("endgame_black");
  await controller._scan("force");
  clearTimeout(controller._confirmTimer);
  assert.deepEqual(turns, ["coordinates"]);
  assert.equal(controller.cfg.board.user_color, "black");
  // The new game is read with Black to move, not the mated White. (This
  // fixture's pieces are beyond the piece model, so only the setting shows.)
  assert.equal(controller.cfg.board.side_to_move, "black");
});
