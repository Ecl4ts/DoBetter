// Which colour a chess site shows at the bottom, read from the board's
// coordinate labels. Port of chess_helper/coordinates.py.
//
// Most sites print the files (a-h) along the bottom row and the ranks (1-8)
// down one side, small, in a corner of each square and in the colour of the
// other kind of square. Their shapes give the orientation away without
// recognising a single piece, which matters in endgames where the pieces
// have wandered and no longer show whose side is whose:
//
// * b, d, f and h rise above a, c, e and g, and g alone hangs below the line;
// * "1" is the narrowest digit.
//
// The reader works on the screen image of the board (before any turning) and
// answers only when the labels agree clearly; boards without coordinates, or
// with coordinates outside the board, give null. In each corner it takes the
// mark nearest the corner itself, so a piece standing on a labelled square
// doesn't change the label's shape, and it lets one letter that is still off
// (half hidden) pass, but no more: a wrong answer would turn the board against
// the user, while no answer only leaves the pieces to decide.

import { roundHalfEven } from "./imgproc.js";

const BOX_W = 0.36; // the corner box searched, as a fraction of a square
const BOX_H = 0.4;
const MAX_GLYPH = 0.32; // a label is smaller than this fraction of a square
const MIN_BOARD = 160; // below this many pixels the labels are too small to read

function medianOf(values) {
  const sorted = Float64Array.from(values).sort();
  const n = sorted.length;
  if (!n) return 0;
  return n % 2 ? sorted[(n - 1) / 2] : (sorted[n / 2 - 1] + sorted[n / 2]) / 2;
}

/** Median colour of the light and dark squares, sampled near the top middle
 * of each square where neither labels nor most pieces reach. */
function squareColours(img) {
  const { width: w, height: h, channels, data } = img;
  const sh = h / 8;
  const sw = w / 8;
  const light = [[], [], []];
  const dark = [[], [], []];
  for (let r = 0; r < 8; r++) {
    for (let c = 0; c < 8; c++) {
      const y0 = Math.floor(r * sh + sh * 0.03);
      const y1 = Math.min(h, Math.floor(r * sh + sh * 0.1) + 1);
      const x0 = Math.floor(c * sw + sw * 0.38);
      const x1 = Math.min(w, Math.floor(c * sw + sw * 0.62) + 1);
      const patch = [[], [], []];
      for (let y = y0; y < y1; y++) {
        for (let x = x0; x < x1; x++) {
          const p = (y * w + x) * channels;
          patch[0].push(data[p]);
          patch[1].push(data[p + 1]);
          patch[2].push(data[p + 2]);
        }
      }
      const target = (r + c) % 2 === 0 ? light : dark;
      for (let k = 0; k < 3; k++) target[k].push(medianOf(patch[k]));
    }
  }
  return [light.map(medianOf), dark.map(medianOf)];
}

class Reader {
  constructor(img, light, dark) {
    this.img = img;
    this.w = img.width;
    this.h = img.height;
    this.sh = this.h / 8;
    this.sw = this.w / 8;
    this.light = light;
    this.axis = [dark[0] - light[0], dark[1] - light[1], dark[2] - light[2]];
    this.span2 = this.axis[0] ** 2 + this.axis[1] ** 2 + this.axis[2] ** 2;
    this.minArea = Math.max(3, Math.floor(0.0003 * this.sh * this.sw));
    this.mergeGap = Math.max(1, roundHalfEven(0.02 * Math.min(this.sh, this.sw)));
  }

