"""Export assets/piece_model.npz for the Chrome extension.

Writes extension/model/piece_model.bin (every tensor as little-endian float32,
back to back) and extension/model/piece_model.json (name, shape and float
offset of each tensor). Run it again whenever the model is retrained:

    uv run --no-project --with numpy python tools/export_piece_model_js.py
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "assets" / "piece_model.npz"
TARGET = ROOT / "extension" / "model"
ORDER = ["c1_w", "c1_b", "c2_w", "c2_b", "c3_w", "c3_b", "c4_w", "c4_b", "f1_w", "f1_b", "f2_w", "f2_b"]


def main() -> None:
    data = np.load(SOURCE, allow_pickle=False)
    TARGET.mkdir(parents=True, exist_ok=True)
    tensors = []
    offset = 0
    chunks = []
    for name in ORDER:
        array = np.ascontiguousarray(data[name].astype("<f4"))
        tensors.append({"name": name, "shape": list(array.shape), "offset": offset})
        offset += array.size
        chunks.append(array.tobytes())
    (TARGET / "piece_model.bin").write_bytes(b"".join(chunks))
    meta = {"source": "assets/piece_model.npz", "dtype": "float32-le", "floats": offset, "tensors": tensors}
    (TARGET / "piece_model.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {offset} floats to {TARGET}")


if __name__ == "__main__":
    main()
