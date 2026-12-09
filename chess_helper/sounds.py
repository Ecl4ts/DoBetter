"""Notification sounds: the bundled set, the user's own files, and playback.

A sound is named by a key:

* ``"none"`` - silent
* ``"windows"`` - the Windows notification sound
* ``"<stem>"`` - a bundled file, ``assets/sounds/<stem>.wav`` (the notification
  sounds from OpenCode, MIT-licensed)
* ``"user:<file name>"`` - a file in ``%APPDATA%\\DoBetter\\sounds``; Settings
  copies custom sounds there so they keep working if the original moves.

Playback goes through Windows MCI, which handles WAV, MP3 and WMA, lets
sounds overlap and has a volume control. Opened files are kept open so
replaying is instant. If MCI fails, WAV files fall back to PlaySound.
"""

from __future__ import annotations

import logging
import re
import shutil
import sys
from pathlib import Path
from typing import Optional

from .config import appdata_dir, resource_path

log = logging.getLogger(__name__)

USER_PREFIX = "user:"
USER_EXTENSIONS = (".wav", ".mp3", ".wma")
_FAMILIES = {
    "staplebops": "Staple bop",
    "bip-bop": "Bip-bop",
    "yup": "Yup",
    "alert": "Alert",
    "nope": "Nope",
}
_FAMILY_ORDER = list(_FAMILIES)
_STEM_RE = re.compile(r"^([a-z-]+?)-(\d+)$")


def bundled_dir() -> Path:
    return resource_path("assets/sounds")


def user_dir(create: bool = False) -> Path:
    path = appdata_dir() / "sounds"
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def _bundled_label(stem: str) -> str:
    m = _STEM_RE.match(stem)
    if not m:
        return stem
    family, number = m.group(1), int(m.group(2))
    return f"{_FAMILIES.get(family, family.replace('-', ' ').capitalize())} {number}"


def bundled_sounds() -> list[tuple[str, str]]:
    """(key, label) for every bundled sound, grouped by family."""
    stems = [p.stem for p in bundled_dir().glob("*.wav")]

    def order(stem: str) -> tuple[int, str, int]:
        m = _STEM_RE.match(stem)
        if not m:
            return (len(_FAMILY_ORDER), stem, 0)
        family = m.group(1)
        rank = _FAMILY_ORDER.index(family) if family in _FAMILY_ORDER else len(_FAMILY_ORDER)
        return (rank, family, int(m.group(2)))

    return [(stem, _bundled_label(stem)) for stem in sorted(stems, key=order)]


def user_sounds() -> list[tuple[str, str]]:
    """(key, label) for the user's own files, by name."""
    folder = user_dir()
    if not folder.is_dir():
        return []
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in USER_EXTENSIONS]
    return [(USER_PREFIX + p.name, p.stem) for p in sorted(files, key=lambda p: (p.stem.lower(), p.name.lower()))]


def is_valid_key(key: object) -> bool:
    if not isinstance(key, str):
        return False
    if key in ("none", "windows"):
        return True
    if key.startswith(USER_PREFIX):
        name = key[len(USER_PREFIX):]
        return bool(name) and Path(name).name == name and Path(name).suffix.lower() in USER_EXTENSIONS
    return bool(re.fullmatch(r"[a-z0-9-]+", key)) and (bundled_dir() / f"{key}.wav").is_file()


def sound_path(key: str) -> Optional[Path]:
    """File for a key, or None for "none" / "windows" / a missing file."""
    if key in ("none", "windows") or not is_valid_key(key):
        return None
    if key.startswith(USER_PREFIX):
        path = user_dir() / key[len(USER_PREFIX):]
    else:
        path = bundled_dir() / f"{key}.wav"
    return path if path.is_file() else None


def label_for(key: str) -> str:
    if key == "none":
        return "None"
    if key == "windows":
        return "Windows default"
    if key.startswith(USER_PREFIX):
        return Path(key[len(USER_PREFIX):]).stem
    return _bundled_label(key)


def import_sound(source: str | Path) -> str:
    """Copy a sound file into the user's sounds folder; returns its key.

    A file with the same name but different content gets a numbered name
    instead of replacing the existing one."""
    src = Path(source)
    if src.suffix.lower() not in USER_EXTENSIONS:
        raise ValueError(f"Unsupported sound type: {src.suffix or 'no extension'}")
    if not src.is_file():
        raise FileNotFoundError(str(src))
    folder = user_dir(create=True)
    target = folder / src.name
    if target.exists() and target.resolve() != src.resolve():
        if target.read_bytes() != src.read_bytes():
            n = 2
            while (folder / f"{src.stem} ({n}){src.suffix}").exists():
                n += 1
            target = folder / f"{src.stem} ({n}){src.suffix}"
    if not target.exists():
        shutil.copyfile(src, target)
    return USER_PREFIX + target.name


class SoundPlayer:
    """Plays sounds by key. Use from the GUI thread only."""

    MAX_OPEN = 24

    def __init__(self) -> None:
        self._aliases: dict[str, str] = {}  # path -> MCI alias
        self._counter = 0
        self._broken: set[str] = set()  # paths MCI could not open

    # MCI ---------------------------------------------------------------
    @staticmethod
    def _mci(command: str) -> int:
        if sys.platform != "win32":
            return -1
        import ctypes

        buffer = ctypes.create_unicode_buffer(128)
        return int(ctypes.windll.winmm.mciSendStringW(command, buffer, 127, None))

    def _alias_for(self, path: Path) -> Optional[str]:
        key = str(path)
        alias = self._aliases.get(key)
        if alias is not None:
            return alias
        if key in self._broken:
            return None
        if len(self._aliases) >= self.MAX_OPEN:
            self.close()
        self._counter += 1
        alias = f"chesshelper_snd{self._counter}"
        if self._mci(f'open "{key}" type mpegvideo alias {alias}') != 0:
            self._broken.add(key)
            return None
        self._aliases[key] = alias
        return alias

    def close(self) -> None:
        for alias in self._aliases.values():
            self._mci(f"close {alias}")
        self._aliases.clear()

    # Public ------------------------------------------------------------
    def preload(self, key: str) -> None:
        """Open a sound's file ahead of time so its first play is instant."""
        if sys.platform != "win32":
            return
        path = sound_path(key)
        if path is not None:
            self._alias_for(path)

    def play(self, key: str, volume: int = 100) -> None:
        if sys.platform != "win32" or not key or key == "none" or volume <= 0:
            return
        if key == "windows":
            _message_beep()
            return
        path = sound_path(key)
        if path is None:
            log.info("Sound %r not found; skipped", key)
            return
        try:
            alias = self._alias_for(path)
            if alias is not None:
                level = max(0, min(1000, int(volume) * 10))
                self._mci(f"setaudio {alias} volume to {level}")
                if self._mci(f"play {alias} from 0") == 0:
                    return
                # A stale handle (audio device changed): reopen once.
                self._mci(f"close {alias}")
                self._aliases.pop(str(path), None)
                alias = self._alias_for(path)
                if alias is not None:
                    self._mci(f"setaudio {alias} volume to {level}")
                    if self._mci(f"play {alias} from 0") == 0:
                        return
        except Exception:
            log.exception("MCI playback failed for %s", path)
        if path.suffix.lower() == ".wav":
            try:
                import winsound

                winsound.PlaySound(
                    str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT
                )
            except Exception:
                log.exception("PlaySound failed for %s", path)


def _message_beep() -> None:
    from .winutil import message_beep

    message_beep()


_player: Optional[SoundPlayer] = None


def player() -> SoundPlayer:
    global _player
    if _player is None:
        _player = SoundPlayer()
    return _player
