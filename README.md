![DoBetter: live chess analysis, right on your board](assets/logo/dobetter-banner.png)

# DoBetter

A chess assistant for Windows (with experimental macOS and Linux builds, and a
browser extension for Chrome, Brave, Edge and other Chromium browsers) that
watches a chess board on your screen, keeps track of the position, and draws
the engine's recommended move in green on a click-through overlay. It never
moves pieces or clicks for you.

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
- **Stockfish, Lc0 or built-in engine** – Stockfish and Leela Chess Zero (Lc0,
  which runs on the graphics card) can be downloaded in Settings. The
  self-contained built-in engine is always available as a fallback. Drag the
  engines into the order you want; the next one takes over if one fails.
- **Maia** – shows the move an opponent of a chosen rating (1100 to 1900) will
  likely play, and what such a player would have played in a game review. Choose
  Maia as the engine and tick Settings → Overlay → **Show Maia's guess at the
  opponent's move**.
- **Game review** – accuracy for both sides, a win-chance graph and every move
  graded from Brilliant to Blunder with the better move. Copy or save the game as PGN
  with its evaluations (`Ctrl+Alt+G`).
- **Move feedback and hint mode** – an icon on the board grades each move, from
  Brilliant to Blunder, with a sound on a mistake. For practice, hint mode shows only the piece to move or
  only says whether there's a tactic (`Ctrl+Alt+I`). You choose whether the score stays visible.
- **Opening names and evaluation bar** – the panel names the opening (Lichess
  openings list) and a bar beside the board shows White's winning chances.
  Scores are from your side: + is good for the colour you play.
- **Endgame tablebases** – point Settings → Engine at a folder of Syzygy files
  and Stockfish plays those endgames perfectly.
- **Follows the window, saves power** – the overlay follows the browser window
  when it moves; while it is minimised or on battery, DoBetter does less work.
- **Adjustable search depth and think time** – Stockfish 1–30 ply, the built-in
  engine 1–8 ply, and think time from 0.1 to 60 seconds (Lc0 only uses the
  think time). The sidebar sliders
  adjust whichever engine is active.
- **Capture-safe overlay** – the green arrow and HUD are excluded from screen
  capture (`WDA_EXCLUDEFROMCAPTURE`), so the program cannot read its own drawing
  as a piece.
- **Quality of life** – global hotkeys, system tray, live board preview, FEN
  copy/load, turn override, debug images, and one-click recalibration.

## Browser extension (Chrome, Brave, Edge)

DoBetter also runs as a browser extension that does the same job from inside
the browser, on any system. It is a Chrome extension, so it **works in Google
Chrome and in Chromium-based browsers such as Brave and Microsoft Edge**.
Firefox and Safari are not supported.

