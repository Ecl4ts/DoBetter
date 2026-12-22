// Square features, the learned template library and piece grouping.
// Port of chess_helper/vision.py.

import {
  crop,
  grayFloat,
  makeImage,
  median,
  mean,
  morphClose,
  morphOpen,
  pyRound,
  resizeArea,
  rotate180,
  sobelMagnitude,
} from "./imgproc.js";

export const FEATURE_SIZE = 24;
const FS2 = FEATURE_SIZE * FEATURE_SIZE;
export const FEATURE_DIM = FS2 * 2 + 4;
export const PIECE_LABELS = ["P", "N", "B", "R", "Q", "K", "p", "n", "b", "r", "q", "k"];
export const PIECE_NAMES = {
  P: "White pawn",
  N: "White knight",
  B: "White bishop",
  R: "White rook",
  Q: "White queen",
  K: "White king",
  p: "Black pawn",
  n: "Black knight",
  b: "Black bishop",
  r: "Black rook",
  q: "Black queen",
  k: "Black king",
};
export const GLYPHS = {
  P: "♙",
  N: "♘",
  B: "♗",
  R: "♖",
  Q: "♕",
  K: "♔",
  p: "♟",
  n: "♞",
  b: "♝",
  r: "♜",
  q: "♛",
  k: "♚",
};

const isPiece = (label) => PIECE_LABELS.includes(label);

// ------------------------------------------------------------------ features
export class CellFeature {
  constructor({ index, mask, edge, color, lum, occupancy, edgeEnergy, thumb = null }) {
    this.index = index;
    this.mask = mask; // Float32Array(24*24)
    this.edge = edge; // Float32Array(24*24)
    this.color = color; // [r, g, b] in 0..1
    this.lum = lum;
    this.occupancy = occupancy;
    this.edgeEnergy = edgeEnergy;
    this.thumb = thumb; // 96x96 RGB image
  }

  occupied() {
    return this.occupancy > 0;
  }

  vector() {
    const v = new Float32Array(FEATURE_DIM);
    v.set(this.mask, 0);
    v.set(this.edge, FS2);
    v[FS2 * 2] = this.color[0];
    v[FS2 * 2 + 1] = this.color[1];
    v[FS2 * 2 + 2] = this.color[2];
    v[FS2 * 2 + 3] = this.lum;
    return v;
  }

  static fromVector(index, v) {
    const mask = v.slice(0, FS2);
    const edge = v.slice(FS2, FS2 * 2);
    return new CellFeature({
      index,
      mask,
      edge,
      color: [v[FS2 * 2], v[FS2 * 2 + 1], v[FS2 * 2 + 2]],
      lum: v[FS2 * 2 + 3],
      occupancy: mean(mask),
      edgeEnergy: mean(edge),
    });
  }
}

function norm(v) {
  let s = 0;
  for (let i = 0; i < v.length; i++) s += v[i] * v[i];
  return Math.sqrt(s);
}

function dot(a, b) {
  let s = 0;
  for (let i = 0; i < a.length; i++) s += a[i] * b[i];
  return s;
}

function cosine(a, b) {
  const na = norm(a);
  const nb = norm(b);
  if (na <= 1e-9 || nb <= 1e-9) return 0;
  return dot(a, b) / (na * nb);
}

export function similarity(a, b) {
  if (a.occupancy < 0.004 || b.occupancy < 0.004) return 0;
  // Do not confuse white and black pieces.
  if (a.lum > 0.55 && b.lum < 0.42) return 0;
  if (a.lum < 0.45 && b.lum > 0.58) return 0;
  const shape = cosine(a.mask, b.mask);
  const edge = cosine(a.edge, b.edge);
  const dc = Math.hypot(a.color[0] - b.color[0], a.color[1] - b.color[1], a.color[2] - b.color[2]);
  const colour = Math.exp(-dc / 0.55);
  const lum = Math.exp(-Math.abs(a.lum - b.lum) / 0.35);
  return 0.46 * shape + 0.28 * edge + 0.12 * colour + 0.14 * lum;
}

