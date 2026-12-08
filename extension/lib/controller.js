// The extension's controller: read the board from the tab, keep the game in
// sync with legal moves, run Stockfish and describe the overlay.
// Port of the Controller class in chess_helper/app.py.

import { BLACK, Board, KING, Move, ROOK, WHITE, codeColor, codeType, describeStatus, squareFile } from "./chess.js";
import { CastlingTracker, HOME_KING, RIGHT_SQUARES } from "./castling.js";
import { CONFIDENT_BOARD, classificationFromAuto } from "./pieceid.js";
import { changePercent } from "./imgproc.js";
import { canonicalBoard, gridScore, refineBoardRect, warpBoard } from "./locator.js";
import { buildBoardFromClassification, matchObservedPosition } from "./position.js";
import {
  PIECE_LABELS,
  TemplateLibrary,
  classificationFromLabels,
  clusterOccupied,
  extractBoard,
  indexForSquare,
  labelGrid,
  orientationScore,
  squareForIndex,
  startPositionLabels,
  startPositionUpsideDown,
} from "./vision.js";

const MAX_MOTION_MS = 2500; // a board that never settles is read anyway
const DOM_POLL_MS = 6000; // safety poll when the page reports its own changes
const DETECT_MIN_SCORE = 2.2;

export function formatEval(scoreCp, mate) {
  if (mate !== null && mate !== undefined) return mate > 0 ? `M${Math.abs(mate)}` : `-M${Math.abs(mate)}`;
  if (scoreCp === null || scoreCp === undefined) return "—";
  const v = scoreCp / 100;
  if (v > 0) return `+${v.toFixed(2)}`;
  if (v < 0) return v.toFixed(2);
  return "0.00";
}

const colorName = (turn) => (turn === WHITE ? "white" : "black");

export class Controller extends EventTarget {
  /**
   * ``host`` connects the controller to Chrome (see panel.js):
   *   sendToTab(msg), capture(), region(bitmap, rect), saveConfig(cfg),
   *   saveTemplates(json), playSound(key, volume), shortcuts()
   */
  constructor({ cfg, library, autoPieces, engine, host }) {
    super();
    this.cfg = cfg;
    this.library = library || new TemplateLibrary();
    this.autoPieces = autoPieces;
    this.engine = engine;
    this.host = host;
    this.tracker = new CastlingTracker();

    this.board = null;
    this.classification = null;
    this.warpedImage = null;
    this.lastMove = null;
    this.bestInfo = {};
    this.engineError = "";
    this.thinking = false;
    this.analysisPaused = false;
    this.engineStopped = false;
    this.analysisFen = "";
    this.bestSoundFen = "";

    this.status = { text: "No board", kind: "" };
    this.footer = "Open a chess game, then press Auto-detect.";
    this.hasBoard = false; // the page has an anchored board
    this.domTracking = false;
    this.pageAvailable = false;
    this.labelRequest = null; // pending "check pieces" dialog

    this._lastFrame = null;
    this._lastExtracted = null;
    this._busy = false;
    this._queued = null;
    this._conflictStreak = 0;
    this._labelPrompted = false;
    this._orientationNote = "";
    this._pollTimer = null;
    this._confirmTimer = null;
  }

  // ---------------------------------------------------------------- helpers
  _touch() {
    this.dispatchEvent(new Event("change"));
  }

  _setStatus(text, kind = "", footer = null) {
    this.status = { text, kind };
    if (footer !== null) this.footer = footer;
    if (kind === "warn" && this._lastWarn !== text) this._playSound("warning");
    this._lastWarn = kind === "warn" ? text : "";
  }

  _playSound(event) {
    const ui = this.cfg.ui;
    if (!ui.sounds_enabled) return;
    this.host.playSound(ui.sounds[event], ui.sound_volume);
  }

  _saveConfig() {
    this.host.saveConfig(this.cfg);
  }

  _saveLibrary() {
    this.host.saveTemplates(this.library.toJSON());
  }

  _isMyTurn() {
    if (!this.board) return false;
    return this.board.turn === (this.cfg.board.user_color === "white" ? WHITE : BLACK);
  }

  _analysisWanted() {
    if (!this.board || this.board.isGameOver({ claimDraw: true })) return false;
    const o = this.cfg.overlay;
    return !(o.only_my_turn && !this._isMyTurn() && !o.show_opponent_best);
  }

  bestMove() {
    if (!this.board || !this.bestInfo.best_move) return null;
    try {
      const move = Move.fromUci(this.bestInfo.best_move);
      return this.board.isLegal(move) ? move : null;
    } catch {
      return null;
    }
  }

  gameOverText(board) {
    if (board.isCheckmate()) return `Checkmate — ${board.turn === WHITE ? "Black" : "White"} wins.`;
    if (board.isStalemate()) return "Stalemate.";
    if (board.isInsufficientMaterial()) return "Draw — insufficient material.";
    if (board.halfmove >= 100) return "Draw — fifty-move rule.";
    if (board.isRepetition(3)) return "Draw — repetition.";
    return `Game over — ${board.result({ claimDraw: true })}.`;
  }

  _classify(extracted) {
    return this.library.classify(extracted.features, this.cfg.recognition.score_threshold);
  }

  // ---------------------------------------------------------------- page
  /** Called when the panel is bound to a (new) tab or the page reloaded. */
  pageChanged({ available, hasBoard = false, domTracking = false } = {}) {
    this.pageAvailable = !!available;
    this.hasBoard = !!hasBoard;
    this.domTracking = !!domTracking;
    this._lastFrame = null;
    this._lastExtracted = null;
    this._updateTimers();
    this.updateOverlay();
    this._touch();
  }

  /** The page says the board area changed (DOM mutation or the user's input). */
  pageActivity() {
    if (this.cfg.capture.auto_follow && this.hasBoard && !this.engineStopped) this._scan("activity");
  }

