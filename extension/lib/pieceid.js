// Automatic piece identification with the bundled convolutional classifier.
// Port of chess_helper/piece_id.py; the weights come from
// assets/piece_model.npz via tools/export_piece_model_js.py.

import { median, morphClose, morphOpen, resizeArea, sobel } from "./imgproc.js";
import { PIECE_LABELS, clusterOccupied } from "./vision.js";

export const INPUT_SIZE = 40;
export const N_CLASSES = 12;
export const CONFIDENT_CELL = 0.7;
export const CONFIDENT_BOARD = 0.58;

const WHITE_KING = 5;
const BLACK_KING = 11;

const softSupport = (d) => Math.min(1, Math.max(0, (d - 0.035) / 0.09));
const clip = (x, lo, hi) => Math.min(hi, Math.max(lo, x));

/**
 * One square (RGB image) -> [channels Float32Array(3*40*40), scalars Float32Array(12)].
 * The representation is relative to the square's own colour.
 */
export function cellChannels(cell, size = INPUT_SIZE) {
  const h = cell.height;
  const w = cell.width;
  const px = cell.data;

  // Board colour from the four corners.
  const corner = Math.max(3, Math.trunc(Math.min(h, w) * 0.12));
  const frame = [[], [], []];
  const patch = (x0, y0) => {
    for (let y = y0; y < y0 + corner; y++) {
      for (let x = x0; x < x0 + corner; x++) {
        const i = (y * w + x) * 3;
        frame[0].push(px[i]);
        frame[1].push(px[i + 1]);
        frame[2].push(px[i + 2]);
      }
    }
  };
  patch(0, 0);
  patch(w - corner, 0);
  patch(0, h - corner);
  patch(w - corner, h - corner);
  const bg = frame.map((c) => Math.fround(median(c)));
  const bgGray = (0.2126 * bg[0] + 0.7152 * bg[1] + 0.0722 * bg[2]) / 255;

  let margin = Math.max(1, Math.trunc(Math.min(h, w) * 0.045));
  if (h - 2 * margin < 8 || w - 2 * margin < 8) margin = Math.max(0, Math.trunc(Math.min(h, w) / 20));
  const cw = w - 2 * margin;
  const ch = h - 2 * margin;
  const n = cw * ch;

  const diff = new Float32Array(n);
  const gray = new Float32Array(n);
  const signed = new Float32Array(n);
  const rgb = new Float32Array(n * 3);
  for (let y = 0; y < ch; y++) {
    for (let x = 0; x < cw; x++) {
      const p = y * cw + x;
      const i = ((y + margin) * w + (x + margin)) * 3;
      const r = px[i];
      const g = px[i + 1];
      const b = px[i + 2];
      rgb[p * 3] = r;
      rgb[p * 3 + 1] = g;
      rgb[p * 3 + 2] = b;
      const dr = r - bg[0];
      const dg = g - bg[1];
      const db = b - bg[2];
      diff[p] = Math.sqrt(dr * dr + dg * dg + db * db) / 255;
      gray[p] = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
      signed[p] = clip((gray[p] - bgGray) / 0.5, -1, 1) * softSupport(diff[p]);
    }
  }

  const [sx, sy] = sobel({ width: cw, height: ch, channels: 1, data: gray });
  const edge = new Float32Array(n);
  for (let p = 0; p < n; p++) {
    edge[p] = clip(Math.sqrt(sx.data[p] * sx.data[p] + sy.data[p] * sy.data[p]) / 1.4, 0, 1);
  }

  const planes = [new Float32Array(n), new Float32Array(n), edge];
  for (let p = 0; p < n; p++) {
    planes[0][p] = clip(diff[p] / 0.45, 0, 1);
    planes[1][p] = clip(signed[p] * 0.8 + 0.5, 0, 1);
  }
  const channels = new Float32Array(3 * size * size);
  planes.forEach((plane, k) => {
    const small = resizeArea({ width: cw, height: ch, channels: 1, data: plane }, size, size);
    channels.set(small.data, k * size * size);
  });

  let mask = new Uint8Array(n);
  let any = false;
  for (let p = 0; p < n; p++) {
    if (diff[p] > 0.095) {
      mask[p] = 1;
      any = true;
    }
  }
  if (any) {
    mask = morphOpen(mask, cw, ch, 2);
    mask = morphClose(mask, cw, ch, 3);
  }
  let count = 0;
  let x0 = Infinity;
  let x1 = -1;
  let y0 = Infinity;
  let y1 = -1;
  const lums = [];
  let sumSigned = 0;
  let sumDiff = 0;
  for (let y = 0; y < ch; y++) {
    for (let x = 0; x < cw; x++) {
      const p = y * cw + x;
      if (!mask[p]) continue;
      count += 1;
      if (x < x0) x0 = x;
      if (x > x1) x1 = x;
      if (y < y0) y0 = y;
      if (y > y1) y1 = y;
      lums.push(
        0.2126 * Math.fround(rgb[p * 3] / 255) + 0.7152 * Math.fround(rgb[p * 3 + 1] / 255) + 0.0722 * Math.fround(rgb[p * 3 + 2] / 255),
      );
      sumSigned += signed[p];
      sumDiff += diff[p];
    }
  }
  const occupancy = count / n;
  let bw = 0;
  let bh = 0;
  let area = 0;
  let cx = 0;
  let cy = 0;
  let pieceLum = bgGray;
  let meanSigned = 0;
  let meanDiff = 0;
  if (count) {
    bw = (x1 - x0 + 1) / cw;
    bh = (y1 - y0 + 1) / ch;
    area = ((x1 - x0 + 1) * (y1 - y0 + 1)) / (cw * ch);
    cx = ((x0 + x1) * 0.5) / cw - 0.5;
    cy = ((y0 + y1) * 0.5) / ch - 0.5;
    pieceLum = median(lums);
    meanSigned = sumSigned / count;
    meanDiff = sumDiff / count;
  }
  let edgeMean = 0;
  for (let p = 0; p < n; p++) edgeMean += edge[p];
  edgeMean /= n;
  const scalars = Float32Array.from([
    occupancy,
    bw,
    bh,
    area,
    cx,
    cy,
    bw / Math.max(bh, 1e-3),
    Math.sqrt(area),
    meanSigned,
    meanDiff,
    edgeMean,
    pieceLum,
  ]);
  return [channels, scalars];
}

