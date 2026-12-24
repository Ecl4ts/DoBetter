from __future__ import annotations

import sys
from pathlib import Path

import mss
import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from dobetter.app import Controller
from dobetter.config import Config
from dobetter.main_window import MainWindow
from dobetter.theme import apply_theme


def main() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)
    cfg = Config()
    cfg.first_run = False
    cfg.capture.auto_follow = False
    controller = Controller(app, cfg)
    window = MainWindow(controller, cfg)
    controller.attach_window(window)
    window.showNormal()
    window.raise_()

    def shot() -> None:
        path = Path(__file__).with_name("ui_smoke.png")
        pixmap = window.grab()
        pixmap.save(str(path))
        print("saved", path, pixmap.width(), pixmap.height())
        window.close()
        controller.quit()

    QTimer.singleShot(1200, shot)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
