// Side panel: the extension's main window. Connects the controller to the
// browser (tabs, capture, storage, shortcuts) and draws the dashboard.

import { Controller, formatEval } from "../lib/controller.js";
import { Store, COMMAND_LABELS, SOUND_EVENTS, BUNDLED_SOUNDS, soundLabel, THINK_TIME_STEPS_MS, formatThinkTime, thinkTimeIndex } from "../lib/config.js";
import { TabCapture, bitmapRegion, imageToBlob } from "../lib/capture.js";
import { Engine, ENGINE_NAMES } from "../lib/engine.js";
import { AutoPieceIdentifier, loadPieceModel } from "../lib/pieceid.js";
import { Sounds } from "../lib/sounds.js";
import { GLYPHS, PIECE_LABELS, PIECE_NAMES, TemplateLibrary, squareForIndex } from "../lib/vision.js";
import { Move, STARTING_BOARD_FEN, squareName } from "../lib/chess.js";
import { pvSan } from "../lib/position.js";
import { loadOpenings } from "../lib/openings.js";
import { QuickEvaluator } from "../lib/quick.js";
import { ReviewDialog } from "./review-dialog.js";

const VERSION = chrome.runtime.getManifest().version;
const STOCKFISH = {
  full: "vendor/stockfish/stockfish-19-single.js", // downloaded by fetch-stockfish.mjs
  lite: "vendor/stockfish/stockfish-19-lite-single.js",
};
// Compiling the ~99 MB full engine can take a while on a slow Chromebook.
const FULL_START_TIMEOUT_MS = 120000;
// Sites where the panel looks for a board on its own; others need a click.
const CHESS_HOSTS = ["lichess.org", "chess.com", "chess24.com", "chesstempo.com", "chessbase.com", "worldchess.com", "playstrategy.org", "chessable.com"];
const WHATS_NEW = [
  "Review game: accuracy for both sides, a win-chance graph and every move graded from Best to Blunder, with the better move. Copy or download the game as PGN with its evaluations.",
  "Move feedback: after each of your moves a badge on the board says how good it was, and a sound plays on a mistake or blunder. Choose My moves, Both sides or Off in Settings.",
  "Hint mode for practice: show only the piece to move, or only say whether there's a tactic, instead of the best move. Cycle it with the ? button on the move panel.",
  "An evaluation bar beside the board, the opening's name on the move panel, and a power saver: while the panel is hidden the board isn't read, and when hidden or on battery Stockfish doesn't think ahead.",
];

const $ = (id) => document.getElementById(id);
const urlFor = (path) => chrome.runtime.getURL(path);

let controller;
let engine;
let quick = null;
let reviewDialog = null;
let store;
let windowId;
let tabId = null;
let tabUrl = "";
let commands = [];
const capture = new TabCapture();
const sounds = new Sounds(urlFor);

// ------------------------------------------------------------------ browser glue
async function sendToTab(msg) {
  if (tabId === null) throw new Error("No tab");
  return chrome.tabs.sendMessage(tabId, { ...msg, target: "chess-helper-page" });
}

const host = {
  sendToTab,
  capture: () => capture.grab(windowId),
  region: bitmapRegion,
  saveConfig: (cfg) => store.save("config", () => cfg),
  saveTemplates: (json) => store.save("templates", () => json, 1000),
  playSound: (key, volume) => sounds.play(key, volume),
  shortcuts: () => commands.map((c) => ({ label: COMMAND_LABELS[c.name] || c.description, key: c.shortcut })),
};

function hostOf(url) {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return "";
  }
}

async function knownHosts() {
  const got = await chrome.storage.local.get("knownHosts");
  return new Set([...CHESS_HOSTS, ...(got.knownHosts || [])]);
}

async function rememberHost(url) {
  const name = hostOf(url);
  if (!name) return;
  const got = await chrome.storage.local.get("knownHosts");
  const list = new Set(got.knownHosts || []);
  if (!list.has(name)) {
    list.add(name);
    await chrome.storage.local.set({ knownHosts: [...list].slice(-50) });
  }
}

/** Bind the panel to the active tab of its window and inject the page script. */
async function bindActiveTab({ autoDetect = true } = {}) {
  const [tab] = await chrome.tabs.query({ active: true, windowId });
  if (!tab) return;
  const changed = tab.id !== tabId;
  tabId = tab.id;
  tabUrl = tab.url || "";
  let status = null;
  try {
    await chrome.scripting.executeScript({ target: { tabId }, files: ["content/overlay.js"] });
    status = await sendToTab({ type: "status" });
  } catch {
    status = null;
  }
  if (!status) {
    if (changed) controller._resetGameState();
    controller.pageChanged({ available: false });
    controller._setStatus("Unavailable", "", "DoBetter can't read this page (browser pages and extension stores are off limits). Open a chess site in this tab.");
    controller._touch();
    return;
  }
  if (changed && !status.hasBoard) controller._resetGameState();
  controller.pageChanged({ available: true, hasBoard: status.hasBoard, domTracking: status.domTracking });
  if (status.hasBoard) {
    controller._setStatus("Watching", "ok", "Following the board on this page.");
    controller._scan("force");
  } else if (autoDetect && controller.cfg.capture.auto_detect && (await knownHosts()).has(hostOf(tabUrl))) {
    if (await controller.autoDetect()) rememberHost(tabUrl);
  } else {
    controller._setStatus("No board", "", "Press Auto-detect to find the board on this page, or Select board to draw it.");
  }
  controller._touch();
}