  /** The page lost the board element (navigation, new game in a single-page app). */
  boardLost() {
    this.hasBoard = false;
    this._resetGameState();
    this._setStatus("No board", "", "The board disappeared from the page. Auto-detect to find it again.");
    this._updateTimers();
    this._touch();
  }

  _updateTimers() {
    clearInterval(this._pollTimer);
    this._pollTimer = null;
    if (this.cfg.capture.auto_follow && this.hasBoard && !this.engineStopped && this.pageAvailable) {
      const every = this.domTracking ? Math.max(DOM_POLL_MS, this.cfg.capture.poll_ms) : this.cfg.capture.poll_ms;
      this._pollTimer = setInterval(() => this._scan("poll"), every);
    }
  }

  async _grabBoard() {
    let info;
    try {
      info = await this.host.sendToTab({ type: "prepareCapture" });
    } catch {
      info = null;
    }
    if (!info || !info.rect) {
      if (this.hasBoard) this.boardLost();
      return null;
    }
    let bitmap;
    try {
      bitmap = await this.host.capture();
    } catch (error) {
      this._setStatus("Capture error", "warn", `The tab could not be captured: ${error.message || error}`);
      this._touch();
      return null;
    } finally {
      this.host.sendToTab({ type: "endCapture" }).catch(() => {});
    }
    try {
      const scale = bitmap.width / info.viewport[0];
      const r = info.rect.map((v) => Math.round(v * scale));
      if (r[0] < -2 || r[1] < -2 || r[0] + r[2] > bitmap.width + 2 || r[1] + r[3] > bitmap.height + 2) {
        this._setStatus("Board hidden", "warn", "Scroll so the whole board is visible in the tab.");
        this._touch();
        return null;
      }
      r[0] = Math.max(0, r[0]);
      r[1] = Math.max(0, r[1]);
      r[2] = Math.min(r[2], bitmap.width - r[0]);
      r[3] = Math.min(r[3], bitmap.height - r[1]);
      if (this.status.text === "Board hidden" || this.status.text === "Capture error") {
        this._setStatus("Watching", "ok", "The board is visible again.");
      }
      return this.host.region(bitmap, r);
    } finally {
      bitmap.close?.();
    }
  }

  // ---------------------------------------------------------------- scanning
  /** Serialised scan. ``reason``: "poll", "activity", "force" or "confirm". */
  _scan(reason) {
    if (this._busy) {
      if (reason === "force" || reason === "confirm" || !this._queued) this._queued = reason;
      return this._busyPromise;
    }
    this._busy = true;
    this._busyPromise = (async () => {
      try {
        await this._scanOnce(reason);
      } catch (error) {
        console.error("Chess Helper scan failed", error);
        this._setStatus("Read error", "warn", "Could not read the board. Auto-detect again or use Fix pieces.");
        this._touch();
      } finally {
        this._busy = false;
        const next = this._queued;
        this._queued = null;
        if (next) setTimeout(() => this._scan(next), 0);
      }
    })();
    return this._busyPromise;
  }

  async _scanOnce(reason) {
    if (this.engineStopped && reason !== "force") return;
    // Pages that report their own changes need no safety capture while an
    // arrow is on screen (each capture hides the arrow for a moment).
    if (reason === "poll" && this.domTracking && this.cfg.overlay.enabled && this.overlayModel().best) return;
    let frame = await this._grabBoard();
    if (!frame) return;
    const threshold = this.cfg.capture.pixel_change_threshold;
    if (reason === "poll" || reason === "activity") {
      if (this._lastFrame && changePercent(this._lastFrame, frame) < threshold) return;
      if (this._lastFrame && reason === "poll") {
        // Something changed without the page saying so (a canvas board, an
        // animation): read it once two captures agree.
        const started = Date.now();
        for (;;) {
          const next = await this._grabBoard();
          if (!next) return;
          const still = changePercent(frame, next) < Math.max(threshold, 0.05);
          frame = next;
          if (still || Date.now() - started > MAX_MOTION_MS) break;
        }
      }
    }
    this._lastFrame = frame;
    if (reason === "force") {
      this._setStatus("Scanning", "", "Reading the board…");
      this._touch();
    }
    this._processFrame(frame);
    if (this._orientationNote) {
      this.footer = this._orientationNote;
      this._orientationNote = "";
    }
    this._touch();
  }

  scanNow() {
    if (!this.hasBoard) return this.autoDetect();
    return this._scan("force");
  }

  _readFrame(frame) {
    const warped = canonicalBoard(warpBoard(frame, [0, 0, frame.width, frame.height]), this.cfg.board.flipped);
    this.warpedImage = warped;
    const extracted = extractBoard(warped, this._lastExtracted);
    this._lastExtracted = extracted;
    this.classification = this._classify(extracted);
    return extracted;
  }

  _boardOrientationScore(board) {
    const labels = new Array(64).fill(null);
    for (const sq of board.pieceMap().keys()) labels[indexForSquare(sq)] = board.symbolAt(sq);
    return orientationScore(labels)[0];
  }

  _looksUpsideDown(extracted) {
    if (startPositionUpsideDown(extracted.features)) return true;
    const labels = this.classification ? labelGrid(this.classification) : [];
    let [score, pieces] = orientationScore(labels);
    if (pieces < 6 && !this.board && this.autoPieces?.available) {
      const result = this._identify(extracted);
      if (result && result.valid) [score, pieces] = orientationScore(result.labels);
    }
    if (pieces < 6 || score < 1) return false;
    if (this.board && this._boardOrientationScore(this.board) > 0) return false;
    return true;
  }

  _turnBoardAround() {
    this.cfg.board.flipped = !this.cfg.board.flipped;
    this.cfg.board.user_color = this.cfg.board.flipped ? "black" : "white";
    const bottom = this.cfg.board.flipped ? "Black" : "White";
    this._lastExtracted = null;
    this._lastFrame = null;
    this._labelPrompted = false;
    if (this.board) this._resetGameState();
    this._saveConfig();
    this._orientationNote = `${bottom} is at the bottom of the screen, so the board was turned around and you are now playing ${bottom}.`;
  }

