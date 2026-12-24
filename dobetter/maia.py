"""Maia: which moves a person of a certain rating would most likely play.

Maia is a set of small Lc0 networks trained on millions of people's games. It
does not search for the best move, so its answers are predictions and never
suggestions: DoBetter uses it for the opponent's next move and, in the game
review, for the moves already played.
"""
from __future__ import annotations

import logging
import queue
import re
import threading
from typing import Optional

import chess
import chess.engine
from PySide6.QtCore import QObject, Signal

from . import lc0
from .engine import _popen_args
from .position import game_over

log = logging.getLogger(__name__)

# "e7e5  (322 ) N:       0 (+ 0) (P: 36.65%) (WL: …": one line per legal move.
_POLICY = re.compile(r"^([a-h][1-8][a-h][1-8][qrbn]?)\s.*?\(P:\s*([\d.]+)%\)")
_IDLE_SECONDS = 60.0


def parse_policy(text: str) -> Optional[tuple[str, float]]:
    """(move, percent) from one line of Lc0's move statistics."""
    found = _POLICY.match(text)
    return (found.group(1), float(found.group(2))) if found else None


class MaiaPredictor(QObject):
    """Answers prediction requests in order on a worker thread.

    The process is Maia's own, separate from the engine that suggests moves.
    It runs on the processor: these networks are so small that it is quicker
    than the graphics card, which stays free for Lc0 and the game.
    """

    # A position's FEN, the rating asked for, and [(move, percent), …] with
    # the likeliest first.
    predicted = Signal(str, int, list)
    failed = Signal(str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._jobs: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._batch = 0
        self._thread: Optional[threading.Thread] = None
        self._engine: Optional[chess.engine.SimpleEngine] = None
        self._path = ""
        self._rating = 0
        self._closed = False

    def predict(self, board: chess.Board, rating: int) -> None:
        """Queue ``board`` (with its moves: Maia looks at the last few)."""
        if self._closed or game_over(board):
            return
        self._jobs.put((self._batch, board.copy(), rating))
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="maia", daemon=True)
                self._thread.start()

    def clear(self) -> None:
        """Forget what is still queued."""
        self._batch += 1

    def shutdown(self, timeout: float = 2.0) -> None:
        self._closed = True
        self._jobs.put(None)
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        self._close()

    # ---- worker ----------------------------------------------------------
    def _run(self) -> None:
        while not self._closed:
            try:
                job = self._jobs.get(timeout=_IDLE_SECONDS)
            except queue.Empty:
                self._close()  # nothing asked for a while: let the process go
                continue
            if job is None:
                break
            batch, board, rating = job
            if batch != self._batch:
                continue
            try:
                moves = self._ask(board, rating)
            except Exception as exc:
                text = lc0.problem(self._engine) or str(exc) or type(exc).__name__
                log.warning("Maia failed: %s", text)
                self._close()
                if not self._closed and batch == self._batch:
                    # The rest of the batch would fail the same way.
                    self.clear()
                    self.failed.emit(text)
                continue
            if moves and not self._closed and batch == self._batch:
                self.predicted.emit(board.fen(), rating, moves)
        self._close()

    def _close(self) -> None:
        engine, self._engine = self._engine, None
        self._rating = 0
        if engine is not None:
            try:
                engine.close()
            except Exception:
                pass

    def _ensure_engine(self, rating: int) -> chess.engine.SimpleEngine:
        path = lc0.find_lc0()
        network = lc0.MAIA[rating]
        if not path or not lc0.has_network(network):
            raise RuntimeError("Maia is not installed.")
        if self._engine is not None and (path, rating) != (self._path, self._rating):
            self._close()  # a running Lc0 keeps the network it started with
        if self._engine is None:
            self._engine = lc0.start(path, timeout=30.0, **_popen_args())
            self._path, self._rating = path, rating
            self._engine.configure(
                {
                    "WeightsFile": str(lc0.network_path(network)),
                    "Backend": "onnx-cpu",
                    "VerboseMoveStats": True,
                    # Leaves the network's percentages as they are.
                    "PolicyTemperature": 1.0,
                }
            )
        return self._engine

    def _ask(self, board: chess.Board, rating: int) -> list[tuple[str, float]]:
        engine = self._ensure_engine(rating)
        moves: dict[str, float] = {}
        # One node: the network's own opinion, with no searching on top.
        with engine.analysis(board, chess.engine.Limit(nodes=1)) as analysis:
            for info in analysis:
                entry = parse_policy(str(info.get("string", "")))
                if entry is not None:
                    moves[entry[0]] = entry[1]
        return sorted(moves.items(), key=lambda item: item[1], reverse=True)
