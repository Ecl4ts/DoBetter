"""Leela Chess Zero (Lc0) and its networks: what to download and where it lives.

Lc0 is one program that plays with whatever network it is given. The large
networks make it a strong engine that runs on the graphics card; the small
Maia networks (CSSLab) were trained on people's games and predict the move a
player of a certain rating would make.

Everything is fetched from its own publisher when the user asks for it in
Settings (lc0_download.py) and kept in the settings folder. Nothing is
shipped with DoBetter.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import chess.engine

from .config import MAIA_RATINGS, EngineConfig, appdata_dir

VERSION = "v0.32.1"


@dataclass(frozen=True)
class Item:
    """One file to download; its size and checksum are verified afterwards."""

    label: str
    url: str
    size: int
    # "" = the publisher gives none and it was never pinned. The size and the
    # checksum inside the .gz still have to match.
    sha256: str = ""

    @property
    def file(self) -> str:
        return self.url.rsplit("/", 1)[1]


# The build for any DirectX 12 graphics card (AMD, Intel or NVIDIA). It uses
# the DirectML that comes with Windows.
PROGRAM = Item(
    "Lc0",
    f"https://github.com/LeelaChessZero/lc0/releases/download/{VERSION}/lc0-{VERSION}-windows-onnx-dml.zip",
    25_410_041,
    "86aac242b3a1c6986d02acc33b8cc64175b11a21b6941c62443c07fa18ac7539",
)

_NETWORKS_URL = "https://storage.lczero.org/files/networks-contrib/"
NETWORKS = {
    "small": Item("small network", _NETWORKS_URL + "t1-256x10-distilled-swa-2432500.pb.gz", 37_118_673),
    "medium": Item(
        "medium network",
        _NETWORKS_URL + "t1-512x15x8h-distilled-swa-3395000.pb.gz",
        149_758_071,
        "1fdb1519e5b02e03f1d9201ec8eb95f640e32cc6459a4f14c0eab6890dc097e8",
    ),
    "large": Item("large network", _NETWORKS_URL + "BT3-768x15x24h-swa-2790000.pb.gz", 190_937_780),
}

_MAIA_FILES = {
    1100: (1_313_193, "e1cf1cd0c96b8a4fa6a275f4b9fd54ed1ffebf9fe44641b9fceded310e9619c4"),
    1200: (1_249_692, "ead4ba953f233ae732999ebc1e2b675378148527ebcfad2f0acbc5e4c224d98e"),
    1300: (1_244_431, "36195f87bf4761834baa0bf87472b18509a7261a9d7d6f1a8443261369a733f2"),
    1400: (1_328_977, "d5353ea6766356dad2d28920c6692f37a5f30963767f1a3105d33b4d0af011e8"),
    1500: (1_258_199, "35ab6f20421d59e1df3b17c5a5016947af4c6761368ef84044a9a9c7619a9a00"),
    1600: (1_313_870, "d2c9e5948581acf4b9fc0b1e720c5dc0fe64ce80cfc4a239d3f8a42e1176c876"),
    1700: (1_313_415, "d277eacd792d340a30abb464dc65127254e65cac57abca17facc469889b96478"),
    1800: (1_289_431, "0031ad7c4256b1fd09fbebd28418d644d68b26cd2a45df4967ccf5c7ec9c4965"),
    1900: (1_262_607, "e2f565f42d7cd9f122557e6dc4eb84e5bbaedceda1d404dc485d3611c7c97a12"),
}
MAIA = {
    rating: Item(
        f"Maia {rating}",
        f"https://github.com/CSSLab/maia-chess/releases/download/v1.0/maia-{rating}.pb.gz",
        *_MAIA_FILES[rating],
    )
    for rating in MAIA_RATINGS
}


# The pages the files come from, to show before downloading.
PROGRAM_PAGE = "https://github.com/LeelaChessZero/lc0/releases"
NETWORKS_PAGE = _NETWORKS_URL
MAIA_PAGE = "https://github.com/CSSLab/maia-chess"


def folder() -> Path:
    return appdata_dir() / "lc0"


def program_folder() -> Path:
    return folder() / VERSION


def network_path(item: Item) -> Path:
    return folder() / "networks" / item.file


def program_downloadable() -> bool:
    """Whether Lc0 has a ready-made build for this system. Elsewhere it comes
    from a package manager and is found on the PATH."""
    return sys.platform == "win32"


def find_lc0() -> str:
    """The Lc0 program: the downloaded copy, else one on the PATH ("" if none)."""
    own = program_folder() / "lc0.exe"
    if own.is_file():
        return str(own)
    return shutil.which("lc0") or ""


def has_network(item: Item) -> bool:
    try:
        return network_path(item).stat().st_size == item.size
    except OSError:
        return False


def missing(items: list[Item]) -> list[Item]:
    """What still has to be downloaded before these networks can be used."""
    program = [PROGRAM] if program_downloadable() and not find_lc0() else []
    return program + [item for item in items if not has_network(item)]


class _Protocol(chess.engine.UciProtocol):
    """Lc0 answers "error …" when it cannot use its network or the graphics
    card, and then never finishes the search. Ending it there makes the search
    fail at once instead of hanging."""

    problem = ""

    def line_received(self, line: str) -> None:
        if line.startswith("error"):
            self.problem = line[len("error"):].strip(" :.")
            self.transport.kill()


def start(path: str, timeout: float, **popen_args) -> chess.engine.SimpleEngine:
    # Lc0 prints a banner and its log to stderr.
    return chess.engine.SimpleEngine.popen(
        _Protocol, path, timeout=timeout, stderr=subprocess.DEVNULL, **popen_args
    )


def problem(engine: Optional[chess.engine.SimpleEngine]) -> str:
    """What Lc0 itself said went wrong ("" if nothing)."""
    return getattr(engine.protocol, "problem", "") if engine is not None else ""


def lc0_ready(cfg: EngineConfig) -> bool:
    return has_network(NETWORKS[cfg.lc0_network]) and bool(find_lc0())


def maia_ready(rating: int) -> bool:
    return has_network(MAIA[rating]) and bool(find_lc0())
