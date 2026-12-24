// Move feedback, hint mode, the eval bar and the quick evaluator, with a fake
// Stockfish that answers from a table of positions.

import test from "node:test";
import assert from "node:assert/strict";

import { Controller } from "../lib/controller.js";
import { defaultConfig, sanitize } from "../lib/config.js";
import { Engine } from "../lib/engine.js";
import { AutoPieceIdentifier } from "../lib/pieceid.js";
import { TemplateLibrary } from "../lib/vision.js";
import { Board, Move, WHITE } from "../lib/chess.js";
import { FEEDBACK, QuickEvaluator, REVIEW, finishedEval } from "../lib/quick.js";
import { BLUNDER, ICONS, evalKey } from "../lib/review.js";

const START = new Board().fen();

/** ``table``: epd -> { cp or mate (White's view), best }. Unknown positions: 0.00 and the first legal move. */
function tableWorker(table, log = []) {
  return () => {
    let board = null;
    const worker = {
      onmessage: null,
      terminate() {},
      postMessage(text) {
        const reply = (line) => setTimeout(() => worker.onmessage?.({ data: line }), 0);
        if (text === "uci") reply("uciok");
        else if (text === "isready") reply("readyok");
        else if (text.startsWith("position fen ")) {
          const [start, moves] = text.slice(13).split(" moves ");
          board = new Board(start);
          for (const uci of moves ? moves.split(" ") : []) board.push(Move.fromUci(uci));
        } else if (text.startsWith("go")) {
          log.push(board.epd());
          const entry = table[board.epd()] || {};
          const best = entry.best || board.legalMoves()[0].uci();
          const score = (entry.mate ?? entry.cp ?? 0) * (board.turn === WHITE ? 1 : -1);
          reply(`info depth 14 multipv 1 score ${entry.mate ? "mate" : "cp"} ${score} nodes 9000 pv ${best}`);
          reply(`bestmove ${best}`);
        }
      },
    };
    return worker;
  };
}

const settle = (ms = 80) => new Promise((r) => setTimeout(r, ms));
// Waits for a background answer, however slow the computer is right now.
const until = async (ready, ms = 5000) => {
  for (const end = Date.now() + ms; !ready() && Date.now() < end; ) await settle(10);
};
const epdAfter = (fen, ...ucis) => {
  const b = new Board(fen);
  for (const u of ucis) b.push(Move.fromUci(u));
  return b.epd();
};

function setup(table = {}) {
  const sounds = [];
  const host = {
    sendToTab: async () => ({ ok: true }),
    capture: async () => null,
    region: () => null,
    saveConfig() {},
    saveTemplates() {},
    playSound: (key) => sounds.push(key),
  };
  const searched = [];
  const quick = new QuickEvaluator(() => new Engine(tableWorker(table, searched)));
  const cfg = defaultConfig();
  cfg.ui.sounds_enabled = true;
  cfg.ui.sounds.mistake = "mistake-sound";
  cfg.ui.sounds.opponent_mistake = "opponent-sound";
  const controller = new Controller({
    cfg,
    library: new TemplateLibrary(),
    autoPieces: new AutoPieceIdentifier(null),
    engine: new Engine(tableWorker(table)),
    host,
    quick,
  });
  controller.pageChanged({ available: true });
  return { controller, quick, sounds, searched };
}

/** Play ``uci`` on the controller's board as if it had been read from the page. */
function play(controller, uci) {
  const previous = controller.board.copy();
  const move = Move.fromUci(uci);
  controller.board.push(move);
  controller.lastMove = move;
  controller._recordMoves(previous, [move]);
}

