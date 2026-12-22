## Downloads

| System | File |
| --- | --- |
| Windows 10/11 (64-bit) | `DoBetter-*-windows-x64.exe`: portable, no install needed |
| Chrome, Edge, Brave and other Chromium browsers | `DoBetter-*-chrome-extension.zip`: see **Browser extension** below |
| macOS (Apple Silicon) | `DoBetter-*-macos-arm64.zip` |
| Ubuntu / Debian / Mint | `chess-helper_*_amd64.deb`: `sudo apt install ./chess-helper_*.deb` |
| Fedora / RHEL / openSUSE | `chess-helper-*.x86_64.rpm`: `sudo dnf install ./chess-helper-*.rpm` |
| Arch / Manjaro / EndeavourOS | `chess-helper-*.pkg.tar.zst`: `sudo pacman -U chess-helper-*.pkg.tar.zst` |
| Any Linux (x86_64) | `DoBetter-*-x86_64.AppImage` (needs libfuse2), or `DoBetter-*-linux-x64.tar.gz` |
| Linux on ARM (arm64) | `chess-helper_*_arm64.deb` or `DoBetter-*-linux-arm64.tar.gz` |
| Source | `Source code (zip)` below |

`SHA256SUMS.txt` lists the checksum of every file.

## Browser extension

The extension works in Google Chrome and in Chromium-based browsers such as Brave and Microsoft Edge, on any system.

1. Download `DoBetter-*-chrome-extension.zip` and unzip it somewhere it can stay (the browser loads it from that folder).
2. Open your browser's extensions page: `chrome://extensions` in Chrome, `brave://extensions` in Brave, `edge://extensions` in Edge. Switch on **Developer mode**. This is only a browser setting.
3. Click **Load unpacked** and choose the unzipped folder.
4. Click the puzzle-piece (extensions) icon in the toolbar and pin **DoBetter**.
5. Open a game on lichess.org or chess.com and click the DoBetter icon (or press `Alt+Shift+C`). The panel opens beside the game, finds the board and draws the suggested move on it.

Shortcuts: `Alt+Shift+S` scans, `Alt+Shift+A` toggles auto-follow, `Alt+Shift+H` shows or hides the overlay. Keep the panel open while you play, and keep the whole board visible. School or work computers may block Developer mode for extensions. Firefox and Safari are not supported.

Stockfish 19 (full and lite, WebAssembly, GPLv3) is included unmodified as a separate program. Full is the default; choose Lite in Settings → Engine on a slow computer. Its license is in `vendor/stockfish/Copying.txt` and its source is at https://github.com/official-stockfish/Stockfish and https://github.com/nmrugg/stockfish.js.

## Windows

This is the main, fully tested build. Windows SmartScreen may warn because the exe is not code-signed: click **More info → Run anyway**.

## macOS and Linux builds are experimental

They start and run, but these features are Windows-only for now:

- **Global hotkeys** do nothing. Use the controls in the app window instead.
- **Sounds** are silent.
- **Stockfish auto-download** only fetches the Windows engine. The built-in engine works on every system.
- **Lc0** can't be downloaded from Settings. Install it with your package manager first; Settings then downloads the networks for Lc0 and Maia.
- The overlay is **not hidden from screen capture**, so it shows up in recordings and screenshots.

**Linux:** screen reading needs an **X11 session**. Under Wayland, log in with an "Xorg" / "X11" session instead.

**macOS:** the app is not signed or notarized. The first time, right-click the app and choose **Open**, or run `xattr -cr "DoBetter.app"`. Then allow it under **System Settings → Privacy & Security → Screen Recording** so it can see the board. Intel Macs are not supported by this build.
