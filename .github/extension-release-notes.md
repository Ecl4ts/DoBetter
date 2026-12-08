## Install on ChromeOS (or any Chrome)

1. Download `Chess-Helper-Extension-*.zip` below and unzip it (on ChromeOS: open it in the Files app and copy the folder out, for example to **My files**).
2. Open `chrome://extensions`, turn on **Developer mode** (top right).
3. Click **Load unpacked** and pick the unzipped folder.
4. Pin Chess Helper to the toolbar. Open a chess game and click the icon. The side panel opens and looks for the board.

To update, unzip the new version over the old folder and click the reload arrow on the extension's card in `chrome://extensions`. Your settings and learned pieces are kept.

## Using it

- **Auto-detect** finds the board. On lichess.org and chess.com it happens when the panel opens. Elsewhere, press Auto-detect or **Select board** and drag a rectangle around the 8×8 squares.
- The move arrow and the move panel are drawn on the page. **Only show advice on my turn** is on by default.
- Shortcuts: `Alt+Shift+C` opens the panel, `Alt+Shift+S` scans, `Alt+Shift+A` toggles auto-follow, `Alt+Shift+H` shows or hides the overlay. Set the others at `chrome://extensions/shortcuts`.
- Keep the panel open while you play: it does the reading and runs Stockfish.

## Known limits

- The whole board must be visible in the tab. Chrome only lets an extension capture the visible tab, about twice a second.
- To read the board without the arrow in the way, the arrow is hidden for a moment during each capture. You may see it blink when the board changes.
- Chrome pages, the Chrome Web Store and boards inside iframes can't be read.

## Files

| File | |
| --- | --- |
| `Chess-Helper-Extension-*.zip` | The extension. Load it unpacked as above. |
| `SHA256SUMS.txt` | Checksums |

Stockfish 19 (lite, WebAssembly, GPLv3) is included unmodified as a separate program. Its license is in `vendor/stockfish/Copying.txt`, and its source is at https://github.com/official-stockfish/Stockfish and https://github.com/nmrugg/stockfish.js. Chess Helper itself is under the MIT License with a non-commercial condition (`LICENSE`).

This tool is meant for analysis and practice. Follow the rules of the site you play on.
