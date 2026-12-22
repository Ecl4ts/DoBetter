from __future__ import annotations

from typing import Optional

import chess
import numpy as np
from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .board_locator import BOARD_PIXELS, canonical_board, detect_board, refine_board_rect, warp_board
from .capture import ScreenCapture
from .coordinates import read_coordinates
from .config import Config, DEFAULT_HOTKEYS
from .theme import ACCENT, DANGER, TEXT_MUTED, make_button, refresh
from .vision import (
    CellClassification,
    CellFeature,
    Classification,
    ExtractedBoard,
    GLYPHS,
    PIECE_LABELS,
    PIECE_NAMES,
    TemplateLibrary,
    cluster_occupied,
    extract_board,
    square_for_index,
    start_position_labels,
)
from .winutil import physical_screen_rect, set_overlay_styles


def numpy_to_qimage(rgb: np.ndarray) -> QImage:
    rgb = np.ascontiguousarray(rgb[:, :, :3])
    h, w = rgb.shape[:2]
    return QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()


def numpy_to_pixmap(rgb: np.ndarray, size: int = 96) -> QPixmap:
    image = numpy_to_qimage(rgb)
    pix = QPixmap.fromImage(image)
    if size and (pix.width() != size or pix.height() != size):
        pix = pix.scaled(size, size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return pix


class RegionSelector(QDialog):
    """Full-screen snipping tool for selecting the board rectangle."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        self._screen = screen
        self._physical = physical_screen_rect(screen)
        self.setGeometry(screen.geometry())
        self._image_rgb = ScreenCapture().grab(self._physical)
        self._qimage = numpy_to_qimage(self._image_rgb)
        self._start: Optional[QPoint] = None
        self._current: Optional[QPoint] = None
        self._dragging = False
        self.selected_rect: Optional[tuple[int, int, int, int]] = None
        self.screen_image: Optional[np.ndarray] = None
        self.screen_origin = (self._physical[0], self._physical[1])

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.raise_()
        self.activateWindow()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.reject()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = event.position().toPoint()
            self._current = self._start
            self._dragging = True
            self.update()

    def mouseMoveEvent(self, event) -> None:
        self._current = event.position().toPoint()
        if self._dragging:
            self.update()
        elif self._start is None:
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._start is None:
            return
        self._current = event.position().toPoint()
        self._dragging = False
        rect = self._selection_logical()
        if rect.width() < 30 or rect.height() < 30:
            self._start = None
            self.update()
            return
        self.selected_rect = self._to_physical(rect)
        self.screen_image = self._image_rgb
        self.accept()

    def _selection_logical(self) -> QRect:
        if self._start is None or self._current is None:
            return QRect()
        return QRect(self._start, self._current).normalized()

    def _to_physical(self, rect: QRect) -> tuple[int, int, int, int]:
        widget_w = max(1, self.width())
        widget_h = max(1, self.height())
        px, py, pw, ph = self._physical
        x = px + int(round(rect.x() * pw / widget_w))
        y = py + int(round(rect.y() * ph / widget_h))
        w = int(round(rect.width() * pw / widget_w))
        h = int(round(rect.height() * ph / widget_h))
        return (x, y, w, h)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor(15, 14, 13))
        painter.setOpacity(0.32)
        painter.drawImage(self.rect(), self._qimage)
        painter.setOpacity(1.0)

        rect = self._selection_logical()
        if rect.width() > 0 and rect.height() > 0:
            painter.save()
            painter.setClipRect(rect)
            painter.drawImage(self.rect(), self._qimage)
            painter.restore()
            painter.setPen(QPen(QColor(ACCENT), 2))
            painter.drawRect(rect.adjusted(0, 0, -1, -1))
            phys = self._to_physical(rect)
            badge = QRect(rect.left(), max(8, rect.top() - 30), 150, 22)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(43, 41, 38, 240))
            painter.drawRoundedRect(badge, 4, 4)
            painter.setPen(QColor(255, 255, 255))
            font = painter.font()
            font.setFamily("Segoe UI")
            font.setPointSize(9)
            painter.setFont(font)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, f"{phys[2]} × {phys[3]} px")

        # Instructions
        bar = QRect(self.width() // 2 - 250, 18, 500, 46)
        painter.setPen(QPen(QColor(74, 71, 66), 1))
        painter.setBrush(QColor(43, 41, 38, 245))
        painter.drawRoundedRect(bar, 6, 6)
        painter.setPen(QColor(255, 255, 255))
        font = painter.font()
        font.setFamily("Segoe UI")
        font.setPointSize(11)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(
            bar.adjusted(12, 6, -12, -22),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "Select your chess board",
        )
        font.setBold(False)
        font.setPointSize(9)
        painter.setFont(font)
        painter.setPen(QColor(140, 138, 134))
        painter.drawText(
            bar.adjusted(12, 22, -12, -4),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "Drag around the 8×8 playing area.  Esc cancels.",
        )
        painter.end()


class BoardSetupDialog(QDialog):
    def __init__(
        self,
        parent: QWidget,
        cfg: Config,
        screen_image: np.ndarray,
        screen_origin: tuple[int, int],
        initial_rect: Optional[list[int]] = None,
    ) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.screen_image = screen_image
        self.origin = screen_origin
        self.setWindowTitle("Board setup")
        self.setModal(True)
        self.resize(820, 700)
        self.result_rect: Optional[list[int]] = None
        self.result_flipped: bool = cfg.board.flipped
        self.result_user_color: str = cfg.board.user_color
        # What the board's coordinate labels showed at the bottom when saved
        # (True = White, None = unreadable).
        self.result_coordinates: Optional[bool] = None
        self.result_turn: chess.Color = (
            chess.WHITE if cfg.board.side_to_move == "white" else chess.BLACK
        )
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(110)
        self._preview_timer.timeout.connect(self._refresh_preview)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("Board setup")
        title.setProperty("role", "title")
        layout.addWidget(title)
        subtitle = QLabel(
            "Frame the 8×8 playing area. The preview should show all eight ranks and files with no browser chrome."
        )
        subtitle.setProperty("role", "muted")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)

        content = QHBoxLayout()
        content.setSpacing(14)
        layout.addLayout(content, 1)

        self.preview = QWidget()
        from .widgets import BoardPreview

        self.board_preview = BoardPreview()
        self.board_preview.setMinimumSize(380, 380)
        self.board_preview.set_show_coords(True)
        preview_layout = QVBoxLayout(self.preview)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.addWidget(self.board_preview)
        content.addWidget(self.preview, 1)

        form = QVBoxLayout()
        form.setSpacing(8)
        content.addLayout(form, 0)

        form.addWidget(self._micro("BOARD RECTANGLE (PHYSICAL PIXELS)"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self._spins: dict[str, QSpinBox] = {}
        labels = (("x", "X"), ("y", "Y"), ("w", "Width"), ("h", "Height"))
        for i, (key, text) in enumerate(labels):
            row, col = divmod(i, 2)
            grid.addWidget(QLabel(text), row * 2, col)
            spin = QSpinBox()
            spin.setRange(-20000, 20000)
            spin.setFixedHeight(30)
            if key in ("w", "h"):
                spin.setRange(80, 5000)
                spin.setValue(600)
            self._spins[key] = spin
            grid.addWidget(spin, row * 2 + 1, col)
            spin.valueChanged.connect(self._schedule_preview)
        form.addLayout(grid)

        auto = make_button("Detect board automatically", "secondary", 30)
        auto.clicked.connect(self._auto_detect)
        form.addWidget(auto)

        form.addSpacing(4)
        form.addWidget(self._micro("YOU PLAY"))
        self._user_group = QButtonGroup(self)
        user_row = QHBoxLayout()
        for colour in ("White", "Black"):
            button = make_button(colour, "toggle", 32, checkable=True)
            button.setChecked(cfg.board.user_color.lower() == colour.lower())
            self._user_group.addButton(button)
            user_row.addWidget(button)
            if colour == "White":
                self._white_user = button
            else:
                self._black_user = button
        form.addLayout(user_row)

        form.addWidget(self._micro("PIECES AT THE BOTTOM"))
        self._flip_group = QButtonGroup(self)
        flip_row = QHBoxLayout()
        self._white_bottom = make_button("White", "toggle", 32, checkable=True)
        self._black_bottom = make_button("Black", "toggle", 32, checkable=True)
        self._white_bottom.setChecked(not cfg.board.flipped)
        self._black_bottom.setChecked(cfg.board.flipped)
        self._flip_group.addButton(self._white_bottom)
        self._flip_group.addButton(self._black_bottom)
        flip_row.addWidget(self._white_bottom)
        flip_row.addWidget(self._black_bottom)
        form.addLayout(flip_row)

        form.addWidget(self._micro("SIDE TO MOVE"))
        self._turn_group = QButtonGroup(self)
        turn_row = QHBoxLayout()
        self._turn_white = make_button("White", "toggle", 32, checkable=True)
        self._turn_black = make_button("Black", "toggle", 32, checkable=True)
        self._turn_white.setChecked(cfg.board.side_to_move == "white")
        self._turn_black.setChecked(cfg.board.side_to_move == "black")
        self._turn_group.addButton(self._turn_white)
        self._turn_group.addButton(self._turn_black)
        turn_row.addWidget(self._turn_white)
        turn_row.addWidget(self._turn_black)
        form.addLayout(turn_row)

        self._white_user.clicked.connect(lambda: self._white_bottom.setChecked(True))
        self._black_user.clicked.connect(lambda: self._black_bottom.setChecked(True))

        note = QLabel(
            "Tip: for the best recognition, save this while a fresh game is showing — all 12 piece types will be learned."
        )
        note.setProperty("role", "small")
        note.setWordWrap(True)
        form.addSpacing(4)
        form.addWidget(note)
        form.addStretch(1)

        self.status = QLabel("")
        self.status.setProperty("role", "danger")
        self.status.setWordWrap(True)
        form.addWidget(self.status)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = make_button("Cancel", "secondary", 32)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        save = make_button("Save board", "primary", 44)
        save.clicked.connect(self._save)
        buttons.addWidget(save)
        layout.addLayout(buttons)

        if initial_rect:
            rect = [int(v) for v in initial_rect]
        else:
            detection = detect_board(screen_image)
            if detection:
                ox, oy = self.origin
                x, y, w, h = detection.rect
                rect = self._snap([x + ox, y + oy, w, h])
            else:
                rect = self._default_rect()
        self._set_rect(rect)
        self._guess_bottom()
        self._refresh_preview()

    @staticmethod
    def _micro(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setProperty("role", "micro")
        return lbl

    def _snap(self, rect: list[int]) -> list[int]:
        """Align an absolute rectangle with the board's square grid."""
        ox, oy = self.origin
        try:
            refined = refine_board_rect(self.screen_image, (rect[0] - ox, rect[1] - oy, rect[2], rect[3]))
        except Exception:
            refined = None
        if refined is None:
            return list(rect)
        return [refined[0] + ox, refined[1] + oy, refined[2], refined[3]]

    def _read_bottom(self, rect: list[int]) -> Optional[bool]:
        """The colour the board's coordinate labels show at the bottom inside
        ``rect`` (True = White), None when there are none to read."""
        x, y, w, h = rect
        ox, oy = self.origin
        sh, sw = self.screen_image.shape[:2]
        lx, ly = x - ox, y - oy
        if lx < 0 or ly < 0 or lx + w > sw or ly + h > sh or w < 8 or h < 8:
            return None
        try:
            return read_coordinates(self.screen_image[ly : ly + h, lx : lx + w])
        except Exception:
            return None

    def _guess_bottom(self) -> None:
        """Pick the colour at the bottom (and so the player's colour) from the
        board's coordinate labels, when it has readable ones."""
        white_bottom = self._read_bottom(self._snap(self._rect()))
        if white_bottom is None:
            return
        (self._white_bottom if white_bottom else self._black_bottom).setChecked(True)
        (self._white_user if white_bottom else self._black_user).setChecked(True)

    def _default_rect(self) -> list[int]:
        x, y = self.origin
        h, w = self.screen_image.shape[:2]
        side = min(w, h) // 2
        return [x + (w - side) // 2, y + (h - side) // 2, side, side]

    def _set_rect(self, rect: list[int]) -> None:
        values = {
            "x": rect[0],
            "y": rect[1],
            "w": rect[2],
            "h": rect[3],
        }
        for key, value in values.items():
            self._spins[key].blockSignals(True)
            self._spins[key].setValue(int(value))
            self._spins[key].blockSignals(False)
        self._schedule_preview()

    def _rect(self) -> list[int]:
        return [
            self._spins["x"].value(),
            self._spins["y"].value(),
            self._spins["w"].value(),
            self._spins["h"].value(),
        ]

    def _local_rect(self) -> Optional[list[int]]:
        x, y, w, h = self._rect()
        ox, oy = self.origin
        sh, sw = self.screen_image.shape[:2]
        lx, ly = x - ox, y - oy
        if lx < 0 or ly < 0 or lx + w > sw or ly + h > sh:
            return None
        return [lx, ly, w, h]

    def _schedule_preview(self) -> None:
        self._preview_timer.start()

    def _refresh_preview(self) -> None:
        local = self._local_rect()
        if local is None:
            self.board_preview.set_image(None)
            self.status.setProperty("role", "danger")
            refresh(self.status)
            self.status.setText("The rectangle must stay inside the captured screen.")
            return
        self.status.setText("")
        flipped = self._black_bottom.isChecked()
        warped = warp_board(self.screen_image, local)
        warped = canonical_board(warped, flipped)
        self.board_preview.set_image(warped)

    def _auto_detect(self) -> None:
        detection = detect_board(self.screen_image)
        if detection is None:
            self.status.setProperty("role", "danger")
            refresh(self.status)
            self.status.setText("No board found automatically. Drag a selection instead.")
            return
        x, y, w, h = detection.rect
        ox, oy = self.origin
        self._set_rect(self._snap([x + ox, y + oy, w, h]))
        self._guess_bottom()
        self.status.setProperty("role", "muted")
        refresh(self.status)
        self.status.setText(f"Board found (score {detection.score:.1f}). Fine-tune the edges if needed.")
        self._refresh_preview()

    def _save(self) -> None:
        local = self._local_rect()
        if local is None:
            self.status.setProperty("role", "danger")
            refresh(self.status)
            self.status.setText("The rectangle is outside the screen capture.")
            return
        # Snap a dragged selection onto the grid so every square is cropped
        # exactly; a selection a few pixels off would bleed into neighbours.
        self.result_rect = self._snap(self._rect())
        self.result_flipped = self._black_bottom.isChecked()
        self.result_user_color = "white" if self._white_user.isChecked() else "black"
        self.result_coordinates = self._read_bottom(self.result_rect)
        self.result_turn = chess.WHITE if self._turn_white.isChecked() else chess.BLACK
        self.accept()


class PieceLabelDialog(QDialog):
    """Label visually grouped piece samples so the theme is learned once."""

    def __init__(
        self,
        parent: QWidget,
        cfg: Config,
        image: np.ndarray,
        extracted: ExtractedBoard,
        library: TemplateLibrary,
        mode: str = "replace",
        turn: chess.Color = chess.WHITE,
        initial_labels: Optional[list[Optional[str]]] = None,
        title: str = "Learn the piece set",
    ) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.image = image
        self.extracted = extracted
        self.library = library
        self.mode = mode
        self.result_turn = turn
        self.result_labels: list[Optional[str]] = []
        self.setWindowTitle("Piece recognition")
        self.setModal(True)
        self.resize(860, 760)
        self.setMinimumSize(740, 600)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        heading = QLabel(title)
        heading.setProperty("role", "title")
        layout.addWidget(heading)
        subtitle = QLabel(
            "The board was grouped into identical-looking squares. Assign the piece shown by each group, then save. "
            "This one-time step teaches any piece theme."
        )
        subtitle.setProperty("role", "muted")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)

        top = QHBoxLayout()
        top.addWidget(self._preview_tile(image), 0, Qt.AlignmentFlag.AlignTop)
        info = QVBoxLayout()
        info.setSpacing(4)
        self.summary = QLabel("")
        self.summary.setProperty("role", "small")
        self.summary.setWordWrap(True)
        info.addWidget(self.summary)
        legend = QLabel(
            "If one group mixes two pieces, choose the dominant one and use “Fix recognition” afterwards. "
            "Unknown pieces are marked in red and stop analysis until they are fixed."
        )
        legend.setProperty("role", "small")
        legend.setWordWrap(True)
        info.addWidget(legend)
        info.addStretch(1)
        top.addLayout(info, 1)
        layout.addLayout(top)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background: #3A3733;")
        layout.addWidget(line)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        self._cards_layout = QVBoxLayout(container)
        self._cards_layout.setContentsMargins(0, 0, 4, 0)
        self._cards_layout.setSpacing(8)
        scroll.setWidget(container)
        layout.addWidget(scroll, 1)

        self._cluster_data: list[dict] = []
        self._combos: list[QComboBox] = []
        self._build_clusters(initial_labels, mode)

        bottom = QHBoxLayout()
        turn_label = QLabel("SIDE TO MOVE")
        turn_label.setProperty("role", "micro")
        bottom.addWidget(turn_label)
        self._turn_group = QButtonGroup(self)
        self._turn_white = make_button("White", "toggle", 30, checkable=True)
        self._turn_black = make_button("Black", "toggle", 30, checkable=True)
        self._turn_white.setChecked(turn == chess.WHITE)
        self._turn_black.setChecked(turn == chess.BLACK)
        self._turn_group.addButton(self._turn_white)
        self._turn_group.addButton(self._turn_black)
        bottom.addWidget(self._turn_white)
        bottom.addWidget(self._turn_black)
        bottom.addSpacing(12)
        self.status = QLabel("")
        self.status.setProperty("role", "small")
        bottom.addWidget(self.status, 1)
        cancel = make_button("Cancel", "secondary", 32)
        cancel.clicked.connect(self.reject)
        bottom.addWidget(cancel)
        save = make_button("Save pieces", "primary", 44)
        save.clicked.connect(self._save)
        bottom.addWidget(save)
        layout.addLayout(bottom)

        self._update_status()

    @staticmethod
    def _preview_tile(image: np.ndarray) -> QLabel:
        widget = QLabel()
        pix = numpy_to_pixmap(image, 150)
        widget.setPixmap(pix)
        widget.setFixedSize(150, 150)
        widget.setStyleSheet("border-radius: 6px;")
        return widget

    def _build_clusters(self, initial_labels: Optional[list[Optional[str]]], mode: str) -> None:
        indices, centroids = cluster_occupied(
            self.extracted.features, self.cfg.recognition.cluster_threshold
        )
        self.summary.setText(
            f"{len(indices)} visually distinct piece groups across {sum(len(i) for i in indices)} occupied squares. "
            f"{len(self.library)} template samples already stored."
        )
        # One library pass for every group, not one per group.
        library_guess = (
            self.library.classify(self.extracted.features, 0.0) if len(self.library) else None
        )
        for n, (cells, centroid) in enumerate(zip(indices, centroids), start=1):
            card = QFrame()
            card.setObjectName("inset")
            row = QHBoxLayout(card)
            row.setContentsMargins(10, 8, 10, 8)
            row.setSpacing(10)

            thumbs = QHBoxLayout()
            thumbs.setSpacing(4)
            for idx in cells[:4]:
                lbl = QLabel()
                feature = self.extracted.features[idx]
                if feature.thumb is not None:
                    lbl.setPixmap(numpy_to_pixmap(feature.thumb, 56))
                lbl.setFixedSize(56, 56)
                thumbs.addWidget(lbl)
            if len(cells) > 4:
                more = QLabel(f"+{len(cells) - 4}")
                more.setProperty("role", "muted")
                thumbs.addWidget(more)
            row.addLayout(thumbs)

            meta = QVBoxLayout()
            meta.setSpacing(2)
            squares = " ".join(chess.square_name(square_for_index(i)) for i in cells[:10])
            if len(cells) > 10:
                squares += " …"
            name = QLabel(f"Group {n}  ·  {len(cells)} square{'s' if len(cells) != 1 else ''}")
            name.setProperty("role", "subheading")
            meta.addWidget(name)
            sq = QLabel(squares)
            sq.setProperty("role", "small")
            meta.addWidget(sq)
            row.addLayout(meta, 1)

            combo = QComboBox()
            combo.setFixedWidth(210)
            combo.setFixedHeight(30)
            combo.addItem("— choose piece —", "")
            combo.addItem("Ignore / empty", "ignore")
            combo.addItem("Unknown (red)", "?")
            for label in PIECE_LABELS:
                combo.addItem(f"{GLYPHS[label]}  {PIECE_NAMES[label]}", label)
            # Prefill from current labels, then from existing templates.
            guess = None
            if initial_labels:
                counts: dict[str, int] = {}
                for idx in cells:
                    value = initial_labels[idx]
                    if value and value not in ("?", "ignore"):
                        counts[value] = counts.get(value, 0) + 1
                if counts:
                    guess = max(counts, key=counts.get)
            if guess is None and library_guess is not None:
                counts = {}
                for idx in cells:
                    value = library_guess.cells[idx].label
                    if value and value != "?":
                        counts[value] = counts.get(value, 0) + 1
                if counts:
                    guess = max(counts, key=counts.get)
            if guess:
                pos = combo.findData(guess)
                if pos >= 0:
                    combo.setCurrentIndex(pos)
            combo.currentIndexChanged.connect(self._update_status)
            row.addWidget(combo)
            self._combos.append(combo)
            self._cluster_data.append({"cells": cells, "centroid": centroid})
            self._cards_layout.addWidget(card)
        self._cards_layout.addStretch(1)

    def _assigned(self) -> list[Optional[str]]:
        labels: list[Optional[str]] = [None] * 64
        for combo, cluster in zip(self._combos, self._cluster_data):
            data = combo.currentData()
            if data == "ignore":
                value = None
            elif data == "?":
                value = "?"
            elif data:
                value = data
            else:
                value = None
            for idx in cluster["cells"]:
                labels[idx] = value
        return labels

    def _update_status(self) -> None:
        labels = self._assigned()
        has_white_king = "K" in labels
        has_black_king = "k" in labels
        chosen = sum(1 for c in self._combos if c.currentData() not in ("", None))
        if has_white_king and has_black_king:
            self.status.setStyleSheet(f"color: {ACCENT};")
            self.status.setText("Both kings assigned — ready to save.")
        else:
            self.status.setStyleSheet(f"color: {DANGER};")
            self.status.setText("Both kings must be assigned before analysis can run.")
        if chosen == 0:
            self.status.setText("Choose a piece for each group.")

    def _save(self) -> None:
        unassigned = [
            n
            for n, combo in enumerate(self._combos, start=1)
            if not combo.currentData()
        ]
        if unassigned:
            groups = ", ".join(str(n) for n in unassigned[:8])
            if len(unassigned) > 8:
                groups += "…"
            QMessageBox.warning(
                self,
                "Groups still unassigned",
                f"Assign a piece to every group, or mark it “Ignore / empty” or “Unknown”.\n\n"
                f"Unassigned groups: {groups}",
            )
            return
        labels = self._assigned()
        if "K" not in labels or "k" not in labels:
            answer = QMessageBox.warning(
                self,
                "Kings missing",
                "The white and black king must both be assigned. Save anyway?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        chosen = [(i, lbl) for i, lbl in enumerate(labels) if lbl in PIECE_LABELS]
        if self.mode == "add":
            features = [self.extracted.features[i] for i, _ in chosen]
            self.library.add(features, [lbl for _, lbl in chosen])
        else:
            new_library = TemplateLibrary()
            features = [self.extracted.features[i] for i, _ in chosen]
            new_library.add(features, [lbl for _, lbl in chosen])
            self.library.vectors = new_library.vectors
            self.library.labels = new_library.labels
        self.library.save()
        self.cfg.recognition.trained = True
        self.result_labels = labels
        self.result_turn = chess.WHITE if self._turn_white.isChecked() else chess.BLACK
        self.accept()


def classification_from_labels(
    extracted: ExtractedBoard,
    labels: list[Optional[str]],
    confidence: float = 1.0,
) -> Classification:
    cells: list[CellClassification] = []
    for feature, value in zip(extracted.features, labels):
        label = value
        if value == "ignore":
            label = None
        cells.append(
            CellClassification(
                index=feature.index,
                label=label,
                score=confidence if label else 0.0,
                margin=confidence,
                scores={},
                feature=feature,
            )
        )
    unknown = sum(1 for c in cells if c.label == "?")
    return Classification(cells=cells, unknown=unknown, average_confidence=confidence)
