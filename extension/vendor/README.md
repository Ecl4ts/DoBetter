# Third-party code

## Stockfish (`stockfish/`)

Stockfish 19, "lite, single-threaded" WebAssembly build by Stockfish.js
(Nathan Rugg), unmodified, from the npm package `stockfish@19.0.1`
(`bin/stockfish-19-lite-single.js` and `.wasm`).

- Engine license: **GNU GPL v3**, see `stockfish/Copying.txt`. Stockfish runs as
  a separate program in a Web Worker and talks to Chess Helper only through the
  UCI text protocol. It is distributed alongside Chess Helper, not linked into it.
- Source code: https://github.com/official-stockfish/Stockfish and
  https://github.com/nmrugg/stockfish.js (tag `v19.0.1`).

| File | SHA-256 |
| --- | --- |
| `stockfish-19-lite-single.js` | `ccb130d7ff29408531c47d859a49f91d59d4f482d05a53eb1a3231a4f624c91a` |
| `stockfish-19-lite-single.wasm` | `ee4f115bdb2d32cadf96cada104a05b5ec257d7ad6f57582190b49bc71f096de` |
| `Copying.txt` | `0b383d5a63da644f628d99c33976ea6487ed89aaa59f0b3257992deac1171e6b` |

To update: `npm pack stockfish@<version>`, copy the two `lite-single` files and
`Copying.txt` here, rename `STOCKFISH` in `panel/panel.js` and `ENGINE_NAME` in
`lib/engine.js` if the file names change, and update this table.
