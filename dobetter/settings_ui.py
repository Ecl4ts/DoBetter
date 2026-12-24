from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Callable, Optional, Sequence

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStyle,
    QStyleOptionSlider,
    QVBoxLayout,
    QWidget,
)

from .config import (
    ENGINE_ORDER,
    HOTKEY_LABELS,
    MAIA_RATINGS,
    MAX_CANDIDATES,
    THINK_TIME_STEPS_MS,
    SOUND_EVENTS,
    Config,
    EngineConfig,
    appdata_dir,
    engine_order,
    format_think_time,
)
from . import engine_speed, lc0, opening_cache, sounds
from .engine import (
    STOCKFISH_GITHUB_URL,
    BUILDS_BY_KEY,
    STOCKFISH_BUILDS,
    StockfishDownloader,
    detect_stockfish_build,
    find_stockfish,
    stockfish_hint_problem,
    syzygy_folder,
    tablebase_count,
)
from .hotkeys import hotkey_available, key_name_for_vk, normalise_hotkey
from .lc0_download import Lc0Downloader
from .theme import (
    ACCENT,
    BORDER,
    CONTROL_HOVER,
    DANGER,
    DISABLED,
    FIELD_BG,
    TEXT,
    TEXT_MUTED,
    TEXT_STRONG,
    make_button,
    refresh,
)
from .widgets import Card


class HotkeyEdit(QLineEdit):
    """Records a hotkey by pressing it (e.g. hold Ctrl+Alt and press R).

    Backspace or Delete on its own clears the field (hotkey disabled), Esc
    on its own leaves the field, and Tab moves on as usual. Typing the
    combination as text is not needed.
    """

    PROMPT = "Press a key combination…"
    _MODIFIER_KEYS = {
        Qt.Key.Key_Control: Qt.KeyboardModifier.ControlModifier,
        Qt.Key.Key_Alt: Qt.KeyboardModifier.AltModifier,
        Qt.Key.Key_AltGr: Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier,
        Qt.Key.Key_Shift: Qt.KeyboardModifier.ShiftModifier,
        Qt.Key.Key_Meta: Qt.KeyboardModifier.MetaModifier,
    }

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self._before = text
        # Text shown before modifiers were pressed; restored if they are
        # released without a key (None when no combination is in progress).
        self._restore: Optional[str] = None
        self.setPlaceholderText("Disabled")
        self.setClearButtonEnabled(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.setToolTip("Click, then press the key combination. Backspace clears it.")

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self._before = self.text()
        self.setPlaceholderText(self.PROMPT)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.setPlaceholderText("Disabled")

    def _modifier_text(self, mods) -> list[str]:
        parts = []
        if mods & Qt.KeyboardModifier.ControlModifier:
            parts.append("Ctrl")
        if mods & Qt.KeyboardModifier.AltModifier:
            parts.append("Alt")
        if mods & Qt.KeyboardModifier.ShiftModifier:
            parts.append("Shift")
        if mods & Qt.KeyboardModifier.MetaModifier:
            parts.append("Win")
        return parts

    def keyPressEvent(self, event) -> None:
        key = event.key()
        mods = event.modifiers()
        plain = not (mods & ~Qt.KeyboardModifier.KeypadModifier)
        if plain and key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            self.setText("")
            return
        if plain and key == Qt.Key.Key_Escape:
            self.setText(self._before)
            self.clearFocus()
            return
        if plain and key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            super().keyPressEvent(event)
            return
        own = self._MODIFIER_KEYS.get(key)
        if own is not None:
            # Only modifiers so far: show them as a hint, keep waiting. Qt
            # flips a modifier key's own flag in its event, so add it back.
            held = self._modifier_text(mods | own)
            self.setPlaceholderText("+".join(held) + "+…" if held else self.PROMPT)
            if held:
                if self._restore is None:
                    self._restore = self.text()
                self.setText("")
            return
        # The virtual-key code is layout independent, so Ctrl+Alt+E still
        # reads as E on keyboards where that combination types a symbol.
        name = key_name_for_vk(int(event.nativeVirtualKey()))
        if name is None:
            return
        self._restore = None
        self.setText("+".join(self._modifier_text(mods) + [name]))
        self.setPlaceholderText(self.PROMPT)

    def keyReleaseEvent(self, event) -> None:
        if self._restore is not None:
            mods = event.modifiers()
            own = self._MODIFIER_KEYS.get(event.key())
            if own is not None:
                mods = mods & ~own
            held = self._modifier_text(mods)
            if held:
                self.setPlaceholderText("+".join(held) + "+…")
            else:
                # Modifiers let go without a key: put the old value back.
                self.setText(self._restore)
                self._restore = None
                self.setPlaceholderText(self.PROMPT)
        super().keyReleaseEvent(event)


class MarkedSlider(QSlider):
    """Horizontal slider that can show a small bump with "Recommended" under it.

    The room for the label is kept even with no bump, so the dialog does not
    move when one appears. The groove stays centred, in line with the row's
    label and value.
    """

    MARK_TEXT = "Recommended"
    HEIGHT = 38

    def __init__(self) -> None:
        super().__init__(Qt.Orientation.Horizontal)
        self._mark: Optional[int] = None
        self.setFixedHeight(self.HEIGHT)

    def mark(self) -> Optional[int]:
        return self._mark

    def setMark(self, position: Optional[int]) -> None:
        if position is not None:
            position = max(self.minimum(), min(self.maximum(), int(position)))
        if position != self._mark:
            self._mark = position
            self.update()

    def _handle_rect(self, position: int) -> QRectF:
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        option.sliderPosition = position
        option.sliderValue = position
        rect = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, self
        )
        return QRectF(rect)

    def mark_center(self) -> Optional[QPointF]:
        """Where the bump is drawn: the handle's centre at the marked position."""
        if self._mark is None:
            return None
        return self._handle_rect(self._mark).center()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().paintEvent(event)
        centre = self.mark_center()
        if centre is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        enabled = self.isEnabled()
        # Keep the bump under the handle when the handle sits on it.
        handle = self._handle_rect(self.sliderPosition()).center()
        visible = QPainterPath()
        visible.addRect(QRectF(self.rect()))
        hole = QPainterPath()
        hole.addEllipse(handle, 8.0, 8.0)
        painter.setClipPath(visible.subtracted(hole))
        bump = QColor("#E4E2DE" if enabled else DISABLED)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(bump)
        painter.drawRoundedRect(QRectF(centre.x() - 2.0, centre.y() - 6.0, 4.0, 12.0), 2.0, 2.0)
        painter.setClipping(False)

        font = QFont(self.font())
        font.setPixelSize(9)
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        width = metrics.horizontalAdvance(self.MARK_TEXT)
        left = min(max(0.0, centre.x() - width / 2.0), max(0.0, self.width() - width))
        top = centre.y() + 8.0
        painter.setPen(QColor(TEXT_MUTED if enabled else DISABLED))
        painter.drawText(
            QRectF(left, top, width + 1.0, self.height() - top),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
            self.MARK_TEXT,
        )
        painter.end()


