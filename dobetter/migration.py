"""Move Chess Helper's settings folder to DoBetter's.

Chess Helper kept its files in %APPDATA%\\ChessHelper (~/.chesshelper without
APPDATA). DoBetter uses %APPDATA%\\DoBetter (~/.dobetter). On the first start
after the rename, before anything else touches either folder:

1. The old folder is copied into a temporary folder next to the new one, the
   copy is checked file by file, paths in config.json that pointed into the
   old folder are pointed at the new one, and only then is the copy renamed
   into place. The old folder is not changed.
2. Once the window is up, the app asks whether to delete the old folder
   (``pending_cleanup``/``delete_old_folder``/``keep_old_folder``). It asks
   once; "keep" is remembered.

If copying fails, DoBetter works from the old folder for that session and
tries again on the next start. Nothing is deleted without the person's yes.
"""

from __future__ import annotations

import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from .config import APP_ID, LEGACY_APP_ID, data_folder, use_data_folder

# Kept in the new folder: whether the old one still needs a decision.
STATE_FILE = "old-chess-helper-folder.json"
ASK, KEPT, DELETED = "ask", "kept", "deleted"


@dataclass
class Migration:
    old: Path
    new: Path
    copied: bool
    error: str = ""


def _same_path_text(a: str, b: str) -> bool:
    return a.lower() == b.lower() if sys.platform == "win32" else a == b


def _moved(value: str, old: Path, new: Path) -> str:
    """``value`` with a leading ``old`` folder replaced by ``new``."""
    for prefix in {str(old), old.as_posix()}:
        head, rest = value[: len(prefix)], value[len(prefix):]
        if _same_path_text(head, prefix) and (not rest or rest[0] in "\\/"):
            return str(new) + rest
    return value


def _rewrite(data: Any, old: Path, new: Path) -> Any:
    if isinstance(data, dict):
        return {k: _rewrite(v, old, new) for k, v in data.items()}
    if isinstance(data, list):
        return [_rewrite(v, old, new) for v in data]
    if isinstance(data, str):
        return _moved(data, old, new)
    return data


def _files(root: Path) -> dict[str, int]:
    return {p.relative_to(root).as_posix(): p.stat().st_size for p in root.rglob("*") if p.is_file()}


def _write_state(folder: Path, status: str, old: Path) -> None:
    (folder / STATE_FILE).write_text(
        json.dumps({"old_folder": str(old), "status": status}, indent=2), encoding="utf-8"
    )


def _read_state(folder: Path) -> dict:
    try:
        return json.loads((folder / STATE_FILE).read_text(encoding="utf-8"))
    except Exception:
        return {}


def migrate() -> Optional[Migration]:
    """Copy the old folder to the new one if that hasn't happened yet.

    Must run before anything creates the new folder (logging, config).
    Returns None when there is nothing to do.
    """
    old, new = data_folder(LEGACY_APP_ID), data_folder(APP_ID)
    if old == new or not old.is_dir() or new.exists():
        return None
    staging = new.with_name(new.name + ".copying")
    try:
        if staging.exists():
            shutil.rmtree(staging)  # left over from an interrupted attempt
        shutil.copytree(old, staging)
        source, copy = _files(old), _files(staging)
        differ = sorted(k for k in set(source) | set(copy) if source.get(k) != copy.get(k))
        if differ:
            raise OSError(f"the copy is incomplete ({len(differ)} file(s) differ, e.g. {differ[0]})")
        config = staging / "config.json"
        if config.exists():
            data = json.loads(config.read_text(encoding="utf-8"))
            config.write_text(json.dumps(_rewrite(data, old, new), indent=2), encoding="utf-8")
        _write_state(staging, ASK, old)
        staging.rename(new)
    except Exception as exc:
        shutil.rmtree(staging, ignore_errors=True)
        use_data_folder(old)
        return Migration(old, new, copied=False, error=str(exc) or exc.__class__.__name__)
    return Migration(old, new, copied=True)


def pending_cleanup() -> Optional[Path]:
    """The old folder, if it was copied and nobody has decided about it yet."""
    old, new = data_folder(LEGACY_APP_ID), data_folder(APP_ID)
    if old == new or not old.is_dir() or not new.is_dir():
        return None
    return old if _read_state(new).get("status") == ASK else None


def keep_old_folder() -> None:
    _write_state(data_folder(APP_ID), KEPT, data_folder(LEGACY_APP_ID))


def delete_old_folder() -> str:
    """Delete the old folder. Returns "" on success, otherwise the reason."""
    old, new = data_folder(LEGACY_APP_ID), data_folder(APP_ID)
    # Only ever the old Chess Helper folder, and only once the copy exists.
    if old == new or old.name.lower().lstrip(".") != LEGACY_APP_ID.lower() or not (new / STATE_FILE).exists():
        return "the old folder could not be identified safely"
    try:
        shutil.rmtree(old)
    except Exception as exc:
        return str(exc) or exc.__class__.__name__
    _write_state(new, DELETED, old)
    return ""