// ------------------------------------------------------------------ actions
const actions = {
  scan_now: () => controller.scanNow(),
  toggle_auto: () => controller.setAutoFollow(!controller.cfg.capture.auto_follow),
  toggle_overlay: () => controller.setOverlayEnabled(!controller.cfg.overlay.enabled),
  auto_detect: async () => {
    if (await controller.autoDetect()) rememberHost(tabUrl);
  },
  select_board: async () => {
    if (await controller.selectBoard()) rememberHost(tabUrl);
  },
  toggle_engine: () => controller.toggleEngine(),
  toggle_turn: () => controller.toggleTurn(),
  flip_board: () => controller.flipBoard(),
  copy_fen: () => copyFen(),
  review_game: () => openReview(),
  hint_mode: () => controller.cycleHintMode(),
  open_shortcuts: () => chrome.tabs.create({ url: "chrome://extensions/shortcuts" }),
};

function openReview() {
  const record = controller.reviewRecord();
  if (!record) {
    controller._setStatus(controller.status.text, controller.status.kind, "No moves to review yet: the review covers moves seen while the board is watched.");
    controller._touch();
    return;
  }
  if (showSettings.open) showSettings(false);
  if (!reviewDialog.open) reviewDialog.show(record);
}

async function copyFen() {
  if (!controller.board) return;
  try {
    await navigator.clipboard.writeText(controller.board.fen());
    controller._setStatus("Copied", "ok", "FEN copied to the clipboard.");
  } catch {
    $("fen").select();
    controller._setStatus("Copy failed", "warn", "The browser blocked the clipboard. The FEN is selected in the panel: press Ctrl+C.");
  }
  controller._touch();
}

function run(action) {
  Promise.resolve(action()).catch((error) => {
    console.error(error);
    controller._setStatus("Error", "warn", String(error.message || error));
    controller._touch();
  });
}

function wireButtons() {
  $("auto-detect").onclick = () => run(actions.auto_detect);
  $("select-board").onclick = () => run(actions.select_board);
  $("scan-now").onclick = () => run(actions.scan_now);
  $("auto-follow").onchange = (e) => controller.setAutoFollow(e.target.checked);
  $("overlay-on").onchange = (e) => controller.setOverlayEnabled(e.target.checked);
  $("engine-toggle").onclick = () => controller.toggleEngine();
  $("turn").onclick = () => controller.toggleTurn();
  $("flip").onclick = () => controller.flipBoard();
  $("new-game").onclick = () => controller.newGame();
  $("review-game").onclick = () => run(actions.review_game);
  $("hint-mode").onclick = () => run(actions.hint_mode);
  $("copy-fen").onclick = () => run(copyFen);
  $("load-fen").onclick = () => {
    const error = controller.loadFen($("fen").value.trim());
    if (error) {
      controller._setStatus("Invalid FEN", "warn", `That FEN could not be loaded: ${error}`);
      controller._touch();
    }
  };
  for (const box of document.querySelectorAll("[data-right]")) {
    box.onchange = () => controller.setCastling(box.dataset.right, box.checked);
  }
  const limits = () => controller.setEngineLimits(Number($("depth").value), THINK_TIME_STEPS_MS[Number($("movetime").value)]);
  $("depth").oninput = () => ($("depth-out").textContent = $("depth").value);
  $("movetime").oninput = () => ($("movetime-out").textContent = formatThinkTime(THINK_TIME_STEPS_MS[Number($("movetime").value)]));
  $("depth").onchange = limits;
  $("movetime").onchange = limits;
  $("fix-pieces").onclick = () => run(() => controller.fixPieces());
  $("recalibrate").onclick = () => {
    if (confirm("Replace the learned piece templates with the groups on the current board? A fresh starting position is ideal.")) {
      run(() => controller.recalibrate());
    }
  };
  $("debug-image").onclick = () => run(downloadDebugImage);
  $("edit-shortcuts").onclick = actions.open_shortcuts;
  $("open-settings").onclick = () => showSettings(true);
  $("close-settings").onclick = () => showSettings(false);
  $("whats-new-close").onclick = () => {
    $("whats-new").close();
    controller.cfg.ui.last_seen_version = VERSION;
    host.saveConfig(controller.cfg);
  };
  $("label-cancel").onclick = () => closeLabels(false);
  $("label-dialog").addEventListener("cancel", (event) => {
    event.preventDefault();
    closeLabels(false);
  });
  $("label-save").onclick = () => closeLabels(true);
}

