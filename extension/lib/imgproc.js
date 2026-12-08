// The few OpenCV operations the desktop app uses, reimplemented on plain
// typed arrays so they run in the side panel (and in Node for the tests).
//
// Images are { width, height, channels, data }. 8-bit images use a
// Uint8ClampedArray, float images a Float32Array; pixels are row-major and
// interleaved (RGBRGB...). The algorithms follow OpenCV closely enough that
// the bundled piece classifier, trained on OpenCV output, sees the same input.

export function makeImage(width, height, channels = 3, Type = Uint8ClampedArray) {
  return { width, height, channels, data: new Type(width * height * channels) };
}

export function isFloat(img) {
  return img.data instanceof Float32Array || img.data instanceof Float64Array;
}

/** RGBA ImageData (or a compatible object) -> 3-channel RGB image. */
export function rgbaToRgb(src) {
  const { width, height } = src;
  const out = makeImage(width, height, 3);
  const s = src.data;
  const d = out.data;
  for (let i = 0, j = 0; i < s.length; i += 4, j += 3) {
    d[j] = s[i];
    d[j + 1] = s[i + 1];
    d[j + 2] = s[i + 2];
  }
  return out;
}

export function rgbToRgba(src) {
  const out = new Uint8ClampedArray(src.width * src.height * 4);
  const s = src.data;
  for (let i = 0, j = 0; j < out.length; i += 3, j += 4) {
    out[j] = s[i];
    out[j + 1] = s[i + 1];
    out[j + 2] = s[i + 2];
    out[j + 3] = 255;
  }
  return out;
}

export function crop(img, x, y, w, h) {
  const c = img.channels;
  x = Math.max(0, Math.min(img.width, Math.trunc(x)));
  y = Math.max(0, Math.min(img.height, Math.trunc(y)));
  w = Math.max(0, Math.min(Math.trunc(w), img.width - x));
  h = Math.max(0, Math.min(Math.trunc(h), img.height - y));
  const out = makeImage(w, h, c, img.data.constructor);
  for (let row = 0; row < h; row++) {
    const start = ((y + row) * img.width + x) * c;
    out.data.set(img.data.subarray(start, start + w * c), row * w * c);
  }
  return out;
}

export function rotate180(img) {
  const c = img.channels;
  const out = makeImage(img.width, img.height, c, img.data.constructor);
  const n = img.width * img.height;
  for (let p = 0; p < n; p++) {
    const q = n - 1 - p;
    for (let k = 0; k < c; k++) out.data[q * c + k] = img.data[p * c + k];
  }
  return out;
}

export function equal(a, b) {
  if (a.width !== b.width || a.height !== b.height || a.channels !== b.channels) return false;
  const x = a.data;
  const y = b.data;
  for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return false;
  return true;
}

// ------------------------------------------------------------------ resize
function areaTable(ssize, dsize) {
  // cv::computeResizeAreaTab: which source pixels feed each destination pixel.
  const scale = ssize / dsize;
  const table = [];
  for (let dx = 0; dx < dsize; dx++) {
    const fsx1 = dx * scale;
    const fsx2 = fsx1 + scale;
    const cellWidth = Math.min(scale, ssize - fsx1);
    let sx1 = Math.ceil(fsx1);
    let sx2 = Math.floor(fsx2);
    sx2 = Math.min(sx2, ssize - 1);
    sx1 = Math.min(sx1, sx2);
    const taps = [];
    if (sx1 - fsx1 > 1e-3) taps.push([sx1 - 1, (sx1 - fsx1) / cellWidth]);
    for (let sx = sx1; sx < sx2; sx++) taps.push([sx, 1 / cellWidth]);
    if (fsx2 - sx2 > 1e-3) taps.push([sx2, Math.min(Math.min(fsx2 - sx2, 1), cellWidth) / cellWidth]);
    table.push(taps);
  }
  return table;
}

function linearTable(ssize, dsize, areaMode) {
  const scale = ssize / dsize;
  const inv = dsize / ssize;
  const table = [];
  for (let dx = 0; dx < dsize; dx++) {
    let sx;
    let fx;
    if (areaMode) {
      sx = Math.floor(dx * scale);
      fx = dx + 1 - (sx + 1) * inv;
      fx = fx <= 0 ? 0 : fx - Math.floor(fx);
    } else {
      fx = (dx + 0.5) * scale - 0.5;
      sx = Math.floor(fx);
      fx -= sx;
    }
    if (sx < 0) {
      fx = 0;
      sx = 0;
    }
    if (sx >= ssize - 1) {
      fx = 0;
      sx = ssize - 1;
    }
    const sx1 = Math.min(sx + 1, ssize - 1);
    table.push([[sx, 1 - fx], [sx1, fx]]);
  }
  return table;
}