  _processFrame(frame) {
    let extracted = this._readFrame(frame);
    if (this._looksUpsideDown(extracted)) {
      this._turnBoardAround();
      extracted = this._readFrame(frame);
    }

    if (!this.board) {
      if (this._tryStartPosition(extracted)) return;
      const turn = this.cfg.board.side_to_move === "white" ? WHITE : BLACK;
      const auto = this._autoClassify(extracted, turn);
      const autoConfidence = auto ? auto.result.confidence : 0;
      let libraryRead = null;
      if (this.classification.unknown === 0) {
        libraryRead = buildBoardFromClassification(this.classification, turn, "home", null);
      }
      const useAuto = auto && (autoConfidence >= 0.8 || !libraryRead || !libraryRead.board);
      if (useAuto && autoConfidence >= CONFIDENT_BOARD) {
        this._adoptAuto(extracted, auto);
        return;
      }
      if (libraryRead && libraryRead.board) {
        this.board = libraryRead.board;
        this.lastMove = null;
        this.analysisFen = "";
        this.tracker.reset();
        this.tracker.notePosition(this.board);
        this.tracker.apply(this.board);
        this._setStatus("Ready", "ok", "Board read. Analysis is running.");
        this._beginAnalysis();
        return;
      }
      const shouldPrompt = (this.library.length === 0 || !this.cfg.recognition.trained) && !this._labelPrompted;
      this._labelPrompted = true;
      if (shouldPrompt) {
        this._setStatus("Check pieces", "warn", "Auto-detection needs a quick check before analysis can start.");
        this._requestLabels(extracted, "replace", "Check auto-detected pieces", auto ? labelGrid(auto.classification) : labelGrid(this.classification));
        return;
      }
      this._setStatus(
        "Needs labelling",
        "warn",
        `${this.classification.unknown} squares are unrecognised. Click Fix pieces to check them.`,
      );
      return;
    }

    const previous = this.board;
    const match = matchObservedPosition(previous, this.classification, "home", this.tracker);
    let acceptConflicts = false;
    if (match.conflicts.length && !match.resynced) {
      // One frame can be a piece mid-animation: look again before trusting it.
      this._conflictStreak += 1;
      if (this._conflictStreak < 2) {
        this._setStatus("Checking", "", "Double-checking the board…");
        clearTimeout(this._confirmTimer);
        this._confirmTimer = setTimeout(() => this._scan("confirm"), 250);
        return;
      }
      if (this._resyncFromScreen(extracted, match)) return;
      this._conflictStreak = 0;
      acceptConflicts = true;
    } else {
      this._conflictStreak = 0;
    }

    if (match.resynced || (match.score >= 0.7 && (acceptConflicts || !match.conflicts.length))) {
      if (match.moves.length) {
        const sim = previous.copy({ stack: false });
        for (const move of match.moves) {
          this.tracker.noteMove(sim, move);
          sim.push(move);
        }
      }
      this.tracker.notePosition(match.board);
      this.tracker.apply(match.board);
      const moved = match.moves.length > 0;
      // Keep the history so repetitions count.
      if (moved && !match.resynced) {
        const board = previous.copy();
        for (const move of match.moves) board.push(move);
        board.castling = match.board.castling;
        this.board = board;
      } else {
        this.board = match.board;
      }
      this.cfg.board.side_to_move = colorName(this.board.turn);
      if (moved) {
        this.lastMove = match.moves[match.moves.length - 1];
        this._learnFromMoves(previous, match, extracted);
      }
      if (!match.resynced && !match.conflicts.length && match.score >= 0.95) this._repairLibrary(match.board, extracted);
      if (moved) this._playSound(this._isMyTurn() ? "opponent_move" : "my_move");
      else if (match.resynced) this.lastMove = null;
      this._saveConfig();
      if (match.resynced) {
        this._setStatus("Resynced", "warn", "Position jumped; it was rebuilt from the screen. Check castling rights.");
      } else if (match.uncertain || match.conflicts.length) {
        this._setStatus(
          "Check pieces",
          "warn",
          "The position matched but recognition is uncertain. Use Fix pieces if the advice looks wrong.",
        );
      } else if (!moved && !this.bestInfo.best_move && !this.thinking) {
        this._setStatus("Ready", "ok", "Position unchanged.");
      }
      if (moved || match.resynced || (!this.bestInfo.best_move && !this.thinking)) this._beginAnalysis();
      else this.updateOverlay();
      return;
    }

    if (!match.conflicts.length && this._resyncFromScreen(extracted, match)) return;
    this._setStatus(
      "Position not found",
      "warn",
      "The screen does not match a legal move from the current position. Wait for the animation to finish, then Scan now.",
    );
    this.updateOverlay();
  }

  _screenBoard(extracted, turn) {
    let auto = null;
    for (const side of [turn, !turn]) {
      auto = this._autoClassify(extracted, side);
      if (auto) break;
    }
    let libraryBoard = null;
    if (this.classification && this.classification.unknown === 0) {
      for (const side of [turn, !turn]) {
        const read = buildBoardFromClassification(this.classification, side, "home", null);
        if (read.board) {
          libraryBoard = read.board;
          break;
        }
      }
    }
    if (auto && auto.result.confidence >= 0.8) return { board: auto.board, classification: auto.classification, result: auto.result };
    if (libraryBoard) return { board: libraryBoard, classification: this.classification, result: null };
    if (auto && auto.result.confidence >= CONFIDENT_BOARD) {
      return { board: auto.board, classification: auto.classification, result: auto.result };
    }
    return null;
  }

