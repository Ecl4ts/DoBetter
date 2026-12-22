"""Write reference data for the Chrome extension's parity tests.

Renders a few synthetic boards, runs them through the desktop app's Python
vision code and stores the inputs and results in extension/tests/fixtures/.
The Node tests (extension/tests/vision.test.mjs) run the same images through
the JavaScript port and compare.

    uv run --no-project --with numpy --with opencv-python-headless \
        --with python-chess --with pillow python tools/export_js_fixtures.py
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import chess
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from chess_helper.board_locator import _grid_score, canonical_board, refine_board_rect, warp_board  # noqa: E402
from chess_helper.piece_id import AutoPieceIdentifier, cell_channels  # noqa: E402
from chess_helper.vision import (  # noqa: E402
    GLYPHS,
    TemplateLibrary,
    cluster_occupied,
    extract_board,
    orientation_score,
    start_position_labels,
    start_position_upside_down,
)

OUT = ROOT / "extension" / "tests" / "fixtures"
FONTS = [
    "/usr/share/fonts/gnu-free/FreeSerif.otf",
    "/usr/share/fonts/noto/NotoSansSymbols2-Regular.ttf",
    r"C:\Windows\Fonts\seguisym.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
]
LABEL_FONTS = [
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    "/Library/Fonts/Arial Bold.ttf",
]
LIGHT = (238, 238, 210)
DARK = (118, 150, 86)


def font_path() -> str:
    for path in FONTS:
        if Path(path).exists():
            return path
    raise SystemExit("No font with chess glyphs found; add one to FONTS.")


def render_board(board: chess.Board, size: int, flipped: bool) -> Image.Image:
    font = ImageFont.truetype(font_path(), int(size * 0.11))
    image = Image.new("RGB", (size, size), LIGHT)
    draw = ImageDraw.Draw(image)
    cell = size / 8
    for row in range(8):
        for col in range(8):
            draw.rectangle(
                [round(col * cell), round(row * cell), round((col + 1) * cell) - 1, round((row + 1) * cell) - 1],
                fill=LIGHT if (row + col) % 2 == 0 else DARK,
            )
    for square, piece in board.piece_map().items():
        col = chess.square_file(square)
        row = 7 - chess.square_rank(square)
        if flipped:
            col, row = 7 - col, 7 - row
        glyph = GLYPHS[piece.symbol().lower()]  # the solid silhouette, coloured below
        x = (col + 0.5) * cell
        y = (row + 0.5) * cell
        white = piece.color == chess.WHITE
        draw.text(
            (x, y),
            glyph,
            font=font,
            anchor="mm",
            fill=(250, 250, 250) if white else (30, 30, 30),
            stroke_width=max(1, int(size * 0.004)),
            stroke_fill=(20, 20, 20) if white else (230, 230, 230),
        )
    return image


def add_coordinates(image: Image.Image, flipped: bool) -> Image.Image:
    """Print the ranks down the left edge and the files along the bottom, in
    the corner of each square and the other square colour, as sites do."""
    path = next((p for p in LABEL_FONTS if Path(p).exists()), None)
    if path is None:
        raise SystemExit("No bold sans font found; add one to LABEL_FONTS.")
    cell = image.size[0] / 8
    font = ImageFont.truetype(path, max(8, round(cell * 0.24)))
    draw = ImageDraw.Draw(image)
    files = "hgfedcba" if flipped else "abcdefgh"
    ranks = "12345678" if flipped else "87654321"
    for row in range(8):
        fill = DARK if row % 2 == 0 else LIGHT
        draw.text((round(cell * 0.05), round(row * cell + cell * 0.03)), ranks[row], font=font, fill=fill, anchor="lt")
    for col in range(8):
        fill = DARK if (7 + col) % 2 == 0 else LIGHT
        draw.text((round((col + 1) * cell - cell * 0.05), round(8 * cell - cell * 0.03)), files[col], font=font, fill=fill, anchor="rs")
    return image


def render_screen(
    board: chess.Board, board_size: int, flipped: bool, screen=(900, 760), at=(140, 90), coordinates=False
) -> tuple[np.ndarray, list[int]]:
    page = Image.new("RGB", screen, (49, 46, 43))
    draw = ImageDraw.Draw(page)
    draw.rectangle([0, 0, screen[0], 40], fill=(38, 36, 33))
    draw.rectangle([at[0] - 6, at[1] - 6, at[0] + board_size + 5, at[1] + board_size + 5], fill=(60, 58, 54))
    image = render_board(board, board_size, flipped)
    page.paste(add_coordinates(image, flipped) if coordinates else image, at)
    return np.array(page), [at[0], at[1], board_size, board_size]


class Packer:
    def __init__(self) -> None:
        self.chunks: list[bytes] = []
        self.index: dict[str, dict] = {}
        self.offset = 0

    def add(self, name: str, array: np.ndarray) -> None:
        data = np.ascontiguousarray(array, dtype="<f4")
        self.index[name] = {"offset": self.offset, "shape": list(data.shape)}
        self.offset += data.size
        self.chunks.append(data.tobytes())

    def write(self, stem: str, meta: dict) -> None:
        (OUT / f"{stem}.bin.gz").write_bytes(gzip.compress(b"".join(self.chunks), mtime=0))
        meta["arrays"] = self.index
        (OUT / f"{stem}.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")


def export(stem: str, fen: str, board_size: int, flipped: bool) -> None:
    board = chess.Board(fen)
    screen, rect = render_screen(board, board_size, flipped)
    (OUT / f"{stem}.screen.rgb.gz").write_bytes(gzip.compress(screen.tobytes(), mtime=0))

    pad = 12
    area = screen[rect[1] - pad : rect[1] + rect[3] + pad, rect[0] - pad : rect[0] + rect[2] + pad]
    nudged = (pad + 3, pad - 2, rect[2] - 4, rect[3] + 3)
    refined = refine_board_rect(area, nudged)

    warped = canonical_board(warp_board(screen, rect), flipped)
    extracted = extract_board(warped)
    packer = Packer()
    packer.add("warped", warped.astype(np.float32))

    cells = []
    for f in extracted.features:
        packer.add(f"mask{f.index}", f.mask)
        packer.add(f"edge{f.index}", f.edge)
        packer.add(f"thumb{f.index}", f.thumb.astype(np.float32))
        cells.append(
            {
                "index": f.index,
                "occupancy": f.occupancy,
                "lum": f.lum,
                "color": [float(v) for v in f.color],
                "edge_energy": f.edge_energy,
            }
        )

    occupied = [f for f in extracted.features if f.occupied()]
    for f in occupied[:6]:
        ch, sc = cell_channels(f.thumb)
        packer.add(f"channels{f.index}", ch)
        packer.add(f"scalars{f.index}", sc)

    auto = AutoPieceIdentifier().identify(extracted)
    packer.add("probs", auto.probabilities)

    groups, _ = cluster_occupied(extracted.features, 0.95)
    library = TemplateLibrary()
    start = start_position_labels(extracted.features)
    if start:
        indices = sorted(start)
        library.add([extracted.features[i] for i in indices], [start[i] for i in indices])
    else:
        library.add(occupied, [auto.labels[f.index] for f in occupied])
    classification = library.classify(extracted.features, 0.70)

    meta = {
        "fen": fen,
        "flipped": flipped,
        "screen": [int(screen.shape[1]), int(screen.shape[0])],
        "rect": rect,
        "refine": {"area": [rect[0] - pad, rect[1] - pad, rect[2] + 2 * pad, rect[3] + 2 * pad], "nudged": list(nudged), "result": list(refined) if refined else None},
        "grid_score": _grid_score(warp_board(screen, rect)),
        "cells": cells,
        "channel_cells": [f.index for f in occupied[:6]],
        "auto": {"labels": auto.labels, "confidence": auto.confidence, "rows": auto.row_indices},
        "groups": groups,
        "start_labels": {str(k): v for k, v in start.items()} if start else None,
        "upside_down": start_position_upside_down(extracted.features),
        "orientation": list(orientation_score(auto.labels)),
        "classify": [
            {"label": c.label, "score": c.score, "margin": c.margin} for c in classification.cells
        ],
    }
    packer.write(stem, meta)
    print(stem, "auto confidence", round(auto.confidence, 3), "refined", refined)


def export_screen(stem: str, fen: str, board_size: int, flipped: bool) -> None:
    """Only the page (with coordinates on the board), for the orientation
    tests of the coordinate reader and the controller."""
    screen, rect = render_screen(chess.Board(fen), board_size, flipped, coordinates=True)
    (OUT / f"{stem}.screen.rgb.gz").write_bytes(gzip.compress(screen.tobytes(), mtime=0))
    meta = {"fen": fen, "flipped": flipped, "screen": [screen.shape[1], screen.shape[0]], "rect": rect}
    (OUT / f"{stem}.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    export("start", chess.STARTING_FEN, 560, False)
    export("middlegame", "r1bq1rk1/pp2bppp/2n1pn2/3p4/2PP4/2N1PN2/PP1B1PPP/R2QKB1R w KQ - 0 8", 600, False)
    export("flipped", "2r2rk1/1b2qppp/p3pn2/1p6/3P4/P1NB1Q2/1P3PPP/2R2RK1 b - - 0 18", 480, True)
    # A pawn endgame whose pieces could be read from either side.
    export_screen("endgame_white", "8/5p2/5p2/5P2/5KP1/7k/8/8 b - - 0 50", 480, False)
    export_screen("endgame_black", "8/5p2/5p2/5P2/5KP1/7k/8/8 b - - 0 50", 480, True)


if __name__ == "__main__":
    main()
