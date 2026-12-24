# Changelog

DoBetter shows this file's newest section the first time a new version is opened, and uses it to describe updates. Keep each version under a `## <version>` heading, newest first.

## 26.4.1 — 2026-12-24

### Changes
- **Scores are from your side.** + now always means good for you. Up to 26.4.0 a score was White's, so with the black pieces a green +2.00 meant you were losing. This goes for the window, the move panel, the game review and the extension. The bar beside the board still shows White's share, and PGN files keep White's scores, as other chess programs expect.
- **Hint mode keeps the move secret everywhere.** The main window still showed the best move, its line and its arrow, and the status line named it (in the extension too). Settings → Overlay → *Show the score in hint mode* chooses whether the score and the evaluation bar stay visible on your turn.
- **Maia has its own switch.** Settings → Overlay → *Show Maia's guess at the opponent's move*. With Maia chosen as the engine, the guess used to show even when *Show the opponent's best reply* was off. The new switch starts on only if your settings already allowed advice on the opponent's turn.
- **Starting DoBetter twice brings the open window to the front**, instead of opening a second copy. Two copies could damage the settings file.
- **The last "Chess Helper" names are gone.** The log is now `dobetter.log` (the old one is carried over). On Linux the package and the command are now `dobetter`; the new package replaces `chess-helper`. On macOS, allow Screen Recording once more, because the app has a new identifier. If you pinned DoBetter to the Windows taskbar, you may have to pin it again.

### Fixes
- **A new game starts fresh.** When a game ended by resignation, on time or by an agreed draw, the next game with the same colours could keep the old game's lost castling rights and side to move, so castling was never suggested. DoBetter and the extension now see that a new game started, also when its first moves are already on the board, however early the last game ended. *Recalibrate* and *Fix pieces* on a new game's board start it fresh too.
- **Mates are green.** The move panel showed a forced win, such as M3, in grey.
- **A damaged settings file is kept.** If `config.json` can't be read, DoBetter still starts with default settings, but keeps the old file as `config.broken.json` instead of overwriting it.

## 26.4.0 — 2026-12-22

### Engines
- **Leela Chess Zero (Lc0).** DoBetter can now play with Lc0, a neural-network engine that runs on your graphics card (any card with DirectX 12). Press **Download…** under Settings → Engine → *Lc0* to install it, and pick a small, medium or large network. Lc0 uses your think time and ignores the depth setting. Its first answer after a start takes a few seconds, because the network has to load.
- **Maia.** Maia plays like people of a chosen Lichess rating, from 1100 to 1900. Pick it as the engine and DoBetter shows the move your opponent will likely play, with how likely it is. A game review shows what a player of that rating would most likely have played. Your own moves still come from the first engine in your order.
- **Choose the engine.** Settings → Engine has one list for all of them: *Auto (my order)*, *Stockfish*, *Lc0*, *Maia* and *Built-in*.
- **Engine priority.** Drag Stockfish, Lc0 and the built-in engine into the order you want. The top one is tried first, and the next takes over if it isn't installed or fails; the window says so when that happens.
- The eval bar, the move grades and the review's accuracy still come from Stockfish, so they stay comparable whichever engine you use. If Stockfish isn't installed, the eval bar shows Lc0's score.
- These engines are in the desktop app only. The browser extension keeps using Stockfish.

### Move grades
- **All ten grades, with icons.** Moves are now graded **Brilliant**, **Great**, **Best**, **Excellent**, **Good**, **Book**, **Inaccuracy**, **Mistake**, **Miss** or **Blunder**. Badges, the review's counts, its move list and its graph show an icon for each grade instead of a letter.
- **Brilliant** is a sound sacrifice: the best move (or close to it) that gives up material the opponent can take. **Great** is the only good move: Stockfish's choice when every other move is clearly worse. **Miss** is letting a short forced mate go, or handing back what the opponent's mistake just gave you, without losing the game.
- **A move that allows a forced mate is a Blunder,** even when you are far ahead. Before, a move that let the opponent mate could be graded Good or even Best, because a big lead looked almost the same as a lost position after it. When you are being mated anyway, only hurrying the mate costs.
- The review and the move badges now ask Stockfish for its two best lines, which the Great grade needs.

