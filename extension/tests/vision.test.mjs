// Parity of the JavaScript vision pipeline with the desktop app's Python code.
// Fixtures come from tools/export_js_fixtures.py.

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { fileURLToPath } from "node:url";
import path from "node:path";

import { crop } from "../lib/imgproc.js";
import { canonicalBoard, gridScore, refineBoardRect, warpBoard } from "../lib/locator.js";
import { AutoPieceIdentifier, PieceModel, cellChannels } from "../lib/pieceid.js";
import {
  TemplateLibrary,
  clusterOccupied,
  extractBoard,
  orientationScore,
  startPositionLabels,
  startPositionUpsideDown,
} from "../lib/vision.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FIX = path.join(HERE, "fixtures");
const EXT = path.dirname(HERE);

function loadModel() {
  const meta = JSON.parse(readFileSync(path.join(EXT, "model", "piece_model.json"), "utf8"));
  const buf = readFileSync(path.join(EXT, "model", "piece_model.bin"));
  return new PieceModel(meta, new Float32Array(buf.buffer, buf.byteOffset, buf.byteLength / 4));
}

function loadFixture(stem) {
  const meta = JSON.parse(readFileSync(path.join(FIX, `${stem}.json`), "utf8"));
  const raw = gunzipSync(readFileSync(path.join(FIX, `${stem}.bin.gz`)));
  const floats = new Float32Array(raw.buffer, raw.byteOffset, raw.byteLength / 4);
  const array = (name) => {
    const { offset, shape } = meta.arrays[name];
    return floats.subarray(offset, offset + shape.reduce((a, b) => a * b, 1));
  };
  const rgb = gunzipSync(readFileSync(path.join(FIX, `${stem}.screen.rgb.gz`)));
  const [w, h] = meta.screen;
  const screen = { width: w, height: h, channels: 3, data: new Uint8ClampedArray(rgb.buffer, rgb.byteOffset, rgb.byteLength) };
  return { meta, array, screen };
}

function maxAbs(a, b) {
  assert.equal(a.length, b.length);
  let m = 0;
  for (let i = 0; i < a.length; i++) m = Math.max(m, Math.abs(a[i] - b[i]));
  return m;
}

function meanAbs(a, b) {
  let s = 0;
  for (let i = 0; i < a.length; i++) s += Math.abs(a[i] - b[i]);
  return s / a.length;
}

const model = loadModel();

