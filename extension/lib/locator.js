// Board scoring, grid snapping and warping. Port of chess_helper/board_locator.py.

import { crop, grayU8, makeImage, resizeArea, resizeCubic, rotate180, sobel } from "./imgproc.js";

export const BOARD_PIXELS = 512;

/** Crop ``rect`` from ``image`` and scale it to the canonical 512 x 512 board. */
export function warpBoard(image, rect) {
  let [x, y, w, h] = rect.map((v) => Math.trunc(v));
  x = Math.max(0, x);
  y = Math.max(0, y);
  w = Math.max(1, Math.min(w, image.width - x));
  h = Math.max(1, Math.min(h, image.height - y));
  const part = crop(image, x, y, w, h);
  return part.height > BOARD_PIXELS
    ? resizeArea(part, BOARD_PIXELS, BOARD_PIXELS)
    : resizeCubic(part, BOARD_PIXELS, BOARD_PIXELS);
}

export function canonicalBoard(board, flipped) {
  return flipped ? rotate180(board) : board;
}

function median(values) {
  const sorted = Float64Array.from(values).sort();
  const n = sorted.length;
  if (!n) return 0;
  return n % 2 ? sorted[n >> 1] : (sorted[(n >> 1) - 1] + sorted[n >> 1]) / 2;
}

/** How much an image looks like an 8x8 chessboard (about 2.2+ for a real one). */
export function gridScore(warped) {
  if (warped.width < 64 || warped.height < 64) return 0;
  const size = 256;
  const img = resizeArea(warped, size, size);
  const g8 = grayU8(img);
  const gray = makeImage(size, size, 1, Float32Array);
  for (let i = 0; i < g8.data.length; i++) gray.data[i] = g8.data[i];
  const [gxImg, gyImg] = sobel(gray);
  const gx = gxImg.data.map(Math.abs);
  const gy = gyImg.data.map(Math.abs);
  const px = new Float64Array(size);
  const py = new Float64Array(size);
  let dense = 0;
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const i = y * size + x;
      px[x] += gx[i] / size;
      py[y] += gy[i] / size;
      if (gx[i] + gy[i] > 60) dense += 1;
    }
  }
  const cell = size / 8;
  const lineScore = (profile) => {
    let base = 0;
    for (const v of profile) base += v;
    base = base / profile.length + 1e-6;
    let peaks = 0;
    for (let i = 0; i < 9; i++) {
      const pos = i * cell;
      const lo = Math.max(0, pos - 3);
      const hi = Math.min(size, pos + 4);
      let m = -Infinity;
      for (let j = lo; j < hi; j++) m = Math.max(m, profile[j]);
      peaks += m;
    }
    return peaks / 9 / base;
  };
  const lx = lineScore(px);
  const ly = lineScore(py);

  // Alternating square colours.
  const cells = [];
  for (let r = 0; r < 8; r++) {
    for (let c = 0; c < 8; c++) {
      let s = 0;
      for (let y = r * cell; y < (r + 1) * cell; y++) for (let x = c * cell; x < (c + 1) * cell; x++) s += gray.data[y * size + x];
      cells.push(s / (cell * cell));
    }
  }
  const a = [];
  const b = [];
  for (let r = 0; r < 8; r++) for (let c = 0; c < 8; c++) ((r + c) % 2 === 0 ? a : b).push(cells[r * 8 + c]);
  const contrast = Math.abs(median(a) - median(b));
  const colourScore = Math.min(1.5, contrast / 26);
  const edgeDensity = dense / (size * size);
  const grid = (lx + ly) / 2;
  return Math.max(0, grid - 1) * 1.4 + colourScore * 1.8 + Math.min(0.5, edgeDensity * 4);
}

function smoothProfile(profile) {
  const n = profile.length;
  const prof = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    // np.convolve(mode="same") with a symmetric kernel, zero padded.
    prof[i] = 0.5 * profile[i] + 0.25 * (i > 0 ? profile[i - 1] : 0) + 0.25 * (i < n - 1 ? profile[i + 1] : 0);
  }
  return prof;
}

function fitLines(profile, start, step, search) {
  const n = profile.length;
  const prof = smoothProfile(profile);
  let best = [start, step, -1];
  for (let ds = -1.5; ds <= 1.5001; ds += 0.125) {
    const s = step + ds;
    if (s <= 4) continue;
    for (let dx = -search; dx <= search; dx++) {
      const x0 = start + dx;
      const first = roundHalfEvenInt(x0 + s);
      const last = roundHalfEvenInt(x0 + 7 * s);
      if (first < 0 || last >= n) continue;
      let score = 0;
      for (let k = 1; k <= 7; k++) score += prof[roundHalfEvenInt(x0 + k * s)];
      score /= 7;
      if (score > best[2]) best = [x0, s, score];
    }
  }
  return best;
}