// ------------------------------------------------------------------ network
function conv3x3Relu(input, c, h, w, weight, bias, outC) {
  // Zero padding of 1 keeps the size ("same").
  const out = new Float32Array(outC * h * w);
  for (let o = 0; o < outC; o++) {
    const b = bias[o];
    const plane = o * h * w;
    out.fill(b, plane, plane + h * w);
    for (let i = 0; i < c; i++) {
      const src = i * h * w;
      const wBase = (o * c + i) * 9;
      for (let ky = 0; ky < 3; ky++) {
        for (let kx = 0; kx < 3; kx++) {
          const wt = weight[wBase + ky * 3 + kx];
          if (wt === 0) continue;
          const dy = ky - 1;
          const dx = kx - 1;
          const yStart = Math.max(0, -dy);
          const yEnd = Math.min(h, h - dy);
          const xStart = Math.max(0, -dx);
          const xEnd = Math.min(w, w - dx);
          for (let y = yStart; y < yEnd; y++) {
            const orow = plane + y * w;
            const irow = src + (y + dy) * w + dx;
            for (let x = xStart; x < xEnd; x++) out[orow + x] += wt * input[irow + x];
          }
        }
      }
    }
    for (let p = plane; p < plane + h * w; p++) if (out[p] < 0) out[p] = 0;
  }
  return out;
}

function maxPool(input, c, h, w) {
  const h2 = h >> 1;
  const w2 = w >> 1;
  const out = new Float32Array(c * h2 * w2);
  for (let k = 0; k < c; k++) {
    for (let y = 0; y < h2; y++) {
      for (let x = 0; x < w2; x++) {
        const i = k * h * w + 2 * y * w + 2 * x;
        out[k * h2 * w2 + y * w2 + x] = Math.max(input[i], input[i + 1], input[i + w], input[i + w + 1]);
      }
    }
  }
  return [out, h2, w2];
}

