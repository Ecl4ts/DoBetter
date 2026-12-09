# Third-party code

## Stockfish (`stockfish/`)

Stockfish 19 WebAssembly builds by Stockfish.js (Nathan Rugg), unmodified,
from the npm package `stockfish@19.0.1` (`bin/`):

- **Full** (`stockfish-19-single.js` and `.wasm`, ~99 MB): Stockfish 19 with
  its big NNUE network, single-threaded. This is the default engine. It is too
  big for git, so `node extension/fetch-stockfish.mjs` downloads it from npm
  and checks the SHA-256 values below; the release builds run it first.
- **Lite** (`stockfish-19-lite-single.js` and `.wasm`, ~1.8 MB): the small
  network. Kept in git; used when chosen in Settings, or when the full engine
  is missing or can't start.

- Engine license: **GNU GPL v3**, see `stockfish/Copying.txt`. Stockfish runs as
  a separate program in a Web Worker and talks to DoBetter only through the
  UCI text protocol. It is distributed alongside DoBetter, not linked into it.
- Source code: https://github.com/official-stockfish/Stockfish and
  https://github.com/nmrugg/stockfish.js (tag `v19.0.1`).

| File | SHA-256 |
| --- | --- |
| `stockfish-19-single.js` | `8071dee87312f74805a859de933e1a1ef465579ab1a51fbd597388cdce9d444d` |
| `stockfish-19-single.wasm` | `991bede2f253ebb08ff01fcc48270f4b9c8e66b12d5bd5f8d6f52eb3e3b3a740` |
| `stockfish-19-lite-single.js` | `ccb130d7ff29408531c47d859a49f91d59d4f482d05a53eb1a3231a4f624c91a` |
| `stockfish-19-lite-single.wasm` | `ee4f115bdb2d32cadf96cada104a05b5ec257d7ad6f57582190b49bc71f096de` |
| `Copying.txt` | `0b383d5a63da644f628d99c33976ea6487ed89aaa59f0b3257992deac1171e6b` |
| npm package `stockfish-19.0.1.tgz` | `c3695e2a3afbc61c6439c689cb8b95cec4627bcda407193f6b7c3a5702fac839` |

To update: change the package URL and the hashes in `fetch-stockfish.mjs`,
copy the new `lite-single` files and `Copying.txt` here, update `STOCKFISH` in
`panel/panel.js` and `ENGINE_NAMES` in `lib/engine.js` if the names change,
and update this table.