/** Best [offset, step, score] for 7 evenly spaced grid lines, the board's
 * edge anywhere from ``lo`` to ``hi`` and the step from ``sLo`` to ``sHi``. */
function fitLinesRange(profile, lo, hi, sLo, sHi) {
  const n = profile.length;
  const prof = smoothProfile(profile);
  let best = [lo, sLo, -1];
  const x0Lo = Math.floor(lo);
  const x0Hi = Math.ceil(hi);
  if (x0Hi < x0Lo || sHi < sLo) return best;
  const count = Math.floor((sHi - sLo) / 0.125 + 1e-9) + 1;
  for (let i = 0; i < count; i++) {
    const s = sLo + i * 0.125;
    if (s <= 4) continue;
    for (let x0 = x0Lo; x0 <= x0Hi; x0++) {
      const first = roundHalfEvenInt(x0 + s);
      const last = roundHalfEvenInt(x0 + 7 * s);
      if (first < 0 || last >= n) continue;
      let score = 0;
      for (let k = 1; k <= 7; k++) score += prof[roundHalfEvenInt(x0 + k * s)];
      score /= 7;
      if (score > best[2]) best = [x0, s, score];
    }
  }
  return best;
}

/** Near enough square that only the grid snap needs to even it out. */
function isSquare(w, h) {
  return Math.abs(w - h) <= Math.max(8, 0.03 * Math.max(w, h));
}

/**
 * How plainly every file and rank in ``rect`` alternates light and dark
 * squares: the weakest of the sixteen. A square one row or file off the board
 * has a strip of page in place of a file or rank, which does not.
 */
function alternation(image, rect) {
  const gray = grayU8(resizeArea(warpBoard(image, rect), 256, 256)).data;
  const cell = 32;
  // Near each square's corners, where pieces seldom reach.
  const vals = new Float64Array(64);
  for (let r = 0; r < 8; r++) {
    for (let f = 0; f < 8; f++) {
      const patches = [];
      for (const a of [3, 23]) {
        for (const b of [3, 23]) {
          let sum = 0;
          for (let yy = 0; yy < 6; yy++) {
            for (let xx = 0; xx < 6; xx++) sum += gray[(r * cell + a + yy) * 256 + f * cell + b + xx];
          }
          patches.push(sum / 36);
        }
      }
      vals[r * 8 + f] = median(patches);
    }
  }
  let weakest = Infinity;
  for (let i = 0; i < 8; i++) {
    for (const along of [(j) => [i, j], (j) => [j, i]]) {
      const even = [];
      const odd = [];
      for (let j = 0; j < 8; j++) {
        const [r, f] = along(j);
        ((r + f) % 2 === 0 ? even : odd).push(vals[r * 8 + f]);
      }
      weakest = Math.min(weakest, Math.abs(median(even) - median(odd)));
    }
  }
  return weakest;
}

