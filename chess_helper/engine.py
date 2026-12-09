from __future__ import annotations

import hashlib
import logging
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import chess
import chess.engine
from PySide6.QtCore import QObject, Signal

from . import builtin_engine
from .config import APP_VERSION, EngineConfig, appdata_dir, resource_path

log = logging.getLogger(__name__)

USER_AGENT = f"DoBetter/{APP_VERSION}"
_MIN_EXE_SIZE = 100_000


def _looks_like_stockfish(path: Path) -> bool:
    """A Stockfish program: stockfish*.exe on Windows; elsewhere also no extension."""
    name = path.name.lower()
    if "stockfish" not in name:
        return False
    if path.suffix.lower() == ".exe":
        return True
    # On Linux and macOS the program has no extension, e.g.
    # stockfish-linux-x86-64-universal (files with a dot are docs or sources).
    return sys.platform != "win32" and "." not in name


def _stockfish_exes(folder: Path, newest_first: bool = False) -> list[Path]:
    """Executables in ``folder`` whose name looks like Stockfish."""
    try:
        found = [p for p in folder.rglob("*") if p.is_file() and _looks_like_stockfish(p)]
    except OSError:
        return []
    if newest_first:
        def mtime(p: Path) -> float:
            try:
                return p.stat().st_mtime
            except OSError:
                return 0.0

        return sorted(found, key=mtime, reverse=True)
    return sorted(found)


def stockfish_candidates(hint: str = "") -> list[Path]:
    paths: list[Path] = []
    hint = (hint or "").strip().strip('"')
    if hint:
        hinted = Path(os.path.expandvars(hint))
        if hinted.is_dir():
            paths.extend(_stockfish_exes(hinted))
        else:
            paths.append(hinted)
    env = os.environ.get("STOCKFISH_PATH")
    if env:
        paths.append(Path(env))
    which = shutil.which("stockfish")
    if which:
        paths.append(Path(which))
    base = appdata_dir() / "stockfish"
    if base.exists():
        # Several downloads may exist; prefer the most recent one.
        paths.extend(_stockfish_exes(base, newest_first=True))
    bundled = resource_path("stockfish")
    if bundled.exists():
        paths.extend(_stockfish_exes(bundled))
    for folder in (
        Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Stockfish",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Stockfish",
        Path("C:/Stockfish"),
    ):
        if folder.exists():
            paths.extend(_stockfish_exes(folder))
    return paths