  /** The label in one corner ("TL", "TR", "BL", "BR") of square (r, c) on
   * screen, if any: the mark nearest that corner of the square, so the edges
   * of a piece reaching into the corner are never mistaken for part of it. */
  glyph(r, c, corner) {
    const { sh, sw, light, axis, span2 } = this;
    const right = corner[1] === "R";
    const low = corner[0] === "B";
    const x0 = c * sw + (right ? sw * (1 - BOX_W) : 0);
    const y0 = r * sh + (low ? sh * (1 - BOX_H) : 0);
    const x0i = Math.max(0, roundHalfEven(x0));
    const y0i = Math.max(0, roundHalfEven(y0));
    const x1i = Math.min(this.w, roundHalfEven(x0 + sw * BOX_W));
    const y1i = Math.min(this.h, roundHalfEven(y0 + sh * BOX_H));
    if (x1i - x0i < 3 || y1i - y0i < 3) return null;
    const bw = x1i - x0i;
    const bh = y1i - y0i;
    const { data, channels } = this.img;
    const lightSquare = (r + c) % 2 === 0;
    const mask = new Uint8Array(bw * bh);
    for (let y = 0; y < bh; y++) {
      for (let x = 0; x < bw; x++) {
        const p = ((y0i + y) * this.w + x0i + x) * channels;
        const d0 = data[p] - light[0];
        const d1 = data[p + 1] - light[1];
        const d2 = data[p + 2] - light[2];
        // Position along the light -> dark colour axis (0 = light, 1 = dark)
        // and distance from that axis, in units of the axis length.
        const t = (d0 * axis[0] + d1 * axis[1] + d2 * axis[2]) / span2;
        const perp = Math.sqrt(Math.max(d0 * d0 + d1 * d1 + d2 * d2 - t * t * span2, 0) / span2);
        // A light square carries a dark label, a dark square a light one.
        const inside = lightSquare ? t > 0.55 && t < 1.8 : t > -0.8 && t < 0.45;
        if (inside && perp < 0.3) mask[y * bw + x] = 1;
      }
    }
    // 8-connected components, as [x0, y0, x1, y1, area].
    const seen = new Uint8Array(bw * bh);
    const stack = [];
    const parts = [];
    for (let start = 0; start < mask.length; start++) {
      if (!mask[start] || seen[start]) continue;
      let area = 0;
      let minX = bw;
      let minY = bh;
      let maxX = -1;
      let maxY = -1;
      seen[start] = 1;
      stack.push(start);
      while (stack.length) {
        const i = stack.pop();
        area += 1;
        const x = i % bw;
        const y = (i - x) / bw;
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
        for (let dy = -1; dy <= 1; dy++) {
          const ny = y + dy;
          if (ny < 0 || ny >= bh) continue;
          for (let dx = -1; dx <= 1; dx++) {
            const nx = x + dx;
            if (nx < 0 || nx >= bw) continue;
            const j = ny * bw + nx;
            if (mask[j] && !seen[j]) {
              seen[j] = 1;
              stack.push(j);
            }
          }
        }
      }
      const cw = maxX - minX + 1;
      const ch = maxY - minY + 1;
      if (cw >= 0.7 * bw || ch >= 0.7 * bh) continue; // a grid line or border, not a glyph
      const innerX = right ? minX <= 0 : minX + cw >= bw;
      const innerY = low ? minY <= 0 : minY + ch >= bh;
      if (innerX || innerY) continue; // reaches in from the middle of the square: a piece
      parts.push([minX, minY, maxX, maxY, area]);
    }
    const cornerGap = (p) => Math.hypot(right ? bw - 1 - p[2] : p[0], low ? bh - 1 - p[3] : p[1]);
    let seed = null;
    let seedGap = Infinity;
    for (const p of parts) {
      if (p[4] < this.minArea) continue;
      const gap = cornerGap(p);
      if (gap < seedGap || (gap === seedGap && p[4] > seed[4])) {
        seed = p;
        seedGap = gap;
      }
    }
    if (seed === null) return null;
    const box = seed.slice(0, 4);
    let ink = seed[4];
    const rest = parts.filter((p) => p !== seed);
    let grown = true;
    while (grown) {
      // pieces of the same glyph split by anti-aliasing
      grown = false;
      for (let k = 0; k < rest.length; k++) {
        const p = rest[k];
        const dx = Math.max(0, p[0] - box[2] - 1, box[0] - p[2] - 1);
        const dy = Math.max(0, p[1] - box[3] - 1, box[1] - p[3] - 1);
        if (dx <= this.mergeGap && dy <= this.mergeGap) {
          box[0] = Math.min(box[0], p[0]);
          box[1] = Math.min(box[1], p[1]);
          box[2] = Math.max(box[2], p[2]);
          box[3] = Math.max(box[3], p[3]);
          ink += p[4];
          rest.splice(k, 1);
          k -= 1;
          grown = true;
        }
      }
    }
    const width = box[2] - box[0] + 1;
    const height = box[3] - box[1] + 1;
    if (height < 3 || height > MAX_GLYPH * sh || width > MAX_GLYPH * sw) return null;
    return { ink, top: box[1], bottom: box[3], width, height };
  }
}

/** Whether the file letters read left to right fit one orientation: the tall
 * letters (b, d, f, h) reach clearly higher than the short ones (a, c, e), all
 * stand on one line, and g doesn't sit above it. One letter may be off (half
 * hidden by a piece); the rest must fit. */
