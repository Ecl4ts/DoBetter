from __future__ import annotations

from pathlib import Path

import chess
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from dobetter.vision import GLYPHS

FONT_PATH = Path(r"C:\Windows\Fonts\seguisym.ttf")
LIGHT = (240, 217, 181)
DARK = (181, 136, 99)


def render_board(board: chess.Board, size: int = 512) -> np.ndarray:
    font = ImageFont.truetype(str(FONT_PATH), int(size * 0.102))
    image = Image.new("RGB", (size, size), LIGHT)
    draw = ImageDraw.Draw(image)
    cell = size // 8
    for row in range(8):
        for col in range(8):
            draw.rectangle(
                [col * cell, row * cell, (col + 1) * cell - 1, (row + 1) * cell - 1],
                fill=LIGHT if (row + col) % 2 == 0 else DARK,
            )
    pad_x = max(2, int(size * 0.012))
    pad_y = max(1, int(size * 0.008))
    stroke = max(1, int(size * 0.004))
    for square, piece in board.piece_map().items():
        col = chess.square_file(square)
        row = 7 - chess.square_rank(square)
        glyph = GLYPHS[piece.symbol()]
        if piece.color == chess.WHITE:
            draw.text(
                (col * cell + pad_x, row * cell + pad_y),
                glyph,
                font=font,
                fill=(250, 250, 250),
                stroke_width=stroke,
                stroke_fill=(20, 20, 20),
            )
        else:
            draw.text(
                (col * cell + pad_x, row * cell + pad_y),
                glyph,
                font=font,
                fill=(20, 20, 20),
                stroke_width=stroke,
                stroke_fill=(245, 245, 245),
            )
    return np.array(image)


def render_screen(
    board: chess.Board,
    board_size: int = 600,
    screen_size: tuple[int, int] = (1600, 1000),
) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    sw, sh = screen_size
    x = (sw - board_size) // 2
    y = (sh - board_size) // 2
    screen = np.full((sh, sw, 3), 38, dtype=np.uint8)
    board_image = render_board(board, board_size)
    screen[y : y + board_size, x : x + board_size] = board_image
    return screen, (x, y, board_size, board_size)
