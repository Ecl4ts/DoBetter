// Stockfish (WASM, in a Web Worker) over UCI: analysis with MultiPV, and
// thinking ahead on the opponent's turn. Port of the Stockfish half of
// chess_helper/engine.py.

import { Board, Move } from "./chess.js";

// The full engine has Stockfish's big network (~99 MB); lite is the small one.
export const ENGINE_NAMES = { full: "Stockfish 19", lite: "Stockfish 19 lite" };
export const ENGINE_NAME = ENGINE_NAMES.lite;
const START_TIMEOUT_MS = 20000;
const PONDER_REPLIES = 3; // opponent replies prepared, best first
const EMIT_INTERVAL_MS = 90;

/** Parse one UCI "info" line. Scores are converted to White's point of view. */
export function parseInfo(line, whiteToMove, engineName = ENGINE_NAME) {
  const t = line.trim().split(/\s+/);
  if (t[0] !== "info") return null;
  const out = { multipv: 1, depth: 0, seldepth: 0, nodes: 0, pv: [], scoreCp: null, mate: null, bound: false };
  for (let i = 1; i < t.length; i++) {
    switch (t[i]) {
      case "depth":
        out.depth = Number(t[++i]);
        break;
      case "seldepth":
        out.seldepth = Number(t[++i]);
        break;
      case "multipv":
        out.multipv = Number(t[++i]);
        break;
      case "nodes":
        out.nodes = Number(t[++i]);
        break;
      case "score": {
        const kind = t[++i];
        const value = Number(t[++i]);
        if (kind === "cp") out.scoreCp = whiteToMove ? value : -value;
        else if (kind === "mate") out.mate = whiteToMove ? value : -value;
        if (t[i + 1] === "lowerbound" || t[i + 1] === "upperbound") {
          out.bound = true;
          i += 1;
        }
        break;
      }
      case "pv":
        out.pv = t.slice(i + 1);
        i = t.length;
        break;
      case "string":
        return null;
      default:
        break;
    }
  }
  if (!out.pv.length || out.bound) return null;
  return {
    multipv: out.multipv,
    best_move: out.pv[0],
    score_cp: out.mate !== null ? null : out.scoreCp,
    mate: out.mate,
    depth: out.depth,
    seldepth: out.seldepth || out.depth,
    nodes: out.nodes,
    pv: out.pv,
    engine: engineName,
    final: false,
  };
}

function payload(lines, fen) {
  const keys = [...lines.keys()].sort((a, b) => a - b);
  if (!keys.length) return null;
  const ordered = keys.map((k) => lines.get(k));
  return { ...ordered[0], lines: ordered, final: false, fen };
}

const positionKey = (board) => board.epd();
const limitsKey = (cfg) => `${cfg.depth}/${cfg.movetimeMs}`;

// A line this close to 0.00 whose moves come back to an earlier position is a
// repetition draw; playing on is preferred unless it costs about a pawn.
export const REPETITION_DRAW_CP = 10;
export const REPETITION_MARGIN_CP = 100;

/** A Board to search: a copy of the one given (keeping its moves) or one set up from a FEN. */
function toBoard(position) {
  return typeof position === "string" ? new Board(position) : position.copy();
}

/** Keys of the positions since the last capture or pawn move, oldest first, ending with ``board``. */
export function historyKeys(board) {
  const keys = [positionKey(board)];
  const back = board.copy();
  while (back.stack.length && back.halfmove > 0) {
    back.pop();
    keys.push(positionKey(back));
  }
  return keys.reverse();
}

/**
 * The UCI "position" command for ``board``, with the moves since the last
 * capture, pawn move or lost castling right, so Stockfish knows which
 * positions have already occurred and counts repetitions.
 */
export function uciPosition(board) {
  const root = board.copy();
  const moves = [];
  while (root.stack.length && root.halfmove > 0) {
    if (root.stack[root.stack.length - 1].castling !== root.castling) break;
    moves.push(root.pop().uci());
  }
  if (!moves.length) return `position fen ${board.fen()}`;
  moves.reverse();
  // Only send the moves if replaying them really gives this position.
  const replay = root.copy({ stack: false });
  for (const uci of moves) replay.push(Move.fromUci(uci));
  if (replay.epd() !== board.epd()) return `position fen ${board.fen()}`;
  return `position fen ${root.fen()} moves ${moves.join(" ")}`;
}