function clip01(arr, scale = 1) {
  const out = new Float32Array(arr.length);
  for (let i = 0; i < arr.length; i++) out[i] = Math.min(1, Math.max(0, arr[i] / scale));
  return out;
}

export function extractCell(cell, index, upsideDown = false) {
  const h = cell.height;
  const w = cell.width;
  const margin = Math.max(3, Math.trunc(Math.min(h, w) * 0.09));
  let region = crop(cell, margin, margin, w - 2 * margin, h - 2 * margin);
  if (region.width <= 0 || region.height <= 0) region = cell;
  const cw = region.width;
  const ch = region.height;
  const px = region.data;

  // Median colour of the square's border (3 px on every side, corners twice
  // like the NumPy original). Pieces rarely cover the whole border.
  const border = [[], [], []];
  const take = (x, y) => {
    const i = (y * cw + x) * 3;
    border[0].push(px[i]);
    border[1].push(px[i + 1]);
    border[2].push(px[i + 2]);
  };
  const bandY = Math.min(3, ch);
  const bandX = Math.min(3, cw);
  for (let y = 0; y < bandY; y++) for (let x = 0; x < cw; x++) take(x, y);
  for (let y = Math.max(0, ch - 3); y < ch; y++) for (let x = 0; x < cw; x++) take(x, y);
  for (let y = 0; y < ch; y++) for (let x = 0; x < bandX; x++) take(x, y);
  for (let y = 0; y < ch; y++) for (let x = Math.max(0, cw - 3); x < cw; x++) take(x, y);
  const bg = [median(border[0]), median(border[1]), median(border[2])];

  let mask = new Uint8Array(cw * ch);
  let any = false;
  for (let p = 0; p < cw * ch; p++) {
    const i = p * 3;
    const dr = px[i] - bg[0];
    const dg = px[i + 1] - bg[1];
    const db = px[i + 2] - bg[2];
    if (Math.sqrt(dr * dr + dg * dg + db * db) > 32) {
      mask[p] = 1;
      any = true;
    }
  }
  if (any) {
    mask = morphOpen(mask, cw, ch, 2);
    mask = morphClose(mask, cw, ch, 3);
  }
  const maskRatio = mean(mask);

  const edges = sobelMagnitude(grayFloat(region));
  const edgeEnergy = mean(edges.data);

  // A piece always covers the middle of its square. Coordinates, move dots
  // and highlight borders sit near the edges.
  const k = pyRound(Math.min(ch, cw) * 0.2);
  let coreSum = 0;
  let coreCount = 0;
  let coreEdge = 0;
  for (let y = k; y < ch - k; y++) {
    for (let x = k; x < cw - k; x++) {
      coreSum += mask[y * cw + x];
      coreEdge += edges.data[y * cw + x];
      coreCount += 1;
    }
  }
  const coreRatio = coreCount ? coreSum / coreCount : maskRatio;

  let occupied = maskRatio > 0.018;
  if (!occupied && edgeEnergy > 0.075 && maskRatio > 0.0025) occupied = true;
  if (occupied && coreRatio < 0.04) {
    // Thin, low-contrast artwork counts only with strong outlines in the centre.
    if (!(coreCount && coreEdge / coreCount > 0.075)) occupied = false;
  }

  // The square as it looks on screen, pieces standing upright.
  const thumb = resizeArea(upsideDown ? rotate180(cell) : cell, 96, 96);
  if (!occupied) {
    return new CellFeature({
      index,
      mask: new Float32Array(FS2),
      edge: new Float32Array(FS2),
      color: [0, 0, 0],
      lum: 0,
      occupancy: 0,
      edgeEnergy: 0,
      thumb,
    });
  }

  // The piece colour is the median of the masked pixels.
  const chans = [[], [], []];
  for (let p = 0; p < cw * ch; p++) {
    if (any && !mask[p] && maskRatio > 0) continue;
    const i = p * 3;
    chans[0].push(Math.fround(px[i] / 255));
    chans[1].push(Math.fround(px[i + 1] / 255));
    chans[2].push(Math.fround(px[i + 2] / 255));
  }
  const color = chans.map((c) => Math.min(1, Math.max(0, median(c))));
  const lum = 0.2126 * color[0] + 0.7152 * color[1] + 0.0722 * color[2];

  const maskFloat = makeImage(cw, ch, 1, Float32Array);
  for (let i = 0; i < mask.length; i++) maskFloat.data[i] = mask[i];
  const maskSmall = clip01(resizeArea(maskFloat, FEATURE_SIZE, FEATURE_SIZE).data);
  const edgeSmall = clip01(resizeArea(edges, FEATURE_SIZE, FEATURE_SIZE).data, 1.2);

  return new CellFeature({
    index,
    mask: maskSmall,
    edge: edgeSmall,
    color,
    lum,
    occupancy: maskRatio,
    edgeEnergy,
    thumb,
  });
}

