from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from .config import resource_path

# ---- Design tokens (portable dark UI) -------------------------------------
APP_BG = "#262421"
PANEL_BG = "#2B2926"
FIELD_BG = "#232220"
CONTROL = "#3A3835"
CONTROL_HOVER = "#45423E"
CONTROL_PRESSED = "#4E4A45"
BORDER = "#4A4742"
TEXT = "#BABABA"
TEXT_STRONG = "#FFFFFF"
TEXT_MUTED = "#8C8A86"
ACCENT = "#81B64C"
ACCENT_HOVER = "#90C65A"
ACCENT_PRESSED = "#6FA33E"
ACCENT_TINT = "#4A543A"  # accent at ~22% over control, pre-blended for Qt QSS
DANGER = "#FF7272"
DANGER_TINT = "#443231"
RADIUS = 6
DISABLED = "#6F6D69"


def _a(path: Path) -> str:
    return str(path).replace("\\", "/")


def build_stylesheet() -> str:
    check = _a(resource_path("assets/check.png"))
    chevron = _a(resource_path("assets/chevron.png"))
    radio = _a(resource_path("assets/radio_dot.png"))
    # Tiny chess pieces, see tools/make_texture.py. Qt picks the @2x file itself
    # on scaled screens.
    texture = f'background-image: url("{_a(resource_path("assets/texture.png"))}");'
    return f"""
    * {{
        font-family: "Segoe UI", "Inter", sans-serif;
        outline: none;
    }}
    QWidget {{
        color: {TEXT};
        font-size: 14px;
    }}
    QMainWindow, QDialog {{
        background: {APP_BG};
        {texture}
    }}
    QWidget#appRoot {{
        background: {APP_BG};
        {texture}
    }}
    QFrame#sidebar {{
        background: {PANEL_BG};
        {texture}
        border: none;
    }}
    QFrame#card {{
        background: {PANEL_BG};
        {texture}
        border: none;
        border-radius: {RADIUS}px;
    }}
    QFrame#inset {{
        background: {FIELD_BG};
        border: none;
        border-radius: {RADIUS}px;
    }}
    QFrame#separator {{
        background: #3A3733;
        max-height: 1px;
        min-height: 1px;
        border: none;
    }}
    QLabel {{
        background: transparent;
        color: {TEXT};
    }}
    QLabel[role="title"] {{
        color: {TEXT_STRONG};
        font-size: 24px;
        font-weight: 700;
    }}
    QLabel[role="heading"] {{
        color: {TEXT};
        font-size: 18px;
        font-weight: 700;
    }}
    QLabel[role="subheading"] {{
        color: {TEXT};
        font-size: 13px;
        font-weight: 700;
    }}
    QLabel[role="micro"] {{
        color: {TEXT_MUTED};
        font-size: 10px;
        font-weight: 700;
    }}
    QLabel[role="muted"] {{
        color: {TEXT_MUTED};
        font-size: 12px;
    }}
    QLabel[role="small"] {{
        color: {TEXT_MUTED};
        font-size: 11px;
    }}
    QLabel[role="value"] {{
        color: {TEXT_STRONG};
        font-size: 28px;
        font-weight: 700;
    }}
    QLabel[role="bigMove"] {{
        color: {ACCENT};
        font-size: 26px;
        font-weight: 700;
    }}
    QLabel[role="accent"] {{
        color: {ACCENT};
    }}
    QLabel[role="danger"] {{
        color: {DANGER};
    }}
    QLabel[role="pill"] {{
        background: {CONTROL};
        color: {TEXT};
        border-radius: 9px;
        padding: 3px 9px;
        font-size: 11px;
        font-weight: 600;
    }}
    QLabel[role="pill"][state="ok"] {{
        background: {ACCENT_TINT};
        color: {ACCENT};
    }}
    QLabel[role="pill"][state="warn"] {{
        background: {DANGER_TINT};
        color: {DANGER};
    }}
    QPushButton {{
        background: {CONTROL};
        color: {TEXT};
        border: 1px solid transparent;
        border-radius: {RADIUS}px;
        padding: 4px 10px;
        font-size: 14px;
        font-weight: 400;
        text-align: center;
    }}
    QPushButton:hover {{
        background: {CONTROL_HOVER};
    }}
    QPushButton:pressed {{
        background: {CONTROL_PRESSED};
        color: {TEXT_STRONG};
    }}
    QPushButton:focus {{
        border: 1px solid {ACCENT};
    }}
    QPushButton:disabled {{
        background: #33312E;
        color: {DISABLED};
        border: 1px solid transparent;
    }}
    QPushButton[variant="primary"] {{
        background: {ACCENT};
        color: {TEXT_STRONG};
        font-size: 16px;
        font-weight: 700;
        border: 1px solid transparent;
        padding: 6px 14px;
    }}
    QPushButton[variant="primary"]:hover {{
        background: {ACCENT_HOVER};
    }}
    QPushButton[variant="primary"]:pressed {{
        background: {ACCENT_PRESSED};
    }}
    QPushButton[variant="primary"]:focus {{
        border: 1px solid {TEXT_STRONG};
    }}
    QPushButton[variant="primary"]:disabled {{
        background: #4C5A3B;
        color: #9AA58C;
    }}
    QPushButton[variant="quiet"] {{
        background: transparent;
        color: {TEXT};
        border: 1px solid transparent;
    }}
    QPushButton[variant="quiet"]:hover {{
        background: rgba(255, 255, 255, 18);
    }}
    QPushButton[variant="quiet"]:pressed {{
        background: rgba(255, 255, 255, 28);
    }}
    QPushButton[variant="quiet"]:focus {{
        border: 1px solid {ACCENT};
    }}
    QPushButton[variant="toggle"] {{
        background: {CONTROL};
        color: {TEXT};
        border: 1px solid transparent;
    }}
    QPushButton[variant="toggle"]:hover {{
        background: {CONTROL_HOVER};
    }}
    QPushButton[variant="toggle"]:checked {{
        background: {ACCENT_TINT};
        color: {ACCENT};
        border: 1px solid {ACCENT};
    }}
    QPushButton[variant="toggle"]:checked:hover {{
        background: #53603F;
    }}
    QPushButton[variant="danger"] {{
        background: {DANGER_TINT};
        color: {DANGER};
        border: 1px solid {DANGER};
    }}
    QPushButton[variant="danger"]:hover {{
        background: #4F3635;
    }}
    QPushButton[variant="danger"]:pressed {{
        background: #5B3B39;
    }}
    QPushButton[variant="iconTile"] {{
        background: {CONTROL};
        border: 1px solid transparent;
        border-radius: {RADIUS}px;
        padding: 0;
        font-size: 20px;
    }}
    QPushButton[variant="iconTile"]:hover {{
        background: {CONTROL_HOVER};
    }}
    QPushButton[variant="iconTile"]:checked {{
        background: {ACCENT_TINT};
        border: 1px solid {ACCENT};
        color: {ACCENT};
    }}
    QPushButton[variant="chip"] {{
        background: {CONTROL};
        color: {TEXT_MUTED};
        border: 1px solid transparent;
        border-radius: 5px;
        padding: 0;
        font-size: 13px;
        font-weight: 700;
    }}
    QPushButton[variant="chip"]:hover {{
        background: {CONTROL_HOVER};
    }}
    QPushButton[variant="chip"]:checked {{
        background: {ACCENT_TINT};
        color: {ACCENT};
        border: 1px solid {ACCENT};
    }}
    QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
        background: {FIELD_BG};
        color: {TEXT};
        border: 1px solid transparent;
        border-radius: {RADIUS}px;
        padding: 3px 8px;
        min-height: 22px;
        selection-background-color: {ACCENT};
        selection-color: #1E1D1B;
    }}
    QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover,
    QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{
        border: 1px solid #3A3835;
    }}
    QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
    QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
        border: 1px solid {ACCENT};
    }}
    QLineEdit[error="true"] {{
        border: 1px solid {DANGER};
    }}
    QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{
        color: {DISABLED};
        background: #2B2926;
    }}
    QComboBox {{
        padding-right: 24px;
    }}
    QComboBox::drop-down {{
        border: none;
        width: 22px;
        subcontrol-origin: padding;
        subcontrol-position: center right;
    }}
    QComboBox::down-arrow {{
        image: url("{chevron}");
        width: 10px;
        height: 10px;
    }}
    QComboBox QAbstractItemView {{
        background: {PANEL_BG};
        color: {TEXT};
        border: 1px solid {BORDER};
        border-radius: {RADIUS}px;
        padding: 4px;
        outline: none;
        selection-background-color: {ACCENT_TINT};
        selection-color: {TEXT_STRONG};
    }}
    QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
        width: 0;
        height: 0;
        border: none;
    }}
    QCheckBox {{
        color: {TEXT};
        font-size: 13px;
        spacing: 7px;
        background: transparent;
    }}
    QCheckBox::indicator {{
        width: 16px;
        height: 16px;
        border-radius: 4px;
        background: {FIELD_BG};
        border: 1px solid {BORDER};
    }}
    QCheckBox::indicator:hover {{
        border: 1px solid {ACCENT};
    }}
    QCheckBox::indicator:checked {{
        background: {ACCENT};
        border: 1px solid {ACCENT};
        image: url("{check}");
    }}
    QRadioButton {{
        color: {TEXT};
        font-size: 13px;
        spacing: 7px;
        background: transparent;
    }}
    QRadioButton::indicator {{
        width: 15px;
        height: 15px;
        border-radius: 8px;
        background: {FIELD_BG};
        border: 1px solid {BORDER};
    }}
    QRadioButton::indicator:checked {{
        background: {ACCENT};
        border: 1px solid {ACCENT};
        image: url("{radio}");
    }}
    QSlider::groove:horizontal {{
        height: 4px;
        background: {BORDER};
        border-radius: 2px;
    }}
    QSlider::sub-page:horizontal {{
        background: {ACCENT};
        border-radius: 2px;
    }}
    QSlider::handle:horizontal {{
        width: 14px;
        height: 14px;
        margin: -5px 0;
        border-radius: 7px;
        background: {ACCENT};
    }}
    QSlider::handle:horizontal:hover {{
        background: {ACCENT_HOVER};
    }}
    QSlider::handle:horizontal:pressed {{
        background: {ACCENT_PRESSED};
    }}
    QSlider::groove:horizontal:disabled {{
        background: #3A3835;
    }}
    QSlider::handle:horizontal:disabled {{
        background: {DISABLED};
    }}
    QScrollArea, QScrollArea > QWidget > QWidget {{
        background: transparent;
        border: none;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 10px;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {BORDER};
        border-radius: 4px;
        min-height: 24px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: #5B5751;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0;
    }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 10px;
        margin: 2px;
    }}
    QScrollBar::handle:horizontal {{
        background: {BORDER};
        border-radius: 4px;
        min-width: 24px;
    }}
    QToolTip {{
        background: {PANEL_BG};
        color: {TEXT};
        border: 1px solid {BORDER};
        border-radius: 4px;
        padding: 4px 6px;
        font-size: 12px;
    }}
    QMenu {{
        background: {PANEL_BG};
        color: {TEXT};
        border: 1px solid {BORDER};
        border-radius: {RADIUS}px;
        padding: 4px;
    }}
    QMenu::item {{
        padding: 6px 26px 6px 10px;
        border-radius: 4px;
        background: transparent;
    }}
    QMenu::item:selected {{
        background: {ACCENT_TINT};
        color: {TEXT_STRONG};
    }}
    QMenu::separator {{
        height: 1px;
        background: #3A3733;
        margin: 4px 6px;
    }}
    QProgressBar {{
        background: {FIELD_BG};
        border: none;
        border-radius: 4px;
        height: 8px;
        text-align: center;
        color: transparent;
    }}
    QProgressBar::chunk {{
        background: {ACCENT};
        border-radius: 4px;
    }}
    QTabWidget::pane {{
        border: none;
        background: transparent;
    }}
    QTabBar::tab {{
        background: transparent;
        color: {TEXT_MUTED};
        padding: 6px 12px;
        border-radius: 6px;
        margin-right: 2px;
    }}
    QTabBar::tab:selected {{
        background: {ACCENT_TINT};
        color: {ACCENT};
        border: 1px solid {ACCENT};
    }}
    QSplitter::handle {{
        background: transparent;
    }}
    """


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(APP_BG))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Base, QColor(FIELD_BG))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(PANEL_BG))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor(CONTROL))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#1E1D1B"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(PANEL_BG))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(TEXT_MUTED))
    app.setPalette(palette)
    app.setStyleSheet(build_stylesheet())


def set_role(widget: QWidget, role: str) -> None:
    widget.setProperty("role", role)
    refresh(widget)


def set_variant(button: QPushButton, variant: str) -> QPushButton:
    button.setProperty("variant", variant)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    refresh(button)
    return button


def refresh(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def make_button(
    text: str = "",
    variant: str = "secondary",
    height: int = 30,
    tooltip: Optional[str] = None,
    checkable: bool = False,
) -> QPushButton:
    button = QPushButton(text)
    button.setFixedHeight(height)
    button.setCheckable(checkable)
    button.setProperty("variant", variant)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    if tooltip:
        button.setToolTip(tooltip)
    return button
