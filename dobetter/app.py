from __future__ import annotations

import dataclasses

import datetime as _dt
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

import chess
import numpy as np
from PySide6.QtCore import QFileSystemWatcher, QLockFile, QObject, QRectF, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from .board_locator import _grid_score, canonical_board, detect_board, refine_board_rect, warp_board
from .calibration import (
    BoardSetupDialog,
    PieceLabelDialog,
    RegionSelector,
    classification_from_labels,
)
from .capture import ScreenCapture, change_percent
from .coordinates import read_coordinates
from .castling import (
    HOME_KING,
    CastlingTracker,
    RIGHT_SQUARES,
    rights_from_board,
)
from .config import (
    APP_NAME,
    APP_VERSION,
    HINT_MODES,
    HOTKEY_LABELS,
    Config,
    appdata_dir,
    debug_dir,
    engine_order,
    load_config,
    resource_path,
    save_config,
)
from .engine import EngineBridge, find_stockfish
from . import lc0, opening_names, review
from .quick_eval import FEEDBACK as QUICK_FEEDBACK, REVIEW as QUICK_REVIEW, QuickEvaluator
from .review import GameRecord, eval_from_payload, eval_key, eval_key_fen, grade_move, position_key
from .hotkeys import HotkeyManager
from .main_window import FenDialog, MainWindow
from .maia import MaiaPredictor
from .overlay import HUD_ROW, OverlayWindow
from .overlay_controls import KeybindsPanel, OverlayButtons
from .piece_id import (
    AutoPieceIdentifier,
    AutoResult,
    CONFIDENT_BOARD,
    classification_from_auto,
)
from .position import (
    build_board_from_classification,
    describe_status,
    extend_line,
    game_over,
    match_observed_position,
    screen_conflicts,
    starts_over,
)
from .settings_ui import SettingsDialog
from .theme import apply_theme
from .update_ui import UpdateManager
from . import migration, updater
from .vision import (
    Classification,
    ExtractedBoard,
    PIECE_LABELS,
    TemplateLibrary,
    extract_board,
    index_for_square,
    pieces_look_upside_down,
    start_position_upside_down,
    square_for_index,
    start_position_labels,
)
from .widgets import format_eval, own_side
from . import sounds
from .winutil import (
    allow_front,
    board_covered,
    cursor_pos,
    is_desktop_window,
    is_own_window,
    on_battery,
    physical_screen_rect,
    primary_button_down,
    raise_no_activate,
    root_window_at,
    set_app_id,
    set_dpi_awareness,
    window_alive,
    window_cloaked,
    window_minimized,
    window_rect,
)

log = logging.getLogger(__name__)

# While the board is changing it is polled this often (ms) and read as soon as
# two consecutive frames agree, instead of waiting a fixed delay.
MOTION_POLL_MS = 35
# A board that never stops changing (an animation loop) is read anyway after
# this many seconds.
MAX_MOTION_S = 1.2
# While the mouse button is held on the board (a piece being dragged) the
# screen is left alone, for at most this many seconds.
# How often the board's window is checked (moved, minimised, covered), and
# how often for a moment after it moved, so the overlay keeps up.
FOLLOW_IDLE_MS = 400
FOLLOW_FAST_MS = 60
MAX_HOLD_PAUSE_S = 10.0
# How far back a forced mate found earlier in the game is followed.
KEEP_MATE_PLIES = 120