function sameRegion(a, b, x0, y0, w, h) {
  if (!a || !b || a.width !== b.width || a.height !== b.height) return false;
  const c = a.channels;
  for (let y = y0; y < y0 + h; y++) {
    const start = (y * a.width + x0) * c;
    const end = start + w * c;
    for (let i = start; i < end; i++) if (a.data[i] !== b.data[i]) return false;
  }
  return true;
}

/**
 * Describe all 64 squares of a canonical (white at the bottom) board image.
 * With ``previous`` from the same area, unchanged squares reuse their feature.
 */
/**
 * Describe all 64 squares. ``upsideDown`` says the board image was turned round
 * to put White at the bottom (the page shows Black at the bottom), which stands
 * its pieces on their heads; the thumbnails, which the piece model reads and
 * Board setup shows, are turned back upright. The template features are not.
 */
export function extractBoard(board, previous = null, upsideDown = false) {
  const size = board.height;
  const cell = size / 8;
  upsideDown = !!upsideDown;
  const reuse =
    previous && previous.image && previous.image.width === board.width && previous.image.height === board.height &&
    previous.features.length === 64 && !!previous.upsideDown === upsideDown;
  const features = [];
  for (let r = 0; r < 8; r++) {
    for (let c = 0; c < 8; c++) {
      const y0 = pyRound(r * cell);
      const y1 = pyRound((r + 1) * cell);
      const x0 = pyRound(c * cell);
      const x1 = pyRound((c + 1) * cell);
      const index = r * 8 + c;
      if (reuse && sameRegion(board, previous.image, x0, y0, x1 - x0, y1 - y0)) {
        features.push(previous.features[index]);
      } else {
        features.push(extractCell(crop(board, x0, y0, x1 - x0, y1 - y0), index, upsideDown));
      }
    }
  }
  return { features, image: board, upsideDown };
}

/** Canonical image index (white at the bottom) -> square index (a1 = 0). */
export const squareForIndex = (index) => (7 - (index >> 3)) * 8 + (index & 7);
/** Square index -> canonical image index. */
export const indexForSquare = (sq) => (7 - (sq >> 3)) * 8 + (sq & 7);

export function labelGrid(classification) {
  return classification.cells.map((c) => c.label);
}

function normalized(v) {
  const n = norm(v);
  if (n < 1e-9) return v;
  const out = new Float32Array(v.length);
  for (let i = 0; i < v.length; i++) out[i] = v[i] / n;
  return out;
}

// ------------------------------------------------------------------ library
export class TemplateLibrary {
  static MAX_PER_LABEL = 40;

  constructor() {
    this.vectors = [];
    this.labels = [];
    this._version = 0;
    this._cache = null;
    this._memo = new Map();
    this._memoVersion = -1;
  }

  get length() {
    return this.labels.length;
  }

  _changed() {
    this._version += 1;
  }

  clear() {
    this.vectors = [];
    this.labels = [];
    this._changed();
  }

  get counts() {
    const out = {};
    for (const label of this.labels) out[label] = (out[label] || 0) + 1;
    return out;
  }