function cubicWeights(t) {
  const A = -0.75;
  const w0 = ((A * (t + 1) - 5 * A) * (t + 1) + 8 * A) * (t + 1) - 4 * A;
  const w1 = ((A + 2) * t - (A + 3)) * t * t + 1;
  const w2 = ((A + 2) * (1 - t) - (A + 3)) * (1 - t) * (1 - t) + 1;
  return [w0, w1, w2, 1 - w0 - w1 - w2];
}

function cubicTable(ssize, dsize) {
  const scale = ssize / dsize;
  const table = [];
  for (let dx = 0; dx < dsize; dx++) {
    const f = (dx + 0.5) * scale - 0.5;
    const sx = Math.floor(f);
    const w = cubicWeights(f - sx);
    const taps = [];
    for (let k = 0; k < 4; k++) taps.push([Math.max(0, Math.min(ssize - 1, sx - 1 + k)), w[k]]);
    table.push(taps);
  }
  return table;
}

function separable(img, dw, dh, xTable, yTable) {
  const c = img.channels;
  const sw = img.width;
  const src = img.data;
  const float = isFloat(img);
  // Horizontal pass into a float buffer, then vertical pass.
  const tmp = new Float64Array(dw * img.height * c);
  for (let y = 0; y < img.height; y++) {
    const row = y * sw * c;
    for (let dx = 0; dx < dw; dx++) {
      const taps = xTable[dx];
      for (let k = 0; k < c; k++) {
        let sum = 0;
        for (let t = 0; t < taps.length; t++) sum += src[row + taps[t][0] * c + k] * taps[t][1];
        tmp[(y * dw + dx) * c + k] = sum;
      }
    }
  }
  const out = makeImage(dw, dh, c, float ? Float32Array : Uint8ClampedArray);
  const d = out.data;
  for (let dy = 0; dy < dh; dy++) {
    const taps = yTable[dy];
    for (let dx = 0; dx < dw; dx++) {
      for (let k = 0; k < c; k++) {
        let sum = 0;
        for (let t = 0; t < taps.length; t++) sum += tmp[(taps[t][0] * dw + dx) * c + k] * taps[t][1];
        d[(dy * dw + dx) * c + k] = float ? sum : roundHalfEven(sum);
      }
    }
  }
  return out;
}

/** cv2.resize(..., interpolation=cv2.INTER_AREA). */
export function resizeArea(img, dw, dh) {
  if (img.width === dw && img.height === dh) return { ...img, data: img.data.slice() };
  if (img.width >= dw && img.height >= dh) {
    return separable(img, dw, dh, areaTable(img.width, dw), areaTable(img.height, dh));
  }
  // OpenCV falls back to a linear filter with "area" coefficients when enlarging.
  return separable(img, dw, dh, linearTable(img.width, dw, true), linearTable(img.height, dh, true));
}

/** cv2.resize(..., interpolation=cv2.INTER_CUBIC). */
export function resizeCubic(img, dw, dh) {
  return separable(img, dw, dh, cubicTable(img.width, dw), cubicTable(img.height, dh));
}