function lettersFit(known, tall, gCol) {
  const tallG = tall.filter((c) => known.has(c)).map((c) => known.get(c));
  const shortG = [...known.keys()].filter((c) => !tall.includes(c) && c !== gCol).map((c) => known.get(c));
  if (tallG.length < 2 || shortG.length < 2) return false;
  const both = tallG.concat(shortG);
  const size = medianOf(both.map((g) => g.height));
  const tol = Math.max(1, 0.12 * size);
  const high = medianOf(tallG.map((g) => g.top));
  const lowTop = medianOf(shortG.map((g) => g.top));
  if (lowTop - high < Math.max(1.5, 0.15 * size)) return false;
  const mid = (high + lowTop) / 2;
  const base = medianOf(both.map((g) => g.bottom));
  let off = tallG.filter((g) => g.top >= mid || Math.abs(g.bottom - base) > tol).length;
  off += shortG.filter((g) => g.top <= mid || Math.abs(g.bottom - base) > tol).length;
  if (known.has(gCol) && known.get(gCol).bottom < base - tol) off += 1;
  return off <= 1 && both.length - off >= 5;
}

/** +1 when the file letters run a ... h (White at the bottom), -1 for h ... a
 * (Black), 0 when they don't clearly fit one or the other. */
function filesVerdict(glyphs) {
  const known = new Map();
  glyphs.forEach((g, c) => g && known.set(c, g));
  if (known.size < 6) return 0;
  const white = lettersFit(known, [1, 3, 5, 7], 6);
  const black = lettersFit(known, [0, 2, 4, 6], 1);
  return white && !black ? 1 : black && !white ? -1 : 0;
}

/** +1 when "1" is at the bottom (White at the bottom), -1 when it is at the
 * top, 0 when the digits don't say. "1" is the narrowest digit. */
function ranksVerdict(glyphs) {
  const known = glyphs.filter(Boolean);
  if (known.length < 6) return 0;
  const size = medianOf(known.map((g) => g.height));
  const digits = [];
  glyphs.forEach((g, r) => {
    if (g && Math.abs(g.height - size) <= Math.max(1, 0.2 * size)) digits.push([g.width, r]);
  });
  if (digits.length < 6) return 0; // not one column of same-sized digits
  digits.sort((x, y) => x[0] - y[0] || x[1] - y[1]);
  const [narrow, row] = digits[0];
  const second = digits[1][0];
  const others = digits.slice(1).map((d) => d[0]);
  if (narrow > 0.7 * second || Math.max(...others) > 1.6 * Math.min(...others)) return 0;
  return row === 7 ? 1 : row === 0 ? -1 : 0;
}

/** The verdict all readings that have one share, 0 when they conflict. */
function agree(verdicts) {
  const found = new Set(verdicts.filter(Boolean));
  return found.size === 1 ? [...found][0] : 0;
}

/** Evidence from the coordinate labels: positive for White at the bottom of
 * the screen, negative for Black, 0 when there is nothing to read or the
 * labels disagree. The file letters count 2 and decide; the rank digits count
 * 1 and only confirm them (or, disagreeing, cancel them).
 * ``img`` is {width, height, channels, data} with RGB or RGBA pixels. */
export function coordinateVotes(img) {
  if (!img || !img.data || (img.channels ?? 0) < 3) return 0;
  const { width: w, height: h } = img;
  if (Math.min(w, h) < MIN_BOARD || Math.abs(h - w) > 0.08 * Math.max(w, h)) return 0;
  const [light, dark] = squareColours(img);
  const reader = new Reader(img, light, dark);
  if (reader.span2 < 40 ** 2) return 0; // the squares are too alike to tell a label from its square
  const files = agree(
    ["BL", "BR"].map((corner) => filesVerdict(Array.from({ length: 8 }, (_, c) => reader.glyph(7, c, corner)))),
  );
  const ranks = agree(
    [
      [0, "TL"],
      [0, "BL"],
      [7, "TR"],
      [7, "BR"],
    ].map(([col, corner]) => ranksVerdict(Array.from({ length: 8 }, (_, r) => reader.glyph(r, col, corner)))),
  );
  if (files && ranks && files !== ranks) return 0;
  return 2 * files + ranks;
}

/** True when the labels show White at the bottom of the screen, false for
 * Black, null when they can't be read (no labels, or unclear). */
export function readCoordinates(img) {
  const votes = coordinateVotes(img);
  if (votes >= 2) return true;
  if (votes <= -2) return false;
  return null;
}
