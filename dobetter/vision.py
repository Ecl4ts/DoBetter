from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import cv2
import numpy as np

from .config import templates_path

FEATURE_SIZE = 24
FEATURE_DIM = FEATURE_SIZE * FEATURE_SIZE * 2 + 4
PIECE_LABELS = ["P", "N", "B", "R", "Q", "K", "p", "n", "b", "r", "q", "k"]
PIECE_NAMES = {
    "P": "White pawn",
    "N": "White knight",
    "B": "White bishop",
    "R": "White rook",
    "Q": "White queen",
    "K": "White king",
    "p": "Black pawn",
    "n": "Black knight",
    "b": "Black bishop",
    "r": "Black rook",
    "q": "Black queen",
    "k": "Black king",
}
GLYPHS = {
    "P": "\u2659",
    "N": "\u2658",
    "B": "\u2657",
    "R": "\u2656",
    "Q": "\u2655",
    "K": "\u2654",
    "p": "\u265f",
    "n": "\u265e",
    "b": "\u265d",
    "r": "\u265c",
    "q": "\u265b",
    "k": "\u265a",
}


@dataclass
class CellFeature:
    index: int  # 0..63, row-major in canonical (white at bottom) image
    mask: np.ndarray  # 16x16 float32
    edge: np.ndarray  # 16x16 float32
    color: np.ndarray  # RGB 0..1
    lum: float
    occupancy: float
    edge_energy: float
    thumb: np.ndarray | None = field(default=None, repr=False)

    def occupied(self) -> bool:
        return self.occupancy > 0.0

    def vector(self) -> np.ndarray:
        return np.concatenate(
            [
                self.mask.ravel(),
                self.edge.ravel(),
                self.color.astype(np.float32),
                np.array([self.lum], dtype=np.float32),
            ]
        ).astype(np.float32)

    @classmethod
    def from_vector(cls, index: int, vector: np.ndarray) -> "CellFeature":
        v = vector.astype(np.float32)
        mask = v[: FEATURE_SIZE * FEATURE_SIZE].reshape(FEATURE_SIZE, FEATURE_SIZE)
        edge = v[FEATURE_SIZE * FEATURE_SIZE : FEATURE_SIZE * FEATURE_SIZE * 2].reshape(
            FEATURE_SIZE, FEATURE_SIZE
        )
        color = v[-4:-1]
        lum = float(v[-1])
        return cls(
            index=index,
            mask=mask,
            edge=edge,
            color=color,
            lum=lum,
            occupancy=float(mask.mean()),
            edge_energy=float(edge.mean()),
        )


@dataclass
class ExtractedBoard:
    features: list[CellFeature]
    image: np.ndarray
    # The image was turned round to put White at the bottom, and the squares'
    # thumbnails turned back to the way the pieces stand on screen.
    upside_down: bool = False

    def occupied(self) -> list[CellFeature]:
        return [f for f in self.features if f.occupancy > 0.0]


@dataclass
class CellClassification:
    index: int
    label: str | None  # chess symbol, "?" unknown occupied, None empty
    score: float
    margin: float
    scores: dict[str, float]
    feature: CellFeature


@dataclass
class Classification:
    cells: list[CellClassification]
    unknown: int
    average_confidence: float

    def label_grid(self) -> list[str | None]:
        return [c.label for c in self.cells]


