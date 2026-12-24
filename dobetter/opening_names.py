"""Opening names for board positions.

The names come from the lichess-org/chess-openings list (public domain, CC0),
converted to ``assets/openings.tsv``: one line per position, keyed by its EPD
(the FEN without the move counters), so a transposition into a named line is
recognised too.
"""

from __future__ import annotations

import logging
import threading
from typing import Iterable, Optional

import chess

from .config import resource_path

log = logging.getLogger(__name__)

_lock = threading.Lock()
_table: Optional[dict[str, tuple[str, str]]] = None


def _load() -> dict[str, tuple[str, str]]:
    global _table
    with _lock:
        if _table is not None:
            return _table
        table: dict[str, tuple[str, str]] = {}
        try:
            text = resource_path("assets/openings.tsv").read_text(encoding="utf-8")
        except OSError as exc:
            log.info("No opening names: %s", exc)
            text = ""
        for line in text.splitlines():
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) >= 3:
                table[parts[0]] = (parts[1], parts[2])
        _table = table
        return table


def lookup(board: chess.Board) -> Optional[tuple[str, str]]:
    """(ECO code, name) of the position on ``board``, or None."""
    try:
        return _load().get(board.epd())
    except Exception:
        return None


def is_book(board: chess.Board) -> bool:
    return lookup(board) is not None


def deepest(boards: Iterable[chess.Board]) -> Optional[tuple[str, str]]:
    """The name of the last position in ``boards`` that has one."""
    found = None
    for board in boards:
        hit = lookup(board)
        if hit is not None:
            found = hit
    return found


def count() -> int:
    return len(_load())
