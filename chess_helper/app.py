from __future__ import annotations

import dataclasses

import datetime as _dt
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from typing import Optional

import chess
import numpy as np
from PySide6.QtCore import QObject, QRectF, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from .board_locator import canonical_board, detect_board, refine_board_rect, warp_board
from .calibration import (
    BoardSetupDialog,
    PieceLabelDialog,
    RegionSelector,
    classification_from_labels,
)
from .capture import ScreenCapture, change_percent
from .castling import (
    HOME_KING,
    CastlingTracker,
    RIGHT_SQUARES,
    rights_from_board,
)
from .config import (
    APP_NAME,
    APP_VERSION,
    HOTKEY_LABELS,
    Config,
    appdata_dir,
    debug_dir,
    load_config,
    resource_path,
    save_config,
)
from .engine import EngineBridge, find_stockfish
from .hotkeys import HotkeyManager
from .main_window import FenDialog, MainWindow
from .overlay import HUD_ROW, OverlayWindow
from .overlay_controls import KeybindsPanel, OverlayButtons
from .piece_id import (
    AutoPieceIdentifier,
    AutoResult,
    CONFIDENT_BOARD,
    classification_from_auto,
)
from .position import build_board_from_classification, describe_status, match_observed_position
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
    orientation_score,
    start_position_upside_down,
    square_for_index,
    start_position_labels,
)
from .widgets import format_eval
from . import sounds
from .winutil import (
    physical_screen_rect,
    raise_no_activate,
    set_app_id,
    set_dpi_awareness,
)

log = logging.getLogger(__name__)

