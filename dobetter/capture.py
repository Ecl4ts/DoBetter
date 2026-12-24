from __future__ import annotations

import threading
from typing import Optional

import cv2
import mss
import numpy as np

try:
    # mss copies the screen with CAPTUREBLT, which also pulls in every
    # layered window: Windows has to sync them and can flicker the mouse
    # cursor on each grab, and grabs occasionally took ~90 ms instead of
    # ~10 ms. DoBetter's overlay is excluded from capture anyway, and a plain
    # copy gives the same pixels.
    from mss.windows import gdi as _mss_gdi

    if hasattr(_mss_gdi, "CAPTUREBLT"):
        _mss_gdi.CAPTUREBLT = 0
except Exception:
    pass


class ScreenCapture:
    """Small wrapper around mss. All coordinates are physical screen pixels.

    Region grabs reuse one mss instance per thread (its device contexts are
    thread-bound) instead of opening a new one every poll.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._local = threading.local()

    def _instance(self):
        sct = getattr(self._local, "sct", None)
        if sct is None:
            sct = mss.MSS()
            self._local.sct = sct
        return sct

    def _drop_instance(self) -> None:
        sct = getattr(self._local, "sct", None)
        self._local.sct = None
        if sct is not None:
            try:
                sct.close()
            except Exception:
                pass

    def grab(self, rect: tuple[int, int, int, int] | list[int]) -> np.ndarray:
        x, y, w, h = (int(v) for v in rect)
        region = {"left": x, "top": y, "width": max(1, w), "height": max(1, h)}
        with self._lock:
            try:
                raw = np.asarray(self._instance().grab(region))
            except Exception:
                # Display changes can invalidate the handles: retry once fresh.
                self._drop_instance()
                raw = np.asarray(self._instance().grab(region))
        rgb = raw[:, :, :3][:, :, ::-1].copy()
        return rgb

    def close(self) -> None:
        with self._lock:
            self._drop_instance()

    def grab_full(self) -> tuple[np.ndarray, tuple[int, int]]:
        with self._lock:
            with mss.MSS() as sct:
                monitor = sct.monitors[0]
                raw = np.asarray(sct.grab(monitor))
        rgb = raw[:, :, :3][:, :, ::-1].copy()
        return rgb, (int(monitor["left"]), int(monitor["top"]))


def change_percent(a: Optional[np.ndarray], b: np.ndarray, pixel_threshold: int = 18) -> float:
    """Percentage of pixels that changed noticeably between two board images."""
    if a is None or a.shape != b.shape:
        return 100.0
    # Every second pixel in each direction is plenty to notice a moving
    # piece, and keeps this cheap enough to run every few frames.
    diff = cv2.absdiff(
        np.ascontiguousarray(a[::2, ::2, :3]),
        np.ascontiguousarray(b[::2, ::2, :3]),
    ).max(axis=2)
    return float(np.count_nonzero(diff > pixel_threshold) * 100.0 / diff.size)

