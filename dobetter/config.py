from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger(__name__)

APP_NAME = "DoBetter"
APP_ID = "DoBetter"
# The settings folder's name before the rename; see migration.py.
LEGACY_APP_ID = "ChessHelper"
APP_VERSION = "26.4.1"

DEFAULT_HOTKEYS = {
    "select_board": "Ctrl+Alt+B",
    "scan_now": "Ctrl+Alt+R",
    "toggle_auto": "Ctrl+Alt+A",
    "toggle_overlay": "Ctrl+Alt+H",
    "auto_detect": "Ctrl+Alt+D",
    "toggle_engine": "Ctrl+Alt+P",
    "toggle_turn": "Ctrl+Alt+T",
    "flip_board": "Ctrl+Alt+F",
    "copy_fen": "Ctrl+Alt+C",
    "review_game": "Ctrl+Alt+G",
    "hint_mode": "Ctrl+Alt+I",
    "settings": "Ctrl+Alt+S",
    "quit": "Ctrl+Alt+Q",
}

HOTKEY_LABELS = {
    "select_board": "Select board",
    "scan_now": "Scan now",
    "toggle_auto": "Toggle auto-follow",
    "toggle_overlay": "Show/hide overlay",
    "auto_detect": "Auto-detect board",
    "toggle_engine": "Stop/start engine",
    "toggle_turn": "Switch side to move",
    "flip_board": "Flip board",
    "copy_fen": "Copy FEN",
    "review_game": "Review game",
    "hint_mode": "Hint mode (off / piece / tactic)",
    "settings": "Settings",
    "quit": "Quit",
}


# Most candidate moves the overlay can draw (Stockfish MultiPV lines).
MAX_CANDIDATES = 10

HINT_MODES = ("off", "piece", "tactic")
FEEDBACK_MODES = ("off", "mine", "both")


# Think-time presets used by every time slider (milliseconds). A non-linear
# scale keeps short times precise while still allowing up to a minute.
THINK_TIME_STEPS_MS = [
    100, 200, 300, 500, 750, 1000, 1500, 2000, 3000, 4000, 5000,
    7000, 10000, 15000, 20000, 30000, 45000, 60000,
]


def think_time_index(ms: int) -> int:
    """Index of the preset closest to ``ms``."""
    return min(range(len(THINK_TIME_STEPS_MS)), key=lambda i: abs(THINK_TIME_STEPS_MS[i] - int(ms)))


def format_think_time(ms: int) -> str:
    seconds = ms / 1000.0
    if seconds < 10:
        return f"{seconds:.2f}".rstrip("0").rstrip(".") + " s"
    return f"{seconds:.0f} s"


def data_folder(app_id: str = APP_ID) -> Path:
    """Where ``app_id`` keeps its files: %APPDATA%\\<id>, or ~/.<id> without APPDATA."""
    base = os.environ.get("APPDATA")
    return Path(base) / app_id if base else Path.home() / f".{app_id.lower()}"


_folder_override: Optional[Path] = None


def use_data_folder(path: Optional[Path]) -> None:
    """Work from ``path`` instead (the old folder, when copying it failed)."""
    global _folder_override
    _folder_override = path


def appdata_dir() -> Path:
    path = _folder_override or data_folder()
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_path() -> Path:
    return appdata_dir() / "config.json"


def templates_path() -> Path:
    return appdata_dir() / "templates.npz"


def debug_dir() -> Path:
    path = appdata_dir() / "debug"
    path.mkdir(parents=True, exist_ok=True)
    return path


# Events that can play a sound -> (label, default sound key). Keys are
# explained in sounds.py: "none", "windows", a bundled stem or "user:<file>".
SOUND_EVENTS: dict[str, tuple[str, str]] = {
    "opponent_move": ("Opponent moved", "staplebops-01"),
    "best_move": ("Best move ready", "yup-01"),
    "my_move": ("Your move detected", "none"),
    "warning": ("Needs attention", "nope-03"),
    "game_over": ("Game over", "alert-01"),
    "hotkey": ("Hotkey pressed", "none"),
    "mistake": ("You made a mistake or blunder", "none"),
    "opponent_mistake": ("Opponent made a mistake or blunder", "none"),
}


def default_sounds() -> dict[str, str]:
    return {event: default for event, (_label, default) in SOUND_EVENTS.items()}


