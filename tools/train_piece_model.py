"""Train the compact piece classifier used by ``dobetter.piece_id``.

Development only. Run:

    python tools/train_piece_model.py

The resulting ``assets/piece_model.npz`` is a few hundred kilobytes and needs
only NumPy at runtime. Artwork is loaded from the local training cache created
by ``tools/piece_data.py``; it is not copied into the application.
"""

from __future__ import annotations

import math
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dobetter.piece_id import INPUT_SIZE, cell_channels  # noqa: E402
from tools.piece_data import CACHE  # noqa: E402

PIECES = ["wP", "wN", "wB", "wR", "wQ", "wK", "bP", "bN", "bB", "bR", "bQ", "bK"]
LABELS = PIECES
CELL = 96

# A broad sample of board themes. The model sees the piece relative to the
# square, so unusual but distinguishable boards are fine.
BOARD_PAIRS = [
    ((240, 217, 181), (181, 136, 99)),  # lichess brown
    ((238, 238, 210), (118, 150, 86)),  # lichess green
    ((235, 236, 208), (115, 149, 82)),  # chess.com green
    ((222, 227, 230), (140, 162, 173)),  # lichess blue
    ((255, 255, 255), (205, 205, 205)),  # stark
    ((240, 240, 240), (160, 160, 160)),  # grey
    ((232, 195, 158), (166, 123, 91)),  # wood
    ((245, 225, 190), (170, 125, 85)),  # warm wood
    ((210, 190, 160), (120, 90, 65)),  # dark wood
    ((200, 216, 224), (98, 130, 150)),  # steel blue
    ((245, 235, 220), (150, 120, 110)),  # rosewood
    ((225, 210, 235), (135, 115, 160)),  # purple
    ((255, 240, 225), (180, 150, 130)),  # peach
    ((70, 70, 75), (40, 40, 45)),  # dark mode
    ((120, 120, 125), (80, 80, 85)),  # dark grey
    ((205, 230, 205), (120, 170, 120)),  # green pastel
    ((250, 220, 210), (190, 130, 120)),  # coral
    ((230, 230, 180), (150, 150, 100)),  # olive
    ((255, 250, 230), (190, 170, 130)),  # cream
    ((180, 200, 230), (100, 120, 160)),  # sky
]

HIGHLIGHTS = [
    (255, 235, 120),
    (190, 230, 120),
    (170, 210, 255),
    (255, 180, 150),
]


@dataclass
class Sample:
    channels: np.ndarray
    scalars: np.ndarray
    label: int


def _load_set(root: Path) -> dict[str, np.ndarray]:
    images: dict[str, np.ndarray] = {}
    for piece in PIECES:
        candidates = [root / f"{piece}.png", root / f"{piece.lower()}.png"]
        if root.parent.name == "chesscom":
            candidates.insert(0, root / f"{piece[:1].lower()}{piece[1:].lower()}.png")
        path = next((p for p in candidates if p.exists()), None)
        if path is None:
            return {}
        image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if image is None:
            return {}
        if image.shape[2] == 3:
            image = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
        image = cv2.cvtColor(image, cv2.COLOR_BGRA2RGBA)
        images[piece] = image
    return images


def load_sets() -> tuple[dict[str, dict[str, np.ndarray]], dict[str, dict[str, np.ndarray]]]:
    svg_root = CACHE / "rendered"
    cc_root = CACHE / "chesscom"
    sets: dict[str, dict[str, np.ndarray]] = {}
    for folder in sorted(svg_root.iterdir()) if svg_root.exists() else []:
        data = _load_set(folder)
        if data:
            sets[folder.name] = data
    for folder in sorted(cc_root.iterdir()) if cc_root.exists() else []:
        data = _load_set(folder)
        if data:
            sets[f"cc_{folder.name}"] = data
    return sets, sets


TRAIN_HOLDOUT = {
    "alpha",
    "dubrovny",
    "merida",
    "cc_classic",
    "cc_glass",
    "cc_newspaper",
    "cc_vintage",
    "cc_wood",
}


