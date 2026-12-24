from pathlib import Path
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dobetter.piece_id import cell_channels
from tools.piece_data import CACHE
from tools.train_piece_model import PIECES, _load_set, make_sample

rng = np.random.default_rng(7)
sets = {}
for name in ("cburnett", "chessnut", "cc_neo", "cc_glass", "letter", "horsey"):
    root = CACHE / "rendered" / name
    if name.startswith("cc_"):
        root = CACHE / "chesscom" / name[3:]
    sets[name] = _load_set(root)

cell = 96
pad = 8
label_h = 20
cols = 4
sheet = Image.new("RGB", (len(PIECES) * (cell + pad) + pad, len(sets) * (cell + label_h + pad) + pad), (35, 35, 35))
d = ImageDraw.Draw(sheet)
for row, (name, pieces) in enumerate(sets.items()):
    y = pad + row * (cell + label_h + pad)
    d.text((pad, y), name, fill=(220, 220, 220))
    for col, key in enumerate(PIECES):
        sample = make_sample(pieces[key], col, rng)
        ch, sc = sample.channels, sample.scalars
        rgb = np.stack([ch[0], ch[2], np.clip(ch[1], 0, 1)], axis=2)
        rgb = (rgb * 255).astype(np.uint8)
        view = cv2.resize(rgb, (cell, cell), interpolation=cv2.INTER_NEAREST)
        x = pad + col * (cell + pad)
        sheet.paste(Image.fromarray(view), (x, y + label_h))
        d.text((x + 2, y + label_h + cell + 2), key, fill=(180, 220, 180))
sheet.save("tools/sample_channels.png")
print("saved tools/sample_channels.png")
