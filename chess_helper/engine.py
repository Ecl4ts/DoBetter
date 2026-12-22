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
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union

import chess
import chess.engine
from PySide6.QtCore import QObject, Signal

from . import builtin_engine, engine_speed, lc0, opening_cache
from .config import APP_VERSION, EngineConfig, appdata_dir, engine_order, resource_path
from .position import game_over

log = logging.getLogger(__name__)

USER_AGENT = f"DoBetter/{APP_VERSION}"
_MIN_EXE_SIZE = 100_000

# Avoiding repetition draws (EngineConfig.avoid_repetition). A best line
# scored within REPETITION_DRAW_CP of level that comes back to a position
# already seen is a repetition draw. Another move is recommended instead
# unless it is more than REPETITION_MARGIN_CP worse for the side to move.
REPETITION_DRAW_CP = 10
REPETITION_MARGIN_CP = 100

# Once Lc0 has failed (no DirectX 12, too little graphics memory, …) it is left
# out for this long, so not every move waits for it to fail again. Stockfish
# goes behind a working Lc0 for as long: trying it first would end Lc0, which
# then has to load its network again on every move.
RETRY_SECONDS = 120.0
ENGINE_NAMES = {"stockfish": "Stockfish", "lc0": "Lc0", "builtin": "the built-in engine"}

Position = Union[str, chess.Board]


def _as_board(position: Position) -> chess.Board:
    """A private copy; a Board keeps its moves so repetitions are seen."""
    if isinstance(position, chess.Board):
        return position.copy()
    return chess.Board(position)


def _history_repeats(board: chess.Board) -> bool:
    """Whether a position since the last irreversible move came up twice.

    Only then can the next moves make a threefold repetition, so only then
    does an answer worked out without the game's history go wrong.
    """
    return any(n >= 2 for n in Counter(builtin_engine.history_keys(board)).values())


def _mover_score(line: dict, turn: chess.Color) -> int:
    """A line's score in centipawns for the side to move (mates are huge)."""
    sign = 1 if turn == chess.WHITE else -1
    mate = line.get("mate")
    if mate is not None:
        return 100_000 if mate * sign > 0 else -100_000
    return int(line.get("score_cp") or 0) * sign


def drawn_by_repetition(board: chess.Board, line: dict) -> bool:
    """Whether ``line`` is a repetition draw: scored about level, and its moves
    come back to a position already seen in the game or earlier in the line."""
    if line.get("mate") is not None or line.get("score_cp") is None:
        return False
    if abs(int(line["score_cp"])) > REPETITION_DRAW_CP:
        return False
    replay = board.copy()
    seen = set(builtin_engine.history_keys(replay))
    for uci in line.get("pv") or []:
        try:
            move = chess.Move.from_uci(uci)
        except ValueError:
            return False
        if not replay.is_legal(move):
            return False
        replay.push(move)
        key = replay._transposition_key()
        if key in seen:
            return True
        seen.add(key)
    return False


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


def syzygy_folder(path: str) -> str:
    """The SyzygyPath value for a configured folder: "" when unset or
    missing (Stockfish's own default for "no tablebases" is "<empty>")."""
    path = (path or "").strip()
    if not path:
        return "<empty>"
    import os

    folders = [p for p in path.split(os.pathsep) if p.strip() and os.path.isdir(p.strip())]
    return os.pathsep.join(p.strip() for p in folders) if folders else "<empty>"


def tablebase_count(path: str) -> int:
    """Number of Syzygy WDL files (*.rtbw) in the configured folder(s)."""
    import os

    total = 0
    for folder in (path or "").split(os.pathsep):
        folder = folder.strip()
        if not folder or not os.path.isdir(folder):
            continue
        try:
            total += sum(1 for name in os.listdir(folder) if name.lower().endswith(".rtbw"))
        except OSError:
            pass
    return total


def _popen_args() -> dict:
    if sys.platform == "win32":
        # Stockfish is a console program; without CREATE_NO_WINDOW a windowed
        # build would flash a console window every time the engine starts.
        # Below-normal priority: a search uses every core it is given, and at
        # normal priority it starves the browser, so a dragged piece stutters
        # instead of following the mouse. Programs at normal priority now go
        # first; Stockfish still gets all the CPU time they leave idle.
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        flags |= getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
        return {"creationflags": flags}
    return {}