test("quick evaluator: results, de-duplication and priority", async () => {
  const table = { [new Board().epd()]: { cp: 30, best: "e2e4" } };
  const searched = [];
  const quick = new QuickEvaluator(() => new Engine(tableWorker(table, searched)));
  const got = [];
  quick.onResult((key, ev, priority) => got.push({ key, ev, priority }));
  const start = new Board();
  const e4 = new Board(start.fen());
  e4.push(Move.fromUci("e2e4"));
  assert.equal(quick.request(e4, REVIEW), true);
  assert.equal(quick.request(start, FEEDBACK), true);
  assert.equal(quick.request(start, REVIEW), true); // already queued
  await settle(150);
  assert.equal(got.length, 2);
  assert.equal(searched.length, 2, "each position is searched once");
  const first = got.find((g) => g.key === evalKey(start));
  assert.equal(first.ev.cp, 30);
  assert.equal(first.ev.best, "e2e4");
  assert.equal(first.priority, FEEDBACK);
  // Finished games need no search.
  const mated = new Board("rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3");
  assert.deepEqual(finishedEval(mated), { cp: null, mate: -1, best: null, depth: 99, lines: [] });
  quick.terminate();
  assert.equal(quick.available(), false);
});

test("a blunder gets a badge, a note and the mistake sound", async () => {
  const table = {
    [new Board().epd()]: { cp: 30, best: "e2e4" },
    [epdAfter(START, "f2f3")]: { cp: -40 },
    [epdAfter(START, "f2f3", "e7e5")]: { cp: -40, best: "e2e4" },
    [epdAfter(START, "f2f3", "e7e5", "g2g4")]: { cp: -2000, best: "d8h4" },
  };
  const { controller, sounds } = setup(table);
  controller.cfg.overlay.move_feedback = "mine";
  controller.loadFen(START);
  play(controller, "f2f3");
  await settle(200);
  // Black's reply is not graded with feedback on "My moves".
  play(controller, "e7e5");
  await settle(150);
  play(controller, "g2g4");
  await settle(250);
  const grade = controller.lastGrade();
  assert.ok(grade, "the last move was graded");
  assert.equal(grade.grade, BLUNDER);
  assert.equal(grade.san, "g4");
  assert.equal(controller._badge.square, Move.fromUci("g2g4").to);
  assert.equal(controller._badge.symbol, "??");
  assert.equal(controller._badge.grade, BLUNDER);
  assert.deepEqual(controller._badge.icon, ICONS[BLUNDER], "the overlay draws the blunder icon");
  assert.match(controller._feedbackNote.text, /^g4 · Blunder — e4 was best$/);
  assert.deepEqual(sounds, ["mistake-sound"]);
  const model = controller.overlayModel();
  assert.deepEqual(model.badge, controller._badge);
  assert.equal(model.note.text, controller._feedbackNote.text);
  assert.equal(controller._grades.has(1), false, "the opponent's move is left alone");
  // The record is there for the review.
  assert.equal(controller.reviewRecord().length, 3);
  controller.dispose();
});

test("the opponent's moves are rated too, with their own note and sound", async () => {
  const table = {
    [new Board().epd()]: { cp: 30, best: "e2e4" },
    [epdAfter(START, "e2e4")]: { cp: 30, best: "e7e5" },
    [epdAfter(START, "e2e4", "f7f6")]: { cp: 600, best: "d2d4" },
  };
  const { controller, sounds } = setup(table);
  assert.equal(controller.cfg.overlay.move_feedback, "both", "on by default");
  controller.loadFen(START);
  play(controller, "e2e4");
  await settle(200);
  assert.match(controller._feedbackNote.text, /^e4 · Best$/, "your own move has no prefix");
  play(controller, "f7f6");
  await settle(250);
  const grade = controller.lastGrade();
  assert.equal(grade.grade, BLUNDER);
  assert.equal(controller._badge.square, Move.fromUci("f7f6").to);
  assert.equal(controller._feedbackNote.text, "Opponent: f6 · Blunder — e5 was best");
  assert.deepEqual(sounds, ["opponent-sound"]);
  controller.dispose();
});

test("configs on the old \"My moves\" default are moved to rating both sides once", () => {
  assert.equal(sanitize({ overlay: { move_feedback: "mine" } }).overlay.move_feedback, "both");
  assert.equal(sanitize({ overlay: { move_feedback: "off" } }).overlay.move_feedback, "off");
  const chosen = sanitize({ overlay: { move_feedback: "mine", feedback_version: 2 } });
  assert.equal(chosen.overlay.move_feedback, "mine", "chosen again after the switch: kept");
  assert.equal(sanitize({}).overlay.feedback_version, 2);
});

