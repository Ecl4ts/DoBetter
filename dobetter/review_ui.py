"""The "Review game" window: win-chance graph, accuracy per side, every
move graded with the better move, and the game as PGN.

Evaluations come from the shared store the controller keeps (filled by the
main engine and the quick evaluator); missing ones are asked for at review
priority while the window is open.
"""
from __future__ import annotations

import html
import logging
from pathlib import Path
from typing import Optional

import chess
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import grade_icons, review
from .quick_eval import REVIEW
from .review import GameRecord, eval_key, final_win_percent, grade_move, white_win
from .theme import make_button
from .widgets import Card, format_eval, micro, own_side

log = logging.getLogger(__name__)

# Depth and time per position for the review (about a third of a second).
REVIEW_DEPTH = 15
REVIEW_SECONDS = 0.35


class EvalGraph(QWidget):
    """White's winning chance after every move; click to pick a move."""

    picked = Signal(int)  # position index (0 = start)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(130)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._points: list[Optional[float]] = []
        self._marks: dict[int, str] = {}  # position index -> grade
        self._selected: Optional[int] = None

    def set_data(self, points: list[Optional[float]], marks: dict[int, str]) -> None:
        self._points = list(points)
        self._marks = dict(marks)
        self.update()

    def set_selected(self, index: Optional[int]) -> None:
        if index != self._selected:
            self._selected = index
            self.update()

    def _plot(self) -> QRectF:
        return QRectF(self.rect()).adjusted(1, 1, -1, -1)

    def _x(self, plot: QRectF, index: int) -> float:
        n = max(1, len(self._points) - 1)
        return plot.left() + plot.width() * index / n

    def _y(self, plot: QRectF, value: float) -> float:
        return plot.bottom() - plot.height() * max(0.0, min(100.0, value)) / 100.0

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        plot = self._plot()
        clip = QPainterPath()
        clip.addRoundedRect(plot, 6, 6)
        painter.setClipPath(clip)
        painter.fillRect(plot, QColor(64, 61, 57))
        values: list[float] = []
        last = 50.0
        for value in self._points:
            if value is not None:
                last = value
            values.append(last)
        if len(values) >= 2:
            area = QPainterPath(QPointF(plot.left(), plot.bottom()))
            for i, value in enumerate(values):
                area.lineTo(self._x(plot, i), self._y(plot, value))
            area.lineTo(plot.right(), plot.bottom())
            area.closeSubpath()
            painter.fillPath(area, QColor(236, 236, 232))
        # The 50% line.
        painter.setPen(QPen(QColor(129, 182, 76, 170), 1))
        mid = self._y(plot, 50.0)
        painter.drawLine(QPointF(plot.left(), mid), QPointF(plot.right(), mid))
        if self._selected is not None and 0 <= self._selected < len(values):
            x = self._x(plot, self._selected)
            painter.setPen(QPen(QColor(129, 182, 76), 2))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        # Brilliant and great moves, and the errors, as small badges kept
        # inside the plot.
        radius = 7.0
        for index, grade in sorted(self._marks.items()):
            if 0 <= index < len(values):
                x = max(plot.left() + radius + 1, min(plot.right() - radius - 1, self._x(plot, index)))
                y = max(plot.top() + radius + 1, min(plot.bottom() - radius - 1, self._y(plot, values[index])))
                painter.setPen(QPen(QColor(30, 29, 27), 1.5))
                painter.setBrush(QBrush(QColor(review.COLOURS.get(grade, "#81B64C"))))
                painter.drawEllipse(QPointF(x, y), radius + 0.75, radius + 0.75)
                grade_icons.paint_badge(painter, QPointF(x, y), radius, grade, outline=False)
        painter.setClipping(False)
        painter.setPen(QPen(QColor(74, 71, 66), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(plot, 6, 6)
        painter.end()

    def mousePressEvent(self, event) -> None:
        if len(self._points) < 2:
            return
        plot = self._plot()
        n = len(self._points) - 1
        frac = (event.position().x() - plot.left()) / max(1.0, plot.width())
        self.picked.emit(max(0, min(n, round(frac * n))))


# Grades marked on the graph.
GRAPH_MARKS = (review.BRILLIANT, review.GREAT) + review.BAD


class GradeCounts(QWidget):
    """How many moves of each grade one side played: badge and count, in
    two rows of five."""

    ICON = 18

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 2, 0, 0)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(4)
        self._numbers: dict[str, QLabel] = {}
        dpr = 2.0
        for i, grade in enumerate(review.GRADES):
            row, col = divmod(i, 5)
            icon = QLabel()
            icon.setPixmap(grade_icons.badge_pixmap(grade, self.ICON, dpr))
            icon.setFixedSize(self.ICON, self.ICON)
            icon.setToolTip(review.LABELS[grade])
            number = QLabel("0")
            number.setToolTip(review.LABELS[grade])
            number.setStyleSheet("color: #BABABA;")
            number.setMinimumWidth(16)
            grid.addWidget(icon, row, col * 2)
            grid.addWidget(number, row, col * 2 + 1)
            self._numbers[grade] = number
        for col in range(5):
            grid.setColumnStretch(col * 2 + 1, 1)

    def set_counts(self, counts: dict[str, int]) -> None:
        for grade, label in self._numbers.items():
            number = counts.get(grade, 0)
            label.setText(str(number))
            label.setStyleSheet(f"color: {'#E8E6E3' if number else '#7C7A76'}; font-weight: {600 if number else 400};")


class ReviewDialog(QDialog):
    def __init__(
        self,
        parent: Optional[QWidget],
        record: GameRecord,
        evals: dict[str, dict],
        quick,
        user_colour: chess.Color = chess.WHITE,
        engine_ready: bool = True,
        maia=None,
        maia_rating: int = 1500,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle("Game review")
        self.setModal(False)
        self.resize(760, 720)
        self._record = record
        self._evals = evals
        self._quick = quick
        self._user = user_colour
        self._engine_ready = engine_ready
        # What a player of this rating would have played, when Maia is chosen.
        self._maia = maia
        self._maia_rating = maia_rating
        self._maia_moves: dict[str, list[tuple[str, float]]] = {}
        self._maia_asked: set[str] = set()
        self._maia_error = ""
        self._grades: dict[int, review.Grade] = {}
        self._boards: list[chess.Board] = []
        self._rows = -1
        self._selected_ply: Optional[int] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        title = QLabel("Game review")
        title.setProperty("role", "heading")
        root.addWidget(title)
        self.opening_label = QLabel("")
        self.opening_label.setProperty("role", "muted")
        self.opening_label.setWordWrap(True)
        root.addWidget(self.opening_label)

        sides = QHBoxLayout()
        sides.setSpacing(10)
        self._side_value: dict[chess.Color, QLabel] = {}
        self._side_counts: dict[chess.Color, GradeCounts] = {}
        for colour in (chess.WHITE, chess.BLACK):
            card = Card(margins=(14, 10, 14, 10), spacing=4)
            who = "White" if colour == chess.WHITE else "Black"
            title = f"{who} accuracy"
            if colour == user_colour:
                title = f"Your accuracy ({who.lower()})"
            card.add(micro(title))
            value = QLabel("—")
            value.setProperty("role", "title")
            card.add(value)
            counts = GradeCounts()
            card.add(counts)
            self._side_value[colour] = value
            self._side_counts[colour] = counts
            sides.addWidget(card, 1)
        root.addLayout(sides)

        self.graph = EvalGraph()
        self.graph.picked.connect(self._graph_picked)
        root.addWidget(self.graph)

        self.detail = QLabel("Click a move or a point on the graph.")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setMinimumHeight(36)
        root.addWidget(self.detail)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["", "Move", "Grade", "Better move", "Eval"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setIconSize(QSize(16, 16))
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setStyleSheet(
            "QTableWidget { background: #232220; alternate-background-color: #2B2926;"
            " border: 1px solid #4A4742; border-radius: 6px; color: #BABABA;"
            " selection-background-color: #4A543A; selection-color: #FFFFFF; }"
            "QHeaderView::section { background: #2B2926; color: #8C8A86; border: none;"
            " padding: 4px 6px; font-weight: 600; }"
        )
        self.table.itemSelectionChanged.connect(self._row_picked)
        root.addWidget(self.table, 1)

        status = QHBoxLayout()
        self.status_label = QLabel("")
        self.status_label.setProperty("role", "small")
        status.addWidget(self.status_label, 1)
        self.progress = QProgressBar()
        self.progress.setFixedWidth(200)
        self.progress.setFixedHeight(8)
        self.progress.setTextVisible(False)
        status.addWidget(self.progress)
        root.addLayout(status)

        buttons = QHBoxLayout()
        copy = make_button("Copy PGN", "secondary", 30, tooltip="Copy the game with its evaluations as PGN")
        copy.clicked.connect(self.copy_pgn)
        buttons.addWidget(copy)
        save = make_button("Save PGN…", "secondary", 30)
        save.clicked.connect(self.save_pgn)
        buttons.addWidget(save)
        buttons.addStretch(1)
        close = make_button("Close", "primary", 30)
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        root.addLayout(buttons)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(150)
        self._refresh_timer.timeout.connect(self.refresh)
        # The game may go on while the review is open.
        self._grow_timer = QTimer(self)
        self._grow_timer.setInterval(1000)
        self._grow_timer.timeout.connect(self._check_growth)
        self._grow_timer.start()
        self._connected = False
        if quick is not None:
            quick.evaluated.connect(self._evaluated)
            self._connected = True
        if maia is not None:
            maia.predicted.connect(self._maia_predicted)
            maia.failed.connect(self._maia_failed)
        self.refresh()
        self._request_missing()

    # ------------------------------------------------------------ evals
    def _missing(self) -> list[chess.Board]:
        return [
            board
            for board in self._boards
            if eval_key(board) not in self._evals and final_win_percent(board) is None
        ]

    def _request_missing(self) -> None:
        if self._maia is not None and not self._maia_error:
            # The last position has no move to compare with yet.
            for board in self._boards[:-1]:
                if board.fen() not in self._maia_asked:
                    self._maia_asked.add(board.fen())
                    self._maia.predict(board, self._maia_rating)
        if self._quick is None or not self._engine_ready:
            return
        for board in self._missing():
            self._quick.request(board, REVIEW, depth=REVIEW_DEPTH, seconds=REVIEW_SECONDS)

    def _evaluated(self, key: str, ev: dict) -> None:
        old = self._evals.get(key)
        if old is None or int(old.get("depth") or 0) <= int(ev.get("depth") or 0):
            self._evals[key] = ev
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def _maia_predicted(self, fen: str, rating: int, moves: list) -> None:
        if rating != self._maia_rating:
            return
        self._maia_moves[fen] = moves
        ply = self._selected_ply
        if ply is not None and ply < len(self._boards) and self._boards[ply].fen() == fen:
            self._show_detail()

    def _maia_failed(self, message: str) -> None:
        self._maia_error = message
        self._show_detail()

    def _maia_text(self, before: chess.Board, move: chess.Move) -> str:
        """What players of the chosen rating would do here, as rich text."""
        if self._maia is None:
            return ""
        who = f"A {self._maia_rating} player"
        moves = self._maia_moves.get(before.fen())
        if not moves:
            text = f"Maia failed ({html.escape(self._maia_error)})." if self._maia_error else f"{who}: …"
        else:
            shares = dict(moves)
            top, percent = moves[0]
            if top == move.uci():
                text = f"{who} would most likely play this too ({percent:.0f}%)"
            else:
                text = (
                    f"{who} would most likely play <b>{before.san(chess.Move.from_uci(top))}</b> ({percent:.0f}%),"
                    f" this move {shares.get(move.uci(), 0.0):.0f}% of the time"
                )
        return f'<br><span style="color:#8C8A86">{text}</span>'

    def _check_growth(self) -> None:
        if len(self._record) != self._rows:
            self.refresh()
            self._request_missing()

    # ------------------------------------------------------------ view
    def refresh(self) -> None:
        record = self._record
        self._boards = record.boards()
        boards = self._boards
        grades: dict[int, review.Grade] = {}
        for ply, move in enumerate(record.moves):
            before, after = boards[ply], boards[ply + 1]
            try:
                prev = self._evals.get(eval_key(boards[ply - 1])) if ply > 0 else None
                grade = grade_move(
                    before, move, ply, self._evals.get(eval_key(before)), self._evals.get(eval_key(after)), prev
                )
            except Exception:
                log.exception("Could not grade move %d", ply)
                grade = None
            if grade is not None:
                grades[ply] = grade
        self._grades = grades

        name = record.opening()
        result = record.result()
        moves = len(record)
        head = f"{name[0]} {name[1]}" if name else "Opening not in the book"
        tail = f"{(moves + 1) // 2} moves" if record.start.turn == chess.WHITE else f"{moves} plies"
        if result != "*":
            tail += f" · {result}"
        self.opening_label.setText(f"{head} · {tail}")

        summary = review.summarise(grades.values())
        for colour in (chess.WHITE, chess.BLACK):
            acc = summary[colour]["accuracy"]
            self._side_value[colour].setText("—" if acc is None else f"{acc:.1f}")
            self._side_counts[colour].set_counts(summary[colour]["counts"])

        points: list[Optional[float]] = []
        for board in boards:
            done = final_win_percent(board)
            points.append(done if done is not None else white_win(self._evals.get(eval_key(board))))
        marks = {ply + 1: g.grade for ply, g in grades.items() if g.grade in GRAPH_MARKS}
        self.graph.set_data(points, marks)

        self._fill_table()
        missing = len(self._missing())
        total = max(1, len(boards))
        if missing and not self._engine_ready:
            self.status_label.setText("Stockfish is needed to grade the moves. Pick it in Settings → Engine.")
            self.progress.hide()
        elif missing:
            self.status_label.setText(f"Analysing… {total - missing} of {total} positions")
            self.progress.show()
            self.progress.setRange(0, total)
            self.progress.setValue(total - missing)
        else:
            graded = len(grades)
            self.status_label.setText(f"Analysis complete · {graded} of {moves} moves graded")
            self.progress.hide()
        self._show_detail()

    def _fill_table(self) -> None:
        record = self._record
        boards = self._boards
        rows = len(record)
        keep = self._selected_ply
        self.table.blockSignals(True)
        self.table.setRowCount(rows)
        for ply, move in enumerate(record.moves):
            before, after = boards[ply], boards[ply + 1]
            number = before.fullmove_number
            prefix = f"{number}." if before.turn == chess.WHITE else f"{number}…"
            try:
                san = before.san(move)
            except Exception:
                san = move.uci()
            grade = self._grades.get(ply)
            ev = self._evals.get(eval_key(after))
            done = final_win_percent(after)
            if done is not None:
                value = "1-0" if done >= 100 else "0-1" if done <= 0 else "½-½"
            elif ev is not None:
                value = format_eval(*own_side(ev.get("cp"), ev.get("mate"), self._user == chess.WHITE))
            else:
                value = "…"
            cells = [
                prefix,
                san,
                f"{grade.label}" if grade else "",
                grade.best_san if grade is not None and grade.bad else "",
                value,
            ]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if column == 2 and grade is not None:
                    item.setIcon(grade_icons.badge_icon(grade.grade))
                    item.setForeground(QColor(review.COLOURS[grade.grade]))
                if column == 1 and before.turn == self._user:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                if column in (0, 4):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(ply, column, item)
        if keep is not None and keep < rows:
            self.table.selectRow(keep)
        self.table.blockSignals(False)
        if self._rows != rows:
            self._rows = rows
            if keep is None and rows:
                self.table.scrollToBottom()

    def _show_detail(self) -> None:
        ply = self._selected_ply
        if ply is None or ply >= len(self._record):
            self.graph.set_selected(None)
            return
        self.graph.set_selected(ply + 1)
        before = self._boards[ply]
        move = self._record.moves[ply]
        try:
            san = before.san(move)
        except Exception:
            san = move.uci()
        number = before.fullmove_number
        name = f"{number}. {san}" if before.turn == chess.WHITE else f"{number}… {san}"
        maia = self._maia_text(before, move)
        grade = self._grades.get(ply)
        if grade is None:
            self.detail.setText(f"<b>{name}</b> · not graded yet{maia}")
            return
        colour = review.COLOURS[grade.grade]
        text = f'<b>{name}</b> · <span style="color:{colour}; font-weight:600">{grade.label}</span>'
        if grade.bad and grade.best_san:
            text += f" · <b>{grade.best_san}</b> was best"
        elif grade.best_san and grade.grade not in (review.BRILLIANT, review.GREAT, review.BEST, review.BOOK):
            text += f" · best was {grade.best_san}"
        if grade.grade == review.BRILLIANT:
            text += ' · <span style="color:#8C8A86">a sound sacrifice</span>'
        elif grade.grade == review.GREAT:
            text += ' · <span style="color:#8C8A86">the only good move here</span>'
        elif grade.grade != review.BOOK:
            text += f' · <span style="color:#8C8A86">{grade.loss:.1f}% win chance given away</span>'
        self.detail.setText(text + maia)

    def _row_picked(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        self._selected_ply = rows[0].row() if rows else None
        self._show_detail()

    def _graph_picked(self, index: int) -> None:
        if index <= 0 or not len(self._record):
            self.table.clearSelection()
            self._selected_ply = None
            self._show_detail()
            return
        self.table.selectRow(index - 1)
        self.table.scrollToItem(self.table.item(index - 1, 0))

    # ------------------------------------------------------------ PGN
    def pgn(self) -> str:
        white, black = ("You", "Opponent") if self._user == chess.WHITE else ("Opponent", "You")
        return self._record.pgn(self._grades, self._evals, white=white, black=black)

    def copy_pgn(self) -> None:
        QApplication.clipboard().setText(self.pgn())
        self.status_label.setText("PGN copied to the clipboard.")

    def save_pgn(self) -> None:
        stamp = self._record.started_at.strftime("%Y-%m-%d %H%M")
        folder = Path.home() / "Documents"
        default = str((folder if folder.is_dir() else Path.home()) / f"DoBetter game {stamp}.pgn")
        path, _ = QFileDialog.getSaveFileName(self, "Save game as PGN", default, "PGN files (*.pgn)")
        if not path:
            return
        try:
            Path(path).write_text(self.pgn(), encoding="utf-8")
        except OSError as exc:
            self.status_label.setText(f"Could not save: {exc}")
            return
        self.status_label.setText(f"Saved {Path(path).name}")

    # ------------------------------------------------------------ close
    def done(self, result: int) -> None:
        self._grow_timer.stop()
        self._refresh_timer.stop()
        if self._connected:
            try:
                self._quick.evaluated.disconnect(self._evaluated)
            except (RuntimeError, TypeError):
                pass
            self._connected = False
        if self._maia is not None:
            try:
                self._maia.predicted.disconnect(self._maia_predicted)
                self._maia.failed.disconnect(self._maia_failed)
            except (RuntimeError, TypeError):
                pass
            self._maia.clear()
            self._maia = None
        super().done(result)