def resource_path(relative: str) -> Path:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / relative
    return Path(__file__).resolve().parent.parent / relative


@dataclass
class BoardConfig:
    rect: list[int] | None = None  # physical screen pixels: [x, y, w, h]
    flipped: bool = False  # screen is rotated so black is at the bottom
    user_color: str = "white"
    side_to_move: str = "white"


# The engines that can suggest moves, in the order they are tried by default.
# (Maia is not one of them: it predicts what a person would play, see maia.py.)
ENGINE_ORDER = ("stockfish", "lc0", "builtin")
ENGINE_KINDS = ("auto", "stockfish", "lc0", "maia", "builtin")
LC0_NETWORKS = ("small", "medium", "large")
MAIA_RATINGS = tuple(range(1100, 2000, 100))


def engine_order(engine: "EngineConfig") -> list[str]:
    """The engines to try for a move, best first.

    "Auto" and "Maia" use the priority list. A chosen engine goes first and
    the list says what to use if it can't run. The built-in engine always
    works, so nothing comes after it.
    """
    order = list(engine.priority)
    if engine.kind in ENGINE_ORDER:
        order = [engine.kind] + [k for k in order if k != engine.kind]
    return order[: order.index("builtin") + 1]


@dataclass
class EngineConfig:
    kind: str = "auto"  # one of ENGINE_KINDS
    # Every engine in ENGINE_ORDER once, first choice first (set by dragging
    # in Settings).
    priority: list[str] = field(default_factory=lambda: list(ENGINE_ORDER))
    lc0_network: str = "medium"  # one of LC0_NETWORKS
    maia_rating: int = 1500  # one of MAIA_RATINGS
    depth: int = 18
    movetime_ms: int = 2000
    threads: int = 2
    hash_mb: int = 256
    multipv: int = 1
    # Use the opponent's thinking time to analyse their likely replies, so the
    # answer is ready (or nearly) as soon as they move. Stockfish only.
    ponder: bool = True
    # Remember Stockfish's answers for opening positions and show them at
    # once the next time the position is on the board (opening_cache.py).
    # Off unless turned on in Settings.
    opening_cache: bool = False
    # On your turn, steer away from moves that repeat the position into a
    # draw, unless every other move is clearly worse (engine.py).
    avoid_repetition: bool = True
    # Folder with Syzygy endgame tablebase files (*.rtbw / *.rtbz), passed to
    # Stockfish as SyzygyPath. Empty = none.
    syzygy_path: str = ""
    # While the board can't be seen (browser minimised or covered) or the PC
    # runs on battery: no thinking on the opponent's turn, and on battery
    # half the threads.
    power_saver: bool = True
    stockfish_path: str = ""
    builtin_depth: int = 4
    builtin_movetime_ms: int = 2000


@dataclass
class CaptureConfig:
    # Idle polling interval. While the board is changing it is polled much
    # faster and read as soon as two consecutive frames agree.
    interval_ms: int = 120
    # Optional extra wait after the board stops changing.
    settle_ms: int = 0
    # 1 = fixed settle delay after a change (<= 1.1.0), 2 = motion detection,
    # 3 = the extra settle delay was dropped once (26.2.0).
    timing_version: int = 3
    auto_follow: bool = True
    pixel_change_threshold: float = 0.35  # percent of changed board pixels
    # Keep the board in place when the browser window moves, find it again
    # when the window is resized or the page zoomed, and pause while the
    # window is minimised or covered.
    follow_window: bool = True