test("feedback off: no badge and nothing searched", async () => {
  const { controller, searched } = setup({});
  controller.cfg.overlay.move_feedback = "off";
  controller.cfg.overlay.eval_bar = false;
  controller.loadFen(START);
  play(controller, "e2e4");
  await settle(150);
  assert.equal(controller._badge, null);
  assert.equal(searched.length, 0);
  assert.equal(controller.overlayModel().evalBar, null);
  controller.dispose();
});

test("hint mode shows the piece, not the move", async () => {
  const table = { [new Board().epd()]: { cp: 30, best: "g1f3" } };
  const { controller } = setup(table);
  controller.loadFen(START);
  await settle(150);
  let model = controller.overlayModel();
  assert.equal(model.hud.label, "BEST MOVE");
  controller.cycleHintMode();
  assert.equal(controller.cfg.overlay.hint_mode, "piece");
  await settle(150);
  model = controller.overlayModel();
  assert.equal(model.hud.label, "HINT");
  assert.equal(model.hud.headline, "Move your knight");
  assert.equal(model.best, null);
  assert.deepEqual(model.hint, { square: Move.fromUci("g1f3").from });
  controller.cycleHintMode();
  assert.equal(controller.cfg.overlay.hint_mode, "tactic");
  await settle(150);
  model = controller.overlayModel();
  assert.equal(model.hud.label, "HINT");
  assert.equal(model.hint, null);
  controller.cycleHintMode();
  assert.equal(controller.cfg.overlay.hint_mode, "off");
  controller.dispose();
});

test("a hint keeps the move secret, and the score too if the user wants", async () => {
  const { controller } = setup({ [new Board().epd()]: { cp: 30, best: "g1f3" } });
  controller.cfg.overlay.hint_mode = "piece";
  for (const withScore of [true, false]) {
    controller.cfg.overlay.hint_score = withScore;
    controller.loadFen(START);
    await settle(150);
    const model = controller.overlayModel();
    assert.ok(!controller.footer.includes("Nf3"), controller.footer);
    assert.ok(controller.footer.startsWith("Move your knight"), controller.footer);
    assert.equal(controller.footer.includes("+0.30"), withScore, controller.footer);
    assert.equal(model.hud.eval, withScore ? "+0.30" : "");
    assert.equal(model.evalBar.white !== null, withScore);
    assert.equal(controller.scoreHidden(), !withScore);
  }
  controller.dispose();
});

test("scores are from the user's side, the bar shows White's share", async () => {
  const fen = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1";
  for (const [score, shown] of [[{ cp: 30 }, "-0.30"], [{ cp: -30 }, "+0.30"], [{ mate: 3 }, "-M3"], [{ mate: -3 }, "M3"]]) {
    const { controller } = setup({ [new Board(fen).epd()]: { ...score, best: "e7e5" } });
    controller.cfg.board.user_color = "black";
    controller.loadFen(fen);
    await settle(150);
    const model = controller.overlayModel();
    assert.equal(model.hud.eval, shown);
    assert.ok(controller.footer.includes(` · ${shown} · `), controller.footer);
    assert.equal(model.evalBar.white > 50, (score.mate ?? score.cp) > 0);
    controller.dispose();
  }
});

test("tactic hints", () => {
  const { controller } = setup({});
  controller.loadFen(START);
  const line = (best_move, score_cp, mate = null) => ({ best_move, score_cp, mate });
  assert.equal(controller._tacticHint({ lines: [line("e2e4", null, 1), line("d2d4", 20)] }), "There's mate in one");
  assert.equal(controller._tacticHint({ lines: [line("e2e4", null, 3), line("d2d4", 20)] }), "Mate in 3: look for forcing moves");
  assert.equal(controller._tacticHint({ lines: [line("e2e4", 250), line("d2d4", 40)] }), "There's a tactic here: one move stands out");
  assert.equal(controller._tacticHint({ lines: [line("e2e4", -300), line("d2d4", -500)] }), "Careful: only one move holds");
  assert.equal(controller._tacticHint({ lines: [line("e2e4", 30), line("d2d4", 20)] }), "No tactic: play a solid move");
  // Black to move: scores are White's view.
  controller.loadFen("rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1");
  assert.equal(controller._tacticHint({ lines: [line("e7e5", -250), line("d7d5", -40)] }), "There's a tactic here: one move stands out");
  controller.dispose();
});