def _usable(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > _MIN_EXE_SIZE
    except OSError:
        return False


_find_cache: dict[str, tuple[float, str]] = {}
_find_lock = threading.Lock()
_NEGATIVE_TTL = 15.0


def clear_stockfish_cache() -> None:
    with _find_lock:
        _find_cache.clear()


def find_stockfish(hint: str = "", refresh: bool = False) -> str:
    """Return a usable Stockfish path, or "".

    Scanning folders is relatively slow, so results are cached. A cached hit is
    re-validated with a cheap ``is_file`` check; a miss is retried after a few
    seconds so a freshly installed engine is picked up.
    """
    key = (hint or "").strip()
    now = time.monotonic()
    with _find_lock:
        cached = _find_cache.get(key)
    if cached and not refresh:
        stamp, value = cached
        if value and _usable(Path(value)):
            return value
        if not value and now - stamp < _NEGATIVE_TTL:
            return ""
    result = ""
    for path in stockfish_candidates(key):
        if _usable(path):
            result = str(path)
            break
    with _find_lock:
        _find_cache[key] = (now, result)
    return result


def stockfish_hint_problem(hint: str) -> str:
    """Explain why a user-supplied Stockfish path cannot be used ("" if fine)."""
    hint = (hint or "").strip().strip('"')
    if not hint:
        return ""
    path = Path(os.path.expandvars(hint))
    if path.is_dir():
        return "" if _stockfish_exes(path) else "That folder does not contain a Stockfish program."
    if not path.exists():
        return "The chosen Stockfish file does not exist."
    if not _usable(path):
        return "The chosen file does not look like a Stockfish executable."
    return ""


STOCKFISH_GITHUB_URL = "https://github.com/official-stockfish/Stockfish"


@dataclass(frozen=True)
class StockfishBuild:
    key: str
    label: str
    file: str

    @property
    def url(self) -> str:
        return f"{STOCKFISH_GITHUB_URL}/releases/latest/download/{self.file}"


# The official "universal" builds; each picks the fastest code for its CPU.
STOCKFISH_BUILDS: tuple[StockfishBuild, ...] = (
    StockfishBuild("windows-x86-64", "Windows x86-64", "stockfish-windows-x86-64-universal.zip"),
    StockfishBuild("windows-arm64", "Windows ARM64", "stockfish-windows-arm64-universal.zip"),
    StockfishBuild("linux-x86-64", "Linux x86-64", "stockfish-linux-x86-64-universal.tar.gz"),
    StockfishBuild("linux-arm64", "Linux ARM64", "stockfish-linux-arm64-universal.tar.gz"),
    StockfishBuild("linux-riscv64", "Linux RISC-V 64", "stockfish-linux-riscv64-universal.tar.gz"),
    StockfishBuild("macos", "macOS (Apple Silicon and Intel)", "stockfish-macos-universal.tar.gz"),
)
BUILDS_BY_KEY = {b.key: b for b in STOCKFISH_BUILDS}


def _windows_native_machine() -> str:
    """The real processor on Windows, even when this x64 app runs emulated on ARM."""
    try:
        import ctypes

        process, native = ctypes.c_ushort(), ctypes.c_ushort()
        kernel32 = ctypes.windll.kernel32
        if kernel32.IsWow64Process2(kernel32.GetCurrentProcess(), ctypes.byref(process), ctypes.byref(native)):
            return {0xAA64: "arm64", 0x8664: "amd64", 0x014C: "x86"}.get(native.value, "")
    except Exception:
        pass
    return ""


def detect_stockfish_build(system: Optional[str] = None, machine: Optional[str] = None) -> StockfishBuild:
    """The build for this computer (``system``/``machine`` only for tests)."""
    system = system or sys.platform
    if machine is None:
        machine = (_windows_native_machine() if system == "win32" else "") or platform.machine()
    machine = machine.lower()
    arm = machine in ("arm64", "aarch64", "armv8", "armv8l") or machine.startswith("arm64")
    if system == "win32":
        return BUILDS_BY_KEY["windows-arm64" if arm else "windows-x86-64"]
    if system == "darwin":
        return BUILDS_BY_KEY["macos"]
    if arm:
        return BUILDS_BY_KEY["linux-arm64"]
    if machine.startswith("riscv64"):
        return BUILDS_BY_KEY["linux-riscv64"]
    return BUILDS_BY_KEY["linux-x86-64"]


def _release_digest(tag: str, file: str) -> str:
    """GitHub's "sha256:…" digest for ``file`` in release ``tag`` ("" if unknown).

    Best effort: the archive is still checked for damage when this is unavailable.
    """
    import requests

    api = f"https://api.github.com/repos/official-stockfish/Stockfish/releases/tags/{tag}"
    try:
        response = requests.get(
            api, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}, timeout=20
        )
        response.raise_for_status()
        for asset in response.json().get("assets", []):
            if str(asset.get("name", "")).lower() == file.lower():
                return str(asset.get("digest") or "")
    except Exception as exc:
        log.info("Could not fetch the Stockfish checksum: %s", exc)
    return ""


class DownloadCancelled(Exception):
    pass