@dataclass
class OverlayConfig:
    enabled: bool = True
    color: str = "#81B64C"
    width: int = 10
    opacity: float = 0.85
    show_hud: bool = True
    only_my_turn: bool = True
    show_opponent_best: bool = False
    # Maia's guess at the opponent's move (with Maia chosen as the engine).
    show_maia: bool = False
    show_coordinates: bool = False
    # Best move plus up to two runner-up moves drawn as fainter, numbered arrows.
    arrows: int = 3
    # Colours of the second- and third-best arrows (the best uses ``color``).
    color_2: str = "#F2A93B"
    color_3: str = "#4FA3E8"
    # Arrows grow out of the moving piece when a new suggestion appears.
    animate: bool = True
    # Other moves the engine is weighing (0 = off), drawn as thin arrows in
    # ``color_candidates`` while it thinks; the search covers this many lines.
    candidates: int = 5
    color_candidates: str = "#B07CE8"
    # Keep the candidate arrows on the board once the search has finished.
    keep_candidates: bool = True
    # A thin frame around the watched board: always while the overlay is on;
    # ``outline_board`` keeps it when the overlay is switched off.
    outline_board: bool = False
    color_outline: str = "#81B64C"
    # Auto-detect, swap-side and keybinds buttons at the end of the move panel.
    show_buttons: bool = True
    # Evaluation bar beside the board.
    eval_bar: bool = True
    # off = arrows as usual; piece = only light up the piece to move;
    # tactic = only say whether there is a tactic (no move shown).
    hint_mode: str = "off"
    # Whether hint mode still shows the score.
    hint_score: bool = True
    # Grade badge (best, good, mistake...) on the last move:
    # off | mine (your moves) | both (yours and the opponent's).
    move_feedback: str = "both"
    # 2 = configs still on the old "mine" default were moved to "both" once.
    feedback_version: int = 2
    # Name of the opening in the move panel.
    show_opening: bool = True


@dataclass
class RecognitionConfig:
    score_threshold: float = 0.70
    cluster_threshold: float = 0.95
    # Learn new piece appearances from confirmed legal moves while playing.
    learn_during_play: bool = True
    trained: bool = False


@dataclass
class UiConfig:
    window_geometry: str = ""
    show_advanced: bool = False
    close_to_tray: bool = False
    # Master switch for all sounds (the name is kept for older configs).
    beep_on_move: bool = False
    # Event -> sound key; see SOUND_EVENTS.
    sounds: dict[str, str] = field(default_factory=default_sounds)
    sound_volume: int = 80  # percent
    # Version whose "What's new" pop-up was last shown ("" = never).
    last_seen_version: str = ""
    check_updates: bool = True
    skipped_version: str = ""  # an update the user chose to skip


@dataclass
class Config:
    board: BoardConfig = field(default_factory=BoardConfig)
    engine: EngineConfig = field(default_factory=EngineConfig)
    capture: CaptureConfig = field(default_factory=CaptureConfig)
    overlay: OverlayConfig = field(default_factory=OverlayConfig)
    recognition: RecognitionConfig = field(default_factory=RecognitionConfig)
    ui: UiConfig = field(default_factory=UiConfig)
    hotkeys: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_HOTKEYS))
    hotkeys_version: int = 2
    first_run: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _update_dataclass(obj: Any, data: dict[str, Any]) -> None:
    for f in fields(obj):
        if f.name not in data:
            continue
        current = getattr(obj, f.name)
        value = data[f.name]
        if is_dataclass(current) and isinstance(value, dict):
            _update_dataclass(current, value)
        elif f.name == "hotkeys":
            # Only known actions with string values are kept; a missing action
            # gets its default, an empty string means "disabled".
            merged = dict(DEFAULT_HOTKEYS)
            if isinstance(value, dict):
                merged.update(
                    {k: v.strip() for k, v in value.items() if k in DEFAULT_HOTKEYS and isinstance(v, str)}
                )
            setattr(obj, f.name, merged)
        elif is_dataclass(current):
            # Wrong type for a whole section: keep the defaults.
            continue
        else:
            setattr(obj, f.name, value)


def load_config() -> Config:
    cfg = Config()
    path = config_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("not a settings file")
            _update_dataclass(cfg, data)
            _migrate(cfg, data)
        except Exception as exc:
            # Start with defaults, but keep the file: the next save replaces it.
            kept = path.with_name("config.broken.json")
            log.error("Could not read %s (%s); keeping it as %s", path, exc, kept.name)
            try:
                path.replace(kept)
            except OSError as problem:
                log.error("Could not keep it: %s", problem)
    _sanitize(cfg)
    return cfg