/** The line's score for the side to move, in centipawns (mates as ±100000). */
function moverScore(line, turn) {
  const sign = turn ? 1 : -1;
  if (line.mate !== null && line.mate !== undefined) return sign * (line.mate > 0 ? 100000 : -100000);
  return sign * (line.score_cp ?? 0);
}

/**
 * Whether ``line`` is a repetition draw: scored about level, and its moves come
 * back to a position already seen in the game or earlier in the line.
 */
export function drawnByRepetition(board, line) {
  if (!line || (line.mate !== null && line.mate !== undefined) || line.score_cp === null || line.score_cp === undefined) {
    return false;
  }
  if (Math.abs(line.score_cp) > REPETITION_DRAW_CP) return false;
  const replay = board.copy({ stack: false });
  const seen = new Set(historyKeys(board));
  for (const uci of line.pv || []) {
    let move;
    try {
      move = Move.fromUci(uci);
    } catch {
      return false;
    }
    if (!replay.isLegal(move)) return false;
    replay.push(move);
    const key = positionKey(replay);
    if (seen.has(key)) return true;
    seen.add(key);
  }
  return false;
}

/**
 * ``createWorker()`` returns an object with ``postMessage(text)``,
 * ``terminate()`` and an assignable ``onmessage`` (receiving { data: line })
 * and ``onerror``: a Web Worker running stockfish.js, or a test double.
 *
 * Options: ``name`` (shown with the results), ``startTimeoutMs`` (the big
 * engine needs longer to compile) and ``fallback`` ({ createWorker, name }),
 * an engine to switch to for good if this one fails to start.
 */
export class Engine {
  constructor(createWorker, { name = ENGINE_NAME, startTimeoutMs = START_TIMEOUT_MS, fallback = null } = {}) {
    this.createWorker = createWorker;
    this.name = name;
    this.startTimeoutMs = startTimeoutMs;
    this.fallback = fallback;
    this.worker = null;
    this.ready = null;
    this.listeners = [];
    this.gen = 0;
    this.current = null; // the search the engine is running: { done: Promise }
    this.queue = Promise.resolve();
    this.ponderCache = new Map();
    this.lastPv = { fen: "", pv: [] };
    this.hashMb = 64;
  }

  _start() {
    if (this.ready) return this.ready;
    this.ready = (async () => {
      try {
        this._spawn();
        await this._handshake();
      } catch (error) {
        if (!this.fallback) throw error;
        console.warn(`${this.name} could not start (${error.message}); using ${this.fallback.name}.`);
        this._terminateWorker();
        ({ createWorker: this.createWorker, name: this.name } = this.fallback);
        this.fallback = null;
        this.startTimeoutMs = START_TIMEOUT_MS;
        this._spawn();
        await this._handshake();
      }
    })();
    this.ready.catch(() => {
      this._kill();
    });
    return this.ready;
  }

  _spawn() {
    this.worker = this.createWorker();
    this.worker.onmessage = (event) => {
      const text = typeof event === "string" ? event : event.data;
      for (const line of String(text).split("\n")) {
        if (!line) continue;
        for (const listener of [...this.listeners]) listener(line);
      }
    };
    this.worker.onerror = (event) => {
      const message = event && event.message ? event.message : "Stockfish could not start";
      for (const listener of [...this.listeners]) listener(`__error__ ${message}`);
    };
  }

  async _handshake() {
    await this._command("uci", (line) => line === "uciok", this.startTimeoutMs);
    this._send(`setoption name Hash value ${this.hashMb}`);
    await this._command("isready", (line) => line === "readyok", this.startTimeoutMs);
  }

  _terminateWorker() {
    try {
      this.worker?.terminate();
    } catch {
      // already gone
    }
    this.worker = null;
  }

  _kill() {
    this._terminateWorker();
    this.ready = null;
    this.current = null;
  }

  _send(text) {
    this.worker.postMessage(text);
  }