for (const stem of ["start", "middlegame", "flipped"]) {
  const { meta, array, screen } = loadFixture(stem);

  test(`${stem}: warp matches cv2.resize`, () => {
    const warped = canonicalBoard(warpBoard(screen, meta.rect), meta.flipped);
    const expected = array("warped");
    assert.ok(maxAbs(warped.data, expected) <= 2, `max pixel diff ${maxAbs(warped.data, expected)}`);
    assert.ok(meanAbs(warped.data, expected) < 0.05, `mean pixel diff ${meanAbs(warped.data, expected)}`);
  });

  test(`${stem}: grid score and refine`, () => {
    const score = gridScore(warpBoard(screen, meta.rect));
    assert.ok(Math.abs(score - meta.grid_score) < 0.02, `grid ${score} vs ${meta.grid_score}`);
    const area = crop(screen, ...meta.refine.area);
    assert.deepEqual(refineBoardRect(area, meta.refine.nudged), meta.refine.result);
  });

  // Feature extraction runs on the Python warp so it is tested on its own.
  const warpedPy = {
    width: 512,
    height: 512,
    channels: 3,
    data: Uint8ClampedArray.from(array("warped")),
  };
  const extracted = extractBoard(warpedPy);

  test(`${stem}: square features`, () => {
    let occupancyMismatch = 0;
    for (const cell of meta.cells) {
      const f = extracted.features[cell.index];
      if (f.occupied() !== cell.occupancy > 0) occupancyMismatch += 1;
      if (!(cell.occupancy > 0) || !f.occupied()) continue;
      assert.ok(Math.abs(f.occupancy - cell.occupancy) < 2e-3, `occupancy ${cell.index}`);
      assert.ok(Math.abs(f.lum - cell.lum) < 2e-3, `lum ${cell.index}`);
      assert.ok(Math.abs(f.edgeEnergy - cell.edge_energy) < 1e-3, `edge energy ${cell.index}`);
      assert.ok(maxAbs(f.mask, array(`mask${cell.index}`)) < 0.02, `mask ${cell.index}`);
      assert.ok(maxAbs(f.edge, array(`edge${cell.index}`)) < 0.01, `edge ${cell.index}`);
      assert.ok(maxAbs(f.thumb.data, array(`thumb${cell.index}`)) <= 1, `thumb ${cell.index}`);
    }
    assert.equal(occupancyMismatch, 0);
  });

  test(`${stem}: network input and output`, () => {
    for (const index of meta.channel_cells) {
      const thumb = { width: 96, height: 96, channels: 3, data: Uint8ClampedArray.from(array(`thumb${index}`)) };
      const [ch, sc] = cellChannels(thumb);
      assert.ok(maxAbs(ch, array(`channels${index}`)) < 1e-3, `channels ${index}: ${maxAbs(ch, array(`channels${index}`))}`);
      assert.ok(maxAbs(sc, array(`scalars${index}`)) < 1e-3, `scalars ${index}: ${maxAbs(sc, array(`scalars${index}`))}`);
    }
    // Run the identifier on features whose thumbs are exactly the Python ones.
    for (const f of extracted.features) {
      if (f.thumb) f.thumb = { width: 96, height: 96, channels: 3, data: Uint8ClampedArray.from(array(`thumb${f.index}`)) };
    }
    const result = new AutoPieceIdentifier(model).identify(extracted);
    const probs = array("probs");
    const flat = Float64Array.from(result.probabilities.flatMap((row) => [...row]));
    assert.ok(maxAbs(flat, probs) < 1e-3, `probabilities ${maxAbs(flat, probs)}`);
    assert.deepEqual(result.labels, meta.auto.labels);
    assert.deepEqual(result.rowIndices, meta.auto.rows);
    assert.ok(Math.abs(result.confidence - meta.auto.confidence) < 1e-4);
    const [score, pieces] = orientationScore(result.labels);
    assert.ok(Math.abs(score - meta.orientation[0]) < 1e-9);
    assert.equal(pieces, meta.orientation[1]);
  });

  test(`${stem}: groups, start position and templates`, () => {
    const [groups] = clusterOccupied(extracted.features, 0.95);
    assert.deepEqual(groups, meta.groups);
    const start = startPositionLabels(extracted.features);
    assert.deepEqual(start ? Object.fromEntries(Object.entries(start).map(([k, v]) => [String(k), v])) : null, meta.start_labels);
    assert.equal(startPositionUpsideDown(extracted.features), meta.upside_down);

    const library = new TemplateLibrary();
    const occupied = extracted.features.filter((f) => f.occupied());
    if (start) {
      const indices = Object.keys(start).map(Number).sort((a, b) => a - b);
      library.add(indices.map((i) => extracted.features[i]), indices.map((i) => start[i]));
    } else {
      library.add(occupied, occupied.map((f) => meta.auto.labels[f.index]));
    }
    const classification = library.classify(extracted.features, 0.7);
    classification.cells.forEach((cell, i) => {
      const want = meta.classify[i];
      assert.equal(cell.label, want.label, `label ${i}`);
      assert.ok(Math.abs(cell.score - want.score) < 1e-3, `score ${i}`);
      assert.ok(Math.abs(cell.margin - want.margin) < 2e-3, `margin ${i}`);
    });
    // Saved and restored, the library classifies the same.
    const again = TemplateLibrary.fromJSON(JSON.parse(JSON.stringify(library.toJSON())));
    assert.equal(again.length, library.length);
    const second = again.classify(extracted.features, 0.7);
    assert.deepEqual(second.cells.map((c) => c.label), classification.cells.map((c) => c.label));
  });
}
