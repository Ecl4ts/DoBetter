// Move-grade badges for the panel: a disc of the grade's colour with a white
// icon, as an SVG element or drawn on a canvas. The shapes are ICONS in
// review.js (a 24 x 24 box); the board overlay draws the same shapes itself.
// Port of chess_helper/grade_icons.py.

import { COLOURS, ICONS, LABELS, SYMBOLS } from "./review.js";

const NS = "http://www.w3.org/2000/svg";
// The icon's box, as a share of the disc's diameter.
const ICON_SHARE = 0.78;

function svgEl(name, attrs, parent) {
  const node = document.createElementNS(NS, name);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  if (parent) parent.appendChild(node);
  return node;
}

/** An <svg> badge ``size`` px wide for ``grade``. */
export function badgeSvg(grade, size = 16) {
  const svg = svgEl("svg", { width: size, height: size, viewBox: "0 0 24 24", class: "grade-icon", role: "img" });
  svgEl("title", {}, svg).textContent = LABELS[grade] || grade;
  svgEl("circle", { cx: 12, cy: 12, r: 12, fill: COLOURS[grade] || "#81B64C" }, svg);
  const shapes = ICONS[grade];
  if (!shapes) {
    const t = svgEl("text", {
      x: 12, y: 12, "text-anchor": "middle", "dominant-baseline": "central", "font-size": 12, "font-weight": 700, fill: "#fff",
    }, svg);
    t.textContent = SYMBOLS[grade] || "";
    return svg;
  }
  const box = 24 * ICON_SHARE;
  const g = svgEl("g", { transform: `translate(${(24 - box) / 2} ${(24 - box) / 2}) scale(${box / 24})`, fill: "#fff" }, svg);
  for (const shape of shapes) {
    if (shape[0] === "fill") svgEl("path", { d: shape[1] }, g);
    else if (shape[0] === "stroke") {
      svgEl("path", {
        d: shape[1], fill: "none", stroke: "#fff", "stroke-width": shape[2], "stroke-linecap": "round", "stroke-linejoin": "round",
      }, g);
    } else if (shape[0] === "rect") {
      svgEl("rect", { x: shape[1], y: shape[2], width: shape[3], height: shape[4], rx: shape[5], ry: shape[5] }, g);
    }
  }
  return svg;
}

/** Draw a badge on a 2D canvas, centred on (cx, cy). ``ring`` is the colour
 * of a thin outline (none when null). */
export function drawBadge(ctx, cx, cy, radius, grade, ring = null) {
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, radius, 0, Math.PI * 2);
  ctx.fillStyle = COLOURS[grade] || "#81B64C";
  ctx.fill();
  if (ring) {
    ctx.strokeStyle = ring;
    ctx.lineWidth = 1.5;
    ctx.stroke();
  }
  const shapes = ICONS[grade];
  if (shapes) {
    const box = radius * 2 * ICON_SHARE;
    ctx.translate(cx - box / 2, cy - box / 2);
    ctx.scale(box / 24, box / 24);
    ctx.fillStyle = "#fff";
    ctx.strokeStyle = "#fff";
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    for (const shape of shapes) {
      if (shape[0] === "fill") ctx.fill(new Path2D(shape[1]));
      else if (shape[0] === "stroke") {
        ctx.lineWidth = shape[2];
        ctx.stroke(new Path2D(shape[1]));
      } else if (shape[0] === "rect") {
        ctx.beginPath();
        ctx.roundRect(shape[1], shape[2], shape[3], shape[4], shape[5]);
        ctx.fill();
      }
    }
  }
  ctx.restore();
}