async function downloadDebugImage() {
  const img = controller.debugImage();
  if (!img) {
    controller._setStatus("No image", "warn", "Scan the board first.");
    controller._touch();
    return;
  }
  const blob = await imageToBlob(img);
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `chess-helper-board-${new Date().toISOString().replace(/[:.]/g, "-")}.png`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

// ------------------------------------------------------------------ rendering
const preview = $("preview");
const pctx = preview.getContext("2d");
let previewSource = null;

function drawPreview() {
  const size = preview.width;
  const img = controller.warpedImage;
  if (img !== previewSource) {
    previewSource = img;
    if (img) {
      const data = new ImageData(img.width, img.height);
      for (let i = 0, j = 0; i < img.data.length; i += 3, j += 4) {
        data.data[j] = img.data[i];
        data.data[j + 1] = img.data[i + 1];
        data.data[j + 2] = img.data[i + 2];
        data.data[j + 3] = 255;
      }
      drawPreview.bitmap = data;
    } else {
      drawPreview.bitmap = null;
    }
  }
  pctx.clearRect(0, 0, size, size);
  if (drawPreview.bitmap) {
    pctx.putImageData(drawPreview.bitmap, 0, 0);
  } else {
    for (let r = 0; r < 8; r++) {
      for (let c = 0; c < 8; c++) {
        pctx.fillStyle = (r + c) % 2 ? "#3a3835" : "#4a4742";
        pctx.fillRect((c * size) / 8, (r * size) / 8, size / 8, size / 8);
      }
    }
  }
  // Arrows in canonical orientation (the preview shows White at the bottom).
  const cell = size / 8;
  const centre = (sq) => [((sq & 7) + 0.5) * cell, ((7 - (sq >> 3)) + 0.5) * cell];
  const arrow = (from, to, colour, width) => {
    const [x0, y0] = centre(from);
    const [x1, y1] = centre(to);
    const ang = Math.atan2(y1 - y0, x1 - x0);
    const head = cell * 0.32;
    pctx.strokeStyle = colour;
    pctx.fillStyle = colour;
    pctx.lineWidth = width;
    pctx.lineCap = "round";
    pctx.beginPath();
    pctx.moveTo(x0, y0);
    pctx.lineTo(x1 - Math.cos(ang) * head * 0.8, y1 - Math.sin(ang) * head * 0.8);
    pctx.stroke();
    pctx.beginPath();
    pctx.moveTo(x1, y1);
    pctx.lineTo(x1 - Math.cos(ang - 0.45) * head, y1 - Math.sin(ang - 0.45) * head);
    pctx.lineTo(x1 - Math.cos(ang + 0.45) * head, y1 - Math.sin(ang + 0.45) * head);
    pctx.closePath();
    pctx.fill();
  };
  if (controller.lastMove) {
    pctx.fillStyle = "rgba(242,169,59,0.35)";
    for (const sq of [controller.lastMove.from, controller.lastMove.to]) {
      const [x, y] = centre(sq);
      pctx.fillRect(x - cell / 2, y - cell / 2, cell, cell);
    }
  }
  const model = controller.overlayModel();
  if (model.hint) {
    const [x, y] = centre(model.hint.square);
    pctx.globalAlpha = 0.45;
    pctx.fillStyle = controller.cfg.overlay.color;
    pctx.fillRect(x - cell / 2, y - cell / 2, cell, cell);
    pctx.globalAlpha = 1;
    pctx.strokeStyle = controller.cfg.overlay.color;
    pctx.lineWidth = Math.max(3, cell * 0.08);
    pctx.strokeRect(x - cell / 2 + 2, y - cell / 2 + 2, cell - 4, cell - 4);
  }
  pctx.globalAlpha = 0.85;
  for (const a of model.alternatives) arrow(a.from, a.to, a.color, cell * 0.12);
  if (model.best) arrow(model.best.from, model.best.to, controller.cfg.overlay.color, cell * 0.17);
  pctx.globalAlpha = 1;
  // Unrecognised squares get a red frame, like the desktop preview.
  if (controller.classification) {
    pctx.strokeStyle = "#ff7272";
    pctx.lineWidth = 3;
    for (const c of controller.classification.cells) {
      if (c.label !== "?") continue;
      pctx.strokeRect((c.index & 7) * cell + 2, (c.index >> 3) * cell + 2, cell - 4, cell - 4);
    }
  }
}

function render() {
  const c = controller;
  const cfg = c.cfg;
  const chip = $("status");
  chip.textContent = c.status.text;
  chip.className = `chip ${c.status.kind}`;
  $("footer").textContent = c.footer;
  $("footer").className = `footer ${c.status.kind === "warn" ? "warn" : ""}`;
  $("auto-follow").checked = cfg.capture.auto_follow;
  $("overlay-on").checked = cfg.overlay.enabled;
  $("engine-toggle").textContent = c.engineStopped ? "Start engine" : "Stop engine";
  $("engine-toggle").classList.toggle("stopped", c.engineStopped);
  $("scan-now").disabled = !c.pageAvailable;
  $("auto-detect").disabled = !c.pageAvailable;
  $("select-board").disabled = !c.pageAvailable;

  const board = c.board;
  $("turn").textContent = board ? (board.turn ? "White to move" : "Black to move") : "White to move";
  $("turn").disabled = !board;
  $("flip").textContent = cfg.board.flipped ? "Black at bottom" : "White at bottom";
  for (const box of document.querySelectorAll("[data-right]")) {
    box.checked = !!board && board.castlingText().includes(box.dataset.right);
    box.disabled = !board;
  }
  if (document.activeElement !== $("fen")) $("fen").value = board ? board.fen() : "";
  $("last-move").textContent = c.lastMove && board ? `Last move ${squareName(c.lastMove.from)}–${squareName(c.lastMove.to)}` : "Last move —";

  if (document.activeElement !== $("depth")) {
    $("depth").value = cfg.engine.depth;
    $("depth-out").textContent = String(cfg.engine.depth);
  }
  if (document.activeElement !== $("movetime")) {
    $("movetime").value = thinkTimeIndex(cfg.engine.movetime_ms);
    $("movetime-out").textContent = formatThinkTime(cfg.engine.movetime_ms);
  }

  // Best move and evaluation.
  const info = c.bestInfo || {};
  const move = c.bestMove();
  const final = !c.thinking && info.final;
  const hinting = !!board && c._hinting();
  $("best-label").textContent = c.analysisPaused ? "WAITING FOR YOUR TURN" : c.thinking ? "THINKING" : hinting ? "HINT" : "BEST MOVE";
  $("best-move").classList.toggle("hint", hinting);
  if (hinting) {
    const hud = c.overlayModel().hud;
    $("best-move").textContent = hud && hud.hint ? hud.headline : "—";
  } else {
    $("best-move").textContent = move && board ? board.san(move) : "—";
  }
  $("eval-value").textContent = info.best_move && !hinting ? formatEval(info.score_cp, info.mate) : "—";
  const bits = [];
  if (info.best_move) {
    bits.push(info.engine || engine.name);
    if (info.depth) bits.push(`depth ${info.depth}`);
    if (info.pondered) bits.push("prepared");
  } else if (c.engineStopped) bits.push("Engine stopped");
  $("engine-meta").textContent = bits.join(" · ");
  $("engine-name").textContent = engine.name;
  $("pv").textContent = board && info.pv && !hinting ? pvSan(board, info.pv) : "";
  const lines = $("lines");
  lines.replaceChildren();
  if (final && board && !hinting && info.lines && info.lines.length > 1) {
    const colours = [cfg.overlay.color, cfg.overlay.color_2, cfg.overlay.color_3];
    info.lines.slice(0, 3).forEach((line, i) => {
      const row = document.createElement("div");
      const disc = document.createElement("span");
      disc.className = "disc";
      disc.style.background = colours[i] || "#888";
      disc.textContent = String(i + 1);
      let san = line.best_move;
      try {
        san = board.san(Move.fromUci(line.best_move));
      } catch {
        // keep UCI
      }
      row.append(disc, `${san}  ${formatEval(line.score_cp, line.mate)}`);
      lines.appendChild(row);
    });
  }
  let pawns = 0;
  if (info.mate !== null && info.mate !== undefined) pawns = info.mate > 0 ? 10 : -10;
  else if (typeof info.score_cp === "number") pawns = info.score_cp / 100;
  const share = 50 + 50 * (2 / (1 + Math.exp(-0.45 * pawns)) - 1);
  $("eval-fill").style.height = `${Math.max(2, Math.min(98, share))}%`;

  // Move feedback, opening and the game buttons.
  const note = c._feedbackNote;
  $("grade-note").hidden = !note.text;
  $("grade-note").textContent = note.text;
  $("grade-note").style.color = note.color || "";
  $("opening").textContent = board ? c.openingText() || (board.boardFen() === STARTING_BOARD_FEN ? "Starting position" : "Opening not in the book") : "No board yet";
  const hintNames = { off: "off", piece: "piece", tactic: "tactic" };
  $("hint-mode").textContent = `Hints: ${hintNames[cfg.overlay.hint_mode] || "off"}`;
  $("hint-mode").classList.toggle("stopped", cfg.overlay.hint_mode !== "off");
  $("review-game").disabled = !c.reviewRecord();

  // Recognition summary.
  const counts = c.library.counts;
  const learned = Object.keys(counts).length;
  let text = learned ? `${c.library.length} template samples for ${learned} piece types.` : "No piece set learned yet. A starting position or the built-in model teaches it.";
  if (c.classification) {
    text += ` Confidence ${Math.round(c.classification.averageConfidence * 100)}%`;
    if (c.classification.unknown) text += `, ${c.classification.unknown} unknown squares`;
    text += ".";
  }
  $("recognition").textContent = text;
  $("fix-pieces").disabled = !c.hasBoard;
  $("recalibrate").disabled = !c.hasBoard;

  renderShortcuts();
  drawPreview();
  if (c.labelRequest && !$("label-dialog").open) openLabels(c.labelRequest);
}

function renderShortcuts() {
  const table = $("shortcuts");
  table.replaceChildren();
  for (const { label, key } of host.shortcuts()) {
    const tr = document.createElement("tr");
    const a = document.createElement("td");
    a.textContent = label;
    const b = document.createElement("td");
    b.textContent = key || "not set";
    if (!key) b.className = "unset";
    tr.append(a, b);
    table.appendChild(tr);
  }
}

// ------------------------------------------------------------------ labelling dialog
function thumbUrl(img) {
  const canvas = document.createElement("canvas");
  canvas.width = img.width;
  canvas.height = img.height;
  const data = new ImageData(img.width, img.height);
  for (let i = 0, j = 0; i < img.data.length; i += 3, j += 4) {
    data.data[j] = img.data[i];
    data.data[j + 1] = img.data[i + 1];
    data.data[j + 2] = img.data[i + 2];
    data.data[j + 3] = 255;
  }
  canvas.getContext("2d").putImageData(data, 0, 0);
  return canvas.toDataURL();
}

function openLabels(request) {
  const dialog = $("label-dialog");
  $("label-title").textContent = request.title;
  const occupied = request.groups.reduce((n, g) => n + g.length, 0);
  $("label-summary").textContent =
    `${request.groups.length} visually distinct piece groups across ${occupied} occupied squares. ` +
    "Pick the piece for each group, or mark it Ignore / empty.";
  const list = $("label-groups");
  list.replaceChildren();
  request.groups.forEach((cells, n) => {
    const row = document.createElement("div");
    row.className = "group";
    const thumbs = document.createElement("div");
    thumbs.className = "thumbs";
    for (const idx of cells.slice(0, 3)) {
      const f = request.extracted.features[idx];
      if (!f.thumb) continue;
      const img = document.createElement("img");
      img.src = thumbUrl(f.thumb);
      img.alt = squareName(squareForIndex(idx));
      thumbs.appendChild(img);
    }
    if (cells.length > 3) {
      const more = document.createElement("span");
      more.className = "muted small";
      more.textContent = `+${cells.length - 3}`;
      thumbs.appendChild(more);
    }
    const meta = document.createElement("div");
    meta.className = "meta";
    const name = document.createElement("div");
    name.textContent = `Group ${n + 1} · ${cells.length} square${cells.length === 1 ? "" : "s"}`;
    const squares = document.createElement("div");
    squares.className = "squares";
    squares.textContent = cells.map((i) => squareName(squareForIndex(i))).join(" ");
    const select = document.createElement("select");
    select.dataset.group = String(n);
    const options = [["", "— choose piece —"], ["ignore", "Ignore / empty"], ["?", "Unknown"]];
    for (const label of PIECE_LABELS) options.push([label, `${GLYPHS[label]}  ${PIECE_NAMES[label]}`]);
    for (const [value, text] of options) {
      const opt = document.createElement("option");
      opt.value = value;
      opt.textContent = text;
      select.appendChild(opt);
    }
    // Prefill from the current read, then from the learned templates.
    const guessFrom = (grid) => {
      if (!grid) return null;
      const counts = {};
      for (const i of cells) {
        const v = grid[i];
        if (v && v !== "?" && v !== "ignore") counts[v] = (counts[v] || 0) + 1;
      }
      const best = Object.entries(counts).sort((a, b) => b[1] - a[1])[0];
      return best ? best[0] : null;
    };
    select.value = guessFrom(request.initialLabels) || guessFrom(request.libraryGuess) || "";
    select.onchange = updateLabelStatus;
    meta.append(name, squares, select);
    row.append(thumbs, meta);
    list.appendChild(row);
  });
  for (const radio of document.querySelectorAll("[name=label-turn]")) radio.checked = radio.value === request.turn;
  updateLabelStatus();
  dialog.showModal();
}

function assignedLabels() {
  const request = controller.labelRequest;
  const labels = new Array(64).fill(null);
  for (const select of $("label-groups").querySelectorAll("select")) {
    const value = select.value;
    const cells = request.groups[Number(select.dataset.group)];
    for (const i of cells) labels[i] = value === "ignore" || value === "" ? null : value;
  }
  return labels;
}

function updateLabelStatus() {
  const labels = assignedLabels();
  const status = $("label-status");
  const unassigned = [...$("label-groups").querySelectorAll("select")].filter((s) => !s.value).length;
  if (unassigned) {
    status.textContent = `${unassigned} group${unassigned === 1 ? "" : "s"} still need a piece.`;
    status.className = "small warn";
  } else if (!labels.includes("K") || !labels.includes("k")) {
    status.textContent = "Both kings must be assigned before analysis can run.";
    status.className = "small warn";
  } else {
    status.textContent = "Both kings assigned — ready to save.";
    status.className = "small ok";
  }
}

function closeLabels(save) {
  const dialog = $("label-dialog");
  if (!save) {
    dialog.close();
    controller.applyLabels(null);
    return;
  }
  const unassigned = [...$("label-groups").querySelectorAll("select")].filter((s) => !s.value);
  if (unassigned.length) {
    updateLabelStatus();
    return;
  }
  const labels = assignedLabels();
  if ((!labels.includes("K") || !labels.includes("k")) && !confirm("The white and black king must both be assigned. Save anyway?")) return;
  const turn = document.querySelector("[name=label-turn]:checked")?.value || "white";
  dialog.close();
  controller.applyLabels(labels, turn);
}

// ------------------------------------------------------------------ settings
const SETTINGS = [
  ["Overlay", [
    ["overlay.color", "color", "Best move arrow"],
    ["overlay.arrows", "select", "Arrows", [[1, "Best move only"], [2, "Best + 1 runner-up"], [3, "Best + 2 runner-ups"]]],
    ["overlay.color_2", "color", "Second-best arrow"],
    ["overlay.color_3", "color", "Third-best arrow"],
    ["overlay.candidates", "number", "Candidate moves while thinking (0 = off)", 0, 10],
    ["overlay.color_candidates", "color", "Candidate arrows"],
    ["overlay.keep_candidates", "check", "Keep candidate arrows after the search"],
    ["overlay.width", "number", "Arrow width", 3, 24],
    ["overlay.opacity", "number", "Opacity", 0.15, 1, 0.05],
    ["overlay.animate", "check", "Animate new arrows"],
    ["overlay.show_hud", "check", "Show the move panel under the board"],
    ["overlay.show_buttons", "check", "Buttons on the move panel"],
    ["overlay.show_coordinates", "check", "Draw coordinates"],
    ["overlay.outline_board", "check", "Keep the board outline when the overlay is off"],
    ["overlay.color_outline", "color", "Board outline"],
    ["overlay.only_my_turn", "check", "Only show advice on my turn"],
    ["overlay.show_opponent_best", "check", "Show the opponent's best reply"],
    ["overlay.eval_bar", "check", "Evaluation bar beside the board"],
    ["overlay.show_opening", "check", "Show the opening's name on the move panel"],
  ]],
  ["Practice", [
    ["overlay.move_feedback", "select", "Move feedback", [["off", "Off"], ["mine", "Only my moves"], ["both", "My moves and the opponent's"]], null, null,
      "A badge on the board grades each move from Best to Blunder, yours and the opponent's. Meant for games against the computer and analysis."],
    ["overlay.hint_mode", "select", "Hints", [["off", "Off: show the best move"], ["piece", "Only the piece to move"], ["tactic", "Only say if there's a tactic"]]],
  ]],
  ["Engine", [
    ["engine.variant", "select", "Stockfish (applies after reopening the panel)", [["full", "Full: strongest (big network)"], ["lite", "Lite: starts faster, a little weaker"]]],
    ["engine.avoid_repetition", "check", "Avoid draws by repetition", null, null, null, "On your turn, recommend a move that keeps the game going unless the others are about a pawn worse."],
    ["engine.ponder", "check", "Think ahead on the opponent's turn"],
    ["engine.hash_mb", "number", "Hash (MB, applies after reopening the panel)", 16, 512],
    ["engine.power_saver", "check", "Power saver", null, null, null, "While the panel is hidden, don't read the board or think ahead on the opponent's turn. On battery, don't think ahead."],
  ]],
  ["Following the board", [
    ["capture.auto_detect", "check", "Look for the board automatically on chess sites"],
    ["capture.poll_ms", "number", "Re-check the board every (ms)", 600, 30000, 100, "Boards drawn on a canvas are only seen by this check."],
  ]],
  ["Sounds", [
    ["ui.sounds_enabled", "check", "Play sounds"],
    ["ui.sound_volume", "number", "Volume (%)", 0, 100],
    ...Object.entries(SOUND_EVENTS).map(([event, [label]]) => [`ui.sounds.${event}`, "sound", label]),
  ]],
  ["Recognition", [
    ["recognition.learn_during_play", "check", "Learn piece appearances from confirmed moves", null, null, null, null, true],
    ["recognition.score_threshold", "number", "Match threshold", 0.4, 0.95, 0.01, null, true],
    ["recognition.cluster_threshold", "number", "Grouping threshold", 0.8, 0.995, 0.005, null, true],
    ["capture.pixel_change_threshold", "number", "Change sensitivity (% of pixels)", 0, 20, 0.05, null, true],
    ["clear-learned", "button", "Clear learned pieces", null, null, null, null, true],
  ]],
];

const getPath = (obj, path) => path.split(".").reduce((o, k) => o?.[k], obj);
function setPath(obj, path, value) {
  const keys = path.split(".");
  const last = keys.pop();
  keys.reduce((o, k) => o[k], obj)[last] = value;
}

function buildSettings() {
  const form = $("settings-form");
  form.replaceChildren();
  for (const [title, fields] of SETTINGS) {
    const set = document.createElement("fieldset");
    const legend = document.createElement("legend");
    legend.textContent = title;
    set.appendChild(legend);
    for (const [path, type, label, a, b, step, hint, advanced] of fields) {
      const row = document.createElement("label");
      row.className = `field${type === "check" ? " check" : ""}${advanced ? " advanced" : ""}`;
      let input;
      if (type === "button") {
        input = document.createElement("button");
        input.type = "button";
        input.textContent = label;
        input.onclick = () => {
          if (confirm("Forget every learned piece appearance?")) controller.clearLearnedPieces();
        };
        row.appendChild(input);
        set.appendChild(row);
        continue;
      }
      const text = document.createElement("span");
      text.textContent = label;
      if (type === "select" || type === "sound") {
        input = document.createElement("select");
        const opts = type === "select" ? a : [["none", "No sound"], ...BUNDLED_SOUNDS.map((k) => [k, soundLabel(k)])];
        for (const [value, name] of opts) {
          const o = document.createElement("option");
          o.value = String(value);
          o.textContent = name;
          input.appendChild(o);
        }
      } else {
        input = document.createElement("input");
        input.type = type === "check" ? "checkbox" : type === "color" ? "color" : "number";
        if (type === "number") {
          input.min = a;
          input.max = b;
          input.step = step || 1;
        }
      }
      input.dataset.path = path;
      input.dataset.type = type;
      if (type === "check") row.append(input, text);
      else row.append(text, input);
      if (hint) {
        const h = document.createElement("span");
        h.className = "hint";
        h.textContent = hint;
        row.appendChild(h);
      }
      set.appendChild(row);
    }
    form.appendChild(set);
  }
  const adv = document.createElement("label");
  adv.className = "field check";
  adv.innerHTML = '<input type="checkbox" data-path="ui.show_advanced" data-type="check" /><span>Show advanced settings</span>';
  form.appendChild(adv);
  form.addEventListener("change", (event) => {
    const input = event.target;
    const path = input.dataset.path;
    if (!path) return;
    const type = input.dataset.type;
    let value;
    if (type === "check") value = input.checked;
    else if (type === "number" || (type === "select" && typeof getPath(controller.cfg, path) === "number")) value = Number(input.value);
    else value = input.value;
    if (type === "number") value = Math.max(Number(input.min), Math.min(Number(input.max), value));
    setPath(controller.cfg, path, value);
    if (type === "sound" && controller.cfg.ui.sounds_enabled) sounds.play(value, controller.cfg.ui.sound_volume);
    form.classList.toggle("show-advanced", controller.cfg.ui.show_advanced);
    host.saveConfig(controller.cfg);
    controller.settingChanged(path);
    controller._updateTimers();
    if (path.startsWith("overlay.") || path.startsWith("engine.")) {
      if (controller.board && (path === "overlay.arrows" || path === "overlay.candidates" || path === "overlay.hint_mode" || path.startsWith("engine.") || path.includes("my_turn") || path.includes("opponent"))) {
        controller._beginAnalysis();
      }
      controller.updateOverlay();
    }
    controller._touch();
  });
}

function fillSettings() {
  const form = $("settings-form");
  for (const input of form.querySelectorAll("[data-path]")) {
    const value = getPath(controller.cfg, input.dataset.path);
    if (input.dataset.type === "check") input.checked = !!value;
    else input.value = String(value);
  }
  form.classList.toggle("show-advanced", controller.cfg.ui.show_advanced);
}

function showSettings(open) {
  showSettings.open = open;
  $("settings").hidden = !open;
  $("main").hidden = open;
  if (open) fillSettings();
  window.scrollTo(0, 0); // both pages share the window's scroll position
}

// ------------------------------------------------------------------ start
async function packaged(file) {
  try {
    return (await fetch(urlFor(file))).ok;
  } catch {
    return false;
  }
}

/** The chosen Stockfish; the full one falls back to lite if it is missing or can't start. */
async function createEngine(variant) {
  const lite = { createWorker: () => new Worker(urlFor(STOCKFISH.lite)), name: ENGINE_NAMES.lite };
  if (variant === "full" && (await packaged(STOCKFISH.full))) {
    return new Engine(() => new Worker(urlFor(STOCKFISH.full)), {
      name: ENGINE_NAMES.full,
      startTimeoutMs: FULL_START_TIMEOUT_MS,
      fallback: lite,
    });
  }
  return new Engine(lite.createWorker, { name: lite.name });
}

async function watchBattery() {
  try {
    if (!navigator.getBattery) return;
    const battery = await navigator.getBattery();
    const update = () => controller.setOnBattery(!battery.charging);
    battery.addEventListener("chargingchange", update);
    update();
  } catch {
    // No battery information: treat as plugged in.
  }
}

// ------------------------------------------------------------------ start
async function main() {
  $("version").textContent = `Version ${VERSION}`;
  windowId = (await chrome.windows.getCurrent()).id;
  store = new Store(chrome.storage.local);
  const [cfg, templates] = await Promise.all([store.loadConfig(), store.loadTemplates()]);
  const library = TemplateLibrary.fromJSON(templates);
  let autoPieces;
  try {
    autoPieces = new AutoPieceIdentifier(await loadPieceModel(urlFor));
  } catch (error) {
    console.error("Piece model failed to load", error);
    autoPieces = new AutoPieceIdentifier(null);
  }
  await loadOpenings(urlFor("data/openings.tsv"));
  engine = await createEngine(cfg.engine.variant);
  engine.hashMb = cfg.engine.hash_mb;
  // Move grades, the eval bar and the review use a second, small engine so
  // they never interrupt the main search. It starts the first time it's needed.
  quick = new QuickEvaluator(() => {
    const e = new Engine(() => new Worker(urlFor(STOCKFISH.lite)), { name: ENGINE_NAMES.lite });
    e.hashMb = 16;
    return e;
  });
  controller = new Controller({ cfg, library, autoPieces, engine, host, quick });
  controller.addEventListener("change", render);
  reviewDialog = new ReviewDialog(controller, quick);
  commands = await chrome.commands.getAll();
  for (const event of Object.keys(SOUND_EVENTS)) if (cfg.ui.sounds_enabled) sounds.preload(cfg.ui.sounds[event]);

  wireButtons();
  buildSettings();
  render();

  chrome.runtime.onMessage.addListener((msg, sender) => {
    if (!msg) return;
    if (msg.source === "chess-helper-page") {
      if (!sender.tab || sender.tab.id !== tabId) return;
      if (msg.type === "activity") controller.pageActivity();
      else if (msg.type === "boardLost") controller.boardLost();
      else if (msg.type === "button" && actions[msg.action]) run(actions[msg.action]);
    } else if (msg.source === "chess-helper-background" && msg.type === "command") {
      if (msg.windowId !== undefined && msg.windowId !== windowId) return;
      const action = actions[msg.command];
      if (action) {
        if (controller.cfg.ui.sounds_enabled) sounds.play(controller.cfg.ui.sounds.hotkey, controller.cfg.ui.sound_volume);
        run(action);
      }
    }
  });
  chrome.tabs.onActivated.addListener((info) => {
    if (info.windowId === windowId) bindActiveTab();
  });
  chrome.tabs.onUpdated.addListener((id, change) => {
    if (id !== tabId) return;
    if (change.status === "loading" && change.url) controller.pageChanged({ available: false });
    if (change.status === "complete") bindActiveTab();
  });
  // Shortcut changes made in the browser's shortcut settings show up on focus.
  window.addEventListener("focus", async () => {
    commands = await chrome.commands.getAll();
    renderShortcuts();
    controller.updateOverlay();
  });
  // Power saver: a hidden panel (minimised window) doesn't read the board in
  // the background or think ahead.
  document.addEventListener("visibilitychange", () => controller.setHidden(document.hidden));
  controller.setHidden(document.hidden);
  watchBattery();
  window.addEventListener("pagehide", () => {
    store.flush();
    sendToTab({ type: "overlay", model: { visible: false } }).catch(() => {});
    controller.dispose();
  });

  if (cfg.ui.last_seen_version !== VERSION) {
    $("whats-new-version").textContent = VERSION;
    const ul = document.createElement("ul");
    for (const line of WHATS_NEW) {
      const li = document.createElement("li");
      li.textContent = line;
      ul.appendChild(li);
    }
    $("whats-new-body").replaceChildren(ul);
    $("whats-new").showModal();
  }
  await bindActiveTab();
}

main().catch((error) => {
  console.error(error);
  $("status").textContent = "Error";
  $("footer").textContent = `DoBetter could not start: ${error.message || error}`;
});
