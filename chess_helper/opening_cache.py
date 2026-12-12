"""Stockfish answers remembered for opening positions.

The first moves of a game repeat from game to game, so searching them again
each time wastes the wait and the CPU. After a full search of an opening
position its lines are stored here (in opening_cache.json in the settings
folder), and the next time that position is on the board the answer is shown
at once without starting Stockfish.

An entry stands in for a search only if it was at least as thorough as the
current settings would make it: it reached the depth limit, or it was stopped
by a think time at least as long as the current one. It must also have as many
lines as the overlay needs. Otherwise the position is searched again and the
new result replaces the old.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Iterable, Optional

import chess

from .config import appdata_dir

log = logging.getLogger(__name__)

FILE_NAME = "opening_cache.json"
FORMAT = 1
# A position counts as an opening while at most six pieces have been taken.
OPENING_MIN_PIECES = 26
MAX_ENTRIES = 12_000  # about 4 MB on disk; least recently used go first
PV_PLIES = 10  # enough for the overlay and for guessing the reply
SAVE_EVERY_S = 20.0

_LINE_KEYS = ("best_move", "score_cp", "mate", "depth", "seldepth", "nodes", "pv")


def is_opening(board: chess.Board) -> bool:
    return chess.popcount(board.occupied) >= OPENING_MIN_PIECES


def position_key(board: chess.Board) -> str:
    # Pieces, side to move, castling and en passant; not the move clocks.
    return board.epd()


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _clean_line(line: dict) -> Optional[dict]:
    """A stored line with only known keys and sane types, or None."""
    if not isinstance(line, dict):
        return None
    pv = line.get("pv")
    if not isinstance(pv, list) or not pv or not all(isinstance(m, str) for m in pv):
        return None
    best = line.get("best_move") or pv[0]
    if not isinstance(best, str):
        return None
    cp = line.get("score_cp")
    mate = line.get("mate")
    return {
        "best_move": best,
        "score_cp": cp if isinstance(cp, int) and not isinstance(cp, bool) else None,
        "mate": mate if isinstance(mate, int) and not isinstance(mate, bool) else None,
        "depth": _int(line.get("depth")),
        "seldepth": _int(line.get("seldepth"), _int(line.get("depth"))),
        "nodes": _int(line.get("nodes")),
        "pv": [str(m) for m in pv[:PV_PLIES]],
    }


def _clean_entry(entry: Any) -> Optional[dict]:
    if not isinstance(entry, dict):
        return None
    lines = [_clean_line(line) for line in entry.get("lines") or []]
    if not lines or any(line is None for line in lines):
        return None
    return {
        "lines": lines,
        "depth": _int(entry.get("depth"), lines[0]["depth"]),
        "depth_limit": _int(entry.get("depth_limit")),
        "movetime_ms": _int(entry.get("movetime_ms")),
        "engine": str(entry.get("engine") or "Stockfish")[:60],
    }


class OpeningCache:
    """Thread-safe store of remembered opening analyses."""

    def __init__(self, path: Optional[Path] = None, max_entries: int = MAX_ENTRIES) -> None:
        self._path = path
        self._max = max(1, int(max_entries))
        self._lock = threading.RLock()
        self._entries: Optional["OrderedDict[str, dict]"] = None
        self._dirty = False
        self._last_save = 0.0

    @property
    def path(self) -> Path:
        # Resolved late: the settings folder may move at start-up.
        return self._path or appdata_dir() / FILE_NAME

    # ---- loading and saving ---------------------------------------------
    def _load(self) -> "OrderedDict[str, dict]":
        if self._entries is not None:
            return self._entries
        entries: "OrderedDict[str, dict]" = OrderedDict()
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and data.get("format") == FORMAT:
                for key, raw in (data.get("entries") or {}).items():
                    entry = _clean_entry(raw)
                    if isinstance(key, str) and entry is not None:
                        entries[key] = entry
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            log.warning("Could not read the opening cache: %s", exc)
        while len(entries) > self._max:
            entries.popitem(last=False)
        self._entries = entries
        self._last_save = time.monotonic()
        return entries

    def preload(self) -> None:
        """Read the file now (call off the GUI thread) so the first lookup is instant."""
        with self._lock:
            self._load()

    def save(self) -> None:
        with self._lock:
            if not self._dirty or self._entries is None:
                return
            data = {"format": FORMAT, "entries": dict(self._entries)}
            path = self.path
            tmp = path.with_name(path.name + ".tmp")
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, separators=(",", ":"))
                os.replace(tmp, path)
                self._dirty = False
            except OSError as exc:
                log.warning("Could not save the opening cache: %s", exc)
                try:
                    tmp.unlink()
                except OSError:
                    pass
            self._last_save = time.monotonic()

    def save_if_due(self) -> None:
        with self._lock:
            if self._dirty and time.monotonic() - self._last_save >= SAVE_EVERY_S:
                self.save()

    # ---- use ----------------------------------------------------------------
    def __len__(self) -> int:
        with self._lock:
            return len(self._load())

    def lookup(self, board: chess.Board, depth: int, movetime_ms: int, multipv: int) -> Optional[list[dict]]:
        """Lines for ``board`` if a remembered search can stand in for one with these limits."""
        if not is_opening(board):
            return None
        with self._lock:
            entries = self._load()
            key = position_key(board)
            entry = entries.get(key)
            if entry is None or len(entry["lines"]) < max(1, multipv):
                return None
            reached = entry["depth"]
            stopped_by_time = reached < entry["depth_limit"]
            if not (reached >= depth or (stopped_by_time and entry["movetime_ms"] >= movetime_ms)):
                return None
            lines = [dict(line, pv=list(line["pv"])) for line in entry["lines"][: max(1, multipv)]]
            engine = entry["engine"]
            entries.move_to_end(key)
        for line in lines:
            try:
                if chess.Move.from_uci(line["best_move"]) not in board.legal_moves:
                    return None
            except ValueError:
                return None
            line["engine"] = engine
        return lines

    def store(
        self,
        board: chess.Board,
        lines: Iterable[dict],
        depth_limit: int,
        movetime_ms: int,
        engine: str = "Stockfish",
    ) -> bool:
        """Remember a finished search of ``board``. Returns whether it was kept."""
        if not is_opening(board):
            return False
        entry = _clean_entry(
            {
                "lines": list(lines),
                "depth_limit": depth_limit,
                "movetime_ms": movetime_ms,
                "engine": engine,
            }
        )
        if entry is None:
            return False
        with self._lock:
            entries = self._load()
            key = position_key(board)
            entries[key] = entry
            entries.move_to_end(key)
            while len(entries) > self._max:
                entries.popitem(last=False)
            self._dirty = True
        return True

    def clear(self) -> None:
        with self._lock:
            self._entries = OrderedDict()
            self._dirty = False
            for path in (self.path, self.path.with_name(self.path.name + ".tmp")):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    log.warning("Could not delete %s: %s", path, exc)


_shared: Optional[OpeningCache] = None
_shared_lock = threading.Lock()


def shared() -> OpeningCache:
    """The app's one cache (the engine writes it, Settings shows and clears it)."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = OpeningCache()
        return _shared