function roundHalfEvenInt(x) {
  const r = Math.round(x);
  return Math.abs(x % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r;
}

/**
 * Snap ``rect`` (in ``image`` pixels) onto the board's square grid. Returns a
 * square [x, y, side, side], or null when no grid is clearly visible.
 */
export function refineBoardRect(image, rect, search = 10) {
  const [x, y, w, h] = rect.map((v) => Math.trunc(v));
  if (w < 64 || h < 64 || !image || !image.width) return null;
  const g8 = grayU8(image);
  const W = image.width;
  const H = image.height;
  const gray = g8.data;
  const gx = new Float32Array(W * H);
  const gy = new Float32Array(W * H);
  for (let yy = 0; yy < H; yy++) {
    for (let xx = 0; xx < W; xx++) {
      const i = yy * W + xx;
      if (xx > 0) gx[i] = Math.abs(gray[i] - gray[i - 1]);
      if (yy > 0) gy[i] = Math.abs(gray[i] - gray[i - W]);
    }
  }
  const columnProfile = (top, height) => {
    top = Math.max(0, top);
    const bottom = Math.min(H, top + height);
    const out = new Float64Array(W);
    if (bottom <= top) return out;
    for (let yy = top; yy < bottom; yy++) for (let xx = 0; xx < W; xx++) out[xx] += gx[yy * W + xx];
    for (let xx = 0; xx < W; xx++) out[xx] /= bottom - top;
    return out;
  };
  const rowProfile = (left, width) => {
    left = Math.max(0, left);
    const right = Math.min(W, left + width);
    const out = new Float64Array(H);
    if (right <= left) return out;
    for (let yy = 0; yy < H; yy++) {
      let s = 0;
      for (let xx = left; xx < right; xx++) s += gy[yy * W + xx];
      out[yy] = s / (right - left);
    }
    return out;
  };

  let cols, rows, fx, sx, scoreX, fy, sy, scoreY;
  if (isSquare(w, h)) {
    const step = (w + h) / 16;
    const inset = Math.trunc(step);
    cols = columnProfile(y + inset, h - 2 * inset);
    [fx, sx, scoreX] = fitLines(cols, x, w / 8, search);
    rows = rowProfile(roundHalfEvenInt(fx) + inset, roundHalfEvenInt(8 * sx) - 2 * inset);
    [fy, sy, scoreY] = fitLines(rows, y, h / 8, search);
    cols = columnProfile(roundHalfEvenInt(fy) + inset, roundHalfEvenInt(8 * sy) - 2 * inset);
    [fx, sx, scoreX] = fitLines(cols, x, w / 8, search);
  } else {
    // Not square: the rectangle also holds something beside the board (a
    // menu bar, an evaluation bar). The board is no bigger than the short side
    // and may sit anywhere along the long one.
    const step = Math.min(w, h) / 8;
    const sLo = step * 0.9;
    const sHi = step + 1.5;
    const inset = Math.trunc(step);
    const xLo = x - search;
    const xHi = x + w - 8 * sLo + search;
    const yLo = y - search;
    const yHi = y + h - 8 * sLo + search;
    cols = columnProfile(y + inset, h - 2 * inset);
    [fx, sx, scoreX] = fitLinesRange(cols, xLo, xHi, sLo, sHi);
    rows = rowProfile(roundHalfEvenInt(fx) + inset, roundHalfEvenInt(8 * sx) - 2 * inset);
    [fy, sy, scoreY] = fitLinesRange(rows, yLo, yHi, Math.max(sLo, sx - 1), Math.min(sHi, sx + 1));
    cols = columnProfile(roundHalfEvenInt(fy) + inset, roundHalfEvenInt(8 * sy) - 2 * inset);
    [fx, sx, scoreX] = fitLinesRange(cols, xLo, xHi, Math.max(sLo, sy - 1), Math.min(sHi, sy + 1));
  }

  const contrast = (profile, x0, s, score) => {
    const lo = Math.max(0, Math.trunc(x0));
    const hi = Math.min(profile.length, Math.trunc(x0 + 8 * s));
    const body = profile.subarray(lo, hi);
    return score / ((body.length ? median(body) : 0) + 1);
  };
  if (contrast(cols, fx, sx, scoreX) < 3 || contrast(rows, fy, sy, scoreY) < 3) return null;
  if (Math.abs(sx - sy) > 1) return null;
  const s = (sx + sy) / 2;
  const side = roundHalfEvenInt(8 * s);
  let nx = roundHalfEvenInt(fx + (sx - s) * 4);
  let ny = roundHalfEvenInt(fy + (sy - s) * 4);
  nx = Math.max(0, Math.min(nx, W - side));
  ny = Math.max(0, Math.min(ny, H - side));
  if (side < 64 || side > W || side > H) return null;
  if (!isSquare(w, h)) {
    // Seven lines a square apart also fit a square or two further along, with
    // the board's own edge standing in for a line. Of the shifts that stay
    // inside the rectangle, keep the one whose every file and rank alternates.
    let best = [nx, ny];
    let bestScore = alternation(image, [nx, ny, side, side]);
    for (let dy = -7; dy <= 7; dy++) {
      for (let dx = -7; dx <= 7; dx++) {
        if (!dx && !dy) continue;
        const cx = roundHalfEvenInt(nx + dx * s);
        const cy = roundHalfEvenInt(ny + dy * s);
        if (cx < Math.max(0, x - search) || cx + side > Math.min(W, x + w + search)) continue;
        if (cy < Math.max(0, y - search) || cy + side > Math.min(H, y + h + search)) continue;
        const score = alternation(image, [cx, cy, side, side]);
        if (score > bestScore) {
          best = [cx, cy];
          bestScore = score;
        }
      }
    }
    [nx, ny] = best;
  }
  return [nx, ny, side, side];
}