class StockfishDownloader(QObject):
    """Downloads an official Stockfish release on a worker thread.

    ``build`` picks the file (default: the one for this computer). Create it
    without a parent and keep a reference; signals are queued to the GUI
    thread. ``cancel()`` stops at the next chunk.
    """

    progress = Signal(int, str)
    finished = Signal(str)
    failed = Signal(str)

    # Running downloads keep themselves alive so closing the dialog that
    # started one can never delete the QObject under the worker thread.
    _running: set["StockfishDownloader"] = set()

    def __init__(self, build: Optional[StockfishBuild] = None, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.build = build or detect_stockfish_build()
        self._cancel = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        StockfishDownloader._running.add(self)
        self._thread = threading.Thread(target=self._run, name="stockfish-download", daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        self._cancel.set()

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _emit(self, signal, *args) -> None:
        try:
            signal.emit(*args)
        except RuntimeError:
            # The receiving dialog was destroyed; nothing left to tell.
            pass

    def _check_cancel(self) -> None:
        if self._cancel.is_set():
            raise DownloadCancelled()

    def _run(self) -> None:
        archive: Optional[Path] = None
        try:
            import requests

            build = self.build
            self._emit(self.progress, 2, f"Looking up the latest Stockfish for {build.label} on GitHub…")
            headers = {"User-Agent": USER_AGENT}
            # The /latest/download/ link redirects to /download/<tag>/<file>;
            # read the tag from that redirect without downloading anything yet.
            response = requests.get(build.url, headers=headers, allow_redirects=False, timeout=20)
            location = response.headers.get("Location", "")
            if response.status_code not in (301, 302, 303, 307, 308) or "/releases/download/" not in location:
                raise RuntimeError(f"GitHub did not return the Stockfish download (HTTP {response.status_code}).")
            tag = location.split("/releases/download/", 1)[1].split("/", 1)[0]
            tag = "".join(ch for ch in tag if ch.isalnum() or ch in "._-") or "latest"
            self._check_cancel()

            root = appdata_dir() / "stockfish"
            # Windows x86-64 keeps the plain tag folder used before builds could be chosen.
            target_dir = root / (tag if build.key == "windows-x86-64" else f"{tag}-{build.key}")
            existing = _stockfish_exes(target_dir) if target_dir.exists() else []
            existing = [p for p in existing if _usable(p)]
            if existing:
                self._emit(self.progress, 100, f"Stockfish {tag} is already installed")
                clear_stockfish_cache()
                self._emit(self.finished, str(existing[0]))
                return

            digest = _release_digest(tag, build.file)
            self._check_cancel()
            root.mkdir(parents=True, exist_ok=True)
            archive = root / f"{target_dir.name}.download.part"
            sha = hashlib.sha256()
            self._emit(self.progress, 5, "Downloading Stockfish from GitHub…")
            with requests.get(build.url, headers=headers, stream=True, timeout=60) as r:
                r.raise_for_status()
                total = int(r.headers.get("Content-Length") or 0)
                received = 0
                with open(archive, "wb") as fh:
                    for chunk in r.iter_content(chunk_size=1024 * 256):
                        self._check_cancel()
                        if not chunk:
                            continue
                        fh.write(chunk)
                        sha.update(chunk)
                        received += len(chunk)
                        pct = min(85, 5 + int(received / max(1, total) * 80))
                        mb = received / (1024 * 1024)
                        total_mb = total / (1024 * 1024)
                        text = f"Downloading Stockfish… {mb:.1f} / {total_mb:.1f} MB" if total else "Downloading Stockfish…"
                        self._emit(self.progress, pct, text)
            if total and received != total:
                raise RuntimeError("The download was incomplete. Please try again.")

            self._emit(self.progress, 87, "Verifying…")
            if digest.lower().startswith("sha256:"):
                expected = digest.split(":", 1)[1].strip().lower()
                if sha.hexdigest().lower() != expected:
                    raise RuntimeError("Checksum mismatch: the download is corrupt or was tampered with.")
            staging = root / f".{target_dir.name}.extracting"
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            self._check_cancel()
            self._emit(self.progress, 90, "Extracting…")
            _extract(archive, build.file, staging)
            if target_dir.exists():
                shutil.rmtree(target_dir, ignore_errors=True)
            staging.replace(target_dir)

            exe = next((p for p in _stockfish_exes(target_dir) if _usable(p)), None)
            if exe is None:
                raise RuntimeError("The downloaded archive did not contain Stockfish.")
            if sys.platform != "win32":
                exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            clear_stockfish_cache()
            self._emit(self.progress, 100, "Stockfish ready")
            self._emit(self.finished, str(exe))
        except DownloadCancelled:
            self._emit(self.failed, "Download cancelled.")
        except Exception as exc:
            log.warning("Stockfish download failed: %s", exc)
            self._emit(self.failed, str(exc))
        finally:
            if archive is not None:
                try:
                    archive.unlink(missing_ok=True)
                except OSError:
                    pass
            StockfishDownloader._running.discard(self)


def _extract(archive: Path, name: str, into: Path) -> None:
    """Unpack a .zip or .tar.gz release archive, refusing unsafe paths."""
    if name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            bad = zf.testzip()
            if bad is not None:
                raise RuntimeError(f"The archive is damaged ({bad}).")
            zf.extractall(into)  # zipfile already strips ".." and absolute paths
        return
    try:
        with tarfile.open(archive, "r:*") as tf:
            # "data" rejects absolute paths, ".." and links that leave the folder.
            tf.extractall(into, filter="data")
    except tarfile.TarError as exc:
        raise RuntimeError(f"The archive is damaged ({exc}).") from exc


def _popen_args() -> dict:
    if sys.platform == "win32":
        # Stockfish is a console program; without this a windowed build would
        # flash a console window every time the engine starts.
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


class EngineBridge(QObject):
    """Runs analysis on a worker thread and reports through Qt signals.

    Every payload carries the ``fen`` it was computed for so the GUI can drop
    results that belong to an older position. A single Stockfish process is
    kept alive between analyses; it is restarted when the path changes or the
    process dies.
    """

    info = Signal(dict)
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._generation = 0
        self._cancel = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_engine = ""
        self._engine_lock = threading.Lock()  # one analysis uses the process at a time
        self._engine: Optional[chess.engine.SimpleEngine] = None
        self._engine_path = ""
        self._engine_options: dict = {}
        self._engine_name = "Stockfish"
        self._analysis_lock = threading.Lock()
        self._analysis: Optional[chess.engine.SimpleAnalysisResult] = None
        self._closed = False
        # Pondering: results for positions analysed on the opponent's turn,
        # keyed by _position_key. Only touched while holding _engine_lock.
        self._ponder_cache: dict[str, dict] = {}
        # (fen, pv) of the last search, used to guess the opponent's reply.
        self._last_pv: tuple[str, list[str]] = ("", [])
        # What the current (or last uninterrupted) ponder was started for.
        self._ponder_job: tuple[int, str, tuple] = (-1, "", ())

    @property
    def last_engine(self) -> str:
        return self._last_engine

    def stop(self) -> None:
        self._generation += 1
        self._cancel.set()
        with self._analysis_lock:
            analysis = self._analysis
        if analysis is not None:
            try:
                analysis.stop()
            except Exception:
                pass

    def analyze(self, fen: str, cfg: EngineConfig) -> None:
        if self._closed:
            return
        self.stop()
        self._cancel = threading.Event()
        gen = self._generation
        cancel = self._cancel
        path = "" if cfg.kind == "builtin" else find_stockfish(cfg.stockfish_path)
        kind = "stockfish" if path else "builtin"
        # Snapshot the limits so a settings change mid-search cannot race.
        limits = EngineConfig(**vars(cfg))
        self._thread = threading.Thread(
            target=self._run,
            args=(gen, cancel, fen, limits, path, kind),
            name="engine-analysis",
            daemon=True,
        )
        self._thread.start()

    def ponder(self, fen: str, cfg: EngineConfig) -> None:
        """Think on the opponent's turn without reporting anything.

        ``fen`` is the position with the opponent to move. Their most likely
        replies are analysed with the normal limits and cached, so the next
        ``analyze`` of the position they actually reach can answer at once.
        Any ``analyze`` or ``stop`` call interrupts it.
        """
        if self._closed:
            return
        path = "" if cfg.kind == "builtin" else find_stockfish(cfg.stockfish_path)
        if not path:
            self.stop()
            return
        job = (fen, (path, self._limits_key(cfg), cfg.multipv, cfg.threads, cfg.hash_mb))
        if self._ponder_job == (self._generation, *job):
            # Same position rescanned: keep the search (or its results) going.
            return
        self.stop()
        self._cancel = threading.Event()
        gen = self._generation
        cancel = self._cancel
        self._ponder_job = (gen, *job)
        limits = EngineConfig(**vars(cfg))
        self._thread = threading.Thread(
            target=self._run_ponder,
            args=(gen, cancel, fen, limits, path),
            name="engine-ponder",
            daemon=True,
        )
        self._thread.start()

    def shutdown(self, timeout: float = 2.0) -> None:
        """Stop analysis and close the engine process (call on quit)."""
        self._closed = True
        self.stop()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout)
        if self._engine_lock.acquire(timeout=timeout):
            try:
                self._close_engine()
            finally:
                self._engine_lock.release()
        else:
            self._close_engine()

    def _active(self, gen: int, cancel: threading.Event) -> bool:
        return gen == self._generation and not cancel.is_set() and not self._closed

    def _run(self, gen: int, cancel: threading.Event, fen: str, cfg: EngineConfig, path: str, kind: str) -> None:
        if kind == "stockfish":
            try:
                self._run_stockfish(gen, cancel, fen, cfg, path)
                return
            except Exception as exc:
                log.warning("Stockfish analysis failed: %s", exc)
                if not self._active(gen, cancel):
                    return
                self.failed.emit(f"Stockfish failed ({exc or type(exc).__name__}). Using the built-in engine.")
        try:
            self._run_builtin(gen, cancel, fen, cfg)
        except Exception as exc:
            log.exception("Built-in analysis failed")
            if self._active(gen, cancel):
                self.failed.emit(f"Analysis failed: {exc}")

    # ---- Stockfish ------------------------------------------------------
    def _close_engine(self) -> None:
        engine, self._engine = self._engine, None
        self._engine_path = ""
        self._engine_options = {}
        if engine is None:
            return
        try:
            engine.close()
        except Exception:
            pass

    def _ensure_engine(self, path: str, cfg: EngineConfig) -> chess.engine.SimpleEngine:
        if self._engine is not None and self._engine_path != path:
            self._close_engine()
        if self._engine is None:
            self._engine = chess.engine.SimpleEngine.popen_uci(path, timeout=15.0, **_popen_args())
            self._engine_path = path
            self._engine_options = {}
            name = str(self._engine.id.get("name", "") or "Stockfish")
            self._engine_name = name.split(" by ")[0].strip() or "Stockfish"
        wanted = {}
        options = self._engine.options
        if "Threads" in options:
            wanted["Threads"] = max(options["Threads"].min or 1, min(options["Threads"].max or 1, cfg.threads))
        if "Hash" in options:
            wanted["Hash"] = max(options["Hash"].min or 1, min(options["Hash"].max or 1, cfg.hash_mb))
        changed = {k: v for k, v in wanted.items() if self._engine_options.get(k) != v}
        if changed:
            self._engine.configure(changed)
            self._engine_options.update(changed)
        return self._engine

    def _run_stockfish(self, gen: int, cancel: threading.Event, fen: str, cfg: EngineConfig, path: str) -> None:
        board = chess.Board(fen)
        limit = chess.engine.Limit(
            depth=max(1, cfg.depth),
            time=max(0.1, cfg.movetime_ms / 1000.0),
        )
        multipv = max(1, min(cfg.multipv, board.legal_moves.count() or 1))
        lines: dict[int, dict] = {}
        last_emit = 0.0
        with self._engine_lock:
            if not self._active(gen, cancel):
                return
            hit = self._take_pondered(board, cfg, multipv)
            if hit is not None:
                payload = self._payload(hit["lines"], fen)
                if payload and hit["complete"]:
                    # Already searched to the full limits on their turn.
                    self._last_pv = (fen, list(payload.get("pv") or []))
                    payload["final"] = True
                    payload["pondered"] = True
                    self.finished.emit(payload)
                    return
                if payload:
                    # Show the partial result now; the warm hash table makes
                    # the search below catch up quickly.
                    payload["pondered"] = True
                    self.info.emit(payload)
            for attempt in (1, 2):
                try:
                    engine = self._ensure_engine(path, cfg)
                    self._last_engine = self._engine_name
                    with engine.analysis(board, limit, multipv=multipv) as analysis:
                        with self._analysis_lock:
                            self._analysis = analysis
                        try:
                            if not self._active(gen, cancel):
                                analysis.stop()
                            for raw in analysis:
                                if not self._active(gen, cancel):
                                    analysis.stop()
                                    break
                                info = self._parse_info(raw, self._engine_name)
                                if info is None:
                                    continue
                                lines[info["multipv"]] = info
                                now = time.monotonic()
                                if now - last_emit >= 0.09:
                                    last_emit = now
                                    payload = self._payload(lines, fen)
                                    if payload:
                                        self.info.emit(payload)
                        finally:
                            with self._analysis_lock:
                                self._analysis = None
                    break
                except (chess.engine.EngineTerminatedError, chess.engine.EngineError, OSError):
                    # The process died or misbehaved; start a fresh one once.
                    self._close_engine()
                    if attempt == 2 or not self._active(gen, cancel):
                        raise
                    lines.clear()
            if lines.get(1):
                self._last_pv = (fen, list(lines[1].get("pv") or []))
        if not self._active(gen, cancel):
            return
        payload = self._payload(lines, fen)
        if payload is None:
            raise RuntimeError("Stockfish returned no analysis")
        payload["final"] = True
        self.finished.emit(payload)

    # ---- pondering ------------------------------------------------------
    PONDER_REPLIES = 3  # how many opponent replies to prepare, best first

    @staticmethod
    def _position_key(board: chess.Board) -> str:
        # Pieces, side to move, castling and en passant; not the clocks.
        return board.epd()

    @staticmethod
    def _limits_key(cfg: EngineConfig) -> tuple[int, int]:
        return (int(cfg.depth), int(cfg.movetime_ms))

    def _take_pondered(self, board: chess.Board, cfg: EngineConfig, multipv: int) -> Optional[dict]:
        """Pop the pondered result for ``board`` if it can stand in for a search."""
        hit = self._ponder_cache.pop(self._position_key(board), None)
        self._ponder_cache.clear()
        if not hit or len(hit["lines"]) < multipv:
            return None
        lines = {i: dict(hit["lines"][i]) for i in sorted(hit["lines"]) if i <= multipv}
        complete = hit["complete"] and hit["limits"] == self._limits_key(cfg)
        return {"lines": lines, "complete": complete}

    def _predicted_reply(self, board: chess.Board) -> Optional[chess.Move]:
        """The reply the last search expected, if the user played its best move."""
        fen, pv = self._last_pv
        if not fen or len(pv) < 2:
            return None
        try:
            before = chess.Board(fen)
            before.push(chess.Move.from_uci(pv[0]))
            if self._position_key(before) != self._position_key(board):
                return None
            reply = chess.Move.from_uci(pv[1])
        except (ValueError, AssertionError):
            return None
        return reply if board.is_legal(reply) else None

    def _search(
        self,
        engine: chess.engine.SimpleEngine,
        board: chess.Board,
        limit: chess.engine.Limit,
        multipv: int,
        gen: int,
        cancel: threading.Event,
    ) -> tuple[dict[int, dict], bool]:
        """Run one silent search. Returns its lines and whether it hit the limit."""
        lines: dict[int, dict] = {}
        with engine.analysis(board, limit, multipv=multipv) as analysis:
            with self._analysis_lock:
                self._analysis = analysis
            try:
                if not self._active(gen, cancel):
                    analysis.stop()
                for raw in analysis:
                    if not self._active(gen, cancel):
                        analysis.stop()
                        break
                    info = self._parse_info(raw, self._engine_name)
                    if info is not None:
                        lines[info["multipv"]] = info
            finally:
                with self._analysis_lock:
                    self._analysis = None
        # stop() bumps the generation, so a search that was interrupted is
        # never mistaken for one that reached its limit.
        return lines, self._active(gen, cancel)

    def _run_ponder(self, gen: int, cancel: threading.Event, fen: str, cfg: EngineConfig, path: str) -> None:
        board = chess.Board(fen)
        if board.is_game_over(claim_draw=True):
            return
        limit = chess.engine.Limit(depth=max(1, cfg.depth), time=max(0.1, cfg.movetime_ms / 1000.0))
        with self._engine_lock:
            if not self._active(gen, cancel):
                return
            self._ponder_cache.clear()
            try:
                engine = self._ensure_engine(path, cfg)
                replies: list[chess.Move] = []
                hint = self._predicted_reply(board)
                if hint is not None:
                    replies.append(hint)
                asked = False
                index = 0
                while index < self.PONDER_REPLIES and self._active(gen, cancel):
                    if index >= len(replies):
                        if asked:
                            break
                        asked = True
                        # A quick look from the opponent's side for their best tries.
                        quick = chess.engine.Limit(depth=min(12, max(1, cfg.depth)), time=0.4)
                        count = max(1, min(self.PONDER_REPLIES, board.legal_moves.count()))
                        found, _ = self._search(engine, board, quick, count, gen, cancel)
                        for i in sorted(found):
                            move = chess.Move.from_uci(found[i]["best_move"])
                            if move not in replies:
                                replies.append(move)
                        continue
                    child = board.copy(stack=False)
                    child.push(replies[index])
                    index += 1
                    if child.is_game_over(claim_draw=True):
                        continue
                    multipv = max(1, min(cfg.multipv, child.legal_moves.count() or 1))
                    lines, complete = self._search(engine, child, limit, multipv, gen, cancel)
                    if lines:
                        self._ponder_cache[self._position_key(child)] = {
                            "lines": lines,
                            "complete": complete,
                            "limits": self._limits_key(cfg),
                        }
            except (chess.engine.EngineTerminatedError, chess.engine.EngineError, OSError) as exc:
                log.info("Pondering stopped: %s", exc)
                self._close_engine()
            except Exception:
                log.exception("Pondering failed")

    @staticmethod
    def _parse_info(raw: dict, engine_name: str) -> Optional[dict]:
        pv = raw.get("pv") or []
        if not pv:
            return None
        score = raw.get("score")
        cp = None
        mate = None
        if score is not None:
            white = score.white()
            if white.is_mate():
                mate = white.mate()
            else:
                cp = white.score()
        return {
            "multipv": int(raw.get("multipv", 1)),
            "best_move": pv[0].uci(),
            "score_cp": cp,
            "mate": mate,
            "depth": int(raw.get("depth", 0)),
            "seldepth": int(raw.get("seldepth", raw.get("depth", 0))),
            "nodes": int(raw.get("nodes", 0)),
            "pv": [m.uci() for m in pv],
            "engine": engine_name,
            "final": False,
        }

    @staticmethod
    def _payload(lines: dict[int, dict], fen: str) -> Optional[dict]:
        if not lines:
            return None
        ordered = [lines[i] for i in sorted(lines)]
        top = dict(ordered[0])
        top["lines"] = ordered
        top["final"] = False
        top["fen"] = fen
        return top

    # ---- built-in -------------------------------------------------------
    def _run_builtin(self, gen: int, cancel: threading.Event, fen: str, cfg: EngineConfig) -> None:
        self._last_engine = "Built-in engine"
        last: dict = {}

        def callback(info: dict) -> None:
            nonlocal last
            if not self._active(gen, cancel):
                return
            last = dict(info)
            payload = dict(info)
            payload["engine"] = "Built-in engine"
            payload["multipv"] = 1
            payload["lines"] = [dict(line) for line in info.get("lines") or [info]]
            payload["final"] = False
            payload["fen"] = fen
            self.info.emit(payload)

        result = builtin_engine.analyze(
            fen,
            max(1, cfg.builtin_depth),
            cfg.builtin_movetime_ms,
            cancel,
            callback,
            max(1, min(3, cfg.multipv)),
        )
        if not self._active(gen, cancel):
            return
        result = dict(result)
        # Prefer the deepest completed iteration if the final call timed out.
        if last.get("best_move") and int(result.get("depth", 0) or 0) < int(last.get("depth", 0) or 0):
            for key in ("best_move", "score_cp", "mate", "depth", "pv", "lines"):
                if key in last:
                    result[key] = last.get(key)
        if not result.get("best_move"):
            raise RuntimeError("No legal move found")
        result["engine"] = "Built-in engine"
        result["multipv"] = 1
        lines = result.get("lines") or []
        if not lines or lines[0].get("best_move") != result["best_move"]:
            lines = [dict(result)]
        result["lines"] = [dict(line) for line in lines]
        result["final"] = True
        result["fen"] = fen
        self.finished.emit(result)
