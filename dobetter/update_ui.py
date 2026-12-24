"""The "What's new" pop-up and the update prompt.

``UpdateManager`` decides when to show them; network work runs on daemon
threads and reports back through queued Qt signals.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from . import updater
from .config import APP_NAME, APP_VERSION, Config, save_config
from .theme import ACCENT, make_button

log = logging.getLogger(__name__)


class _Job(QObject):
    """Runs ``fn(report, cancelled)`` on a worker thread."""

    done = Signal(object)
    failed = Signal(str)
    progress = Signal(int, str)

    _running: set["_Job"] = set()

    def __init__(self, fn: Callable[[Callable[[int, str], None], Callable[[], bool]], Any]) -> None:
        super().__init__()
        self._fn = fn
        self._cancel = threading.Event()

    def start(self) -> "_Job":
        # Keep the job alive until its result has been delivered on the GUI
        # thread; dropping it from the worker would discard queued signals.
        _Job._running.add(self)
        self.done.connect(self._release)
        self.failed.connect(self._release)
        threading.Thread(target=self._run, name="update-job", daemon=True).start()
        return self

    def cancel(self) -> None:
        self._cancel.set()

    def _release(self, *_args) -> None:
        _Job._running.discard(self)

    def _emit(self, signal, *args) -> None:
        try:
            signal.emit(*args)
        except RuntimeError:
            pass

    def _run(self) -> None:
        try:
            result = self._fn(lambda pct, text: self._emit(self.progress, pct, text), self._cancel.is_set)
        except updater.UpdateCancelled:
            self._emit(self.failed, "")
        except PermissionError as exc:
            log.warning("Update failed: %s", exc)
            self._emit(
                self.failed,
                "DoBetter is not allowed to write to its own folder. Download the new "
                "version from the release page instead.",
            )
        except Exception as exc:
            log.info("Update job failed: %s", exc)
            self._emit(self.failed, str(exc) or exc.__class__.__name__)
        else:
            self._emit(self.done, result)


def _notes_browser(markdown: str) -> QTextBrowser:
    browser = QTextBrowser()
    browser.setOpenExternalLinks(True)
    # Wheel and scrollbar still work; keeps the focus frame on the buttons.
    browser.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    browser.document().setDefaultStyleSheet(f"a {{ color: {ACCENT}; }}")
    browser.setMarkdown(markdown)
    browser.document().setDocumentMargin(10)
    return browser


def _title(text: str) -> QLabel:
    label = QLabel(text)
    label.setProperty("role", "title")
    return label


def _muted(text: str) -> QLabel:
    label = QLabel(text)
    label.setProperty("role", "muted")
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setOpenExternalLinks(True)
    return label


class ChangelogDialog(QDialog):
    def __init__(self, parent: Optional[QWidget], markdown: str, heading: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"What's new in {APP_NAME}")
        self.setModal(True)
        self.resize(600, 520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(_title(heading))
        layout.addWidget(_notes_browser(markdown), 1)
        buttons = QHBoxLayout()
        link = _muted(f'<a href="{updater.CHANGELOG_PAGE}" style="color: {ACCENT};">Full changelog on GitHub</a>')
        link.setWordWrap(False)
        buttons.addWidget(link)
        buttons.addStretch(1)
        ok = make_button("Got it", "primary", 38)
        ok.clicked.connect(self.accept)
        ok.setDefault(True)
        buttons.addWidget(ok)
        layout.addLayout(buttons)


class UpdateDialog(QDialog):
    """Offers a release; on Windows it can download and install it."""

    def __init__(self, parent: Optional[QWidget], release: updater.Release, notes: str) -> None:
        super().__init__(parent)
        self.release = release
        self.installed: Optional[Path] = None
        self.skipped = False
        self._job: Optional[_Job] = None
        self.setWindowTitle("Update available")
        self.setModal(True)
        self.resize(600, 540)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(_title(f"{APP_NAME} {release.version} is available"))
        self.can_install = updater.can_self_update() and bool(release.exe_url)
        if self.can_install:
            hint = (
                f"You have {APP_VERSION}. Update now downloads the new version, checks it and "
                "restarts DoBetter. Your settings and learned pieces are kept."
            )
        else:
            hint = f"You have {APP_VERSION}. Download the new version from the release page."
        layout.addWidget(_muted(hint))
        layout.addWidget(_notes_browser(notes or release.body or "No release notes."), 1)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.status = QLabel("")
        self.status.setProperty("role", "small")
        self.status.setWordWrap(True)
        self.status.hide()
        layout.addWidget(self.status)

        buttons = QHBoxLayout()
        self.skip_button = make_button("Skip this version", "secondary", 32)
        self.skip_button.clicked.connect(self._skip)
        buttons.addWidget(self.skip_button)
        buttons.addStretch(1)
        self.later_button = make_button("Later", "secondary", 32)
        self.later_button.clicked.connect(self.reject)
        buttons.addWidget(self.later_button)
        self.page_button = make_button("Open release page", "secondary" if self.can_install else "primary", 32)
        self.page_button.clicked.connect(self._open_page)
        buttons.addWidget(self.page_button)
        self.update_button = make_button("Update now", "primary", 38)
        self.update_button.clicked.connect(self._start_download)
        self.update_button.setVisible(self.can_install)
        buttons.addWidget(self.update_button)
        layout.addLayout(buttons)
        (self.update_button if self.can_install else self.page_button).setDefault(True)

    def _skip(self) -> None:
        self.skipped = True
        self.reject()

    def _open_page(self) -> None:
        QDesktopServices.openUrl(QUrl(self.release.page_url or updater.RELEASES_URL))
        if not self.can_install:
            self.accept()

    def _start_download(self) -> None:
        self.update_button.setEnabled(False)
        self.skip_button.setEnabled(False)
        self.later_button.setText("Cancel")
        self.progress.setValue(0)
        self.progress.show()
        self.status.setText("Starting the download…")
        self.status.show()
        release = self.release

        def work(report, cancelled):
            new_file = updater.download_update(release, report, cancelled)
            if cancelled():
                new_file.unlink(missing_ok=True)
                raise updater.UpdateCancelled()
            report(100, "Installing…")
            return updater.install_update(new_file)

        self._job = _Job(work)
        self._job.progress.connect(self._on_progress)
        self._job.done.connect(self._on_installed)
        self._job.failed.connect(self._on_failed)
        self._job.start()

    def _on_progress(self, pct: int, text: str) -> None:
        self.progress.setValue(pct)
        self.status.setText(text)

    def _on_installed(self, exe: Path) -> None:
        self._job = None
        self.installed = exe
        self.status.setText("Installed. Restarting DoBetter…")
        self.accept()

    def _on_failed(self, message: str) -> None:
        self._job = None
        self.progress.hide()
        self.update_button.setEnabled(True)
        self.skip_button.setEnabled(True)
        self.later_button.setText("Later")
        if message:
            self.status.setText(f"The update did not finish: {message}")
            self.status.setProperty("role", "danger")
        else:
            self.status.setText("Download cancelled.")
            self.status.setProperty("role", "small")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def reject(self) -> None:
        if self._job is not None:
            # First press cancels the download; the dialog stays open.
            self._job.cancel()
            self.status.setText("Cancelling…")
            return
        super().reject()


class UpdateManager(QObject):
    """Shows "What's new" once per version and offers new releases."""

    def __init__(self, controller: Any, window: QWidget, cfg: Config) -> None:
        super().__init__(window)
        self.controller = controller
        self.window = window
        self.cfg = cfg
        # Set once a new exe is in place; run_app starts it after shutdown.
        self.relaunch_exe: Optional[Path] = None
        self._checking = False
        self._cleanup_tries = 0

    # ----------------------------------------------------------- startup
    def startup(self, first_install: bool, after: Optional[Callable[[], None]] = None) -> None:
        if updater.can_self_update():
            QTimer.singleShot(3000, self._remove_leftovers)
        previous = self.cfg.ui.last_seen_version
        if previous != APP_VERSION:
            self.cfg.ui.last_seen_version = APP_VERSION
            self._save()
            job = _Job(lambda _r, _c: updater.fetch_changelog(timeout=5))
            job.done.connect(lambda text: self._startup_notes(text, previous, first_install, after))
            job.failed.connect(
                lambda _m: self._startup_notes(updater.bundled_changelog(), previous, first_install, after)
            )
            job.start()
            return
        if after is not None:
            QTimer.singleShot(650, after)
        if not first_install:
            QTimer.singleShot(5000, self._auto_check)

    def _startup_notes(
        self, text: str, previous: str, first_install: bool, after: Optional[Callable[[], None]]
    ) -> None:
        notes = updater.notes_between(text, previous if updater.is_newer(APP_VERSION, previous) else "")
        if notes and not self.controller.quitting:
            heading = "Welcome to DoBetter" if first_install else f"Updated to {APP_VERSION}"
            self._show_modal(ChangelogDialog(self.window, notes, heading))
        if after is not None and not self.controller.quitting:
            QTimer.singleShot(250, after)
        if not first_install:
            QTimer.singleShot(5000, self._auto_check)

    def _remove_leftovers(self) -> None:
        self._cleanup_tries += 1
        if not updater.remove_leftovers() and self._cleanup_tries < 6:
            QTimer.singleShot(5000, self._remove_leftovers)

    # ----------------------------------------------------- menu actions
    def show_changelog(self) -> None:
        job = _Job(lambda _r, _c: updater.fetch_changelog(timeout=5))

        def show(text: str) -> None:
            notes = "\n\n".join(body for version, body in updater.changelog_sections(text)
                                if not version or version <= updater.parse_version(APP_VERSION))
            self._show_modal(ChangelogDialog(self.window, notes or "No changelog found.", "Changelog"))

        job.done.connect(show)
        job.failed.connect(lambda _m: show(updater.bundled_changelog()))
        job.start()

    def check(self, manual: bool = True) -> None:
        if self._checking:
            return
        self._checking = True

        def work(_report, _cancelled):
            release = updater.fetch_latest_release()
            notes = ""
            if updater.is_newer(release.version):
                notes = updater.notes_between(updater.fetch_changelog(timeout=6), APP_VERSION, release.version)
            return release, notes

        job = _Job(work)
        job.done.connect(lambda result: self._on_checked(result, manual))
        job.failed.connect(lambda message: self._on_check_failed(message, manual))
        job.start()

    # ---------------------------------------------------------- internal
    def _auto_check(self) -> None:
        if self.cfg.ui.check_updates and not self.controller.quitting:
            self.check(manual=False)

    def _on_check_failed(self, message: str, manual: bool) -> None:
        self._checking = False
        log.info("Update check failed: %s", message)
        if manual:
            QMessageBox.warning(self.window, APP_NAME, f"Could not check for updates.\n\n{message}")

    def _on_checked(self, result: tuple[updater.Release, str], manual: bool) -> None:
        self._checking = False
        release, notes = result
        log.info("Latest release: %s (running %s)", release.version, APP_VERSION)
        if not updater.is_newer(release.version):
            if manual:
                QMessageBox.information(self.window, APP_NAME, f"You have the latest version ({APP_VERSION}).")
            return
        if not manual and release.version == self.cfg.ui.skipped_version:
            return
        if self.controller._modal_open:
            # Settings or board selection is open; ask again when it closes.
            QTimer.singleShot(4000, lambda: self._on_checked(result, manual))
            self._checking = True
            return
        dialog = UpdateDialog(self.window, release, notes)
        self._show_modal(dialog)
        if dialog.skipped:
            self.cfg.ui.skipped_version = release.version
            self._save()
        elif dialog.installed is not None:
            log.info("Updated to %s; restarting", release.version)
            self.relaunch_exe = dialog.installed
            self.controller.quit()

    def _show_modal(self, dialog: QDialog) -> None:
        busy = self.controller._modal_open
        self.controller._modal_open = True
        try:
            if self.window is not None and self.window.isMinimized():
                self.window.showNormal()
            dialog.exec()
        finally:
            self.controller._modal_open = busy
            dialog.deleteLater()

    def _save(self) -> None:
        try:
            save_config(self.cfg)
        except Exception:
            log.exception("Could not save the config")