def _migrate(cfg: Config, data: dict[str, Any]) -> None:
    capture = data.get("capture")
    version = capture.get("timing_version", 1) if isinstance(capture, dict) else 1
    if not isinstance(version, int):
        version = 1
    if version < 2:
        # Older versions saved their slow default timing; anything the user
        # changed by hand is kept.
        if cfg.capture.interval_ms == 500:
            cfg.capture.interval_ms = CaptureConfig.interval_ms
        if cfg.capture.settle_ms == 120:
            cfg.capture.settle_ms = CaptureConfig.settle_ms
    if version < 3:
        # Motion detection already waits for the pieces to stop moving, so an
        # extra settle delay only made every move slower. Drop it once; a
        # value set again afterwards is kept.
        cfg.capture.settle_ms = 0
    cfg.capture.timing_version = 3

    if not isinstance(data.get("hotkeys_version"), int) or data["hotkeys_version"] < 2:
        # Ctrl+Alt+Space was the old "Scan now" default, but other programs
        # (launchers, IME switchers, Claude's quick entry) often own it, so it
        # silently never fired. Move configs still on that default.
        if cfg.hotkeys.get("scan_now") == "Ctrl+Alt+Space":
            cfg.hotkeys["scan_now"] = DEFAULT_HOTKEYS["scan_now"]
    cfg.hotkeys_version = 2

    overlay = data.get("overlay")
    feedback_version = overlay.get("feedback_version", 1) if isinstance(overlay, dict) else 1
    if not isinstance(feedback_version, int) or feedback_version < 2:
        # 26.3.0 graded only your own moves by default. Rating the
        # opponent's moves too is the default now; "My moves" chosen again
        # afterwards is kept.
        if cfg.overlay.move_feedback == "mine":
            cfg.overlay.move_feedback = "both"
    cfg.overlay.feedback_version = 2

    if isinstance(overlay, dict) and "show_maia" not in overlay:
        # The guess used to follow the settings for the opponent's turn.
        cfg.overlay.show_maia = cfg.overlay.show_opponent_best or not cfg.overlay.only_my_turn

    ui = data.get("ui")
    if isinstance(ui, dict) and "sounds" not in ui and isinstance(ui.get("sound"), str):
        # Up to 1.1 one sound played for every detected move.
        cfg.ui.sounds = default_sounds()
        cfg.ui.sounds["opponent_move"] = ui["sound"]


def _int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError, OverflowError):
        number = default
    return max(lo, min(hi, number))


def _float(value: Any, default: float, lo: float, hi: float) -> float:
    try:
        number = float(value)
        if number != number:  # NaN
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        number = default
    return max(lo, min(hi, number))


