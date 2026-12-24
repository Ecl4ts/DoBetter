from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

import chess
from PySide6.QtCore import QByteArray, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .config import (
    APP_NAME,
    APP_VERSION,
    HOTKEY_LABELS,
    THINK_TIME_STEPS_MS,
    Config,
    format_think_time,
    resource_path,
    think_time_index,
)
from .theme import ACCENT, BORDER, TEXT, TEXT_MUTED, TEXT_STRONG, make_button, refresh
from .position import game_over
from .vision import Classification
from .widgets import (
    BoardPreview,
    Card,
    EvalBar,
    Spinner,
    divider,
    eval_colour,
    format_eval,
    label,
    micro,
)

# Hotkeys listed under the sidebar (every one is in the overlay's Keybinds panel).
SIDEBAR_HOTKEYS = ("select_board", "scan_now", "toggle_overlay", "auto_detect", "toggle_engine", "toggle_turn")


class FenDialog(QDialog):
    def __init__(self, parent: QWidget, fen: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle("Load position")
        self.setModal(True)
        self.setMinimumWidth(620)
        self._fen = fen
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        title = QLabel("Load a position")
        title.setProperty("role", "title")
        layout.addWidget(title)
        hint = QLabel("Paste a FEN. Castling rights, side to move and en passant are taken from the FEN.")
        hint.setProperty("role", "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.edit = QLineEdit(fen)
        self.edit.setFixedHeight(32)
        self.edit.setPlaceholderText("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1")
        layout.addWidget(self.edit)
        self.error = QLabel("")
        self.error.setProperty("role", "danger")
        layout.addWidget(self.error)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = make_button("Cancel", "secondary", 32)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        apply = make_button("Load FEN", "primary", 42)
        apply.clicked.connect(self._accept)
        buttons.addWidget(apply)
        layout.addLayout(buttons)

    def _accept(self) -> None:
        text = self.edit.text().strip()
        if not text:
            self.error.setText("Paste a FEN first.")
            return
        try:
            board = chess.Board(text)
        except ValueError as exc:
            self.error.setText(f"That is not a valid FEN: {exc}")
            return
        if not board.is_valid():
            from .position import describe_status

            self.error.setText("Illegal position: " + describe_status(board.status()))
            return
        self._fen = text
        self.accept()

    def fen(self) -> str:
        return self._fen


class MainWindow(QMainWindow):
    def __init__(self, controller, cfg: Config) -> None:
        super().__init__()
        self.controller = controller
        self.cfg = cfg
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(str(resource_path("assets/icon.ico"))))
        self.resize(1260, 820)
        self.setMinimumSize(1000, 700)
        if cfg.ui.window_geometry:
            try:
                self.restoreGeometry(QByteArray.fromBase64(cfg.ui.window_geometry.encode("ascii")))
            except Exception:
                pass

        root = QWidget()
        root.setObjectName("appRoot")
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        layout.addWidget(self._build_sidebar())
        layout.addWidget(self._build_content(), 1)

        self._tray: Optional[QSystemTrayIcon] = None
        self._tray_message_shown = False
        self._build_tray()

    # ------------------------------------------------------------------ UI
    def _build_sidebar(self) -> QWidget:
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(278)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(8)

        brand = QHBoxLayout()
        icon = QLabel()
        pix = QPixmap(str(resource_path("assets/icon.png")))
        if not pix.isNull():
            icon.setPixmap(pix.scaled(38, 38, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        brand.addWidget(icon)
        text = QVBoxLayout()
        text.setSpacing(0)
        title = QLabel(APP_NAME)
        title.setProperty("role", "heading")
        text.addWidget(title)
        sub = QLabel("SCREEN ANALYSIS")
        sub.setProperty("role", "micro")
        text.addWidget(sub)
        brand.addLayout(text, 1)
        layout.addLayout(brand)
        layout.addSpacing(6)

        self.select_button = make_button("Select board", "primary", 44)
        self.select_button.clicked.connect(self.controller.select_board)
        layout.addWidget(self.select_button)

        scan_row = QHBoxLayout()
        scan_row.setSpacing(6)
        self.scan_button = make_button("Scan now", "secondary", 30)
        self.scan_button.clicked.connect(lambda: self.controller.force_scan())
        scan_row.addWidget(self.scan_button)
        self.detect_button = make_button(
            "Detect board", "secondary", 30, tooltip="Find the board on screen automatically"
        )
        self.detect_button.clicked.connect(lambda: self.controller.auto_detect_board())
        scan_row.addWidget(self.detect_button)
        layout.addLayout(scan_row)

        self.auto_toggle = make_button("Auto-follow", "toggle", 30, checkable=True, tooltip="Watch the board continuously")
        self.auto_toggle.clicked.connect(self.controller.set_auto_follow)
        layout.addWidget(self.auto_toggle)

        self.overlay_toggle = make_button("Show overlay", "toggle", 30, checkable=True, tooltip="Show the green best-move arrow")
        self.overlay_toggle.clicked.connect(self.controller.set_overlay_enabled)
        layout.addWidget(self.overlay_toggle)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(6)
        self.engine_button = make_button(
            "Stop engine", "secondary", 30,
            tooltip="Pause scanning and analysis. Stockfish stays loaded, so starting again is instant.",
        )
        self.engine_button.clicked.connect(lambda: self.controller.toggle_engine())
        bottom_row.addWidget(self.engine_button)
        settings_button = make_button("Settings", "secondary", 30)
        settings_button.clicked.connect(self.controller.open_settings)
        bottom_row.addWidget(settings_button)
        layout.addLayout(bottom_row)

        layout.addSpacing(4)
        layout.addWidget(divider())
        layout.addSpacing(4)
        layout.addWidget(micro("QUICK ENGINE"))

        depth_row = QHBoxLayout()
        depth_label = QLabel("Depth")
        depth_row.addWidget(depth_label)
        depth_row.addStretch(1)
        self.depth_value = QLabel("")
        self.depth_value.setStyleSheet(f"color: {ACCENT}; font-weight: 600;")
        depth_row.addWidget(self.depth_value)
        layout.addLayout(depth_row)
        self.depth_slider = QSlider(Qt.Orientation.Horizontal)
        self.depth_slider.setRange(1, 30)
        self.depth_slider.setFixedHeight(20)
        self.depth_slider.valueChanged.connect(self._depth_label)
        self.depth_slider.valueChanged.connect(self._schedule_limits)
        layout.addWidget(self.depth_slider)

        time_row = QHBoxLayout()
        time_label = QLabel("Think time")
        time_row.addWidget(time_label)
        time_row.addStretch(1)
        self.time_value = QLabel("")
        self.time_value.setStyleSheet(f"color: {ACCENT}; font-weight: 600;")
        time_row.addWidget(self.time_value)
        layout.addLayout(time_row)
        # The time slider walks through presets from 0.1 s to 60 s.
        self.time_slider = QSlider(Qt.Orientation.Horizontal)
        self.time_slider.setRange(0, len(THINK_TIME_STEPS_MS) - 1)
        self.time_slider.setSingleStep(1)
        self.time_slider.setPageStep(2)
        self.time_slider.setFixedHeight(20)
        self.time_slider.valueChanged.connect(self._time_label)
        self.time_slider.valueChanged.connect(self._schedule_limits)
        layout.addWidget(self.time_slider)
        # Apply slider changes once they settle (drag, keyboard or wheel alike)
        # instead of restarting the engine on every step.
        self._limits_timer = QTimer(self)
        self._limits_timer.setSingleShot(True)
        self._limits_timer.setInterval(350)
        self._limits_timer.timeout.connect(self._quick_limits_changed)

        self.engine_note = QLabel("")
        self.engine_note.setProperty("role", "small")
        self.engine_note.setWordWrap(True)
        layout.addWidget(self.engine_note)
        self.get_stockfish = make_button("Get Stockfish", "quiet", 28)
        self.get_stockfish.clicked.connect(self.controller.open_settings)
        layout.addWidget(self.get_stockfish)

        layout.addStretch(1)
        self.hotkey_hint = QLabel("")
        self.hotkey_hint.setProperty("role", "small")
        self.hotkey_hint.setWordWrap(True)
        layout.addWidget(self.hotkey_hint)
        version = QLabel(
            f"v{APP_VERSION} · <a href='news' style='color: {TEXT_MUTED};'>What&#39;s new</a>"
            f" · <a href='update' style='color: {TEXT_MUTED};'>Updates</a>"
        )
        version.setProperty("role", "micro")
        version.setTextFormat(Qt.TextFormat.RichText)
        version.setToolTip("Show the changelog, or check GitHub for a newer version")
        version.linkActivated.connect(
            lambda link: self.controller.show_changelog() if link == "news" else self.controller.check_for_updates()
        )
        layout.addWidget(version)
        return sidebar

    def _build_content(self) -> QWidget:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(0)
        title = QLabel("Live analysis")
        title.setProperty("role", "title")
        titles.addWidget(title)
        subtitle = QLabel("Screen position · legal moves · engine advice")
        subtitle.setProperty("role", "muted")
        titles.addWidget(subtitle)
        header.addLayout(titles)
        header.addStretch(1)
        self.status_pill = QLabel("No board")
        self.status_pill.setProperty("role", "pill")
        header.addWidget(self.status_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header)

        main = QHBoxLayout()
        main.setSpacing(12)
        layout.addLayout(main, 1)

        board_card = Card(margins=(12, 10, 12, 12), spacing=8)
        board_layout = board_card.body
        top = QHBoxLayout()
        top.addWidget(micro("DETECTED POSITION"))
        top.addStretch(1)
        self.board_meta = QLabel("No board selected")
        self.board_meta.setProperty("role", "small")
        top.addWidget(self.board_meta)
        board_layout.addLayout(top)

        self.board_preview = BoardPreview()
        board_layout.addWidget(self.board_preview, 1)

        fen_row = QHBoxLayout()
        self.fen_edit = QLineEdit()
        self.fen_edit.setReadOnly(True)
        self.fen_edit.setPlaceholderText("FEN appears here after the board is read")
        self.fen_edit.setFixedHeight(30)
        self.fen_edit.setCursorPosition(0)
        fen_row.addWidget(self.fen_edit, 1)
        self.copy_fen_button = make_button("Copy", "secondary", 30)
        self.copy_fen_button.clicked.connect(self.controller.copy_fen)
        fen_row.addWidget(self.copy_fen_button)
        board_layout.addLayout(fen_row)

        meta_row = QHBoxLayout()
        self.last_move_label = QLabel("Last move —")
        self.last_move_label.setProperty("role", "small")
        meta_row.addWidget(self.last_move_label)
        meta_row.addStretch(1)
        self.confidence_label = QLabel("")
        self.confidence_label.setProperty("role", "small")
        meta_row.addWidget(self.confidence_label)
        board_layout.addLayout(meta_row)
        main.addWidget(board_card, 1)

        side_scroll = QScrollArea()
        side_scroll.setWidgetResizable(True)
        side_scroll.setFrameShape(QFrame.Shape.NoFrame)
        side_scroll.setFixedWidth(382)
        side_container = QWidget()
        side_layout = QVBoxLayout(side_container)
        side_layout.setContentsMargins(0, 0, 2, 0)
        side_layout.setSpacing(10)
        side_scroll.setWidget(side_container)
        main.addWidget(side_scroll)

        side_layout.addWidget(self._build_analysis_card())
        side_layout.addWidget(self._build_position_card())
        side_layout.addWidget(self._build_recognition_card())
        side_layout.addStretch(1)

        footer = QHBoxLayout()
        self.footer_status = QLabel("Select your board to begin.")
        self.footer_status.setProperty("role", "muted")
        footer.addWidget(self.footer_status, 1)
        hint = QLabel("Overlay is click-through · capture-safe")
        hint.setProperty("role", "small")
        footer.addWidget(hint)
        layout.addLayout(footer)
        return content

    def _build_analysis_card(self) -> QWidget:
        card = Card(margins=(14, 12, 14, 13), spacing=6)
        layout = card.body

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(micro("EVALUATION"))
        row.addStretch(1)
        self.spinner = Spinner(size=15)
        self.spinner.hide()
        row.addWidget(self.spinner)
        self.engine_label = QLabel("")
        self.engine_label.setProperty("role", "small")
        row.addWidget(self.engine_label)
        layout.addLayout(row)

        eval_row = QHBoxLayout()
        self.eval_value = QLabel("—")
        self.eval_value.setProperty("role", "value")
        eval_row.addWidget(self.eval_value)
        eval_row.addStretch(1)
        self.eval_perspective = QLabel("+ IS GOOD FOR YOU")
        self.eval_perspective.setProperty("role", "micro")
        eval_row.addWidget(self.eval_perspective, 0, Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(eval_row)
        self.eval_bar = EvalBar()
        layout.addWidget(self.eval_bar)

        layout.addSpacing(2)
        layout.addWidget(divider())
        layout.addSpacing(2)
        layout.addWidget(micro("BEST MOVE"))
        move_row = QHBoxLayout()
        self.best_move_label = QLabel("—")
        self.best_move_label.setProperty("role", "bigMove")
        move_row.addWidget(self.best_move_label)
        self.best_move_uci = QLabel("")
        self.best_move_uci.setProperty("role", "small")
        move_row.addWidget(self.best_move_uci, 0, Qt.AlignmentFlag.AlignBottom)
        move_row.addStretch(1)
        layout.addLayout(move_row)
        self.pv_label = QLabel("")
        self.pv_label.setProperty("role", "muted")
        self.pv_label.setWordWrap(True)
        self.pv_label.setMinimumHeight(32)
        layout.addWidget(self.pv_label)
        self.lines_label = QLabel("")
        self.lines_label.setProperty("role", "small")
        self.lines_label.setWordWrap(True)
        self.lines_label.hide()
        layout.addWidget(self.lines_label)
        return card

    def _build_position_card(self) -> QWidget:
        card = Card(margins=(14, 12, 14, 12), spacing=7)
        layout = card.body
        layout.addWidget(micro("POSITION"))
        self.opening_label = QLabel("")
        self.opening_label.setProperty("role", "small")
        self.opening_label.setWordWrap(True)
        self.opening_label.setToolTip("Opening name from the Lichess openings list (CC0).")
        self.opening_label.hide()
        layout.addWidget(self.opening_label)

        turn_row = QHBoxLayout()
        turn_row.addWidget(QLabel("Turn"))
        turn_row.addStretch(1)
        self.turn_button = make_button("White to move", "secondary", 28)
        self.turn_button.clicked.connect(lambda: self.controller.toggle_turn())
        turn_row.addWidget(self.turn_button)
        layout.addLayout(turn_row)

        castling_row = QHBoxLayout()
        castling_row.addWidget(QLabel("Castling"))
        castling_row.addStretch(1)
        self.castling_buttons: dict[str, QPushButton] = {}
        for letter in ("K", "Q", "k", "q"):
            button = make_button(letter, "chip", 28, tooltip="Toggle this castling right", checkable=True)
            button.setFixedWidth(30)
            button.clicked.connect(lambda checked, l=letter: self.controller.set_castling(l, checked))
            self.castling_buttons[letter] = button
            castling_row.addWidget(button)
        layout.addLayout(castling_row)

        buttons = QHBoxLayout()
        new_game = make_button("New game", "secondary", 28)
        new_game.clicked.connect(self.controller.new_game)
        buttons.addWidget(new_game)
        load_fen = make_button("Load FEN", "secondary", 28)
        load_fen.clicked.connect(self.controller.load_fen_dialog)
        buttons.addWidget(load_fen)
        flip = make_button("Flip", "secondary", 28)
        flip.clicked.connect(self.controller.flip_board)
        buttons.addWidget(flip)
        layout.addLayout(buttons)
        review = make_button(
            "Review game",
            "secondary",
            28,
            tooltip="Accuracy, an evaluation graph, mistakes and blunders with the better move, and the PGN",
        )
        review.clicked.connect(lambda: self.controller.review_game())
        layout.addWidget(review)
        return card

    def _build_recognition_card(self) -> QWidget:
        card = Card(margins=(14, 12, 14, 12), spacing=6)
        layout = card.body
        layout.addWidget(micro("RECOGNITION"))
        self.template_label = QLabel("No piece set learned yet.")
        self.template_label.setProperty("role", "small")
        self.template_label.setWordWrap(True)
        layout.addWidget(self.template_label)
        self.unknown_label = QLabel("")
        self.unknown_label.setProperty("role", "danger")
        self.unknown_label.setWordWrap(True)
        layout.addWidget(self.unknown_label)

        row = QHBoxLayout()
        self.fix_button = make_button("Fix pieces", "secondary", 28)
        self.fix_button.clicked.connect(self.controller.fix_recognition)
        row.addWidget(self.fix_button)
        self.recalibrate_button = make_button("Recalibrate", "secondary", 28)
        self.recalibrate_button.clicked.connect(self.controller.recalibrate_pieces)
        row.addWidget(self.recalibrate_button)
        self.debug_button = make_button("Debug image", "secondary", 28)
        self.debug_button.clicked.connect(self.controller.save_debug_image)
        row.addWidget(self.debug_button)
        layout.addLayout(row)
        return card

    def _build_tray(self) -> None:
        icon = QIcon(str(resource_path("assets/icon.ico")))
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(icon, self)
        menu = QMenu()
        show_action = QAction("Show DoBetter", menu)
        show_action.triggered.connect(self.show_window)
        menu.addAction(show_action)
        scan_action = QAction("Scan now", menu)
        scan_action.triggered.connect(lambda: self.controller.force_scan())
        menu.addAction(scan_action)
        detect_action = QAction("Detect board", menu)
        detect_action.triggered.connect(lambda: self.controller.auto_detect_board())
        menu.addAction(detect_action)
        self.tray_engine_action = QAction("Stop engine", menu)
        self.tray_engine_action.triggered.connect(lambda: self.controller.toggle_engine())
        menu.addAction(self.tray_engine_action)
        self.tray_auto_action = QAction("Auto-follow", menu, checkable=True)
        self.tray_auto_action.triggered.connect(self.controller.set_auto_follow)
        menu.addAction(self.tray_auto_action)
        self.tray_overlay_action = QAction("Show overlay", menu, checkable=True)
        self.tray_overlay_action.triggered.connect(self.controller.set_overlay_enabled)
        menu.addAction(self.tray_overlay_action)
        menu.addSeparator()
        news_action = QAction("What's new", menu)
        news_action.triggered.connect(lambda: self.controller.show_changelog())
        menu.addAction(news_action)
        update_action = QAction("Check for updates", menu)
        update_action.triggered.connect(lambda: self.controller.check_for_updates())
        menu.addAction(update_action)
        menu.addSeparator()
        quit_action = QAction("Quit", menu)
        quit_action.triggered.connect(self.controller.quit)
        menu.addAction(quit_action)
        tray.setContextMenu(menu)
        tray.activated.connect(self._tray_activated)
        tray.show()
        self._tray = tray

    # -------------------------------------------------------------- updates
    def refresh_all(self) -> None:
        self.refresh_sidebar()
        self.refresh_board()
        self.refresh_analysis()
        self.refresh_position()
        self.refresh_recognition()
        self.refresh_status()

    def refresh_sidebar(self) -> None:
        cfg = self.controller.cfg
        for button, value in (
            (self.auto_toggle, cfg.capture.auto_follow),
            (self.overlay_toggle, cfg.overlay.enabled),
        ):
            button.blockSignals(True)
            button.setChecked(value)
            button.blockSignals(False)
        builtin = self.controller.uses_builtin_engine()
        if builtin:
            depth, movetime, max_depth = cfg.engine.builtin_depth, cfg.engine.builtin_movetime_ms, 8
        else:
            depth, movetime, max_depth = cfg.engine.depth, cfg.engine.movetime_ms, 30
        if not self._limits_timer.isActive():
            for slider, value, maximum in (
                (self.depth_slider, depth, max_depth),
                (self.time_slider, think_time_index(movetime), len(THINK_TIME_STEPS_MS) - 1),
            ):
                slider.blockSignals(True)
                slider.setMaximum(maximum)
                slider.setValue(value)
                slider.blockSignals(False)
            self._depth_label(self.depth_slider.value())
            self._time_label(self.time_slider.value())
        tip = "Built-in engine: 1–8 ply" if builtin else "Stockfish: 1–30 ply"
        lc0 = self.controller.engine_kind == "lc0"
        if lc0:
            tip = "Lc0 has no use for a depth: it thinks for the time per move"
        self.depth_slider.setToolTip(tip)
        self.depth_slider.setEnabled(not lc0)
        self.engine_note.setStyleSheet(f"color: {TEXT_MUTED};")
        problem = self.controller.engine_problem or self.controller.missing_engine_text()
        if problem:
            self.engine_note.setText(problem)
        elif cfg.engine.kind == "builtin":
            self.engine_note.setText("Built-in engine selected in Settings")
        else:
            note = f"{self.controller.engine_name} ready"
            if self.controller.maia_on and cfg.overlay.show_maia:
                note += f" · Maia {cfg.engine.maia_rating} guesses your opponent's moves"
            self.engine_note.setText(note)
        self.get_stockfish.setVisible(builtin and cfg.engine.kind != "builtin")
        turn_key = cfg.hotkeys.get("toggle_turn", "")
        self.turn_button.setToolTip(
            "Click to make it the other side's move" + (f"  ({turn_key})" if turn_key else "")
        )
        stopped = bool(getattr(self.controller, "engine_stopped", False))
        self.engine_button.setText("Start engine" if stopped else "Stop engine")
        key = cfg.hotkeys.get("toggle_engine", "")
        verb = "Start scanning and analysis again" if stopped else (
            "Pause scanning and analysis. Stockfish stays loaded, so starting again is instant."
        )
        self.engine_button.setToolTip(f"{verb}  ({key})" if key else verb)
        detect_key = cfg.hotkeys.get("auto_detect", "")
        self.detect_button.setToolTip(
            "Find the board on screen automatically" + (f"  ({detect_key})" if detect_key else "")
        )
        self._refresh_hotkey_hint()
        if self._tray:
            self.tray_auto_action.setChecked(cfg.capture.auto_follow)
            self.tray_overlay_action.setChecked(cfg.overlay.enabled)
            self.tray_engine_action.setText("Start engine" if stopped else "Stop engine")

    def _refresh_hotkey_hint(self) -> None:
        lines = []
        failed = getattr(getattr(self.controller, "hotkeys", None), "failed", {}) or {}
        for action in SIDEBAR_HOTKEYS:
            key = self.cfg.hotkeys.get(action, "")
            if key:
                note = "  — taken by another app" if action in failed else ""
                lines.append(f"{HOTKEY_LABELS[action]}  {key}{note}")
        # Any other hotkey that could not be registered is worth knowing too.
        for action, key in failed.items():
            if action not in SIDEBAR_HOTKEYS:
                lines.append(f"{HOTKEY_LABELS.get(action, action)}  {key}  — taken by another app")
        self.hotkey_hint.setText("\n".join(lines))
        self.hotkey_hint.setVisible(bool(lines))

    def _depth_label(self, value: int) -> None:
        self.depth_value.setText(f"{value} ply")

    def _time_label(self, position: int) -> None:
        self.time_value.setText(format_think_time(THINK_TIME_STEPS_MS[position]))

    def _schedule_limits(self, _value: int = 0) -> None:
        self._limits_timer.start()

    def _quick_limits_changed(self) -> None:
        self.controller.set_engine_limits(
            self.depth_slider.value(), THINK_TIME_STEPS_MS[self.time_slider.value()]
        )

    def refresh_board(self) -> None:
        controller = self.controller
        self.board_preview.set_image(controller.warped_image)
        self._refresh_preview()
        if controller.board is None:
            self.board_meta.setText("No board selected")
            self.fen_edit.setText("")
            self.last_move_label.setText("Last move —")
            self.confidence_label.setText("")
        else:
            count = len(controller.board.piece_map())
            self.board_meta.setText(f"{count} pieces")
            self.fen_edit.setText(controller.board.fen())
            if controller.last_move:
                self.last_move_label.setText(f"Last move {_describe_move(controller.board, controller.last_move)}")
            else:
                self.last_move_label.setText("Last move —")
            if controller.classification:
                self.confidence_label.setText(
                    f"Recognition {controller.classification.average_confidence * 100:.0f}%"
                )
            else:
                self.confidence_label.setText("")

    def _refresh_preview(self) -> None:
        controller = self.controller
        self.board_preview.set_state(
            controller.classification,
            None if controller.hinting() else controller.best_move(),
            controller.last_move,
            controller.thinking,
        )

    def _likely_text(self) -> str:
        """Maia's guesses at the opponent's move, "" when there are none."""
        likely = ", ".join(f"{san} {percent}" for _move, san, percent in self.controller.likely_moves()[:3])
        return f"Likely moves: {likely}" if likely else ""

    def refresh_analysis(self) -> None:
        controller = self.controller
        info = controller.best_info or {}
        board = controller.board
        if board is not None and hasattr(controller, "game_board"):
            # With the moves that led here, so a repetition draw shows.
            board = controller.game_board()
        thinking = controller.thinking
        if thinking:
            self.spinner.start()
        else:
            self.spinner.stop()

        if getattr(controller, "engine_stopped", False):
            key = self.cfg.hotkeys.get("toggle_engine", "")
            self.engine_label.setText("Engine stopped" + (f" · {key} to start" if key else ""))
            self.eval_value.setText("—")
            self.eval_value.setStyleSheet(f"color: {TEXT_MUTED};")
            self.best_move_label.setText("—")
            self.best_move_uci.setText("")
            self.pv_label.setText("")
            self.lines_label.hide()
            self.eval_bar.set_eval(0, None)
            return

        if getattr(controller, "analysis_paused", False) and not thinking:
            self.engine_label.setText("Paused · waiting for your turn")
            self.eval_value.setText("—")
            self.eval_value.setStyleSheet(f"color: {TEXT_MUTED};")
            self.best_move_label.setText("—")
            self.best_move_uci.setText("")
            self.pv_label.setText(self._likely_text())
            self.lines_label.hide()
            self.eval_bar.set_eval(0, None)
            return

        if board is None:
            self.eval_value.setText("—")
            self.eval_value.setStyleSheet(f"color: {TEXT_MUTED};")
            self.eval_bar.set_eval(0, None)
            self.best_move_label.setText("—")
            self.best_move_uci.setText("")
            self.pv_label.setText("")
            self.lines_label.hide()
            self.engine_label.setText("No engine")
            return

        if game_over(board):
            outcome = board.outcome(claim_draw=True)
            text = "Game over"
            if outcome and outcome.winner is not None:
                text = "Checkmate" if board.is_checkmate() else "Win"
            self.eval_value.setText(text)
            self.eval_value.setStyleSheet(f"color: {TEXT};")
            self.eval_bar.set_eval(0, None)
            self.best_move_label.setText("—")
            self.best_move_uci.setText("")
            self.pv_label.setText(_outcome_text(board))
            self.lines_label.hide()
            self.engine_label.setText("Game over")
            return

        hinting = controller.hinting()
        score = {} if controller.score_hidden() else info
        cp, mate = controller.own_score(score)
        if thinking and not info:
            self.eval_value.setText("…")
            self.eval_value.setStyleSheet(f"color: {TEXT_MUTED};")
        else:
            self.eval_value.setText(format_eval(cp, mate))
            self.eval_value.setStyleSheet(f"color: {eval_colour(cp, mate)};")
        if score.get("engine_kind") == "lc0":
            # The bar keeps to Stockfish's scale, as on the overlay.
            cp, mate = controller.bar_eval() or (None, None)
            cp, mate = controller.own_score({"score_cp": cp, "mate": mate})
        self.eval_bar.set_eval(cp, mate)

        engine = info.get("engine") or controller.engine_name or "Engine"
        depth = info.get("depth", 0)
        seldepth = info.get("seldepth", depth)
        nodes = info.get("nodes", 0)
        bits = [str(engine)]
        if depth:
            bits.append(f"depth {depth}" + (f"/{seldepth}" if seldepth and seldepth != depth else ""))
        if nodes:
            bits.append(_format_nodes(nodes))
        if thinking:
            bits.append("thinking")
        self.engine_label.setText(" · ".join(bits))

        move = None if hinting else controller.best_move()
        if move:
            try:
                san = board.san(move)
            except Exception:
                san = move.uci()
            self.best_move_label.setText(san)
            self.best_move_uci.setText(move.uci())
        else:
            self.best_move_label.setText("—")
            self.best_move_uci.setText("")

        pv = info.get("pv") or []
        likely = self._likely_text()
        if likely:
            self.pv_label.setText(likely)
        elif hinting:
            self.pv_label.setText("" if thinking else controller.hint_text())
        elif pv:
            try:
                from .position import pv_san

                self.pv_label.setText(pv_san(board, pv, 9))
            except Exception:
                self.pv_label.setText("")
        else:
            self.pv_label.setText("")

        lines = info.get("lines") or []
        if len(lines) > 1 and not hinting:
            parts = []
            for i, line in enumerate(lines[:3], start=1):
                san = "—"
                try:
                    san = board.san(chess.Move.from_uci(line["best_move"]))
                except Exception:
                    pass
                parts.append(f"{i}. {san}  {format_eval(*controller.own_score(line))}")
            self.lines_label.setText("    ".join(parts))
            self.lines_label.show()
        else:
            self.lines_label.hide()

    def refresh_position(self) -> None:
        board = self.controller.board
        try:
            opening = self.controller.opening_text() if board is not None else ""
        except Exception:  # noqa: BLE001 - the card must still refresh
            opening = ""
        self.opening_label.setText(opening)
        self.opening_label.setVisible(bool(opening))
        if board is None:
            self.turn_button.setText("White to move")
            self.turn_button.setEnabled(False)
            for button in self.castling_buttons.values():
                button.blockSignals(True)
                button.setChecked(False)
                button.blockSignals(False)
                button.setEnabled(False)
            return
        self.turn_button.setEnabled(True)
        self.turn_button.setText("White to move" if board.turn == chess.WHITE else "Black to move")
        rights = board.castling_rights
        for letter, button in self.castling_buttons.items():
            from .castling import RIGHT_SQUARES

            enabled = bool(rights & chess.BB_SQUARES[RIGHT_SQUARES[letter]])
            button.blockSignals(True)
            button.setChecked(enabled)
            button.blockSignals(False)
            button.setEnabled(True)

    def refresh_recognition(self) -> None:
        controller = self.controller
        n = len(controller.library)
        if n:
            self.template_label.setText(f"Theme learned · {n} template samples")
        else:
            self.template_label.setText("No piece set learned yet.")
        unknown = controller.classification.unknown if controller.classification else 0
        if unknown:
            self.unknown_label.setText(f"{unknown} unrecognised square{'s' if unknown != 1 else ''}. Use Fix pieces.")
        else:
            self.unknown_label.setText("")
        has_image = controller.warped_image is not None
        self.fix_button.setEnabled(has_image)
        self.recalibrate_button.setEnabled(has_image)
        self.debug_button.setEnabled(has_image)

    def refresh_status(self) -> None:
        controller = self.controller
        self.status_pill.setText(controller.status_text)
        self.status_pill.setProperty("state", controller.status_kind)
        refresh(self.status_pill)
        self.footer_status.setText(controller.footer_message)
        self._refresh_preview()

    # -------------------------------------------------------------- actions
    def show_window(self) -> None:
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)  # keeps it maximised
        self.show()
        self.raise_()
        self.activateWindow()

    def _tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show_window()

    def notify(self, title: str, message: str) -> None:
        if self._tray:
            self._tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 2500)

    def closeEvent(self, event) -> None:
        if self.controller.quitting:
            event.accept()
            return
        if self.cfg.ui.close_to_tray and self._tray:
            self.hide()
            if not self._tray_message_shown:
                self._tray_message_shown = True
                self._tray.showMessage(
                    APP_NAME,
                    "Still running in the tray. Use the tray menu to quit.",
                    QSystemTrayIcon.MessageIcon.Information,
                    2500,
                )
            event.ignore()
            return
        self.controller.quit()
        event.accept()


def _describe_move(board: chess.Board, move: chess.Move) -> str:
    """Long algebraic text for a move that was already played (e.g. Ng1–f3)."""
    piece = board.piece_at(move.to_square)
    letter = ""
    if piece is not None and piece.piece_type != chess.PAWN and not move.promotion:
        letter = piece.symbol().upper()
    text = f"{letter}{chess.square_name(move.from_square)}–{chess.square_name(move.to_square)}"
    if move.promotion:
        text += "=" + chess.piece_symbol(move.promotion).upper()
    return text


def _format_nodes(nodes: int) -> str:
    if nodes >= 1_000_000:
        return f"{nodes / 1_000_000:.1f}M nodes"
    if nodes >= 1000:
        return f"{nodes / 1000:.0f}k nodes"
    return f"{nodes} nodes"


def _outcome_text(board: chess.Board) -> str:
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
    return board.result()
