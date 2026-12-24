"""Automatic chess-piece identification.

The app learns the piece set from the opening position when possible. For a
mid-game start, or a theme that has never been seen, this module uses a small
convolutional classifier trained on synthetically rendered piece artwork. It
predicts all occupied squares at once, enforces the basic rules of a chess
position, and returns per-square labels. Everything runs locally; no network
access is needed after installation.

The model is intentionally small (a few hundred kilobytes) and its forward pass
is implemented with NumPy so packaging the app does not pull in a deep-learning
runtime.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from .config import resource_path
from .vision import (
    CellClassification,
    CellFeature,
    Classification,
    ExtractedBoard,
    PIECE_LABELS,
    cluster_occupied,
)

INPUT_SIZE = 40
N_CLASSES = 12
MODEL_PATH = "assets/piece_model.npz"
CONFIDENT_CELL = 0.70
CONFIDENT_BOARD = 0.58

# Indices in PIECE_LABELS.
_WHITE_KING = 5
_BLACK_KING = 11
_PAWN_INDICES = (0, 6)
_KING_INDICES = (5, 11)


@dataclass
class AutoResult:
    labels: list[Optional[str]]
    probabilities: np.ndarray  # (occupied, 12)
    confidence: float
    occupied: int
    valid: bool = True
    note: str = ""
    row_indices: list[int] = field(default_factory=list)

    @property
    def unknown(self) -> int:
        return sum(1 for label in self.labels if label == "?")

    def probability_for(self, index: int) -> Optional[np.ndarray]:
        try:
            row = self.row_indices.index(index)
        except ValueError:
            return None
        if row < len(self.probabilities):
            return self.probabilities[row]
        return None


def _soft_support(diff: np.ndarray) -> np.ndarray:
    return np.clip((diff - 0.035) / 0.09, 0.0, 1.0)


def cell_channels(cell_rgb: np.ndarray, size: int = INPUT_SIZE) -> tuple[np.ndarray, np.ndarray]:
    """Convert one square crop into network channels and scalar features.

    The representation is deliberately background-relative: the square's border
    supplies the board colour, so the same piece looks similar on a light or
    dark square and on any board theme.
    """
    cell = np.ascontiguousarray(cell_rgb[:, :, :3])
    h, w = cell.shape[:2]

    # Estimate the board colour from the four corners. Chess pieces are centred
    # and rarely cover a corner, whereas a tall piece can reach the middle of an
    # edge and poison a border sample.
    corner = max(3, int(min(h, w) * 0.12))
    patches = [
        cell[:corner, :corner, :],
        cell[:corner, -corner:, :],
        cell[-corner:, :corner, :],
        cell[-corner:, -corner:, :],
    ]
    frame = np.concatenate([p.reshape(-1, 3) for p in patches], axis=0).astype(np.float32)
    bg = np.median(frame, axis=0)
    bg_gray = float(0.2126 * bg[0] + 0.7152 * bg[1] + 0.0722 * bg[2]) / 255.0

    margin = max(1, int(min(h, w) * 0.045))
    if h - 2 * margin < 8 or w - 2 * margin < 8:
        margin = max(0, min(h, w) // 20)
    crop = cell[margin : h - margin, margin : w - margin]
    if crop.size == 0:
        crop = cell
    ch, cw = crop.shape[:2]

    rgb = crop.astype(np.float32)
    diff = np.sqrt(((rgb - bg) ** 2).sum(axis=2)) / 255.0
    gray = (0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]) / 255.0

    support = _soft_support(diff).astype(np.float32)
    signed = np.clip((gray - bg_gray) / 0.50, -1.0, 1.0).astype(np.float32) * support

    sx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    sy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    edge = np.sqrt(sx * sx + sy * sy)
    edge = np.clip(edge / 1.4, 0.0, 1.0).astype(np.float32)

    channels = np.stack(
        [
            np.clip(diff / 0.45, 0.0, 1.0),
            np.clip(signed * 0.8 + 0.5, 0.0, 1.0),
            edge,
        ],
        axis=0,
    ).astype(np.float32)
    channels = np.stack(
        [
            cv2.resize(ch, (size, size), interpolation=cv2.INTER_AREA)
            for ch in channels
        ]
    ).astype(np.float32)

    mask = (diff > 0.095).astype(np.uint8)
    if mask.any():
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    ys, xs = np.nonzero(mask)
    occupancy = float(mask.mean())
    if len(xs):
        x0, x1 = int(xs.min()), int(xs.max())
        y0, y1 = int(ys.min()), int(ys.max())
        bw = (x1 - x0 + 1) / float(cw)
        bh = (y1 - y0 + 1) / float(ch)
        area = ((x1 - x0 + 1) * (y1 - y0 + 1)) / float(cw * ch)
        cx = ((x0 + x1) * 0.5) / float(cw) - 0.5
        cy = ((y0 + y1) * 0.5) / float(ch) - 0.5
        piece_pixels = crop[ys, xs].astype(np.float32) / 255.0
        piece_lum = float(
            np.median(
                0.2126 * piece_pixels[:, 0]
                + 0.7152 * piece_pixels[:, 1]
                + 0.0722 * piece_pixels[:, 2]
            )
        )
        mean_signed = float(np.mean(signed[ys, xs]))
        mean_diff = float(np.mean(diff[ys, xs]))
    else:
        bw = bh = area = cx = cy = 0.0
        piece_lum = bg_gray
        mean_signed = mean_diff = 0.0

    scalars = np.array(
        [
            occupancy,
            bw,
            bh,
            area,
            cx,
            cy,
            bw / max(bh, 1e-3),
            float(np.sqrt(area)),
            mean_signed,
            mean_diff,
            float(edge.mean()),
            piece_lum,
        ],
        dtype=np.float32,
    )
    return channels, scalars


def _conv2d(x: np.ndarray, weight: np.ndarray, bias: np.ndarray) -> np.ndarray:
    n, c, h, w = x.shape
    out_c, in_c, kh, kw = weight.shape
    padded = np.pad(x, ((0, 0), (0, 0), (kh // 2, kh // 2), (kw // 2, kw // 2)))
    windows = np.lib.stride_tricks.sliding_window_view(padded, (kh, kw), axis=(2, 3))
    # windows: n, c, h, w, kh, kw
    cols = windows.transpose(0, 2, 3, 1, 4, 5).reshape(n * h * w, c * kh * kw)
    out = cols @ weight.reshape(out_c, -1).T
    out += bias.reshape(1, -1)
    return out.reshape(n, h, w, out_c).transpose(0, 3, 1, 2)


def _max_pool(x: np.ndarray) -> np.ndarray:
    n, c, h, w = x.shape
    h2, w2 = h // 2, w // 2
    x = x[:, :, : h2 * 2, : w2 * 2]
    x = x.reshape(n, c, h2, 2, w2, 2)
    return x.max(axis=(3, 5))


def _relu(x: np.ndarray) -> np.ndarray:
    return np.maximum(x, 0.0)


class PieceModel:
    def __init__(self, path: Path | str) -> None:
        data = np.load(Path(path), allow_pickle=False)
        self.layers: list[tuple[np.ndarray, np.ndarray]] = []
        for i in (1, 2, 3, 4):
            weight = data[f"c{i}_w"].astype(np.float32)
            bias = data[f"c{i}_b"].astype(np.float32)
            self.layers.append((weight, bias))
        self.fc1_w = data["f1_w"].astype(np.float32)
        self.fc1_b = data["f1_b"].astype(np.float32)
        self.fc2_w = data["f2_w"].astype(np.float32)
        self.fc2_b = data["f2_b"].astype(np.float32)

    def forward(self, channels: np.ndarray, scalars: np.ndarray) -> np.ndarray:
        x = channels.astype(np.float32)
        for index, (weight, bias) in enumerate(self.layers):
            x = _relu(_conv2d(x, weight, bias))
            x = _max_pool(x)
        pooled = x.mean(axis=(2, 3))
        features = np.concatenate([pooled, scalars.astype(np.float32)], axis=1)
        h = _relu(features @ self.fc1_w.T + self.fc1_b)
        logits = h @ self.fc2_w.T + self.fc2_b
        logits -= logits.max(axis=1, keepdims=True)
        exp = np.exp(logits)
        return exp / exp.sum(axis=1, keepdims=True)


class AutoPieceIdentifier:
    """Classify every occupied square on a freshly extracted board."""

    def __init__(self, path: Optional[Path | str] = None) -> None:
        self.model: Optional[PieceModel] = None
        try:
            candidate = Path(path) if path else resource_path(MODEL_PATH)
            if candidate.exists():
                self.model = PieceModel(candidate)
        except Exception:
            self.model = None

    @property
    def available(self) -> bool:
        return self.model is not None

    def identify(
        self,
        extracted: ExtractedBoard,
        *,
        use_clusters: bool = True,
    ) -> Optional[AutoResult]:
        if self.model is None:
            return None
        occupied = [f for f in extracted.features if f.occupied() and f.thumb is not None]
        if not occupied:
            return AutoResult(
                labels=[None] * 64,
                probabilities=np.zeros((0, N_CLASSES), dtype=np.float32),
                confidence=1.0,
                occupied=0,
                row_indices=[],
            )

        channels = []
        scalars = []
        for feature in occupied:
            ch, sc = cell_channels(feature.thumb)
            channels.append(ch)
            scalars.append(sc)
        probs = self.model.forward(np.stack(channels), np.stack(scalars))

        # Tight clusters are the same artwork on different square colours. If a
        # cell is uncertain, its cluster's mean distribution is more stable.
        if use_clusters and len(occupied) > 1:
            indices, _ = cluster_occupied(extracted.features, 0.955)
            position = {feature.index: row for row, feature in enumerate(occupied)}
            merged = probs.copy()
            for cells in indices:
                rows = [position[i] for i in cells if i in position]
                if len(rows) < 2:
                    continue
                mean = probs[rows].mean(axis=0)
                for row in rows:
                    if probs[row].max() < 0.86:
                        merged[row] = probs[row] * 0.45 + mean * 0.55
            probs = merged

        labels = _constrained_labels(occupied, probs)
        confidence = float(np.mean(probs.max(axis=1)))
        return AutoResult(
            labels=labels,
            probabilities=probs,
            confidence=confidence,
            occupied=len(occupied),
            valid=all(label != "?" for label in labels),
            row_indices=[f.index for f in occupied],
        )


def _assign_from_probs(probs: np.ndarray) -> list[str]:
    return [PIECE_LABELS[int(i)] for i in probs.argmax(axis=1)]


def _class_columns(color: str) -> range:
    return range(0, 6) if color == "white" else range(6, 12)


def _best_king(probs: np.ndarray, color: str, exclude: frozenset[int] = frozenset()) -> Optional[int]:
    """Most king-like square for ``color``, skipping rows already taken."""
    king = _WHITE_KING if color == "white" else _BLACK_KING
    column = probs[:, king]
    for row in np.argsort(-column):
        row = int(row)
        if row in exclude:
            continue
        # A partly hidden crown can score low, so the bar is modest.
        return row if column[row] >= 0.18 else None
    return None


def _constrained_labels(occupied: list[CellFeature], probs: np.ndarray) -> list[Optional[str]]:
    """Pick labels, enforcing kings and back-rank pawns.

    The classifier is usually right; these constraints mainly repair one bad
    square before the position is checked by python-chess.
    """
    labels = _assign_from_probs(probs)
    n = len(labels)

    # Exactly one king of each colour. Any additional king prediction is the
    # next-best non-king class for that square.
    king_rows: dict[str, int] = {}
    # Place the more confident king first so a square both colours want goes
    # to the stronger claim, and the other colour takes its next-best square.
    order = sorted(
        ("white", "black"),
        key=lambda c: -float(probs[:, _WHITE_KING if c == "white" else _BLACK_KING].max(initial=0.0)),
    )
    for color in order:
        row = _best_king(probs, color, frozenset(king_rows.values()))
        if row is None:
            continue
        king_rows[color] = row
        labels[row] = "K" if color == "white" else "k"

    for row in range(n):
        if labels[row] in ("K", "k") and row not in king_rows.values():
            labels[row] = _alternative_label(probs[row], ("K", "k"))

    # Pawns cannot occupy the first or last rank. Convert the least confident
    # offending square to its best non-pawn class.
    for row, feature in enumerate(occupied):
        square = _feature_square(feature)
        if square is None:
            continue
        rank = square // 8
        if rank in (0, 7) and labels[row] in ("P", "p"):
            labels[row] = _alternative_label(probs[row], ("P", "p", "K", "k"))

    grid: list[Optional[str]] = [None] * 64
    for row, feature in enumerate(occupied):
        grid[feature.index] = labels[row]
    return grid


def _alternative_label(probabilities: np.ndarray, blocked: tuple[str, ...]) -> str:
    order = np.argsort(-probabilities)
    for index in order:
        label = PIECE_LABELS[int(index)]
        if label not in blocked:
            return label
    return "?"


def _feature_square(feature: CellFeature) -> Optional[int]:
    """Canonical index -> python-chess square index (rank 0 = white home)."""
    row, col = divmod(feature.index, 8)
    return (7 - row) * 8 + col


def classification_from_auto(
    extracted: ExtractedBoard,
    result: AutoResult,
) -> Classification:
    """Turn auto labels into the same structure as the template classifier."""
    cells: list[CellClassification] = []
    for feature in extracted.features:
        label = result.labels[feature.index] if feature.occupied() else None
        if label is None:
            cells.append(
                CellClassification(
                    index=feature.index,
                    label=None,
                    score=1.0 if not feature.occupied() else 0.0,
                    margin=0.0,
                    scores={},
                    feature=feature,
                )
            )
            continue
        probabilities = result.probability_for(feature.index)
        if probabilities is None:
            score = 0.0
            margin = 0.0
            scores: dict[str, float] = {}
        else:
            order = np.argsort(-probabilities)
            score = float(probabilities[order[0]])
            second = float(probabilities[order[1]]) if len(order) > 1 else 0.0
            margin = max(0.0, score - second)
            scores = {
                PIECE_LABELS[int(i)]: float(probabilities[int(i)])
                for i in range(len(PIECE_LABELS))
            }
        cells.append(
            CellClassification(
                index=feature.index,
                label=label,
                score=score,
                margin=margin,
                scores=scores,
                feature=feature,
            )
        )
    unknown = sum(1 for cell in cells if cell.label == "?")
    known = [cell.score for cell in cells if cell.label and cell.label != "?"]
    return Classification(
        cells=cells,
        unknown=unknown,
        average_confidence=float(np.mean(known)) if known else 0.0,
    )