  _resyncFromScreen(extracted, match) {
    const turn = match ? match.board.turn : this.cfg.board.side_to_move === "white" ? WHITE : BLACK;
    const built = this._screenBoard(extracted, turn);
    if (!built) return false;
    const { board, classification, result } = built;
    if (this.board) {
      let full = this.board.fullmove;
      if (this.board.turn === BLACK && board.turn === WHITE) full += 1;
      board.fullmove = Math.max(1, full);
    }
    this.tracker.notePosition(board);
    this.tracker.apply(board);
    this.board = board;
    this.classification = classification;
    this.lastMove = null;
    this.analysisFen = "";
    this._conflictStreak = 0;
    this.cfg.board.side_to_move = colorName(board.turn);
    if (result) this._learnAuto(extracted, result);
    else this._repairLibrary(board, extracted);
    this._saveConfig();
    this._setStatus(
      "Resynced",
      "warn",
      "The tracked game no longer matched the screen, so it was rebuilt from the screen. Check the side to move and castling rights.",
    );
    this._beginAnalysis();
    return true;
  }

  _repairLibrary(board, extracted) {
    if (!this.cfg.recognition.learn_during_play || !this.classification) return;
    const features = [];
    const labels = [];
    for (const cell of this.classification.cells) {
      const symbol = board.symbolAt(squareForIndex(cell.index));
      if (!symbol || !cell.feature.occupied()) continue;
      if (PIECE_LABELS.includes(cell.label) && cell.label !== symbol) {
        features.push(extracted.features[cell.index]);
        labels.push(symbol);
      }
    }
    if (!features.length || features.length > 3) return;
    if (this.library.correct(features, labels)) {
      this._saveLibrary();
      this.classification = this._classify(extracted);
    }
  }

  _learnFromMoves(previous, match, extracted) {
    if (!this.cfg.recognition.learn_during_play) return;
    if (!match.moves.length || match.score < 0.96 || match.resynced) return;
    const sim = previous.copy({ stack: false });
    for (const move of match.moves.slice(0, -1)) sim.push(move);
    const move = match.moves[match.moves.length - 1];
    const piece = sim.pieceAt(move.from);
    if (!piece) return;
    const features = [];
    const labels = [];
    const color = codeColor(piece);
    if (codeType(piece) === KING && Math.abs(squareFile(move.to) - squareFile(move.from)) === 2) {
      const rank = color === WHITE ? 0 : 7;
      const [rookFrom, rookTo] = squareFile(move.to) === 6 ? [rank * 8 + 7, rank * 8 + 5] : [rank * 8, rank * 8 + 3];
      const rook = sim.symbolAt(rookFrom);
      if (rook) {
        features.push(extracted.features[indexForSquare(rookTo)]);
        labels.push(rook);
      }
    }
    let symbol = sim.symbolAt(move.from);
    if (move.promotion) {
      const letter = " pnbrqk"[move.promotion];
      symbol = color === WHITE ? letter.toUpperCase() : letter;
    }
    features.push(extracted.features[indexForSquare(move.to)]);
    labels.push(symbol);
    if (this.library.addSmart(features, labels)) {
      this._saveLibrary();
      this.cfg.recognition.trained = true;
      this._saveConfig();
    }
  }

  /** The bundled model's read of ``extracted``, computed once per board image. */
  _identify(extracted) {
    if (this._identified?.extracted !== extracted) {
      this._identified = { extracted, result: this.autoPieces.identify(extracted) };
    }
    return this._identified.result;
  }

  _autoClassify(extracted, turn) {
    if (!this.autoPieces?.available) return null;
    const result = this._identify(extracted);
    if (!result || !result.valid || result.unknown) return null;
    const classification = classificationFromAuto(extracted, result);
    const read = buildBoardFromClassification(classification, turn, "home", null);
    if (!read.board) return null;
    return { classification, board: read.board, result };
  }

  _learnAuto(extracted, result) {
    if (this.library.length && !this.cfg.recognition.learn_during_play) return;
    const features = [];
    const labels = [];
    for (const feature of extracted.features) {
      if (!feature.occupied()) continue;
      const label = result.labels[feature.index];
      const p = result.probabilityFor(feature.index);
      if (PIECE_LABELS.includes(label) && p && Math.max(...p) >= 0.85) {
        features.push(feature);
        labels.push(label);
      }
    }
    let added = this.library.addSmartBatch(features, labels);
    added += this.library.correct(features, labels, 0.98);
    if (added) {
      this._saveLibrary();
      this.cfg.recognition.trained = true;
      this._saveConfig();
    }
  }

  _adoptAuto(extracted, auto) {
    this.classification = auto.classification;
    this.warpedImage = extracted.image;
    this.board = auto.board;
    this.lastMove = null;
    this.analysisFen = "";
    this.tracker.reset();
    this.tracker.notePosition(this.board);
    this.tracker.apply(this.board);
    this.cfg.board.side_to_move = colorName(this.board.turn);
    this.cfg.recognition.trained = true;
    this._learnAuto(extracted, auto.result);
    this._saveConfig();
    this._setStatus(
      "Ready",
      "ok",
      `Pieces auto-detected (${Math.round(auto.result.confidence * 100)}% confidence). Analysis is running.`,
    );
    this._beginAnalysis();
  }

  _tryStartPosition(extracted) {
    const labels = startPositionLabels(extracted.features);
    if (!labels) return false;
    const indices = Object.keys(labels).map(Number).sort((a, b) => a - b);
    let toLearn = indices;
    if (this.library.length) {
      const probe = this.library.classify(indices.map((i) => extracted.features[i]), 0.8);
      toLearn = indices.filter((index, n) => probe.cells[n].label !== labels[index]);
    }
    if (toLearn.length) {
      this.library.add(toLearn.map((i) => extracted.features[i]), toLearn.map((i) => labels[i]));
      this._saveLibrary();
      this.cfg.recognition.trained = true;
    }
    const full = Array.from({ length: 64 }, (_, i) => labels[i] ?? null);
    this.classification = classificationFromLabels(extracted, full, 1);
    this.tracker.reset();
    const read = buildBoardFromClassification(this.classification, WHITE, "home", this.tracker);
    if (!read.board) {
      this._setStatus("Position invalid", "warn", read.error || "The starting position could not be validated.");
      return true;
    }
    this.board = read.board;
    this.cfg.board.side_to_move = "white";
    this.lastMove = null;
    this.analysisFen = "";
    this._saveConfig();
    this._setStatus("Ready", "ok", "Starting position learned and recognised.");
    this._beginAnalysis();
    return true;
  }

