"""Download and render chess piece artwork for training the auto-detector.

This is a development-only helper; none of the source artwork is shipped in the
application. The trained model is stored in ``assets/piece_model.npz``.

The shipped model is trained on every set listed below, the chess.com themes
included, except the ones ``train_piece_model.py`` holds out to measure how well
the model generalises. Only ``FREE_SETS`` is noted as permissively licensed.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import requests

CACHE = Path(tempfile.gettempdir()) / "chess_piece_data"

# Permissively licensed sets.
FREE_SETS = [
    "chessnut",  # Apache-2.0
    "rhosgfx",  # CC0-1.0
    "fantasy",  # MIT
    "spatial",  # MIT
    "celtic",  # MIT
    "kiwen-suwi",  # CC BY 4.0
    "firi",  # CC BY 4.0
    "papercut",  # CC BY 4.0
    "totoy",  # CC BY 4.0
]

# Training diversity. These are not distributed as artwork; only the learned
# weights are shipped. Keep this list explicit so provenance is auditable.
EXTRA_TRAIN_SETS = [
    "cburnett",
    "merida",
    "staunty",
    "maestro",
    "fresca",
    "california",
    "chess7",
    "leipzig",
    "tatiana",
    "dubrovny",
    "anarcandy",
    "horsey",
    "mono",
    "pixel",
    "letter",
]

CHESSCOM_THEMES = [
    "neo",
    "classic",
    "wood",
    "glass",
    "icy_sea",
    "8_bit",
    "bubblegum",
    "marble",
    "metal",
    "neon",
    "newspaper",
    "stone",
    "toy",
    "vintage",
    "high_contrast",
]

PIECES = ["wP", "wN", "wB", "wR", "wQ", "wK", "bP", "bN", "bB", "bR", "bQ", "bK"]
SVG_NAMES = ["wP", "wN", "wB", "wR", "wQ", "wK", "bP", "bN", "bB", "bR", "bQ", "bK"]
FILES = ["wP", "wN", "wB", "wR", "wQ", "wK", "bP", "bN", "bB", "bR", "bQ", "bK"]
CHESSCOM_NAMES = ["wp", "wn", "wb", "wr", "wq", "wk", "bp", "bn", "bb", "br", "bq", "bk"]


def _get(url: str, destination: Path) -> bool:
    if destination.exists() and destination.stat().st_size > 100:
        return True
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        response = requests.get(
            url,
            timeout=30,
            headers={"User-Agent": "DoBetter/1.0 piece trainer"},
        )
        if response.status_code == 200 and len(response.content) > 100:
            destination.write_bytes(response.content)
            return True
    except Exception as exc:
        print("download failed", url, exc)
    return False


def download_lichess(names: list[str]) -> list[str]:
    base = "https://raw.githubusercontent.com/lichess-org/lila/master/public/piece"
    ok: list[str] = []
    for name in names:
        folder = CACHE / "svg" / name
        success = True
        for piece in FILES:
            if not _get(f"{base}/{name}/{piece}.svg", folder / f"{piece}.svg"):
                success = False
        if success:
            ok.append(name)
        else:
            print("skipping incomplete set", name)
    return ok


def download_chesscom(themes: list[str]) -> list[str]:
    base = "https://www.chess.com/chess-themes/pieces"
    ok: list[str] = []
    for theme in themes:
        folder = CACHE / "chesscom" / theme
        success = True
        for piece in CHESSCOM_NAMES:
            if not _get(f"{base}/{theme}/150/{piece}.png", folder / f"{piece}.png"):
                success = False
        if success:
            ok.append(theme)
        else:
            print("skipping incomplete chess.com set", theme)
    return ok


def render_svgs(names: list[str], size: int = 256) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    out_root = CACHE / "rendered"
    for name in names:
        renderer_paths = sorted((CACHE / "svg" / name).glob("*.svg"))
        if not renderer_paths:
            continue
        out_dir = out_root / name
        out_dir.mkdir(parents=True, exist_ok=True)
        for path in renderer_paths:
            renderer = QSvgRenderer(str(path))
            if not renderer.isValid():
                print("invalid svg", path)
                continue
            image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            renderer.render(painter, QRectF(0, 0, size, size))
            painter.end()
            image.save(str(out_dir / f"{path.stem}.png"))


def render_font_set(name: str = "seguisym", size: int = 256) -> None:
    """Render the Windows chess glyphs, another common board style."""
    from PIL import Image, ImageDraw, ImageFont

    font_path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "seguisym.ttf"
    if not font_path.exists():
        return
    out_dir = CACHE / "rendered" / name
    out_dir.mkdir(parents=True, exist_ok=True)
    glyphs = {
        "wP": "\u2659", "wN": "\u2658", "wB": "\u2657", "wR": "\u2656",
        "wQ": "\u2655", "wK": "\u2654", "bP": "\u265f", "bN": "\u265e",
        "bB": "\u265d", "bR": "\u265c", "bQ": "\u265b", "bK": "\u265a",
    }
    font = ImageFont.truetype(str(font_path), int(size * 0.78))
    for piece, glyph in glyphs.items():
        image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        left, top, right, bottom = draw.textbbox((0, 0), glyph, font=font)
        x = (size - (right - left)) / 2 - left
        y = (size - (bottom - top)) / 2 - top
        white = piece[0] == "w"
        fill = (248, 248, 248, 255) if white else (25, 25, 25, 255)
        stroke = (20, 20, 20, 255) if white else (245, 245, 245, 255)
        draw.text((x, y), glyph, font=font, fill=fill, stroke_width=max(2, size // 64), stroke_fill=stroke)
        image.save(out_dir / f"{piece}.png")


def prepare() -> None:
    free = download_lichess(FREE_SETS)
    extra = download_lichess([s for s in EXTRA_TRAIN_SETS if s not in free])
    render_svgs(sorted(set(free + extra)))
    render_font_set("seguisym")
    download_chesscom(CHESSCOM_THEMES)
    print("cache", CACHE)
    print("free", free)
    print("extra", extra)


if __name__ == "__main__":
    prepare()
