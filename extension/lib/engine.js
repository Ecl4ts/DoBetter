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

  /** Run one search and collect its lines. Resolves after "bestmove". */
  _search(board, cfg, multipv, onLines) {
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
    this._send(`position fen ${board.fen()}`);
    this._send(`go depth ${Math.max(1, cfg.depth)} movetime ${Math.max(100, cfg.movetimeMs)}`);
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
   * Analyse ``fen``. ``cfg``: { depth, movetimeMs, multipv }. Callbacks get
   * payloads shaped like the desktop app's (best_move, score_cp, mate, depth,
   * nodes, pv, lines, final, fen).
   */
  analyze(fen, cfg, { onInfo, onDone, onError } = {}) {
    return this._enqueue(async (gen) => {
      const board = new Board(fen);
      const multipv = Math.max(1, Math.min(cfg.multipv, board.legalMoves().length || 1));
      const hit = this._takePondered(board, cfg, multipv);
      if (hit) {
        const p = payload(hit.lines, fen);
        if (p && hit.complete) {
          this.lastPv = { fen, pv: [...(p.pv || [])] };
          onDone?.({ ...p, final: true, pondered: true });
          return;
        }
        if (p) onInfo?.({ ...p, pondered: true });
      }
      let lastEmit = 0;
      try {
        const search = this._search(board, cfg, multipv, (lines) => {
          const now = Date.now();
          if (gen === this.gen && now - lastEmit >= EMIT_INTERVAL_MS) {
            lastEmit = now;
            const p = payload(lines, fen);
            if (p) onInfo?.(p);
          }
        });
        const { lines } = await search.done;
        if (gen !== this.gen) return;
        const p = payload(lines, fen);
        if (!p) throw new Error("Stockfish returned no analysis");
        this.lastPv = { fen, pv: [...(p.pv || [])] };
        onDone?.({ ...p, final: true });
      } catch (error) {
        this._kill();
        if (gen === this.gen) onError?.(error.message || String(error));
      }
    });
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
  ponder(fen, cfg) {
    return this._enqueue(async (gen) => {
      const board = new Board(fen);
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
          const child = board.copy({ stack: false });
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