  _trim() {
    const counts = this.counts;
    if (Object.values(counts).every((n) => n <= TemplateLibrary.MAX_PER_LABEL)) return;
    const keep = new Array(this.labels.length).fill(true);
    const seen = {};
    for (let i = this.labels.length - 1; i >= 0; i--) {
      const label = this.labels[i];
      seen[label] = (seen[label] || 0) + 1;
      if (seen[label] > TemplateLibrary.MAX_PER_LABEL) keep[i] = false;
    }
    this.vectors = this.vectors.filter((_, i) => keep[i]);
    this.labels = this.labels.filter((_, i) => keep[i]);
    this._changed();
  }

  _templates() {
    if (this._cache && this._cache.version === this._version) return this._cache;
    const masks = [];
    const edges = [];
    const colours = [];
    const lums = [];
    const labelIds = [];
    for (let i = 0; i < this.vectors.length; i++) {
      const v = this.vectors[i];
      masks.push(normalized(v.subarray(0, FS2)));
      edges.push(normalized(v.subarray(FS2, FS2 * 2)));
      colours.push([v[FS2 * 2], v[FS2 * 2 + 1], v[FS2 * 2 + 2]]);
      lums.push(v[FS2 * 2 + 3]);
      labelIds.push(PIECE_LABELS.indexOf(this.labels[i]));
    }
    this._cache = { version: this._version, masks, edges, colours, lums, labelIds };
    return this._cache;
  }

  add(features, labels) {
    let added = false;
    features.forEach((feature, i) => {
      if (isPiece(labels[i]) && feature.occupied()) {
        this.vectors.push(feature.vector());
        this.labels.push(labels[i]);
        added = true;
      }
    });
    if (added) {
      this._changed();
      this._trim();
    }
  }

  addSmart(features, labels, duplicateScore = 0.992) {
    let added = 0;
    features.forEach((feature, i) => {
      const label = labels[i];
      if (!isPiece(label) || !feature.occupied()) return;
      if (this.labels.length) {
        const probe = this.classify([feature], 0).cells[0];
        if (probe.label === label && probe.score >= duplicateScore) return;
      }
      this.vectors.push(feature.vector());
      this.labels.push(label);
      this._changed();
      added += 1;
    });
    if (added) this._trim();
    return added;
  }

  addSmartBatch(features, labels, duplicateScore = 0.995) {
    const selected = [];
    features.forEach((feature, i) => {
      if (isPiece(labels[i]) && feature.occupied()) selected.push([feature, labels[i]]);
    });
    if (!selected.length) return 0;
    let keep = selected;
    if (this.labels.length) {
      const probe = this.classify(selected.map(([f]) => f), 0);
      keep = selected.filter(([, label], i) => !(probe.cells[i].label === label && probe.cells[i].score >= duplicateScore));
    }
    if (!keep.length) return 0;
    for (const [feature, label] of keep) {
      this.vectors.push(feature.vector());
      this.labels.push(label);
    }
    this._changed();
    this._trim();
    return keep.length;
  }

  replace(features, labels) {
    this.clear();
    this.add(features, labels);
  }

  /** Similarity of every feature (rows) to every stored sample (columns). */
  _sampleScores(features) {
    const t = this._templates();
    const rows = [];
    for (const f of features) {
      const fm = normalized(f.mask);
      const fe = normalized(f.edge);
      const row = new Float64Array(t.masks.length);
      const gated = f.occupancy < 0.004;
      for (let j = 0; j < t.masks.length; j++) {
        if (gated) continue;
        const tl = t.lums[j];
        if ((f.lum > 0.55 && tl < 0.42) || (f.lum < 0.45 && tl > 0.58)) continue;
        const shape = dot(fm, t.masks[j]);
        const edge = dot(fe, t.edges[j]);
        const tc = t.colours[j];
        const colour = Math.exp(-Math.hypot(f.color[0] - tc[0], f.color[1] - tc[1], f.color[2] - tc[2]) / 0.55);
        const lum = Math.exp(-Math.abs(f.lum - tl) / 0.35);
        row[j] = 0.46 * shape + 0.28 * edge + 0.12 * colour + 0.14 * lum;
      }
      rows.push(row);
    }
    return rows;
  }