### Move feedback
- **The opponent's moves are rated too.** After the opponent moves, a badge on its square grades it from Brilliant to Blunder, and the panel says so, for example "Opponent: f6 · Blunder — e5 was best". This is now the default (*My moves and the opponent's*); choose *Only my moves* under Settings → Overlay → *Move feedback* (Settings → Practice in the extension) to go back.
- **Opponent blunder sound.** Settings → Sounds → *Opponent made a mistake or blunder* can play a sound when the opponent slips. Off by default.

### Look
- **Chess-piece texture.** The windows have a faint, widely spaced pattern of tiny chess pieces, like the small symbols moulded into a PlayStation 5 controller. Buttons, text fields and the board stay plain. The extension's panel has it too.

### Fixes
- **Which side is at the bottom, in any position.** DoBetter used to tell whose side of the board faced you from how the pieces stood, which says little in an endgame where kings and pawns have wandered, and could even turn the board back and forth. It now reads the board's own coordinates (the a–h and 1–8 along its edges) and, in the extension, asks the page which way the board is turned. These decide either way whenever they can be read; a piece standing on a labelled square doesn't change how its label reads, and a label that can't be made out is left out rather than guessed. Boards without coordinates are judged from the pawns, and the pieces turn such a board only once.
- **Your own choice is kept.** After you pick the colour at the bottom in Board setup, or turn the board with **Flip** (**Flip board** in the extension), DoBetter no longer turns it back. It follows again once the site turns its board.
- **The next game after a checkmate is picked up.** When a game or puzzle ended in mate and the next one appeared, DoBetter could keep showing the old final position and "Checkmate", because most squares (the empty ones) still matched it. Now a finished game gives way as soon as the board plainly shows other pieces, and the new game is read with you to move (the starting position always with White to move). In the extension too.
- **A position where one king is in check is picked up whichever side was set to move.** A new game or puzzle that opens with a check (for example, a pawn push against the king) was refused when the side to move left over from the last game was the wrong one, and DoBetter only said "Needs labelling" with 0 squares unrecognised. The king in check now decides whose move it is. When every square is read but the position still can't happen, DoBetter now says why. The extension does the same.
- **Pieces on a board shown with Black at the bottom are read the right way up.** DoBetter turns such a board round to read it, which stood the pieces on their heads, and the piece reader then took pieces such as white pawns for rooks. It now reads each piece the way it stands on screen, wrong pieces it learned that way are put right as it sees them again, and Board setup shows the pieces upright. The extension does the same.
- **Boards with a menu bar right above them are found properly.** In games such as RoChess, the board's dark frame runs into the menu bar above it, and Detect took both as the board: a tall box whose squares were half a square off from the pieces. Detect now only takes a square board and looks for it inside the box, a box saved that way is put right the next time DoBetter starts, and a small board picture in a pop-up over the board no longer replaces the board. The extension fits its board to the squares the same way.
- **The extension's Settings button works again.** The main page stayed on screen and Settings opened far below it, so it looked like nothing had happened. Settings now takes the main page's place.
- **Board setup picks the side for you.** When the board has coordinates, the Board setup window selects the colour at the bottom and the side you play.
- **A forced mate no longer drops to an ordinary score.** Stockfish only shows a mate once its search reaches it, so after each move the eval bar briefly showed a score like 10.5 instead of M11. Once a mate is found, the bar and the best move's score now keep it, counting down, for as long as the game follows the mating line. The bar shows the new search's score again if the winning side plays a different move.
- The desktop app no longer shows Stockfish's provisional scores, which it gives while it checks a move again during a search. The extension already left them out.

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