export function roundHalfEven(x) {
  const r = Math.round(x);
  return Math.abs(x % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r;
}

/** Python's round(): halves go to the even neighbour. */
export const pyRound = roundHalfEven;

// ------------------------------------------------------------------ colour
/** cv2.cvtColor(rgb, COLOR_RGB2GRAY) for 8-bit input (fixed point like OpenCV). */
export function grayU8(img) {
  const n = img.width * img.height;
  const out = makeImage(img.width, img.height, 1);
  const s = img.data;
  for (let p = 0, i = 0; p < n; p++, i += 3) {
    out.data[p] = (s[i] * 4899 + s[i + 1] * 9617 + s[i + 2] * 1868 + 8192) >> 14;
  }
  return out;
}

/** Gray as float32 in 0..1 (the desktop app's ``gray / 255``). */
export function grayFloat(img) {
  const g = grayU8(img);
  const out = makeImage(img.width, img.height, 1, Float32Array);
  for (let i = 0; i < g.data.length; i++) out.data[i] = g.data[i] / 255;
  return out;
}

// ------------------------------------------------------------------ filters
const reflect101 = (i, n) => (n === 1 ? 0 : i < 0 ? -i : i >= n ? 2 * n - 2 - i : i);

/** 3x3 Sobel derivatives (cv2.Sobel ksize=3, BORDER_REFLECT_101). Returns [gx, gy]. */
export function sobel(gray) {
  const { width: w, height: h } = gray;
  const s = gray.data;
  const gx = new Float32Array(w * h);
  const gy = new Float32Array(w * h);
  for (let y = 0; y < h; y++) {
    const ym = reflect101(y - 1, h) * w;
    const y0 = y * w;
    const yp = reflect101(y + 1, h) * w;
    for (let x = 0; x < w; x++) {
      const xm = reflect101(x - 1, w);
      const xp = reflect101(x + 1, w);
      const a = s[ym + xm];
      const b = s[ym + x];
      const c = s[ym + xp];
      const d = s[y0 + xm];
      const f = s[y0 + xp];
      const g = s[yp + xm];
      const hh = s[yp + x];
      const i = s[yp + xp];
      gx[y0 + x] = c + 2 * f + i - (a + 2 * d + g);
      gy[y0 + x] = g + 2 * hh + i - (a + 2 * b + c);
    }
  }
  return [
    { width: w, height: h, channels: 1, data: gx },
    { width: w, height: h, channels: 1, data: gy },
  ];
}

/** Gradient magnitude sqrt(gx^2 + gy^2) of a float gray image. */
export function sobelMagnitude(gray) {
  const [gx, gy] = sobel(gray);
  const out = new Float32Array(gx.data.length);
  for (let i = 0; i < out.length; i++) out[i] = Math.sqrt(gx.data[i] * gx.data[i] + gy.data[i] * gy.data[i]);
  return { width: gray.width, height: gray.height, channels: 1, data: out };
}

function morph(mask, w, h, kw, kh, isErode) {
  const ax = kw >> 1;
  const ay = kh >> 1;
  const out = new Uint8Array(w * h);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      let v = isErode ? 1 : 0;
      for (let j = 0; j < kh && (isErode ? v === 1 : v === 0); j++) {
        const yy = y + j - ay;
        if (yy < 0 || yy >= h) continue;
        for (let i = 0; i < kw; i++) {
          const xx = x + i - ax;
          if (xx < 0 || xx >= w) continue;
          const m = mask[yy * w + xx];
          if (isErode && !m) {
            v = 0;
            break;
          }
          if (!isErode && m) {
            v = 1;
            break;
          }
        }
      }
      out[y * w + x] = v;
    }
  }
  return out;
}

/** cv2.morphologyEx(MORPH_OPEN) on a 0/1 mask with a k x k rectangle. */
export function morphOpen(mask, w, h, k) {
  return morph(morph(mask, w, h, k, k, true), w, h, k, k, false);
}

/** cv2.morphologyEx(MORPH_CLOSE) on a 0/1 mask with a k x k rectangle. */
export function morphClose(mask, w, h, k) {
  return morph(morph(mask, w, h, k, k, false), w, h, k, k, true);
}

// ------------------------------------------------------------------ stats
/** np.median of a list of numbers (mean of the middle pair for even counts). */
export function median(values) {
  const n = values.length;
  if (!n) return 0;
  const sorted = Float64Array.from(values).sort();
  const mid = n >> 1;
  return n % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

export function mean(values) {
  if (!values.length) return 0;
  let sum = 0;
  for (let i = 0; i < values.length; i++) sum += values[i];
  return sum / values.length;
}

/** Percentage of pixels that changed by more than ``threshold`` (every 2nd pixel). */
export function changePercent(a, b, threshold = 18) {
  if (!a || !b || a.width !== b.width || a.height !== b.height) return 100;
  const c = a.channels;
  let changed = 0;
  let total = 0;
  for (let y = 0; y < a.height; y += 2) {
    for (let x = 0; x < a.width; x += 2) {
      const i = (y * a.width + x) * c;
      let diff = 0;
      for (let k = 0; k < 3; k++) diff = Math.max(diff, Math.abs(a.data[i + k] - b.data[i + k]));
      if (diff > threshold) changed += 1;
      total += 1;
    }
  }
  return total ? (changed * 100) / total : 0;
}