def _network(cfg: EngineConfig) -> str:
    return str(lc0.network_path(lc0.NETWORKS[cfg.lc0_network]))


class EngineBridge(QObject):
    """Runs analysis on a worker thread and reports through Qt signals.

    Every payload carries the ``fen`` it was computed for so the GUI can drop
    results that belong to an older position, and the ``engine_kind`` that
    answered. The engines are tried in the user's order (config.engine_order);
    when one fails, ``fell_back`` says which one takes over. One engine
    process, Stockfish or Lc0, is kept alive between analyses; it is restarted
    when the program changes or the process dies.
    """

    info = Signal(dict)
    finished = Signal(dict)
    fell_back = Signal(str)
    failed = Signal(str)

    def __init__(
        self,
        parent: QObject | None = None,
        openings: Optional[opening_cache.OpeningCache] = None,
        speed: Optional[engine_speed.SpeedModel] = None,
    ) -> None:
        super().__init__(parent)
        # Remembered opening answers, and how fast each depth finishes here.
        self.openings = openings if openings is not None else opening_cache.shared()
        self.speed = speed if speed is not None else engine_speed.shared()
        threading.Thread(target=self._preload, name="engine-preload", daemon=True).start()
        self._generation = 0
        self._cancel = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_engine = ""
        self._engine_lock = threading.Lock()  # one analysis uses the process at a time
        self._engine: Optional[chess.engine.SimpleEngine] = None
        self._engine_path = ""
        self._engine_options: dict = {}
        self._engine_name = "Stockfish"
        self._failed_at: dict[str, float] = {}
        # An Lc0 that has not answered yet, and the network it is loading.
        self._loading: Optional[tuple[chess.engine.SimpleEngine, str]] = None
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

    def _preload(self) -> None:
        for store in (self.openings, self.speed):
            try:
                store.preload()
            except Exception:
                log.exception("Could not load %s", type(store).__name__)

    def _save_stores(self, force: bool = False) -> None:
        for store in (self.openings, self.speed):
            try:
                if force:
                    store.save()
                else:
                    store.save_if_due()
            except Exception:
                log.exception("Could not save %s", type(store).__name__)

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

    def available_engines(self, cfg: EngineConfig) -> list[tuple[str, str]]:
        """(kind, program) of the engines that can be used now, best first."""
        found = []
        for kind in engine_order(cfg):
            path = ""
            if kind == "stockfish":
                path = find_stockfish(cfg.stockfish_path)
            elif kind == "lc0" and lc0.lc0_ready(cfg):
                if not self._failed_lately("lc0"):
                    path = lc0.find_lc0()
            if path or kind == "builtin":
                found.append((kind, path))
        kinds = [kind for kind, _path in found]
        if kinds[:2] == ["stockfish", "lc0"] and self._failed_lately("stockfish"):
            found[:2] = found[1], found[0]
        return found

    def _failed_lately(self, kind: str) -> bool:
        failed_at = self._failed_at.get(kind)
        return failed_at is not None and time.monotonic() - failed_at <= RETRY_SECONDS

    def _drop_loading(self, network: str = "") -> None:
        """End an Lc0 that is still loading, unless ``network`` is what it loads.
        That takes seconds and can't be interrupted, and whatever is wanted
        now would have to wait for it."""
        loading = self._loading
        if loading is not None and loading[1] != network:
            loading[0].close()

    def settings_changed(self, cfg: EngineConfig) -> None:
        """Give Lc0 a new chance and, when it is the engine to use, load its
        network now: that takes seconds the first move would have to wait for."""
        self._failed_at.clear()
        kind, path = self.available_engines(cfg)[0]
        self._drop_loading(_network(cfg) if kind == "lc0" else "")
        if self._closed or kind != "lc0":
            return
        limits = EngineConfig(**vars(cfg))
        threading.Thread(
            target=self._warm_up, args=(self._generation, path, limits), name="engine-warm-up", daemon=True
        ).start()

    def _warm_up(self, gen: int, path: str, cfg: EngineConfig) -> None:
        with self._engine_lock:
            if self._closed or gen != self._generation:
                return
            try:
                engine = self._ensure_engine(path, cfg, "lc0")
                # A search asked for meanwhile loads the network by itself.
                if self._loading is not None and gen == self._generation:
                    engine.analyse(chess.Board(), chess.engine.Limit(nodes=1))
                    self._loading = None
            except Exception as exc:
                # The next analysis runs into the same problem and reports it.
                log.info("Lc0 could not be loaded ahead of time: %s", exc)
                self._close_engine()

    def analyze(self, position: Position, cfg: EngineConfig, avoid_repetition: bool = False) -> None:
        """Analyse ``position``: a FEN, or a Board with the moves that led to it
        (so repetitions count). With ``avoid_repetition``, a move that plays on
        is recommended over a repetition draw unless it is clearly worse."""
        if self._closed:
            return
        board = _as_board(position)
        self.stop()
        self._cancel = threading.Event()
        gen = self._generation
        cancel = self._cancel
        engines = self.available_engines(cfg)
        self._drop_loading(_network(cfg) if engines[0][0] == "lc0" else "")
        # Snapshot the limits so a settings change mid-search cannot race.
        limits = EngineConfig(**vars(cfg))
        self._thread = threading.Thread(
            target=self._run,
            args=(gen, cancel, board, limits, engines, avoid_repetition),
            name="engine-analysis",
            daemon=True,
        )
        self._thread.start()

    def ponder(self, position: Position, cfg: EngineConfig) -> None:
        """Think on the opponent's turn without reporting anything.

        ``position`` (a FEN, or a Board with its moves) has the opponent to move. Their most likely
        replies are analysed with the normal limits and cached, so the next
        ``analyze`` of the position they actually reach can answer at once.
        Any ``analyze`` or ``stop`` call interrupts it. Only Stockfish does
        this: Lc0 would keep the graphics card busy while the user waits.
        """
        if self._closed:
            return
        kind, path = self.available_engines(cfg)[0]
        if kind != "stockfish":
            self.stop()
            return
        board = _as_board(position)
        job = (board.fen(), (path, self._limits_key(cfg), cfg.multipv, cfg.threads, cfg.hash_mb))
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
            args=(gen, cancel, board, limits, path),
            name="engine-ponder",
            daemon=True,
        )
        self._thread.start()

    def shutdown(self, timeout: float = 2.0) -> None:
        """Stop analysis and close the engine process (call on quit)."""
        self._closed = True
        self.stop()
        self._drop_loading()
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
        self._save_stores(force=True)

    def _active(self, gen: int, cancel: threading.Event) -> bool:
        return gen == self._generation and not cancel.is_set() and not self._closed

    def _run(
        self,
        gen: int,
        cancel: threading.Event,
        board: chess.Board,
        cfg: EngineConfig,
        engines: list[tuple[str, str]],
        avoid: bool = False,
    ) -> None:
        """Try ``engines`` in order; the last one is always the built-in."""
        for i, (kind, path) in enumerate(engines):
            try:
                if kind == "builtin":
                    self._run_builtin(gen, cancel, board, cfg, avoid)
                else:
                    self._run_uci(gen, cancel, board, cfg, kind, path, avoid)
                return
            except Exception as exc:
                log.warning("%s analysis failed: %s", kind, exc, exc_info=kind == "builtin")
                if not self._active(gen, cancel):
                    return
                if kind == "builtin":
                    self.failed.emit(f"Analysis failed: {exc}")
                    return
                self._failed_at[kind] = time.monotonic()
                self.fell_back.emit(
                    f"{ENGINE_NAMES[kind]} failed ({exc or type(exc).__name__})."
                    f" Using {ENGINE_NAMES[engines[i + 1][0]]}."
                )

    # ---- Stockfish and Lc0 ----------------------------------------------
    def _close_engine(self) -> None:
        engine, self._engine = self._engine, None
        self._loading = None
        self._engine_path = ""
        self._engine_options = {}
        if engine is None:
            return
        try:
            engine.close()
        except Exception:
            pass

    def _ensure_engine(self, path: str, cfg: EngineConfig, kind: str = "stockfish") -> chess.engine.SimpleEngine:
        network = _network(cfg) if kind == "lc0" else ""
        if self._engine is not None and (
            self._engine_path != path
            # A running Lc0 keeps answering with the network it started with.
            or self._engine_options.get("WeightsFile", "") != network
        ):
            self._close_engine()
        if self._engine is None:
            if kind == "lc0":
                # A slow disk or graphics driver can keep it busy at first.
                self._engine = lc0.start(path, timeout=60.0, **_popen_args())
                self._loading = (self._engine, network)
            else:
                self._engine = chess.engine.SimpleEngine.popen_uci(path, timeout=15.0, **_popen_args())
            self._engine_path = path
            self._engine_options = {}
            name = str(self._engine.id.get("name", "") or ENGINE_NAMES[kind])
            self._engine_name = name.split(" by ")[0].strip() or ENGINE_NAMES[kind]
        wanted = {}
        options = self._engine.options
        if kind == "lc0":
            # Its own thread count suits the graphics card best.
            wanted["WeightsFile"] = network
        elif "Threads" in options:
            wanted["Threads"] = max(options["Threads"].min or 1, min(options["Threads"].max or 1, cfg.threads))
        if "Hash" in options:
            wanted["Hash"] = max(options["Hash"].min or 1, min(options["Hash"].max or 1, cfg.hash_mb))
        if "SyzygyPath" in options:
            folder = syzygy_folder(getattr(cfg, "syzygy_path", ""))
            # "No tablebases" is "<empty>" for Stockfish and "" for Lc0.
            unset = options["SyzygyPath"].default or ("" if kind == "lc0" else "<empty>")
            if folder == "<empty>":
                folder = unset
            # Leave the option alone until tablebases are set up once.
            if folder != unset or "SyzygyPath" in self._engine_options:
                wanted["SyzygyPath"] = folder
        changed = {k: v for k, v in wanted.items() if self._engine_options.get(k) != v}
        if changed:
            self._engine.configure(changed)
            self._engine_options.update(changed)
        return self._engine

    def _run_uci(
        self,
        gen: int,
        cancel: threading.Event,
        board: chess.Board,
        cfg: EngineConfig,
        kind: str,
        path: str,
        avoid: bool = False,
    ) -> None:
        fen = board.fen()
        stockfish = kind == "stockfish"
        limit = chess.engine.Limit(
            # Lc0 counts depth differently (5 to 7 is a long search), so it
            # only gets the time.
            depth=max(1, cfg.depth) if stockfish else None,
            time=max(0.1, cfg.movetime_ms / 1000.0),
        )
        multipv = max(1, min(cfg.multipv, board.legal_moves.count() or 1))
        # Remembered answers were worked out without this game's moves, which
        # only matters once a position has come up twice.
        # The memory, the thinking ahead and the speed model are Stockfish's.
        remember = stockfish and cfg.opening_cache and not _history_repeats(board)
        if remember and self._answer_from_openings(gen, cancel, board, fen, cfg, multipv, avoid):
            return
        lines: dict[int, dict] = {}
        # Seconds at which line 1 finished each depth, to learn this PC's speed.
        depth_times: dict[int, float] = {}
        warm_start = False
        pondered = False  # answered by the search made on their turn
        avoided = False
        last_emit = 0.0
        with self._engine_lock:
            if not self._active(gen, cancel):
                return
            hit = self._take_pondered(board, cfg, multipv) if stockfish else None
            if hit is not None:
                warm_start = True
                payload = self._payload(hit["lines"], fen)
                if payload and hit["complete"]:
                    # Already searched to the full limits on their turn.
                    pondered = True
                    lines = {i: dict(hit["lines"][i]) for i in hit["lines"]}
                elif payload:
                    # Show the partial result now; the warm hash table makes
                    # the search below catch up quickly.
                    payload["pondered"] = True
                    self.info.emit(payload)
            for attempt in (1, 2):
                if pondered:
                    break
                try:
                    engine = self._ensure_engine(path, cfg, kind)
                    self._last_engine = self._engine_name
                    if not self._active(gen, cancel):
                        return
                    with engine.analysis(board, limit, multipv=multipv) as analysis:
                        with self._analysis_lock:
                            self._analysis = analysis
                        try:
                            if not self._active(gen, cancel):
                                analysis.stop()
                            for raw in analysis:
                                self._loading = None  # it answers
                                if not self._active(gen, cancel):
                                    analysis.stop()
                                    break
                                info = self._parse_info(raw, self._engine_name, kind)
                                if info is None or self._provisional(raw, info, lines):
                                    continue
                                lines[info["multipv"]] = info
                                if (
                                    info["multipv"] == 1
                                    and raw.get("time") is not None
                                    and not raw.get("lowerbound")
                                    and not raw.get("upperbound")
                                ):
                                    depth_times[info["depth"]] = float(raw["time"])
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
                    problem = lc0.problem(self._engine)
                    self._close_engine()
                    if attempt == 2 or not self._active(gen, cancel):
                        if problem:
                            raise RuntimeError(problem)
                        raise
                    lines.clear()
                    depth_times.clear()
            if avoid and lines and self._active(gen, cancel):
                other = self._play_on(gen, cancel, board, cfg, kind, path, limit, multipv, lines)
                if other is not None:
                    lines = other
                    avoided = True
            if lines.get(1):
                self._last_pv = (fen, list(lines[1].get("pv") or []))
        if not self._active(gen, cancel):
            return
        payload = self._payload(lines, fen)
        if payload is None:
            raise RuntimeError("it gave no answer")
        payload["final"] = True
        if pondered:
            payload["pondered"] = True
        if avoided:
            payload["avoided_repetition"] = True
        self.finished.emit(payload)
        if pondered or not stockfish:
            return
        # The search ran to its limits: remember it and what it cost. A line
        # picked to dodge a repetition only fits this game, so it is not kept.
        if remember and not avoided:
            self.openings.store(
                board, [lines[i] for i in sorted(lines)], cfg.depth, cfg.movetime_ms, self._engine_name
            )
        if not warm_start:
            # A search continued from a ponder starts with a warm hash table
            # and would make this PC look faster than it is.
            if depth_times and max(depth_times) < cfg.depth:
                # Stopped by the clock part-way through the last depth.
                depth_times.pop(max(depth_times))
            self.speed.record("stockfish", depth_times, cfg.threads)
        self._save_stores()

    def _play_on(
        self,
        gen: int,
        cancel: threading.Event,
        board: chess.Board,
        cfg: EngineConfig,
        kind: str,
        path: str,
        limit: chess.engine.Limit,
        multipv: int,
        lines: dict[int, dict],
    ) -> Optional[dict[int, dict]]:
        """If the best line is a repetition draw, find a move that plays on.

        Returns lines led by that move (the draw kept as the last line), or
        None when there is no such move or it is more than
        REPETITION_MARGIN_CP worse than the draw.
        """
        best = lines.get(1)
        if not best or not drawn_by_repetition(board, best):
            return None
        try:
            drawing = chess.Move.from_uci(best["best_move"])
        except ValueError:
            return None
        seen = set(builtin_engine.history_keys(board))
        others = []
        for move in list(board.legal_moves):
            if move == drawing:
                continue
            board.push(move)
            repeats = board._transposition_key() in seen
            board.pop()
            if not repeats:
                others.append(move)
        if not others:
            return None
        engine = self._ensure_engine(path, cfg, kind)
        count = max(1, min(multipv, len(others)))
        found, complete = self._search(engine, board, limit, count, gen, cancel, root_moves=others, kind=kind)
        if not found or not complete:
            return None
        top = found[min(found)]
        if drawn_by_repetition(board, top):
            return None  # that one is a repetition draw as well
        if _mover_score(top, board.turn) < -REPETITION_MARGIN_CP:
            return None  # playing on is clearly worse than the draw
        ordered = [found[i] for i in sorted(found)]
        if multipv > 1:
            # Still list the draw, last, so it is not a surprise.
            ordered = ordered[: multipv - 1] + [best]
        log.info(
            "Avoiding a repetition draw: %s (%s) instead of %s",
            top.get("best_move"),
            top.get("score_cp") if top.get("mate") is None else f"mate {top.get('mate')}",
            best.get("best_move"),
        )
        return {i: dict(line, multipv=i) for i, line in enumerate(ordered, start=1)}

    def _answer_from_openings(
        self,
        gen: int,
        cancel: threading.Event,
        board: chess.Board,
        fen: str,
        cfg: EngineConfig,
        multipv: int,
        avoid: bool = False,
    ) -> bool:
        """Report a remembered answer for an opening position, if there is one."""
        try:
            remembered = self.openings.lookup(board, cfg.depth, cfg.movetime_ms, multipv)
        except Exception:
            log.exception("Opening cache lookup failed")
            return False
        if not remembered or not self._active(gen, cancel):
            return False
        lines = {}
        for index, line in enumerate(remembered, start=1):
            lines[index] = dict(line, multipv=index, final=False)
        if avoid and drawn_by_repetition(board, lines[1]):
            return False  # search it so a move that plays on can be found
        payload = self._payload(lines, fen)
        if payload is None:
            return False
        payload["final"] = True
        payload["cached"] = True
        self._last_pv = (fen, list(payload.get("pv") or []))
        self._last_engine = str(payload.get("engine") or self._engine_name)
        self.finished.emit(payload)
        return True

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
        root_moves: Optional[list[chess.Move]] = None,
        kind: str = "stockfish",
    ) -> tuple[dict[int, dict], bool]:
        """Run one silent search. Returns its lines and whether it hit the limit."""
        lines: dict[int, dict] = {}
        with engine.analysis(board, limit, multipv=multipv, root_moves=root_moves) as analysis:
            with self._analysis_lock:
                self._analysis = analysis
            try:
                if not self._active(gen, cancel):
                    analysis.stop()
                for raw in analysis:
                    if not self._active(gen, cancel):
                        analysis.stop()
                        break
                    info = self._parse_info(raw, self._engine_name, kind)
                    if info is not None and not self._provisional(raw, info, lines):
                        lines[info["multipv"]] = info
            finally:
                with self._analysis_lock:
                    self._analysis = None
        # stop() bumps the generation, so a search that was interrupted is
        # never mistaken for one that reached its limit.
        return lines, self._active(gen, cancel)

    def _run_ponder(self, gen: int, cancel: threading.Event, board: chess.Board, cfg: EngineConfig, path: str) -> None:
        if game_over(board):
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
                    # With the game's moves, so the search sees repetitions.
                    child = board.copy()
                    child.push(replies[index])
                    index += 1
                    if game_over(child):
                        continue
                    multipv = max(1, min(cfg.multipv, child.legal_moves.count() or 1))
                    remember = cfg.opening_cache and not _history_repeats(child)
                    if remember and self.openings.lookup(
                        child, cfg.depth, cfg.movetime_ms, multipv
                    ):
                        continue  # already remembered: nothing to prepare
                    lines, complete = self._search(engine, child, limit, multipv, gen, cancel)
                    if lines:
                        self._ponder_cache[self._position_key(child)] = {
                            "lines": lines,
                            "complete": complete,
                            "limits": self._limits_key(cfg),
                        }
                        if complete and remember:
                            self.openings.store(
                                child,
                                [lines[i] for i in sorted(lines)],
                                cfg.depth,
                                cfg.movetime_ms,
                                self._engine_name,
                            )
            except (chess.engine.EngineTerminatedError, chess.engine.EngineError, OSError) as exc:
                log.info("Pondering stopped: %s", exc)
                self._close_engine()
            except Exception:
                log.exception("Pondering failed")
        self._save_stores()

    @staticmethod
    def _provisional(raw: dict, info: dict, lines: dict[int, dict]) -> bool:
        """A score Stockfish only knows a bound for (it is searching that
        depth again): skip it while the line has an exact one."""
        return bool(raw.get("lowerbound") or raw.get("upperbound")) and info["multipv"] in lines

    @staticmethod
    def _parse_info(raw: dict, engine_name: str, kind: str = "stockfish") -> Optional[dict]:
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
            "tbhits": int(raw.get("tbhits", 0) or 0),
            "pv": [m.uci() for m in pv],
            "engine": engine_name,
            "engine_kind": kind,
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
    def _run_builtin(
        self, gen: int, cancel: threading.Event, board: chess.Board, cfg: EngineConfig, avoid: bool = False
    ) -> None:
        fen = board.fen()
        self._last_engine = "Built-in engine"
        last: dict = {}
        depth_times: dict[int, float] = {}

        def callback(info: dict) -> None:
            nonlocal last
            if not self._active(gen, cancel):
                return
            if info.get("time") is not None and info.get("depth"):
                depth_times[int(info["depth"])] = float(info["time"])
            last = dict(info)
            payload = dict(info)
            payload["engine"] = "Built-in engine"
            payload["engine_kind"] = "builtin"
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
            game=board,
            # Counting a draw as this much worse makes it play on instead.
            contempt=REPETITION_MARGIN_CP if avoid else 0,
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
        result["engine_kind"] = "builtin"
        result["multipv"] = 1
        lines = result.get("lines") or []
        if not lines or lines[0].get("best_move") != result["best_move"]:
            lines = [dict(result)]
        result["lines"] = [dict(line) for line in lines]
        result["final"] = True
        result["fen"] = fen
        self.finished.emit(result)
        self.speed.record("builtin", depth_times)
        self._save_stores()