  /** Teach confirmed labels and drop samples that contradict them. */
  correct(features, labels, minScore = 0.95) {
    const pairs = [];
    features.forEach((f, i) => {
      if (isPiece(labels[i]) && f.occupied()) pairs.push([f, labels[i]]);
    });
    if (!pairs.length) return 0;
    let removed = 0;
    if (this.labels.length) {
      const scores = this._sampleScores(pairs.map(([f]) => f));
      const drop = new Array(this.labels.length).fill(false);
      pairs.forEach(([, label], row) => {
        let bestTrue = 0;
        let any = false;
        for (let j = 0; j < this.labels.length; j++) {
          if (this.labels[j] === label) {
            bestTrue = any ? Math.max(bestTrue, scores[row][j]) : scores[row][j];
            any = true;
          }
        }
        if (!any) bestTrue = 0;
        for (let j = 0; j < this.labels.length; j++) {
          if (this.labels[j] !== label && scores[row][j] >= minScore && scores[row][j] >= bestTrue - 0.01) drop[j] = true;
        }
      });
      removed = drop.filter(Boolean).length;
      if (removed) {
        this.vectors = this.vectors.filter((_, i) => !drop[i]);
        this.labels = this.labels.filter((_, i) => !drop[i]);
        this._changed();
      }
    }
    const added = this.addSmart(pairs.map(([f]) => f), pairs.map(([, l]) => l));
    return removed + added;
  }

  classify(features, threshold = 0.7) {
    const cells = [];
    if (!this.labels.length) {
      for (const f of features) {
        cells.push({ index: f.index, label: f.occupied() ? "?" : null, score: 0, margin: 0, scores: {}, feature: f });
      }
      const occupied = cells.filter((c) => c.label).length;
      return { cells, unknown: occupied, averageConfidence: 0 };
    }

    const t = this._templates();
    if (this._memoVersion !== this._version) {
      this._memo = new Map();
      this._memoVersion = this._version;
    }
    const memo = this._memo;
    const todo = features.filter((f) => {
      if (!f.occupied()) return false;
      const hit = memo.get(f);
      return !(hit && hit.threshold === threshold);
    });
    const rowOf = new Map(todo.map((f, i) => [f, i]));
    let labelScores = [];
    if (todo.length) {
      const score = this._sampleScores(todo);
      labelScores = score.map((row) => {
        const out = new Float64Array(PIECE_LABELS.length).fill(-1);
        for (let j = 0; j < row.length; j++) {
          const lid = t.labelIds[j];
          if (lid < 0) continue;
          if (out[lid] === -1 || row[j] > out[lid]) out[lid] = row[j];
        }
        return out;
      });
    }

    const newMemo = new Map();
    for (const f of features) {
      if (!f.occupied()) {
        cells.push({ index: f.index, label: null, score: 1, margin: 1, scores: {}, feature: f });
        continue;
      }
      if (!rowOf.has(f)) {
        const hit = memo.get(f);
        cells.push(hit.cell);
        newMemo.set(f, hit);
        continue;
      }
      const ls = labelScores[rowOf.get(f)];
      let best = 0;
      for (let i = 1; i < ls.length; i++) if (ls[i] > ls[best]) best = i;
      let second = best === 0 ? 1 : 0;
      for (let i = 0; i < ls.length; i++) if (i !== best && ls[i] > ls[second]) second = i;
      const bestScore = ls[best];
      const secondScore = ls[second];
      const scores = {};
      PIECE_LABELS.forEach((label, i) => {
        if (ls[i] > -0.5) scores[label] = ls[i];
      });
      const cell = {
        index: f.index,
        label: bestScore >= threshold ? PIECE_LABELS[best] : "?",
        score: Math.max(0, bestScore),
        margin: Math.max(0, bestScore - secondScore),
        scores,
        feature: f,
      };
      cells.push(cell);
      newMemo.set(f, { threshold, cell });
    }
    this._memo = newMemo;

    const unknown = cells.filter((c) => c.label === "?").length;
    const known = cells.filter((c) => c.label && c.label !== "?").map((c) => c.score);
    return { cells, unknown, averageConfidence: known.length ? mean(known) : 0 };
  }

