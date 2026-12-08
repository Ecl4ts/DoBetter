# Chess Helper

A chess assistant for Windows (with macOS, Linux and ChromeOS builds) that
watches a chess board on your screen, keeps track of the position, and draws
the engine's recommended move in green on a click-through overlay. It never moves pieces or clicks for you.

![Chess Helper](assets/icon.png)

## Highlights

- **Works with live games** – reads the board from any window on screen, so it
  works with browser chess sites and desktop apps alike.
- **Automatic board detection** – or drag a rectangle around the 8×8 board if the
  automatic result needs adjusting.
- **Learns any piece theme** – the standard starting position is learned
  automatically. For a custom theme or a mid-game start, label the visually
  grouped pieces once.
- **Legal-move tracking** – every screen reading is checked against the previous
  position and the legal moves. Animation frames and recognition noise do not
  break the game state.
- **Irreversible castling rights** – moving a king or rook, or capturing a rook
  on its home square, permanently removes the right. Re-scanning cannot restore
  it; use the castling chips in the sidebar to correct a position manually.
- **Stockfish or built-in engine** – Stockfish can be downloaded from its
  official GitHub release in Settings. The self-contained built-in engine is
  always available as a fallback.
- **Adjustable search depth and think time** – Stockfish 1–30 ply, the built-in
  engine 1–8 ply, and think time from 0.1 to 60 seconds. The sidebar sliders
  adjust whichever engine is active.
- **Capture-safe overlay** – the green arrow and HUD are excluded from screen
  capture (`WDA_EXCLUDEFROMCAPTURE`), so the program cannot read its own drawing
  as a piece.
- **Quality of life** – global hotkeys, system tray, live board preview, FEN
  copy/load, turn override, debug images, and one-click recalibration.

## ChromeOS (Chrome extension)

On ChromeOS, Chess Helper runs as a Chrome extension. Linux apps on ChromeOS
can't see or draw over Chrome windows, so the desktop build can't follow a
game played in the browser. The extension does the same job from inside Chrome
(and works in Chrome on Windows, macOS and Linux too).