  // ---------------------------------------------------------------- labelling
  _requestLabels(extracted, mode, title, initialLabels) {
    const [groups] = this._groups(extracted);
    this.labelRequest = {
      extracted,
      mode,
      title,
      groups,
      initialLabels: initialLabels || null,
      libraryGuess: this.library.length ? labelGrid(this.library.classify(extracted.features, 0)) : null,
      turn: this.board ? colorName(this.board.turn) : this.cfg.board.side_to_move,
    };
    clearInterval(this._pollTimer);
    this._pollTimer = null;
    this.updateOverlay();
  }

  _groups(extracted) {
    return clusterGroups(extracted, this.cfg.recognition.cluster_threshold);
  }

  /** The labelling dialog was closed. ``labels`` is per canonical index or null when cancelled. */
  applyLabels(labels, turnName) {
    const request = this.labelRequest;
    this.labelRequest = null;
    this._updateTimers();
    if (!request || !labels) {
      this._touch();
      return;
    }
    const { extracted, mode } = request;
    const chosen = labels.map((l, i) => [i, l]).filter(([, l]) => PIECE_LABELS.includes(l));
    const features = chosen.map(([i]) => extracted.features[i]);
    const pieceLabels = chosen.map(([, l]) => l);
    if (mode === "add") this.library.add(features, pieceLabels);
    else this.library.replace(features, pieceLabels);
    this._saveLibrary();
    this.cfg.recognition.trained = true;

    this.classification = classificationFromLabels(extracted, labels, 1);
    this.warpedImage = extracted.image;
    if (this.classification.unknown) {
      this._setStatus("Needs labelling", "warn", `${this.classification.unknown} squares are still unknown. Use Fix pieces to label them.`);
      this._touch();
      return;
    }
    const turn = turnName === "black" ? BLACK : WHITE;
    const read = buildBoardFromClassification(this.classification, turn, "home", this.tracker);
    if (!read.board) {
      this._setStatus("Position invalid", "warn", read.error || "The labelled pieces do not form a legal position.");
      this._touch();
      return;
    }
    this.board = read.board;
    this.lastMove = null;
    this.analysisFen = "";
    this.cfg.board.side_to_move = colorName(turn);
    this._saveConfig();
    this._setStatus("Ready", "ok", "Piece set saved. Analysis is running.");
    this._beginAnalysis();
    this._touch();
  }

  async _extractNow() {
    const frame = await this._grabBoard();
    if (!frame) return null;
    this._lastFrame = frame;
    return this._readFrame(frame);
  }

  async fixPieces() {
    if (!this.hasBoard) return;
    const extracted = await this._extractNow();
    if (!extracted) return;
    this._requestLabels(extracted, "add", "Fix piece recognition", this.classification ? labelGrid(this.classification) : null);
    this._touch();
  }

  async recalibrate() {
    if (!this.hasBoard) return;
    const extracted = await this._extractNow();
    if (!extracted) return;
    this._requestLabels(extracted, "replace", "Recalibrate the piece set", null);
    this._touch();
  }

  clearLearnedPieces() {
    this.library.clear();
    this._saveLibrary();
    this.cfg.recognition.trained = false;
    this._saveConfig();
    this._lastExtracted = null;
    this._setStatus("Cleared", "", "Learned pieces were cleared. The next scan starts from scratch.");
    this._resetGameState();
    this._touch();
  }

  // ---------------------------------------------------------------- board finding
  _resetGameState() {
    this.board = null;
    this.classification = null;
    this.lastMove = null;
    this.bestInfo = {};
    this.thinking = false;
    this.analysisPaused = false;
    this.analysisFen = "";
    this.tracker.reset();
    this.engine.stop();
    this._conflictStreak = 0;
    clearTimeout(this._confirmTimer);
    this.updateOverlay();
  }

  /** Find the board among the page's square elements and start watching it. */
  async autoDetect() {
    if (!this.pageAvailable) {
      this._setStatus("Unavailable", "warn", "Chess Helper can't read this page. Open a chess site in this tab.");
      this._touch();
      return false;
    }
    this._setStatus("Searching", "", "Looking for a chessboard on the page…");
    this._touch();
    let found;
    try {
      found = await this.host.sendToTab({ type: "findCandidates" });
    } catch {
      found = null;
    }
    const candidates = found?.candidates || [];
    if (!candidates.length) {
      this._setStatus("No board found", "warn", "Couldn't find a chessboard on the page. Make sure it is fully visible, or use Select board.");
      this._touch();
      return false;
    }
    let bitmap;
    try {
      await this.host.sendToTab({ type: "prepareCapture" }).catch(() => null);
      bitmap = await this.host.capture();
    } catch (error) {
      this._setStatus("Capture error", "warn", `The tab could not be captured: ${error.message || error}`);
      this._touch();
      return false;
    } finally {
      this.host.sendToTab({ type: "endCapture" }).catch(() => {});
    }
    let best = null;
    try {
      const scale = bitmap.width / found.viewport[0];
      for (const cand of candidates) {
        const r = cand.rect.map((v) => Math.round(v * scale));
        if (r[2] < 64 || r[3] < 64 || r[0] < 0 || r[1] < 0 || r[0] + r[2] > bitmap.width || r[1] + r[3] > bitmap.height) continue;
        const image = this.host.region(bitmap, r);
        const score = gridScore(image);
        if (!best || score > best.score + 0.05 || (Math.abs(score - best.score) <= 0.05 && cand.area < best.cand.area)) {
          best = { cand, score, rect: r };
        }
      }
      if (!best || best.score < DETECT_MIN_SCORE) {
        this._setStatus("No board found", "warn", "Couldn't find a chessboard on the page. Make sure it is fully visible, or use Select board.");
        this._touch();
        return false;
      }
      const cssRect = this._refine(bitmap, best.rect, scale);
      await this.host.sendToTab({ type: "setAnchor", id: best.cand.id, rect: cssRect });
    } finally {
      bitmap.close?.();
    }
    this._boardFound();
    return true;
  }

