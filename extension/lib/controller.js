// The extension's controller: read the board from the tab, keep the game in
// sync with legal moves, run Stockfish and describe the overlay.
// Port of the Controller class in dobetter/app.py.

import { BLACK, Board, KING, Move, ROOK, STARTING_BOARD_FEN, WHITE, codeColor, codeType, describeStatus, squareFile } from "./chess.js";
import { CastlingTracker, HOME_KING, RIGHT_SQUARES } from "./castling.js";
import { CONFIDENT_BOARD, classificationFromAuto } from "./pieceid.js";
import { readCoordinates } from "./coordinates.js";
import { changePercent } from "./imgproc.js";
import { canonicalBoard, gridScore, refineBoardRect, warpBoard } from "./locator.js";
import { buildBoardFromClassification, matchObservedPosition, screenConflicts, startsOver } from "./position.js";
import {
  PIECE_LABELS,
  TemplateLibrary,
  classificationFromLabels,
  clusterOccupied,
  extractBoard,
  indexForSquare,
  labelGrid,
  piecesLookUpsideDown,
  squareForIndex,
  startPositionLabels,
  startPositionUpsideDown,
} from "./vision.js";
import { OPENINGS } from "./openings.js";
import { FEEDBACK as QUICK_FEEDBACK } from "./quick.js";
import {
  BLUNDER,
  COLOURS,
  GameRecord,
  ICONS,
  MISS,
  MISTAKE,
  SYMBOLS,
  carryMate,
  evalFromPayload,
  evalKey,
  evalKeyFen,
  finalWinPercent,
  gradeMove,
  positionKey,
  winPercent,
} from "./review.js";

const MAX_MOTION_MS = 2500; // a board that never settles is read anyway
const DOM_POLL_MS = 6000; // safety poll when the page reports its own changes
const DETECT_MIN_SCORE = 2.2;
const PIECE_NAMES = ["piece", "pawn", "knight", "bishop", "rook", "queen", "king"];
// How far back a forced mate found earlier in the game is followed.
const KEEP_MATE_PLIES = 120;
const OPENING_COLOUR = "#A7A39C";
export const HINT_MODE_FOOTERS = {
  off: "Hint mode off: full suggestions.",
  piece: "Hint mode: only the piece to move is lit up.",
  tactic: "Hint mode: only says whether there's a tactic.",
};

