"""Starting the app: one copy at a time, and a damaged settings file is kept."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# Before the imports below: never touch the user's own settings or screen.
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from dobetter import config  # noqa: E402

# The real app, reporting on stdout what the user would see first. With
# "update" it behaves as if an update was just installed; with "stuck" it only
# holds the settings folder, like a copy that hangs.
APP = """
import sys
from pathlib import Path
from PySide6.QtCore import QTimer
from dobetter import app

def say(text):
    print(text, flush=True)

if sys.argv[1:] == ["stuck"]:
    lock = app._claim_settings_folder()
    say("stuck")
    sys.stdin.read()

show, show_window = app.MainWindow.show, app.MainWindow.show_window
def first_show(self):
    app.MainWindow.show = show
    # Maximised, then closed to the tray.
    self.showMaximized()
    self.hide()
    say("window")
def to_front(self):
    show_window(self)
    say(f"front: visible={self.isVisible()} maximised={self.isMaximized()}")
app.MainWindow.show, app.MainWindow.show_window = first_show, to_front
app.QMessageBox.information = lambda parent, title, text: say("refused: " + text)
if sys.argv[1:] == ["update"]:
    def startup(self, *args):
        self.relaunch_exe = Path("new.exe")
        QTimer.singleShot(0, self.controller.quit)
    app.UpdateManager.startup = startup
    app.updater.relaunch = lambda exe: say("free" if app._claim_settings_folder() else "still taken")
raise SystemExit(app.run_app(["DoBetter"]))
"""


def start(*args: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", APP, *args],
        cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )


def one_copy() -> None:
    copies = [start()]
    try:
        assert copies[0].stdout.readline().strip() == "window", "the app did not start"
        for _ in range(2):
            second = start()
            copies.append(second)
            assert second.communicate(timeout=20)[0] == "", "the second copy showed something"
            assert second.returncode == 0, "the second copy did not close"
            line = copies[0].stdout.readline().strip()
            assert line == "front: visible=True maximised=True", f"the open window: {line!r}"
        assert copies[0].poll() is None, "the first copy did not keep running"
        # A crash leaves nothing behind that keeps the app from starting.
        copies[0].kill()
        copies[0].wait()
        copies.append(start())
        line = copies[-1].stdout.readline()
        assert line.strip() == "window", f"no start after a crash: {line!r}"
        copies[-1].kill()
        copies[-1].wait()
        # A copy that hangs can't show its window: say so.
        copies.append(start("stuck"))
        assert copies[-1].stdout.readline().strip() == "stuck"
        output = start().communicate(timeout=30)[0]
        assert output.startswith("refused: "), f"with a copy that hangs: {output!r}"
    finally:
        for copy in copies:
            copy.kill()
            copy.wait()
    # An update starts the new version while this one is still closing.
    output = start("update").communicate(timeout=40)[0].split("\n")
    assert output[:2] == ["window", "free"], f"restart after an update: {output}"


def old_log() -> None:
    """The log had the app's old name: it goes on under the new one."""
    folder = config.appdata_dir()
    log = folder / "dobetter.log"
    for end in ("", ".1", ".2"):
        assert not log.with_name(log.name + end).exists()
        (folder / f"chess_helper.log{end}").write_text(f"old line{end}\n", encoding="utf-8")
    code = "from dobetter import app; app._setup_logging(); app.log.info('new line')"
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True)
    assert not list(folder.glob("chess_helper*")), f"left: {[p.name for p in folder.iterdir()]}"
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "old line" and lines[-1].endswith("new line"), lines
    assert log.with_name("dobetter.log.2").read_text(encoding="utf-8") == "old line.2\n"


def damaged_settings() -> None:
    path = config.config_path()
    cfg = config.Config()
    cfg.engine.depth = 25
    config.save_config(cfg)
    half = path.read_text(encoding="utf-8")[:900]
    kept = path.with_name("config.broken.json")
    for damaged in (half, "", "[]"):
        path.write_text(damaged, encoding="utf-8")
        assert config.load_config().engine.depth == config.EngineConfig().depth
        config.save_config(config.Config())
        assert kept.exists(), f"the damaged file is gone; left: {[p.name for p in path.parent.iterdir()]}"
        assert kept.read_text(encoding="utf-8") == damaged
        kept.unlink()
    # A good file stays where it is.
    assert config.load_config().first_run
    assert not kept.exists() and json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    old_log()
    damaged_settings()
    cfg = config.Config()
    cfg.first_run = False
    cfg.capture.auto_follow = False
    cfg.ui.check_updates = False
    cfg.hotkeys = {action: "" for action in cfg.hotkeys}
    config.save_config(cfg)
    one_copy()
    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
