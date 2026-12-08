## Downloads

| System | File |
| --- | --- |
| Windows 10/11 (64-bit) | `Chess-Helper-*-windows-x64.exe`: portable, no install needed |
| macOS (Apple Silicon) | `Chess-Helper-*-macos-arm64.zip` |
| Ubuntu / Debian / Mint | `chess-helper_*_amd64.deb`: `sudo apt install ./chess-helper_*.deb` |
| Fedora / RHEL / openSUSE | `chess-helper-*.x86_64.rpm`: `sudo dnf install ./chess-helper-*.rpm` |
| Arch / Manjaro / EndeavourOS | `chess-helper-*.pkg.tar.zst`: `sudo pacman -U chess-helper-*.pkg.tar.zst` |
| Any Linux (x86_64) | `Chess-Helper-*-x86_64.AppImage` (needs libfuse2), or `Chess-Helper-*-linux-x64.tar.gz` |
| Linux on ARM (arm64), e.g. ARM Chromebooks | `chess-helper_*_arm64.deb` or `Chess-Helper-*-linux-arm64.tar.gz` |
| ChromeOS | Use the **Chess Helper Chrome extension** (its own `extension-v*` release). The Linux build also runs in ChromeOS's Linux environment, but only sees Linux windows. |
| Source | `Source code (zip)` below |

`SHA256SUMS.txt` lists the checksum of every file.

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