function formatEval(scoreCp, mate) {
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
   * ``quick`` (optional) is a QuickEvaluator (lib/quick.js) for move
   * feedback, the eval bar and the game review.
   */
  constructor({ cfg, library, autoPieces, engine, host, quick = null }) {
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
    // Which side the screen shows at the bottom (true = White), from the
    // page or the board's coordinate labels; null when neither tells.
    this._screenBottom = null;
    this._pageBottom = null;
    this._manualTurn = false; // the user turned the board by hand ...
    this._manualTurnSeen = null; // ... while the screen showed this side
    this._turnedByPieces = false;
    this._pollTimer = null;
    this._confirmTimer = null;

    // Move feedback, eval bar, opening name and the game review.
    this.quick = quick;
    this._unsubscribeQuick = quick ? quick.onResult((key, ev) => this._quickEvaluated(key, ev)) : null;
    this._evals = new Map(); // evalKey -> deepest eval seen
    this._record = null; // GameRecord of the game being watched
    this._lastRecord = null;
    this._grades = new Map(); // ply -> grade, for the current record
    this._feedbackPending = [];
    this._feedbackNote = { text: "", color: null };
    this._badge = null;
    this._opening = null;
    this._openingFen = "";
    this._barValue = null;
    this._barRequested = "";
    this.hidden = false; // the panel's window is minimised or hidden
    this.onBattery = false;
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
    const resting = this.hidden && this.cfg.engine.power_saver;
    if (this.cfg.capture.auto_follow && this.hasBoard && !this.engineStopped && this.pageAvailable && !resting) {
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
    this._pageBottom = info.bottom === "white" ? true : info.bottom === "black" ? false : null;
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
        console.error("DoBetter scan failed", error);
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
    const extracted = extractBoard(warped, this._lastExtracted, this.cfg.board.flipped);
    this._lastExtracted = extracted;
    this.classification = this._classify(extracted);
    return extracted;
  }

  static _boardLabels(board) {
    const labels = new Array(64).fill(null);
    for (const sq of board.pieceMap().keys()) labels[indexForSquare(sq)] = board.symbolAt(sq);
    return labels;
  }

  /** A new board area: forget the turns made on the old one. */
  _forgetOrientation() {
    this._screenBottom = null;
    this._pageBottom = null;
    this._manualTurn = false;
    this._manualTurnSeen = null;
    this._turnedByPieces = false;
  }

  /** The user set the side at the bottom by hand (Flip board): no automatic
   * turn undoes it until the screen's bottom changes from ``seen``, the
   * colour it showed then (null = not read yet; the next reading is taken
   * as that). */
  _holdOrientation(seen) {
    this._manualTurn = true;
    this._manualTurnSeen = seen;
    this._turnedByPieces = false;
  }

  /** Which colour the screen shows at the bottom (true = White): from the
   * page itself when it says, else from the board's coordinate labels;
   * null when neither can tell. */
  _readScreenBottom(frame) {
    let bottom = this._pageBottom;
    if (bottom === null) {
      try {
        bottom = readCoordinates(frame);
      } catch {
        bottom = null;
      }
    }
    this._screenBottom = bottom;
    return bottom;
  }

  /** Why the screen shows the board from the other side than the one
   * configured (e.g. playing Black with "White at the bottom" set): "start",
   * "coordinates" or "pieces"; null when it doesn't.
   *
   * The page and the coordinate labels are the surest signs and decide
   * whenever they can be read, either way. Without them the pieces decide,
   * but only once per board, so a position that could be read either way
   * never makes the board flip back and forth. */
  _upsideDownReason(extracted, frame) {
    if (startPositionUpsideDown(extracted.features)) return "start";
    const bottom = this._readScreenBottom(frame);
    if (this._manualTurn) {
      // The user set the side at the bottom by hand: keep their choice until
      // the site itself turns the board round (the screen's bottom changes
      // from what it showed when the user chose).
      if (this._manualTurnSeen === null) {
        this._manualTurnSeen = bottom;
        return null;
      }
      if (bottom === null || bottom === this._manualTurnSeen) return null;
      this._manualTurn = false;
    }
    if (bottom !== null) return bottom === this.cfg.board.flipped ? "coordinates" : null;
    if (this._turnedByPieces) return null;
    let labels = this.classification ? labelGrid(this.classification) : [];
    if (labels.filter((label) => label && PIECE_LABELS.includes(label)).length < 6 && !this.board && this.autoPieces?.available) {
      const result = this._identify(extracted);
      if (result && result.valid) labels = result.labels;
    }
    if (!piecesLookUpsideDown(labels)) return null;
    // A tracked game that itself looks "upside down" (rare, but legal) and
    // still matches the screen must not be turned around.
    if (this.board && piecesLookUpsideDown(Controller._boardLabels(this.board))) return null;
    return "pieces";
  }

  _turnBoardAround(reason) {
    this.cfg.board.flipped = !this.cfg.board.flipped;
    // The player's pieces are at the bottom on every chess site.
    this.cfg.board.user_color = this.cfg.board.flipped ? "black" : "white";
    const bottom = this.cfg.board.flipped ? "Black" : "White";
    this._lastExtracted = null;
    this._lastFrame = null;
    this._labelPrompted = false;
    if (this.board) {
      // The game had ended, so this is a new one (the next puzzle), which
      // starts on the player's move.
      if (!this.board.legalMoves().length) this.cfg.board.side_to_move = this.cfg.board.user_color;
      this._resetGameState();
    }
    this._turnedByPieces = reason === "pieces";
    this._manualTurn = false;
    this._saveConfig();
    const why =
      reason === "start" ? "The starting position shows" : reason === "coordinates" ? "The board's coordinates show" : "The pieces show";
    this._orientationNote = `${why} ${bottom} at the bottom, so the board was turned around and you are now playing ${bottom}.`;
  }

  _processFrame(frame) {
    let extracted = this._readFrame(frame);
    const reason = this._upsideDownReason(extracted, frame);
    if (reason !== null) {
      this._turnBoardAround(reason);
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
      if (libraryRead && libraryRead.error) {
        // Every square was read, but not into a legal position.
        const why = libraryRead.error.replace(/\.$/, "");
        this._setStatus(
          "Check pieces",
          "warn",
          `The board was read, but it isn't a legal position (${why[0].toLowerCase()}${why.slice(1)}). Click Fix pieces to check them.`,
        );
      } else {
        this._setStatus(
          "Needs labelling",
          "warn",
          `${this.classification.unknown} squares are unrecognised. Click Fix pieces to check them.`,
        );
      }
      return;
    }

    if (this._gameIsOver(extracted) && this._nextGame(extracted)) return;

    const previous = this.board;
    const match = matchObservedPosition(previous, this.classification, "home", this.tracker);
    if ((match.conflicts.length || match.resynced) && startsOver(previous, this.classification) && this._nextGame(extracted)) return;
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
      try {
        if (match.resynced) this._archiveRecord();
        else if (moved) this._recordMoves(previous, match.moves);
      } catch (error) {
        console.error("Move feedback failed", error);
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

  /**
   * Whether the tracked game can't go on: it ended on the board, or (after a
   * resignation, say) the screen shows the starting position or more new
   * pieces than a site's promotion picker lays over the board: three, and
   * perhaps its close button.
   */
  _gameIsOver(extracted) {
    const onScreen = extracted.features.filter((feature) => feature.occupied()).length;
    return (
      !this.board.legalMoves().length ||
      onScreen > this.board.pieceMap().size + 4 ||
      startPositionLabels(extracted.features) !== null
    );
  }

  /**
   * Once the tracked game can't go on (see _gameIsOver and startsOver), a
   * screen that plainly shows other pieces holds a new game: the next puzzle,
   * or a rematch. (Compared with the final position only, a screen where most
   * squares still matched, most being empty, kept the finished game and
   * "Checkmate" up.) The new game is read with the player to move: a puzzle
   * starts on the solver's move (if the opponent's opening move is still to
   * come, the next scan catches up), and the starting position is White's.
   * True when this frame was dealt with; false keeps the finished game while
   * the screen shows its last position or can't be read yet.
   */
  _nextGame(extracted) {
    if (!screenConflicts(this.board, this.classification).length) {
      this._conflictStreak = 0;
      return false;
    }
    // A single frame can be a banner or an animation: look once more.
    this._conflictStreak += 1;
    if (this._conflictStreak < 2) {
      clearTimeout(this._confirmTimer);
      this._confirmTimer = setTimeout(() => this._scan("confirm"), 250);
      return true;
    }
    if (startPositionLabels(extracted.features)) {
      this._resetGameState();
      return this._tryStartPosition(extracted);
    }
    const built = this._screenBoard(extracted, this.cfg.board.user_color === "white" ? WHITE : BLACK);
    if (!built) return false;
    const { board, classification, result } = built;
    this._resetGameState();
    this.tracker.notePosition(board);
    this.tracker.apply(board);
    this.board = board;
    this.classification = classification;
    this.cfg.board.side_to_move = colorName(board.turn);
    if (result) this._learnAuto(extracted, result);
    else this._repairLibrary(board, extracted);
    this._saveConfig();
    this._setStatus("Ready", "ok", "New game read from the screen. Analysis is running.");
    this._beginAnalysis();
    return true;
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
    this._archiveRecord();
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
    this._turnedByPieces = false;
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
    // Another game: the last one's castling limits are over.
    if (this.board && startsOver(this.board, this.classification)) this.tracker.reset();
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
    this._archiveRecord();
    this._opening = null;
    this._openingFen = "";
    this._barValue = null;
    this._barRequested = "";
    clearTimeout(this._confirmTimer);
    this.updateOverlay();
  }

  /** Find the board among the page's square elements and start watching it. */
  async autoDetect() {
    if (!this.pageAvailable) {
      this._setStatus("Unavailable", "warn", "DoBetter can't read this page. Open a chess site in this tab.");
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
    this._forgetOrientation();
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
    // Hold the user's choice against the automatic turns until the screen
    // itself changes sides.
    this._holdOrientation(this._screenBottom);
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
    this._archiveRecord();
    this._barValue = null;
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
    this._archiveRecord();
    this._barValue = null;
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
    // The tactic hint compares the best two moves.
    const tactic = o.hint_mode === "tactic";
    if (o.arrows <= 1 && !o.candidates && !tactic) return 1;
    let lines = Math.max(this.cfg.engine.multipv, o.arrows);
    if (o.candidates) lines = Math.max(lines, o.candidates);
    if (tactic) lines = Math.max(lines, 2);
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
      const saving = this._powerSaving();
      if (this.cfg.engine.ponder && saving) {
        this.engine.stop();
        footer = `Waiting for your turn. Power saver: not thinking ahead ${saving}.`;
      } else if (this.cfg.engine.ponder) {
        this.engine.ponder(this.board, this._limits());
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
    this.engine.analyze(this.board, this._limits(), {
      avoidRepetition: this.cfg.engine.avoid_repetition && this._isMyTurn(),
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
    this._storePayload(info);
    this.bestInfo = info;
    this.thinking = true;
    this.analysisPaused = false;
    this.updateOverlay();
    this._touch();
  }

  _engineFinished(result) {
    if (!this.board || this.engineStopped || this._stale(result)) return;
    this._storePayload(result);
    this.thinking = false;
    this.analysisPaused = false;
    this.engineError = "";
    this.bestInfo = result;
    const move = this.bestMove();
    if (move) {
      let detail = this._hinting() ? this.hintText() : this.board.san(move);
      if (!this.scoreHidden()) detail += ` · ${this.scoreText(result)}`;
      if (result.depth) detail += ` · depth ${result.depth}`;
      if (result.avoided_repetition) detail += " · avoids a repetition draw";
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

  // ---------------------------------------------------------------- game record / feedback
  _userColour() {
    return this.cfg.board.user_color === "white" ? WHITE : BLACK;
  }

  _quickReady() {
    return !!this.quick && this.quick.available();
  }

  /** "while the panel is hidden", "on battery", or "" when not saving. */
  _powerSaving() {
    if (!this.cfg.engine.power_saver) return "";
    if (this.hidden) return "while the panel is hidden";
    if (this.onBattery) return "on battery";
    return "";
  }

  /** Keep the deepest evaluation seen for each position. A forced mate, once
   * found, beats any ordinary score: the search that gives the score just has
   * not reached the mate. */
  _storeEval(key, ev) {
    if (!key || !ev) return;
    const old = this._evals.get(key);
    if (old) {
      const oldMate = old.mate !== null && old.mate !== undefined;
      const newMate = ev.mate !== null && ev.mate !== undefined;
      if (oldMate && !newMate) return;
      if (oldMate === newMate && (old.depth || 0) > (ev.depth || 0)) return;
    }
    this._evals.set(key, ev);
    if (this._evals.size > 6000) {
      let drop = 1500;
      for (const stale of this._evals.keys()) {
        this._evals.delete(stale);
        if (--drop <= 0) break;
      }
    }
  }

  /** Remember the main engine's score for the position it searched (any
   * forced mate it finds, and other scores from depth 10). */
  _storePayload(payload) {
    if (!payload) return;
    const depth = payload.depth || 0;
    const mate = payload.mate !== null && payload.mate !== undefined;
    if (!payload.final && depth < 10 && (!mate || depth < 6)) return;
    const fen = String(payload.fen || this.analysisFen || "");
    if (!fen) return;
    const ev = evalFromPayload(payload);
    if (ev) this._storeEval(evalKeyFen(fen), ev);
  }

  /** The stored eval for ``board`` (null if none). */
  evalFor(board) {
    return this._evals.get(evalKey(board)) || null;
  }

  _quickEvaluated(key, ev) {
    this._storeEval(key, ev);
    this._tryFeedback();
    if (this.board && key === evalKey(this.board)) this.updateOverlay();
    this.dispatchEvent(new CustomEvent("evaluated", { detail: { key } }));
  }

  /** Put the game being recorded aside (for Review game) and forget the
   * feedback that belonged to it. */
  _archiveRecord() {
    const record = this._record;
    if (record && record.length >= 2) this._lastRecord = record;
    this._record = null;
    this._grades = new Map();
    this._feedbackPending = [];
    this._clearFeedback();
  }

  _clearFeedback() {
    this._feedbackNote = { text: "", color: null };
    this._badge = null;
  }

  /** Add the moves just seen to the game record and queue them for feedback. */
  _recordMoves(previous, moves) {
    let record = this._record;
    if (!record || record.endKey() !== positionKey(previous)) {
      this._archiveRecord();
      record = this._record = new GameRecord(previous);
    }
    const first = record.length;
    for (const move of moves) {
      if (!record.push(move)) {
        // The move does not continue the recorded game: start again here.
        this._archiveRecord();
        if (this.board) this._record = new GameRecord(this.board);
        return;
      }
    }
    this._clearFeedback();
    const mode = this.cfg.overlay.move_feedback;
    if (mode === "off") {
      this._feedbackPending = [];
      return;
    }
    const mine = this._userColour();
    // Only the newest few moves are worth a badge.
    this._feedbackPending = this._feedbackPending.filter((p) => p >= record.length - 3);
    for (let ply = first; ply < record.length; ply++) {
      const colour = ply % 2 === 0 ? record.start.turn : !record.start.turn;
      if (mode === "both" || colour === mine) this._feedbackPending.push(ply);
    }
    this._tryFeedback();
  }

  /** Grade the moves waiting for feedback whose evaluations are in, and ask
   * the quick evaluator for the ones that are missing. */
  _tryFeedback() {
    const record = this._record;
    if (!record || !this._feedbackPending.length) return;
    const boards = record.boards();
    const last = record.length - 1;
    const waiting = [];
    for (const ply of this._feedbackPending) {
      if (ply > last || this._grades.has(ply)) continue;
      const before = boards[ply];
      const after = boards[ply + 1];
      const evBefore = this._evals.get(evalKey(before));
      if (!evBefore) {
        if (this._quickReady()) {
          this.quick.request(before, QUICK_FEEDBACK);
          waiting.push(ply);
        }
        continue;
      }
      const evPrev = ply > 0 ? this._evals.get(evalKey(boards[ply - 1])) || null : null;
      const grade = gradeMove(before, record.moves[ply], ply, evBefore, this._evals.get(evalKey(after)) || null, evPrev);
      if (!grade) {
        if (this._quickReady()) {
          this.quick.request(after, QUICK_FEEDBACK);
          waiting.push(ply);
        }
        continue;
      }
      this._grades.set(ply, grade);
      if (ply === last) this._showGrade(grade);
    }
    this._feedbackPending = waiting;
  }

  _showGrade(grade) {
    if (this.cfg.overlay.move_feedback === "off") return;
    let square;
    try {
      square = Move.fromUci(grade.move).to;
    } catch {
      return;
    }
    const color = COLOURS[grade.grade] || "#81B64C";
    this._badge = { square, grade: grade.grade, icon: ICONS[grade.grade] || null, symbol: SYMBOLS[grade.grade] || "", color };
    const mine = grade.colour === this._userColour();
    let text = `${mine ? "" : "Opponent: "}${grade.san} · ${grade.label}`;
    if (grade.bad && grade.bestSan) text += ` — ${grade.bestSan} was best`;
    this._feedbackNote = { text, color };
    if (grade.grade === MISTAKE || grade.grade === MISS || grade.grade === BLUNDER) this._playSound(mine ? "mistake" : "opponent_mistake");
    this.updateOverlay();
    this._touch();
  }

  /** The latest move grade, for the panel (null if none). */
  lastGrade() {
    if (!this._record || !this._record.length) return null;
    return this._grades.get(this._record.length - 1) || null;
  }

  _updateOpening() {
    const board = this.board;
    if (!board) {
      this._opening = null;
      this._openingFen = "";
      return;
    }
    const fen = board.boardFen();
    if (fen === this._openingFen) return;
    this._openingFen = fen;
    if (fen === STARTING_BOARD_FEN) {
      this._opening = null;
      return;
    }
    const hit = OPENINGS.lookup(board);
    if (hit) this._opening = hit;
  }

  /** "B90 Sicilian Defense: Najdorf Variation", or "" when unknown. */
  openingText() {
    this._updateOpening();
    return this._opening ? `${this._opening.eco} ${this._opening.name}` : "";
  }

  _overlayNote() {
    const { text, color } = this._feedbackNote;
    if (text) return { text, color };
    if (this.cfg.overlay.show_opening && this._opening) return { text: `${this._opening.eco} ${this._opening.name}`, color: OPENING_COLOUR };
    return null;
  }

  /** A forced mate known for ``board``: found by a search of it, or found
   * earlier in the game and still standing after the moves since (see
   * carryMate). Null when there is none. */
  _mateKnown(board) {
    const own = this._evals.get(evalKey(board));
    if (own && own.mate !== null && own.mate !== undefined) return own;
    const record = this._record;
    if (!record || !record.length || record.endKey() !== positionKey(board)) return null;
    let kept = null;
    for (const [before, move] of record.tail(KEEP_MATE_PLIES)) {
      const ev = this._evals.get(evalKey(before)) || null;
      kept = carryMate(before, move, ev) || carryMate(before, move, kept);
    }
    return kept;
  }

  /** { white: White's winning chance, text } for the eval bar, or null. */
  _barReading() {
    const board = this.board;
    if (!board) return null;
    const done = finalWinPercent(board);
    if (done !== null) return { white: done, text: done >= 100 ? "1-0" : done <= 0 ? "0-1" : "½" };
    const key = evalKey(board);
    const info = this.bestInfo || {};
    let cp = null;
    let mate = null;
    let found = false;
    if (
      evalKeyFen(info.fen || this.analysisFen || "") === key &&
      (info.depth || 0) >= 6 &&
      (info.score_cp !== null && info.score_cp !== undefined || info.mate !== null && info.mate !== undefined)
    ) {
      cp = info.score_cp ?? null;
      mate = info.mate ?? null;
      found = true;
    } else {
      const ev = this._evals.get(key);
      if (ev) {
        cp = ev.cp;
        mate = ev.mate;
        found = true;
      }
    }
    if (mate === null || mate === undefined) {
      // A new search shows ordinary scores until it reaches a mate that was
      // already found: keep showing the mate meanwhile.
      const known = this._mateKnown(board);
      if (known) {
        cp = null;
        mate = known.mate;
        found = true;
      }
    }
    if (!found) {
      if (!this.thinking && !this.hidden && this._barRequested !== key && this._quickReady()) {
        this._barRequested = key;
        this.quick.request(board, QUICK_FEEDBACK);
      }
      return null;
    }
    let text;
    if (mate !== null && mate !== undefined) text = `M${Math.abs(Math.trunc(mate))}`;
    else if (cp !== null && cp !== undefined) text = (Math.abs(Math.trunc(cp)) / 100).toFixed(1);
    else return null;
    return { white: winPercent(cp, mate), text };
  }

  /** Eval bar, move badge and the opening / move-grade line. */
  _extras(model) {
    this._updateOpening();
    const showBar = !!(this.cfg.overlay.eval_bar && this.board && !this.engineStopped);
    if (showBar) {
      const reading = this._barReading();
      if (reading) this._barValue = reading;
    }
    if (showBar && this._barValue && !this.scoreHidden()) model.evalBar = { ...this._barValue };
    else model.evalBar = showBar ? { white: null, text: "" } : null;
    model.badge = this.cfg.overlay.move_feedback !== "off" && this._badge ? { ...this._badge } : null;
    model.note = this._overlayNote();
  }

  _hinting() {
    return (this.cfg.overlay.hint_mode === "piece" || this.cfg.overlay.hint_mode === "tactic") && this._isMyTurn();
  }

  scoreHidden() {
    return this._hinting() && !this.cfg.overlay.hint_score;
  }

  /** The score of an engine line (always White's) as the user sees it: + is good for them. */
  scoreText({ score_cp: cp, mate }) {
    const side = this._userColour() === WHITE ? 1 : -1;
    return formatEval(cp === null || cp === undefined ? cp : cp * side, mate === null || mate === undefined ? mate : mate * side);
  }

  /** What hint mode says about the finished search instead of its move. */
  hintText() {
    const move = this.bestMove();
    if (!move) return "";
    if (this.cfg.overlay.hint_mode === "piece") return `Move your ${PIECE_NAMES[codeType(this.board.pieceAt(move.from))]}`;
    return this._tacticHint(this.bestInfo);
  }

  /** A nudge that says whether the position has a tactic, not the move. */
  _tacticHint(info) {
    const board = this.board;
    const sign = board.turn === WHITE ? 1 : -1;
    const lines = (info.lines && info.lines.length ? info.lines : [info]).filter((line) => line.best_move);
    const value = (line) => {
      if (line.mate !== null && line.mate !== undefined) {
        const m = Math.trunc(line.mate) * sign;
        return m > 0 ? 100000 - m : -100000 - m;
      }
      return line.score_cp === null || line.score_cp === undefined ? 0 : Math.trunc(line.score_cp) * sign;
    };
    if (!lines.length) return "Find the best move";
    const mate = lines[0].mate;
    if (mate !== null && mate !== undefined && mate * sign > 0) {
      const n = Math.abs(Math.trunc(mate));
      return n === 1 ? "There's mate in one" : `Mate in ${n}: look for forcing moves`;
    }
    if (board.legalMoves().length === 1) return "Only one legal move";
    if (lines.length < 2) return "Find the best move";
    const best = value(lines[0]);
    const second = value(lines[1]);
    if (best - second >= 150) return best >= -50 ? "There's a tactic here: one move stands out" : "Careful: only one move holds";
    return "No tactic: play a solid move";
  }

  /** Off -> highlight the piece -> say whether there's a tactic -> off. */
  cycleHintMode() {
    const o = this.cfg.overlay;
    const before = this._searchLines();
    const modes = ["off", "piece", "tactic"];
    const at = modes.indexOf(o.hint_mode);
    o.hint_mode = at >= 0 ? modes[(at + 1) % modes.length] : "piece";
    this._saveConfig();
    this.footer = HINT_MODE_FOOTERS[o.hint_mode] || "";
    if (this.board && this._searchLines() !== before) this._beginAnalysis();
    else this.updateOverlay();
    this._touch();
  }

  /** The record to review: the game being watched, or the last one. */
  reviewRecord() {
    if (this._record && this._record.length >= 1) return this._record;
    return this._lastRecord && this._lastRecord.length ? this._lastRecord : null;
  }

  /** Grades already worked out for ``record`` (only for the live game). */
  knownGrades(record) {
    return record === this._record ? new Map(this._grades) : new Map();
  }

  /** The panel changed ``path`` in the settings. */
  settingChanged(path) {
    this._barRequested = "";
    if (path === "overlay.move_feedback" && this.cfg.overlay.move_feedback === "off") {
      this._feedbackPending = [];
      this._clearFeedback();
    }
    if (path === "overlay.eval_bar") this._barValue = null;
  }

  /** The panel's window was minimised or shown again. With the power saver
   * on, nothing is read or pondered while nobody can see the board. */
  setHidden(hidden) {
    hidden = !!hidden;
    if (hidden === this.hidden) return;
    this.hidden = hidden;
    this._updateTimers();
    if (hidden) {
      if (this.cfg.engine.power_saver && this.board && this.analysisPaused) this._beginAnalysis();
      this._touch();
      return;
    }
    if (this.cfg.capture.auto_follow && this.hasBoard && !this.engineStopped && this.pageAvailable) this._scan("force");
    else if (this.board && this.analysisPaused) this._beginAnalysis();
    this._touch();
  }

  setOnBattery(onBattery) {
    onBattery = !!onBattery;
    if (onBattery === this.onBattery) return;
    this.onBattery = onBattery;
    if (this.cfg.engine.power_saver && this.board && this.analysisPaused && !this.hidden) this._beginAnalysis();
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
      hint: null,
      hintMode: o.hint_mode,
      evalBar: null,
      badge: null,
      note: null,
    };
    this._extras(model);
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
      message("THINKING", "Thinking…", progress, this._hinting() ? [] : this._candidateMoves(info, [], o.candidates));
      return model;
    }
    const move = this.bestMove();
    if (!move) {
      message("NO MOVE", "No legal move found");
      return model;
    }
    let score = info;
    if (info.mate === null || info.mate === undefined) {
      const known = this._mateKnown(board);
      if (known) {
        const losing = known.mate * (board.turn === WHITE ? 1 : -1) < 0;
        if (losing || known.best === move.uci()) score = { mate: known.mate };
      }
    }
    const value = this.scoreText(score);
    const meta = `${this._engineMeta(info)}   ${rightsText}`;
    if (this._hinting()) {
      if (o.hint_mode === "piece") model.hint = { square: move.from };
      const shown = this.scoreHidden() ? "" : value;
      model.hud = { label: "HINT", headline: this.hintText(), eval: shown, meta, muted: false, hint: true, alternatives: [] };
      model.key = `${board.epd()}|hint-${o.hint_mode}`;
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
        eval: this.scoreText(line),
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
      eval: value,
      meta,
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
    this._unsubscribeQuick?.();
    this.quick?.terminate();
    this.engine.terminate();
  }
}

/** Groups for the labelling dialog: [indices per group, centroids]. */
function clusterGroups(extracted, threshold) {
  return clusterOccupied(extracted.features, threshold);
}