  // ---------------------------------------------------------------- storage
  toJSON() {
    const flat = new Float32Array(this.vectors.length * FEATURE_DIM);
    this.vectors.forEach((v, i) => flat.set(v, i * FEATURE_DIM));
    return { version: 1, dim: FEATURE_DIM, labels: this.labels.join(""), vectors: bytesToBase64(new Uint8Array(flat.buffer)) };
  }

  static fromJSON(data) {
    const lib = new TemplateLibrary();
    try {
      if (!data || data.dim !== FEATURE_DIM || typeof data.labels !== "string") return lib;
      const bytes = base64ToBytes(data.vectors || "");
      const flat = new Float32Array(bytes.buffer, bytes.byteOffset, bytes.byteLength / 4);
      const labels = [...data.labels];
      if (flat.length !== labels.length * FEATURE_DIM) return lib;
      lib.labels = labels.filter(isPiece).length === labels.length ? labels : [];
      lib.vectors = lib.labels.map((_, i) => flat.slice(i * FEATURE_DIM, (i + 1) * FEATURE_DIM));
      lib._changed();
      lib._trim();
    } catch {
      return new TemplateLibrary();
    }
    return lib;
  }
}

export function bytesToBase64(bytes) {
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  return btoa(binary);
}

export function base64ToBytes(text) {
  const binary = atob(text);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) out[i] = binary.charCodeAt(i);
  return out;
}

// ------------------------------------------------------------------ groups
/** Group visually identical squares. Returns [indices per cluster, centroids]. */
export function clusterOccupied(features, threshold = 0.95) {
  const occupied = features.filter((f) => f.occupied());
  const clusters = [];
  for (const feature of [...occupied].sort((a, b) => b.occupancy - a.occupancy)) {
    const home = clusters.find((cluster) => similarity(feature, cluster[0]) >= threshold);
    if (home) home.push(feature);
    else clusters.push([feature]);
  }
  const centroids = [];
  const indices = [];
  for (const cluster of clusters) {
    const mask = new Float32Array(FS2);
    const edge = new Float32Array(FS2);
    const color = [0, 0, 0];
    let lum = 0;
    for (const f of cluster) {
      for (let i = 0; i < FS2; i++) {
        mask[i] += f.mask[i] / cluster.length;
        edge[i] += f.edge[i] / cluster.length;
      }
      for (let k = 0; k < 3; k++) color[k] += f.color[k] / cluster.length;
      lum += f.lum / cluster.length;
    }
    centroids.push(
      new CellFeature({
        index: cluster[0].index,
        mask,
        edge,
        color,
        lum,
        occupancy: mean(mask),
        edgeEnergy: mean(edge),
        thumb: cluster[0].thumb,
      }),
    );
    indices.push(cluster.map((f) => f.index));
  }
  return [indices, centroids];
}

const START_SQUARES = new Set([...Array(16).keys(), ...Array.from({ length: 16 }, (_, i) => 48 + i)]);

function occupiedSet(features) {
  return new Set(features.filter((f) => f.occupied()).map((f) => f.index));
}

function sameSet(a, b) {
  if (a.size !== b.size) return false;
  for (const x of a) if (!b.has(x)) return false;
  return true;
}

/** index -> piece for a standard starting position, else null. */
export function startPositionLabels(features) {
  if (!sameSet(occupiedSet(features), START_SQUARES)) return null;
  const bottom = features.filter((f) => f.index >= 48 && f.occupied());
  const top = features.filter((f) => f.index < 16 && f.occupied());
  if (!bottom.length || !top.length) return null;
  const bottomLum = mean(bottom.map((f) => f.lum));
  const topLum = mean(top.map((f) => f.lum));
  if (bottomLum <= topLum + 0.06) return null;
  const labels = {};
  const blackBack = ["r", "n", "b", "q", "k", "b", "n", "r"];
  const whiteBack = ["R", "N", "B", "Q", "K", "B", "N", "R"];
  for (let c = 0; c < 8; c++) {
    labels[c] = blackBack[c];
    labels[8 + c] = "p";
    labels[48 + c] = "P";
    labels[56 + c] = whiteBack[c];
  }
  return labels;
}

