"""Draw the faint background texture: tiny chess pieces, widely spaced, after
the symbols moulded into a game controller.

Writes one seamless tile at 1x and 2x for the desktop app (assets/) and the
extension panel (extension/panel/):

    py -3 tools/make_texture.py
"""

import random
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUTPUTS = (ROOT / "assets", ROOT / "extension" / "panel")

COLUMNS, ROWS = 8, 8  # rows must be even: every other row is shifted
PITCH_X, PITCH_Y = 80, 68  # logical pixels between pieces
PIECE = 18  # logical height of a piece
TURN = 45  # most a piece is turned either way, in degrees
SUPER = 8  # drawn this much larger than the 1x tile, then scaled down
STRENGTH = 5  # opacity of the white shapes, 0-255

# Silhouettes on a 100 x 100 box: ("poly", points) or ("disc", x, y, r), and
# "cut" for a line taken back out.
BASE = ("poly", [(20, 96), (80, 96), (80, 84), (70, 76), (30, 76), (20, 84)])
PIECES = {
    "pawn": [BASE, ("disc", 50, 28, 19), ("poly", [(41, 40), (59, 40), (68, 80), (32, 80)]),
             ("poly", [(30, 44), (70, 44), (70, 53), (30, 53)])],
    "rook": [BASE, ("poly", [(32, 34), (68, 34), (70, 80), (30, 80)]),
             ("poly", [(22, 8), (36, 8), (36, 18), (43, 18), (43, 8), (57, 8), (57, 18), (64, 18),
                       (64, 8), (78, 8), (78, 36), (22, 36)])],
    "bishop": [BASE, ("disc", 50, 9, 8), ("disc", 50, 42, 21),
               ("poly", [(50, 10), (68, 34), (32, 34)]), ("poly", [(40, 56), (60, 56), (68, 80), (32, 80)]),
               ("cut", [(54, 40), (67, 22)], 8)],
    "knight": [BASE, ("poly", [(30, 80), (34, 62), (50, 48), (36, 50), (24, 58), (13, 50), (20, 36), (36, 18),
                               (42, 5), (52, 15), (68, 24), (78, 44), (76, 80)])],
    "queen": [BASE, ("poly", [(14, 26), (32, 48), (36, 16), (50, 44), (64, 16), (68, 48), (86, 26), (72, 80), (28, 80)]),
              ("disc", 14, 23, 8), ("disc", 36, 13, 8), ("disc", 64, 13, 8), ("disc", 86, 23, 8)],
    "king": [BASE, ("poly", [(44, 2), (56, 2), (56, 12), (67, 12), (67, 23), (56, 23), (56, 36), (44, 36), (44, 23),
                             (33, 23), (33, 12), (44, 12)]),
             ("disc", 33, 50, 18), ("disc", 67, 50, 18), ("poly", [(18, 56), (82, 56), (70, 80), (30, 80)]),
             ("poly", [(40, 34), (60, 34), (60, 60), (40, 60)])],
}


def silhouette(name: str, size: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    k = size / 100
    for shape in PIECES[name]:
        if shape[0] == "disc":
            _, x, y, r = shape
            draw.ellipse(((x - r) * k, (y - r) * k, (x + r) * k, (y + r) * k), fill=255)
        elif shape[0] == "cut":
            draw.line([(x * k, y * k) for x, y in shape[1]], fill=0, width=round(shape[2] * k))
        else:
            draw.polygon([(x * k, y * k) for x, y in shape[1]], fill=255)
    return mask


def layout(rng: random.Random) -> list[list[str]]:
    """A piece for every spot, never the same as a touching one."""
    names = list(PIECES)
    grid = [[""] * COLUMNS for _ in range(ROWS)]
    for row in range(ROWS):
        for col in range(COLUMNS):
            shift = -1 if row % 2 == 0 else 1
            near = {grid[row][col - 1], grid[row][(col + 1) % COLUMNS]}
            for other in (row - 1, (row + 1) % ROWS):
                near |= {grid[other][col], grid[other][(col + shift) % COLUMNS]}
            grid[row][col] = rng.choice([n for n in names if n not in near] or names)
    return grid


def tile_mask() -> Image.Image:
    """All the pieces, white on black; what leaves one edge returns at the other."""
    rng = random.Random(64)
    width, height = COLUMNS * PITCH_X * SUPER, ROWS * PITCH_Y * SUPER
    mask = Image.new("L", (width, height), 0)
    size = PIECE * SUPER
    for row, names in enumerate(layout(rng)):
        for col, name in enumerate(names):
            piece = Image.new("L", (size * 2, size * 2), 0)
            piece.paste(silhouette(name, size), (size // 2, size // 2))
            piece = piece.rotate(rng.uniform(-TURN, TURN), resample=Image.Resampling.BICUBIC)
            # Off the tile's edges, so a card's border doesn't cut its first pieces.
            x = round((col + 0.25 + 0.5 * (row % 2)) * PITCH_X * SUPER) - size
            y = round((row + 0.5) * PITCH_Y * SUPER) - size
            for dx in (0, width):
                for dy in (0, height):
                    mask.paste(255, (x + dx, y + dy), piece)
    return mask


def tint(mask: Image.Image, scale: int) -> Image.Image:
    """The mask as barely visible white on transparent, at ``scale``."""
    size = (COLUMNS * PITCH_X * scale, ROWS * PITCH_Y * scale)
    alpha = mask.resize(size, Image.Resampling.BOX).point(lambda v: round(v * STRENGTH / 255))
    out = Image.new("RGBA", size, (255, 255, 255, 0))
    out.putalpha(alpha)
    return out


def main() -> None:
    mask = tile_mask()
    for scale, name in ((1, "texture.png"), (2, "texture@2x.png")):
        image = tint(mask, scale)
        for folder in OUTPUTS:
            image.save(folder / name, optimize=True)
            print(folder / name, image.size, (folder / name).stat().st_size, "bytes")


if __name__ == "__main__":
    main()
