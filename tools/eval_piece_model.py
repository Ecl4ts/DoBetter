"""Evaluate the shipped piece classifier on held-out artwork."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dobetter.piece_id import PIECE_LABELS, PieceModel  # noqa: E402
from tools.piece_data import CACHE  # noqa: E402
from tools.train_piece_model import PIECES, TRAIN_HOLDOUT, build_dataset, load_sets  # noqa: E402

TYPE_NAMES = ["P", "N", "B", "R", "Q", "K"]


def main() -> int:
    sets, _ = load_sets()
    eval_names = [n for n in sorted(sets) if n in TRAIN_HOLDOUT]
    per_piece = int(__import__("os").environ.get("EVAL_SAMPLES", "24"))
    x, s, y = build_dataset(sets, eval_names, per_piece, 917)
    model = PieceModel(ROOT / "assets" / "piece_model.npz")
    probs = model.forward(x.astype(np.float32) / 255.0, s.astype(np.float32))
    pred = probs.argmax(axis=1)

    print("samples", len(y), "eval sets", eval_names)
    print("12-class accuracy", float((pred == y).mean() * 100))
    print("type-only accuracy", float((pred % 6 == y % 6).mean() * 100))
    print("colour accuracy", float((pred // 6 == y // 6).mean() * 100))

    print("\nper-class recall:")
    for i, name in enumerate(PIECE_LABELS):
        mask = y == i
        if mask.any():
            print(f"  {name} {float((pred[mask] == i).mean()) * 100:6.1f}%  n={int(mask.sum())}")

    print("\nconfusion (rows true, cols predicted; percentages):")
    print("     " + " ".join(f"{n:>5}" for n in PIECE_LABELS))
    for i, name in enumerate(PIECE_LABELS):
        row = []
        for j in range(12):
            count = int(((y == i) & (pred == j)).sum())
            total = int((y == i).sum())
            row.append(100.0 * count / total if total else 0.0)
        print(f"{name:>4} " + " ".join(f"{v:5.1f}" for v in row))

    # Per-set breakdown.
    start = 0
    print("\nper-set:")
    for name in eval_names:
        count = per_piece * 12
        chunk = pred[start : start + count]
        truth = y[start : start + count]
        if len(truth):
            print(f"  {name:18s} {(chunk == truth).mean() * 100:6.2f}%")
        start += count

    # Test-time augmentation: four small shifts.
    print("\nTTA:")
    tta = probs.copy()
    for dx, dy in ((2, 0), (-2, 0), (0, 2), (0, -2)):
        shifted = np.roll(x, shift=(dy, dx), axis=(2, 3)).astype(np.float32) / 255.0
        tta += model.forward(shifted, s.astype(np.float32))
    tta_pred = tta.argmax(axis=1)
    print("12-class", float((tta_pred == y).mean() * 100))
    print("type-only", float((tta_pred % 6 == y % 6).mean() * 100))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