/** How "upside down" a read looks: [score, pieces]. Positive = white on top. */
export function orientationScore(labels) {
  let total = 0;
  let weightSum = 0;
  let pieces = 0;
  labels.forEach((label, index) => {
    if (!label || !isPiece(label)) return;
    const height = 3.5 - (index >> 3);
    const weight = "Pp".includes(label) ? 2 : "Kk".includes(label) ? 1.5 : 1;
    const sign = label === label.toUpperCase() ? 1 : -1;
    total += sign * height * weight;
    weightSum += weight;
    pieces += 1;
  });
  if (weightSum <= 0) return [0, 0];
  return [total / weightSum, pieces];
}

/** Pawn-structure evidence that a read is upside down (> 0) or not (< 0).
 * Pawns only move forward, so where a white and a black pawn share a file
 * the white one is nearly always below the black one (two points when they
 * block each other, one otherwise), and a pawn still on its first square
 * stands on the second row from its own side (half a point). This holds in
 * endgames, where the other pieces have wandered and their height says
 * little. ``labels`` is in canonical image order, as for orientationScore. */
export function pawnOrientationScore(labels) {
  let score = 0;
  const files = new Map();
  labels.forEach((label, index) => {
    if (label !== "P" && label !== "p") return;
    const row = index >> 3;
    const col = index & 7;
    if (row === 0 || row === 7) return; // no pawn can stand there: a misread
    if (!files.has(col)) files.set(col, [[], []]);
    const [whites, blacks] = files.get(col);
    if (label === "P") {
      whites.push(row);
      score += row === 6 ? -0.5 : row === 1 ? 0.5 : 0;
    } else {
      blacks.push(row);
      score += row === 1 ? -0.5 : row === 6 ? 0.5 : 0;
    }
  });
  for (const [whites, blacks] of files.values()) {
    for (const w of whites) {
      for (const b of blacks) {
        const weight = Math.abs(w - b) === 1 ? 2 : 1;
        score += w < b ? weight : -weight;
      }
    }
  }
  return score;
}

/** Whether a read seems to show the board from the other side, judged from
 * the pieces alone (when the coordinates can't be read). The pawns decide
 * when they say something clear; the height of the pieces only tips it with
 * enough material on the board and no pawn evidence against it. */
export function piecesLookUpsideDown(labels) {
  const [height, pieces] = orientationScore(labels);
  const pawns = pawnOrientationScore(labels);
  if (pawns >= 2) return height > -0.5;
  if (pawns < 0) return false;
  if (pawns >= 1) return pieces >= 4 && height >= 0.5;
  return pieces >= 6 && height >= 1;
}

/** True for a starting position shown with the dark pieces at the bottom. */
export function startPositionUpsideDown(features) {
  if (!sameSet(occupiedSet(features), START_SQUARES)) return false;
  const bottom = features.filter((f) => f.index >= 48 && f.occupied()).map((f) => f.lum);
  const top = features.filter((f) => f.index < 16 && f.occupied()).map((f) => f.lum);
  return bottom.length > 0 && top.length > 0 && mean(top) > mean(bottom) + 0.06;
}

/** Classification from user-chosen labels ("ignore" = empty). */
export function classificationFromLabels(extracted, labels, confidence = 1) {
  const cells = extracted.features.map((feature, i) => {
    const value = labels[i];
    const label = value === "ignore" ? null : value ?? null;
    return { index: feature.index, label, score: label ? confidence : 0, margin: confidence, scores: {}, feature };
  });
  const unknown = cells.filter((c) => c.label === "?").length;
  return { cells, unknown, averageConfidence: confidence };
}