export class PieceModel {
  /** ``meta`` is piece_model.json, ``floats`` the Float32Array from piece_model.bin. */
  constructor(meta, floats) {
    const t = {};
    for (const { name, shape, offset } of meta.tensors) {
      const size = shape.reduce((a, b) => a * b, 1);
      t[name] = { shape, data: floats.subarray(offset, offset + size) };
    }
    this.layers = [1, 2, 3, 4].map((i) => ({ w: t[`c${i}_w`], b: t[`c${i}_b`] }));
    this.fc1 = { w: t.f1_w, b: t.f1_b };
    this.fc2 = { w: t.f2_w, b: t.f2_b };
  }

  /** Probabilities (Float64Array of 12) for one square. */
  forwardOne(channels, scalars) {
    let x = channels;
    let c = 3;
    let h = INPUT_SIZE;
    let w = INPUT_SIZE;
    for (const layer of this.layers) {
      const outC = layer.w.shape[0];
      x = conv3x3Relu(x, c, h, w, layer.w.data, layer.b.data, outC);
      c = outC;
      [x, h, w] = maxPool(x, c, h, w);
    }
    const features = new Float32Array(c + scalars.length);
    for (let k = 0; k < c; k++) {
      let s = 0;
      for (let p = 0; p < h * w; p++) s += x[k * h * w + p];
      features[k] = s / (h * w);
    }
    features.set(scalars, c);
    const [h1n, inN] = this.fc1.w.shape;
    const hidden = new Float32Array(h1n);
    for (let o = 0; o < h1n; o++) {
      let s = this.fc1.b.data[o];
      for (let i = 0; i < inN; i++) s += this.fc1.w.data[o * inN + i] * features[i];
      hidden[o] = s > 0 ? s : 0;
    }
    const [outN, hidN] = this.fc2.w.shape;
    const logits = new Float64Array(outN);
    for (let o = 0; o < outN; o++) {
      let s = this.fc2.b.data[o];
      for (let i = 0; i < hidN; i++) s += this.fc2.w.data[o * hidN + i] * hidden[i];
      logits[o] = s;
    }
    const top = Math.max(...logits);
    let sum = 0;
    for (let o = 0; o < outN; o++) {
      logits[o] = Math.exp(logits[o] - top);
      sum += logits[o];
    }
    for (let o = 0; o < outN; o++) logits[o] /= sum;
    return logits;
  }
}

export async function loadPieceModel(urlFor) {
  const [metaRes, binRes] = await Promise.all([fetch(urlFor("model/piece_model.json")), fetch(urlFor("model/piece_model.bin"))]);
  const meta = await metaRes.json();
  const floats = new Float32Array(await binRes.arrayBuffer());
  return new PieceModel(meta, floats);
}

// ------------------------------------------------------------------ boards
const argmax = (row) => {
  let best = 0;
  for (let i = 1; i < row.length; i++) if (row[i] > row[best]) best = i;
  return best;
};

function bestKing(probs, color, exclude) {
  const king = color === "white" ? WHITE_KING : BLACK_KING;
  const order = probs.map((row, i) => i).sort((a, b) => probs[b][king] - probs[a][king]);
  for (const row of order) {
    if (exclude.has(row)) continue;
    // A partly hidden crown can score low, so the bar is modest.
    return probs[row][king] >= 0.18 ? row : null;
  }
  return null;
}

function alternativeLabel(probabilities, blocked) {
  const order = [...probabilities.keys()].sort((a, b) => probabilities[b] - probabilities[a]);
  for (const i of order) if (!blocked.includes(PIECE_LABELS[i])) return PIECE_LABELS[i];
  return "?";
}

const featureSquare = (feature) => (7 - (feature.index >> 3)) * 8 + (feature.index & 7);

