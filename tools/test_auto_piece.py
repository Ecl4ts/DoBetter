"""Test automatic piece identification on full synthetic boards."""

from __future__ import annotations

import random
import sys
from pathlib import Path

import chess
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dobetter.piece_id import AutoPieceIdentifier  # noqa: E402
from dobetter.vision import extract_board, square_for_index  # noqa: E402
from tools.piece_data import CACHE  # noqa: E402
from tools.train_piece_model import PIECES, _load_set  # noqa: E402
import os  # noqa: E402

BOARD_SIZE = int(os.environ.get("BOARD_SIZE", "600"))
TRIALS = int(os.environ.get("TRIALS", "12"))

THEMES = [
    ((240, 217, 181), (181, 136, 99)),
    ((238, 238, 210), (118, 150, 86)),
    ((235, 236, 208), (115, 149, 82)),
    ((222, 227, 230), (140, 162, 173)),
    ((232, 195, 158), (166, 123, 91)),
    ((70, 70, 75), (40, 40, 45)),
    ((255, 255, 255), (205, 205, 205)),
]


def render_board(board: chess.Board, pieces: dict[str, np.ndarray], size: int, theme) -> np.ndarray:
    cell = size // 8
    light, dark = theme
    image = np.zeros((cell * 8, cell * 8, 3), dtype=np.uint8)
    for row in range(8):
        for col in range(8):
            image[row * cell : (row + 1) * cell, col * cell : (col + 1) * cell] = (
                light if (row + col) % 2 == 0 else dark
            )
    for square, piece in board.piece_map().items():
        col = chess.square_file(square)
        row = 7 - chess.square_rank(square)
        key = ("w" if piece.color == chess.WHITE else "b") + piece.symbol().upper()
        sprite = pieces[key]
        target = int(cell * 0.92)
        sprite = cv2.resize(sprite, (target, target), interpolation=cv2.INTER_AREA)
        x = col * cell + (cell - target) // 2
        y = row * cell + (cell - target) // 2
        overlay = sprite.astype(np.float32)
        alpha = overlay[:, :, 3:4] / 255.0
        dst = image[y : y + target, x : x + target].astype(np.float32)
        image[y : y + target, x : x + target] = np.clip(
            dst * (1 - alpha) + overlay[:, :, :3] * alpha, 0, 255
        ).astype(np.uint8)
    return image


def test_set(name: str, pieces: dict[str, np.ndarray], identifier: AutoPieceIdentifier, trials: int = None) -> None:
    trials = trials or TRIALS
    rng = random.Random(4)
    errors = 0
    total = 0
    bad_boards = 0
    for trial in range(trials):
        board = chess.Board()
        for _ in range(rng.randrange(0, 70)):
            moves = list(board.legal_moves)
            if not moves:
                break
            board.push(rng.choice(moves))
        theme = THEMES[trial % len(THEMES)]
        image = render_board(board, pieces, BOARD_SIZE, theme)
        extracted = extract_board(image)
        result = identifier.identify(extracted)
        if result is None:
            print(name, "model missing")
            return
        truth = {index: None for index in range(64)}
        for square, piece in board.piece_map().items():
            index = (7 - chess.square_rank(square)) * 8 + chess.square_file(square)
            truth[index] = piece.symbol()
        wrong = 0
        for index in range(64):
            if result.labels[index] != truth[index]:
                wrong += 1
        errors += wrong
        total += 64
        if wrong > 0:
            bad_boards += 1
        if trial < 3 and wrong:
            print(f"  trial {trial}: {wrong} errors, confidence {result.confidence:.2f}")
            for index in range(64):
                if result.labels[index] != truth[index]:
                    print(
                        f"    {chess.square_name(square_for_index(index))}: "
                        f"{truth[index]} -> {result.labels[index]}"
                    )
    print(
        f"{name:18s} accuracy {(1 - errors / total) * 100:6.2f}%  "
        f"bad boards {bad_boards}/{trials}"
    )


def main() -> int:
    identifier = AutoPieceIdentifier()
    if not identifier.available:
        print("no model")
        return 1
    names = sys.argv[1:] or [
        "cburnett",
        "chessnut",
        "cc_neo",
        "cc_classic",
        "cc_glass",
        "chess7",
        "pixel",
        "letter",
        "horsey",
        "seguisym",
    ]
    for name in names:
        root = CACHE / "rendered" / name
        if name.startswith("cc_"):
            root = CACHE / "chesscom" / name[3:]
        pieces = _load_set(root)
        if not pieces:
            print("missing set", name)
            continue
        test_set(name, pieces, identifier)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