  _refine(bitmap, rect, scale) {
    const pad = Math.max(8, Math.trunc(Math.min(rect[2], rect[3]) * 0.03));
    const ox = Math.max(0, rect[0] - pad);
    const oy = Math.max(0, rect[1] - pad);
    const ow = Math.min(bitmap.width - ox, rect[2] + (rect[0] - ox) + pad);
    const oh = Math.min(bitmap.height - oy, rect[3] + (rect[1] - oy) + pad);
    const area = this.host.region(bitmap, [ox, oy, ow, oh]);
    const refined = refineBoardRect(area, [rect[0] - ox, rect[1] - oy, rect[2], rect[3]]);
    const final = refined ? [refined[0] + ox, refined[1] + oy, refined[2], refined[3]] : rect;
    return final.map((v) => v / scale);
  }

  /** Let the user drag a rectangle around the board on the page. */
  async selectBoard() {
    if (!this.pageAvailable) return this.autoDetect();
    this._setStatus("Select board", "", "Drag a rectangle tightly around the 8×8 board in the tab. Esc cancels.");
    this._touch();
    let picked;
    try {
      picked = await this.host.sendToTab({ type: "startSelect" });
    } catch {
      picked = null;
    }
    if (!picked || !picked.rect) {
      this._setStatus(this.hasBoard ? "Watching" : "No board", "", "Selection cancelled.");
      this._touch();
      return false;
    }
    let bitmap;
    try {
      await this.host.sendToTab({ type: "prepareCapture" }).catch(() => null);
      bitmap = await this.host.capture();
    } catch (error) {
      this._setStatus("Capture error", "warn", `The tab could not be captured: ${error.message || error}`);
      this._touch();
      return false;
    } finally {
      this.host.sendToTab({ type: "endCapture" }).catch(() => {});
    }
    try {
      const scale = bitmap.width / picked.viewport[0];
      const rect = picked.rect.map((v) => Math.round(v * scale));
      const cssRect = this._refine(bitmap, rect, scale);
      await this.host.sendToTab({ type: "setAnchor", id: null, rect: cssRect });
    } finally {
      bitmap.close?.();
    }
    this._boardFound();
    return true;
  }

  _boardFound() {
    this.hasBoard = true;
    this._resetGameState();
    this._labelPrompted = false;
    this._lastFrame = null;
    this._lastExtracted = null;
    this.host.sendToTab({ type: "flash" }).catch(() => {});
    this.host
      .sendToTab({ type: "status" })
      .then((s) => {
        this.domTracking = !!s?.domTracking;
        this._updateTimers();
      })
      .catch(() => {});
    this._updateTimers();
    if (this.engineStopped) {
      this._setStatus("Stopped", "", "Board found. Start the engine to read it.");
      this._touch();
      return;
    }
    this._setStatus("Scanning", "", "Board found. Reading it…");
    this._touch();
    this._scan("force");
  }

  // ---------------------------------------------------------------- actions
  setAutoFollow(enabled) {
    this.cfg.capture.auto_follow = !!enabled;
    this._saveConfig();
    this._updateTimers();
    if (this.engineStopped) {
      this._setStatus("Stopped", "", `Auto-follow is ${enabled ? "on" : "off"}. It applies once the engine is started again.`);
    } else if (enabled) {
      this._setStatus("Watching", "ok", "Auto-follow is watching the board.");
      if (this.hasBoard) this._scan("force");
    } else {
      this._setStatus("Paused", "", "Auto-follow is off. Use Scan now to read the board.");
    }
    this.updateOverlay();
    this._touch();
  }

  setOverlayEnabled(enabled) {
    this.cfg.overlay.enabled = !!enabled;
    this._saveConfig();
    this.updateOverlay();
    this._touch();
  }

  toggleEngine() {
    this.setEngineStopped(!this.engineStopped);
  }

  setEngineStopped(stopped) {
    stopped = !!stopped;
    if (stopped === this.engineStopped) return;
    this.engineStopped = stopped;
    if (stopped) {
      this.engine.stop();
      clearTimeout(this._confirmTimer);
      this.thinking = false;
      this.analysisPaused = false;
      this.bestInfo = {};
      this.engineError = "";
      this.analysisFen = "";
      this._updateTimers();
      this._setStatus("Stopped", "", "Engine stopped: no scanning or analysis. Start it again to continue.");
      this.updateOverlay();
      this._touch();
      return;
    }
    this._lastFrame = null;
    this._updateTimers();
    if (this.hasBoard) {
      this._setStatus("Scanning", "", "Engine started. Reading the board…");
      this._scan("force");
    } else {
      this._setStatus("No board", "", "Auto-detect or select your chess board to begin.");
    }
    this.updateOverlay();
    this._touch();
  }

  setEngineLimits(depth, movetimeMs) {
    this.cfg.engine.depth = Math.max(1, Math.min(30, Math.trunc(depth)));
    this.cfg.engine.movetime_ms = Math.max(100, Math.min(60000, Math.trunc(movetimeMs)));
    this._saveConfig();
    if (this.board) this._beginAnalysis();
    this._touch();
  }

  flipBoard() {
    this.cfg.board.flipped = !this.cfg.board.flipped;
    this.cfg.board.user_color = this.cfg.board.flipped ? "black" : "white";
    this._saveConfig();
    this._lastFrame = null;
    this._lastExtracted = null;
    this._resetGameState();
    if (this.hasBoard) this._scan("force");
    this.updateOverlay();
    this._touch();
  }