class SliderRow(QWidget):
    """Label + slider + value readout.

    With ``values`` the slider walks through that list of presets (for example
    think times); otherwise it covers ``minimum``..``maximum`` directly. With
    ``marked`` the slider can show a "Recommended" bump (see :meth:`setMark`).
    """

    def __init__(
        self,
        label: str,
        minimum: int,
        maximum: int,
        value: int,
        suffix: str = "",
        step: int = 1,
        formatter: Optional[Callable[[int], str]] = None,
        values: Optional[Sequence[int]] = None,
        tooltip: str = "",
        marked: bool = False,
    ) -> None:
        super().__init__()
        self._suffix = suffix
        self._formatter = formatter
        self._values = list(values) if values else None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.label = QLabel(label)
        self.label.setMinimumWidth(150)
        layout.addWidget(self.label)
        self.slider = MarkedSlider() if marked else QSlider(Qt.Orientation.Horizontal)
        if self._values:
            self.slider.setRange(0, len(self._values) - 1)
            self.slider.setSingleStep(1)
            self.slider.setPageStep(2)
        else:
            self.slider.setRange(minimum, maximum)
            self.slider.setSingleStep(step)
            self.slider.setPageStep(max(step, (maximum - minimum) // 10))
        self.slider.setMinimumWidth(160)
        layout.addWidget(self.slider, 1)
        # Named value_label (not "value") so it cannot shadow value().
        self.value_label = QLabel("")
        self.value_label.setFixedWidth(78)
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.value_label.setStyleSheet(f"color: {ACCENT}; font-weight: 600;")
        layout.addWidget(self.value_label)
        if tooltip:
            for widget in (self.label, self.slider):
                widget.setToolTip(tooltip)
        self.slider.valueChanged.connect(self._update)
        self.setValue(value)
        self._update(self.slider.value())

    def _position_for(self, value: int) -> int:
        if not self._values:
            return int(value)
        return min(range(len(self._values)), key=lambda i: abs(self._values[i] - int(value)))

    def _update(self, position: int) -> None:
        value = self._values[position] if self._values else position
        if self._formatter:
            self.value_label.setText(self._formatter(value))
        else:
            self.value_label.setText(f"{value}{self._suffix}")

    def setValue(self, value: int) -> None:
        self.slider.setValue(self._position_for(value))

    def value(self) -> int:
        position = self.slider.value()
        return self._values[position] if self._values else position

    def setMark(self, value: Optional[int]) -> None:
        """Show the "Recommended" bump at ``value`` (None hides it)."""
        if isinstance(self.slider, MarkedSlider):
            self.slider.setMark(None if value is None else self._position_for(value))

    def markValue(self) -> Optional[int]:
        if not isinstance(self.slider, MarkedSlider) or self.slider.mark() is None:
            return None
        position = self.slider.mark()
        return self._values[position] if self._values else position


def _link(url: str) -> str:
    return f'<a href="{url}" style="color: {ACCENT};">{url}</a>'


def _megabytes(size: int) -> str:
    return f"{size / 1_000_000:.0f} MB"


class PriorityList(QWidget):
    """Rows to drag into order; the top one comes first.

    With the keyboard: Up / Down picks a row, Ctrl+Up / Ctrl+Down moves it.
    """

    changed = Signal()
    _ROW = 34

    def __init__(self, names: dict[str, str], order: Sequence[str]) -> None:
        super().__init__()
        self._names = names
        self._order = list(order)
        self._status: dict[str, tuple[str, str]] = {}
        self._current = 0
        self._drag_y: Optional[float] = None  # top of the row being dragged
        self._grab = 0.0
        self.setFixedHeight(self._ROW * len(self._order) + 2)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setAccessibleName("Engine priority")
        self._describe()

    def order(self) -> list[str]:
        return list(self._order)

    def set_order(self, order: Sequence[str]) -> None:
        if list(order) != self._order:
            self._order = list(order)
            self._moved()

    def set_status(self, key: str, text: str, colour: str) -> None:
        self._status[key] = (text, colour)
        self._describe()
        self.update()

    def _describe(self) -> None:
        self.setAccessibleDescription(
            ", ".join(
                f"{i}. {self._names[key]} {self._status.get(key, ('', ''))[0]}".strip()
                for i, key in enumerate(self._order, start=1)
            )
        )

    def _moved(self) -> None:
        self._describe()
        self.update()
        self.changed.emit()

    def _move_current(self, to: int) -> None:
        to = max(0, min(len(self._order) - 1, to))
        if to != self._current:
            self._order.insert(to, self._order.pop(self._current))
            self._current = to
            self._moved()

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        y = event.position().y() - 1
        self._current = max(0, min(len(self._order) - 1, int(y // self._ROW)))
        self._grab = y - self._current * self._ROW
        self._drag_y = float(self._current * self._ROW)
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_y is None:
            return
        last = (len(self._order) - 1) * self._ROW
        self._drag_y = max(0.0, min(float(last), event.position().y() - 1 - self._grab))
        self._move_current(round(self._drag_y / self._ROW))
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_y = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.update()

    def keyPressEvent(self, event) -> None:
        step = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
        if step is None or self._drag_y is not None:
            super().keyPressEvent(event)
        elif event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._move_current(self._current + step)
        else:
            self._current = max(0, min(len(self._order) - 1, self._current + step))
            self.update()

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        frame = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(BORDER), 1))
        painter.setBrush(QColor(FIELD_BG))
        painter.drawRoundedRect(frame, 6, 6)
        dragging = self._drag_y is not None
        for i in range(1, len(self._order)):
            y = i * self._ROW + 0.5
            painter.drawLine(QPointF(1, y), QPointF(self.width() - 1, y))
        for i, key in enumerate(self._order):
            if not (dragging and i == self._current):
                self._paint_row(painter, i, key, i * self._ROW, not dragging and self.hasFocus() and i == self._current)
        if dragging:
            self._paint_row(painter, self._current, self._order[self._current], self._drag_y, True)
        painter.end()

    def _paint_row(self, painter: QPainter, index: int, key: str, top: float, lifted: bool) -> None:
        row = QRectF(1, top + 1, self.width() - 2, self._ROW)
        on = self.isEnabled()
        painter.setPen(Qt.PenStyle.NoPen)
        if lifted:
            painter.setBrush(QColor(CONTROL_HOVER))
            painter.drawRoundedRect(row.adjusted(1, 1, -1, -1), 5, 5)
        painter.setBrush(QColor(TEXT_MUTED if on else DISABLED))
        for x in (0, 5):
            for y in (-5, 0, 5):
                painter.drawEllipse(QPointF(row.left() + 13 + x, row.center().y() + y), 1.3, 1.3)
        middle = Qt.AlignmentFlag.AlignVCenter
        painter.setPen(QColor(TEXT_MUTED if on else DISABLED))
        painter.drawText(row.adjusted(30, 0, 0, 0), middle | Qt.AlignmentFlag.AlignLeft, str(index + 1))
        painter.setPen(QColor((TEXT_STRONG if lifted else TEXT) if on else DISABLED))
        painter.drawText(row.adjusted(48, 0, 0, 0), middle | Qt.AlignmentFlag.AlignLeft, self._names[key])
        text, colour = self._status.get(key, ("", TEXT_MUTED))
        painter.setPen(QColor(colour if on else DISABLED))
        painter.drawText(row.adjusted(0, 0, -12, 0), middle | Qt.AlignmentFlag.AlignRight, text)


# What the engine dropdown's choices do.
ENGINE_HELP = {
    "auto": "Uses the first engine in your order that works. If it fails, the next one takes over.",
    "stockfish": "Uses Stockfish. If it can't run, the next engine in your order takes over.",
    "lc0": "Uses Lc0, which runs on your graphics card. If it can't run, the next engine in your order takes over.",
    "maia": "Shows the move your opponent will likely play, if “Show Maia's guess at the opponent's move” is on (under Overlay). "
    "In a game review it shows what a player of the chosen rating would have played. "
    "Your own suggestions come from the first engine in your order.",
    "builtin": "Uses only the built-in engine.",
}


class SettingsDialog(QDialog):
    """Edits a :class:`Config` in place when the user saves.

    ``clear_library_requested`` is set when the user asked to forget the
    learned piece templates, and ``clear_openings_requested`` when they asked
    to forget the remembered openings; the controller does both after
    ``accept``.
    """

    def __init__(
        self,
        parent: Optional[QWidget],
        cfg: Config,
        library_size: int = 0,
        openings: Optional[opening_cache.OpeningCache] = None,
        speed: Optional[engine_speed.SpeedModel] = None,
    ) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self._openings = openings if openings is not None else opening_cache.shared()
        self._speed = speed if speed is not None else engine_speed.shared()
        self.clear_openings_requested = False
        self._colour = cfg.overlay.color
        self._colours = [cfg.overlay.color, cfg.overlay.color_2, cfg.overlay.color_3]
        self._candidate_colour = cfg.overlay.color_candidates
        self._outline_colour = cfg.overlay.color_outline
        self._library_size = int(library_size)
        self.clear_library_requested = False
        self.setWindowTitle("Settings")
        self.setModal(True)
        self.resize(760, 820)
        self.setMinimumSize(680, 620)
        self._download: Optional[StockfishDownloader] = None
        self._lc0_download: Optional[Lc0Downloader] = None
        self._lc0_kind = ""  # "lc0" or "maia": what is being downloaded
        self._probe_timer = QTimer(self)
        self._probe_timer.setSingleShot(True)
        self._probe_timer.setInterval(350)
        self._probe_timer.timeout.connect(self._refresh_stockfish_status)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        title = QLabel("Settings")
        title.setProperty("role", "title")
        layout.addWidget(title)
        subtitle = QLabel("Engine strength, capture cadence, overlay appearance and global hotkeys.")
        subtitle.setProperty("role", "muted")
        layout.addWidget(subtitle)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        self.body_layout = QVBoxLayout(body)
        self.body_layout.setContentsMargins(0, 0, 4, 0)
        self.body_layout.setSpacing(10)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)

        self._build_engine_section()
        self._build_capture_section()
        self._build_overlay_section()
        self._build_sound_section()
        self._build_app_section()
        self._build_hotkey_section()
        self._build_advanced_section()
        self.body_layout.addStretch(1)

        footer = QHBoxLayout()
        reset = make_button("Reset defaults", "quiet", 30)
        reset.setToolTip("Restore every setting on this page to its default (hotkeys included).")
        reset.clicked.connect(self._reset_defaults)
        footer.addWidget(reset)
        self.show_advanced = QCheckBox("Show advanced settings")
        self.show_advanced.setChecked(self.cfg.ui.show_advanced)
        self.show_advanced.toggled.connect(self.advanced_card.setVisible)
        self.advanced_card.setVisible(self.cfg.ui.show_advanced)
        footer.addWidget(self.show_advanced)
        footer.addStretch(1)
        cancel = make_button("Cancel", "secondary", 32)
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        save = make_button("Save settings", "primary", 44)
        save.setDefault(True)
        save.clicked.connect(self._save)
        footer.addWidget(save)
        layout.addLayout(footer)

    # ---- section helpers -------------------------------------------------
    def _card(self, title: str, subtitle: str = "") -> tuple[Card, QVBoxLayout]:
        card = Card(title, subtitle)
        self.body_layout.addWidget(card)
        return card, card.body

    @staticmethod
    def _micro(text: str) -> QLabel:
        label = QLabel(text.upper())
        label.setProperty("role", "micro")
        return label

    # ---- sections --------------------------------------------------------
    def _build_engine_section(self) -> None:
        card, layout = self._card(
            "Engine",
            "Stockfish and Lc0 are far stronger than the built-in engine, which needs nothing installed "
            "and has its own, lower limits. Move ratings, accuracy and the eval bar use Stockfish whenever it is installed.",
        )
        row = QHBoxLayout()
        row.addWidget(QLabel("Engine"))
        row.addStretch(1)
        self.engine_kind = QComboBox()
        self.engine_kind.setFixedWidth(260)
        self.engine_kind.addItem("Auto (my order)", "auto")
        self.engine_kind.addItem("Stockfish", "stockfish")
        self.engine_kind.addItem("Lc0 (Leela Chess Zero)", "lc0")
        self.engine_kind.addItem("Maia (likely human moves)", "maia")
        self.engine_kind.addItem("Built-in", "builtin")
        idx = self.engine_kind.findData(self.cfg.engine.kind)
        self.engine_kind.setCurrentIndex(max(0, idx))
        self.engine_kind.currentIndexChanged.connect(self._engine_changed)
        row.addWidget(self.engine_kind)
        layout.addLayout(row)
        self.engine_help = QLabel("")
        self.engine_help.setProperty("role", "small")
        self.engine_help.setWordWrap(True)
        layout.addWidget(self.engine_help)

        layout.addWidget(self._micro("Engine priority"))
        self.priority = PriorityList(
            {"stockfish": "Stockfish", "lc0": "Lc0", "builtin": "Built-in"}, self.cfg.engine.priority
        )
        self.priority.setToolTip(
            "Drag the engines into the order you want: the top one is tried first. "
            "The built-in engine always works, so engines below it are not used."
        )
        self.priority.changed.connect(self._engine_changed)
        layout.addWidget(self.priority)

        layout.addSpacing(4)
        layout.addWidget(self._micro("Stockfish"))
        path_row = QHBoxLayout()
        self.path_edit = QLineEdit(self.cfg.engine.stockfish_path)
        self.path_edit.setPlaceholderText("Auto-detected — or choose the Stockfish program / its folder")
        self.path_edit.setClearButtonEnabled(True)
        self.path_edit.textChanged.connect(lambda _text: self._probe_timer.start())
        path_row.addWidget(self.path_edit, 1)
        self.browse_button = make_button("Browse", "secondary", 30)
        self.browse_button.clicked.connect(self._browse_stockfish)
        path_row.addWidget(self.browse_button)
        layout.addLayout(path_row)

        # Which official build to download; this computer's is picked by default.
        download_row = QHBoxLayout()
        download_row.addWidget(QLabel("Download for"))
        self.build_choice = QComboBox()
        self.build_choice.setFixedHeight(30)
        self._detected_build = detect_stockfish_build()
        for build in STOCKFISH_BUILDS:
            label = f"{build.label} (this computer)" if build is self._detected_build else build.label
            self.build_choice.addItem(label, build.key)
        self.build_choice.setCurrentIndex(self.build_choice.findData(self._detected_build.key))
        self.build_choice.setToolTip(
            "The official Stockfish build to download. DoBetter picks the one for this computer; "
            "choose another only if you know you need it."
        )
        self.build_choice.currentIndexChanged.connect(lambda _i: self._refresh_stockfish_status())
        download_row.addWidget(self.build_choice, 1)
        self.download_button = make_button("Download…", "secondary", 30)
        self.download_button.setToolTip(f"Download the latest official Stockfish from {STOCKFISH_GITHUB_URL}")
        self.download_button.clicked.connect(self._download_clicked)
        download_row.addWidget(self.download_button)
        layout.addLayout(download_row)

        self.stockfish_status = QLabel("")
        self.stockfish_status.setProperty("role", "small")
        self.stockfish_status.setWordWrap(True)
        self.stockfish_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.stockfish_status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFixedHeight(8)
        self.progress.hide()
        layout.addWidget(self.progress)

        self.depth_row = SliderRow(
            "Search depth",
            1,
            30,
            self.cfg.engine.depth,
            formatter=lambda v: f"{v} ply",
            tooltip="Stockfish stops at this depth or the think time, whichever comes first. "
            "Lc0 uses only the think time.",
            marked=True,
        )
        layout.addWidget(self.depth_row)
        self.time_row = SliderRow(
            "Max think time",
            0,
            0,
            self.cfg.engine.movetime_ms,
            values=THINK_TIME_STEPS_MS,
            formatter=format_think_time,
            marked=True,
        )
        layout.addWidget(self.time_row)
        self._link_recommendations("stockfish", self.depth_row, self.time_row, 30)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.addWidget(QLabel("Threads"), 0, 0)
        self.threads = QSpinBox()
        self.threads.setRange(1, 32)
        self.threads.setValue(self.cfg.engine.threads)
        self.threads.setFixedHeight(30)
        grid.addWidget(self.threads, 0, 1)
        grid.addWidget(QLabel("Hash (MB)"), 0, 2)
        self.hash_mb = QSpinBox()
        self.hash_mb.setRange(16, 4096)
        self.hash_mb.setSingleStep(64)
        self.hash_mb.setValue(self.cfg.engine.hash_mb)
        self.hash_mb.setFixedHeight(30)
        grid.addWidget(self.hash_mb, 0, 3)
        grid.addWidget(QLabel("Lines (MultiPV)"), 1, 0)
        self.multipv = QComboBox()
        self.multipv.setFixedHeight(30)
        for n in (1, 2, 3):
            self.multipv.addItem(str(n), n)
        self.multipv.setCurrentIndex(max(0, min(2, self.cfg.engine.multipv - 1)))
        self.multipv.setToolTip(
            "How many lines Stockfish searches. When the overlay draws only the best move "
            "and candidate moves are off, it searches 1 line, which is about 40% faster."
        )
        grid.addWidget(self.multipv, 1, 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        layout.addLayout(grid)
        self.avoid_repetition = QCheckBox("Avoid draws by repetition")
        self.avoid_repetition.setToolTip(
            "On your turn, recommends a move that keeps the game going instead of one "
            "that repeats the position into a draw, unless every other move is clearly "
            "worse (about a pawn). When you are losing, the draw is still recommended."
        )
        self.avoid_repetition.setChecked(self.cfg.engine.avoid_repetition)
        layout.addWidget(self.avoid_repetition)
        self.ponder = QCheckBox("Think ahead on the opponent's turn")
        self.ponder.setToolTip(
            "While your opponent thinks, Stockfish analyses their most likely replies. "
            "If they play one of them, the best move shows up almost instantly. "
            "Uses the CPU during their turn."
        )
        self.ponder.setChecked(self.cfg.engine.ponder)
        layout.addWidget(self.ponder)
        self.opening_cache = QCheckBox("Cache opening positions")
        self.opening_cache.setToolTip(
            "Keeps Stockfish's answers for the first moves of a game on this computer. "
            "When a position comes up again, its best move shows at once instead of being "
            "searched again. An answer from a shorter search than your settings ask for is redone."
        )
        self.opening_cache.setChecked(self.cfg.engine.opening_cache)
        layout.addWidget(self.opening_cache)
        openings_row = QHBoxLayout()
        self.openings_label = QLabel("")
        self.openings_label.setProperty("role", "small")
        openings_row.addWidget(self.openings_label, 1)
        self.clear_openings_button = make_button("Forget openings", "danger", 30)
        self.clear_openings_button.clicked.connect(self._clear_openings)
        openings_row.addWidget(self.clear_openings_button)
        layout.addLayout(openings_row)
        self._update_openings_label()

        layout.addSpacing(4)
        layout.addWidget(self._micro("Endgame tablebases"))
        tb_row = QHBoxLayout()
        self.syzygy_edit = QLineEdit(self.cfg.engine.syzygy_path)
        self.syzygy_edit.setPlaceholderText("Optional: folder with Syzygy tablebase files")
        self.syzygy_edit.setClearButtonEnabled(True)
        self.syzygy_edit.setToolTip(
            "Syzygy tablebases hold the perfect result of every endgame with few pieces. "
            "With them Stockfish plays those endgames perfectly and shows TB in the panel. "
            "The 3-, 4- and 5-piece set is about 1 GB; download it from tablebase.lichess.ovh "
            "or syzygy-tables.info and pick its folder here."
        )
        self.syzygy_edit.textChanged.connect(lambda _text: self._update_syzygy_label())
        tb_row.addWidget(self.syzygy_edit, 1)
        self.syzygy_browse = make_button("Browse", "secondary", 30)
        self.syzygy_browse.clicked.connect(self._browse_syzygy)
        tb_row.addWidget(self.syzygy_browse)
        layout.addLayout(tb_row)
        self.syzygy_label = QLabel("")
        self.syzygy_label.setProperty("role", "small")
        self.syzygy_label.setWordWrap(True)
        layout.addWidget(self.syzygy_label)
        self._update_syzygy_label()

        self.power_saver = QCheckBox("Power saver")
        self.power_saver.setToolTip(
            "No thinking ahead on the opponent's turn while the browser is minimised or "
            "covered, or while this computer runs on battery. On battery Stockfish also "
            "uses half the threads."
        )
        self.power_saver.setChecked(self.cfg.engine.power_saver)
        layout.addWidget(self.power_saver)
        self._stockfish_widgets: list[QWidget] = [
            self.path_edit,
            self.browse_button,
            self.build_choice,
            self.download_button,
            self.depth_row,
            self.time_row,
            self.threads,
            self.hash_mb,
            self.multipv,
            self.ponder,
            self.opening_cache,
            self.syzygy_edit,
            self.syzygy_browse,
        ]

        layout.addSpacing(4)
        layout.addWidget(self._micro("Lc0 (Leela Chess Zero)"))
        self.lc0_network = QComboBox()
        for key, label in (
            ("small", "Small: fastest"),
            ("medium", "Medium: recommended"),
            ("large", "Large: for fast graphics cards"),
        ):
            self.lc0_network.addItem(f"{label} ({_megabytes(lc0.NETWORKS[key].size)})", key)
        self.lc0_network.setCurrentIndex(self.lc0_network.findData(self.cfg.engine.lc0_network))
        self.lc0_network.setToolTip(
            "The network Lc0 plays with. A bigger one judges positions better but looks at fewer of them."
        )
        self._lc0_parts: dict[str, tuple] = {}
        self._add_lc0_row(layout, "lc0", "Network", self.lc0_network)

        layout.addSpacing(4)
        layout.addWidget(self._micro("Maia"))
        self.maia_rating = QComboBox()
        for rating in MAIA_RATINGS:
            self.maia_rating.addItem(str(rating), rating)
        self.maia_rating.setCurrentIndex(self.maia_rating.findData(self.cfg.engine.maia_rating))
        self.maia_rating.setToolTip(
            "Maia plays like people of this Lichess rating. For your opponent's likely moves, pick the one closest to theirs."
        )
        self._add_lc0_row(layout, "maia", "Rating", self.maia_rating)

        layout.addSpacing(4)
        layout.addWidget(self._micro("Built-in engine"))
        self.builtin_depth_row = SliderRow(
            "Search depth",
            1,
            8,
            self.cfg.engine.builtin_depth,
            formatter=lambda v: f"{v} ply",
            tooltip="Each extra ply costs several times more time in the pure-Python engine.",
            marked=True,
        )
        layout.addWidget(self.builtin_depth_row)
        self.builtin_time_row = SliderRow(
            "Max think time",
            0,
            0,
            self.cfg.engine.builtin_movetime_ms,
            values=THINK_TIME_STEPS_MS,
            formatter=format_think_time,
            marked=True,
        )
        layout.addWidget(self.builtin_time_row)
        self._link_recommendations("builtin", self.builtin_depth_row, self.builtin_time_row, 8)
        self._engine_changed()

    def _build_capture_section(self) -> None:
        card, layout = self._card(
            "Capture",
            "The board is only re-read while the pieces change. Shorter intervals react faster but use more CPU.",
        )
        self.interval_row = SliderRow(
            "Poll interval",
            50,
            3000,
            self.cfg.capture.interval_ms,
            step=10,
            formatter=lambda v: f"{v} ms",
        )
        layout.addWidget(self.interval_row)
        self.settle_row = SliderRow(
            "Animation settle",
            0,
            1000,
            self.cfg.capture.settle_ms,
            step=20,
            formatter=lambda v: f"{v} ms",
            tooltip="Extra wait after the pieces stop moving before the board is read. "
            "Usually 0: the board is read as soon as it is still.",
        )
        layout.addWidget(self.settle_row)
        self.auto_follow = QCheckBox("Follow the game automatically")
        self.auto_follow.setChecked(self.cfg.capture.auto_follow)
        layout.addWidget(self.auto_follow)
        self.follow_window = QCheckBox("Follow the browser window")
        self.follow_window.setToolTip(
            "When the browser window moves, the outline and arrows move with it. After the "
            "window is resized or the page is zoomed, the board is found again and the game "
            "goes on. While the window is minimised or covered, the screen is not read."
        )
        self.follow_window.setChecked(self.cfg.capture.follow_window)
        layout.addWidget(self.follow_window)

    def _build_overlay_section(self) -> None:
        card, layout = self._card(
            "Overlay",
            "The arrow is click-through, stays on top, and is excluded from screen capture so it can never confuse recognition.",
        )
        colour_row = QHBoxLayout()
        colour_label = QLabel("Arrow colours")
        colour_label.setMinimumWidth(150)
        colour_label.setToolTip("Colours of the best, second-best and third-best move arrows. Click one to change it.")
        colour_row.addWidget(colour_label)
        self.colour_buttons = []
        for index in range(3):
            button = make_button("", "secondary", 30)
            button.setFixedWidth(84)
            button.clicked.connect(lambda _=False, i=index: self._pick_colour(i))
            colour_row.addWidget(button)
            self.colour_buttons.append(button)
        self.colour_button = self.colour_buttons[0]
        colour_row.addStretch(1)
        layout.addLayout(colour_row)
        self._update_colour_button()

        self.width_row = SliderRow("Arrow width", 3, 24, self.cfg.overlay.width, formatter=lambda v: f"{v} px")
        layout.addWidget(self.width_row)
        self.opacity_row = SliderRow(
            "Opacity",
            15,
            100,
            int(round(self.cfg.overlay.opacity * 100)),
            formatter=lambda v: f"{v}%",
        )
        layout.addWidget(self.opacity_row)

        arrows_row = QHBoxLayout()
        arrows_label = QLabel("Arrows on the board")
        arrows_label.setMinimumWidth(150)
        arrows_label.setToolTip(
            "1 shows only the best move. 2 or 3 also show the next-best moves as fainter, numbered arrows."
        )
        arrows_row.addWidget(arrows_label)
        self.arrows = QComboBox()
        self.arrows.setFixedHeight(30)
        self.arrows.setFixedWidth(130)
        for n, text in ((1, "Best move only"), (2, "Top 2 moves"), (3, "Top 3 moves")):
            self.arrows.addItem(text, n)
        self.arrows.setCurrentIndex(max(0, min(2, self.cfg.overlay.arrows - 1)))
        arrows_row.addWidget(self.arrows)
        arrows_row.addStretch(1)
        layout.addLayout(arrows_row)

        candidates_row = QHBoxLayout()
        candidates_label = QLabel("Candidate moves")
        candidates_label.setMinimumWidth(150)
        tip = (
            "Other moves the engine is weighing, drawn as thin arrows in their own colour "
            "while it thinks. More lines make Stockfish a little slower to reach full depth."
        )
        candidates_label.setToolTip(tip)
        candidates_row.addWidget(candidates_label)
        self.candidates = QComboBox()
        self.candidates.setFixedHeight(30)
        self.candidates.setFixedWidth(130)
        self.candidates.setToolTip(tip)
        self.candidates.addItem("Off", 0)
        for n in range(2, MAX_CANDIDATES + 1):
            self.candidates.addItem(f"Top {n} moves", n)
        self._set_candidates(self.cfg.overlay.candidates)
        candidates_row.addWidget(self.candidates)
        self.candidate_colour_button = make_button("", "secondary", 30)
        self.candidate_colour_button.setFixedWidth(84)
        self.candidate_colour_button.clicked.connect(self._pick_candidate_colour)
        candidates_row.addWidget(self.candidate_colour_button)
        candidates_row.addStretch(1)
        layout.addLayout(candidates_row)
        self._update_candidate_colour_button()
        self.keep_candidates = QCheckBox("Keep candidate arrows after the search finishes")
        self.keep_candidates.setChecked(self.cfg.overlay.keep_candidates)
        layout.addWidget(self.keep_candidates)
        self.candidates.currentIndexChanged.connect(self._candidates_changed)
        self._candidates_changed()

        self.animate = QCheckBox("Animate arrows when a new move is suggested")
        self.animate.setChecked(self.cfg.overlay.animate)
        layout.addWidget(self.animate)

        self.show_hud = QCheckBox("Show move + evaluation bar under the board")
        self.show_hud.setChecked(self.cfg.overlay.show_hud)
        layout.addWidget(self.show_hud)
        self.eval_bar = QCheckBox("Show an evaluation bar beside the board")
        self.eval_bar.setToolTip("White's winning chances, filled from White's side, with the score.")
        self.eval_bar.setChecked(self.cfg.overlay.eval_bar)
        layout.addWidget(self.eval_bar)
        self.show_opening = QCheckBox("Show the opening name")
        self.show_opening.setToolTip("The opening's ECO code and name, from the Lichess openings list.")
        self.show_opening.setChecked(self.cfg.overlay.show_opening)
        layout.addWidget(self.show_opening)

        hint_row = QHBoxLayout()
        hint_label = QLabel("Hint mode")
        hint_label.setMinimumWidth(150)
        hint_tip = (
            "For practice: instead of the best move, light up only the piece to move, or only "
            "say whether there's a tactic in the position."
        )
        hint_label.setToolTip(hint_tip)
        hint_row.addWidget(hint_label)
        self.hint_mode = QComboBox()
        self.hint_mode.setFixedHeight(30)
        self.hint_mode.setFixedWidth(260)
        self.hint_mode.setToolTip(hint_tip)
        for key, text in (
            ("off", "Off: show the best move"),
            ("piece", "Only the piece to move"),
            ("tactic", "Only say if there's a tactic"),
        ):
            self.hint_mode.addItem(text, key)
        self.hint_mode.setCurrentIndex(max(0, self.hint_mode.findData(self.cfg.overlay.hint_mode)))
        hint_row.addWidget(self.hint_mode)
        hint_row.addStretch(1)
        layout.addLayout(hint_row)
        self.hint_score = QCheckBox("Show the score in hint mode")
        self.hint_score.setToolTip("Off: the score and the evaluation bar are hidden on your turn too, so they give nothing away.")
        self.hint_score.setChecked(self.cfg.overlay.hint_score)
        layout.addWidget(self.hint_score)

        feedback_row = QHBoxLayout()
        feedback_label = QLabel("Move feedback")
        feedback_label.setMinimumWidth(150)
        feedback_tip = (
            "After a move, a badge on its square grades it (best, excellent, good, book, "
            "inaccuracy, mistake, blunder) and the panel names the better move. "
            "Your moves and the opponent's moves can both be rated. Needs Stockfish."
        )
        feedback_label.setToolTip(feedback_tip)
        feedback_row.addWidget(feedback_label)
        self.move_feedback = QComboBox()
        self.move_feedback.setFixedHeight(30)
        self.move_feedback.setFixedWidth(260)
        self.move_feedback.setToolTip(feedback_tip)
        for key, text in (("off", "Off"), ("mine", "Only my moves"), ("both", "My moves and the opponent's")):
            self.move_feedback.addItem(text, key)
        self.move_feedback.setCurrentIndex(max(0, self.move_feedback.findData(self.cfg.overlay.move_feedback)))
        feedback_row.addWidget(self.move_feedback)
        feedback_row.addStretch(1)
        layout.addLayout(feedback_row)
        self.only_my_turn = QCheckBox("Only show advice on my turn")
        self.only_my_turn.setChecked(self.cfg.overlay.only_my_turn)
        layout.addWidget(self.only_my_turn)
        self.show_opponent = QCheckBox("Show the opponent's best reply")
        self.show_opponent.setChecked(self.cfg.overlay.show_opponent_best)
        layout.addWidget(self.show_opponent)
        self.show_maia = QCheckBox("Show Maia's guess at the opponent's move")
        self.show_maia.setToolTip("Needs Maia as the engine. It shows on the opponent's turn, whatever the two settings above say.")
        self.show_maia.setChecked(self.cfg.overlay.show_maia)
        layout.addWidget(self.show_maia)
        self.show_coords = QCheckBox("Draw coordinates on the board")
        self.show_coords.setChecked(self.cfg.overlay.show_coordinates)
        layout.addWidget(self.show_coords)
        self.show_buttons = QCheckBox("Show the auto-detect, swap-side and keybinds buttons on the overlay")
        self.show_buttons.setToolTip(
            "Three small buttons at the end of the move panel: one finds the board on screen, "
            "one makes it the other side's move, and one lists every hotkey."
        )
        self.show_buttons.setChecked(self.cfg.overlay.show_buttons)
        layout.addWidget(self.show_buttons)
        outline_row = QHBoxLayout()
        self.outline_board = QCheckBox("Keep the board outline when the overlay is off")
        self.outline_board.setToolTip(
            "The board being watched always has a thin frame while the overlay is on. Tick this to keep "
            "the frame when the overlay is switched off. A brief flash marks a newly selected or detected board."
        )
        self.outline_board.setChecked(self.cfg.overlay.outline_board)
        outline_row.addWidget(self.outline_board)
        outline_row.addStretch(1)
        self.outline_colour_button = make_button("", "secondary", 30)
        self.outline_colour_button.setFixedWidth(84)
        self.outline_colour_button.clicked.connect(self._pick_outline_colour)
        outline_row.addWidget(self.outline_colour_button)
        layout.addLayout(outline_row)
        self._update_outline_colour_button()

    # ---- sounds -----------------------------------------------------------
    _ADD_SOUND = "__add__"

    def _fill_sound_combo(self, combo: QComboBox, selected: str) -> None:
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("None", "none")
        combo.insertSeparator(combo.count())
        family = None
        for key, label in sounds.bundled_sounds():
            this_family = label.rsplit(" ", 1)[0]
            if family is not None and this_family != family:
                combo.insertSeparator(combo.count())
            family = this_family
            combo.addItem(label, key)
        combo.insertSeparator(combo.count())
        combo.addItem("Windows default", "windows")
        user = sounds.user_sounds()
        if user:
            combo.insertSeparator(combo.count())
            for key, label in user:
                combo.addItem(f"★ {label}", key)
        combo.insertSeparator(combo.count())
        combo.addItem("Add custom sound…", self._ADD_SOUND)
        index = combo.findData(selected)
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.blockSignals(False)
        self._sound_choice[combo] = combo.currentData()

    def _refresh_sound_combos(self) -> None:
        for combo in self.sound_combos.values():
            self._fill_sound_combo(combo, self._sound_choice.get(combo, "none"))

    def _sound_combo_changed(self, combo: QComboBox) -> None:
        key = combo.currentData()
        if key != self._ADD_SOUND:
            self._sound_choice[combo] = key
            return
        previous = self._sound_choice.get(combo, "none")
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose a sound",
            str(Path.home()),
            "Sound files (*.wav *.mp3 *.wma);;All files (*)",
        )
        new_key = previous
        if path:
            try:
                new_key = sounds.import_sound(path)
            except Exception as exc:
                QMessageBox.warning(self, "Sound not added", str(exc))
        self._sound_choice[combo] = new_key
        self._refresh_sound_combos()
        if new_key != previous:
            self._preview_sound(new_key)

    def _preview_sound(self, key: Optional[str]) -> None:
        if key and key != self._ADD_SOUND:
            sounds.player().play(key, self.volume_row.value())

    def _open_sounds_folder(self) -> None:
        folder = sounds.user_dir(create=True)
        try:
            os.startfile(str(folder))  # type: ignore[attr-defined]
        except Exception as exc:
            QMessageBox.warning(self, "Could not open folder", f"{folder}\n\n{exc}")

    def _build_sound_section(self) -> None:
        card, layout = self._card(
            "Sounds",
            "Pick a sound for each event. To use your own WAV, MP3 or WMA file, choose "
            "“Add custom sound…” at the bottom of any list.",
        )
        self.beep = QCheckBox("Play sounds")
        self.beep.setChecked(self.cfg.ui.beep_on_move)
        layout.addWidget(self.beep)

        self.sound_box = QWidget()
        box = QVBoxLayout(self.sound_box)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        self.volume_row = SliderRow("Volume", 5, 100, self.cfg.ui.sound_volume, "%", 5)
        box.addWidget(self.volume_row)

        self._sound_choice: dict[QComboBox, str] = {}
        self.sound_combos: dict[str, QComboBox] = {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(5)
        for row, (event, (label, _default)) in enumerate(SOUND_EVENTS.items()):
            name = QLabel(label)
            name.setMinimumWidth(150)
            grid.addWidget(name, row, 0)
            combo = QComboBox()
            combo.setFixedHeight(30)
            combo.setMinimumWidth(190)
            combo.setMaxVisibleItems(20)
            self.sound_combos[event] = combo
            self._fill_sound_combo(combo, self.cfg.ui.sounds.get(event, "none"))
            combo.currentIndexChanged.connect(lambda _i, c=combo: self._sound_combo_changed(c))
            grid.addWidget(combo, row, 1)
            preview = make_button("▶", "secondary", 30, "Play this sound")
            preview.setFixedWidth(36)
            preview.clicked.connect(lambda _checked=False, c=combo: self._preview_sound(c.currentData()))
            grid.addWidget(preview, row, 2)
        grid.setColumnStretch(1, 1)
        box.addLayout(grid)

        folder_row = QHBoxLayout()
        hint = QLabel("“Best move ready” plays on your turn only. ★ marks your own sounds.")
        hint.setProperty("role", "small")
        hint.setWordWrap(True)
        folder_row.addWidget(hint, 1)
        open_folder = make_button("Open sounds folder", "secondary", 30)
        open_folder.clicked.connect(self._open_sounds_folder)
        folder_row.addWidget(open_folder)
        box.addLayout(folder_row)
        layout.addWidget(self.sound_box)
        self.sound_box.setEnabled(self.beep.isChecked())
        self.beep.toggled.connect(self.sound_box.setEnabled)

    def _build_app_section(self) -> None:
        card, layout = self._card("Application")
        self.close_tray = QCheckBox("Close to the system tray instead of quitting")
        self.close_tray.setChecked(self.cfg.ui.close_to_tray)
        layout.addWidget(self.close_tray)
        self.check_updates = QCheckBox("Check for updates when DoBetter starts")
        self.check_updates.setChecked(self.cfg.ui.check_updates)
        self.check_updates.setToolTip(
            "Looks for a newer release on GitHub a few seconds after start-up and asks before "
            "installing anything. You can also check from the tray menu."
        )
        layout.addWidget(self.check_updates)
        note = QLabel(f"Settings, learned pieces, logs and debug images are stored in {appdata_dir()}.")
        note.setProperty("role", "small")
        note.setWordWrap(True)
        layout.addWidget(note)

    def _build_hotkey_section(self) -> None:
        card, layout = self._card(
            "Global hotkeys",
            "These work from any window, including your browser. Click a field and press the "
            "combination you want (it needs Ctrl, Alt or Win). Backspace disables a hotkey.",
        )
        self.hotkey_edits: dict[str, QLineEdit] = {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(5)
        for row, (action, name) in enumerate(HOTKEY_LABELS.items()):
            label = QLabel(name)
            label.setMinimumWidth(150)
            grid.addWidget(label, row, 0)
            edit = HotkeyEdit(self.cfg.hotkeys.get(action, ""))
            edit.setFixedHeight(28)
            edit.textChanged.connect(lambda _text: self._validate_hotkeys())
            grid.addWidget(edit, row, 1)
            self.hotkey_edits[action] = edit
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        self.hotkey_error = QLabel("")
        self.hotkey_error.setProperty("role", "small")
        self.hotkey_error.setStyleSheet(f"color: {DANGER};")
        self.hotkey_error.setWordWrap(True)
        self.hotkey_error.hide()
        layout.addWidget(self.hotkey_error)
        self._validate_hotkeys()

    def _build_advanced_section(self) -> None:
        card, layout = self._card(
            "Recognition (advanced)",
            "Fine-tune how strictly squares are matched against the learned piece set. "
            "The defaults work for most boards.",
        )
        self.advanced_card = card
        self.score_row = SliderRow(
            "Match threshold",
            40,
            95,
            int(round(self.cfg.recognition.score_threshold * 100)),
            formatter=lambda v: f"{v / 100:.2f}",
            tooltip="Minimum similarity for a square to count as a known piece. "
            "Higher = fewer wrong pieces but more unknown squares.",
        )
        layout.addWidget(self.score_row)
        self.cluster_row = SliderRow(
            "Grouping threshold",
            800,
            995,
            int(round(self.cfg.recognition.cluster_threshold * 1000)),
            step=5,
            formatter=lambda v: f"{v / 1000:.3f}",
            tooltip="How similar two squares must be to share a group when you label pieces.",
        )
        layout.addWidget(self.cluster_row)
        self.change_row = SliderRow(
            "Change sensitivity",
            0,
            100,
            int(round(self.cfg.capture.pixel_change_threshold * 20)),
            formatter=lambda v: f"{v / 20:.2f}%",
            tooltip="Share of board pixels that must change before the board is re-read. "
            "Raise it if hover effects or clocks trigger needless scans.",
        )
        layout.addWidget(self.change_row)
        self.learn_play = QCheckBox("Learn new piece appearances from confirmed moves")
        self.learn_play.setToolTip(
            "When a scan matches a legal move with high confidence, the moved piece is added to the library."
        )
        self.learn_play.setChecked(self.cfg.recognition.learn_during_play)
        layout.addWidget(self.learn_play)

        library_row = QHBoxLayout()
        self.library_label = QLabel("")
        self.library_label.setProperty("role", "small")
        library_row.addWidget(self.library_label, 1)
        self.clear_library_button = make_button("Clear learned pieces", "danger", 30)
        self.clear_library_button.clicked.connect(self._clear_library)
        library_row.addWidget(self.clear_library_button)
        layout.addLayout(library_row)
        self._update_library_label()

    # ---- engine actions --------------------------------------------------
    def _link_recommendations(self, kind: str, depth_row: SliderRow, time_row: SliderRow, max_depth: int) -> None:
        """Changing the think time marks the depth it usually reaches, and the
        other way round: the depth marks the think time it usually needs.

        Neither mark shows until its partner slider is moved.
        """

        def time_changed(_position: int) -> None:
            try:
                depth = self._speed.recommended_depth(kind, time_row.value(), 1, max_depth)
            except Exception:
                return
            depth_row.setMark(depth)

        def depth_changed(_position: int) -> None:
            try:
                think = self._speed.recommended_time_ms(kind, depth_row.value(), THINK_TIME_STEPS_MS)
            except Exception:
                return
            time_row.setMark(think)

        time_row.slider.valueChanged.connect(time_changed)
        depth_row.slider.valueChanged.connect(depth_changed)

    def _engine_order(self) -> list[str]:
        """The engines that would be tried with what is chosen now."""
        return engine_order(EngineConfig(kind=self.engine_kind.currentData(), priority=self.priority.order()))

    def _engine_changed(self) -> None:
        kind = self.engine_kind.currentData()
        self.engine_help.setText(ENGINE_HELP[kind])
        self.priority.setEnabled(kind != "builtin")
        # The limits here are shared by Stockfish and Lc0. The built-in
        # engine's always apply: it is the last resort of every choice.
        stockfish = self._engine_order() != ["builtin"]
        downloading = self._download is not None
        for widget in self._stockfish_widgets:
            widget.setEnabled(stockfish or (widget is self.download_button and downloading))
        if downloading:
            self.build_choice.setEnabled(False)
        self._refresh_stockfish_status()
        self._refresh_lc0_status()

    def _set_status(self, text: str, colour: str) -> None:
        self.stockfish_status.setText(text)
        self.stockfish_status.setStyleSheet(f"color: {colour};")

    def _chosen_build(self):
        return BUILDS_BY_KEY.get(self.build_choice.currentData(), self._detected_build)

    def _refresh_priority(self) -> None:
        """Say next to each engine whether it can be used."""
        network = self.lc0_network.currentData()
        ready = {
            "stockfish": bool(find_stockfish(self.path_edit.text().strip())),
            "lc0": lc0.lc0_ready(EngineConfig(lc0_network=network)),
            "builtin": True,
        }
        order = self.priority.order()
        for key in ENGINE_ORDER:
            if order.index(key) > order.index("builtin"):
                self.priority.set_status(key, "Not used", TEXT_MUTED)
            else:
                self.priority.set_status(
                    key, "Ready" if ready[key] else "Not installed", ACCENT if ready[key] else TEXT_MUTED
                )

    def _refresh_stockfish_status(self) -> None:
        self._refresh_priority()
        if self._download is not None:
            return
        kind = self.engine_kind.currentData()
        if kind == "builtin":
            self._set_status("Using the self-contained engine; the Stockfish settings are ignored.", TEXT_MUTED)
            return
        hint = self.path_edit.text().strip()
        problem = stockfish_hint_problem(hint)
        found = find_stockfish(hint)
        if problem:
            text = f"{problem} Auto-detected instead: {found}" if found else f"{problem} Another engine will be used."
            colour = DANGER
        elif found:
            text, colour = f"Found: {found}", ACCENT
        else:
            text = (
                "Stockfish not found — click Download…, or choose the Stockfish program. "
                "Until then another engine is used."
            )
            colour = TEXT_MUTED
        build = self._chosen_build()
        if build is not self._detected_build:
            text += (
                f"\nDownload: {build.label} is not the build for this computer "
                f"({self._detected_build.label}), so it may not run here."
            )
            colour = DANGER
        self._set_status(text, colour)

    def _browse_syzygy(self) -> None:
        start = self.syzygy_edit.text().strip().split(os.pathsep)[0] if self.syzygy_edit.text().strip() else ""
        folder = QFileDialog.getExistingDirectory(self, "Choose the Syzygy tablebase folder", start)
        if folder:
            self.syzygy_edit.setText(os.path.normpath(folder))

    def _update_syzygy_label(self) -> None:
        text = self.syzygy_edit.text().strip().strip('"')
        if not text:
            self.syzygy_label.setText("No tablebases: Stockfish searches endgames like any other position.")
            self.syzygy_label.setStyleSheet(f"color: {TEXT_MUTED};")
            return
        if syzygy_folder(text) == "<empty>":
            self.syzygy_label.setText("That folder does not exist.")
            self.syzygy_label.setStyleSheet(f"color: {DANGER};")
            return
        count = tablebase_count(text)
        if count:
            self.syzygy_label.setText(f"{count} tablebase files found.")
            self.syzygy_label.setStyleSheet(f"color: {ACCENT};")
        else:
            self.syzygy_label.setText("No Syzygy files (*.rtbw) in that folder.")
            self.syzygy_label.setStyleSheet(f"color: {DANGER};")

    def _browse_stockfish(self) -> None:
        start = self.path_edit.text().strip()
        wanted = "Executable (*.exe);;All files (*)" if sys.platform == "win32" else "All files (*)"
        path, _ = QFileDialog.getOpenFileName(self, "Choose the Stockfish program", start, wanted)
        if path:
            self.path_edit.setText(path)
            self._probe_timer.stop()
            self._refresh_stockfish_status()

    def _download_clicked(self) -> None:
        if self._download is not None:
            self._download.cancel()
            self.download_button.setEnabled(False)
            self._set_status("Cancelling…", TEXT_MUTED)
            return
        if not self._confirm_download():
            return
        self.progress.show()
        self.progress.setValue(0)
        self._set_status(f"Contacting GitHub ({STOCKFISH_GITHUB_URL})…", TEXT_MUTED)
        # No parent: the worker thread must never outlive its QObject.
        self._download = StockfishDownloader(self._chosen_build())
        self._download.progress.connect(self._download_progress)
        self._download.finished.connect(self._download_finished)
        self._download.failed.connect(self._download_failed)
        self.download_button.setText("Cancel download")
        self._download.start()

    def _confirm_download(self) -> bool:
        """Ask before downloading, showing exactly where the file comes from."""
        build = self._chosen_build()
        mismatch = (
            f"\n\nThis is not the build for this computer ({self._detected_build.label}), "
            "so it may not run here."
            if build is not self._detected_build
            else ""
        )
        return self._ask_download(
            "Download Stockfish?",
            "DoBetter will download the official Stockfish engine from GitHub:<br><br>"
            + _link(STOCKFISH_GITHUB_URL),
            f"Build: {build.label}\nFile: {build.file} (latest release)\n\n"
            "It is saved in DoBetter's settings folder and used instead of the built-in engine."
            f"{mismatch}\n\nDo you want to download it?",
        )

    def _ask_download(self, title: str, text: str, details: str) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(title)
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(text)
        # Rich text here too, where a plain line break is just a space.
        box.setInformativeText(details.replace("\n", "<br>"))
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        for label in box.findChildren(QLabel):
            label.setOpenExternalLinks(True)
        download = box.addButton("Download", QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(download)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is download

    def _download_progress(self, value: int, text: str) -> None:
        self.progress.setValue(value)
        self._set_status(text, TEXT_MUTED)

    def _download_done(self) -> None:
        self._download = None
        self.progress.hide()
        self.download_button.setText("Download…")
        self._engine_changed()

    def _download_finished(self, path: str) -> None:
        self._download_done()
        self.path_edit.setText(path)
        self._probe_timer.stop()
        self._set_status(f"Stockfish ready: {path}", ACCENT)

    def _download_failed(self, message: str) -> None:
        self._download_done()
        if message.lower().startswith("download cancelled"):
            self._set_status("Download cancelled.", TEXT_MUTED)
        else:
            self._set_status(f"Download failed: {message}", DANGER)

    # ---- Lc0 and Maia ----------------------------------------------------
    def _add_lc0_row(self, layout: QVBoxLayout, kind: str, label: str, choice: QComboBox) -> None:
        row = QHBoxLayout()
        row.addWidget(QLabel(label))
        choice.setFixedHeight(30)
        choice.currentIndexChanged.connect(lambda _i: self._engine_changed())
        row.addWidget(choice, 1)
        button = make_button("Download…", "secondary", 30)
        button.clicked.connect(lambda: self._lc0_clicked(kind))
        row.addWidget(button)
        layout.addLayout(row)
        status = QLabel("")
        status.setProperty("role", "small")
        status.setWordWrap(True)
        layout.addWidget(status)
        progress = QProgressBar()
        progress.setRange(0, 100)
        progress.setFixedHeight(8)
        progress.hide()
        layout.addWidget(progress)
        self._lc0_parts[kind] = (button, status, progress)

    def _lc0_items(self, kind: str) -> list[lc0.Item]:
        """The networks to install: the chosen one for Lc0, all of Maia's
        (they are small, so another rating is there at once)."""
        if kind == "maia":
            return list(lc0.MAIA.values())
        return [lc0.NETWORKS[self.lc0_network.currentData()]]

    def _set_lc0_status(self, kind: str, text: str, colour: str) -> None:
        status = self._lc0_parts[kind][1]
        status.setText(text)
        status.setStyleSheet(f"color: {colour};")

    def _refresh_lc0_status(self) -> None:
        for kind, (button, _status, _progress) in self._lc0_parts.items():
            if self._lc0_download is not None:
                # One download at a time: both would fetch the same program.
                button.setEnabled(kind == self._lc0_kind)
                if kind == self._lc0_kind:
                    continue
            else:
                button.setEnabled(True)
            missing = lc0.missing(self._lc0_items(kind))
            button.setVisible(bool(missing))
            if not lc0.program_downloadable() and not lc0.find_lc0():
                self._set_lc0_status(
                    kind, "Lc0 was not found. Install it with your package manager first.", TEXT_MUTED
                )
            elif missing:
                size = _megabytes(sum(item.size for item in missing))
                self._set_lc0_status(kind, f"Not installed. The download is {size}.", TEXT_MUTED)
            else:
                self._set_lc0_status(
                    kind,
                    "Ready. Runs on the processor and needs very little of it."
                    if kind == "maia"
                    else "Ready. Runs on your graphics card.",
                    ACCENT,
                )

    def _lc0_clicked(self, kind: str) -> None:
        button, _status, progress = self._lc0_parts[kind]
        if self._lc0_download is not None:
            self._lc0_download.cancel()
            button.setEnabled(False)
            self._set_lc0_status(kind, "Cancelling…", TEXT_MUTED)
            return
        items = lc0.missing(self._lc0_items(kind))
        if not items or not self._confirm_lc0(kind, items):
            return
        self._lc0_kind = kind
        # No parent: the worker thread must never outlive its QObject.
        self._lc0_download = Lc0Downloader(items)
        self._lc0_download.progress.connect(self._lc0_progress)
        self._lc0_download.finished.connect(self._lc0_finished)
        self._lc0_download.failed.connect(self._lc0_failed)
        progress.setValue(0)
        progress.show()
        button.setText("Cancel download")
        self._set_lc0_status(kind, "Connecting…", TEXT_MUTED)
        self._refresh_lc0_status()
        self._lc0_choices(False)
        self._lc0_download.start()

    def _lc0_choices(self, enabled: bool) -> None:
        # Another network now would not be the one being downloaded.
        self.lc0_network.setEnabled(enabled)

    def _confirm_lc0(self, kind: str, items: list[lc0.Item]) -> bool:
        def line(name: str, size: int, page: str) -> str:
            return f"{name}, {_megabytes(size)}, from<br>{_link(page)}"

        lines = []
        networks = [item for item in items if item is not lc0.PROGRAM]
        if lc0.PROGRAM in items:
            lines.append(line(f"Lc0 {lc0.VERSION}", lc0.PROGRAM.size, lc0.PROGRAM_PAGE))
        if networks:
            size = sum(item.size for item in networks)
            if kind == "maia":
                lines.append(line(f"Maia's networks ({len(networks)} files)", size, lc0.MAIA_PAGE))
            else:
                lines.append(line(f"Lc0's {networks[0].label}", size, lc0.NETWORKS_PAGE))
        name = "Maia" if kind == "maia" else "Lc0"
        names = [item.file for item in items]
        if len(networks) > 2:
            names = [n for n in names if n == lc0.PROGRAM.file] + [f"{networks[0].file} to {networks[-1].file}"]
        files = "\n".join(names)
        return self._ask_download(
            f"Download {name}?",
            f"DoBetter will download:<br><br>{'<br><br>'.join(lines)}",
            f"Files:\n{files}\n\nThey are saved in DoBetter's settings folder. Do you want to download them?",
        )

    def _lc0_progress(self, value: int, text: str) -> None:
        self._lc0_parts[self._lc0_kind][2].setValue(value)
        self._set_lc0_status(self._lc0_kind, text, TEXT_MUTED)

    def _lc0_finished(self) -> None:
        button, _status, progress = self._lc0_parts[self._lc0_kind]
        self._lc0_download = None
        progress.hide()
        button.setText("Download…")
        self._lc0_choices(True)
        self._engine_changed()

    def _lc0_failed(self, message: str) -> None:
        kind = self._lc0_kind
        self._lc0_finished()
        if message.lower().startswith("download cancelled"):
            self._set_lc0_status(kind, "Download cancelled.", TEXT_MUTED)
        else:
            self._set_lc0_status(kind, f"Download failed: {message}", DANGER)

    def done(self, result: int) -> None:
        # Closing the dialog (Save, Cancel, Esc or the title bar) stops a download.
        if self._download is not None:
            self._download.cancel()
            try:
                self._download.progress.disconnect(self._download_progress)
                self._download.finished.disconnect(self._download_finished)
                self._download.failed.disconnect(self._download_failed)
            except (RuntimeError, TypeError):
                pass
            self._download = None
        if self._lc0_download is not None:
            self._lc0_download.cancel()
            try:
                self._lc0_download.progress.disconnect(self._lc0_progress)
                self._lc0_download.finished.disconnect(self._lc0_finished)
                self._lc0_download.failed.disconnect(self._lc0_failed)
            except (RuntimeError, TypeError):
                pass
            self._lc0_download = None
        self._probe_timer.stop()
        super().done(result)

    # ---- other actions ---------------------------------------------------
    _COLOUR_NAMES = ("Best move", "2nd best", "3rd best")

    def _pick_colour(self, index: int = 0) -> None:
        colour = QColorDialog.getColor(
            QColor(self._colours[index]), self, f"{self._COLOUR_NAMES[index]} arrow colour"
        )
        if colour.isValid():
            self._colours[index] = colour.name()
            self._update_colour_button()

    def _set_candidates(self, value: int) -> None:
        index = self.candidates.findData(int(value))
        if index < 0:
            index = self.candidates.findData(min(MAX_CANDIDATES, max(2, int(value)))) if value else 0
        self.candidates.setCurrentIndex(max(0, index))

    def _candidates_changed(self, _index: int = 0) -> None:
        on = bool(self.candidates.currentData())
        self.candidate_colour_button.setEnabled(on)
        self.keep_candidates.setEnabled(on)

    def _pick_candidate_colour(self) -> None:
        colour = QColorDialog.getColor(QColor(self._candidate_colour), self, "Candidate arrow colour")
        if colour.isValid():
            self._candidate_colour = colour.name()
            self._update_candidate_colour_button()

    def _pick_outline_colour(self) -> None:
        colour = QColorDialog.getColor(QColor(self._outline_colour), self, "Board outline colour")
        if colour.isValid():
            self._outline_colour = colour.name()
            self._update_outline_colour_button()

    def _update_outline_colour_button(self) -> None:
        colour = self._outline_colour
        self.outline_colour_button.setText("Outline")
        self.outline_colour_button.setToolTip(f"Board outline: {colour.upper()}")
        text = "#1E1D1B" if QColor(colour).lightness() > 110 else "#FFFFFF"
        self.outline_colour_button.setStyleSheet(
            f"background: {colour}; color: {text}; font-weight: 700; border: none; border-radius: 6px;"
        )

    def _update_candidate_colour_button(self) -> None:
        colour = self._candidate_colour
        self.candidate_colour_button.setText("Colour")
        self.candidate_colour_button.setToolTip(f"Candidate arrows: {colour.upper()}")
        text = "#1E1D1B" if QColor(colour).lightness() > 110 else "#FFFFFF"
        self.candidate_colour_button.setStyleSheet(
            f"QPushButton {{ background: {colour}; color: {text}; font-weight: 700; border: none; border-radius: 6px; }}"
            f" QPushButton:disabled {{ background: #3A3936; color: #8A8984; }}"
        )

    def _update_colour_button(self) -> None:
        self._colour = self._colours[0]
        for button, name, colour in zip(self.colour_buttons, ("Best", "2nd", "3rd"), self._colours):
            button.setText(name)
            button.setToolTip(f"{name} arrow: {colour.upper()}")
            text = "#1E1D1B" if QColor(colour).lightness() > 110 else "#FFFFFF"
            button.setStyleSheet(
                f"background: {colour}; color: {text}; font-weight: 700; border: none; border-radius: 6px;"
            )

    def _update_library_label(self) -> None:
        if self.clear_library_requested:
            self.library_label.setText("Learned pieces will be cleared when you save.")
            self.clear_library_button.setEnabled(False)
        elif self._library_size:
            self.library_label.setText(f"{self._library_size} learned piece samples.")
            self.clear_library_button.setEnabled(True)
        else:
            self.library_label.setText("No learned pieces yet — the bundled recogniser is used.")
            self.clear_library_button.setEnabled(False)

    def _update_openings_label(self) -> None:
        try:
            count = len(self._openings)
        except Exception:
            count = 0
        if self.clear_openings_requested:
            self.openings_label.setText("Remembered openings will be forgotten when you save.")
            self.clear_openings_button.setEnabled(False)
        elif count:
            noun = "position" if count == 1 else "positions"
            self.openings_label.setText(f"{count:,} opening {noun} remembered.")
            self.clear_openings_button.setEnabled(True)
        else:
            self.openings_label.setText("No opening positions remembered yet.")
            self.clear_openings_button.setEnabled(False)

    def _clear_openings(self) -> None:
        answer = QMessageBox.question(
            self,
            "Forget openings",
            "Forget every remembered opening position? Stockfish will search them again "
            "the next time they come up.\n\nThis happens when you save.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.clear_openings_requested = True
            self._update_openings_label()

    def _clear_library(self) -> None:
        answer = QMessageBox.question(
            self,
            "Clear learned pieces",
            "Forget every learned piece appearance? DoBetter will fall back to automatic "
            "detection and re-learn your board on the next scan.\n\nThis happens when you save.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.clear_library_requested = True
            self._update_library_label()

    def _hotkey_problems(self) -> tuple[dict[str, str], dict[str, str]]:
        """Return ({action: normalised}, {action: error})."""
        normalised: dict[str, str] = {}
        errors: dict[str, str] = {}
        seen: dict[str, str] = {}
        for action, edit in self.hotkey_edits.items():
            text = edit.text().strip()
            try:
                value = normalise_hotkey(text)
            except ValueError as exc:
                errors[action] = str(exc)
                continue
            normalised[action] = value
            if value:
                other = seen.get(value.lower())
                if other is not None:
                    errors[action] = f"{value} is also used for {HOTKEY_LABELS[other]}."
                    continue
                seen[value.lower()] = action
                # The app's own hotkeys are switched off while Settings is
                # open, so a combination that cannot be registered now is
                # owned by another program and would never fire.
                if not hotkey_available(value):
                    errors[action] = f"{value} is already used by another program. Pick another combination."
        return normalised, errors

    def _validate_hotkeys(self) -> bool:
        _normalised, errors = self._hotkey_problems()
        for action, edit in self.hotkey_edits.items():
            bad = action in errors
            if edit.property("error") != bad:
                edit.setProperty("error", bad)
                refresh(edit)
            edit.setToolTip(errors.get(action, ""))
        if errors:
            action, message = next(iter(errors.items()))
            self.hotkey_error.setText(f"{HOTKEY_LABELS[action]}: {message}")
            self.hotkey_error.show()
        else:
            self.hotkey_error.hide()
        return not errors

    def _reset_defaults(self) -> None:
        defaults = Config()
        self.engine_kind.setCurrentIndex(max(0, self.engine_kind.findData(defaults.engine.kind)))
        self.priority.set_order(defaults.engine.priority)
        self.lc0_network.setCurrentIndex(self.lc0_network.findData(defaults.engine.lc0_network))
        self.maia_rating.setCurrentIndex(self.maia_rating.findData(defaults.engine.maia_rating))
        self.path_edit.setText("")
        self.depth_row.setValue(defaults.engine.depth)
        self.time_row.setValue(defaults.engine.movetime_ms)
        self.threads.setValue(defaults.engine.threads)
        self.hash_mb.setValue(defaults.engine.hash_mb)
        self.multipv.setCurrentIndex(0)
        self.ponder.setChecked(defaults.engine.ponder)
        self.opening_cache.setChecked(defaults.engine.opening_cache)
        self.avoid_repetition.setChecked(defaults.engine.avoid_repetition)
        self.syzygy_edit.setText(defaults.engine.syzygy_path)
        self.power_saver.setChecked(defaults.engine.power_saver)
        self.builtin_depth_row.setValue(defaults.engine.builtin_depth)
        self.builtin_time_row.setValue(defaults.engine.builtin_movetime_ms)
        self.interval_row.setValue(defaults.capture.interval_ms)
        self.settle_row.setValue(defaults.capture.settle_ms)
        self.auto_follow.setChecked(defaults.capture.auto_follow)
        self.follow_window.setChecked(defaults.capture.follow_window)
        self._colours = [defaults.overlay.color, defaults.overlay.color_2, defaults.overlay.color_3]
        self._update_colour_button()
        self.animate.setChecked(defaults.overlay.animate)
        self.width_row.setValue(defaults.overlay.width)
        self.opacity_row.setValue(int(round(defaults.overlay.opacity * 100)))
        self.arrows.setCurrentIndex(defaults.overlay.arrows - 1)
        self._set_candidates(defaults.overlay.candidates)
        self._candidate_colour = defaults.overlay.color_candidates
        self._update_candidate_colour_button()
        self.keep_candidates.setChecked(defaults.overlay.keep_candidates)
        self.outline_board.setChecked(defaults.overlay.outline_board)
        self._outline_colour = defaults.overlay.color_outline
        self._update_outline_colour_button()
        self.show_hud.setChecked(defaults.overlay.show_hud)
        self.eval_bar.setChecked(defaults.overlay.eval_bar)
        self.show_opening.setChecked(defaults.overlay.show_opening)
        self.hint_mode.setCurrentIndex(max(0, self.hint_mode.findData(defaults.overlay.hint_mode)))
        self.hint_score.setChecked(defaults.overlay.hint_score)
        self.move_feedback.setCurrentIndex(max(0, self.move_feedback.findData(defaults.overlay.move_feedback)))
        self.only_my_turn.setChecked(defaults.overlay.only_my_turn)
        self.show_opponent.setChecked(defaults.overlay.show_opponent_best)
        self.show_maia.setChecked(defaults.overlay.show_maia)
        self.show_coords.setChecked(defaults.overlay.show_coordinates)
        self.show_buttons.setChecked(defaults.overlay.show_buttons)
        self.beep.setChecked(defaults.ui.beep_on_move)
        self.volume_row.setValue(defaults.ui.sound_volume)
        for event, combo in self.sound_combos.items():
            self._fill_sound_combo(combo, defaults.ui.sounds.get(event, "none"))
        self.close_tray.setChecked(defaults.ui.close_to_tray)
        self.check_updates.setChecked(defaults.ui.check_updates)
        self.score_row.setValue(int(round(defaults.recognition.score_threshold * 100)))
        self.cluster_row.setValue(int(round(defaults.recognition.cluster_threshold * 1000)))
        self.change_row.setValue(int(round(defaults.capture.pixel_change_threshold * 20)))
        self.learn_play.setChecked(defaults.recognition.learn_during_play)
        for action, value in defaults.hotkeys.items():
            if action in self.hotkey_edits:
                self.hotkey_edits[action].setText(value)
        self._engine_changed()

    def _save(self) -> None:
        normalised, errors = self._hotkey_problems()
        if errors:
            self._validate_hotkeys()
            action, message = next(iter(errors.items()))
            QMessageBox.warning(self, "Invalid hotkey", f"{HOTKEY_LABELS[action]}: {message}")
            self.hotkey_edits[action].setFocus()
            self.hotkey_edits[action].selectAll()
            return
        for action, value in normalised.items():
            self.cfg.hotkeys[action] = value
        e = self.cfg.engine
        e.kind = self.engine_kind.currentData()
        e.priority = self.priority.order()
        e.lc0_network = self.lc0_network.currentData()
        e.maia_rating = self.maia_rating.currentData()
        e.stockfish_path = self.path_edit.text().strip().strip('"')
        e.depth = self.depth_row.value()
        e.movetime_ms = self.time_row.value()
        e.threads = self.threads.value()
        e.hash_mb = self.hash_mb.value()
        e.multipv = self.multipv.currentData()
        e.ponder = self.ponder.isChecked()
        e.opening_cache = self.opening_cache.isChecked()
        e.avoid_repetition = self.avoid_repetition.isChecked()
        e.syzygy_path = self.syzygy_edit.text().strip().strip('"')
        e.power_saver = self.power_saver.isChecked()
        e.builtin_depth = self.builtin_depth_row.value()
        e.builtin_movetime_ms = self.builtin_time_row.value()
        c = self.cfg.capture
        c.interval_ms = self.interval_row.value()
        c.settle_ms = self.settle_row.value()
        c.auto_follow = self.auto_follow.isChecked()
        c.follow_window = self.follow_window.isChecked()
        c.pixel_change_threshold = self.change_row.value() / 20.0
        o = self.cfg.overlay
        o.width = self.width_row.value()
        o.color, o.color_2, o.color_3 = self._colours
        o.animate = self.animate.isChecked()
        o.opacity = self.opacity_row.value() / 100.0
        o.arrows = int(self.arrows.currentData())
        o.candidates = int(self.candidates.currentData())
        o.color_candidates = self._candidate_colour
        o.keep_candidates = self.keep_candidates.isChecked()
        o.outline_board = self.outline_board.isChecked()
        o.color_outline = self._outline_colour
        o.show_hud = self.show_hud.isChecked()
        o.eval_bar = self.eval_bar.isChecked()
        o.show_opening = self.show_opening.isChecked()
        o.hint_mode = str(self.hint_mode.currentData())
        o.hint_score = self.hint_score.isChecked()
        o.move_feedback = str(self.move_feedback.currentData())
        o.only_my_turn = self.only_my_turn.isChecked()
        o.show_opponent_best = self.show_opponent.isChecked()
        o.show_maia = self.show_maia.isChecked()
        o.show_coordinates = self.show_coords.isChecked()
        o.show_buttons = self.show_buttons.isChecked()
        r = self.cfg.recognition
        r.score_threshold = self.score_row.value() / 100.0
        r.cluster_threshold = self.cluster_row.value() / 1000.0
        r.learn_during_play = self.learn_play.isChecked()
        u = self.cfg.ui
        u.beep_on_move = self.beep.isChecked()
        u.sound_volume = self.volume_row.value()
        u.sounds = {
            event: self._sound_choice.get(combo, u.sounds.get(event, "none"))
            for event, combo in self.sound_combos.items()
        }
        u.close_to_tray = self.close_tray.isChecked()
        u.check_updates = self.check_updates.isChecked()
        u.show_advanced = self.show_advanced.isChecked()
        self.accept()
