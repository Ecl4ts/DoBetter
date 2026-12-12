# Changelog

DoBetter shows this file's newest section the first time a new version is opened, and uses it to describe updates. Keep each version under a `## <version>` heading, newest first.

## 26.3.0 — 2026-12-12

### Game review
- **Review game.** The new **Review game** button (or Ctrl+Alt+G) opens a review of the game so far: each side's accuracy, a count of best, excellent, good, book moves, inaccuracies, mistakes and blunders, and an evaluation graph. Click the graph or a move in the list to see it. Every inaccuracy, mistake and blunder shows the better move. Stockfish analyses the moves in the background, and the review fills in as it goes.
- **PGN.** **Copy PGN** and **Save PGN…** export the game with the opening, the evaluations and the move grades as comments, ready for Lichess or any chess program.

### While you play
- **Move feedback.** After your move, a badge on its square grades it, and a mistake or blunder names the better move in the panel and can play a sound (Settings → Sounds → *Mistake*). Settings → Overlay → *Move feedback* covers your moves, both sides' moves, or none.
- **Hint mode.** For practice, Settings → Overlay → *Hint mode* (or Ctrl+Alt+I) shows only the piece to move, or only says whether there's a tactic in the position, instead of the best move.
- **Opening names.** The panel and the main window name the opening (ECO code and name) from the Lichess openings list.
- **Evaluation bar.** A bar beside the board shows White's winning chances, with the score.
- **Endgame tablebases.** Point Settings → Engine → *Endgame tablebases* at a folder of Syzygy files and Stockfish plays those endgames perfectly. The panel shows **TB** when it uses them.

### Window and power
- **Follows the browser window.** When the browser window moves, the outline and arrows move with it. After a resize or a page zoom, DoBetter finds the board again and the game goes on. Turn it off under Settings → Capture → *Follow the browser window*.
- **Power saver.** While the browser is minimised or covered, the screen is not read and Stockfish doesn't think ahead on the opponent's turn. On battery, it doesn't think ahead and uses half the threads. Settings → Engine → *Power saver*.

### Also new
- **Avoid draws by repetition.** On your turn, DoBetter recommends a move that keeps the game going instead of repeating into a draw, unless every other move is clearly worse. When you are losing, the draw is still recommended.
- **Cache opening positions** (off by default). Keeps Stockfish's answers for the first moves of a game so a position that comes up again is answered at once.

### Browser extension
- **Review game**, **move feedback**, **hint mode**, **opening names**, the **evaluation bar** and the **power saver** now work in the browser extension too. The new **Game** card on the side panel names the opening and has the **Review game** and **Hints** buttons; the move panel on the page has **?** (hint mode) and **≡** (review) buttons. Both can also get a keyboard shortcut under Keyboard shortcuts → Change shortcuts.
- The review, the move badges and the eval bar use a second, small Stockfish (lite), so the main analysis is never interrupted. **Download PGN** saves the game as a file.
- **Power saver** in the extension: while the side panel is hidden, the board isn't read and Stockfish doesn't think ahead on the opponent's turn. On battery, it doesn't think ahead.
- Endgame tablebases and following the browser window are desktop-only: the extension already follows the page, and its Stockfish can't read tablebase files.

### Fixes
- Dragging a piece in the browser no longer stutters while the engine is running.

## 26.2.2 — 2026-12-09

### Chess Helper is now DoBetter
- **New name.** Chess Helper is now called DoBetter: in the app, the downloads (`DoBetter-<version>-…`) and the Linux app menu. Updates from earlier versions install as usual.
- **New settings folder.** Settings now live in `%APPDATA%\DoBetter` (`~/.dobetter` on macOS and Linux). On the first start, DoBetter copies everything from the old `ChessHelper` folder (settings, learned pieces, sounds, Stockfish downloads), then asks whether to delete the old folder. Nothing is deleted without your OK.
- **New logo.** A white question mark on black, used for the app, the taskbar and tray, and the browser extension.

### Stockfish downloads
- **Choose which Stockfish to download.** Settings → Engine has a **Download for** list with every official build: Windows x86-64 and ARM64, Linux x86-64, ARM64 and RISC-V 64, and macOS. The one for your computer is picked for you (including Windows on ARM), and you can choose another.
- The Stockfish download now works on macOS and Linux too, not just Windows.

