// Package the extension: node build.mjs [output-dir] [file-name.zip]
// Writes DoBetter-Extension-<version>.zip (load it unpacked after
// unzipping, or upload it to the Chrome Web Store). No dependencies.
// Run node extension/fetch-stockfish.mjs first: the full engine isn't in git.

import { readFileSync, readdirSync, statSync, mkdirSync, writeFileSync } from "node:fs";
import { deflateRawSync, crc32 } from "node:zlib";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const SKIP = new Set(["tests", "node_modules", "build.mjs", "fetch-stockfish.mjs", "package.json", "package-lock.json", ".DS_Store"]);

function walk(dir, base = "") {
  const out = [];
  for (const name of readdirSync(dir).sort()) {
    if (SKIP.has(name) || name.startsWith(".")) continue;
    const full = path.join(dir, name);
    const rel = base ? `${base}/${name}` : name;
    if (statSync(full).isDirectory()) out.push(...walk(full, rel));
    else out.push([rel, full]);
  }
  return out;
}

function zip(files) {
  const chunks = [];
  const central = [];
  let offset = 0;
  // A fixed timestamp keeps the archive reproducible (2026-01-01 00:00).
  const time = 0;
  const date = ((2026 - 1980) << 9) | (1 << 5) | 1;
  for (const [name, full] of files) {
    const data = readFileSync(full);
    const packed = deflateRawSync(data, { level: 9 });
    const useDeflate = packed.length < data.length;
    const body = useDeflate ? packed : data;
    const crc = crc32(data);
    const nameBytes = Buffer.from(name, "utf8");
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(0x0800, 6); // UTF-8 names
    local.writeUInt16LE(useDeflate ? 8 : 0, 8);
    local.writeUInt16LE(time, 10);
    local.writeUInt16LE(date, 12);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(body.length, 18);
    local.writeUInt32LE(data.length, 22);
    local.writeUInt16LE(nameBytes.length, 26);
    local.writeUInt16LE(0, 28);
    chunks.push(local, nameBytes, body);
    const entry = Buffer.alloc(46);
    entry.writeUInt32LE(0x02014b50, 0);
    entry.writeUInt16LE(20, 4);
    entry.writeUInt16LE(20, 6);
    entry.writeUInt16LE(0x0800, 8);
    entry.writeUInt16LE(useDeflate ? 8 : 0, 10);
    entry.writeUInt16LE(time, 12);
    entry.writeUInt16LE(date, 14);
    entry.writeUInt32LE(crc, 16);
    entry.writeUInt32LE(body.length, 20);
    entry.writeUInt32LE(data.length, 24);
    entry.writeUInt16LE(nameBytes.length, 28);
    entry.writeUInt32LE(offset, 42);
    central.push(entry, nameBytes);
    offset += local.length + nameBytes.length + body.length;
  }
  const centralSize = central.reduce((n, b) => n + b.length, 0);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(files.length, 8);
  end.writeUInt16LE(files.length, 10);
  end.writeUInt32LE(centralSize, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...chunks, ...central, end]);
}

const manifest = JSON.parse(readFileSync(path.join(ROOT, "manifest.json"), "utf8"));
const outDir = path.resolve(process.argv[2] || path.join(ROOT, "..", "extension-dist"));
mkdirSync(outDir, { recursive: true });
const files = walk(ROOT);
// The project's license travels with the package (Stockfish's is in vendor/).
files.push(["LICENSE", path.join(ROOT, "..", "LICENSE")]);
for (const required of ["manifest.json", "background.js", "panel/panel.html", "content/overlay.js", "model/piece_model.bin", "vendor/stockfish/stockfish-19-lite-single.wasm"]) {
  if (!files.some(([name]) => name === required)) throw new Error(`Missing ${required}`);
}
for (const required of ["vendor/stockfish/stockfish-19-single.js", "vendor/stockfish/stockfish-19-single.wasm"]) {
  if (!files.some(([name]) => name === required)) {
    throw new Error(`Missing ${required}: run node extension/fetch-stockfish.mjs first`);
  }
}
const target = path.join(outDir, process.argv[3] || `DoBetter-Extension-${manifest.version}.zip`);
writeFileSync(target, zip(files));
console.log(`${target} (${files.length} files)`);