  _command(text, until, timeoutMs = 20000) {
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this._off(listener);
        reject(new Error(`Stockfish did not answer "${text}"`));
      }, timeoutMs);
      const listener = (line) => {
        if (line.startsWith("__error__")) {
          clearTimeout(timer);
          this._off(listener);
          reject(new Error(line.slice(10)));
        } else if (until(line)) {
          clearTimeout(timer);
          this._off(listener);
          resolve(line);
        }
      };
      this.listeners.push(listener);
      this._send(text);
    });
  }

  _off(listener) {
    this.listeners = this.listeners.filter((l) => l !== listener);
  }

  /**
   * Run one search and collect its lines. Resolves after "bestmove".
   * ``searchMoves`` limits the search to those moves.
   */
  _search(board, cfg, multipv, onLines, searchMoves = null) {
    const whiteToMove = board.turn;
    const lines = new Map();
    let stopped = false;
    const done = new Promise((resolve, reject) => {
      const listener = (line) => {
        if (line.startsWith("__error__")) {
          this._off(listener);
          reject(new Error(line.slice(10)));
          return;
        }
        if (line.startsWith("info ")) {
          const info = parseInfo(line, whiteToMove, this.name);
          if (info) {
            lines.set(info.multipv, info);
            onLines?.(lines);
          }
        } else if (line.startsWith("bestmove")) {
          this._off(listener);
          resolve({ lines, complete: !stopped });
        }
      };
      this.listeners.push(listener);
    });
    this._send(`setoption name MultiPV value ${multipv}`);
    this._send(uciPosition(board));
    let go = `go depth ${Math.max(1, cfg.depth)} movetime ${Math.max(100, cfg.movetimeMs)}`;
    if (searchMoves?.length) go += ` searchmoves ${searchMoves.map((m) => m.uci()).join(" ")}`;
    this._send(go);
    const search = {
      done,
      stop: () => {
        if (!stopped) {
          stopped = true;
          this._send("stop");
        }
      },
    };
    this.current = search;
    done.finally(() => {
      if (this.current === search) this.current = null;
    });
    return search;
  }

  /** Stop whatever runs now; later jobs start once the engine is idle. */
  stop() {
    this.gen += 1;
    this.current?.stop();
  }

  _enqueue(job) {
    const gen = ++this.gen;
    this.current?.stop();
    const run = this.queue.then(async () => {
      if (gen !== this.gen) return;
      await this._start();
      if (gen !== this.gen) return;
      await job(gen);
    });
    this.queue = run.catch(() => {});
    return run;
  }

  /**
   * Analyse ``position``: a Board (its moves since the last capture or pawn
   * move are sent too, so repetitions count) or a FEN. ``cfg``: { depth,
   * movetimeMs, multipv }. Callbacks get payloads shaped like the desktop
   * app's (best_move, score_cp, mate, depth, nodes, pv, lines, final, fen).
   * With ``avoidRepetition``, a best move that draws by repetition is swapped
   * for one that plays on, unless that is clearly worse.
   */
  analyze(position, cfg, { onInfo, onDone, onError, avoidRepetition = false } = {}) {
    return this._enqueue(async (gen) => {
      const board = toBoard(position);
      const fen = board.fen();
      const multipv = Math.max(1, Math.min(cfg.multipv, board.legalMoves().length || 1));
      const hit = this._takePondered(board, cfg, multipv);
      let lines = null;
      let pondered = false;
      if (hit) {
        const p = payload(hit.lines, fen);
        if (p && hit.complete) {
          lines = hit.lines;
          pondered = true;
        } else if (p) onInfo?.({ ...p, pondered: true });
      }
      let lastEmit = 0;
      try {
        if (!lines) {
          const search = this._search(board, cfg, multipv, (found) => {
            const now = Date.now();
            if (gen === this.gen && now - lastEmit >= EMIT_INTERVAL_MS) {
              lastEmit = now;
              const p = payload(found, fen);
              if (p) onInfo?.(p);
            }
          });
          ({ lines } = await search.done);
          if (gen !== this.gen) return;
        }
        let avoided = false;
        if (avoidRepetition) {
          const other = await this._playOn(gen, board, cfg, multipv, lines);
          if (gen !== this.gen) return;
          if (other) {
            lines = other;
            avoided = true;
          }
        }
        const p = payload(lines, fen);
        if (!p) throw new Error("Stockfish returned no analysis");
        this.lastPv = { fen, pv: [...(p.pv || [])] };
        const result = { ...p, final: true };
        if (pondered) result.pondered = true;
        if (avoided) result.avoided_repetition = true;
        onDone?.(result);
      } catch (error) {
        this._kill();
        if (gen === this.gen) onError?.(error.message || String(error));
      }
    });
  }

  /**
   * If the best line is a repetition draw, look for a move that plays on.
   * Returns lines led by that move (the draw kept as the last line), or null
   * when there is none or it is more than REPETITION_MARGIN_CP worse.
   */
  async _playOn(gen, board, cfg, multipv, lines) {
    const best = lines.get(1);
    if (!best || !drawnByRepetition(board, best)) return null;
    let drawing;
    try {
      drawing = Move.fromUci(best.best_move);
    } catch {
      return null;
    }
    const seen = new Set(historyKeys(board));
    const others = board.legalMoves().filter((move) => {
      if (move.equals(drawing)) return false;
      const child = board.copy({ stack: false });
      child.push(move);
      return !seen.has(positionKey(child));
    });
    if (!others.length) return null;
    const count = Math.max(1, Math.min(multipv, others.length));
    const { lines: found, complete } = await this._search(board, cfg, count, null, others).done;
    if (gen !== this.gen || !complete || !found.size) return null;
    const keys = [...found.keys()].sort((a, b) => a - b);
    const top = found.get(keys[0]);
    if (drawnByRepetition(board, top)) return null; // that one is a repetition draw as well
    if (moverScore(top, board.turn) < -REPETITION_MARGIN_CP) return null; // clearly worse than the draw
    let ordered = keys.map((k) => found.get(k));
    // Still list the draw, last, so it is not a surprise.
    if (multipv > 1) ordered = [...ordered.slice(0, multipv - 1), best];
    return new Map(ordered.map((line, i) => [i + 1, { ...line, multipv: i + 1 }]));
  }

  _takePondered(board, cfg, multipv) {
    const hit = this.ponderCache.get(positionKey(board));
    this.ponderCache.clear();
    if (!hit || hit.lines.size < multipv) return null;
    const lines = new Map([...hit.lines].filter(([k]) => k <= multipv));
    return { lines, complete: hit.complete && hit.limits === limitsKey(cfg) };
  }

  _predictedReply(board) {
    const { fen, pv } = this.lastPv;
    if (!fen || pv.length < 2) return null;
    try {
      const before = new Board(fen);
      before.push(Move.fromUci(pv[0]));
      if (positionKey(before) !== positionKey(board)) return null;
      const reply = Move.fromUci(pv[1]);
      return board.isLegal(reply) ? reply : null;
    } catch {
      return null;
    }
  }

  /** While the opponent thinks, prepare answers to their likeliest replies. */
  ponder(position, cfg) {
    return this._enqueue(async (gen) => {
      const board = toBoard(position);
      if (board.isGameOver({ claimDraw: true })) return;
      this.ponderCache.clear();
      try {
        const replies = [];
        const hint = this._predictedReply(board);
        if (hint) replies.push(hint);
        let asked = false;
        let index = 0;
        while (index < PONDER_REPLIES && gen === this.gen) {
          if (index >= replies.length) {
            if (asked) break;
            asked = true;
            const count = Math.max(1, Math.min(PONDER_REPLIES, board.legalMoves().length));
            const quick = { depth: Math.min(12, Math.max(1, cfg.depth)), movetimeMs: 400 };
            const { lines } = await this._search(board, quick, count).done;
            for (const k of [...lines.keys()].sort((a, b) => a - b)) {
              const move = Move.fromUci(lines.get(k).best_move);
              if (!replies.some((m) => m.equals(move))) replies.push(move);
            }
            continue;
          }
          const child = board.copy();
          child.push(replies[index]);
          index += 1;
          if (child.isGameOver({ claimDraw: true })) continue;
          const multipv = Math.max(1, Math.min(cfg.multipv, child.legalMoves().length || 1));
          const { lines, complete } = await this._search(child, cfg, multipv).done;
          if (lines.size) {
            this.ponderCache.set(positionKey(child), {
              lines,
              complete: complete && gen === this.gen,
              limits: limitsKey(cfg),
            });
          }
        }
      } catch {
        this._kill();
      }
    });
  }

  terminate() {
    this.gen += 1;
    this._kill();
  }
}