test("eval bar: from the search, then from the quick evaluator", async () => {
  const table = { [new Board().epd()]: { cp: 150, best: "e2e4" } };
  const { controller } = setup(table);
  controller.loadFen(START);
  await until(() => controller.overlayModel().evalBar?.text);
  const bar = controller.overlayModel().evalBar;
  assert.ok(bar && bar.white > 50, JSON.stringify(bar));
  assert.equal(bar.text, "1.5");
  controller.cfg.overlay.eval_bar = false;
  assert.equal(controller.overlayModel().evalBar, null);
  controller.cfg.overlay.eval_bar = true;
  // The opponent's turn with no analysis: the quick evaluator fills the bar.
  const afterE4 = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1";
  table[new Board(afterE4).epd()] = { cp: -320, best: "e7e5" };
  controller.cfg.overlay.only_my_turn = true;
  controller.cfg.overlay.show_opponent_best = false;
  controller.cfg.engine.ponder = false;
  controller.loadFen(afterE4);
  assert.equal(controller.overlayModel().evalBar.white, null, "empty until the quick search is back");
  await until(() => controller.overlayModel().evalBar.text);
  assert.equal(controller.overlayModel().evalBar.text, "3.2");
  assert.ok(controller.overlayModel().evalBar.white < 50);
  // Game over: the result, no search.
  controller.cfg.overlay.eval_bar = true;
  controller.loadFen("rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3");
  assert.deepEqual(controller.overlayModel().evalBar, { white: 0, text: "0-1" });
  controller.dispose();
});

test("power saver: a hidden panel stops thinking ahead", async () => {
  const { controller } = setup({});
  controller.cfg.engine.ponder = true;
  controller.cfg.engine.power_saver = true;
  controller.loadFen("rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"); // opponent to move
  controller.setHidden(true);
  assert.equal(controller._powerSaving(), "while the panel is hidden");
  assert.match(controller.footer, /Power saver: not thinking ahead while the panel is hidden/);
  controller.setHidden(false);
  assert.equal(controller._powerSaving(), "");
  controller.setOnBattery(true);
  assert.equal(controller._powerSaving(), "on battery");
  controller.cfg.engine.power_saver = false;
  assert.equal(controller._powerSaving(), "");
  controller.dispose();
});

test("eval bar: a found mate stays shown while new searches catch up", async () => {
  const { controller } = setup({});
  const fen = "4k3/8/8/8/8/8/3PPP2/3QK3 w - - 0 1";
  controller.loadFen(fen);
  await settle(150);
  const start = new Board(fen);
  controller._storeEval(evalKey(start), {
    cp: null,
    mate: 11,
    best: "d1a4",
    depth: 21,
    lines: [["d1a4", null, 11], ["d1g4", null, 12]],
    pv: ["d1a4", "e8e7", "a4c6"],
  });
  // Deeper ordinary scores never replace a found mate; deeper mates do.
  controller._storeEval(evalKey(start), { cp: 900, mate: null, best: "d1a4", depth: 30, lines: [["d1a4", 900, null]] });
  assert.equal(controller.evalFor(start).mate, 11);
  assert.equal(controller._barReading().text, "M11");

  play(controller, "d1a4");
  await settle(200);
  // The quick check of the new position only says 0.00 (the fake engine),
  // but the mate is still forced.
  assert.equal(controller._barReading().text, "M10");
  play(controller, "e8e7");
  await settle(200);
  assert.equal(controller._barReading().text, "M10");
  assert.equal(controller._barReading().white, 100);
  // Leaving the mating line drops it: the bar shows the new search again.
  play(controller, "a4b5");
  await settle(250);
  assert.equal(controller._barReading().text, "0.0");
  controller.dispose();
});