function constrainedLabels(occupied, probs) {
  const labels = probs.map((row) => PIECE_LABELS[argmax(row)]);
  const kingRows = {};
  const maxOf = (k) => probs.reduce((m, row) => Math.max(m, row[k]), 0);
  const order = ["white", "black"].sort(
    (a, b) => maxOf(b === "white" ? WHITE_KING : BLACK_KING) - maxOf(a === "white" ? WHITE_KING : BLACK_KING),
  );
  for (const color of order) {
    const row = bestKing(probs, color, new Set(Object.values(kingRows)));
    if (row === null) continue;
    kingRows[color] = row;
    labels[row] = color === "white" ? "K" : "k";
  }
  const kingSet = new Set(Object.values(kingRows));
  labels.forEach((label, row) => {
    if ((label === "K" || label === "k") && !kingSet.has(row)) labels[row] = alternativeLabel(probs[row], ["K", "k"]);
  });
  occupied.forEach((feature, row) => {
    const rank = featureSquare(feature) >> 3;
    if ((rank === 0 || rank === 7) && (labels[row] === "P" || labels[row] === "p")) {
      labels[row] = alternativeLabel(probs[row], ["P", "p", "K", "k"]);
    }
  });
  const grid = new Array(64).fill(null);
  occupied.forEach((feature, row) => {
    grid[feature.index] = labels[row];
  });
  return grid;
}

export class AutoPieceIdentifier {
  constructor(model = null) {
    this.model = model;
  }

  get available() {
    return this.model !== null;
  }

  identify(extracted, { useClusters = true } = {}) {
    if (!this.model) return null;
    const occupied = extracted.features.filter((f) => f.occupied() && f.thumb);
    if (!occupied.length) {
      return makeResult(new Array(64).fill(null), [], 1, 0, []);
    }
    let probs = occupied.map((feature) => {
      const [ch, sc] = cellChannels(feature.thumb);
      return this.model.forwardOne(ch, sc);
    });

    // Tight clusters are the same artwork on different square colours.
    if (useClusters && occupied.length > 1) {
      const [groups] = clusterOccupied(extracted.features, 0.955);
      const position = new Map(occupied.map((f, row) => [f.index, row]));
      const merged = probs.map((row) => Float64Array.from(row));
      for (const cells of groups) {
        const rows = cells.filter((i) => position.has(i)).map((i) => position.get(i));
        if (rows.length < 2) continue;
        const avg = new Float64Array(N_CLASSES);
        for (const r of rows) for (let k = 0; k < N_CLASSES; k++) avg[k] += probs[r][k] / rows.length;
        for (const r of rows) {
          if (Math.max(...probs[r]) < 0.86) {
            for (let k = 0; k < N_CLASSES; k++) merged[r][k] = probs[r][k] * 0.45 + avg[k] * 0.55;
          }
        }
      }
      probs = merged;
    }

    const labels = constrainedLabels(occupied, probs);
    const confidence = probs.reduce((s, row) => s + Math.max(...row), 0) / probs.length;
    return makeResult(
      labels,
      probs,
      confidence,
      occupied.length,
      occupied.map((f) => f.index),
    );
  }
}

function makeResult(labels, probabilities, confidence, occupied, rowIndices) {
  return {
    labels,
    probabilities,
    confidence,
    occupied,
    rowIndices,
    valid: labels.every((l) => l !== "?"),
    get unknown() {
      return this.labels.filter((l) => l === "?").length;
    },
    probabilityFor(index) {
      const row = this.rowIndices.indexOf(index);
      return row >= 0 && row < this.probabilities.length ? this.probabilities[row] : null;
    },
  };
}

/** Turn auto labels into the same structure as the template classifier. */
export function classificationFromAuto(extracted, result) {
  const cells = extracted.features.map((feature) => {
    const label = feature.occupied() ? result.labels[feature.index] : null;
    if (label === null || label === undefined) {
      return { index: feature.index, label: null, score: feature.occupied() ? 0 : 1, margin: 0, scores: {}, feature };
    }
    const p = result.probabilityFor(feature.index);
    if (!p) return { index: feature.index, label, score: 0, margin: 0, scores: {}, feature };
    const order = [...p.keys()].sort((a, b) => p[b] - p[a]);
    const score = p[order[0]];
    const second = order.length > 1 ? p[order[1]] : 0;
    const scores = {};
    PIECE_LABELS.forEach((l, i) => {
      scores[l] = p[i];
    });
    return { index: feature.index, label, score, margin: Math.max(0, score - second), scores, feature };
  });
  const unknown = cells.filter((c) => c.label === "?").length;
  const known = cells.filter((c) => c.label && c.label !== "?").map((c) => c.score);
  return { cells, unknown, averageConfidence: known.length ? known.reduce((a, b) => a + b, 0) / known.length : 0 };
}

