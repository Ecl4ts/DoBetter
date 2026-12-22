"""Which colour a chess site shows at the bottom, read from the board's
coordinate labels.

Most sites print the files (a-h) along the bottom row and the ranks (1-8)
down one side, small, in a corner of each square and in the colour of the
other kind of square. Their shapes give the orientation away without
recognising a single piece, which matters in endgames where the pieces have
wandered and no longer show whose side is whose:

* b, d, f and h rise above a, c, e and g, and g alone hangs below the line;
* "1" is the narrowest digit.

The reader works on the screen image of the board (before any turning) and
answers only when the labels agree clearly; boards without coordinates, or
with coordinates outside the board, give ``None``. In each corner it takes
the mark nearest the corner itself, so a piece standing on a labelled square
doesn't change the label's shape, and it lets one letter that is still off
(half hidden) pass, but no more: a wrong answer would turn the board against
the user, while no answer only leaves the pieces to decide.
"""

from __future__ import annotations

from typing import Optional

import cv2
import numpy as np

BOX_W, BOX_H = 0.36, 0.40  # the corner box searched, as a fraction of a square
MAX_GLYPH = 0.32  # a label is smaller than this fraction of a square
MIN_BOARD = 160  # below this many pixels the labels are too small to read


def _square_colours(img: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Median colour of the light and dark squares, sampled near the top
    middle of each square where neither labels nor most pieces reach."""
    h, w = img.shape[:2]
    sh, sw = h / 8.0, w / 8.0
    light, dark = [], []
    for r in range(8):
        for c in range(8):
            y0 = int(r * sh + sh * 0.03)
            y1 = int(r * sh + sh * 0.10) + 1
            x0 = int(c * sw + sw * 0.38)
            x1 = int(c * sw + sw * 0.62) + 1
            patch = img[y0:y1, x0:x1, :3].reshape(-1, 3).astype(np.float32)
            (light if (r + c) % 2 == 0 else dark).append(np.median(patch, axis=0))
    return np.median(np.array(light), axis=0), np.median(np.array(dark), axis=0)


def _median(values: list) -> float:
    return float(np.median(np.array(values, dtype=np.float32)))


class _Reader:
    def __init__(self, img: np.ndarray, light: np.ndarray, dark: np.ndarray) -> None:
        self.img = img
        self.h, self.w = img.shape[:2]
        self.sh, self.sw = self.h / 8.0, self.w / 8.0
        self.light = light.astype(np.float32)
        self.axis = (dark - light).astype(np.float32)
        self.span2 = float(self.axis @ self.axis)
        self.min_area = max(3, int(0.0003 * self.sh * self.sw))
        self.merge_gap = max(1, int(round(0.02 * min(self.sh, self.sw))))

    def glyph(self, r: int, c: int, corner: str) -> Optional[dict]:
        """The label in one corner of square (r, c) on screen, if any: the
        mark nearest that corner of the square, so the edges of a piece
        reaching into the corner are never mistaken for part of it."""
        sh, sw = self.sh, self.sw
        right, low = corner[1] == "R", corner[0] == "B"
        x0 = c * sw + (sw * (1 - BOX_W) if right else 0)
        y0 = r * sh + (sh * (1 - BOX_H) if low else 0)
        x0i, y0i = max(0, int(round(x0))), max(0, int(round(y0)))
        x1i = min(self.w, int(round(x0 + sw * BOX_W)))
        y1i = min(self.h, int(round(y0 + sh * BOX_H)))
        if x1i - x0i < 3 or y1i - y0i < 3:
            return None
        rel = self.img[y0i:y1i, x0i:x1i, :3].astype(np.float32) - self.light
        # Position along the light -> dark colour axis (0 = light, 1 = dark)
        # and distance from that axis, in units of the axis length.
        t = rel @ self.axis / self.span2
        perp = np.sqrt(np.maximum((rel * rel).sum(axis=2) - t * t * self.span2, 0.0) / self.span2)
        if (r + c) % 2 == 0:  # a light square carries a dark label
            mask = (t > 0.55) & (t < 1.8)
        else:  # a dark square carries a light label
            mask = (t > -0.8) & (t < 0.45)
        mask &= perp < 0.3
        bh, bw = mask.shape
        n, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
        parts = []
        for i in range(1, n):
            x, y, cw, ch, area = (int(v) for v in stats[i])
            if cw >= 0.7 * bw or ch >= 0.7 * bh:
                continue  # a grid line or border, not a glyph
            inner_x = (x <= 0) if right else (x + cw >= bw)
            inner_y = (y <= 0) if low else (y + ch >= bh)
            if inner_x or inner_y:
                continue  # reaches in from the middle of the square: a piece
            parts.append([x, y, x + cw - 1, y + ch - 1, area])
        seeds = [p for p in parts if p[4] >= self.min_area]
        if not seeds:
            return None

        def corner_gap(p: list) -> float:
            dx = (bw - 1 - p[2]) if right else p[0]
            dy = (bh - 1 - p[3]) if low else p[1]
            return float(np.hypot(dx, dy))

        seed = min(seeds, key=lambda p: (corner_gap(p), -p[4]))
        box = list(seed[:4])
        ink = seed[4]
        rest = [p for p in parts if p is not seed]
        grown = True
        while grown:  # pieces of the same glyph split by anti-aliasing
            grown = False
            for p in list(rest):
                dx = max(0, p[0] - box[2] - 1, box[0] - p[2] - 1)
                dy = max(0, p[1] - box[3] - 1, box[1] - p[3] - 1)
                if dx <= self.merge_gap and dy <= self.merge_gap:
                    box = [min(box[0], p[0]), min(box[1], p[1]), max(box[2], p[2]), max(box[3], p[3])]
                    ink += p[4]
                    rest.remove(p)
                    grown = True
        width, height = box[2] - box[0] + 1, box[3] - box[1] + 1
        if height < 3 or height > MAX_GLYPH * sh or width > MAX_GLYPH * sw:
            return None
        return {"ink": int(ink), "top": box[1], "bottom": box[3], "width": width, "height": height}


def _letters_fit(known: dict, tall: tuple, g_col: int) -> bool:
    """Whether the file letters read left to right fit one orientation: the
    tall letters (b, d, f, h) reach clearly higher than the short ones (a, c,
    e), all stand on one line, and g doesn't sit above it. One letter may be
    off (half hidden by a piece); the rest must fit."""
    tall_g = [known[c] for c in tall if c in known]
    short_g = [known[c] for c in known if c not in tall and c != g_col]
    if len(tall_g) < 2 or len(short_g) < 2:
        return False
    size = _median([g["height"] for g in tall_g + short_g])
    tol = max(1.0, 0.12 * size)
    high = _median([g["top"] for g in tall_g])
    low = _median([g["top"] for g in short_g])
    if low - high < max(1.5, 0.15 * size):
        return False
    mid = (high + low) / 2
    base = _median([g["bottom"] for g in tall_g + short_g])
    off = sum(g["top"] >= mid or abs(g["bottom"] - base) > tol for g in tall_g)
    off += sum(g["top"] <= mid or abs(g["bottom"] - base) > tol for g in short_g)
    if g_col in known and known[g_col]["bottom"] < base - tol:
        off += 1
    return off <= 1 and len(tall_g) + len(short_g) - off >= 5


def _files_verdict(glyphs: list) -> int:
    """+1 when the file letters run a ... h (White at the bottom), -1 for
    h ... a (Black), 0 when they don't clearly fit one or the other."""
    known = {c: g for c, g in enumerate(glyphs) if g}
    if len(known) < 6:
        return 0
    white = _letters_fit(known, (1, 3, 5, 7), 6)
    black = _letters_fit(known, (0, 2, 4, 6), 1)
    return 1 if white and not black else -1 if black and not white else 0


def _ranks_verdict(glyphs: list) -> int:
    """+1 when "1" is at the bottom (White at the bottom), -1 when it is at
    the top, 0 when the digits don't say. "1" is the narrowest digit."""
    known = [g for g in glyphs if g]
    if len(known) < 6:
        return 0
    size = _median([g["height"] for g in known])
    digits = [(g["width"], r) for r, g in enumerate(glyphs) if g and abs(g["height"] - size) <= max(1.0, 0.2 * size)]
    if len(digits) < 6:
        return 0  # not one column of same-sized digits
    digits.sort()
    (narrow, row), second = digits[0], digits[1][0]
    others = [w for w, _ in digits[1:]]
    if narrow > 0.7 * second or max(others) > 1.6 * min(others):
        return 0
    return 1 if row == 7 else -1 if row == 0 else 0


def _agree(verdicts: list) -> int:
    """The verdict all readings that have one share, 0 when they conflict."""
    found = {v for v in verdicts if v}
    return found.pop() if len(found) == 1 else 0


def coordinate_votes(img: np.ndarray) -> int:
    """Evidence from the coordinate labels: positive for White at the bottom
    of the screen, negative for Black, 0 when there is nothing to read or
    the labels disagree. The file letters count 2 and decide; the rank
    digits count 1 and only confirm them (or, disagreeing, cancel them)."""
    if img is None or img.ndim != 3 or img.shape[2] < 3:
        return 0
    h, w = img.shape[:2]
    if min(h, w) < MIN_BOARD or abs(h - w) > 0.08 * max(h, w):
        return 0
    light, dark = _square_colours(img)
    reader = _Reader(img, light, dark)
    if reader.span2 < 40.0**2:
        return 0  # the squares are too alike to tell a label from its square
    files = _agree([_files_verdict([reader.glyph(7, c, corner) for c in range(8)]) for corner in ("BL", "BR")])
    ranks = _agree(
        [
            _ranks_verdict([reader.glyph(r, col, corner) for r in range(8)])
            for col, corners in ((0, ("TL", "BL")), (7, ("TR", "BR")))
            for corner in corners
        ]
    )
    if files and ranks and files != ranks:
        return 0
    return 2 * files + ranks


def read_coordinates(img: np.ndarray) -> Optional[bool]:
    """True when the labels show White at the bottom of the screen, False for
    Black, None when they can't be read (no labels, or unclear)."""
    votes = coordinate_votes(img)
    if votes >= 2:
        return True
    if votes <= -2:
        return False
    return None