1. Download `DoBetter-<version>-chrome-extension.zip` from the
   [latest release](https://github.com/Ecl4ts/DoBetter/releases/latest)
   and unzip it somewhere it can stay. To run from source instead, use the
   `extension/` folder of this repository.
2. Open the extensions page (`chrome://extensions`, `brave://extensions` or
   `edge://extensions`), turn on **Developer mode**, click **Load unpacked**
   and pick the folder.
3. Open a chess game and click the DoBetter icon. The side panel opens,
   finds the board (on lichess.org and chess.com straight away, elsewhere
   press **Auto-detect** or **Select board**), and the move arrow appears on
   the page.

What carries over from the desktop app: board detection and grid snapping,
the template library and the bundled piece classifier, legal-move tracking
with irreversible castling rights, Stockfish with MultiPV arrows and thinking
on the opponent's turn, the move panel under the board, the piece-checking
dialog, sounds, FEN tools and the settings. Game review with PGN, move
feedback, hint mode, opening names, the evaluation bar and the power saver
work there too. Endgame tablebases and following the window are desktop-only.

Shortcuts (change them at `chrome://extensions/shortcuts`, or the same page
under `brave://` or `edge://`; the browser lets an extension suggest only four):

| Action | Default |
| --- | --- |
| Open DoBetter | `Alt+Shift+C` |
| Scan now | `Alt+Shift+S` |
| Toggle auto-follow | `Alt+Shift+A` |
| Show/hide overlay | `Alt+Shift+H` |
| Auto-detect, select board, stop engine, switch side, flip, copy FEN, review game, hint mode | not set |

Limits: the whole board must be visible in the tab, and the side panel must
stay open (it reads the board and runs Stockfish). The browser allows about two tab
captures a second, and the arrow is hidden for a moment during each capture.
Browser pages, extension stores and boards inside iframes can't be read.

Engine: the extension bundles the **full Stockfish 19** (WebAssembly, with its
big network, about 99 MB) and the small **Stockfish 19 lite** (GPLv3, both
unmodified; see `extension/vendor/README.md`). Full is the default. On a slow
computer, choose **Lite** in Settings → Engine; DoBetter also switches to lite
by itself if the full engine can't start.

Development: `cd extension && node --test tests/*.test.mjs` runs the tests (they compare
the JavaScript vision code with the Python original using fixtures from
`tools/export_js_fixtures.py`). The full engine is too big for git:
`node extension/fetch-stockfish.mjs` downloads it from npm and checks its
SHA-256 (run it once before loading `extension/` unpacked; without it the
extension uses lite). `node extension/build.mjs` writes the zip.
Every desktop release (`v<version>` tags) includes it as
`DoBetter-<version>-chrome-extension.zip`; the extension's version in
`extension/manifest.json` must match `APP_VERSION`.

### Linux install script

On Debian and Ubuntu, `bash packaging/linux/install.sh` downloads the x86_64
or arm64 `.deb` from the releases and installs it (arm64 builds start with
26.2.1). Global hotkeys are Windows-only.

## Portable executable

1. Run `build.ps1` once (or use the prebuilt `dist\DoBetter.exe` if it is
   included).
2. Double-click `DoBetter.exe`. Python is not required on the target PC.
3. The executable stores settings and learned pieces in
   `%APPDATA%\DoBetter`.

To rebuild:

```powershell
.\build.ps1
```

The single-file executable is written to `dist\DoBetter.exe`.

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
   move**. When the board shows its coordinates (a–h, 1–8), the colour at the
   bottom is picked for you. Whatever you save is kept until the site turns
   its board.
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
| Review game | `Ctrl+Alt+G` |
| Hint mode | `Ctrl+Alt+I` |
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
  best reply**, to analyze both sides. **Show Maia's guess at the opponent's
  move** works on its own, whatever these two say.
- The arrow colour, width, opacity, HUD, coordinates, and the turn filter are in
  **Settings → Overlay**.
- On Windows versions older than 10 version 2004, the capture-exclusion API may
  not be available. If the arrow appears inside the board preview, disable the
  overlay while using auto-follow.

## Tracking details

- A scan is accepted only when it matches the current position or a legal move
  (one or two plies). If the screen jumps too far, the position is rebuilt from
  the board and marked **Resynced**; check the castling chips afterwards. If a
  king, a rook or two other pieces are back where a game starts, it is read as a
  new game, with fresh castling rights and you to move.
- Castling rights are derived from the home king/rook squares on a fresh read,
  then constrained by an irreversible lost-rights set from that point on.
- **Turn** in the sidebar flips the side to move if the site/app does not make it
  obvious.
- Which colour is at the bottom is read from the board's coordinates while the
  game runs, so the board turns with the site even in endgames. Boards without
  coordinates are judged from the pawns and the pieces, at most once. After
  **Flip** or Board setup, your choice is kept until the site turns its board.
- **New game** resets the tracker and starts from the standard position.
- **Load FEN** accepts a full FEN, including castling and side to move.
- Debug images (raw board plus recognised labels) are written to
  `%APPDATA%\DoBetter\debug`.

## Settings and files

| File | Purpose |
| --- | --- |
| `%APPDATA%\DoBetter\config.json` | settings, board rectangle, hotkeys |
| `%APPDATA%\DoBetter\config.broken.json` | the last settings file that couldn't be read, kept so nothing is lost |
| `%APPDATA%\DoBetter\templates.npz` | learned piece templates |
| `%APPDATA%\DoBetter\stockfish\` | downloaded Stockfish builds |
| `%APPDATA%\DoBetter\lc0\` | downloaded Lc0 and the Lc0 and Maia networks |
| `%APPDATA%\DoBetter\debug\` | board snapshots and label overlays |
| `%APPDATA%\DoBetter\dobetter.log` | runtime log |

On macOS and Linux the folder is `~/.dobetter`. Versions before 26.2.2 (called
Chess Helper) used `%APPDATA%\ChessHelper` (`~/.chesshelper`). On its first
start, DoBetter copies that folder to the new one, checks the copy and fixes
paths that pointed into it, then asks once whether to delete the old folder.
If the copy fails, it keeps using the old folder and tries again next time.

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
Open **Settings → Engine**, check **Download for** and click **Download…**.
The downloader fetches the latest official Stockfish release from GitHub,
checks its SHA-256 and unpacks it into the settings folder. **Download for**
picks this computer's build (Windows x86-64 or ARM64, Linux x86-64, ARM64 or
RISC-V 64, or macOS), but any of them can be chosen. You can also point to an
existing Stockfish program with **Browse**.
Without Stockfish the next engine in your order is used automatically.

**Lc0 or Maia does not start.**
Lc0 needs a graphics card with DirectX 12 and, with the medium network, about
1.2 GB of free graphics memory; try the small network if it fails. Maia runs on
the processor. On macOS and Linux, install Lc0 with your package manager first;
DoBetter then downloads only the networks. When an engine fails, the main
window says why and the next one in your order takes over.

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
dobetter/
  app.py           controller: capture, matching, engine, overlay, tray
  board_locator.py board detection and canonical warping
  calibration.py   region selector, board setup, piece labeling
  capture.py       mss screen capture and change detection
  castling.py      irreversible castling-rights tracker
  config.py        persisted settings
  engine.py        Stockfish discovery/download and analysis bridge
  lc0.py           Lc0 and the networks: versions, folders, starting it
  lc0_download.py  downloads and checks Lc0 and the networks
  maia.py          likely human moves from the Maia networks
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
extension/         browser extension (Chrome, Brave, Edge, other Chromium)
  manifest.json    Manifest V3: side panel, tab capture, shortcuts
  background.js    opens the side panel, forwards shortcuts
  panel/           side panel UI (the extension's main window)
  content/         in-page overlay, board finder, drag-to-select
  lib/             JavaScript ports of app, vision, piece_id, board_locator,
                   position, castling, config and the Stockfish bridge
  model/           the piece classifier's weights (tools/export_piece_model_js.py)
  vendor/stockfish Stockfish 19 full and lite WebAssembly (GPLv3)
  fetch-stockfish.mjs  downloads the full engine (not kept in git)
  tests/           Node tests and Python-generated parity fixtures
packaging/linux    .desktop entry and install.sh for Debian/Ubuntu
DoBetter.spec      PyInstaller recipe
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
selling it or using it in a paid product or service is not. Stockfish, Lc0 and
the Lc0 and Maia networks are downloaded separately and keep their own licenses.