def _square_background(rng: np.random.Generator) -> np.ndarray:
    light, dark = BOARD_PAIRS[int(rng.integers(0, len(BOARD_PAIRS)))]
    base = np.array(light if rng.random() < 0.5 else dark, dtype=np.float32)
    # Hue/brightness variation, plus a gradient and low-frequency texture.
    base *= rng.uniform(0.88, 1.08)
    base += rng.normal(0, 5, 3)
    base = np.clip(base, 15, 245)

    yy, xx = np.mgrid[0:CELL, 0:CELL].astype(np.float32)
    gradient = (xx / CELL - 0.5) * rng.uniform(-18, 18) + (
        yy / CELL - 0.5
    ) * rng.uniform(-18, 18)
    texture = cv2.GaussianBlur(
        rng.normal(0, 12, (CELL, CELL)).astype(np.float32), (0, 0), 5
    )
    texture = np.clip(texture, -18, 18)
    square = base[None, None, :] + gradient[:, :, None] + texture[:, :, None]
    square += rng.normal(0, 2.5, (CELL, CELL, 3))

    # Last-move / selection highlight.
    if rng.random() < 0.20:
        tint = np.array(HIGHLIGHTS[int(rng.integers(0, len(HIGHLIGHTS)))], dtype=np.float32)
        alpha = rng.uniform(0.18, 0.48)
        square = square * (1.0 - alpha) + tint[None, None, :] * alpha
        if rng.random() < 0.35:
            cv2.circle(
                square,
                (CELL // 2, CELL // 2),
                int(CELL * rng.uniform(0.20, 0.32)),
                tuple(float(v) for v in tint * 0.75),
                -1,
                cv2.LINE_AA,
            )
    return np.clip(square, 0, 255).astype(np.uint8)


def _paste_piece(square: np.ndarray, piece: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    h, w = square.shape[:2]
    scale = rng.uniform(0.58, 0.98)
    target = max(8, int(round(h * scale)))
    piece = cv2.resize(piece, (target, target), interpolation=cv2.INTER_AREA)
    if rng.random() < 0.35:
        angle = rng.uniform(-2.2, 2.2)
        matrix = cv2.getRotationMatrix2D((target / 2, target / 2), angle, 1.0)
        rotated = cv2.warpAffine(
            piece,
            matrix,
            (target, target),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(0, 0, 0, 0),
        )
        piece = rotated

    # Drop shadow, common on commercial piece sets.
    if rng.random() < 0.55:
        alpha = piece[:, :, 3].astype(np.float32) / 255.0
        shadow = cv2.GaussianBlur(alpha, (0, 0), rng.uniform(1.0, 3.0))
        shadow = (shadow * rng.uniform(0.18, 0.45) * 255).astype(np.uint8)
        sh = np.zeros((target, target, 4), dtype=np.uint8)
        sh[:, :, 3] = shadow
        sh[:, :, :3] = rng.integers(0, 30, 3)
        dx = int(rng.integers(1, 5))
        dy = int(rng.integers(1, 5))
        x = int((w - target) / 2 + rng.integers(-4, 5)) + dx
        y = int((h - target) / 2 + rng.integers(-4, 5)) + dy
        _alpha_paste(square, sh, x, y)

    x = int((w - target) / 2 + rng.integers(-4, 5))
    y = int((h - target) / 2 + rng.integers(-4, 5))
    return _alpha_paste(square, piece, x, y)


def _alpha_paste(background: np.ndarray, overlay: np.ndarray, x: int, y: int) -> np.ndarray:
    h, w = background.shape[:2]
    oh, ow = overlay.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(w, x + ow), min(h, y + oh)
    if x1 <= x0 or y1 <= y0:
        return background
    sub = overlay[y0 - y : y1 - y, x0 - x : x1 - x].astype(np.float32)
    alpha = sub[:, :, 3:4] / 255.0
    dst = background[y0:y1, x0:x1].astype(np.float32)
    dst = dst * (1.0 - alpha) + sub[:, :, :3] * alpha
    background[y0:y1, x0:x1] = np.clip(dst, 0, 255).astype(np.uint8)
    return background


def make_sample(
    piece: np.ndarray,
    label: int,
    rng: np.random.Generator,
) -> Sample:
    square = _square_background(rng)
    square = _paste_piece(square, piece, rng)

    # Simulate slight grid misalignment and scale error.
    if rng.random() < 0.75:
        pad = int(rng.integers(8, 12))
        dx = int(rng.integers(-3, 4))
        dy = int(rng.integers(-3, 4))
        square = cv2.copyMakeBorder(
            square, pad, pad, pad, pad, cv2.BORDER_REFLECT_101
        )
        x = pad + dx
        y = pad + dy
        square = square[y : y + CELL, x : x + CELL]
    if rng.random() < 0.5:
        zoom = rng.uniform(1.0, 1.06)
        big = cv2.resize(
            square,
            (int(CELL * zoom), int(CELL * zoom)),
            interpolation=cv2.INTER_LINEAR,
        )
        off = max(0, (big.shape[0] - CELL) // 2)
        square = big[off : off + CELL, off : off + CELL]

    if rng.random() < 0.5:
        square = cv2.GaussianBlur(square, (0, 0), rng.uniform(0.3, 0.9))
    # Real boards are often captured at a much smaller cell size and then
    # upscaled by the feature extractor. Simulate that loss of detail.
    if rng.random() < 0.55:
        small = int(CELL * rng.uniform(0.40, 0.82))
        square = cv2.resize(square, (small, small), interpolation=cv2.INTER_AREA)
        square = cv2.resize(square, (CELL, CELL), interpolation=cv2.INTER_LINEAR)
    noise = rng.normal(0, rng.uniform(0.5, 3.0), square.shape)
    square = np.clip(square.astype(np.float32) + noise, 0, 255).astype(np.uint8)

    if rng.random() < 0.35:
        quality = int(rng.integers(45, 92))
        ok, buf = cv2.imencode(".jpg", cv2.cvtColor(square, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, quality])
        if ok:
            square = cv2.cvtColor(cv2.imdecode(buf, cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)

    channels, scalars = cell_channels(square)
    return Sample(channels=channels, scalars=scalars, label=label)


def build_dataset(
    sets: dict[str, dict[str, np.ndarray]],
    names: list[str],
    per_piece: int,
    seed: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    xs: list[np.ndarray] = []
    ss: list[np.ndarray] = []
    ys: list[int] = []
    for name in names:
        pieces = sets[name]
        for label, key in enumerate(PIECES):
            for _ in range(per_piece):
                sample = make_sample(pieces[key], label, rng)
                xs.append((sample.channels * 255).astype(np.uint8))
                ss.append(sample.scalars.astype(np.float16))
                ys.append(label)
    return (
        np.stack(xs).astype(np.uint8),
        np.stack(ss).astype(np.float16),
        np.array(ys, dtype=np.int64),
    )


def main() -> int:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    torch.manual_seed(42)
    np.random.seed(42)

    sets, _ = load_sets()
    train_names = [n for n in sorted(sets) if n not in TRAIN_HOLDOUT]
    eval_names = [n for n in sorted(sets) if n in TRAIN_HOLDOUT]
    print("train sets", train_names)
    print("eval sets", eval_names)

    per_piece = int(os.environ.get("PIECE_SAMPLES", "90"))
    start = time.time()
    x_train, s_train, y_train = build_dataset(sets, train_names, per_piece, 1)
    x_val, s_val, y_val = build_dataset(sets, eval_names, max(20, per_piece // 4), 2)
    print(
        f"dataset: train={len(y_train)} eval={len(y_val)} "
        f"built in {time.time() - start:.1f}s  input={x_train.shape[1:]}"
    )

    class Net(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.conv1 = nn.Conv2d(3, 24, 3, padding=1)
            self.bn1 = nn.BatchNorm2d(24)
            self.conv2 = nn.Conv2d(24, 48, 3, padding=1)
            self.bn2 = nn.BatchNorm2d(48)
            self.conv3 = nn.Conv2d(48, 96, 3, padding=1)
            self.bn3 = nn.BatchNorm2d(96)
            self.conv4 = nn.Conv2d(96, 128, 3, padding=1)
            self.bn4 = nn.BatchNorm2d(128)
            self.fc1 = nn.Linear(128 + 12, 96)
            self.fc2 = nn.Linear(96, 12)

        def forward(self, x: torch.Tensor, s: torch.Tensor) -> torch.Tensor:
            x = F.max_pool2d(F.relu(self.bn1(self.conv1(x))), 2)
            x = F.max_pool2d(F.relu(self.bn2(self.conv2(x))), 2)
            x = F.max_pool2d(F.relu(self.bn3(self.conv3(x))), 2)
            x = F.max_pool2d(F.relu(self.bn4(self.conv4(x))), 2)
            x = x.mean(dim=(2, 3))
            x = torch.cat([x, s], dim=1)
            x = F.relu(self.fc1(x))
            return self.fc2(x)

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print("device", device)
    net = Net().to(device)
    optimizer = torch.optim.AdamW(net.parameters(), lr=2e-3, weight_decay=1e-4)
    epochs = int(os.environ.get("PIECE_EPOCHS", "18"))
    batch = 128
    steps = math.ceil(len(y_train) / batch)
    scheduler = torch.optim.lr_scheduler.OneCycleLR(
        optimizer, max_lr=2e-3, total_steps=epochs * steps, pct_start=0.25
    )
    criterion = nn.CrossEntropyLoss(label_smoothing=0.04)

    xt = torch.from_numpy(x_train).float() / 255.0
    st = torch.from_numpy(s_train.astype(np.float32))
    yt = torch.from_numpy(y_train)
    xv = torch.from_numpy(x_val).float() / 255.0
    sv = torch.from_numpy(s_val.astype(np.float32))
    yv = torch.from_numpy(y_val)

    best_val = -1.0
    best_state: dict[str, torch.Tensor] = {}
    for epoch in range(epochs):
        net.train()
        order = torch.randperm(len(yt))
        total_loss = 0.0
        correct = 0
        for i in range(0, len(order), batch):
            idx = order[i : i + batch]
            xb = xt[idx].to(device)
            sb = st[idx].to(device)
            yb = yt[idx].to(device)
            optimizer.zero_grad()
            out = net(xb, sb)
            loss = criterion(out, yb)
            loss.backward()
            optimizer.step()
            scheduler.step()
            total_loss += float(loss.detach()) * len(idx)
            correct += int((out.argmax(dim=1) == yb).sum())

        net.eval()
        with torch.no_grad():
            # Evaluate in chunks to keep memory bounded.
            preds = []
            for i in range(0, len(yv), 512):
                out = net(xv[i : i + 512].to(device), sv[i : i + 512].to(device))
                preds.append(out.argmax(dim=1).cpu())
            pred = torch.cat(preds)
            val_acc = float((pred == yv).float().mean())
        train_acc = correct / len(yt)
        print(
            f"epoch {epoch + 1:02d}/{epochs}  loss {total_loss / len(yt):.4f}  "
            f"train {train_acc * 100:.2f}%  held-out {val_acc * 100:.2f}%"
        )
        if val_acc > best_val:
            best_val = val_acc
            best_state = {k: v.detach().cpu().clone() for k, v in net.state_dict().items()}

    net.load_state_dict(best_state)
    net.eval()
    print(f"best held-out accuracy: {best_val * 100:.2f}%")

    # Per-set held-out report.
    with torch.no_grad():
        out = net(xv.to(device), sv.to(device)).argmax(dim=1).cpu().numpy()
    start = 0
    for name in eval_names:
        count = per_piece * 12 if per_piece >= 20 else max(20, per_piece // 4) * 12
        # build_dataset generated max(20, per_piece // 4) samples per piece.
        count = max(20, per_piece // 4) * 12
        chunk = out[start : start + count]
        truth = y_val[start : start + count]
        if len(truth):
            print(f"  {name:18s} {(chunk == truth).mean() * 100:6.2f}%")
        start += count

    # Fold batch norm into the convolution weights and export the exact format
    # used by PieceModel.forward.
    def folded(state, prefix):
        weight = state[f"{prefix}.weight"].numpy().astype(np.float32)
        gamma = state[f"{prefix}_bn.weight"].numpy() if f"{prefix}_bn.weight" in state else None
        return weight, gamma

    export: dict[str, np.ndarray] = {}
    pairs = [
        ("conv1", "bn1", "c1"),
        ("conv2", "bn2", "c2"),
        ("conv3", "bn3", "c3"),
        ("conv4", "bn4", "c4"),
    ]
    state = best_state
    running_scale = 1.0
    for conv_name, bn_name, out_name in pairs:
        weight = state[f"{conv_name}.weight"].numpy().astype(np.float32)
        conv_bias = state[f"{conv_name}.bias"].numpy().astype(np.float32)
        gamma = state[f"{bn_name}.weight"].numpy().astype(np.float32)
        beta = state[f"{bn_name}.bias"].numpy().astype(np.float32)
        mean = state[f"{bn_name}.running_mean"].numpy().astype(np.float32)
        var = state[f"{bn_name}.running_var"].numpy().astype(np.float32)
        scale = gamma / np.sqrt(var + 1e-5)
        export[f"{out_name}_w"] = weight * scale[:, None, None, None]
        export[f"{out_name}_b"] = (conv_bias - mean) * scale + beta
    export["f1_w"] = state["fc1.weight"].numpy().astype(np.float32)
    export["f1_b"] = state["fc1.bias"].numpy().astype(np.float32)
    export["f2_w"] = state["fc2.weight"].numpy().astype(np.float32)
    export["f2_b"] = state["fc2.bias"].numpy().astype(np.float32)

    out_path = ROOT / "assets" / "piece_model.npz"
    np.savez_compressed(out_path, **export)
    print("saved", out_path, f"{out_path.stat().st_size / 1024:.0f} KB")

    # Verify that the NumPy implementation matches PyTorch on a validation
    # batch, then report its accuracy. This catches export mistakes.
    from dobetter.piece_id import PieceModel

    model = PieceModel(out_path)
    logits = model.forward(x_val[:512].astype(np.float32) / 255.0, s_val[:512].astype(np.float32))
    np_pred = logits.argmax(axis=1)
    with torch.no_grad():
        torch_pred = net(xv[:512].to(device), sv[:512].to(device)).argmax(dim=1).cpu().numpy()
    print("numpy/pytorch agreement", float((np_pred == torch_pred).mean() * 100), "%")
    print("numpy held-out accuracy", float((np_pred == y_val[:512]).mean() * 100), "%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