def _bool(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _sanitize(cfg: Config) -> None:
    """Clamp every field so a hand-edited or corrupt config can never crash."""
    d_engine, d_capture, d_overlay = EngineConfig(), CaptureConfig(), OverlayConfig()
    d_recog, d_ui, d_board = RecognitionConfig(), UiConfig(), BoardConfig()

    e = cfg.engine
    e.depth = _int(e.depth, d_engine.depth, 1, 30)
    e.movetime_ms = _int(e.movetime_ms, d_engine.movetime_ms, 100, 60000)
    e.threads = _int(e.threads, d_engine.threads, 1, 32)
    e.hash_mb = _int(e.hash_mb, d_engine.hash_mb, 16, 4096)
    e.multipv = _int(e.multipv, d_engine.multipv, 1, 3)
    e.ponder = _bool(e.ponder, d_engine.ponder)
    e.opening_cache = _bool(e.opening_cache, d_engine.opening_cache)
    e.avoid_repetition = _bool(e.avoid_repetition, d_engine.avoid_repetition)
    e.power_saver = _bool(e.power_saver, d_engine.power_saver)
    if not isinstance(e.syzygy_path, str):
        e.syzygy_path = ""
    e.syzygy_path = e.syzygy_path.strip()[:1024]
    e.builtin_depth = _int(e.builtin_depth, d_engine.builtin_depth, 1, 8)
    e.builtin_movetime_ms = _int(e.builtin_movetime_ms, d_engine.builtin_movetime_ms, 100, 60000)
    if e.kind not in ENGINE_KINDS:
        e.kind = "auto"
    listed = [k for k in e.priority if k in ENGINE_ORDER] if isinstance(e.priority, list) else []
    e.priority = list(dict.fromkeys([*listed, *ENGINE_ORDER]))
    if e.lc0_network not in LC0_NETWORKS:
        e.lc0_network = d_engine.lc0_network
    e.maia_rating = round(_int(e.maia_rating, d_engine.maia_rating, MAIA_RATINGS[0], MAIA_RATINGS[-1]) / 100) * 100
    if not isinstance(e.stockfish_path, str):
        e.stockfish_path = ""

    c = cfg.capture
    c.interval_ms = _int(c.interval_ms, d_capture.interval_ms, 50, 3000)
    c.settle_ms = _int(c.settle_ms, d_capture.settle_ms, 0, 1000)
    c.pixel_change_threshold = _float(c.pixel_change_threshold, d_capture.pixel_change_threshold, 0.0, 20.0)
    c.auto_follow = _bool(c.auto_follow, d_capture.auto_follow)
    c.follow_window = _bool(c.follow_window, d_capture.follow_window)

    o = cfg.overlay
    o.width = _int(o.width, d_overlay.width, 3, 24)
    o.arrows = _int(o.arrows, d_overlay.arrows, 1, 3)
    o.candidates = _int(o.candidates, d_overlay.candidates, 0, MAX_CANDIDATES)
    o.opacity = _float(o.opacity, d_overlay.opacity, 0.15, 1.0)
    for name in ("color", "color_2", "color_3", "color_candidates", "color_outline"):
        value = getattr(o, name)
        if not isinstance(value, str) or not value.startswith("#") or len(value) not in (4, 7, 9):
            setattr(o, name, getattr(d_overlay, name))
    for name in (
        "enabled", "show_hud", "only_my_turn", "show_opponent_best", "show_maia", "show_coordinates", "animate",
        "keep_candidates", "outline_board", "show_buttons", "eval_bar", "show_opening", "hint_score",
    ):
        setattr(o, name, _bool(getattr(o, name), getattr(d_overlay, name)))
    if o.hint_mode not in HINT_MODES:
        o.hint_mode = d_overlay.hint_mode
    if o.move_feedback not in FEEDBACK_MODES:
        o.move_feedback = d_overlay.move_feedback

    r = cfg.recognition
    r.score_threshold = _float(r.score_threshold, d_recog.score_threshold, 0.40, 0.95)
    r.cluster_threshold = _float(r.cluster_threshold, d_recog.cluster_threshold, 0.80, 0.995)
    r.learn_during_play = _bool(r.learn_during_play, d_recog.learn_during_play)
    r.trained = _bool(r.trained, d_recog.trained)

    u = cfg.ui
    if not isinstance(u.window_geometry, str):
        u.window_geometry = ""
    for name in ("show_advanced", "close_to_tray", "beep_on_move", "check_updates"):
        setattr(u, name, _bool(getattr(u, name), getattr(d_ui, name)))
    for name in ("last_seen_version", "skipped_version"):
        value = getattr(u, name)
        setattr(u, name, value.strip()[:32] if isinstance(value, str) else "")
    u.sound_volume = _int(u.sound_volume, d_ui.sound_volume, 0, 100)
    from .sounds import is_valid_key

    chosen = u.sounds if isinstance(u.sounds, dict) else {}
    u.sounds = {
        event: chosen[event] if is_valid_key(chosen.get(event)) else default
        for event, default in default_sounds().items()
    }

    b = cfg.board
    b.user_color = b.user_color if b.user_color in ("white", "black") else d_board.user_color
    b.side_to_move = b.side_to_move if b.side_to_move in ("white", "black") else d_board.side_to_move
    b.flipped = _bool(b.flipped, d_board.flipped)
    if b.rect is not None:
        try:
            rect = [int(v) for v in b.rect]
            if len(rect) != 4 or rect[2] < 80 or rect[3] < 80:
                b.rect = None
            else:
                b.rect = rect
        except Exception:
            b.rect = None

    if not isinstance(cfg.hotkeys, dict):
        cfg.hotkeys = dict(DEFAULT_HOTKEYS)
    for key, fallback in DEFAULT_HOTKEYS.items():
        value = cfg.hotkeys.get(key)
        if not isinstance(value, str):
            cfg.hotkeys[key] = fallback  # missing -> default; "" stays disabled
    for key in list(cfg.hotkeys):
        if key not in DEFAULT_HOTKEYS:
            del cfg.hotkeys[key]
    cfg.first_run = _bool(cfg.first_run, True)


def save_config(cfg: Config) -> None:
    path = config_path()
    tmp = path.with_suffix(".json.tmp")
    try:
        tmp.write_text(json.dumps(cfg.to_dict(), indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        # A locked or read-only config must never take the app down.
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