  toggleTurn() {
    if (!this.board) {
      this._setStatus("No board", "warn", "Read a board first, then switch whose move it is.");
      this._touch();
      return;
    }
    const board = this.board.copy({ stack: false });
    board.turn = !board.turn;
    board.ep = -1;
    if (!board.isValid()) {
      this._setStatus("Turn unchanged", "warn", `It cannot be the other side's move here: ${describeStatus(board.status())}`);
      this._touch();
      return;
    }
    this.board = board;
    this.lastMove = null;
    this.cfg.board.side_to_move = colorName(board.turn);
    this._saveConfig();
    if (!this.engineStopped) this._setStatus("Turn switched", "", `${board.turn === WHITE ? "White" : "Black"} to move. Analysing…`);
    this._beginAnalysis();
    this._touch();
  }

  setCastling(letter, checked) {
    if (!this.board) return;
    const sq = RIGHT_SQUARES[letter];
    if (sq === undefined) return;
    const bit = { K: 1, Q: 2, k: 4, q: 8 }[letter];
    if (checked) {
      const color = letter === letter.toUpperCase() ? WHITE : BLACK;
      const rook = this.board.pieceAt(sq);
      if (this.board.king(color) !== HOME_KING[color] || !rook || codeType(rook) !== ROOK || codeColor(rook) !== color) {
        this._setStatus("Castling unavailable", "warn", "That castling right cannot exist: the king or rook is not on its home square.");
        this._touch();
        return;
      }
      this.board.castling |= bit;
      this.tracker.lost.delete(letter);
    } else {
      this.board.castling &= ~bit;
      this.tracker.lost.add(letter);
    }
    this._beginAnalysis();
    this._touch();
  }

  newGame() {
    this.board = new Board();
    this.tracker.reset();
    this.lastMove = null;
    this.bestInfo = {};
    this.classification = null;
    this.cfg.board.side_to_move = "white";
    this.analysisFen = "";
    this._lastFrame = null;
    this._saveConfig();
    this._setStatus("Ready", "ok", "New game. The next scan will follow the screen.");
    this._beginAnalysis();
    if (this.hasBoard) this._scan("force");
    this._touch();
  }

  /** Returns an error message, or "" when the FEN was loaded. */
  loadFen(fen) {
    let board;
    try {
      board = new Board(fen);
    } catch (error) {
      return error.message;
    }
    if (!board.isValid()) return describeStatus(board.status());
    this.board = board;
    this.tracker.reset();
    for (const [letter, bit] of Object.entries({ K: 1, Q: 2, k: 4, q: 8 })) {
      if (!(board.castling & bit)) this.tracker.lost.add(letter);
    }
    this.tracker.notePosition(board);
    this.tracker.apply(board);
    this.cfg.board.side_to_move = colorName(board.turn);
    this.lastMove = null;
    this.bestInfo = {};
    this.classification = null;
    this.analysisFen = "";
    this._lastFrame = null;
    this._saveConfig();
    this._setStatus("Ready", "ok", "FEN loaded. Scan now to sync with the screen.");
    this._beginAnalysis();
    this._touch();
    return "";
  }

  // ---------------------------------------------------------------- analysis
  _searchLines() {
    const o = this.cfg.overlay;
    if (o.arrows <= 1 && !o.candidates) return 1;
    let lines = Math.max(this.cfg.engine.multipv, o.arrows);
    if (o.candidates) lines = Math.max(lines, o.candidates);
    return lines;
  }

  _limits() {
    return { depth: this.cfg.engine.depth, movetimeMs: this.cfg.engine.movetime_ms, multipv: this._searchLines() };
  }

  _beginAnalysis() {
    if (!this.board) return;
    if (this.engineStopped) {
      this.engine.stop();
      this.thinking = false;
      this.analysisPaused = false;
      this.bestInfo = {};
      if (this.status.kind !== "warn") this._setStatus("Stopped", "", "Engine stopped: no scanning or analysis.");
      this.updateOverlay();
      this._touch();
      return;
    }
    if (this.board.isGameOver({ claimDraw: true })) {
      this.engine.stop();
      this.thinking = false;
      this.analysisPaused = false;
      this.bestInfo = {};
      this._setStatus("Game over", "", this.gameOverText(this.board));
      this._playSound("game_over");
      this.updateOverlay();
      this._touch();
      return;
    }
    if (!this._analysisWanted()) {
      this.thinking = false;
      this.analysisPaused = true;
      this.bestInfo = {};
      let footer;
      if (this.cfg.engine.ponder) {
        this.engine.ponder(this.board.fen(), this._limits());
        footer = "Waiting for your turn. Thinking ahead about their likely replies.";
      } else {
        this.engine.stop();
        footer = "Waiting for your turn. Turn off “Only show advice on my turn” to analyse both sides.";
      }
      this._setStatus("Paused", "", footer);
      this.updateOverlay();
      this._touch();
      return;
    }
    this.thinking = true;
    this.analysisPaused = false;
    this.bestInfo = {};
    this.engineError = "";
    this.analysisFen = this.board.fen();
    this._setStatus("Thinking", "", "Analysing the position…");
    this.updateOverlay();
    this._touch();
    const fen = this.analysisFen;
    this.engine.analyze(fen, this._limits(), {
      onInfo: (info) => this._engineInfo(info),
      onDone: (result) => this._engineFinished(result),
      onError: (message) => this._engineFailed(message),
    });
  }

  _stale(payload) {
    return !!payload.fen && payload.fen !== this.analysisFen;
  }

  _engineInfo(info) {
    if (!this.board || this.engineStopped || this._stale(info)) return;
    this.bestInfo = info;
    this.thinking = true;
    this.analysisPaused = false;
    this.updateOverlay();
    this._touch();
  }

