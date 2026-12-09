// Download the full Stockfish 19 engine (WebAssembly, ~99 MB) into
// vendor/stockfish/. It is too big to keep in git, so the release builds run
// this first. Every file is checked against the SHA-256 below.
//
//   node extension/fetch-stockfish.mjs
//
// The lite engine (stockfish-19-lite-single.*) is kept in git; it is the
// fallback when the full engine is missing or can't start.

import { createHash } from "node:crypto";
import { existsSync, readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import path from "node:path";
import { fileURLToPath } from "node:url";

const PACKAGE = "https://registry.npmjs.org/stockfish/-/stockfish-19.0.1.tgz";
const PACKAGE_SHA256 = "c3695e2a3afbc61c6439c689cb8b95cec4627bcda407193f6b7c3a5702fac839";
const FILES = {
  "stockfish-19-single.js": "8071dee87312f74805a859de933e1a1ef465579ab1a51fbd597388cdce9d444d",
  "stockfish-19-single.wasm": "991bede2f253ebb08ff01fcc48270f4b9c8e66b12d5bd5f8d6f52eb3e3b3a740",
};

const DIR = path.join(path.dirname(fileURLToPath(import.meta.url)), "vendor", "stockfish");
const sha256 = (data) => createHash("sha256").update(data).digest("hex");

function present() {
  return Object.entries(FILES).every(([name, hash]) => {
    const file = path.join(DIR, name);
    return existsSync(file) && sha256(readFileSync(file)) === hash;
  });
}

/** The files of a .tar archive: { name: Buffer }. */
function untar(tar) {
  const out = {};
  for (let at = 0; at + 512 <= tar.length; ) {
    const header = tar.subarray(at, at + 512);
    if (header.every((b) => b === 0)) break;
    const field = (start, length) => header.subarray(start, start + length).toString("utf8").replace(/\0.*$/s, "");
    const name = [field(345, 155), field(0, 100)].filter(Boolean).join("/");
    const size = parseInt(field(124, 12).trim() || "0", 8);
    const type = field(156, 1);
    at += 512;
    if (type === "0" || type === "") out[name] = tar.subarray(at, at + size);
    at += Math.ceil(size / 512) * 512;
  }
  return out;
}

if (present()) {
  console.log("Full Stockfish 19 is already in vendor/stockfish/.");
} else {
  console.log(`Downloading ${PACKAGE}`);
  const response = await fetch(PACKAGE);
  if (!response.ok) throw new Error(`Download failed: HTTP ${response.status}`);
  const archive = Buffer.from(await response.arrayBuffer());
  if (sha256(archive) !== PACKAGE_SHA256) throw new Error("The downloaded package does not match the expected SHA-256.");
  const files = untar(gunzipSync(archive));
  mkdirSync(DIR, { recursive: true });
  for (const [name, hash] of Object.entries(FILES)) {
    const data = files[`package/bin/${name}`];
    if (!data) throw new Error(`${name} is missing from the package.`);
    if (sha256(data) !== hash) throw new Error(`${name} does not match the expected SHA-256.`);
    writeFileSync(path.join(DIR, name), data);
    console.log(`  ${name} (${(data.length / 1048576).toFixed(1)} MB)`);
  }
}