class Controller(QObject):
    changed = Signal()

    def __init__(self, app: QApplication, cfg: Config) -> None:
        super().__init__()
        self.app = app
        self.cfg = cfg
        self.window: Optional[MainWindow] = None

        self.capture = ScreenCapture()
        self.overlay = OverlayWindow()
        # Clickable extras: auto-detect, swap-side and keybinds buttons beside
        # the move panel, and the keybinds list they open (the overlay ignores clicks).
        self.overlay_buttons = OverlayButtons()
        self.overlay_buttons.detect_clicked.connect(self.auto_detect_board)
        self.overlay_buttons.swap_clicked.connect(self.toggle_turn)
        self.overlay_buttons.keybinds_clicked.connect(self.toggle_keybinds)
        self.keybinds_panel = KeybindsPanel()
        self.keybinds_panel.closed.connect(lambda: self.overlay_buttons.set_keybinds_open(False))
        self.engine = EngineBridge(self)
        self.engine.info.connect(self._engine_info)
        self.engine.finished.connect(self._engine_finished)
        self.engine.failed.connect(self._engine_failed)
        self.engine.fell_back.connect(self._engine_fell_back)

        self.hotkeys = HotkeyManager(self)
        self.hotkeys.triggered.connect(self._hotkey)
        self.hotkeys.registration_failed.connect(self._hotkeys_failed)
        self.hotkeys.install(app)

        self.library = TemplateLibrary.load()
        self.auto_pieces = AutoPieceIdentifier()
        self.tracker = CastlingTracker()
        self.board: Optional[chess.Board] = None
        # self.board plus the moves since the last capture or pawn move, so
        # repetitions can be seen. Only used while its position matches.
        self._line: Optional[chess.Board] = None
        self.classification: Optional[Classification] = None
        self.warped_image: Optional[np.ndarray] = None
        self.last_move: Optional[chess.Move] = None
        self.best_info: dict = {}
        self._engine_error = ""
        self.thinking = False
        self.analysis_paused = False
        # "Stop engine": no scanning and no analysis until started again. The
        # Stockfish process stays open so resuming is instant. Not saved.
        self.engine_stopped = False
        self.quitting = False

        # The engine searches start with ("stockfish", "lc0" or "builtin").
        self.engine_kind = ""
        self.engine_name = ""
        # Why another engine had to take over ("" when none had to).
        self.engine_problem = ""
        self.stockfish_path = ""
        # Maia guesses the opponent's next move: (FEN, rating, its moves).
        self.maia_on = False
        self._likely: tuple[str, int, list] = ("", 0, [])
        self.maia = MaiaPredictor(self)
        self.maia.predicted.connect(self._maia_predicted)
        self.maia.failed.connect(self._maia_failed)
        self._pick_engine()
        self.engine.settings_changed(cfg.engine)
        self.status_text = "No board"
        self.status_kind = ""
        self.footer_message = "Select your chess board to begin."
        self.hotkey_warning = ""

        self._last_frame: Optional[np.ndarray] = None
        self._pending_frame: Optional[np.ndarray] = None
        self._processing = False
        self._label_prompted = False
        self._orientation_note = ""
        # Orientation memory: which colour the coordinates last showed at the
        # bottom (True = White, None = unreadable), whether the user turned
        # the board by hand (and what the coordinates showed then), and
        # whether the pieces alone have already turned it once.
        self._screen_bottom: Optional[bool] = None
        self._manual_turn = False
        self._manual_turn_seen: Optional[bool] = None
        self._turned_by_pieces = False
        self._analysis_fen = ""
        self._capture_error_shown = False
        self._modal_open = False
        # UpdateManager, set by run_app once the window exists.
        self.updates = None
        # Consecutive scans whose best legal match still contradicts the
        # screen. One can be an animation frame; two in a row means drift.
        self._conflict_streak = 0
        self._rect_checked = False
        # Last frame seen while the board is changing (None when still).
        self._moving_frame: Optional[np.ndarray] = None
        # Previous board read; unchanged squares reuse its features.
        self._last_extracted: Optional[ExtractedBoard] = None
        self._moving_since = 0.0
        # When the mouse button went down on the board (None = not held), and
        # whether polling is paused for it.
        self._held_since: Optional[float] = None
        self._drag_paused = False

        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._poll)
        self.settle_timer = QTimer(self)
        self.settle_timer.setSingleShot(True)
        self.settle_timer.timeout.connect(self._process_pending)
        self.confirm_timer = QTimer(self)
        self.confirm_timer.setSingleShot(True)
        self.confirm_timer.setInterval(200)
        self.confirm_timer.timeout.connect(self._confirm_scan)
        # Position whose "best move ready" sound already played, so a re-analysis
        # of the same position (settings saved, rescan) stays quiet.
        self._best_sound_fen = ""

        # A second, small Stockfish for move feedback, the eval bar on the
        # opponent's turn and the game review.
        self.quick = QuickEvaluator(self)
        self.quick.set_path_hint(cfg.engine.stockfish_path)
        self.quick.set_syzygy(cfg.engine.syzygy_path)
        self.quick.evaluated.connect(self._quick_evaluated)
        # Deepest evaluation seen per position (review.eval_key).
        self._evals: dict[str, dict] = {}
        # Moves seen since the board was found, and the previous game.
        self._record: Optional[GameRecord] = None
        self._last_record: Optional[GameRecord] = None
        self._grades: dict = {}
        self._feedback_pending: list[int] = []
        self._feedback_note: tuple[str, Optional[str]] = ("", None)
        self._opening: Optional[tuple[str, str]] = None
        self._opening_fen = ""
        self._bar_value: Optional[tuple[float, str]] = None
        self._bar_requested = ""
        self._review_dialog = None
        # The board's window: followed when it moves; while it is minimised
        # or covered nothing is read and the overlay is hidden.
        self._follow_hwnd = 0
        self._follow_rect: Optional[tuple[int, int, int, int]] = None
        self._follow_save = False
        self._follow_fast_until = 0.0
        self._resize_since = 0.0
        self._board_hidden = False
        self._grid_base = 0.0
        self._grid_checked = 0.0
        self._low_grid = 0
        self._redetect_at = 0.0
        self._redetect_backoff = 5.0
        self._on_battery = False
        self._battery_checked = -100.0
        self.follow_timer = QTimer(self)
        self.follow_timer.timeout.connect(self._follow_tick)

    # ------------------------------------------------------------ lifecycle
    def attach_window(self, window: MainWindow) -> None:
        self.window = window
        self.changed.connect(window.refresh_all)
        window.refresh_all()
        self._register_hotkeys()
        if self.cfg.board.rect:
            self._set_status(
                "Watching" if self.cfg.capture.auto_follow else "Paused",
                "ok" if self.cfg.capture.auto_follow else "",
                "Reading the saved board…",
            )
            QTimer.singleShot(150, self.force_scan)
        else:
            self._set_status("No board", "", "Select your chess board to begin.")
        self._update_timer_state()
        # Open the chosen sound files now so the first one plays without delay.
        QTimer.singleShot(800, self._preload_sounds)

    def show_changelog(self) -> None:
        if self.updates is not None and not self._modal_open:
            self.updates.show_changelog()

    def check_for_updates(self) -> None:
        if self.updates is not None and not self._modal_open:
            self.updates.check(manual=True)

    def quit(self) -> None:
        if self.quitting:
            return
        self.quitting = True
        self.poll_timer.stop()
        self.settle_timer.stop()
        self.follow_timer.stop()
        if self._review_dialog is not None:
            try:
                self._review_dialog.close()
            except Exception:
                pass
        self.engine.shutdown()
        self.quick.shutdown()
        self.maia.shutdown()
        self.capture.close()
        self.hotkeys.close()
        self.keybinds_panel.close()
        self.overlay_buttons.close()
        self.overlay.close()
        sounds.player().close()
        if self.window is not None:
            try:
                self.cfg.ui.window_geometry = bytes(
                    self.window.saveGeometry().toBase64()
                ).decode("ascii")
            except Exception:
                pass
        try:
            save_config(self.cfg)
        except Exception:
            log.exception("Could not save config on exit")
        self.app.quit()

    # ------------------------------------------------------------- helpers
    def _set_status(self, text: str, kind: str = "", footer: Optional[str] = None) -> None:
        if kind == "warn" and (self.status_kind != "warn" or self.status_text != text):
            self._play_sound("warning")
        elif text == "Game over" and self.status_text != "Game over":
            self._play_sound("game_over")
        self.status_text = text
        self.status_kind = kind
        if footer is not None:
            self.footer_message = footer

    def _play_sound(self, event: str) -> None:
        ui = self.cfg.ui
        if not ui.beep_on_move or self.quitting:
            return
        try:
            sounds.player().play(ui.sounds.get(event, "none"), ui.sound_volume)
        except Exception:
            log.exception("Could not play the %s sound", event)

    def _preload_sounds(self) -> None:
        if self.quitting or not self.cfg.ui.beep_on_move:
            return
        for key in set(self.cfg.ui.sounds.values()):
            try:
                sounds.player().preload(key)
            except Exception:
                log.exception("Could not open sound %s", key)

    def _touch(self) -> None:
        self.changed.emit()

    def _hotkey_failure_text(self) -> str:
        failed = self.hotkeys.failed
        if not failed:
            return ""
        parts = [f"{HOTKEY_LABELS.get(action, action)} ({key})" for action, key in failed.items()]
        return (
            "Another program already uses these hotkeys: "
            + ", ".join(parts)
            + ". Pick other keys in Settings."
        )

    def _register_hotkeys(self) -> None:
        self.hotkeys.register(self.cfg.hotkeys)
        self.hotkey_warning = self._hotkey_failure_text()
        self._refresh_keybinds()
        if self.hotkey_warning:
            log.warning(self.hotkey_warning)
            if not self.thinking:
                self.footer_message = self.hotkey_warning

    def _hotkeys_failed(self, failures: list[str]) -> None:
        self.hotkey_warning = self._hotkey_failure_text()
        self._refresh_keybinds()
        if self.window is not None and self.hotkey_warning:
            self.window.notify("DoBetter", self.hotkey_warning)
        self._touch()

    def _hotkey(self, action: str) -> None:
        handlers = {
            "select_board": self.select_board,
            "scan_now": self.force_scan,
            "toggle_auto": lambda: self.set_auto_follow(not self.cfg.capture.auto_follow),
            "toggle_overlay": lambda: self.set_overlay_enabled(not self.cfg.overlay.enabled),
            "auto_detect": self.auto_detect_board,
            "toggle_engine": self.toggle_engine,
            "toggle_turn": self.toggle_turn,
            "flip_board": self.flip_board,
            "copy_fen": self.copy_fen,
            "review_game": self.review_game,
            "hint_mode": self.cycle_hint_mode,
            "settings": self.open_settings,
            "quit": self.quit,
        }
        handler = handlers.get(action)
        if handler is not None:
            self._play_sound("hotkey")
            handler()

    def _update_timer_state(self) -> None:
        if self.quitting:
            self.poll_timer.stop()
            return
        interval = max(50, int(self.cfg.capture.interval_ms))
        self._moving_frame = None
        if self.cfg.capture.auto_follow and self.cfg.board.rect and not self.engine_stopped:
            self.poll_timer.setInterval(interval)
            if not self.poll_timer.isActive():
                self.poll_timer.start()
        else:
            self.poll_timer.stop()
        self._update_follow_timer()

    def _is_my_turn(self) -> bool:
        if self.board is None:
            return False
        mine = chess.WHITE if self.cfg.board.user_color == "white" else chess.BLACK
        return self.board.turn == mine

    def game_board(self) -> Optional[chess.Board]:
        """The current position with the moves that led to it (since the
        last capture or pawn move), so the engine sees repetitions."""
        if self.board is None:
            return None
        line = self._line
        if line is not None and line.fen() == self.board.fen():
            return line.copy()
        return self.board.copy(stack=False)

    def _analysis_wanted(self) -> bool:
        if self.board is None:
            return False
        if game_over(self.game_board()):
            return False
        if (
            self.cfg.overlay.only_my_turn
            and not self._is_my_turn()
            and not self.cfg.overlay.show_opponent_best
        ):
            return False
        return True

    def best_move(self) -> Optional[chess.Move]:
        if self.board is None or not self.best_info:
            return None
        uci = self.best_info.get("best_move")
        if not uci:
            return None
        try:
            move = chess.Move.from_uci(uci)
        except Exception:
            return None
        return move if move in self.board.legal_moves else None

    @staticmethod
    def _game_over_text(board: chess.Board) -> str:
        if board.is_checkmate():
            winner = "Black" if board.turn == chess.WHITE else "White"
            return f"Checkmate — {winner} wins."
        if board.is_stalemate():
            return "Stalemate."
        if board.is_insufficient_material():
            return "Draw — insufficient material."
        if board.is_fifty_moves():
            return "Draw — fifty-move rule."
        if board.is_repetition():
            return "Draw — repetition."
        return f"Game over — {board.result(claim_draw=True)}."

    def _classify(self, extracted: ExtractedBoard) -> Classification:
        return self.library.classify(
            extracted.features,
            float(self.cfg.recognition.score_threshold),
        )

    # --------------------------------------------------------------- board
    def select_board(self) -> None:
        if self._processing or self._modal_open:
            return
        self._modal_open = True
        self.poll_timer.stop()
        self._hide_overlay()
        try:
            selector = RegionSelector(self.window)
            if selector.exec() != QDialog.DialogCode.Accepted:
                return
            if not selector.selected_rect or selector.screen_image is None:
                return
            setup = BoardSetupDialog(
                self.window,
                self.cfg,
                selector.screen_image,
                selector.screen_origin,
                initial_rect=list(selector.selected_rect),
            )
            if setup.exec() != QDialog.DialogCode.Accepted or not setup.result_rect:
                return
            self.cfg.board.rect = list(setup.result_rect)
            self._rect_checked = True  # the setup dialog already snapped it
            self.cfg.board.flipped = bool(setup.result_flipped)
            self.cfg.board.user_color = setup.result_user_color
            self.cfg.board.side_to_move = (
                "white" if setup.result_turn == chess.WHITE else "black"
            )
            self.cfg.first_run = False
            save_config(self.cfg)
            self._reset_game_state()
            self._forget_orientation()
            # The user has just said which side is at the bottom: keep it,
            # whatever the labels or pieces seem to say, until the site
            # itself turns the board round.
            self._hold_orientation(setup.result_coordinates)
            self._label_prompted = False
            self._last_frame = None
            self._pending_frame = None
            self.settle_timer.stop()
            self._update_timer_state()
            self._set_status("Scanning", "", "Reading the board…")
            self._touch()
            self.overlay_flash_board()
            self.force_scan()
        finally:
            self._modal_open = False
            if not self.quitting:
                self._update_timer_state()
                self._update_overlay()
                self._touch()

    def _reset_game_state(self) -> None:
        self.board = None
        self.classification = None
        self.last_move = None
        self.best_info = {}
        self.thinking = False
        self.analysis_paused = False
        self._analysis_fen = ""
        self.tracker.reset()
        self.engine.stop()
        self._conflict_streak = 0
        self.confirm_timer.stop()
        self._archive_record()
        self._opening = None
        self._opening_fen = ""
        self._bar_value = None
        self._forget_board_window()
        self._board_hidden = False

    def force_scan(self) -> None:
        if self.quitting or self._modal_open:
            return
        if not self.cfg.board.rect:
            self.select_board()
            return
        if self._processing:
            return
        frame = self._grab_board()
        if frame is None:
            return
        self._moving_frame = None
        self._set_status("Scanning", "", "Reading the board…")
        self._touch()
        self._pending_frame = frame
        self._process_pending()

    def _check_saved_rect(self) -> None:
        """Snap a rectangle saved by an older version onto the board grid."""
        self._rect_checked = True
        rect = self.cfg.board.rect
        if not rect:
            return
        pad = max(8, int(min(rect[2], rect[3]) * 0.03))
        x, y, w, h = rect
        ox, oy = max(0, x - pad), max(0, y - pad)
        try:
            area = self.capture.grab([ox, oy, w + (x - ox) + pad, h + (y - oy) + pad])
        except Exception:
            return
        if area is None or area.size == 0:
            return
        refined = refine_board_rect(area, (x - ox, y - oy, w, h))
        if refined is None:
            return
        new_rect = [refined[0] + ox, refined[1] + oy, refined[2], refined[3]]
        if new_rect != list(rect):
            log.info("Board rectangle snapped to grid: %s -> %s", rect, new_rect)
            self.cfg.board.rect = new_rect
            self._last_frame = None
            save_config(self.cfg)

    def _grab_board(self) -> Optional[np.ndarray]:
        rect = self.cfg.board.rect
        if not rect:
            self._set_status("No board", "", "Select your chess board first.")
            self._touch()
            return None
        if not self._rect_checked:
            self._check_saved_rect()
            rect = self.cfg.board.rect
        try:
            frame = self.capture.grab(rect)
        except Exception as exc:
            log.exception("Screen capture failed")
            self._set_status("Capture error", "warn", f"Screen capture failed: {exc}")
            self._capture_error_shown = True
            self._touch()
            return None
        if frame is None or frame.size == 0:
            self._set_status("Capture error", "warn", "The board area could not be captured.")
            self._touch()
            return None
        self._capture_error_shown = False
        return frame

    def _poll(self) -> None:
        if (
            self.quitting
            or self._processing
            or self._pending_frame is not None
            or not self.cfg.board.rect
            or not self.cfg.capture.auto_follow
            or self.engine_stopped
            or self._board_hidden
        ):
            return
        if self._holding_piece():
            # A piece is being dragged: leave the screen alone until it is
            # dropped. A frame with the piece under the cursor reads as a
            # wrong position, and grabbing the board every few milliseconds
            # competes with the browser drawing the drag. Only the mouse is
            # checked meanwhile, which costs next to nothing.
            self._drag_paused = True
            self._moving_frame = None
            self.poll_timer.setInterval(MOTION_POLL_MS)
            return
        if self._drag_paused:
            # Dropped: back to the normal pace. A move shows up below as a
            # change and is read once the drop animation has settled.
            self._drag_paused = False
            self.poll_timer.setInterval(max(50, int(self.cfg.capture.interval_ms)))
        if not self._rect_checked:
            self._check_saved_rect()
        try:
            frame = self.capture.grab(self.cfg.board.rect)
        except Exception as exc:
            if not self._capture_error_shown:
                self._capture_error_shown = True
                log.exception("Screen capture failed")
                self._set_status("Capture error", "warn", f"Screen capture failed: {exc}")
                self._touch()
            return
        if frame is None or frame.size == 0:
            return
        if self._capture_error_shown:
            # Capture works again: clear the stale error.
            self._capture_error_shown = False
            self._set_status("Scanning", "", "Screen capture recovered.")
            self._last_frame = None
            self._touch()
        threshold = float(self.cfg.capture.pixel_change_threshold)
        if self._moving_frame is None:
            if self._last_frame is not None and change_percent(self._last_frame, frame) < threshold:
                return
            if self._last_frame is not None:
                # Something started changing: watch it closely until it stops,
                # so the board is read right after the animation ends rather
                # than mid-move or after a fixed delay.
                self._moving_frame = frame
                self._moving_since = time.monotonic()
                self.poll_timer.setInterval(MOTION_POLL_MS)
                return
        else:
            still = change_percent(self._moving_frame, frame) < max(threshold, 0.05)
            if not still and time.monotonic() - self._moving_since < MAX_MOTION_S:
                self._moving_frame = frame
                return
            self._moving_frame = None
            self.poll_timer.setInterval(max(50, int(self.cfg.capture.interval_ms)))
        self._pending_frame = frame
        settle = max(0, int(self.cfg.capture.settle_ms))
        if settle:
            self.settle_timer.start(settle)
        else:
            self._process_pending()

    def _holding_piece(self) -> bool:
        """True while the main mouse button is held on or near the board,
        i.e. a piece is being dragged. Gives up after MAX_HOLD_PAUSE_S so a
        button that stays down cannot stop the board being read for good."""
        rect = self.cfg.board.rect
        held = False
        if rect and primary_button_down():
            pos = cursor_pos()
            if pos is not None:
                x, y, w, h = (int(v) for v in rect)
                # A dragged piece can be carried a little past the edge.
                margin = max(w, h) / 8.0
                held = (
                    x - margin <= pos[0] < x + w + margin
                    and y - margin <= pos[1] < y + h + margin
                )
        if not held:
            self._held_since = None
            return False
        now = time.monotonic()
        if self._held_since is None:
            self._held_since = now
        return now - self._held_since < MAX_HOLD_PAUSE_S

    def _confirm_scan(self) -> None:
        """Re-read the board after a scan that contradicted the tracked game."""
        if self.quitting or self._modal_open or self._processing or self._pending_frame is not None:
            return
        if self._holding_piece():
            # Mid-drag the screen shows the piece under the cursor; check
            # again shortly (the poll reads the board once it is dropped).
            self.confirm_timer.start()
            return
        frame = self._grab_board()
        if frame is None:
            return
        self._pending_frame = frame
        self._process_pending()

    def _process_pending(self) -> None:
        frame = self._pending_frame
        self._pending_frame = None
        if frame is None or self.quitting or self._processing:
            return
        self._processing = True
        try:
            self._last_frame = frame.copy()
            self._process_frame(frame)
            if self._orientation_note:
                # Shown after the read so the normal status text cannot hide it.
                self.footer_message = self._orientation_note
                self._orientation_note = ""
                self._touch()
        except Exception:
            log.exception("Board processing failed")
            self._set_status(
                "Read error",
                "warn",
                "Could not read the board. Re-select the board area or use Fix pieces.",
            )
            self._touch()
        finally:
            self._processing = False

    def _read_frame(self, frame: np.ndarray) -> ExtractedBoard:
        h, w = frame.shape[:2]
        warped = warp_board(frame, (0, 0, w, h))
        warped = canonical_board(warped, self.cfg.board.flipped)
        self.warped_image = warped
        extracted = extract_board(
            warped, previous=self._last_extracted, upside_down=self.cfg.board.flipped
        )
        self._last_extracted = extracted
        self.classification = self._classify(extracted)
        return extracted

    @staticmethod
    def _board_labels(board: chess.Board) -> list[Optional[str]]:
        labels: list[Optional[str]] = [None] * 64
        for square, piece in board.piece_map().items():
            labels[index_for_square(square)] = piece.symbol()
        return labels

    def _forget_orientation(self) -> None:
        """A new board area: forget the turns made on the old one."""
        self._screen_bottom = None
        self._manual_turn = False
        self._manual_turn_seen = None
        self._turned_by_pieces = False

    def _hold_orientation(self, seen: Optional[bool]) -> None:
        """The user set the side at the bottom by hand (Flip, Board setup): no
        automatic turn undoes it until the board's coordinates change from
        ``seen``, the colour they showed at the bottom then (None = not
        read yet; the next reading is taken as that)."""
        self._manual_turn = True
        self._manual_turn_seen = seen
        self._turned_by_pieces = False

    def _read_screen_bottom(self, frame: np.ndarray) -> Optional[bool]:
        """Which colour the board's coordinate labels show at the bottom of
        the screen (True = White), or None when there are none to read."""
        try:
            bottom = read_coordinates(frame)
        except Exception:
            log.exception("Could not read the board coordinates")
            bottom = None
        self._screen_bottom = bottom
        return bottom

    def _upside_down_reason(self, extracted: ExtractedBoard, frame: np.ndarray) -> Optional[str]:
        """Why the screen shows the board from the other side than the one
        configured (e.g. playing Black with "White at the bottom" set):
        "start", "coordinates" or "pieces"; None when it doesn't.

        The coordinate labels are the surest sign and decide whenever they
        can be read, either way. Without them the pieces decide, but only
        once per board, so a position that could be read either way never
        makes the board flip back and forth.
        """
        if start_position_upside_down(extracted.features):
            return "start"
        bottom = self._read_screen_bottom(frame)
        if self._manual_turn:
            # The user set the side at the bottom by hand: keep their choice
            # until the site itself turns the board round (its coordinates
            # change from what they showed when the user chose).
            if self._manual_turn_seen is None:
                self._manual_turn_seen = bottom
                return None
            if bottom is None or bottom == self._manual_turn_seen:
                return None
            self._manual_turn = False
        if bottom is not None:
            return "coordinates" if bottom == self.cfg.board.flipped else None
        if self._turned_by_pieces:
            return None
        labels = self.classification.label_grid() if self.classification is not None else []
        if sum(1 for label in labels if label in PIECE_LABELS) < 6 and self.board is None and self.auto_pieces.available:
            result = self.auto_pieces.identify(extracted)
            if result is not None and result.valid:
                labels = result.labels
        if not pieces_look_upside_down(labels):
            return None
        # A tracked game that itself looks "upside down" (rare, but legal)
        # and still matches the screen must not be turned around.
        if self.board is not None and pieces_look_upside_down(self._board_labels(self.board)):
            return None
        return "pieces"

    def _turn_board_around(self, reason: str) -> None:
        self.cfg.board.flipped = not self.cfg.board.flipped
        # The player's pieces are at the bottom on every chess site.
        self.cfg.board.user_color = "black" if self.cfg.board.flipped else "white"
        bottom = "Black" if self.cfg.board.flipped else "White"
        log.info("Board is shown with %s at the bottom (%s); orientation switched automatically", bottom, reason)
        self._last_extracted = None
        self._last_frame = None
        self._label_prompted = False
        if self.board is not None:
            if not any(self.board.legal_moves):
                # The game had ended, so this is a new one (the next puzzle),
                # which starts on the player's move.
                self.cfg.board.side_to_move = self.cfg.board.user_color
            self._reset_game_state()
        self._turned_by_pieces = reason == "pieces"
        self._manual_turn = False
        try:
            save_config(self.cfg)
        except Exception:
            log.exception("Could not save config after turning the board")
        why = "The board's coordinates show" if reason == "coordinates" else "The pieces show"
        if reason == "start":
            why = "The starting position shows"
        self._orientation_note = (
            f"{why} {bottom} at the bottom, so the board was turned around "
            f"and you are now playing {bottom}."
        )

    def _process_frame(self, frame: np.ndarray) -> None:
        extracted = self._read_frame(frame)
        reason = self._upside_down_reason(extracted, frame)
        if reason is not None:
            self._turn_board_around(reason)
            extracted = self._read_frame(frame)

        if self.board is None:
            if self._try_start_position(extracted):
                return

            turn = (
                chess.WHITE
                if self.cfg.board.side_to_move == "white"
                else chess.BLACK
            )

            # Automatic piece identification. The bundled model works for a
            # board that starts mid-game and for themes the template library has
            # never seen; it is preferred when it is very confident, or when the
            # learned library cannot produce a legal position.
            auto = self._auto_classify(extracted, turn)
            auto_labels = auto[0].label_grid() if auto is not None else None
            auto_confidence = auto[2].confidence if auto is not None else 0.0

            library_read = None
            if self.classification.unknown == 0:
                library_read = build_board_from_classification(
                    self.classification,
                    turn,
                    "home",
                    tracker=None,
                )

            use_auto = auto is not None and (
                auto_confidence >= 0.80 or library_read is None or library_read.board is None
            )
            if use_auto and auto_confidence >= CONFIDENT_BOARD:
                self._adopt_auto(extracted, auto[0], auto[1], auto[2])
                return

            if library_read is not None and library_read.board is not None:
                self.board = library_read.board
                self.last_move = None
                self._analysis_fen = ""
                self.tracker.reset()
                self.tracker.note_position(self.board)
                self.tracker.apply(self.board)
                self._set_status(
                    "Ready",
                    "ok",
                    "Board read. Analysis is running.",
                )
                self._begin_analysis()
                self._touch()
                return

            should_prompt = (
                len(self.library) == 0 or not self.cfg.recognition.trained
            ) and not self._label_prompted
            self._label_prompted = True
            if should_prompt:
                self._set_status(
                    "Check pieces",
                    "warn",
                    "Auto-detection needs a quick check before analysis can start.",
                )
                self._touch()
                if self._label_features(
                    extracted,
                    mode="replace",
                    title="Check auto-detected pieces",
                    initial_labels=auto_labels or self.classification.label_grid(),
                ):
                    return
            if library_read is not None and library_read.error:
                # Every square was read, but not into a legal position.
                why = library_read.error.rstrip(".")
                why = why[:1].lower() + why[1:]
                self._set_status(
                    "Check pieces",
                    "warn",
                    f"The board was read, but it isn't a legal position ({why}). "
                    "Click Fix pieces to check them.",
                )
            else:
                self._set_status(
                    "Needs labelling",
                    "warn",
                    f"{self.classification.unknown} squares are unrecognised. "
                    "Click Fix pieces to check them.",
                )
            self._touch()
            return

        if self._game_is_over(extracted) and self._next_game(extracted):
            return

        previous = self.board
        match = match_observed_position(
            previous,
            self.classification,
            castling_mode="home",
            tracker=self.tracker,
        )

        if (match.conflicts or match.resynced) and starts_over(previous, self.classification):
            if self._next_game(extracted):
                return

        accept_conflicts = False
        if match.conflicts and not match.resynced:
            # The best legal continuation still disagrees with the screen. A
            # single frame can be a piece mid-animation, so look again; if the
            # disagreement persists, the tracked game has drifted and the
            # position is rebuilt from the screen instead.
            self._conflict_streak += 1
            if self._conflict_streak < 2:
                self._set_status("Checking", "", "Double-checking the board…")
                self._touch()
                self.confirm_timer.start()
                return
            if self._resync_from_screen(extracted, match):
                return
            # The screen could not be read on its own either; fall back to the
            # best legal match and flag it as uncertain.
            self._conflict_streak = 0
            accept_conflicts = True
        else:
            self._conflict_streak = 0

        if match.resynced or (match.score >= 0.70 and (accept_conflicts or not match.conflicts)):
            if match.moves:
                sim = previous.copy(stack=False)
                for move in match.moves:
                    self.tracker.note_move(sim, move)
                    sim.push(move)
            self.tracker.note_position(match.board)
            self.tracker.apply(match.board)
            moved = bool(match.moves)
            if match.resynced:
                self._line = None  # rebuilt from the screen: history unknown
            elif moved:
                self._line = extend_line(self._line, previous, match.moves, match.board)
            self.board = match.board
            self.cfg.board.side_to_move = (
                "white" if self.board.turn == chess.WHITE else "black"
            )
            if moved:
                self.last_move = match.moves[-1]
                self._learn_from_moves(previous, match, extracted)
                if match.resynced:
                    self._archive_record()
                else:
                    try:
                        self._record_moves(previous, list(match.moves))
                    except Exception:
                        log.exception("Could not record the moves")
            if not match.resynced and not match.conflicts and match.score >= 0.95:
                self._repair_library(match.board, extracted)
            if moved:
                # After the move it is the mover's opponent's turn.
                self._play_sound("opponent_move" if self._is_my_turn() else "my_move")
            elif match.resynced:
                self.last_move = None
                self._archive_record()
            try:
                save_config(self.cfg)
            except Exception:
                log.exception("Could not save config after scan")

            if match.resynced:
                self._set_status(
                    "Resynced",
                    "warn",
                    "Position jumped; it was rebuilt from the screen. Check castling rights.",
                )
            elif match.uncertain or match.conflicts:
                self._set_status(
                    "Check pieces",
                    "warn",
                    "The position matched but recognition is uncertain. Use Fix pieces if the advice looks wrong.",
                )
            elif not moved and not self.best_info and not self.thinking:
                self._set_status("Ready", "ok", "Position unchanged.")
            if moved or match.resynced or (not self.best_info and not self.thinking):
                self._begin_analysis()
            else:
                self._update_overlay()
            self._touch()
            return

        if not match.conflicts and self._resync_from_screen(extracted, match):
            return
        self._set_status(
            "Position not found",
            "warn",
            "The screen does not match a legal move from the current position. "
            "Wait for the animation to finish, then Scan now.",
        )
        self._update_overlay()
        self._touch()

    def _game_is_over(self, extracted: ExtractedBoard) -> bool:
        """Whether the tracked game can't go on: it ended on the board, or
        (after a resignation, say) the screen shows the starting position or
        more new pieces than a site's promotion picker lays over the board:
        three, and perhaps its close button."""
        on_screen = sum(feature.occupied() for feature in extracted.features)
        return (
            not any(self.board.legal_moves)
            or on_screen > len(self.board.piece_map()) + 4
            or start_position_labels(extracted.features) is not None
        )

    def _next_game(self, extracted: ExtractedBoard) -> bool:
        """Once the tracked game can't go on (see ``_game_is_over`` and
        ``starts_over``), a screen that plainly shows other pieces holds a
        new game: the next puzzle, or a rematch. Before, such a screen was compared with the
        final position only, and where most squares still matched (most are
        empty) the finished game, and "Checkmate", stayed up.

        The new game is read from the screen with you to move: a puzzle
        starts on the solver's move (if the opponent's opening move still has
        to come, the next scan catches up), and the starting position is
        always White's. True when this frame was dealt with; False keeps the
        finished game while the screen shows its last position or can't be
        read yet (a result banner over the board, say).
        """
        if not screen_conflicts(self.board, self.classification):
            self._conflict_streak = 0
            return False
        # A single frame can be a banner or an animation: look once more.
        self._conflict_streak += 1
        if self._conflict_streak < 2:
            self.confirm_timer.start()
            return True
        if start_position_labels(extracted.features) is not None:
            log.info("The game ended and a new one started on the screen")
            self._reset_game_state()
            return self._try_start_position(extracted)
        mine = chess.WHITE if self.cfg.board.user_color == "white" else chess.BLACK
        built = self._screen_board(extracted, mine)
        if built is None:
            return False
        board, classification, auto_result = built
        log.info("The game ended and a new one is on the screen: %s", board.fen())
        self._reset_game_state()
        self.tracker.note_position(board)
        self.tracker.apply(board)
        self.board = board
        self.classification = classification
        self.cfg.board.side_to_move = "white" if board.turn == chess.WHITE else "black"
        if auto_result is not None:
            self._learn_auto(extracted, auto_result)
        else:
            self._repair_library(board, extracted)
        try:
            save_config(self.cfg)
        except Exception:
            log.exception("Could not save config after a new game")
        self._set_status("Ready", "ok", "New game read from the screen. Analysis is running.")
        self._begin_analysis()
        self._touch()
        return True

    def _screen_board(
        self,
        extracted: ExtractedBoard,
        turn: chess.Color,
    ) -> Optional[tuple[chess.Board, Classification, Optional[AutoResult]]]:
        """Build a legal position from the screen alone.

        Prefers the bundled piece model when it is confident (it is not
        affected by a mislabelled template library), then the library, then
        a less confident model read. Either side to move is tried, starting
        with ``turn``.
        """
        auto = None
        for side in (turn, not turn):
            auto = self._auto_classify(extracted, side)
            if auto is not None:
                break
        library_board = None
        if self.classification is not None and self.classification.unknown == 0:
            for side in (turn, not turn):
                read = build_board_from_classification(self.classification, side, "home", tracker=None)
                if read.board is not None:
                    library_board = read.board
                    break
        if auto is not None and auto[2].confidence >= 0.80:
            return auto[1], auto[0], auto[2]
        if library_board is not None:
            return library_board, self.classification, None
        if auto is not None and auto[2].confidence >= CONFIDENT_BOARD:
            return auto[1], auto[0], auto[2]
        return None

    def _resync_from_screen(self, extracted: ExtractedBoard, match) -> bool:
        turn = match.board.turn if match is not None else (
            chess.WHITE if self.cfg.board.side_to_move == "white" else chess.BLACK
        )
        built = self._screen_board(extracted, turn)
        if built is None:
            return False
        board, classification, auto_result = built
        if self.board is not None:
            fullmove = self.board.fullmove_number
            if self.board.turn == chess.BLACK and board.turn == chess.WHITE:
                fullmove += 1
            board.fullmove_number = max(1, fullmove)
        # Rights already lost stay lost; anything else follows the screen.
        self.tracker.note_position(board)
        self.tracker.apply(board)
        log.info("Tracked game drifted from the screen; resynced to %s", board.fen())
        self.board = board
        self.classification = classification
        self.last_move = None
        self._analysis_fen = ""
        self._conflict_streak = 0
        self.cfg.board.side_to_move = "white" if board.turn == chess.WHITE else "black"
        if auto_result is not None:
            self._learn_auto(extracted, auto_result)
        else:
            self._repair_library(board, extracted)
        try:
            save_config(self.cfg)
        except Exception:
            log.exception("Could not save config after resync")
        self._set_status(
            "Resynced",
            "warn",
            "The tracked game no longer matched the screen, so it was rebuilt from the screen. "
            "Check the side to move and castling rights.",
        )
        self._begin_analysis()
        self._touch()
        return True

    def _repair_library(self, board: chess.Board, extracted: ExtractedBoard) -> None:
        """Fix template samples that misread pieces of a confirmed position."""
        if not self.cfg.recognition.learn_during_play or self.classification is None:
            return
        features = []
        labels = []
        for cell in self.classification.cells:
            square = square_for_index(cell.index)
            piece = board.piece_at(square)
            if piece is None or not cell.feature.occupied():
                continue
            if cell.label in PIECE_LABELS and cell.label != piece.symbol():
                features.append(extracted.features[cell.index])
                labels.append(piece.symbol())
        # Many disagreements at once points at a bad read, not bad samples.
        if not features or len(features) > 3:
            return
        changed = self.library.correct(features, labels)
        if changed:
            log.info("Template library corrected for %s", ", ".join(labels))
            self.library.save()
            self.classification = self._classify(extracted)

    def _learn_from_moves(self, previous: chess.Board, match, extracted: ExtractedBoard) -> None:
        """Teach the template library the pieces confirmed by a legal match."""
        if not self.cfg.recognition.learn_during_play:
            return
        if not match.moves or match.score < 0.96 or match.resynced:
            return
        sim = previous.copy(stack=False)
        for move in match.moves[:-1]:
            sim.push(move)
        move = match.moves[-1]
        piece = sim.piece_at(move.from_square)
        if piece is None:
            return
        features = []
        labels = []
        destination = index_for_square(move.to_square)
        if piece.piece_type == chess.KING and abs(move.to_square - move.from_square) == 2:
            rank = 0 if piece.color == chess.WHITE else 7
            if chess.square_file(move.to_square) == 6:
                rook_from, rook_to = chess.square(7, rank), chess.square(5, rank)
            else:
                rook_from, rook_to = chess.square(0, rank), chess.square(3, rank)
            rook = sim.piece_at(rook_from)
            if rook is not None:
                features.append(extracted.features[index_for_square(rook_to)])
                labels.append(rook.symbol())
        promoted = piece
        if move.promotion:
            promoted = chess.Piece(move.promotion, piece.color)
        features.append(extracted.features[destination])
        labels.append(promoted.symbol())
        added = self.library.add_smart(features, labels)
        if added:
            self.library.save()
            self.cfg.recognition.trained = True
            try:
                save_config(self.cfg)
            except Exception:
                log.exception("Could not save config after learning a piece")

    def _auto_classify(
        self,
        extracted: ExtractedBoard,
        turn: chess.Color,
    ) -> Optional[tuple[Classification, chess.Board, AutoResult]]:
        """Read the whole board with the bundled piece classifier."""
        if not self.auto_pieces.available:
            return None
        result = self.auto_pieces.identify(extracted)
        if result is None or not result.valid or result.unknown:
            return None
        classification = classification_from_auto(extracted, result)
        read = build_board_from_classification(
            classification,
            turn,
            "home",
            tracker=None,
        )
        if read.board is None:
            return None
        return classification, read.board, result

    def _learn_auto(self, extracted: ExtractedBoard, result: AutoResult) -> None:
        """Store the high-confidence appearances for subsequent scans."""
        if len(self.library) and not self.cfg.recognition.learn_during_play:
            return
        features = []
        labels = []
        for feature in extracted.features:
            if not feature.occupied():
                continue
            label = result.labels[feature.index]
            probabilities = result.probability_for(feature.index)
            if (
                label in PIECE_LABELS
                and probabilities is not None
                and float(probabilities.max()) >= 0.85
            ):
                features.append(feature)
                labels.append(label)
        added = self.library.add_smart_batch(features, labels)
        # Drop near-identical samples saved under another piece.
        added += self.library.correct(features, labels, min_score=0.98)
        if added:
            self.library.save()
            self.cfg.recognition.trained = True
            try:
                save_config(self.cfg)
            except Exception:
                log.exception("Could not save config after auto-detection")

    def _adopt_auto(
        self,
        extracted: ExtractedBoard,
        classification: Classification,
        board: chess.Board,
        result: AutoResult,
    ) -> None:
        self.classification = classification
        self.warped_image = extracted.image
        self.board = board
        self.last_move = None
        self._analysis_fen = ""
        self.tracker.reset()
        self.tracker.note_position(board)
        self.tracker.apply(board)
        self.cfg.board.side_to_move = (
            "white" if board.turn == chess.WHITE else "black"
        )
        self.cfg.recognition.trained = True
        self._learn_auto(extracted, result)
        try:
            save_config(self.cfg)
        except Exception:
            log.exception("Could not save config after auto-detection")
        self._set_status(
            "Ready",
            "ok",
            f"Pieces auto-detected ({result.confidence * 100:.0f}% confidence). Analysis is running.",
        )
        self._begin_analysis()
        self._touch()

    def _try_start_position(self, extracted: ExtractedBoard) -> bool:
        labels = start_position_labels(extracted.features)
        if labels is None:
            return False
        # A fresh game: its pieces leave no doubt about the orientation, so
        # the pieces may turn the board again in later games.
        self._turned_by_pieces = False

        # Teach the template library every time a new theme appears at the
        # starting position. Existing samples that already classify correctly
        # are kept, so a library can cover several piece sets.
        indices = sorted(labels)
        if len(self.library) == 0:
            to_learn = indices
        else:
            probe = self.library.classify(
                [extracted.features[i] for i in indices], 0.80
            )
            to_learn = [
                index
                for n, index in enumerate(indices)
                if probe.cells[n].label != labels[index]
            ]
        if to_learn:
            self.library.add(
                [extracted.features[i] for i in to_learn],
                [labels[i] for i in to_learn],
            )
            self.library.save()
            self.cfg.recognition.trained = True
            save_config(self.cfg)

        full_labels: list[Optional[str]] = [labels.get(i) for i in range(64)]
        classification = classification_from_labels(extracted, full_labels, 1.0)
        self.classification = classification
        self.tracker.reset()
        read = build_board_from_classification(
            classification,
            chess.WHITE,
            "home",
            self.tracker,
        )
        if read.board is None:
            self._set_status(
                "Position invalid",
                "warn",
                read.error or "The starting position could not be validated.",
            )
            self._touch()
            return True
        self.board = read.board
        self.cfg.board.side_to_move = "white"
        self.last_move = None
        self._analysis_fen = ""
        save_config(self.cfg)
        self._set_status(
            "Ready",
            "ok",
            "Starting position learned and recognised.",
        )
        self._begin_analysis()
        self._touch()
        return True

    def _label_features(
        self,
        extracted: ExtractedBoard,
        mode: str,
        title: str,
        initial_labels: Optional[list[Optional[str]]] = None,
    ) -> bool:
        if self.window is None:
            return False
        if self._modal_open:
            return False
        self._modal_open = True
        self.poll_timer.stop()
        try:
            dialog = PieceLabelDialog(
                self.window,
                self.cfg,
                extracted.image,
                extracted,
                self.library,
                mode=mode,
                turn=(
                    self.board.turn
                    if self.board is not None
                    else (
                        chess.WHITE
                        if self.cfg.board.side_to_move == "white"
                        else chess.BLACK
                    )
                ),
                initial_labels=initial_labels,
                title=title,
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
        finally:
            self._modal_open = False
            if not self.quitting:
                self._update_timer_state()
        # Use the user's group assignments as the source of truth for this
        # calibration board. A fresh classification could re-detect a group the
        # user deliberately marked as empty, or reuse an old wrong template.
        self.classification = classification_from_labels(
            extracted,
            dialog.result_labels,
            1.0,
        )
        self.warped_image = extracted.image
        if self.classification.unknown:
            self._set_status(
                "Needs labelling",
                "warn",
                f"{self.classification.unknown} squares are still unknown. "
                "Use Fix pieces to label them.",
            )
            self._touch()
            return True
        if self.board is not None and starts_over(self.board, self.classification):
            self.tracker.reset()  # another game: the last one's castling limits are over
        read = build_board_from_classification(
            self.classification,
            dialog.result_turn,
            "home",
            self.tracker,
        )
        if read.board is None:
            self._set_status(
                "Position invalid",
                "warn",
                read.error or "The labelled pieces do not form a legal position.",
            )
            self._touch()
            return True
        self.board = read.board
        self.last_move = None
        self._analysis_fen = ""
        self.cfg.board.side_to_move = (
            "white" if dialog.result_turn == chess.WHITE else "black"
        )
        self.cfg.recognition.trained = True
        save_config(self.cfg)
        self._set_status("Ready", "ok", "Piece set saved. Analysis is running.")
        self._begin_analysis()
        self._touch()
        return True

    def _extract_now(self) -> Optional[ExtractedBoard]:
        frame = self._grab_board()
        if frame is None:
            return None
        h, w = frame.shape[:2]
        warped = warp_board(frame, (0, 0, w, h))
        warped = canonical_board(warped, self.cfg.board.flipped)
        self.warped_image = warped
        self._last_frame = frame.copy()
        extracted = extract_board(
            warped, previous=self._last_extracted, upside_down=self.cfg.board.flipped
        )
        self._last_extracted = extracted
        self.classification = self._classify(extracted)
        return extracted

    # -------------------------------------------------------------- actions
    def set_auto_follow(self, enabled: bool) -> None:
        self.cfg.capture.auto_follow = bool(enabled)
        save_config(self.cfg)
        self._update_timer_state()
        if self.engine_stopped:
            state = "on" if self.cfg.capture.auto_follow else "off"
            self._set_status("Stopped", "", f"Auto-follow is {state}. It applies once the engine is started again.")
        elif self.cfg.capture.auto_follow:
            self._set_status("Watching", "ok", "Auto-follow is watching the board.")
        else:
            self._set_status("Paused", "", "Auto-follow is off. Use Scan now to read the board.")
            if self.board is not None:
                self._update_overlay()
        self._touch()

    def set_overlay_enabled(self, enabled: bool) -> None:
        self.cfg.overlay.enabled = bool(enabled)
        save_config(self.cfg)
        self._update_overlay()
        self._touch()

    # ------------------------------------------------------- engine on/off
    def toggle_engine(self) -> None:
        self.set_engine_stopped(not self.engine_stopped)

    def set_engine_stopped(self, stopped: bool) -> None:
        """Stop (or restart) scanning and analysis without closing anything."""
        stopped = bool(stopped)
        if self.quitting or stopped == self.engine_stopped:
            self._touch()
            return
        self.engine_stopped = stopped
        if stopped:
            self.engine.stop()
            self.poll_timer.stop()
            self.settle_timer.stop()
            self.confirm_timer.stop()
            self._pending_frame = None
            self._moving_frame = None
            self.thinking = False
            self.analysis_paused = False
            self.best_info = {}
            self._engine_error = ""
            self._analysis_fen = ""
            self._set_status("Stopped", "", self._stopped_footer())
            self._update_overlay()
            self._touch()
            return
        self._last_frame = None
        self._update_timer_state()
        if self.cfg.board.rect:
            self._set_status("Scanning", "", "Engine started. Reading the board…")
            self._touch()
            # A queued scan would otherwise be skipped while a frame is mid-read.
            if self._processing or self._modal_open:
                QTimer.singleShot(200, self._resume_scan)
            else:
                self.force_scan()
        else:
            self._set_status("No board", "", "Select your chess board to begin.")
        self._update_overlay()
        self._touch()

    def _resume_scan(self) -> None:
        if not self.engine_stopped and not self.quitting:
            self.force_scan()

    def _stopped_footer(self) -> str:
        key = self.cfg.hotkeys.get("toggle_engine", "")
        how = f"Start engine ({key})" if key else "Start engine"
        return f"Engine stopped: no scanning or analysis. Press {how} to continue."

    # ---------------------------------------------------- board auto-detect
    def _detect_screens(self) -> list[tuple[int, int, int, int]]:
        """Monitors to search, physical pixels; the board's current one first."""
        rects = []
        for screen in QGuiApplication.screens():
            try:
                rects.append(tuple(int(v) for v in physical_screen_rect(screen)))
            except Exception:
                continue
        found = self._overlay_screen()
        if found is not None:
            current = tuple(int(v) for v in found[1])
            rects.sort(key=lambda r: r != current)
        return rects

    def find_board_on_screen(self) -> Optional[tuple[list[int], float]]:
        """Search every monitor for a chessboard: (rect, score) or None."""
        best: Optional[tuple[list[int], float]] = None
        for sx, sy, sw, sh in self._detect_screens():
            if sw <= 0 or sh <= 0:
                continue
            try:
                image = self.capture.grab([sx, sy, sw, sh])
            except Exception:
                log.exception("Screen capture for board detection failed")
                continue
            if image is None or image.size == 0:
                continue
            detection = detect_board(image)
            if detection is None:
                continue
            rect = detection.rect
            try:
                rect = refine_board_rect(image, rect) or rect
            except Exception:
                pass
            absolute = [int(rect[0]) + sx, int(rect[1]) + sy, int(rect[2]), int(rect[3])]
            if best is None or detection.score > best[1]:
                best = (absolute, float(detection.score))
        return best

    def auto_detect_board(self) -> None:
        """Find the board on screen and watch it, without the selection dialog."""
        if self.quitting or self._modal_open or self._processing:
            return
        found = self.find_board_on_screen()
        if found is None:
            key = self.cfg.hotkeys.get("select_board", "")
            how = f"Select board ({key})" if key else "Select board"
            self._set_status(
                "No board found",
                "warn",
                f"Couldn't find a chessboard on screen. Make sure it is fully visible, or use {how}.",
            )
            self._touch()
            return
        rect, score = found
        old = self.cfg.board.rect
        same = bool(old) and all(abs(a - b) <= 3 for a, b in zip(old, rect))
        log.info("Auto-detected board %s (score %.1f, previous %s)", rect, score, old)
        if not same:
            self.cfg.board.rect = list(rect)
            self.cfg.first_run = False
            save_config(self.cfg)
            self._reset_game_state()
            self._forget_orientation()
            self._label_prompted = False
            self._last_frame = None
            self._pending_frame = None
            self.settle_timer.stop()
        self._rect_checked = True  # already snapped to the grid
        self._update_timer_state()
        self.overlay_flash_board()
        if self.engine_stopped:
            self._set_status("Stopped", "", "Board found. " + self._stopped_footer())
            self._touch()
            return
        self._set_status("Scanning", "", "Board found. Reading it…" if not same else "Same board as before. Reading it…")
        self._touch()
        self.force_scan()

    def overlay_flash_board(self) -> None:
        """Outline the watched board for a moment, overlay on or off."""
        if not self.cfg.board.rect or self.quitting:
            return
        self.overlay.flash_outline()
        self._update_overlay()
        # Take the frame down again afterwards when nothing else is shown.
        QTimer.singleShot(int(self.overlay.FLASH_MS) + 60, self._update_overlay)

    def uses_builtin_engine(self) -> bool:
        """True when analysis runs on the built-in engine (by choice or fallback)."""
        return self.engine_kind == "builtin"

    def _pick_engine(self) -> None:
        """Note which engine the next search starts with."""
        cfg = self.cfg.engine
        self.stockfish_path = find_stockfish(cfg.stockfish_path)
        kind = self.engine.available_engines(cfg)[0][0]
        if kind != self.engine_kind:
            self.engine_kind = kind
            self.engine_name = {"stockfish": "Stockfish", "lc0": "Lc0"}.get(kind, "Built-in engine")
        self.maia_on = cfg.kind == "maia" and lc0.maia_ready(cfg.maia_rating)

    def missing_engine_text(self) -> str:
        """What to tell the user when the engine they chose is not there."""
        cfg = self.cfg.engine
        used = "The built-in engine" if self.engine_kind == "builtin" else self.engine_name
        if cfg.kind == "maia" and not self.maia_on:
            return "Maia is not installed. Download it in Settings to see your opponent's likely moves."
        if cfg.kind == "lc0" and not lc0.lc0_ready(cfg):
            return f"Lc0 is not installed. Download it in Settings. {used} will be used."
        if not self.stockfish_path and (
            cfg.kind == "stockfish" or (cfg.kind == "auto" and self.engine_kind == "builtin" and cfg.priority[0] != "builtin")
        ):
            return f"Stockfish was not found. {used} will be used."
        return ""

    def set_engine_limits(self, depth: int, movetime_ms: int) -> None:
        movetime = max(100, min(60000, int(movetime_ms)))
        if self.uses_builtin_engine():
            self.cfg.engine.builtin_depth = max(1, min(8, int(depth)))
            self.cfg.engine.builtin_movetime_ms = movetime
        else:
            self.cfg.engine.depth = max(1, min(30, int(depth)))
            self.cfg.engine.movetime_ms = movetime
        save_config(self.cfg)
        if self.board is not None:
            self._begin_analysis()
        self._touch()

    def flip_board(self) -> None:
        self.cfg.board.flipped = not self.cfg.board.flipped
        # The player's pieces are at the bottom on every chess site.
        self.cfg.board.user_color = "black" if self.cfg.board.flipped else "white"
        # Turned by hand: no automatic turn undoes it until the site itself
        # turns the board (its coordinates change).
        self._hold_orientation(self._screen_bottom)
        save_config(self.cfg)
        self._last_frame = None
        if self.cfg.board.rect:
            self.force_scan()
        self._update_overlay()
        self._touch()

    def toggle_turn(self) -> None:
        """Make it the other side's move (when the app guessed wrong)."""
        if self.board is None:
            self._set_status("No board", "warn", "Read a board first, then switch whose move it is.")
            self._touch()
            return
        board = self.board.copy(stack=False)
        board.turn = not board.turn
        board.ep_square = None
        if not board.is_valid():
            self._set_status(
                "Turn unchanged",
                "warn",
                "It cannot be the other side's move here: " + describe_status(board.status()),
            )
            self._touch()
            return
        self.board = board
        self.last_move = None
        self.cfg.board.side_to_move = (
            "white" if self.board.turn == chess.WHITE else "black"
        )
        save_config(self.cfg)
        side = "White" if self.board.turn == chess.WHITE else "Black"
        if not self.engine_stopped:
            self._set_status("Turn switched", "", f"{side} to move. Analysing…")
        self._begin_analysis()
        self._touch()

    def set_castling(self, letter: str, checked: bool) -> None:
        if self.board is None:
            return
        square = RIGHT_SQUARES.get(letter)
        if square is None:
            return
        bit = chess.BB_SQUARES[square]
        if checked:
            color = chess.WHITE if letter.isupper() else chess.BLACK
            king = self.board.king(color)
            rook = self.board.piece_at(square)
            if (
                king != HOME_KING[color]
                or rook is None
                or rook.piece_type != chess.ROOK
                or rook.color != color
            ):
                self._set_status(
                    "Castling unavailable",
                    "warn",
                    "That castling right cannot exist: the king or rook is not on its home square.",
                )
                self._touch()
                return
            self.board.castling_rights |= bit
            self.tracker.lost.discard(letter)
        else:
            self.board.castling_rights &= ~bit
            self.tracker.lost.add(letter)
        self._begin_analysis()
        self._touch()

    def new_game(self) -> None:
        self._archive_record()
        self._bar_value = None
        self.board = chess.Board()
        self.tracker.reset()
        self.last_move = None
        self.best_info = {}
        self.classification = None
        self.cfg.board.side_to_move = "white"
        self._analysis_fen = ""
        self._last_frame = None
        save_config(self.cfg)
        self._set_status("Ready", "ok", "New game. The next scan will follow the screen.")
        self._begin_analysis()
        if self.cfg.board.rect:
            self.force_scan()
        self._touch()

    def load_fen_dialog(self) -> None:
        if self._modal_open:
            return
        self._modal_open = True
        accepted = False
        try:
            dialog = FenDialog(self.window, self.board.fen() if self.board else "")
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            self._modal_open = False
        if not accepted:
            return
        try:
            board = chess.Board(dialog.fen())
        except ValueError as exc:
            self._set_status("Invalid FEN", "warn", f"That FEN could not be loaded: {exc}")
            self._touch()
            return
        self._archive_record()
        self._bar_value = None
        self.board = board
        self.tracker.reset()
        for letter, square in RIGHT_SQUARES.items():
            if not (board.castling_rights & chess.BB_SQUARES[square]):
                self.tracker.lost.add(letter)
        self.tracker.note_position(board)
        self.tracker.apply(board)
        self.cfg.board.side_to_move = (
            "white" if board.turn == chess.WHITE else "black"
        )
        self.last_move = None
        self.best_info = {}
        self.classification = None
        self._analysis_fen = ""
        self._last_frame = None
        save_config(self.cfg)
        self._set_status("Ready", "ok", "FEN loaded. Scan now to sync with the screen.")
        self._begin_analysis()
        self._touch()

    def copy_fen(self) -> None:
        if self.board is None:
            return
        self.app.clipboard().setText(self.board.fen())
        self._set_status("Copied", "ok", "FEN copied to the clipboard.")
        self._touch()

    def fix_recognition(self) -> None:
        if self._modal_open:
            return
        extracted = self._extract_now()
        if extracted is None:
            return
        initial = (
            self.classification.label_grid()
            if self.classification is not None
            else None
        )
        self._label_features(
            extracted,
            mode="add",
            title="Fix piece recognition",
            initial_labels=initial,
        )
        self._touch()

    def recalibrate_pieces(self) -> None:
        if self._modal_open:
            return
        extracted = self._extract_now()
        if extracted is None:
            return
        self._modal_open = True
        try:
            answer = QMessageBox.question(
                self.window,
                "Recalibrate piece set",
                "This replaces the learned piece templates with the groups on the current board. "
                "Only continue when the board shows all the pieces you want to recognise.\n\n"
                "A fresh starting position is ideal.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        finally:
            self._modal_open = False
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._label_features(
            extracted,
            mode="replace",
            title="Recalibrate the piece set",
            initial_labels=None,
        )
        self._touch()

    def _debug_move(self) -> Optional[tuple[int, int]]:
        """The arrow to draw into debug images: the one on screen, or else the
        engine's current best move."""
        shown = self.overlay.shown_move() if self.overlay is not None else None
        if shown is not None:
            return shown
        if not self.best_info.get("final"):
            return None
        move = self.best_move()
        return (move.from_square, move.to_square) if move is not None else None

    def _debug_arrow_width(self, image_width: int) -> float:
        """Overlay arrow width scaled from the on-screen board to the image."""
        width = float(self.cfg.overlay.width)
        rect = self.cfg.board.rect
        if rect and rect[2] > 0:
            dpr = 1.0
            found = self._overlay_screen()
            if found is not None:
                dpr = found[0].devicePixelRatio() or 1.0
            width *= image_width / (rect[2] / dpr)
        return max(3.0, width)

    def save_debug_image(self) -> None:
        if self.warped_image is None or self.classification is None:
            self._set_status("No image", "warn", "Scan the board first.")
            self._touch()
            return
        import cv2

        from .vision import annotate_debug

        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        folder = debug_dir()
        raw_path = folder / f"board-{stamp}.png"
        annotated = annotate_debug(self.warped_image, self.classification)
        cv2.imwrite(str(raw_path), cv2.cvtColor(self.warped_image, cv2.COLOR_RGB2BGR))
        annotated_path = folder / f"board-{stamp}-labels.png"
        move = self._debug_move()
        if move is not None:
            from .overlay import draw_move_on_image

            width = self._debug_arrow_width(self.warped_image.shape[1])
            colour = self.cfg.overlay.color
            # The scanned image is always stored with White at the bottom, so
            # the labels image gets the arrow unflipped; the second image is
            # the board the way it looks on screen, with the overlay on top.
            annotated = draw_move_on_image(annotated, move[0], move[1], colour, width, False)
            screen = self.warped_image
            if self.cfg.board.flipped:
                screen = np.ascontiguousarray(screen[::-1, ::-1])
            screen = draw_move_on_image(
                screen, move[0], move[1], colour, width, self.cfg.board.flipped
            )
            cv2.imwrite(
                str(folder / f"board-{stamp}-overlay.png"),
                cv2.cvtColor(screen, cv2.COLOR_RGB2BGR),
            )
        cv2.imwrite(str(annotated_path), cv2.cvtColor(annotated, cv2.COLOR_RGB2BGR))
        self._set_status(
            "Debug saved",
            "ok",
            f"Debug images saved to {folder}",
        )
        if self.window is not None:
            self.window.notify("DoBetter", f"Debug images saved to {folder}")
        self._touch()

    def open_settings(self) -> None:
        if self._modal_open:
            return
        self._modal_open = True
        self.poll_timer.stop()
        # Switch our hotkeys off while Settings is open: pressing one in a
        # hotkey field then records it instead of firing it, and the dialog
        # can tell which combinations belong to other programs.
        self.hotkeys.unregister_all()
        accepted = False
        clear_library = False
        clear_openings = False
        try:
            dialog = SettingsDialog(
                self.window,
                self.cfg,
                library_size=len(self.library),
                openings=self.engine.openings,
                speed=self.engine.speed,
            )
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            clear_library = dialog.clear_library_requested
            clear_openings = dialog.clear_openings_requested
            dialog.deleteLater()
        finally:
            self._modal_open = False
            if not self.quitting:
                if not accepted:
                    self._register_hotkeys()
                self._update_timer_state()
        if not accepted:
            self._touch()
            return
        if clear_library:
            self.library.clear()
            self.library.save()
            self.cfg.recognition.trained = False
            self._last_frame = None
            log.info("Learned piece library cleared from Settings")
        if clear_openings:
            self.engine.openings.clear()
            log.info("Remembered opening positions cleared from Settings")
        save_config(self.cfg)
        self.engine_problem = ""
        self.engine.settings_changed(self.cfg.engine)
        self._pick_engine()
        self.quick.set_path_hint(self.cfg.engine.stockfish_path)
        self.quick.set_syzygy(self.cfg.engine.syzygy_path)
        self._bar_requested = ""
        if self.cfg.overlay.move_feedback == "off":
            self._feedback_pending = []
            self._clear_feedback()
        self._register_hotkeys()
        self._update_timer_state()
        self._preload_sounds()
        if self.board is not None:
            self._begin_analysis()
        else:
            self._update_overlay()
        if self.footer_message.startswith("Auto-follow") and not self.cfg.capture.auto_follow:
            self._set_status("Paused", "", self.footer_message)
        self._touch()
        missing = self.missing_engine_text()
        if missing and self.window is not None:
            self.window.notify("DoBetter", missing)

    # ------------------------------------------------ game record / feedback
    def _user_colour(self) -> chess.Color:
        return chess.WHITE if self.cfg.board.user_color == "white" else chess.BLACK

    def _quick_ready(self) -> bool:
        return self.quick.available()

    def _store_eval(self, key: str, ev: dict) -> None:
        """Keep the deepest evaluation seen for each position. A forced
        mate, once found, beats any ordinary score: the search that gives
        the score just has not reached the mate."""
        if not key or not ev:
            return
        old = self._evals.get(key)
        if old is not None:
            old_mate = old.get("mate") is not None
            new_mate = ev.get("mate") is not None
            if old_mate and not new_mate:
                return
            if old_mate == new_mate and int(old.get("depth") or 0) > int(ev.get("depth") or 0):
                return
        self._evals[key] = ev
        if len(self._evals) > 6000:
            for stale in list(self._evals)[:1500]:
                del self._evals[stale]

    def _store_payload(self, payload: dict) -> None:
        """Remember the main engine's score for the position it searched
        (any forced mate it finds, and other scores from depth 10).
        Lc0 scores on another scale: moves are only graded with its scores
        when there is no Stockfish to do it."""
        if payload.get("engine_kind") == "lc0" and self._quick_ready():
            return
        depth = int(payload.get("depth") or 0)
        if not payload.get("final") and depth < 10 and (payload.get("mate") is None or depth < 6):
            return
        fen = str(payload.get("fen") or self._analysis_fen or "")
        if not fen:
            return
        ev = eval_from_payload(payload)
        if ev is not None:
            self._store_eval(eval_key_fen(fen), ev)

    def _quick_evaluated(self, key: str, ev: dict) -> None:
        if self.quitting:
            return
        self._store_eval(key, ev)
        self._try_feedback()
        if self.board is not None and key == eval_key(self.board):
            self._update_overlay()
            self._touch()  # the main window's eval bar

    def _archive_record(self) -> None:
        """Put the game being recorded aside (for Review game) and forget
        the feedback that belonged to it."""
        record = self._record
        if record is not None and len(record) >= 2:
            self._last_record = record
        self._record = None
        self._grades = {}
        self._feedback_pending = []
        self._clear_feedback()

    def _clear_feedback(self) -> None:
        self._feedback_note = ("", None)
        self.overlay.set_badge(None)

    def _record_moves(self, previous: chess.Board, moves: list) -> None:
        """Add the moves just seen to the game record and queue them for
        feedback."""
        record = self._record
        if record is None or record.end_key() != position_key(previous):
            self._archive_record()
            record = self._record = GameRecord(previous)
        first = len(record)
        for move in moves:
            if not record.push(move):
                log.info("Move %s does not continue the recorded game; starting a new record", move)
                self._archive_record()
                if self.board is not None:
                    self._record = GameRecord(self.board)
                return
        self._clear_feedback()
        mode = self.cfg.overlay.move_feedback
        if mode == "off":
            self._feedback_pending = []
            return
        mine = self._user_colour()
        # Only the newest few moves are worth a badge.
        self._feedback_pending = [p for p in self._feedback_pending if p >= len(record) - 3]
        for ply in range(first, len(record)):
            colour = record.start.turn if ply % 2 == 0 else (not record.start.turn)
            if mode == "both" or colour == mine:
                self._feedback_pending.append(ply)
        self._try_feedback()

    def _try_feedback(self) -> None:
        """Grade the moves waiting for feedback whose evaluations are in,
        and ask the quick evaluator for the ones that are missing."""
        record = self._record
        if record is None or not self._feedback_pending or self.quitting:
            return
        boards = record.boards()
        last = len(record) - 1
        waiting: list[int] = []
        for ply in self._feedback_pending:
            if ply > last or ply in self._grades:
                continue
            before, after = boards[ply], boards[ply + 1]
            ev_before = self._evals.get(eval_key(before))
            if ev_before is None:
                if self._quick_ready():
                    self.quick.request(before, QUICK_FEEDBACK)
                    waiting.append(ply)
                continue
            ev_prev = self._evals.get(eval_key(boards[ply - 1])) if ply > 0 else None
            grade = grade_move(before, record.moves[ply], ply, ev_before, self._evals.get(eval_key(after)), ev_prev)
            if grade is None:
                if self._quick_ready():
                    self.quick.request(after, QUICK_FEEDBACK)
                    waiting.append(ply)
                continue
            self._grades[ply] = grade
            if ply == last:
                self._show_grade(grade)
        self._feedback_pending = waiting

    def _show_grade(self, grade) -> None:
        if self.cfg.overlay.move_feedback == "off":
            return
        try:
            square = chess.Move.from_uci(grade.move).to_square
        except Exception:
            return
        colour = review.COLOURS.get(grade.grade, "#81B64C")
        self.overlay.set_badge(square, grade.grade, colour)
        mine = grade.colour == self._user_colour()
        text = f"{grade.san} · {grade.label}"
        if not mine:
            text = "Opponent: " + text
        if grade.bad and grade.best_san:
            text += f" — {grade.best_san} was best"
        self._feedback_note = (text, colour)
        if grade.grade in (review.MISTAKE, review.MISS, review.BLUNDER):
            self._play_sound("mistake" if mine else "opponent_mistake")
        self._update_overlay()
        self._touch()

    def _update_opening(self) -> None:
        board = self.board
        if board is None:
            self._opening = None
            self._opening_fen = ""
            return
        fen = board.board_fen()
        if fen == self._opening_fen:
            return
        self._opening_fen = fen
        if fen == chess.STARTING_BOARD_FEN:
            self._opening = None
            return
        hit = opening_names.lookup(board)
        if hit is not None:
            self._opening = hit

    def opening_text(self) -> str:
        """ "B90 Sicilian Defense: Najdorf Variation", or "" when unknown."""
        self._update_opening()
        if self._opening is None:
            return ""
        return f"{self._opening[0]} {self._opening[1]}"

    def _overlay_note(self) -> tuple[str, Optional[str]]:
        text, colour = self._feedback_note
        if text:
            return text, colour
        if self.cfg.overlay.show_opening and self._opening is not None:
            return f"{self._opening[0]} {self._opening[1]}", "#A7A39C"
        return "", None

    def _mate_known(self, board: chess.Board) -> Optional[dict]:
        """A forced mate known for ``board``: found by a search of it, or
        found earlier in the game and still standing after the moves
        since (see ``review.carry_mate``). None when there is none."""
        own = self._evals.get(eval_key(board))
        if own is not None and own.get("mate") is not None:
            return own
        record = self._record
        if record is None or not len(record) or record.end_key() != position_key(board):
            return None
        kept: Optional[dict] = None
        for before, move in record.tail(KEEP_MATE_PLIES):
            ev = self._evals.get(eval_key(before))
            kept = review.carry_mate(before, move, ev) or review.carry_mate(before, move, kept)
        return kept

    def _bar_reading(self) -> Optional[tuple[float, str]]:
        """(White's winning chance, score text) for the eval bar."""
        board = self.board
        if board is None:
            return None
        game = self.game_board()
        done = review.final_win_percent(game) if game is not None else None
        if done is not None:
            return done, ("1-0" if done >= 100.0 else "0-1" if done <= 0.0 else "½")
        reading = self.bar_eval()
        if reading is None:
            return None
        cp, mate = reading
        text = f"M{abs(int(mate))}" if mate is not None else f"{abs(int(cp)) / 100:.1f}"
        return review.win_percent(cp, mate), text

    def bar_eval(self) -> Optional[tuple[Optional[int], Optional[int]]]:
        """(centipawns, mate) for the eval bars; asks Stockfish when unknown."""
        board = self.board
        if board is None:
            return None
        game = self.game_board()
        key = eval_key(board)
        info = self.best_info
        cp = mate = None
        found = False
        if (
            info
            # Lc0's scores would make the bar jump next to Stockfish's.
            and not (info.get("engine_kind") == "lc0" and self._quick_ready())
            and eval_key_fen(str(info.get("fen") or self._analysis_fen or "")) == key
            # Lc0 counts depth differently: 5 is already a deep search.
            and (info.get("engine_kind") == "lc0" or int(info.get("depth") or 0) >= 6)
            and (info.get("score_cp") is not None or info.get("mate") is not None)
        ):
            cp, mate, found = info.get("score_cp"), info.get("mate"), True
        else:
            ev = self._evals.get(key)
            if ev is not None:
                cp, mate, found = ev.get("cp"), ev.get("mate"), True
        if mate is None:
            # A new search shows ordinary scores until it reaches a mate
            # that was already found: keep showing the mate meanwhile.
            known = self._mate_known(board)
            if known is not None:
                cp, mate, found = None, known.get("mate"), True
        if not found:
            if (
                (not self.thinking or self.engine_kind == "lc0")
                and not self._board_hidden
                and self._bar_requested != key
                and self._quick_ready()
            ):
                self._bar_requested = key
                self.quick.request(game if game is not None else board, QUICK_FEEDBACK)
            return None
        if cp is None and mate is None:
            return None
        return cp, mate

    def _refresh_extras(self) -> None:
        """Eval bar and the overlay's opening / move-grade line."""
        self._update_opening()
        show_bar = bool(self.cfg.overlay.eval_bar and self.board is not None and not self.engine_stopped)
        if show_bar:
            reading = self._bar_reading()
            if reading is not None:
                self._bar_value = reading
        if show_bar and self._bar_value is not None and not self.score_hidden():
            self.overlay.set_eval_bar(True, self._bar_value[0], self._bar_value[1])
        else:
            self.overlay.set_eval_bar(show_bar, None, "")
        text, colour = self._overlay_note()
        self.overlay.set_note(text, colour)

    def hinting(self) -> bool:
        return self.cfg.overlay.hint_mode in ("piece", "tactic") and self._is_my_turn()

    def score_hidden(self) -> bool:
        return self.hinting() and not self.cfg.overlay.hint_score

    def own_score(self, line: dict) -> tuple[Optional[int], Optional[int]]:
        """(centipawns, mate) of an engine line: + is good for the user."""
        return own_side(line.get("score_cp"), line.get("mate"), self._user_colour() == chess.WHITE)

    def _tactic_hint(self, info: dict) -> str:
        board = self.board
        sign = 1 if board.turn == chess.WHITE else -1
        lines = [line for line in (info.get("lines") or [info]) if line.get("best_move")]

        def value(line: dict) -> int:
            mate = line.get("mate")
            if mate is not None:
                m = int(mate) * sign
                return 100000 - m if m > 0 else -100000 - m
            cp = line.get("score_cp")
            if cp is None:
                return 0
            if info.get("engine_kind") == "lc0":
                # It runs into the thousands once a side is winning, where a
                # gap no longer means anything.
                cp = max(-1000, min(1000, int(cp)))
            return int(cp) * sign

        if not lines:
            return "Find the best move"
        mate = lines[0].get("mate")
        if mate is not None and int(mate) * sign > 0:
            n = abs(int(mate))
            return "There's mate in one" if n == 1 else f"Mate in {n}: look for forcing moves"
        if board.legal_moves.count() == 1:
            return "Only one legal move"
        if len(lines) < 2:
            return "Find the best move"
        best, second = value(lines[0]), value(lines[1])
        if best - second >= 150:
            if best >= -50:
                return "There's a tactic here: one move stands out"
            return "Careful: only one move holds"
        return "No tactic: play a solid move"

    def hint_text(self) -> str:
        """What hint mode says about the finished search instead of its move."""
        move = self.best_move()
        if move is None:
            return ""
        if self.cfg.overlay.hint_mode == "piece":
            return f"Move your {chess.piece_name(self.board.piece_type_at(move.from_square))}"
        return self._tactic_hint(self.best_info)

    def cycle_hint_mode(self) -> None:
        """Off -> highlight the piece -> say whether there's a tactic -> off."""
        o = self.cfg.overlay
        before = self._search_lines()
        modes = list(HINT_MODES)
        o.hint_mode = modes[(modes.index(o.hint_mode) + 1) % len(modes)] if o.hint_mode in modes else "piece"
        save_config(self.cfg)
        self.footer_message = {
            "off": "Hint mode off: full suggestions.",
            "piece": "Hint mode: only the piece to move is lit up.",
            "tactic": "Hint mode: only says whether there's a tactic.",
        }.get(o.hint_mode, "")
        if self.board is not None and self._search_lines() != before:
            self._begin_analysis()
        else:
            self._update_overlay()
        self._touch()

    def review_game(self) -> None:
        """Open the review of the game being played, or of the last one."""
        record = self._record if self._record is not None and len(self._record) >= 1 else self._last_record
        if record is None or len(record) == 0:
            self.footer_message = "No moves to review yet: the review covers moves seen while the board is watched."
            self._touch()
            if self.window is not None:
                self.window.notify("DoBetter", "No moves to review yet.")
            return
        from .review_ui import ReviewDialog

        old = self._review_dialog
        if old is not None:
            try:
                old.close()
            except Exception:
                pass
        dialog = ReviewDialog(
            self.window,
            record,
            self._evals,
            self.quick,
            user_colour=self._user_colour(),
            engine_ready=self._quick_ready(),
            maia=self.maia if self.maia_on else None,
            maia_rating=self.cfg.engine.maia_rating,
        )
        dialog.finished.connect(self._review_closed)
        self._review_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _review_closed(self, *_args) -> None:
        self._review_dialog = None
        self.quick.clear(QUICK_REVIEW)
        # The review shares Maia with the live game, and closing it drops
        # everything that was still queued.
        self._ask_maia()

    # ------------------------------------------- following the board window
    def _update_follow_timer(self) -> None:
        want = (
            not self.quitting
            and bool(self.cfg.board.rect)
            and not self.engine_stopped
            and (self.cfg.capture.follow_window or self.cfg.engine.power_saver)
        )
        if want:
            if not self.follow_timer.isActive():
                self.follow_timer.start(FOLLOW_IDLE_MS)
            return
        self.follow_timer.stop()
        self._forget_board_window()
        if self._board_hidden:
            self._board_hidden = False

    def _forget_board_window(self) -> None:
        self._follow_hwnd = 0
        self._follow_rect = None
        self._resize_since = 0.0
        self._grid_base = 0.0
        self._low_grid = 0

    def _find_board_window(self, rect: list[int]) -> int:
        """The top-level window the board is drawn in (0 = none found)."""
        x, y, w, h = (int(v) for v in rect)
        hwnd = root_window_at(x + w // 2, y + h // 2)
        if not hwnd or is_own_window(hwnd) or is_desktop_window(hwnd):
            return 0
        win = window_rect(hwnd)
        if win is None:
            return 0
        wx, wy, ww, wh = win
        if x < wx - 2 or y < wy - 2 or x + w > wx + ww + 2 or y + h > wy + wh + 2:
            return 0  # a pop-up or tooltip over the board, not its window
        return hwnd

    def _check_power(self, now: float) -> None:
        if now - self._battery_checked < 10.0:
            return
        self._battery_checked = now
        battery = on_battery()
        if battery == self._on_battery:
            return
        self._on_battery = battery
        log.info("Running on %s", "battery" if battery else "mains power")
        if (
            self.cfg.engine.power_saver
            and self.board is not None
            and self.analysis_paused
            and not self._board_hidden
            and not self._processing
        ):
            self._begin_analysis()  # start or stop thinking ahead

    def _follow_tick(self) -> None:
        if self.quitting or self._modal_open or self._processing:
            return
        rect = self.cfg.board.rect
        if not rect:
            return
        now = time.monotonic()
        self._check_power(now)
        hwnd = self._follow_hwnd
        if hwnd and not window_alive(hwnd):
            self._forget_board_window()
            hwnd = 0
        if not hwnd:
            # Only lock on to a window once a board has been read there.
            if self.board is None:
                return
            hwnd = self._find_board_window(rect)
            if not hwnd:
                return
            self._follow_hwnd = hwnd
            self._follow_rect = window_rect(hwnd)
        if window_minimized(hwnd) or window_cloaked(hwnd):
            self._set_board_hidden(True, "minimised")
            return
        win = window_rect(hwnd)
        if win is None:
            return
        if self.cfg.capture.follow_window and self._follow_moves(win, now):
            return  # being resized: wait until it settles
        if board_covered(hwnd, tuple(int(v) for v in self.cfg.board.rect)):
            self._set_board_hidden(True, "covered")
            return
        self._set_board_hidden(False)
        if self.cfg.capture.follow_window:
            self._check_board_grid(now)

    def _follow_moves(self, win: tuple[int, int, int, int], now: float) -> bool:
        """Move the board with its window. True while a resize settles."""
        old = self._follow_rect
        self._follow_rect = win
        if old is None:
            return False
        if win != old:
            self._follow_fast_until = now + 1.5
            self.follow_timer.setInterval(FOLLOW_FAST_MS)
            if (win[2], win[3]) == (old[2], old[3]) and not self._resize_since:
                dx, dy = win[0] - old[0], win[1] - old[1]
                r = self.cfg.board.rect
                self.cfg.board.rect = [r[0] + dx, r[1] + dy, r[2], r[3]]
                self._follow_save = True
                if not self._board_hidden:
                    self._update_overlay()
                return False
            # Resized (or maximised, or moved to a screen with another
            # scale): the page lays the board out again. Look for it once
            # the size stops changing.
            self._resize_since = now
            self._set_board_hidden(True, "resizing")
            return True
        if self._resize_since:
            if now - self._resize_since < 0.6:
                return True
            self._resize_since = 0.0
            self._redetect_keep_game("the window was resized")
        if self._follow_save:
            self._follow_save = False
            try:
                save_config(self.cfg)
            except Exception:
                log.exception("Could not save the moved board position")
        if now > self._follow_fast_until and self.follow_timer.interval() != FOLLOW_IDLE_MS:
            self.follow_timer.setInterval(FOLLOW_IDLE_MS)
        return False

    def _check_board_grid(self, now: float) -> None:
        """Every couple of seconds, check the board is still where it is
        watched. Browser zoom or scrolling moves it without moving the
        window; then the grid no longer lines up and it is looked for again."""
        if (
            self.board is None
            or self._drag_paused
            or self._moving_frame is not None
            or self._pending_frame is not None
            or now - self._grid_checked < 1.5
        ):
            return
        self._grid_checked = now
        try:
            frame = self.capture.grab(self.cfg.board.rect)
        except Exception:
            return
        if frame is None or getattr(frame, "size", 0) == 0:
            return
        try:
            score = float(_grid_score(warp_board(frame, (0, 0, frame.shape[1], frame.shape[0]))))
        except Exception:
            return
        base = self._grid_base
        if base <= 0.0:
            if score >= 2.5:
                self._grid_base = score
            return
        if score >= base * 0.6:
            self._low_grid = 0
            self._grid_base = base * 0.9 + score * 0.1
            return
        self._low_grid += 1
        if self._low_grid < 2 or now < self._redetect_at:
            return
        found = self._redetect_keep_game("the board no longer lines up")
        self._redetect_backoff = 5.0 if found else min(60.0, self._redetect_backoff * 2.0)
        self._redetect_at = now + self._redetect_backoff

    def _redetect_keep_game(self, why: str) -> bool:
        """Find the board again after its window or page changed, keeping
        the game. True when a board was found."""
        if self.quitting or self._modal_open or self._processing:
            return False
        found = self.find_board_on_screen()
        self._grid_base = 0.0
        self._low_grid = 0
        if found is None:
            log.info("Board not found after %s", why)
            return False
        rect, score = found
        win = self._follow_rect
        if win is not None:
            cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
            if not (win[0] <= cx <= win[0] + win[2] and win[1] <= cy <= win[1] + win[3]):
                log.info("Board found outside its window after %s; ignored", why)
                return False
        old = self.cfg.board.rect
        if old and all(abs(a - b) <= 3 for a, b in zip(old, rect)):
            return True
        if old and rect[2] < old[2] * 0.45:
            cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
            if old[0] <= cx <= old[0] + old[2] and old[1] <= cy <= old[1] + old[3]:
                # Something drawn over the board (a pop-up with a small board
                # picture in it) rather than the board itself.
                log.info("Only a much smaller board-like area inside the board found after %s; ignored", why)
                return False
        log.info("Board moved after %s: %s -> %s (score %.1f)", why, old, list(rect), score)
        self.cfg.board.rect = list(rect)
        try:
            save_config(self.cfg)
        except Exception:
            log.exception("Could not save the new board position")
        self._last_frame = None
        self._moving_frame = None
        if not self._processing:
            self._pending_frame = None
            self.settle_timer.stop()
        self._rect_checked = True
        if not self._board_hidden:
            self._update_overlay()
            if self.cfg.capture.auto_follow:
                self.force_scan()
        self._touch()
        return True

    def _set_board_hidden(self, hidden: bool, why: str = "") -> None:
        """The board's window is minimised or covered (or being resized):
        stop reading the screen and hide the overlay until it is back."""
        if hidden == self._board_hidden:
            return
        self._board_hidden = hidden
        log.info("Board %s%s", "hidden" if hidden else "visible again", f" ({why})" if why else "")
        if hidden:
            self._moving_frame = None
            if not self._processing:
                self._pending_frame = None
                self.settle_timer.stop()
            self._hide_overlay()
            if self.cfg.engine.power_saver and self.analysis_paused:
                self.engine.stop()  # no thinking ahead while nobody can see it
            self._touch()
            return
        if self.quitting or self._modal_open:
            return
        self._last_frame = None
        self._update_overlay()
        if self.cfg.capture.auto_follow and not self.engine_stopped:
            self.force_scan()
        elif self.board is not None and self.analysis_paused:
            self._begin_analysis()
        self._touch()

    # --------------------------------------------------------------- engine
    def _begin_analysis(self) -> None:
        if self.board is None or self.quitting:
            return
        self._pick_engine()
        if self.engine_stopped:
            self.engine.stop()
            self.thinking = False
            self.analysis_paused = False
            self.best_info = {}
            if self.status_kind != "warn":
                self._set_status("Stopped", "", self._stopped_footer())
            self._update_overlay()
            self._touch()
            return
        game = self.game_board()
        if game_over(game):
            self.engine.stop()
            self.thinking = False
            self.analysis_paused = False
            self.best_info = {}
            self._set_status("Game over", "", self._game_over_text(game))
            self._update_overlay()
            self._touch()
            return
        self._ask_maia()
        if not self._analysis_wanted():
            self.thinking = False
            self.analysis_paused = True
            self.best_info = {}
            saving = self.cfg.engine.power_saver and (self._board_hidden or self._on_battery)
            if saving and self.cfg.engine.ponder and self.engine_kind == "stockfish":
                self.engine.stop()
                footer = (
                    "Waiting for your turn. Power saver: not thinking ahead on battery."
                    if self._on_battery
                    else "Waiting for your turn. Power saver: not thinking ahead while the board is hidden."
                )
            elif self.cfg.engine.ponder and self.engine_kind == "stockfish":
                # Prepare answers to their likely replies while they think.
                # A rescan of the same position leaves a running ponder alone.
                limits = dataclasses.replace(self.cfg.engine, multipv=self._search_lines())
                self.engine.ponder(game, limits)
                footer = "Waiting for your turn. Thinking ahead about their likely replies."
            else:
                self.engine.stop()
                footer = "Waiting for your turn. Turn off “Only show advice on my turn” to analyse both sides."
            self._set_status("Paused", "", footer)
            self._update_overlay()
            self._touch()
            return

        self.engine.stop()
        self.thinking = True
        self.analysis_paused = False
        self.best_info = {}
        self._engine_error = ""
        self._analysis_fen = game.fen()
        self._set_status("Thinking", "", "Analysing the position…")
        self._update_overlay()
        self._touch()
        # Search enough lines for the runner-up and candidate arrows.
        limits = dataclasses.replace(self.cfg.engine, multipv=self._search_lines())
        # Steer away from repetition draws only for the user's own moves.
        avoid = self.cfg.engine.avoid_repetition and self._is_my_turn()
        self.engine.analyze(game, limits, avoid_repetition=avoid)

    def _search_lines(self) -> int:
        o = self.cfg.overlay
        if o.arrows <= 1 and not o.candidates and o.hint_mode != "tactic":
            # Only the best move is drawn, so extra lines would just slow
            # Stockfish down (about 40% to the same depth with 3 lines).
            return 1
        lines = max(self.cfg.engine.multipv, o.arrows)
        if o.candidates:
            lines = max(lines, o.candidates)
        if o.hint_mode == "tactic":
            # "Is there a tactic" compares the best move with the next one.
            lines = max(lines, 2)
        return lines

    def _is_stale(self, payload: dict) -> bool:
        fen = payload.get("fen")
        return bool(fen) and fen != self._analysis_fen

    def _engine_info(self, info: dict) -> None:
        if self.board is None or self.quitting or self.engine_stopped or self._is_stale(info):
            return
        self.best_info = dict(info)
        self.thinking = True
        self.analysis_paused = False
        if info.get("engine"):
            self.engine_name = str(info["engine"])
        self._store_payload(info)
        self._update_overlay()
        self._touch()

    def _engine_finished(self, result: dict) -> None:
        if self.board is None or self.quitting or self.engine_stopped or self._is_stale(result):
            return
        self.thinking = False
        self.analysis_paused = False
        self._engine_error = ""
        self.best_info = dict(result)
        if result.get("engine_kind", "stockfish") == engine_order(self.cfg.engine)[0]:
            self.engine_problem = ""
        if result.get("engine"):
            self.engine_name = str(result["engine"])
        self._store_payload(result)
        self._try_feedback()
        move = self.best_move()
        if move is not None:
            try:
                san = self.board.san(move)
            except Exception:
                san = move.uci()
            depth = result.get("depth", 0)
            detail = self.hint_text() if self.hinting() else san
            if not self.score_hidden():
                detail += f" · {format_eval(*self.own_score(result))}"
            if depth:
                detail += f" · depth {depth}"
            if result.get("cached"):
                detail += " · remembered"
            if result.get("avoided_repetition"):
                detail += " · avoids a repetition draw"
            self._set_status("Ready", "ok", detail)
            fen = self.board.fen()
            if self._is_my_turn() and fen != self._best_sound_fen:
                self._best_sound_fen = fen
                self._play_sound("best_move")
        else:
            self._set_status("No move", "warn", "No legal move found in this position.")
        self._update_overlay()
        self._touch()

    def _engine_failed(self, message: str) -> None:
        if self.engine_stopped or self.quitting:
            return
        self.thinking = False
        self.best_info = {}
        self._engine_error = message
        self._set_status("Engine error", "warn", message)
        self._update_overlay()
        self._touch()

    def _engine_fell_back(self, message: str) -> None:
        """An engine failed and the next one is already searching."""
        if self.engine_stopped or self.quitting:
            return
        log.warning("%s", message)
        self.engine_problem = message
        self._set_status("Thinking", "", message)
        self._touch()

    # ----------------------------------------------------------------- Maia
    def _maia_wanted(self) -> bool:
        """Whether to guess the next move: the opponent's, with Maia on."""
        game = self.game_board()
        return (
            self.maia_on
            and self.cfg.overlay.show_maia
            and game is not None
            and not self._is_my_turn()
            and not game_over(game)
        )

    def _ask_maia(self) -> None:
        """Ask for the opponent's likely moves, if they are not known yet."""
        if not self._maia_wanted():
            return
        game = self.game_board()
        rating = self.cfg.engine.maia_rating
        if self._likely[:2] != (game.fen(), rating):
            self.maia.predict(game, rating)

    def _maia_predicted(self, fen: str, rating: int, moves: list) -> None:
        # The review asks for the game's earlier positions too.
        if self.board is None or self.quitting or fen != self.board.fen() or rating != self.cfg.engine.maia_rating:
            return
        self._likely = (fen, rating, moves)
        self._update_overlay()
        self._touch()

    def _maia_failed(self, message: str) -> None:
        self.engine_problem = f"Maia failed ({message})."
        self._touch()

    def likely_moves(self) -> list[tuple[chess.Move, str, str]]:
        """The opponent's likely moves now, best first: (move, SAN, "45%")."""
        board = self.board
        if not self._maia_wanted() or self._likely[:2] != (board.fen(), self.cfg.engine.maia_rating):
            return []
        out = []
        for uci, percent in self._likely[2]:
            move = chess.Move.from_uci(uci)
            if move in board.legal_moves:
                out.append((move, board.san(move), f"{percent:.0f}%"))
        return out

    # -------------------------------------------------------------- overlay
    def _overlay_screen(self):
        rect = self.cfg.board.rect
        if not rect:
            return None
        x, y, w, h = rect
        best_screen = None
        best_area = 0
        best_physical = None
        for screen in QGuiApplication.screens():
            px, py, pw, ph = physical_screen_rect(screen)
            ix = max(0, min(x + w, px + pw) - max(x, px))
            iy = max(0, min(y + h, py + ph) - max(y, py))
            area = ix * iy
            if area > best_area:
                best_area = area
                best_screen = screen
                best_physical = (px, py, pw, ph)
        if best_screen is None or best_physical is None:
            return None
        return best_screen, best_physical

    def _place_overlay(self) -> bool:
        found = self._overlay_screen()
        if found is None:
            return False
        screen, (px, py, pw, ph) = found
        rect = self.cfg.board.rect
        if not rect:
            return False
        x, y, w, h = rect
        dpr = screen.devicePixelRatio() or 1.0
        geometry = screen.geometry()
        self.overlay.setGeometry(geometry)
        local = QRectF(
            (x - px) / dpr,
            (y - py) / dpr,
            w / dpr,
            h / dpr,
        )
        self.overlay.configure(
            local,
            self.cfg.board.flipped,
            self.cfg.overlay.color,
            self.cfg.overlay.width,
            self.cfg.overlay.opacity,
            self.cfg.overlay.show_hud,
            self.cfg.overlay.show_coordinates,
            (self.cfg.overlay.color_2, self.cfg.overlay.color_3),
            self.cfg.overlay.animate,
            self.cfg.overlay.color_candidates,
            self.cfg.overlay.outline_board,
            self.cfg.overlay.color_outline,
        )
        reserve = OverlayButtons.total_size().width() + 6 if self.cfg.overlay.show_buttons else 0
        self.overlay.set_button_reserve(reserve)
        return True

    def _overlay_to_global(self, rect: QRectF) -> QRectF:
        origin = self.overlay.geometry().topLeft()
        return rect.translated(origin.x(), origin.y())

    def _place_overlay_controls(self, enabled: bool) -> None:
        """Put the swap-side / keybinds buttons at the end of the move panel
        (or beside the board when the panel is hidden), above the overlay."""
        buttons = self.overlay_buttons
        if not enabled or not self.cfg.overlay.show_buttons:
            buttons.hide()
            self.keybinds_panel.close_panel()
            return
        size = OverlayButtons.total_size()
        screen = QRectF(self.overlay.geometry())
        hud = self.overlay.hud_rect()
        if hud is not None:
            local = QRectF(
                hud.right() - 8 - size.width(),
                hud.top() + (HUD_ROW - size.height()) / 2.0,
                size.width(),
                size.height(),
            )
            spot = self._overlay_to_global(local)
        else:
            board = self._overlay_to_global(self.overlay.board_rect())
            x = board.right() - size.width()
            if board.bottom() + 8 + size.height() <= screen.bottom():
                y = board.bottom() + 8
            elif board.top() - 8 - size.height() >= screen.top():
                y = board.top() - 8 - size.height()
            else:
                y = board.top() + 6
                x -= 6
            spot = QRectF(x, y, size.width(), size.height())
        pos = spot.topLeft().toPoint()
        if buttons.pos() != pos:
            buttons.move(pos)
        buttons.set_turn(None if self.board is None else bool(self.board.turn))
        if not buttons.isVisible():
            buttons.set_hotkeys(self.cfg.hotkeys)
            buttons.show()
        try:
            raise_no_activate(int(buttons.winId()))
        except Exception:
            pass
        if self.keybinds_panel.isVisible():
            self._place_keybinds()

    def toggle_keybinds(self) -> None:
        """Open or close the panel listing every hotkey."""
        panel = self.keybinds_panel
        if panel.isVisible():
            panel.close_panel()
            return
        self._refresh_keybinds(force=True)
        self._place_keybinds()
        panel.show()
        try:
            raise_no_activate(int(panel.winId()))
        except Exception:
            pass
        self.overlay_buttons.set_keybinds_open(True)

    def _refresh_keybinds(self, force: bool = False) -> None:
        self.overlay_buttons.set_hotkeys(self.cfg.hotkeys)
        if force or self.keybinds_panel.isVisible():
            self.keybinds_panel.set_hotkeys(self.cfg.hotkeys, self.hotkeys.failed)
            if self.keybinds_panel.isVisible():
                self._place_keybinds()

    def _place_keybinds(self) -> None:
        """Centre the keybinds panel over the board, kept on its screen."""
        panel = self.keybinds_panel
        panel.adjustSize()
        screen = QRectF(self.overlay.geometry())
        board = self._overlay_to_global(self.overlay.board_rect())
        w, h = panel.width(), panel.height()
        x = board.center().x() - w / 2.0
        y = board.center().y() - h / 2.0
        x = max(screen.left() + 4, min(x, screen.right() - w - 4))
        y = max(screen.top() + 4, min(y, screen.bottom() - h - 4))
        panel.move(int(round(x)), int(round(y)))

    def _update_overlay(self) -> None:
        """Keep the overlay on screen whenever it is enabled and a board region
        is set. Arrows are drawn only for a finished search; otherwise the
        panel says what the helper is waiting for."""
        if not self.cfg.board.rect or self._board_hidden:
            self._hide_overlay()
            return
        enabled = self.cfg.overlay.enabled
        # With the overlay off, only the board's frame may stay up (the
        # "Outline the board" option, or the flash after finding a board).
        if not enabled and not (self.cfg.overlay.outline_board or self.overlay.outline_flashing()):
            self._hide_overlay()
            return
        if not self._place_overlay():
            self._hide_overlay()
            return
        self.overlay.set_content_visible(enabled)
        if enabled:
            self._fill_overlay()
        if not self.overlay.isVisible():
            self.overlay.show()
        try:
            raise_no_activate(int(self.overlay.winId()))
        except Exception:
            pass
        self._place_overlay_controls(enabled)

    def _engine_meta(self, info: dict) -> str:
        bits = [str(info.get("engine") or self.engine_name)]
        depth = info.get("depth", 0)
        if depth:
            bits.append(f"d{depth}")
        nodes = info.get("nodes", 0)
        if nodes >= 1_000_000:
            bits.append(f"{nodes / 1_000_000:.1f}M")
        elif nodes >= 1000:
            bits.append(f"{nodes / 1000:.0f}k")
        if info.get("tbhits"):
            bits.append("TB")
        return " · ".join(bits)

    def _fill_overlay(self) -> None:
        overlay = self.overlay
        board = self.board
        self._refresh_extras()
        if self.engine_stopped:
            key = self.cfg.hotkeys.get("toggle_engine", "")
            overlay.set_message("STOPPED", "Engine stopped", f"{key} to start" if key else "")
            return
        if board is None:
            overlay.set_message("WAITING", "Waiting for the board…", "Scan the board to start")
            return
        game = self.game_board()
        if game_over(game):
            overlay.set_message("GAME OVER", self._game_over_text(game))
            return
        rights = rights_from_board(board)
        rights_text = f"rights {rights}" if rights else "rights —"
        mine = self._is_my_turn()
        likely = self.likely_moves()
        if likely:
            (move, san, percent), others = likely[0], likely[1 : self.cfg.overlay.arrows]
            overlay.set_move(
                move.from_square,
                move.to_square,
                san,
                percent,
                f"Maia {self.cfg.engine.maia_rating}   {rights_text}",
                label="LIKELY MOVE",
                alternatives=[(m.from_square, m.to_square, text, share) for m, text, share in others],
            )
            return
        allowed = mine or not self.cfg.overlay.only_my_turn or self.cfg.overlay.show_opponent_best
        if not allowed:
            overlay.set_message("OPPONENT'S TURN", "Waiting for opponent's move…", rights_text)
            return
        if self._engine_error:
            overlay.set_message("ENGINE ERROR", self._engine_error)
            return
        info = self.best_info
        if self.thinking or not info.get("final"):
            # Never draw a half-finished search as the suggestion: the main
            # arrows only appear once the engine has reached its depth or time
            # limit. The moves it is weighing meanwhile can be shown as thin
            # candidate arrows.
            progress = self._engine_meta(info) if info else str(self.engine_name)
            if self.hinting():
                candidates = []  # the arrows would give the hint away
            else:
                candidates = self._candidate_moves(info, set(), self.cfg.overlay.candidates)
            overlay.set_message("THINKING", "Thinking…", progress, candidates=candidates)
            return
        move = self.best_move()
        if move is None:
            overlay.set_message("NO MOVE", "No legal move found")
            return
        meta = f"{self._engine_meta(info)}   {rights_text}"
        score = info
        if info.get("mate") is None:
            known = self._mate_known(board)
            if known is not None:
                losing = int(known["mate"]) * (1 if board.turn == chess.WHITE else -1) < 0
                if losing or known.get("best") == move.uci():
                    score = {"mate": known["mate"]}
        value = format_eval(*self.own_score(score))
        if self.hinting():
            overlay.set_hint(
                move.from_square if self.cfg.overlay.hint_mode == "piece" else None,
                "HINT",
                self.hint_text(),
                "" if self.score_hidden() else value,
                meta,
            )
            return

        def san_of(m: chess.Move) -> str:
            try:
                return board.san(m)
            except Exception:
                return m.uci()

        alternatives: list[tuple[int, int, str, str]] = []
        seen = {move}
        for line in (info.get("lines") or [])[1:]:
            if len(alternatives) >= self.cfg.overlay.arrows - 1:
                break
            try:
                alt = chess.Move.from_uci(str(line.get("best_move")))
            except Exception:
                continue
            if alt in seen or alt not in board.legal_moves:
                continue
            seen.add(alt)
            alternatives.append(
                (
                    alt.from_square,
                    alt.to_square,
                    san_of(alt),
                    format_eval(*self.own_score(line)),
                )
            )
        candidates: list[tuple[int, int]] = []
        o = self.cfg.overlay
        if o.keep_candidates and o.candidates > len(seen):
            candidates = self._candidate_moves(info, seen, o.candidates - len(seen))
        overlay.set_move(
            move.from_square,
            move.to_square,
            san_of(move),
            value,
            meta,
            label="BEST MOVE" if mine else "OPPONENT'S BEST",
            alternatives=alternatives,
            candidates=candidates,
        )

    def _candidate_moves(self, info: dict, skip: set, limit: int) -> list[tuple[int, int]]:
        """(from, to) of the engine's lines, best first, leaving out ``skip``."""
        board = self.board
        out: list[tuple[int, int]] = []
        if board is None or limit <= 0 or not info:
            return out
        seen = set(skip)
        for line in info.get("lines") or [info]:
            if len(out) >= limit:
                break
            try:
                move = chess.Move.from_uci(str(line.get("best_move")))
            except Exception:
                continue
            if move in seen or move not in board.legal_moves:
                continue
            seen.add(move)
            out.append((move.from_square, move.to_square))
        return out

    def _hide_overlay(self) -> None:
        self.keybinds_panel.close_panel()
        if self.overlay_buttons.isVisible():
            self.overlay_buttons.hide()
        if self.overlay.isVisible():
            self.overlay.hide()


def _setup_logging() -> None:
    try:
        folder = appdata_dir()
        try:
            for old in folder.glob("chess_helper.log*"):  # its name up to 26.4.0
                old.replace(folder / old.name.replace("chess_helper", "dobetter"))
        except OSError:
            pass  # an old copy still has it open
        handler = RotatingFileHandler(
            folder / "dobetter.log",
            maxBytes=1_500_000,
            backupCount=2,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        root = logging.getLogger()
        root.setLevel(logging.INFO)
        root.addHandler(handler)
    except Exception:
        pass


def _offer_old_folder_cleanup(window, moved: Optional[migration.Migration]) -> None:
    """Ask once whether to delete Chess Helper's old settings folder."""
    if moved is not None and moved.error:
        QMessageBox.warning(
            window,
            APP_NAME,
            "DoBetter could not copy your settings from the old Chess Helper folder:\n"
            f"{moved.old}\n\n({moved.error})\n\n"
            "It is using the old folder for now and will try again the next time it starts. "
            "Nothing was deleted.",
        )
        return
    old = migration.pending_cleanup()
    if old is None:
        return
    box = QMessageBox(window)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(APP_NAME)
    box.setText("Delete the old Chess Helper folder?")
    box.setInformativeText(
        "Chess Helper is now DoBetter, and its files have a new home:\n"
        f"{appdata_dir()}\n\n"
        "Your settings, learned pieces, sounds and Stockfish downloads were copied there from:\n"
        f"{old}\n\n"
        "DoBetter no longer uses the old folder. Delete it?"
    )
    delete = box.addButton("Delete old folder", QMessageBox.ButtonRole.AcceptRole)
    box.addButton("Keep it", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(delete)
    box.exec()
    if box.clickedButton() is delete:
        problem = migration.delete_old_folder()
        if problem:
            logging.warning("Could not delete %s: %s", old, problem)
            QMessageBox.warning(
                window,
                APP_NAME,
                f"The old folder could not be deleted:\n{old}\n\n({problem})\n\n"
                "DoBetter will ask again next time. You can also delete it yourself.",
            )
        else:
            logging.info("Deleted the old settings folder %s", old)
    else:
        migration.keep_old_folder()
        logging.info("Keeping the old settings folder %s", old)


def _claim_settings_folder() -> Optional[QLockFile]:
    """The lock that keeps a second copy off our files; None if one is running."""
    lock = QLockFile(str(appdata_dir() / "app.lock"))
    # No file: the folder can't hold one, which must not keep the app closed.
    if lock.tryLock(0) or not os.path.exists(lock.fileName()):
        return lock
    return None


def _show_request() -> Path:
    """A second copy makes this file to ask the first one for its window."""
    return appdata_dir() / "show.request"


def _show_running_copy() -> bool:
    """Ask the copy that is already running to come to the front."""
    request = _show_request()
    allow_front()
    try:
        request.touch()
        for _ in range(50):
            if not request.exists():
                return True
            time.sleep(0.1)
        request.unlink(missing_ok=True)
    except OSError as exc:
        logging.warning("Could not ask the running copy for its window: %s", exc)
    return False


def _answer_show_requests(window: MainWindow) -> None:
    request = _show_request()

    def answer() -> None:
        if request.exists():
            window.show_window()
            try:
                request.unlink()
            except OSError as exc:
                logging.warning("Could not remove %s: %s", request, exc)

    watcher = QFileSystemWatcher([str(request.parent)], window)
    watcher.directoryChanged.connect(answer)
    answer()  # it may have come while this copy was starting


def run_app(argv: Optional[list[str]] = None) -> int:
    set_dpi_awareness()
    set_app_id()
    # Before anything creates the new settings folder (logging, config).
    try:
        moved = migration.migrate()
    except Exception as exc:  # never stop the app from starting
        moved = None
        migration_crash = exc
    else:
        migration_crash = None
    _setup_logging()
    logging.info("Starting %s %s", APP_NAME, APP_VERSION)
    if migration_crash is not None:
        logging.error("Settings folder migration failed: %s", migration_crash)
    elif moved is not None and moved.error:
        logging.error("Could not copy %s to %s: %s; using the old folder", moved.old, moved.new, moved.error)
    elif moved is not None:
        logging.info("Copied the settings folder %s to %s", moved.old, moved.new)

    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setQuitOnLastWindowClosed(False)
    icon_path = resource_path("assets/icon.ico")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
    apply_theme(app)

    lock = _claim_settings_folder()
    if lock is None:
        logging.info("Another copy is already running; closing this one")
        if not _show_running_copy():
            QMessageBox.information(
                None,
                APP_NAME,
                f"{APP_NAME} is already running but doesn't answer. If you can't see its window, "
                "close it in the Task Manager and start it again.",
            )
        return 0

    cfg = load_config()
    controller = Controller(app, cfg)
    window = MainWindow(controller, cfg)
    controller.attach_window(window)

    def excepthook(exc_type, exc, tb):
        logging.exception("Unhandled exception", exc_info=(exc_type, exc, tb))
        try:
            QMessageBox.critical(
                window,
                APP_NAME,
                "Something went wrong. The details were written to "
                f"{appdata_dir() / 'dobetter.log'}\n\n{exc}",
            )
        except Exception:
            pass

    sys.excepthook = excepthook
    window.show()
    _answer_show_requests(window)

    try:
        _offer_old_folder_cleanup(window, moved)
    except Exception:
        logging.exception("Old settings folder check failed")

    updates = UpdateManager(controller, window, cfg)
    controller.updates = updates
    first_install = cfg.first_run and not cfg.board.rect
    if first_install:
        cfg.first_run = False
        try:
            save_config(cfg)
        except Exception:
            logging.exception("Could not save first-run flag")
    # Shows "What's new" once per version, then (first install only) starts
    # board selection, then checks GitHub for a newer release.
    updates.startup(first_install, controller.select_board if first_install else None)

    try:
        code = app.exec()
    finally:
        try:
            controller.engine.shutdown()
        except Exception:
            logging.exception("Engine shutdown failed")
    lock.unlock()  # the updated copy started below needs it
    if updates.relaunch_exe is not None:
        try:
            updater.relaunch(updates.relaunch_exe)
            logging.info("Started the updated %s", updates.relaunch_exe)
        except Exception:
            logging.exception("Could not start the updated exe")
    logging.info("Exiting with code %s", code)
    return code