1. Download `Chess-Helper-<version>-chromeos.zip` from the
   [latest release](https://github.com/Ecl4ts/Chess-Analyzer/releases/latest)
   and unzip it (open it in the Files app and copy the folder out). To run from
   source instead, use the `extension/` folder of this repository.
2. Open `chrome://extensions`, turn on **Developer mode**, click
   **Load unpacked** and pick the folder.
3. Open a chess game and click the Chess Helper icon. The side panel opens,
   finds the board (on lichess.org and chess.com straight away, elsewhere
   press **Auto-detect** or **Select board**), and the move arrow appears on
   the page.

What carries over from the desktop app: board detection and grid snapping,
the template library and the bundled piece classifier, legal-move tracking
with irreversible castling rights, Stockfish with MultiPV arrows and thinking
on the opponent's turn, the move panel under the board, the piece-checking
dialog, sounds, FEN tools and the settings.

Shortcuts (change them at `chrome://extensions/shortcuts`; Chrome lets an
extension suggest only four):

| Action | Default |
| --- | --- |
| Open Chess Helper | `Alt+Shift+C` |
| Scan now | `Alt+Shift+S` |
| Toggle auto-follow | `Alt+Shift+A` |
| Show/hide overlay | `Alt+Shift+H` |
| Auto-detect, select board, stop engine, switch side, flip, copy FEN | not set |

Limits: the whole board must be visible in the tab, and the side panel must
stay open (it reads the board and runs Stockfish). Chrome allows about two tab
captures a second, and the arrow is hidden for a moment during each capture.
Chrome pages, the Web Store and boards inside iframes can't be read. The
extension bundles Stockfish 19 lite (WebAssembly, GPLv3) unmodified; see
`extension/vendor/README.md`.

Development: `cd extension && node --test tests/*.test.mjs` runs the tests (they compare
the JavaScript vision code with the Python original using fixtures from
`tools/export_js_fixtures.py`). `node extension/build.mjs` writes the zip.
Every desktop release (`v<version>` tags) includes it as
`Chess-Helper-<version>-chromeos.zip`; the extension's version in
`extension/manifest.json` must match `APP_VERSION`.

### Desktop app in ChromeOS's Linux environment

The desktop app also installs in the Linux development environment
(Crostini). Run `bash packaging/chromeos/install.sh` in the Linux terminal. It
picks the x86_64 or arm64 `.deb` from the releases (arm64 builds start with
26.2.1). Inside the container it can only read boards shown
by Linux apps, and global hotkeys are Windows-only. It has not been tested on
Chromebook hardware. For chess in Chrome, use the extension.

## Portable executable

1. Run `build.ps1` once (or use the prebuilt `dist\Chess Helper.exe` if it is
   included).
2. Double-click `Chess Helper.exe`. Python is not required on the target PC.
3. The executable stores settings and learned pieces in
   `%APPDATA%\ChessHelper`.

To rebuild:

```powershell
.\build.ps1
```

The single-file executable is written to `dist\Chess Helper.exe`.

## Run from source

Python 3.10+ is recommended.

```powershell
python -m pip install -r requirements.txt
.\run.ps1
```

or:

```powershell
python main.py
```

## First run

1. **Select board** – click the primary button and drag a rectangle tightly
   around the 8×8 playing area (not the browser frame or coordinates). If the
   automatic detector already found the board, fine-tune the rectangle in the
   setup dialog.
2. Choose **you play** (white/black), **pieces at the bottom**, and **side to
   move**.
3. If the board is a standard starting position, the piece theme is learned
   automatically. Otherwise the piece-labeling dialog opens: assign one piece to
   each visual group, or mark a group **Ignore / empty**. This is a one-time
   step per theme; it is saved for next time.
4. Click **Save board**. The position is read, the engine starts, and the green
   arrow appears when it is your turn.

If a scan fails after a move, wait for the animation to finish and press
**Scan now**. Recognition can be corrected at any time with **Fix pieces**, or
rebuilt from scratch with **Recalibrate**.

## Hotkeys

| Action | Default |
| --- | --- |
| Select board | `Ctrl+Alt+B` |
| Scan now | `Ctrl+Alt+R` |
| Toggle auto-follow | `Ctrl+Alt+A` |
| Show/hide overlay | `Ctrl+Alt+H` |
| Flip board | `Ctrl+Alt+F` |
| Copy FEN | `Ctrl+Alt+C` |
| Settings | `Ctrl+Alt+S` |
| Quit | `Ctrl+Alt+Q` |

All hotkeys can be changed in **Settings → Global hotkeys**: click a field and
press the combination you want (it needs Ctrl, Alt or Win); Backspace disables
that hotkey. Duplicates and combinations another program already owns are
flagged in red and cannot be saved. If a hotkey is taken after startup, the
sidebar marks it "taken by another app".

Older versions used `Ctrl+Alt+Space` for Scan now. Other programs often own that
combination, so configs still on it are moved to `Ctrl+Alt+R` automatically.

## Overlay behaviour

- The overlay is a topmost, click-through, no-activate window. It does not steal
  focus from the chess window.
- **Only show advice on my turn** (default) pauses analysis and hides the arrow
  while the opponent is thinking. Turn it off, or enable **Show the opponent's
  best reply**, to analyze both sides.
- The arrow colour, width, opacity, HUD, coordinates, and the turn filter are in
  **Settings → Overlay**.
- On Windows versions older than 10 version 2004, the capture-exclusion API may
  not be available. If the arrow appears inside the board preview, disable the
  overlay while using auto-follow.

## Tracking details

- A scan is accepted only when it matches the current position or a legal move
  (one or two plies). If the screen jumps too far, the position is rebuilt from
  the board and marked **Resynced**; check the castling chips afterwards.
- Castling rights are derived from the home king/rook squares on a fresh read,
  then constrained by an irreversible lost-rights set from that point on.
- **Turn** in the sidebar flips the side to move if the site/app does not make it
  obvious.
- **New game** resets the tracker and starts from the standard position.
- **Load FEN** accepts a full FEN, including castling and side to move.
- Debug images (raw board plus recognised labels) are written to
  `%APPDATA%\ChessHelper\debug`.

## Settings and files

| File | Purpose |
| --- | --- |
| `%APPDATA%\ChessHelper\config.json` | settings, board rectangle, hotkeys |
| `%APPDATA%\ChessHelper\templates.npz` | learned piece templates |
| `%APPDATA%\ChessHelper\stockfish\` | downloaded Stockfish builds |
| `%APPDATA%\ChessHelper\debug\` | board snapshots and label overlays |
| `%APPDATA%\ChessHelper\chess_helper.log` | runtime log |

## Troubleshooting

**The board is not detected automatically.**
Draw the rectangle manually. Keep it exactly on the playing area; a few pixels
of surrounding frame or coordinates will shift the 8×8 grid.

**Pieces are misrecognised / the arrow is nonsense.**
Use **Fix pieces** on the current board and assign the groups again. If the
piece theme is very similar between colours, use **Recalibrate** from a fresh
starting position so every piece type is learned. The recognition confidence and
unknown-square count are shown in the sidebar.

**Stockfish is not found.**
Open **Settings → Engine → Download**. The downloader uses the official
Stockfish GitHub release. You can also point to an existing `stockfish.exe`.
Without Stockfish the built-in engine is used automatically.

**The overlay appears in the board preview.**
Use Windows 10 2004 or newer, keep the overlay enabled, and make sure the app is
running as a normal desktop app (not inside a virtual machine without WDA
support). WDA exclusion is applied when the overlay window is first shown.

**Scans fire on hover effects or a ticking clock, or recognition is too strict.**
Tick **Show advanced settings** at the bottom of Settings. The Recognition
section has the match and grouping thresholds, the change sensitivity, an
option to stop learning from confirmed moves, and **Clear learned pieces**.

**Nothing happens while the opponent is thinking.**
That is the default **Only show advice on my turn** setting. Disable it in
Settings if you want analysis for both sides.

## Project layout

```
chess_helper/
  app.py           controller: capture, matching, engine, overlay, tray
  board_locator.py board detection and canonical warping
  calibration.py   region selector, board setup, piece labeling
  capture.py       mss screen capture and change detection
  castling.py      irreversible castling-rights tracker
  config.py        persisted settings
  engine.py        Stockfish discovery/download and analysis bridge
  builtin_engine.py self-contained alpha-beta fallback
  hotkeys.py       Windows global hotkeys
  main_window.py   dashboard and tray
  overlay.py       green arrow/HUD overlay
  piece_id.py      bundled CNN piece classifier
  position.py      legal-move matching and board construction
  settings_ui.py   settings dialog
  theme.py         dark design system
  widgets.py       board preview, eval bar, cards
  vision.py        cell features, templates, clustering
  winutil.py       DPI, WDA, monitor helpers
main.py            entry point
extension/         Chrome extension (ChromeOS port)
  manifest.json    Manifest V3: side panel, tab capture, shortcuts
  background.js    opens the side panel, forwards shortcuts
  panel/           side panel UI (the extension's main window)
  content/         in-page overlay, board finder, drag-to-select
  lib/             JavaScript ports of app, vision, piece_id, board_locator,
                   position, castling, config and the Stockfish bridge
  model/           the piece classifier's weights (tools/export_piece_model_js.py)
  vendor/stockfish Stockfish 19 lite WebAssembly (GPLv3)
  tests/           Node tests and Python-generated parity fixtures
packaging/chromeos install.sh for ChromeOS's Linux environment
ChessHelper.spec   PyInstaller recipe
build.ps1          portable build script
```

## Notes

- This tool is intended for analysis and practice. Follow the rules of the site
  or platform you are using.
- The engine's suggested move is only a recommendation; the user remains in
  control of the game.

## Changelog and updates

See [ChangeLog.md](ChangeLog.md). The app shows the newest section once after
each update. On startup it checks the latest GitHub release; on Windows it can
download, verify (SHA-256) and install the new exe itself. Turn the check off
under Settings → *Check for updates on startup*.

## License

MIT License with a non-commercial condition; see [LICENSE](LICENSE). Personal,
educational and other non-commercial use, changes and sharing are allowed;
selling it or using it in a paid product or service is not. Stockfish is
downloaded separately and keeps its own GPLv3 license.