### Browser extension
- **Works in Chrome, Brave, Edge and other Chromium browsers.** The download is now `DoBetter-<version>-chrome-extension.zip`. Unzip it, open your browser's extensions page (`chrome://extensions`, `brave://extensions` or `edge://extensions`), turn on **Developer mode** and choose **Load unpacked**.
- **Full Stockfish 19.** The extension now runs the full Stockfish 19 with its big network instead of the lite one, so its moves and evaluations match desktop Stockfish much more closely. On a slow computer, choose **Lite** in Settings → Engine; if the full engine can't start, DoBetter switches to lite by itself. The download is larger because of it (about 99 MB of engine).
- Messages in the panel talk about "your browser" instead of only Chrome.

### Linux
- **Install script.** `packaging/linux/install.sh` installs the right `.deb` (x86_64 or arm64) on Debian, Ubuntu and other apt-based systems.

## 26.2.1 — 2026-12-08

### ChromeOS
- **Chromebook download.** From this release on, every release includes `Chess-Helper-<version>-chromeos.zip`, the Chess Helper Chrome extension. Unzip it and add it in `chrome://extensions` with **Load unpacked**. It reads the board in your tab, follows the game and draws Stockfish's move on the page.
- **ARM Linux builds.** `.deb` and `.tar.gz` for arm64, for ARM Chromebooks running Linux and other ARM computers.

### Fixes
- The update check ignores releases that are not desktop versions.

## 26.2.0 — 2026-12-08

### Faster answers
- **Thinks on the opponent's turn.** While they think, Stockfish prepares answers to their three most likely replies. If they play one of them, the best move appears almost instantly. Turn it off under Settings → Engine → *Think ahead on the opponent's turn*.
- **No extra scan delay.** The optional 0.4 s wait after the board stops moving is removed once. Motion detection already waits for pieces to settle. You can still set a delay again in Settings.
- **One line when only one arrow is drawn.** If the overlay shows *Best move only* and candidate moves are off, Stockfish searches a single line. It reaches the same depth about 40% faster.

### New
- **Automatic updates.** Chess Helper checks GitHub for a new version on startup and can download and install it for you (Windows). On macOS and Linux it opens the download page.
- **What's new pop-up.** It shows this changelog once after each update.
- **License.** Chess Helper is now under the MIT License with a non-commercial condition (see `LICENSE`).

### ChromeOS (late addition)
The ChromeOS port was meant to ship with this update but missed the release. It is added now; from 26.2.1 on, the ChromeOS download (`Chess-Helper-<version>-chromeos.zip`) is part of every release.
- **Chess Helper for Chrome.** A Chrome extension that runs on ChromeOS (and in Chrome anywhere). It reads the board in your tab, follows the game with the same legal-move tracking and piece recognition as the desktop app, and draws Stockfish's move on the page. Stockfish 19 (lite, WebAssembly) runs inside Chrome.
- Side panel with the board preview, evaluation, castling, FEN and engine controls. The piece-checking dialog, sounds and thinking on the opponent's turn work as on the desktop.
- Shortcuts: `Alt+Shift+C` opens the panel, `Alt+Shift+S` scans, `Alt+Shift+A` toggles auto-follow, `Alt+Shift+H` shows or hides the overlay. More can be set at `chrome://extensions/shortcuts`.
- **Linux on ChromeOS.** `packaging/chromeos/install.sh` installs the desktop app in ChromeOS's Linux environment, and arm64 Linux builds (`.deb`, `.tar.gz`) for ARM Chromebooks are added from the next release on. The Linux app only sees Linux windows, so use the extension for chess in Chrome.
- The update check now ignores the extension's releases.

## 26.1.0 — 2026-12-07

- Versions now follow the *year.feature.fix* scheme.
- New overlay buttons: **auto-detect board**, **swap side** and **keybinds**.
- The keybinds panel lists every hotkey and has a close button.
- Added a swap-side hotkey and button to the main window.
- The board outline now glows.
- Added a **Download Stockfish** button to the engine settings.

## Earlier versions

- The first releases (1.x, before the version scheme changed). Chess Helper reads the board from the screen, tracks the game and draws Stockfish's best move on an overlay.
- Builds for Windows, macOS and Linux.
