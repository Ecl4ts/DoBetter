# Changelog

DoBetter shows this file's newest section the first time a new version is opened, and uses it to describe updates. Keep each version under a `## <version>` heading, newest first.

## 26.2.2 — 2026-12-09

### Chess Helper is now DoBetter
- **New name.** Chess Helper is now called DoBetter: in the app, the downloads (`DoBetter-<version>-…`) and the Linux app menu. Your settings, learned pieces and Stockfish downloads are kept, and updates from earlier versions install as usual.
- **New logo.** A white question mark on black, used for the app, the taskbar and tray, and the browser extension.

### Browser extension
- **Works in Chrome, Brave, Edge and other Chromium browsers.** The download is now `DoBetter-<version>-chrome-extension.zip`. Unzip it, open your browser's extensions page (`chrome://extensions`, `brave://extensions` or `edge://extensions`), turn on **Developer mode** and choose **Load unpacked**.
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