# While the board is changing it is polled this often (ms) and read as soon as
# two consecutive frames agree, instead of waiting a fixed delay.
MOTION_POLL_MS = 35
# A board that never stops changing (a drag, an animation loop) is read anyway
# after this many seconds.
MAX_MOTION_S = 1.2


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

        self.hotkeys = HotkeyManager(self)
        self.hotkeys.triggered.connect(self._hotkey)
        self.hotkeys.registration_failed.connect(self._hotkeys_failed)
        self.hotkeys.install(app)

        self.library = TemplateLibrary.load()
        self.auto_pieces = AutoPieceIdentifier()
        self.tracker = CastlingTracker()
        self.board: Optional[chess.Board] = None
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

        self.stockfish_path = find_stockfish(cfg.engine.stockfish_path)
        self.engine_name = "Stockfish" if self.stockfish_path else "Built-in engine"
        self.status_text = "No board"
        self.status_kind = ""
        self.footer_message = "Select your chess board to begin."
        self.hotkey_warning = ""

        self._last_frame: Optional[np.ndarray] = None
        self._pending_frame: Optional[np.ndarray] = None
        self._processing = False
        self._label_prompted = False
        self._orientation_note = ""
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
        self.engine.shutdown()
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

    def _is_my_turn(self) -> bool:
        if self.board is None:
            return False
        mine = chess.WHITE if self.cfg.board.user_color == "white" else chess.BLACK
        return self.board.turn == mine

    def _analysis_wanted(self) -> bool:
        if self.board is None:
            return False
        if self.board.is_game_over(claim_draw=True):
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
        ):
            return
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

    def _confirm_scan(self) -> None:
        """Re-read the board after a scan that contradicted the tracked game."""
        if self.quitting or self._modal_open or self._processing or self._pending_frame is not None:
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
        extracted = extract_board(warped, previous=self._last_extracted)
        self._last_extracted = extracted
        self.classification = self._classify(extracted)
        return extracted

    @staticmethod
    def _board_orientation_score(board: chess.Board) -> float:
        labels: list[Optional[str]] = [None] * 64
        for square, piece in board.piece_map().items():
            labels[index_for_square(square)] = piece.symbol()
        return orientation_score(labels)[0]

    def _looks_upside_down(self, extracted: ExtractedBoard) -> bool:
        """True when the screen clearly shows the board from the other side
        than the one configured (e.g. playing Black with "White at the
        bottom" set)."""
        if start_position_upside_down(extracted.features):
            return True
        labels = self.classification.label_grid() if self.classification is not None else []
        score, pieces = orientation_score(labels)
        if pieces < 6 and self.board is None and self.auto_pieces.available:
            result = self.auto_pieces.identify(extracted)
            if result is not None and result.valid:
                score, pieces = orientation_score(result.labels)
        if pieces < 6 or score < 1.0:
            return False
        # A tracked game that itself sits "upside down" (rare, but legal)
        # and still matches the screen must not be turned around.
        if self.board is not None and self._board_orientation_score(self.board) > 0:
            return False
        return True

    def _turn_board_around(self) -> None:
        self.cfg.board.flipped = not self.cfg.board.flipped
        # The player's pieces are at the bottom on every chess site.
        self.cfg.board.user_color = "black" if self.cfg.board.flipped else "white"
        bottom = "Black" if self.cfg.board.flipped else "White"
        log.info("Board is shown with %s at the bottom; orientation switched automatically", bottom)
        self._last_extracted = None
        self._last_frame = None
        self._label_prompted = False
        if self.board is not None:
            self._reset_game_state()
        try:
            save_config(self.cfg)
        except Exception:
            log.exception("Could not save config after turning the board")
        self._orientation_note = (
            f"{bottom} is at the bottom of the screen, so the board was turned around "
            f"and you are now playing {bottom}."
        )

    def _process_frame(self, frame: np.ndarray) -> None:
        extracted = self._read_frame(frame)
        if self._looks_upside_down(extracted):
            self._turn_board_around()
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
            self._set_status(
                "Needs labelling",
                "warn",
                f"{self.classification.unknown} squares are unrecognised. "
                "Click Fix pieces to check them.",
            )
            self._touch()
            return

        previous = self.board
        match = match_observed_position(
            previous,
            self.classification,
            castling_mode="home",
            tracker=self.tracker,
        )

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
            self.board = match.board
            self.cfg.board.side_to_move = (
                "white" if self.board.turn == chess.WHITE else "black"
            )
            if moved:
                self.last_move = match.moves[-1]
                self._learn_from_moves(previous, match, extracted)
            if not match.resynced and not match.conflicts and match.score >= 0.95:
                self._repair_library(match.board, extracted)
            if moved:
                # After the move it is the mover's opponent's turn.
                self._play_sound("opponent_move" if self._is_my_turn() else "my_move")
            elif match.resynced:
                self.last_move = None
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
        extracted = extract_board(warped, previous=self._last_extracted)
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
        return self.cfg.engine.kind == "builtin" or not self.stockfish_path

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
        try:
            dialog = SettingsDialog(self.window, self.cfg, library_size=len(self.library))
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            clear_library = dialog.clear_library_requested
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
        save_config(self.cfg)
        self.stockfish_path = find_stockfish(self.cfg.engine.stockfish_path)
        self.engine_name = "Stockfish" if self.stockfish_path else "Built-in engine"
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
        if not self.stockfish_path and self.cfg.engine.kind in ("auto", "stockfish"):
            if self.window is not None:
                self.window.notify(
                    "DoBetter",
                    "Stockfish was not found. The built-in engine will be used.",
                )

    # --------------------------------------------------------------- engine
    def _begin_analysis(self) -> None:
        if self.board is None or self.quitting:
            return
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
        if self.board.is_game_over(claim_draw=True):
            self.engine.stop()
            self.thinking = False
            self.analysis_paused = False
            self.best_info = {}
            self._set_status("Game over", "", self._game_over_text(self.board))
            self._update_overlay()
            self._touch()
            return
        if not self._analysis_wanted():
            self.thinking = False
            self.analysis_paused = True
            self.best_info = {}
            if self.cfg.engine.ponder and self.cfg.engine.kind != "builtin":
                # Prepare answers to their likely replies while they think.
                # A rescan of the same position leaves a running ponder alone.
                limits = dataclasses.replace(self.cfg.engine, multipv=self._search_lines())
                self.engine.ponder(self.board.fen(), limits)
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
        self._analysis_fen = self.board.fen()
        self._set_status("Thinking", "", "Analysing the position…")
        self._update_overlay()
        self._touch()
        # Search enough lines for the runner-up and candidate arrows.
        limits = dataclasses.replace(self.cfg.engine, multipv=self._search_lines())
        self.engine.analyze(self._analysis_fen, limits)

    def _search_lines(self) -> int:
        o = self.cfg.overlay
        if o.arrows <= 1 and not o.candidates:
            # Only the best move is drawn, so extra lines would just slow
            # Stockfish down (about 40% to the same depth with 3 lines).
            return 1
        lines = max(self.cfg.engine.multipv, o.arrows)
        if o.candidates:
            lines = max(lines, o.candidates)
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
        self._update_overlay()
        self._touch()

    def _engine_finished(self, result: dict) -> None:
        if self.board is None or self.quitting or self.engine_stopped or self._is_stale(result):
            return
        self.thinking = False
        self.analysis_paused = False
        self._engine_error = ""
        self.best_info = dict(result)
        if result.get("engine"):
            self.engine_name = str(result["engine"])
        move = self.best_move()
        if move is not None:
            try:
                san = self.board.san(move)
            except Exception:
                san = move.uci()
            value = format_eval(result.get("score_cp"), result.get("mate"))
            depth = result.get("depth", 0)
            detail = f"{san} · {value}"
            if depth:
                detail += f" · depth {depth}"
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
        if "built-in engine" in message.lower():
            self._set_status("Thinking", "", message)
        else:
            self.best_info = {}
            self._engine_error = message
            self._set_status("Engine error", "warn", message)
            self._update_overlay()
        self._touch()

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
        if not self.cfg.board.rect:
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
        return " · ".join(bits)

    def _fill_overlay(self) -> None:
        overlay = self.overlay
        board = self.board
        if self.engine_stopped:
            key = self.cfg.hotkeys.get("toggle_engine", "")
            overlay.set_message("STOPPED", "Engine stopped", f"{key} to start" if key else "")
            return
        if board is None:
            overlay.set_message("WAITING", "Waiting for the board…", "Scan the board to start")
            return
        if board.is_game_over(claim_draw=True):
            overlay.set_message("GAME OVER", self._game_over_text(board))
            return
        rights = rights_from_board(board)
        rights_text = f"rights {rights}" if rights else "rights —"
        mine = self._is_my_turn()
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
            candidates = self._candidate_moves(info, set(), self.cfg.overlay.candidates)
            overlay.set_message("THINKING", "Thinking…", progress, candidates=candidates)
            return
        move = self.best_move()
        if move is None:
            overlay.set_message("NO MOVE", "No legal move found")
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
                    format_eval(line.get("score_cp"), line.get("mate")),
                )
            )
        candidates: list[tuple[int, int]] = []
        o = self.cfg.overlay
        if o.keep_candidates and o.candidates > len(seen):
            candidates = self._candidate_moves(info, seen, o.candidates - len(seen))
        meta = f"{self._engine_meta(info)}   {rights_text}"
        overlay.set_move(
            move.from_square,
            move.to_square,
            san_of(move),
            format_eval(info.get("score_cp"), info.get("mate")),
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
        handler = RotatingFileHandler(
            folder / "chess_helper.log",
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
                f"{appdata_dir() / 'chess_helper.log'}\n\n{exc}",
            )
        except Exception:
            pass

    sys.excepthook = excepthook
    window.show()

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
    if updates.relaunch_exe is not None:
        try:
            updater.relaunch(updates.relaunch_exe)
            logging.info("Started the updated %s", updates.relaunch_exe)
        except Exception:
            logging.exception("Could not start the updated exe")
    logging.info("Exiting with code %s", code)
    return code
