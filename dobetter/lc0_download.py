"""Downloads Lc0 and its networks into the settings folder."""
from __future__ import annotations

import gzip
import hashlib
import logging
import shutil
import threading
import zlib
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal

from . import lc0
from .engine import USER_AGENT, DownloadCancelled, _extract

log = logging.getLogger(__name__)

_CHUNK = 1024 * 256


class Lc0Downloader(QObject):
    """Fetches ``items`` one after the other on a worker thread.

    Same use as StockfishDownloader: keep a reference, signals are queued to
    the GUI thread, ``cancel()`` stops at the next chunk. Files that finished
    before a failure are kept, so trying again only fetches the rest.
    """

    progress = Signal(int, str)
    finished = Signal()
    failed = Signal(str)

    # Keeps running downloads alive when the dialog that started one closes.
    _running: set["Lc0Downloader"] = set()

    def __init__(self, items: list[lc0.Item], parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.items = list(items)
        self._total = max(1, sum(item.size for item in self.items))
        self._received = 0
        self._cancel = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        Lc0Downloader._running.add(self)
        self._thread = threading.Thread(target=self._run, name="lc0-download", daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        self._cancel.set()

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _emit(self, signal, *args) -> None:
        try:
            signal.emit(*args)
        except RuntimeError:
            pass  # the dialog is gone; nothing left to tell

    def _check_cancel(self) -> None:
        if self._cancel.is_set():
            raise DownloadCancelled()

    def _run(self) -> None:
        try:
            for item in self.items:
                self._fetch(item)
            self._emit(self.progress, 100, "Ready")
            self._emit(self.finished)
        except DownloadCancelled:
            self._emit(self.failed, "Download cancelled.")
        except Exception as exc:
            log.warning("Lc0 download failed: %s", exc)
            self._emit(self.failed, str(exc))
        finally:
            Lc0Downloader._running.discard(self)

    def _fetch(self, item: lc0.Item) -> None:
        self._check_cancel()
        final = lc0.program_folder() if item is lc0.PROGRAM else lc0.network_path(item)
        final.parent.mkdir(parents=True, exist_ok=True)
        part = final.parent / f"{item.file}.download.part"
        try:
            self._download(item, part)
            self._check_cancel()
            if item is lc0.PROGRAM:
                self._emit(self.progress, self._percent(), "Extracting Lc0…")
                self._install_program(part, final)
            else:
                if not item.sha256:
                    self._check_gzip(part)
                part.replace(final)
        finally:
            part.unlink(missing_ok=True)

    def _percent(self) -> int:
        return min(99, int(self._received / self._total * 100))

    def _download(self, item: lc0.Item, part: Path) -> None:
        import requests

        sha = hashlib.sha256()
        received = 0
        with requests.get(item.url, headers={"User-Agent": USER_AGENT}, stream=True, timeout=60) as response:
            response.raise_for_status()
            with open(part, "wb") as fh:
                for chunk in response.iter_content(chunk_size=_CHUNK):
                    self._check_cancel()
                    fh.write(chunk)
                    sha.update(chunk)
                    received += len(chunk)
                    self._received += len(chunk)
                    if received > item.size:
                        break
                    mb = 1_000_000
                    self._emit(
                        self.progress,
                        self._percent(),
                        f"Downloading {item.label}… {received / mb:.1f} / {item.size / mb:.1f} MB",
                    )
        if received < item.size:
            raise RuntimeError("The download was incomplete. Please try again.")
        if received > item.size or (item.sha256 and sha.hexdigest() != item.sha256):
            raise RuntimeError(f"{item.file} is not the file that was expected, so it was not installed.")

    def _check_gzip(self, path: Path) -> None:
        """Read a .gz to its end, which compares it with its own checksum."""
        try:
            with gzip.open(path, "rb") as fh:
                while fh.read(4 * 1024 * 1024):
                    self._check_cancel()
        except (OSError, EOFError, zlib.error) as exc:
            raise RuntimeError(f"The download is damaged ({exc}). Please try again.") from exc

    @staticmethod
    def _install_program(archive: Path, target: Path) -> None:
        staging = target.parent / f".{target.name}.extracting"
        shutil.rmtree(staging, ignore_errors=True)
        try:
            _extract(archive, archive.name.removesuffix(".download.part"), staging)
            if not (staging / "lc0.exe").is_file():
                raise RuntimeError("The downloaded archive did not contain Lc0.")
            shutil.rmtree(target, ignore_errors=True)
            staging.replace(target)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