  _engineFinished(result) {
    if (!this.board || this.engineStopped || this._stale(result)) return;
    this.thinking = false;
    this.analysisPaused = false;
    this.engineError = "";
    this.bestInfo = result;
    const move = this.bestMove();
    if (move) {
      let detail = `${this.board.san(move)} · ${formatEval(result.score_cp, result.mate)}`;
      if (result.depth) detail += ` · depth ${result.depth}`;
      this._setStatus("Ready", "ok", detail);
      const fen = this.board.fen();
      if (this._isMyTurn() && fen !== this.bestSoundFen) {
        this.bestSoundFen = fen;
        this._playSound("best_move");
      }
    } else {
      this._setStatus("No move", "warn", "No legal move found in this position.");
    }
    this.updateOverlay();
    this._touch();
  }

  _engineFailed(message) {
    if (this.engineStopped) return;
    this.thinking = false;
    this.bestInfo = {};
    this.engineError = message;
    this._setStatus("Engine error", "warn", message);
    this.updateOverlay();
    this._touch();
  }

  // ---------------------------------------------------------------- overlay
  _engineMeta(info) {
    const bits = [info.engine || "Stockfish"];
    if (info.depth) bits.push(`d${info.depth}`);
    const nodes = info.nodes || 0;
    if (nodes >= 1e6) bits.push(`${(nodes / 1e6).toFixed(1)}M`);
    else if (nodes >= 1000) bits.push(`${Math.round(nodes / 1000)}k`);
    return bits.join(" · ");
  }

  _candidateMoves(info, skip, limit) {
    const out = [];
    if (!this.board || limit <= 0 || !info) return out;
    const seen = new Set(skip);
    for (const line of info.lines || [info]) {
      if (out.length >= limit) break;
      let move;
      try {
        move = Move.fromUci(String(line.best_move));
      } catch {
        continue;
      }
      if (seen.has(move.uci()) || !this.board.isLegal(move)) continue;
      seen.add(move.uci());
      out.push({ from: move.from, to: move.to });
    }
    return out;
  }

  /** Everything the in-page overlay draws. */
  overlayModel() {
    const o = this.cfg.overlay;
    const model = {
      visible: this.hasBoard && (o.enabled || o.outline_board),
      content: o.enabled,
      flipped: this.cfg.board.flipped,
      style: {
        color: o.color,
        color2: o.color_2,
        color3: o.color_3,
        colorCandidates: o.color_candidates,
        colorOutline: o.color_outline,
        width: o.width,
        opacity: o.opacity,
        showHud: o.show_hud,
        animate: o.animate,
        outline: o.outline_board,
        showCoordinates: o.show_coordinates,
        showButtons: o.show_buttons,
      },
      hud: null,
      best: null,
      alternatives: [],
      candidates: [],
      turn: this.board ? colorName(this.board.turn) : null,
      key: "",
    };
    const message = (label, headline, meta = "", candidates = []) => {
      model.hud = { label, headline, eval: "", meta, muted: true, alternatives: [] };
      model.candidates = candidates;
    };
    const board = this.board;
    if (this.engineStopped) {
      message("STOPPED", "Engine stopped", "Start it from the panel");
      return model;
    }
    if (!board) {
      message("WAITING", "Waiting for the board…", "Scan the board to start");
      return model;
    }
    if (board.isGameOver({ claimDraw: true })) {
      message("GAME OVER", this.gameOverText(board));
      return model;
    }
    const rights = board.castlingText();
    const rightsText = rights ? `rights ${rights}` : "rights —";
    const mine = this._isMyTurn();
    const allowed = mine || !o.only_my_turn || o.show_opponent_best;
    if (!allowed) {
      message("OPPONENT'S TURN", "Waiting for opponent's move…", rightsText);
      return model;
    }
    if (this.engineError) {
      message("ENGINE ERROR", this.engineError);
      return model;
    }
    const info = this.bestInfo;
    if (this.thinking || !info.final) {
      // Never draw a half-finished search as the suggestion.
      const progress = info.best_move ? this._engineMeta(info) : "Stockfish";
      message("THINKING", "Thinking…", progress, this._candidateMoves(info, [], o.candidates));
      return model;
    }
    const move = this.bestMove();
    if (!move) {
      message("NO MOVE", "No legal move found");
      return model;
    }
    const seen = new Set([move.uci()]);
    const colours = [o.color_2, o.color_3];
    const alternatives = [];
    for (const line of (info.lines || []).slice(1)) {
      if (alternatives.length >= o.arrows - 1) break;
      let alt;
      try {
        alt = Move.fromUci(String(line.best_move));
      } catch {
        continue;
      }
      if (seen.has(alt.uci()) || !board.isLegal(alt)) continue;
      seen.add(alt.uci());
      alternatives.push({
        from: alt.from,
        to: alt.to,
        san: board.san(alt),
        eval: formatEval(line.score_cp, line.mate),
        color: colours[alternatives.length],
        n: alternatives.length + 2,
      });
    }
    model.best = { from: move.from, to: move.to };
    model.alternatives = alternatives;
    if (o.keep_candidates && o.candidates > seen.size) model.candidates = this._candidateMoves(info, seen, o.candidates - seen.size);
    model.hud = {
      label: mine ? "BEST MOVE" : "OPPONENT'S BEST",
      headline: board.san(move),
      eval: formatEval(info.score_cp, info.mate),
      meta: `${this._engineMeta(info)}   ${rightsText}`,
      muted: false,
      alternatives: alternatives.map((a) => ({ n: a.n, san: a.san, eval: a.eval, color: a.color })),
    };
    model.key = `${board.epd()}|${move.uci()}`;
    return model;
  }

  updateOverlay() {
    if (!this.pageAvailable) return;
    this.host.sendToTab({ type: "overlay", model: this.overlayModel(), shortcuts: this.host.shortcuts?.() || [] }).catch(() => {});
  }

  /** Board image with the recognised labels, for the debug download. */
  debugImage() {
    return this.warpedImage;
  }

  dispose() {
    clearInterval(this._pollTimer);
    clearTimeout(this._confirmTimer);
    this.engine.terminate();
  }
}

/** Groups for the labelling dialog: [indices per group, centroids]. */
function clusterGroups(extracted, threshold) {
  return clusterOccupied(extracted.features, threshold);
}
