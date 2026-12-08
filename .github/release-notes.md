## Downloads

| System | File |
| --- | --- |
| Windows 10/11 (64-bit) | `Chess-Helper-*-windows-x64.exe`: portable, no install needed |
| ChromeOS (Chromebook) | `Chess-Helper-*-chromeos.zip`: see **ChromeOS** below |
| macOS (Apple Silicon) | `Chess-Helper-*-macos-arm64.zip` |
| Ubuntu / Debian / Mint | `chess-helper_*_amd64.deb`: `sudo apt install ./chess-helper_*.deb` |
| Fedora / RHEL / openSUSE | `chess-helper-*.x86_64.rpm`: `sudo dnf install ./chess-helper-*.rpm` |
| Arch / Manjaro / EndeavourOS | `chess-helper-*.pkg.tar.zst`: `sudo pacman -U chess-helper-*.pkg.tar.zst` |
| Any Linux (x86_64) | `Chess-Helper-*-x86_64.AppImage` (needs libfuse2), or `Chess-Helper-*-linux-x64.tar.gz` |
| Linux on ARM (arm64) | `chess-helper_*_arm64.deb` or `Chess-Helper-*-linux-arm64.tar.gz` |
| Source | `Source code (zip)` below |

`SHA256SUMS.txt` lists the checksum of every file.

## ChromeOS

1. Download `Chess-Helper-*-chromeos.zip` and open it in the **Files** app. Copy the folder inside it to **My files**.
2. In Chrome, go to `chrome://extensions` and switch on **Developer mode** (top right). This is only a Chrome setting; it does not change your Chromebook.
3. Click **Load unpacked** and choose the folder you copied.
4. Click the puzzle-piece icon in the toolbar and pin **Chess Helper**.
5. Open a game on lichess.org or chess.com and click the Chess Helper icon (or press `Alt+Shift+C`). The panel opens beside the game, finds the board and draws the suggested move on it.

Shortcuts: `Alt+Shift+S` scans, `Alt+Shift+A` toggles auto-follow, `Alt+Shift+H` shows or hides the overlay. Keep the panel open while you play, and keep the whole board visible. School or work Chromebooks may block Developer mode for extensions.

Stockfish 19 (lite, WebAssembly, GPLv3) is included unmodified as a separate program; its license is in `vendor/stockfish/Copying.txt` and its source is at https://github.com/official-stockfish/Stockfish and https://github.com/nmrugg/stockfish.js.

## Windows

This is the main, fully tested build. Windows SmartScreen may warn because the exe is not code-signed: click **More info → Run anyway**.

## macOS and Linux builds are experimental

They start and run, but these features are Windows-only for now:

- **Global hotkeys** do nothing. Use the controls in the app window instead.
- **Sounds** are silent.
- **Stockfish auto-download** only fetches the Windows engine. The built-in engine works on every system.
- The overlay is **not hidden from screen capture**, so it shows up in recordings and screenshots.

**Linux:** screen reading needs an **X11 session**. Under Wayland, log in with an "Xorg" / "X11" session instead.

**macOS:** the app is not signed or notarized. The first time, right-click the app and choose **Open**, or run `xattr -cr "Chess Helper.app"`. Then allow it under **System Settings → Privacy & Security → Screen Recording** so it can see the board. Intel Macs are not supported by this build.