def _normalise(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    if n <= 1e-9:
        return v
    return v / n


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na <= 1e-9 or nb <= 1e-9:
        return 0.0
    return float(np.dot(a.ravel(), b.ravel()) / (na * nb))


def similarity(a: CellFeature, b: CellFeature) -> float:
    if a.occupancy < 0.004 or b.occupancy < 0.004:
        return 0.0
    # Do not confuse white and black pieces.
    if a.lum > 0.55 and b.lum < 0.42:
        return 0.0
    if a.lum < 0.45 and b.lum > 0.58:
        return 0.0
    shape = _cosine(a.mask, b.mask)
    edge = _cosine(a.edge, b.edge)
    colour = math.exp(-float(np.linalg.norm(a.color - b.color)) / 0.55)
    lum = math.exp(-abs(a.lum - b.lum) / 0.35)
    return 0.46 * shape + 0.28 * edge + 0.12 * colour + 0.14 * lum


def extract_cell(cell: np.ndarray, index: int, upside_down: bool = False) -> CellFeature:
    h, w = cell.shape[:2]
    margin = max(3, int(min(h, w) * 0.09))
    crop = cell[margin : h - margin, margin : w - margin]
    if crop.size == 0:
        crop = cell

    # Median colour of the square's border. Pieces rarely cover the whole
    # border, so this also survives last-move highlights.
    border = np.concatenate(
        [
            crop[:3, :, :].reshape(-1, 3),
            crop[-3:, :, :].reshape(-1, 3),
            crop[:, :3, :].reshape(-1, 3),
            crop[:, -3:, :].reshape(-1, 3),
        ],
        axis=0,
    ).astype(np.float32)
    bg = np.median(border, axis=0)

    diff = np.sqrt(((crop.astype(np.float32) - bg) ** 2).sum(axis=2))
    mask = (diff > 32.0).astype(np.uint8)
    if mask.any():
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    mask_ratio = float(mask.mean())

    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    sx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    sy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    edges = np.sqrt(sx * sx + sy * sy)
    edge_energy = float(edges.mean())

    # A piece always covers the middle of its square. Board coordinates
    # ("a".."h", "1".."8"), move dots on the rim and highlight borders sit near
    # the edges, so they must not make an empty square look occupied.
    mh, mw = mask.shape
    k = int(round(min(mh, mw) * 0.2))
    core = mask[k : mh - k, k : mw - k]
    core_ratio = float(core.mean()) if core.size else mask_ratio

    occupied = mask_ratio > 0.018
    if not occupied and edge_energy > 0.075 and mask_ratio > 0.0025:
        occupied = True
    if occupied and core_ratio < 0.04:
        # Low-contrast artwork can have a thin mask; accept it only when the
        # centre itself carries strong outlines.
        core_edges = edges[k : mh - k, k : mw - k]
        if not (core_edges.size and float(core_edges.mean()) > 0.075):
            occupied = False

    if not occupied:
        z = np.zeros((FEATURE_SIZE, FEATURE_SIZE), dtype=np.float32)
        return CellFeature(
            index=index,
            mask=z.copy(),
            edge=z.copy(),
            color=np.zeros(3, dtype=np.float32),
            lum=0.0,
            occupancy=0.0,
            edge_energy=0.0,
            thumb=cv2.resize(cell, (96, 96), interpolation=cv2.INTER_AREA),
        )

    # The piece colour is the median of the masked pixels. A mean would be
    # biased towards anti-aliased outlines, whose colour flips between light
    # and dark squares; the median tends to describe the piece body itself.
    if mask.any():
        ys, xs = np.nonzero(mask)
        piece_pixels = crop[ys, xs].astype(np.float32) / 255.0
    else:
        piece_pixels = crop.reshape(-1, 3).astype(np.float32) / 255.0
    colour = np.clip(np.median(piece_pixels, axis=0), 0.0, 1.0)
    lum = float(0.2126 * colour[0] + 0.7152 * colour[1] + 0.0722 * colour[2])

    mask_small = cv2.resize(mask.astype(np.float32), (FEATURE_SIZE, FEATURE_SIZE), interpolation=cv2.INTER_AREA)
    mask_small = np.clip(mask_small, 0.0, 1.0)
    edge_small = cv2.resize(edges, (FEATURE_SIZE, FEATURE_SIZE), interpolation=cv2.INTER_AREA)
    edge_small = np.clip(edge_small / 1.2, 0.0, 1.0)

    return CellFeature(
        index=index,
        mask=mask_small.astype(np.float32),
        edge=edge_small.astype(np.float32),
        color=colour.astype(np.float32),
        lum=lum,
        occupancy=mask_ratio,
        edge_energy=edge_energy,
        thumb=_thumb(cell, upside_down),
    )


def _thumb(cell: np.ndarray, upside_down: bool) -> np.ndarray:
    """The square as it looks on screen, pieces standing upright."""
    if upside_down:
        cell = cv2.rotate(cell, cv2.ROTATE_180)
    return cv2.resize(cell, (96, 96), interpolation=cv2.INTER_AREA)


def extract_board(
    board_rgb: np.ndarray,
    canvas: int = 512,
    previous: "ExtractedBoard | None" = None,
    upside_down: bool = False,
) -> ExtractedBoard:
    """Describe all 64 squares.

    With ``previous`` (the last board read from the same area), squares whose
    pixels are unchanged reuse their earlier feature, so a scan after a move
    only re-analyses the handful of squares that actually changed.

    ``upside_down`` says ``board_rgb`` was turned round to put White at the
    bottom (the board is shown with Black at the bottom), which stands its
    pieces on their heads. The thumbnails, which the piece model reads and
    Board setup shows, are turned back upright; the template features are not.
    """
    size = board_rgb.shape[0]
    cell = size / 8.0
    reuse = (
        previous is not None
        and previous.image is not None
        and previous.image.shape == board_rgb.shape
        and len(previous.features) == 64
        and previous.upside_down == upside_down
    )
    features: list[CellFeature] = []
    for r in range(8):
        for c in range(8):
            y0 = int(round(r * cell))
            y1 = int(round((r + 1) * cell))
            x0 = int(round(c * cell))
            x1 = int(round((c + 1) * cell))
            square = board_rgb[y0:y1, x0:x1]
            index = r * 8 + c
            if reuse and np.array_equal(square, previous.image[y0:y1, x0:x1]):
                features.append(previous.features[index])
            else:
                features.append(extract_cell(square, index, upside_down))
    return ExtractedBoard(features=features, image=board_rgb, upside_down=upside_down)


def square_for_index(index: int) -> int:
    """Canonical image index (white at bottom) -> python-chess square index."""
    import chess

    row, col = divmod(index, 8)
    return chess.square(col, 7 - row)


def index_for_square(square: int) -> int:
    import chess

    file = chess.square_file(square)
    rank = chess.square_rank(square)
    return (7 - rank) * 8 + file


def _feature_parts(features: Iterable[CellFeature]):
    feats = list(features)
    masks = np.stack([f.mask.ravel() for f in feats]).astype(np.float32)
    edges = np.stack([f.edge.ravel() for f in feats]).astype(np.float32)
    colours = np.stack([f.color for f in feats]).astype(np.float32)
    lums = np.array([f.lum for f in feats], dtype=np.float32)
    return masks, edges, colours, lums


def _normalise_rows(x: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(x, axis=1, keepdims=True)
    norms[norms < 1e-9] = 1.0
    return x / norms


class TemplateLibrary:
    # Newest samples win once a piece type has this many appearances, so the
    # library (and the cost of every scan) cannot grow without bound.
    MAX_PER_LABEL = 40

    def __init__(self) -> None:
        self.vectors = np.zeros((0, FEATURE_DIM), dtype=np.float32)
        self.labels: list[str] = []
        self._cache_key: tuple | None = None
        self._cache: tuple | None = None
        # Per-square results of the last classify() call, valid while the
        # templates are unchanged: id(feature) -> (feature, threshold, cell).
        self._memo: dict[int, tuple] = {}
        self._memo_templates: tuple | None = None

    def clear(self) -> None:
        self.vectors = np.zeros((0, FEATURE_DIM), dtype=np.float32)
        self.labels = []

    def _trim(self) -> None:
        counts = self.counts
        if all(n <= self.MAX_PER_LABEL for n in counts.values()):
            return
        keep = np.ones(len(self.labels), dtype=bool)
        seen: dict[str, int] = {}
        for i in range(len(self.labels) - 1, -1, -1):
            label = self.labels[i]
            seen[label] = seen.get(label, 0) + 1
            if seen[label] > self.MAX_PER_LABEL:
                keep[i] = False
        self.vectors = self.vectors[keep].astype(np.float32)
        self.labels = [label for label, k in zip(self.labels, keep) if k]

    def _templates(self) -> tuple:
        """Normalised template matrices, rebuilt only when the samples change.

        ``vectors``/``labels`` are sometimes assigned directly (calibration),
        so the cache is keyed on the identity of both plus the length.
        """
        key = (self.vectors, self.labels, len(self.labels), self.vectors.shape)
        cached = self._cache_key
        if (
            cached is not None
            and cached[0] is key[0]
            and cached[1] is key[1]
            and cached[2:] == key[2:]
        ):
            return self._cache
        tf = [CellFeature.from_vector(i, v) for i, v in enumerate(self.vectors)]
        t_masks, t_edges, t_colours, t_lums = _feature_parts(tf)
        label_index = {label: i for i, label in enumerate(PIECE_LABELS)}
        sample_label_ids = np.array(
            [label_index.get(label, -1) for label in self.labels], dtype=np.int32
        )
        self._cache = (
            _normalise_rows(t_masks),
            _normalise_rows(t_edges),
            t_colours,
            t_lums,
            sample_label_ids,
        )
        self._cache_key = key
        return self._cache

    def __len__(self) -> int:
        return len(self.labels)

    @property
    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for label in self.labels:
            counts[label] = counts.get(label, 0) + 1
        return counts

    def add(self, features: list[CellFeature], labels: list[str]) -> None:
        vecs = []
        labs = []
        for feature, label in zip(features, labels):
            if label in PIECE_LABELS and feature.occupied():
                vecs.append(feature.vector())
                labs.append(label)
        if not vecs:
            return
        self.vectors = np.vstack([self.vectors, np.stack(vecs)]).astype(np.float32)
        self.labels = self.labels + labs
        self._trim()

    def add_smart(
        self,
        features: list[CellFeature],
        labels: list[str],
        duplicate_score: float = 0.992,
    ) -> int:
        """Add only appearances that the library does not already recognise.

        Legal-move confirmation teaches the library what a piece looks like
        when it reaches a new square colour or a new part of the board.
        """
        added = 0
        for feature, label in zip(features, labels):
            if label not in PIECE_LABELS or not feature.occupied():
                continue
            if len(self.labels):
                probe = self.classify([feature], 0.0).cells[0]
                if probe.label == label and probe.score >= duplicate_score:
                    continue
            self.vectors = np.vstack([self.vectors, feature.vector()[None, :]]).astype(np.float32)
            self.labels = self.labels + [label]
            added += 1
        if added:
            self._trim()
        return added

    def add_smart_batch(
        self,
        features: list[CellFeature],
        labels: list[str],
        duplicate_score: float = 0.995,
    ) -> int:
        """Batched form of :meth:`add_smart`, used after auto-detection."""
        selected = [
            (feature, label)
            for feature, label in zip(features, labels)
            if label in PIECE_LABELS and feature.occupied()
        ]
        if not selected:
            return 0
        if len(self.labels):
            probe = self.classify([f for f, _ in selected], 0.0)
            keep = [
                (feature, label)
                for (feature, label), cell in zip(selected, probe.cells)
                if not (cell.label == label and cell.score >= duplicate_score)
            ]
        else:
            keep = selected
        if not keep:
            return 0
        self.vectors = np.vstack(
            [self.vectors, np.stack([f.vector() for f, _ in keep])]
        ).astype(np.float32)
        self.labels = self.labels + [label for _, label in keep]
        self._trim()
        return len(keep)

    def replace(self, features: list[CellFeature], labels: list[str]) -> None:
        self.clear()
        self.add(features, labels)

    def save(self, path: Path | None = None) -> None:
        path = path or templates_path()
        if len(self.labels) == 0:
            if path.exists():
                path.unlink()
            return
        np.savez_compressed(
            path,
            vectors=self.vectors.astype(np.float32),
            labels=np.array(self.labels, dtype="<U1"),
        )

    @classmethod
    def load(cls, path: Path | None = None) -> "TemplateLibrary":
        path = path or templates_path()
        lib = cls()
        if not path.exists():
            return lib
        try:
            data = np.load(path)
            vectors = data["vectors"].astype(np.float32)
            labels = [str(v) for v in data["labels"]]
            if len(vectors) == len(labels) and vectors.shape[1] == FEATURE_DIM:
                lib.vectors = vectors
                lib.labels = labels
                lib._trim()
        except Exception:
            pass
        return lib

    def _sample_scores(self, features: list[CellFeature]) -> np.ndarray:
        """Similarity of every feature (rows) to every stored sample (columns)."""
        t_masks_n, t_edges_n, t_colours, t_lums, _ = self._templates()

        f_masks, f_edges, f_colours, f_lums = _feature_parts(features)
        f_masks_n = _normalise_rows(f_masks)
        f_edges_n = _normalise_rows(f_edges)

        shape = f_masks_n @ t_masks_n.T
        edge = f_edges_n @ t_edges_n.T
        colour_dist = np.linalg.norm(f_colours[:, None, :] - t_colours[None, :, :], axis=2)
        colour = np.exp(-colour_dist / 0.55)
        lum = np.exp(-np.abs(f_lums[:, None] - t_lums[None, :]) / 0.35)
        score = 0.46 * shape + 0.28 * edge + 0.12 * colour + 0.14 * lum

        # White/black gate and occupancy gate.
        lum_matrix = f_lums[:, None]
        t_lum_matrix = t_lums[None, :]
        gate = np.ones_like(score)
        gate[(lum_matrix > 0.55) & (t_lum_matrix < 0.42)] = 0.0
        gate[(lum_matrix < 0.45) & (t_lum_matrix > 0.58)] = 0.0
        occ = np.array([f.occupancy for f in features], dtype=np.float32)
        gate[occ < 0.004] = 0.0
        return score * gate

    def correct(
        self,
        features: list[CellFeature],
        labels: list[str],
        min_score: float = 0.95,
    ) -> int:
        """Teach confirmed labels and drop samples that contradict them.

        A sample stored under the wrong piece (for example a king saved as a
        knight during a mistaken labelling) keeps winning for that exact
        artwork. When a legal position proves what a square holds, every
        sample of another piece that looks at least as much like it as the
        true label does, and is nearly identical, is removed. Returns the
        number of samples removed plus added (0 means nothing changed).
        """
        pairs = [
            (feature, label)
            for feature, label in zip(features, labels)
            if label in PIECE_LABELS and feature.occupied()
        ]
        if not pairs:
            return 0
        removed = 0
        if len(self.labels):
            scores = self._sample_scores([f for f, _ in pairs])
            label_array = np.array(self.labels)
            drop = np.zeros(len(self.labels), dtype=bool)
            for row, (_, label) in enumerate(pairs):
                same = label_array == label
                best_true = float(scores[row, same].max()) if same.any() else 0.0
                drop |= (~same) & (scores[row] >= min_score) & (scores[row] >= best_true - 0.01)
            removed = int(drop.sum())
            if removed:
                keep = ~drop
                self.vectors = self.vectors[keep].astype(np.float32)
                self.labels = [label for label, k in zip(self.labels, keep) if k]
        added = self.add_smart([f for f, _ in pairs], [label for _, label in pairs])
        return removed + added

    def classify(self, features: list[CellFeature], threshold: float = 0.70) -> Classification:
        cells: list[CellClassification] = []
        if len(self.labels) == 0:
            for f in features:
                cells.append(
                    CellClassification(
                        index=f.index,
                        label=None if not f.occupied() else "?",
                        score=0.0,
                        margin=0.0,
                        scores={},
                        feature=f,
                    )
                )
            occupied = sum(1 for c in cells if c.label)
            return Classification(cells=cells, unknown=occupied, average_confidence=0.0)

        templates = self._templates()
        sample_label_ids = templates[4]
        if self._memo_templates is not templates:
            self._memo = {}
            self._memo_templates = templates
        memo = self._memo

        # Only occupied squares that were not already classified (same
        # feature object, same templates, same threshold) need scoring.
        todo = [
            f
            for f in features
            if f.occupied()
            and not (
                id(f) in memo and memo[id(f)][0] is f and memo[id(f)][1] == threshold
            )
        ]
        row_of = {id(f): row for row, f in enumerate(todo)}
        if todo:
            score = self._sample_scores(todo)
            label_scores = np.full((len(todo), len(PIECE_LABELS)), -1.0, dtype=np.float32)
            for lid in range(len(PIECE_LABELS)):
                indices = np.nonzero(sample_label_ids == lid)[0]
                if len(indices):
                    label_scores[:, lid] = score[:, indices].max(axis=1)
            labels_sorted = np.argsort(-label_scores, axis=1)

        new_memo: dict[int, tuple] = {}
        for f in features:
            if not f.occupied():
                cells.append(
                    CellClassification(
                        index=f.index,
                        label=None,
                        score=1.0,
                        margin=1.0,
                        scores={},
                        feature=f,
                    )
                )
                continue
            if id(f) not in row_of:
                cached = memo[id(f)][2]
                cells.append(cached)
                new_memo[id(f)] = memo[id(f)]
                continue
            row = row_of[id(f)]
            best_idx = int(labels_sorted[row, 0])
            second_idx = int(labels_sorted[row, 1]) if len(PIECE_LABELS) > 1 else best_idx
            best_score = float(label_scores[row, best_idx])
            second_score = float(label_scores[row, second_idx]) if second_idx != best_idx else 0.0
            scores = {
                PIECE_LABELS[i]: float(label_scores[row, i])
                for i in range(len(PIECE_LABELS))
                if label_scores[row, i] > -0.5
            }
            label = PIECE_LABELS[best_idx] if best_score >= threshold else "?"
            cell = CellClassification(
                index=f.index,
                label=label,
                score=max(0.0, best_score),
                margin=max(0.0, best_score - second_score),
                scores=scores,
                feature=f,
            )
            cells.append(cell)
            new_memo[id(f)] = (f, threshold, cell)
        self._memo = new_memo

        unknown = sum(1 for c in cells if c.label == "?")
        known = [c.score for c in cells if c.label and c.label != "?"]
        return Classification(
            cells=cells,
            unknown=unknown,
            average_confidence=float(np.mean(known)) if known else 0.0,
        )


def cluster_occupied(features: list[CellFeature], threshold: float = 0.95) -> tuple[list[list[int]], list[CellFeature]]:
    """Group visually identical squares. Returns (indices per cluster, centroid)."""
    occupied = [f for f in features if f.occupied()]
    clusters: list[list[CellFeature]] = []
    for feature in sorted(occupied, key=lambda f: -f.occupancy):
        placed = False
        for cluster in clusters:
            if similarity(feature, cluster[0]) >= threshold:
                cluster.append(feature)
                placed = True
                break
        if not placed:
            clusters.append([feature])

    centroids: list[CellFeature] = []
    indices: list[list[int]] = []
    for cluster in clusters:
        mask = np.mean([f.mask for f in cluster], axis=0)
        edge = np.mean([f.edge for f in cluster], axis=0)
        colour = np.mean([f.color for f in cluster], axis=0)
        lum = float(np.mean([f.lum for f in cluster]))
        centroid = CellFeature(
            index=cluster[0].index,
            mask=mask.astype(np.float32),
            edge=edge.astype(np.float32),
            color=colour.astype(np.float32),
            lum=lum,
            occupancy=float(mask.mean()),
            edge_energy=float(edge.mean()),
            thumb=cluster[0].thumb,
        )
        centroids.append(centroid)
        indices.append([f.index for f in cluster])
    return indices, centroids


def start_position_labels(features: list[CellFeature]) -> dict[int, str] | None:
    """Return index->piece for a standard starting position, else None."""
    occupied = {f.index for f in features if f.occupied()}
    expected_squares = set(range(0, 16)) | set(range(48, 64))
    if occupied != expected_squares:
        return None

    bottom = [f for f in features if f.index >= 48 and f.occupied()]
    top = [f for f in features if f.index < 16 and f.occupied()]
    if not bottom or not top:
        return None
    bottom_lum = float(np.mean([f.lum for f in bottom]))
    top_lum = float(np.mean([f.lum for f in top]))
    if bottom_lum <= top_lum + 0.06:
        return None

    labels: dict[int, str] = {}
    black_back = ["r", "n", "b", "q", "k", "b", "n", "r"]
    white_back = ["R", "N", "B", "Q", "K", "B", "N", "R"]
    for c in range(8):
        labels[c] = black_back[c]
        labels[8 + c] = "p"
        labels[48 + c] = "P"
        labels[56 + c] = white_back[c]
    return labels


def orientation_score(labels: list[str | None]) -> tuple[float, int]:
    """How "upside down" a read looks, from where each colour's pieces sit.

    ``labels`` is in canonical image order (index 0 = top-left, white
    expected at the bottom). Returns ``(score, pieces)``: the weighted mean
    height of white pieces above the middle minus that of black pieces. A
    normal game reads clearly negative (white at home at the bottom, black at
    the top); a board shown from Black's side but read as if from White's
    reads clearly positive. Pawns and kings, which rarely cross the board,
    count more.
    """
    total = 0.0
    weight_sum = 0.0
    pieces = 0
    for index, label in enumerate(labels):
        if not label or label == "?" or label not in PIECE_LABELS:
            continue
        row = index // 8
        height = 3.5 - row  # +3.5 on the top row, -3.5 on the bottom row
        weight = 2.0 if label in "Pp" else 1.5 if label in "Kk" else 1.0
        sign = 1.0 if label.isupper() else -1.0
        total += sign * height * weight
        weight_sum += weight
        pieces += 1
    if weight_sum <= 0:
        return 0.0, 0
    return total / weight_sum, pieces


def pawn_orientation_score(labels: list[str | None]) -> float:
    """Pawn-structure evidence that a read is upside down (> 0) or not (< 0).

    Pawns only move forward, so where a white and a black pawn share a file
    the white one is nearly always below the black one (two points when they
    block each other, one otherwise), and a pawn still on its first square
    stands on the second row from its own side (half a point). This holds in
    endgames, where the other pieces have wandered and their height says
    little. ``labels`` is in canonical image order, as for
    :func:`orientation_score`.
    """
    score = 0.0
    files: dict[int, tuple[list[int], list[int]]] = {}
    for index, label in enumerate(labels):
        if label not in ("P", "p"):
            continue
        row, col = divmod(index, 8)
        if row in (0, 7):
            continue  # no pawn can stand there: a misread
        whites, blacks = files.setdefault(col, ([], []))
        if label == "P":
            whites.append(row)
            score += -0.5 if row == 6 else 0.5 if row == 1 else 0.0
        else:
            blacks.append(row)
            score += -0.5 if row == 1 else 0.5 if row == 6 else 0.0
    for whites, blacks in files.values():
        for w in whites:
            for b in blacks:
                weight = 2.0 if abs(w - b) == 1 else 1.0
                score += weight if w < b else -weight
    return score


def pieces_look_upside_down(labels: list[str | None]) -> bool:
    """Whether a read seems to show the board from the other side, judged
    from the pieces alone (when the coordinates can't be read).

    The pawns decide when they say something clear; the height of the
    pieces only tips it with enough material on the board and no pawn
    evidence against it.
    """
    height, pieces = orientation_score(labels)
    pawns = pawn_orientation_score(labels)
    if pawns >= 2.0:
        return height > -0.5
    if pawns < 0.0:
        return False
    if pawns >= 1.0:
        return pieces >= 4 and height >= 0.5
    return pieces >= 6 and height >= 1.0


def start_position_upside_down(features: list[CellFeature]) -> bool:
    """True for a starting position shown with the dark pieces at the bottom."""
    occupied = {f.index for f in features if f.occupied()}
    if occupied != set(range(0, 16)) | set(range(48, 64)):
        return False
    bottom = [f.lum for f in features if f.index >= 48 and f.occupied()]
    top = [f.lum for f in features if f.index < 16 and f.occupied()]
    return bool(bottom and top) and float(np.mean(top)) > float(np.mean(bottom)) + 0.06


def annotate_debug(board_rgb: np.ndarray, classification: Classification) -> np.ndarray:
    img = board_rgb.copy()
    cell = img.shape[0] / 8.0
    for c in classification.cells:
        row, col = divmod(c.index, 8)
        x0, y0 = int(col * cell), int(row * cell)
        if c.label == "?":
            cv2.rectangle(img, (x0 + 1, y0 + 1), (int(x0 + cell) - 2, int(y0 + cell) - 2), (255, 114, 114), 2)
        elif c.label:
            cv2.putText(
                img,
                c.label,
                (x0 + 4, y0 + 18),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                (129, 182, 76),
                1,
                cv2.LINE_AA,
            )
            if c.score < 0.8:
                cv2.rectangle(img, (x0 + 1, y0 + 1), (int(x0 + cell) - 2, int(y0 + cell) - 2), (255, 190, 80), 1)
    return img
