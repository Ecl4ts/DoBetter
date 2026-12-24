"""How long each engine takes to finish a search depth on this computer.

After every search that ran to its limits, the time at which each depth was
finished is recorded (the last few dozen per depth, in engine_speed.json in the
settings folder). Settings uses this to mark the recommended depth for a think
time, and the recommended think time for a depth. A depth with too few samples
is estimated from the nearest depth that has them, or from a typical curve
before any search has run.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from pathlib import Path
from typing import Mapping, Optional, Sequence

from .config import appdata_dir

log = logging.getLogger(__name__)

FILE_NAME = "engine_speed.json"
FORMAT = 1
SAMPLES = 32  # kept per depth, newest last
MIN_SAMPLES = 3
# The recommendation should hold for most positions, not just a typical one.
PERCENTILE = 0.75
SAVE_EVERY_S = 30.0

# (depth, seconds to finish it, growth per extra ply) for a typical PC.
FALLBACK = {
    "stockfish": (20, 0.75, 1.46),
    "builtin": (4, 1.5, 5.0),
}
MAX_DEPTH = {"stockfish": 30, "builtin": 8}


def _percentile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    pos = (len(ordered) - 1) * q
    low = math.floor(pos)
    high = math.ceil(pos)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


class SpeedModel:
    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = path
        self._lock = threading.RLock()
        # kind -> {"threads": int, "depths": {depth: [seconds, ...]}}
        self._data: Optional[dict] = None
        self._dirty = False
        self._last_save = 0.0

    @property
    def path(self) -> Path:
        return self._path or appdata_dir() / FILE_NAME

    # ---- storage --------------------------------------------------------
    def _load(self) -> dict:
        if self._data is not None:
            return self._data
        data: dict = {}
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict) and raw.get("format") == FORMAT:
                for kind in FALLBACK:
                    item = raw.get(kind)
                    if not isinstance(item, dict):
                        continue
                    depths: dict[int, list[float]] = {}
                    for key, values in (item.get("depths") or {}).items():
                        try:
                            depth = int(key)
                        except (TypeError, ValueError):
                            continue
                        if not isinstance(values, list):
                            continue
                        clean = [
                            float(v)
                            for v in values
                            if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 3600
                        ]
                        if 1 <= depth <= MAX_DEPTH[kind] and clean:
                            depths[depth] = clean[-SAMPLES:]
                    threads = item.get("threads")
                    data[kind] = {
                        "threads": threads if isinstance(threads, int) and not isinstance(threads, bool) else 0,
                        "depths": depths,
                    }
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            log.warning("Could not read the engine speed file: %s", exc)
        self._data = data
        self._last_save = time.monotonic()
        return data

    def preload(self) -> None:
        with self._lock:
            self._load()

    def save(self) -> None:
        with self._lock:
            if not self._dirty or self._data is None:
                return
            out: dict = {"format": FORMAT}
            for kind, item in self._data.items():
                out[kind] = {
                    "threads": item["threads"],
                    "depths": {str(d): [round(v, 4) for v in vs] for d, vs in sorted(item["depths"].items())},
                }
            path = self.path
            tmp = path.with_name(path.name + ".tmp")
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(out, fh, separators=(",", ":"))
                os.replace(tmp, path)
                self._dirty = False
            except OSError as exc:
                log.warning("Could not save the engine speed file: %s", exc)
            self._last_save = time.monotonic()

    def save_if_due(self) -> None:
        with self._lock:
            if self._dirty and time.monotonic() - self._last_save >= SAVE_EVERY_S:
                self.save()

    # ---- learning -------------------------------------------------------
    def record(self, kind: str, depth_times: Mapping[int, float], threads: int = 0) -> None:
        """Add one finished search: ``depth_times`` maps depth -> seconds to finish it."""
        if kind not in FALLBACK or not depth_times:
            return
        with self._lock:
            data = self._load()
            item = data.get(kind)
            if item is None or (threads and item["threads"] != threads):
                # Another thread count runs at another speed: start over.
                item = {"threads": int(threads), "depths": {}}
                data[kind] = item
            for depth, seconds in depth_times.items():
                depth = int(depth)
                if not 1 <= depth <= MAX_DEPTH[kind] or not 0 <= seconds < 3600:
                    continue
                values = item["depths"].setdefault(depth, [])
                values.append(float(seconds))
                del values[:-SAMPLES]
            self._dirty = True

    # ---- estimates ------------------------------------------------------
    def curve(self, kind: str) -> list[float]:
        """Seconds to finish each depth: index 0 is depth 1. Never decreasing."""
        top = MAX_DEPTH[kind]
        base_depth, base_seconds, growth = FALLBACK[kind]
        with self._lock:
            item = self._load().get(kind) or {"depths": {}}
            known = {
                d: _percentile(vs, PERCENTILE)
                for d, vs in item["depths"].items()
                if len(vs) >= MIN_SAMPLES
            }
        # Very shallow depths finish in a millisecond or two and say little
        # about this computer; anchor on the deeper ones where possible.
        anchors = {d: s for d, s in known.items() if s >= 0.005} or known
        times: list[float] = []
        for depth in range(1, top + 1):
            if depth in known:
                seconds = known[depth]
            elif anchors:
                nearest = min(anchors, key=lambda d: (abs(d - depth), -d))
                seconds = anchors[nearest] * growth ** (depth - nearest)
            else:
                seconds = base_seconds * growth ** (depth - base_depth)
            times.append(seconds)
        for i in range(1, len(times)):
            times[i] = max(times[i], times[i - 1])
        return times

    def recommended_time_ms(self, kind: str, depth: int, steps: Sequence[int]) -> int:
        """The shortest think time in ``steps`` that usually lets the search finish ``depth``."""
        curve = self.curve(kind)
        depth = max(1, min(len(curve), int(depth)))
        needed = curve[depth - 1] * 1000.0
        for step in sorted(steps):
            if step >= needed:
                return step
        return max(steps)

    def recommended_depth(self, kind: str, time_ms: int, lowest: int = 1, highest: Optional[int] = None) -> int:
        """The deepest depth that usually finishes within ``time_ms``."""
        curve = self.curve(kind)
        highest = min(len(curve), highest or len(curve))
        best = lowest
        for depth in range(lowest, highest + 1):
            if curve[depth - 1] * 1000.0 <= time_ms:
                best = depth
        return best


_shared: Optional[SpeedModel] = None
_shared_lock = threading.Lock()


def shared() -> SpeedModel:
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = SpeedModel()
        return _shared
