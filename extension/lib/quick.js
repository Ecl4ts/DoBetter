// Short background searches for move feedback, the eval bar and the game
// review. They run on a second, small Stockfish so the main analysis is never
// interrupted. Port of chess_helper/quick_eval.py.

import { evalFromPayload, evalKey, finalWinPercent } from "./review.js";

// Lower runs first.
export const FEEDBACK = 0;
export const REVIEW = 1;

const LIMITS = {
  [FEEDBACK]: { depth: 14, movetimeMs: 300 },
  [REVIEW]: { depth: 15, movetimeMs: 350 },
};

/** The stored eval for a finished game (no search needed). */
export function finishedEval(board) {
  const done = finalWinPercent(board);
  if (done === null) return null;
  let cp = 0;
  let mate = null;
  if (done === 100) [cp, mate] = [null, 1];
  else if (done === 0) [cp, mate] = [null, -1];
  return { cp, mate, best: null, depth: 99, lines: [] };
}

/**
 * ``createEngine()`` returns an Engine (lib/engine.js); it is made on the
 * first request. Results go to every ``onResult(key, ev, priority)``
 * listener, one search at a time, the most urgent first.
 */
export class QuickEvaluator {
  constructor(createEngine) {
    this._createEngine = createEngine;
    this._engine = null;
    this._queue = new Map(); // evalKey -> { board, priority }
    this._current = null; // { key, priority }
    this._running = false;
    this._broken = false;
    this._disposed = false;
    this._listeners = new Set();
  }

  available() {
    return !!this._createEngine && !this._broken && !this._disposed;
  }

  onResult(listener) {
    this._listeners.add(listener);
    return () => this._listeners.delete(listener);
  }

  /** Queue ``board``; asking again for a queued position only raises it. */
  request(board, priority = FEEDBACK) {
    if (!this.available()) return false;
    const key = evalKey(board);
    if (this._current && this._current.key === key) return true;
    const queued = this._queue.get(key);
    if (queued) {
      queued.priority = Math.min(queued.priority, priority);
      return true;
    }
    this._queue.set(key, { board: board.copy({ stack: false }), priority });
    this._pump();
    return true;
  }

  /** Searches still to come at ``priority`` (any when omitted). */
  pending(priority) {
    let count = 0;
    for (const job of this._queue.values()) if (priority === undefined || job.priority === priority) count += 1;
    if (this._current && (priority === undefined || this._current.priority === priority)) count += 1;
    return count;
  }

  /** Drop the queued searches at ``priority`` (all when omitted). */
  clear(priority) {
    for (const [key, job] of [...this._queue]) {
      if (priority === undefined || job.priority === priority) this._queue.delete(key);
    }
  }

  terminate() {
    this._disposed = true;
    this._queue.clear();
    try {
      this._engine?.terminate();
    } catch {
      // already gone
    }
    this._engine = null;
  }

  _emit(key, ev, priority) {
    for (const listener of [...this._listeners]) {
      try {
        listener(key, ev, priority);
      } catch (error) {
        console.error(error);
      }
    }
  }

  _next() {
    let pick = null;
    for (const [key, job] of this._queue) {
      if (!pick || job.priority < pick.job.priority) pick = { key, job };
    }
    if (pick) this._queue.delete(pick.key);
    return pick;
  }

  async _pump() {
    if (this._running) return;
    this._running = true;
    try {
      let pick;
      while (this.available() && (pick = this._next())) {
        this._current = { key: pick.key, priority: pick.job.priority };
        const ev = await this._evaluate(pick.job.board, pick.job.priority);
        this._current = null;
        if (ev && !this._disposed) this._emit(pick.key, ev, pick.job.priority);
      }
    } finally {
      this._current = null;
      this._running = false;
    }
  }

  async _evaluate(board, priority) {
    const done = finishedEval(board);
    if (done) return done;
    if (!this._engine) {
      try {
        this._engine = this._createEngine();
      } catch (error) {
        this._fail(error);
        return null;
      }
    }
    const limits = LIMITS[priority] || LIMITS[FEEDBACK];
    let result = null;
    let failed = null;
    try {
      await this._engine.analyze(
        board,
        { depth: limits.depth, movetimeMs: limits.movetimeMs, multipv: 2 }, // two lines: Great needs the second best
        {
          onDone: (payload) => {
            result = payload;
          },
          onError: (message) => {
            failed = message;
          },
        },
      );
    } catch (error) {
      failed = error?.message || String(error);
    }
    if (failed) {
      this._fail(failed);
      return null;
    }
    return evalFromPayload(result);
  }

  _fail(error) {
    console.warn(`The background engine stopped: ${error?.message || error}`);
    this._broken = true;
    this._queue.clear();
  }
}
