"""A second, small Stockfish for quick evaluations in the background.

Move feedback and the game review need a score for positions the main
engine never searched (the opponent's side when it only thinks on your turn,
or a whole game after it ended). Those go to this worker: one thread, its own
Stockfish process at below-normal priority with one or two threads and a
small hash, so it does not get in the way of the main search.

Results come back through the ``evaluated`` signal as stored evals (see
``review.eval_from_payload``), keyed by ``review.eval_key``.
"""

from __future__ import annotations

import heapq
import itertools
import logging
import threading
from typing import Optional

import chess
import chess.engine
from PySide6.QtCore import QObject, Signal

from .engine import _popen_args, find_stockfish, syzygy_folder
from .review import eval_key, final_win_percent

log = logging.getLogger(__name__)

# Priorities: lower runs first.
FEEDBACK = 0
REVIEW = 1


class QuickEvaluator(QObject):
    evaluated = Signal(str, dict)  # review.eval_key, eval
    idle = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._lock = threading.Condition()
        self._queue: list = []
        self._queued: dict[str, int] = {}  # epd -> priority
        self._counter = itertools.count()
        self._thread: Optional[threading.Thread] = None
        self._closed = False
        self._path_hint = ""
        self._syzygy = "<empty>"
        self._restart = False
        self._engine: Optional[chess.engine.SimpleEngine] = None
        self._engine_path = ""
        self._busy = False
        self._available: Optional[bool] = None

    # ---- API (GUI thread) ------------------------------------------------
    def set_path_hint(self, hint: str) -> None:
        hint = hint or ""
        if hint != self._path_hint:
            self._available = None
        self._path_hint = hint

    def set_syzygy(self, path: str) -> None:
        """Tablebase folder; takes effect the next time the engine starts."""
        folder = syzygy_folder(path)
        if folder != self._syzygy:
            self._syzygy = folder
            self._restart = True

    def available(self) -> bool:
        """Whether Stockfish can be found (cached; the path setting resets it)."""
        if self._available is None:
            self._available = bool(find_stockfish(self._path_hint))
        return self._available

    def request(
        self,
        board: chess.Board,
        priority: int = FEEDBACK,
        depth: int = 14,
        seconds: float = 0.3,
    ) -> None:
        """Evaluate ``board`` (its move stack is kept, so repetitions count)."""
        if self._closed:
            return
        epd = eval_key(board)
        with self._lock:
            known = self._queued.get(epd)
            if known is not None and known <= priority:
                return
            self._queued[epd] = priority
            heapq.heappush(
                self._queue, (priority, next(self._counter), epd, board.copy(), int(depth), float(seconds))
            )
            self._lock.notify()
        self._ensure_thread()

    def pending(self, priority: Optional[int] = None) -> int:
        with self._lock:
            if priority is None:
                return len(self._queued)
            return sum(1 for p in self._queued.values() if p == priority)

    def busy(self) -> bool:
        with self._lock:
            return self._busy or bool(self._queued)

    def clear(self, priority: Optional[int] = None) -> None:
        """Drop queued jobs (of one priority, or all)."""
        with self._lock:
            if priority is None:
                self._queued.clear()
            else:
                for epd in [e for e, p in self._queued.items() if p == priority]:
                    del self._queued[epd]

    def shutdown(self, timeout: float = 2.0) -> None:
        self._closed = True
        with self._lock:
            self._queued.clear()
            self._queue.clear()
            self._lock.notify_all()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout)
        self._close_engine()

    # ---- worker ----------------------------------------------------------
    def _ensure_thread(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="quick-eval", daemon=True)
        self._thread.start()

    def _next_job(self):
        with self._lock:
            while not self._closed:
                while self._queue:
                    priority, _, epd, board, depth, seconds = heapq.heappop(self._queue)
                    if self._queued.get(epd) != priority:
                        continue  # cleared, or queued again with another priority
                    del self._queued[epd]
                    self._busy = True
                    return epd, board, depth, seconds
                self._busy = False
                if not self._lock.wait(timeout=30.0):
                    # Nothing to do for a while: let the process go.
                    self._close_engine()
            return None

    def _run(self) -> None:
        while True:
            job = self._next_job()
            if job is None:
                break
            epd, board, depth, seconds = job
            result = self._evaluate(board, depth, seconds)
            if result is not None and not self._closed:
                self.evaluated.emit(epd, result)
            with self._lock:
                if not self._queued:
                    self._busy = False
                    done = True
                else:
                    done = False
            if done and not self._closed:
                self.idle.emit()
        self._close_engine()

    def _close_engine(self) -> None:
        engine, self._engine = self._engine, None
        self._engine_path = ""
        if engine is not None:
            try:
                engine.quit()
            except Exception:
                try:
                    engine.close()
                except Exception:
                    pass

    def _ensure_engine(self) -> Optional[chess.engine.SimpleEngine]:
        path = find_stockfish(self._path_hint)
        if not path:
            return None
        if self._engine is not None and (self._engine_path != path or self._restart):
            self._close_engine()
        self._restart = False
        if self._engine is None:
            engine = chess.engine.SimpleEngine.popen_uci(path, timeout=15.0, **_popen_args())
            options = {}
            if "Threads" in engine.options:
                options["Threads"] = 2
            if "Hash" in engine.options:
                options["Hash"] = 32
            if "SyzygyPath" in engine.options and self._syzygy != "<empty>":
                options["SyzygyPath"] = self._syzygy
            if options:
                engine.configure(options)
            self._engine = engine
            self._engine_path = path
        return self._engine

    def _evaluate(self, board: chess.Board, depth: int, seconds: float) -> Optional[dict]:
        done = final_win_percent(board)
        if done is not None:
            mate = None
            cp = 0
            if done == 100.0:
                cp, mate = None, 1
            elif done == 0.0:
                cp, mate = None, -1
            return {"cp": cp, "mate": mate, "best": None, "depth": 99, "lines": []}
        try:
            engine = self._ensure_engine()
            if engine is None:
                return None
            # Two lines: the gap to the second-best move is what tells a
            # "Great" (only) move from an ordinary best one.
            infos = engine.analyse(board, chess.engine.Limit(depth=depth, time=seconds), multipv=2)
        except Exception as exc:
            log.info("Quick evaluation failed: %s", exc)
            self._close_engine()
            return None
        if isinstance(infos, dict):
            infos = [infos]
        lines = []
        for info in infos or ():
            score = info.get("score")
            pv = info.get("pv") or []
            if score is None or not pv:
                continue
            white = score.white()
            cp = None if white.is_mate() else white.score()
            mate = white.mate() if white.is_mate() else None
            lines.append((pv[0].uci(), cp, mate))
        if not infos or infos[0].get("score") is None:
            return None
        white = infos[0]["score"].white()
        cp = None if white.is_mate() else white.score()
        mate = white.mate() if white.is_mate() else None
        best = lines[0][0] if lines else None
        pv = [m.uci() for m in (infos[0].get("pv") or ())][:60]
        return {
            "cp": cp,
            "mate": mate,
            "best": best,
            "depth": int(infos[0].get("depth", 0) or 0),
            "lines": lines,
            "pv": pv,
        }
