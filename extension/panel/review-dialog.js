// The "Review game" dialog: win-chance graph, accuracy per side and every
// move graded, like the desktop app's review window. Missing evaluations are
// worked out by the quick evaluator at review priority.

import { WHITE } from "../lib/chess.js";
import { formatEval } from "../lib/controller.js";
import { REVIEW } from "../lib/quick.js";
import { badgeSvg, drawBadge } from "../lib/grade-icons.js";
import {
  BAD,
  BEST,
  BOOK,
  BRILLIANT,
  COLOURS,
  GRADES,
  GREAT,
  LABELS,
  evalKey,
  finalWinPercent,
  gradeMove,
  summarise,
  whiteWin,
} from "../lib/review.js";

// Grades marked on the graph.
const GRAPH_MARKS = [BRILLIANT, GREAT, ...BAD];

const $ = (id) => document.getElementById(id);

function moveName(before, san) {
  return before.turn === WHITE ? `${before.fullmove}. ${san}` : `${before.fullmove}… ${san}`;
}

function sanOf(before, move) {
  try {
    return before.san(move);
  } catch {
    return move.uci();
  }
}

const pad2 = (n) => String(n).padStart(2, "0");

export class ReviewDialog {
  /** ``controller`` holds the evaluations; ``quick`` works out missing ones. */
  constructor(controller, quick) {
    this.controller = controller;
    this.quick = quick;
    this.dialog = $("review-dialog");
    this.graph = $("review-graph");
    this.record = null;
    this.boards = [];
    this.grades = new Map();
    this.points = [];
    this.selected = null;
    this.rows = -1;
    this._refreshTimer = 0;
    this._onEvaluated = () => this._scheduleRefresh();
    this._onChange = () => {
      if (this.record && this.record.length !== this.rows) {
        this.refresh();
        this._requestMissing();
      }
    };
    $("review-close").onclick = () => this.dialog.close();
    $("review-copy").onclick = () => this.copyPgn();
    $("review-save").onclick = () => this.savePgn();
    this.dialog.addEventListener("close", () => this._closed());
    this.graph.addEventListener("click", (event) => this._graphClicked(event));
    $("review-moves").addEventListener("click", (event) => {
      const row = event.target.closest("tr[data-ply]");
      if (row) this._select(Number(row.dataset.ply));
    });
    this._resize = new ResizeObserver(() => this._drawGraph());
    this._resize.observe(this.graph);
  }

  get open() {
    return this.dialog.open;
  }

  show(record) {
    this.record = record;
    this.selected = null;
    this.rows = -1;
    this.controller.addEventListener("evaluated", this._onEvaluated);
    this.controller.addEventListener("change", this._onChange);
    const user = this.controller._userColour();
    $("review-white-title").textContent = user === WHITE ? "YOUR ACCURACY (WHITE)" : "WHITE ACCURACY";
    $("review-black-title").textContent = user === WHITE ? "BLACK ACCURACY" : "YOUR ACCURACY (BLACK)";
    this.dialog.showModal();
    this.refresh();
    this._requestMissing();
  }

  _closed() {
    clearTimeout(this._refreshTimer);
    this._refreshTimer = 0;
    this.controller.removeEventListener("evaluated", this._onEvaluated);
    this.controller.removeEventListener("change", this._onChange);
    this.quick?.clear(REVIEW);
    this.record = null;
  }

  _scheduleRefresh() {
    if (this._refreshTimer || !this.record) return;
    this._refreshTimer = setTimeout(() => {
      this._refreshTimer = 0;
      if (this.record) this.refresh();
    }, 150);
  }

  _evalFor(board) {
    return this.controller.evalFor(board);
  }

  _missing() {
    return this.boards.filter((board) => finalWinPercent(board) === null && !this._evalFor(board));
  }

  _requestMissing() {
    if (!this.quick || !this.quick.available()) return;
    for (const board of this._missing()) this.quick.request(board, REVIEW);
  }

  refresh() {
    const record = this.record;
    if (!record) return;
    this.boards = record.boards();
    const boards = this.boards;
    const grades = new Map();
    record.moves.forEach((move, ply) => {
      try {
        const prev = ply > 0 ? this._evalFor(boards[ply - 1]) : null;
        const grade = gradeMove(boards[ply], move, ply, this._evalFor(boards[ply]), this._evalFor(boards[ply + 1]), prev);
        if (grade) grades.set(ply, grade);
      } catch (error) {
        console.error(`Could not grade move ${ply}`, error);
      }
    });
    this.grades = grades;

    const name = record.opening();
    const result = record.result();
    const moves = record.length;
    let tail = record.start.turn === WHITE ? `${Math.floor((moves + 1) / 2)} moves` : `${moves} plies`;
    if (result !== "*") tail += ` · ${result}`;
    $("review-opening").textContent = `${name ? `${name.eco} ${name.name}` : "Opening not in the book"} · ${tail}`;

    const summary = summarise(grades.values());
    for (const side of ["white", "black"]) {
      const acc = summary[side].accuracy;
      $(`review-${side}-acc`).textContent = acc === null || acc === undefined ? "—" : acc.toFixed(1);
      const counts = $(`review-${side}-counts`);
      counts.replaceChildren();
      for (const grade of GRADES) {
        const count = summary[side].counts[grade] || 0;
        const item = document.createElement("span");
        item.className = count ? "" : "zero";
        item.title = `${LABELS[grade]}: ${count}`;
        item.append(badgeSvg(grade, 15), String(count));
        counts.appendChild(item);
      }
    }

    this.points = boards.map((board) => {
      const done = finalWinPercent(board);
      return done !== null ? done : whiteWin(this._evalFor(board));
    });
    this._drawGraph();
    this._fillTable();

    const missing = this._missing().length;
    const total = Math.max(1, boards.length);
    const progress = $("review-progress");
    const status = $("review-status");
    if (missing && !(this.quick && this.quick.available())) {
      status.textContent = "Stockfish could not start, so the moves can't be graded. Reopen the panel to try again.";
      progress.hidden = true;
    } else if (missing) {
      status.textContent = `Analysing… ${total - missing} of ${total} positions`;
      progress.hidden = false;
      progress.max = total;
      progress.value = total - missing;
    } else {
      status.textContent = `Analysis complete · ${grades.size} of ${moves} moves graded`;
      progress.hidden = true;
    }
    this._showDetail();
  }

  _fillTable() {
    const record = this.record;
    const boards = this.boards;
    const user = this.controller._userColour();
    const body = $("review-moves").querySelector("tbody");
    body.replaceChildren();
    record.moves.forEach((move, ply) => {
      const before = boards[ply];
      const after = boards[ply + 1];
      const grade = this.grades.get(ply);
      const tr = document.createElement("tr");
      tr.dataset.ply = String(ply);
      if (ply === this.selected) tr.className = "selected";
      const cell = (text, className = "") => {
        const td = document.createElement("td");
        td.textContent = text;
        if (className) td.className = className;
        tr.appendChild(td);
        return td;
      };
      cell(before.turn === WHITE ? `${before.fullmove}.` : `${before.fullmove}…`, "num");
      cell(sanOf(before, move), before.turn === user ? "mine" : "");
      const g = cell("", "grade");
      if (grade) {
        const label = document.createElement("span");
        label.append(badgeSvg(grade.grade, 14), grade.label);
        g.appendChild(label);
        g.style.color = COLOURS[grade.grade];
      }
      cell(grade && grade.bad ? grade.bestSan : "");
      const done = finalWinPercent(after);
      const ev = this._evalFor(after);
      let value = "…";
      if (done !== null) value = done >= 100 ? "1-0" : done <= 0 ? "0-1" : "½-½";
      else if (ev) value = formatEval(ev.cp, ev.mate);
      cell(value, "num");
      body.appendChild(tr);
    });
    if (this.rows !== record.length) {
      this.rows = record.length;
      if (this.selected === null && record.length) {
        const wrap = $("review-table-wrap");
        wrap.scrollTop = wrap.scrollHeight;
      }
    }
  }

  _select(ply) {
    this.selected = ply === null || ply < 0 || !this.record || ply >= this.record.length ? null : ply;
    for (const tr of $("review-moves").querySelectorAll("tr[data-ply]")) tr.classList.toggle("selected", Number(tr.dataset.ply) === this.selected);
    if (this.selected !== null) {
      const row = $("review-moves").querySelector(`tr[data-ply="${this.selected}"]`);
      row?.scrollIntoView({ block: "nearest" });
    }
    this._showDetail();
  }

  _showDetail() {
    const detail = $("review-detail");
    const ply = this.selected;
    this._drawGraph();
    if (ply === null || !this.record || ply >= this.record.length) {
      detail.textContent = "Click a move or a point on the graph.";
      return;
    }
    const before = this.boards[ply];
    const name = moveName(before, sanOf(before, this.record.moves[ply]));
    const grade = this.grades.get(ply);
    detail.replaceChildren();
    const b = document.createElement("b");
    b.textContent = name;
    detail.appendChild(b);
    if (!grade) {
      detail.append(" · not graded yet");
      return;
    }
    const label = document.createElement("b");
    label.textContent = grade.label;
    label.style.color = COLOURS[grade.grade];
    detail.append(" · ", label);
    if (grade.bad && grade.bestSan) {
      const best = document.createElement("b");
      best.textContent = grade.bestSan;
      detail.append(" · ", best, " was best");
    } else if (![BRILLIANT, GREAT, BEST, BOOK].includes(grade.grade) && grade.bestSan) {
      detail.append(` · best was ${grade.bestSan}`);
    }
    if (grade.grade !== BOOK) {
      const note = document.createElement("span");
      note.className = "muted";
      if (grade.grade === BRILLIANT) note.textContent = "a sound sacrifice";
      else if (grade.grade === GREAT) note.textContent = "the only good move here";
      else note.textContent = `${grade.loss.toFixed(1)}% win chance given away`;
      detail.append(" · ", note);
    }
  }

  _graphClicked(event) {
    if (this.points.length < 2) return;
    const rect = this.graph.getBoundingClientRect();
    const n = this.points.length - 1;
    const index = Math.max(0, Math.min(n, Math.round(((event.clientX - rect.left) / Math.max(1, rect.width)) * n)));
    this._select(index <= 0 ? null : index - 1);
  }

  /** White's winning chance after every move, filled from the bottom. */
  _drawGraph() {
    const canvas = this.graph;
    const ratio = window.devicePixelRatio || 1;
    const width = Math.max(1, Math.round(canvas.clientWidth * ratio));
    const height = Math.max(1, Math.round(canvas.clientHeight * ratio));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    ctx.clearRect(0, 0, w, h);
    const left = 1;
    const top = 1;
    const pw = w - 2;
    const ph = h - 2;
    const x = (i) => left + (pw * i) / Math.max(1, this.points.length - 1);
    const y = (v) => top + ph - (ph * Math.max(0, Math.min(100, v))) / 100;
    ctx.save();
    ctx.beginPath();
    ctx.roundRect(left, top, pw, ph, 6);
    ctx.clip();
    ctx.fillStyle = "rgb(64,61,57)";
    ctx.fillRect(left, top, pw, ph);
    const values = [];
    let last = 50;
    for (const value of this.points) {
      if (value !== null && value !== undefined) last = value;
      values.push(last);
    }
    if (values.length >= 2) {
      ctx.beginPath();
      ctx.moveTo(left, top + ph);
      values.forEach((v, i) => ctx.lineTo(x(i), y(v)));
      ctx.lineTo(left + pw, top + ph);
      ctx.closePath();
      ctx.fillStyle = "rgb(236,236,232)";
      ctx.fill();
    }
    ctx.strokeStyle = "rgba(129,182,76,0.67)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(left, y(50));
    ctx.lineTo(left + pw, y(50));
    ctx.stroke();
    if (this.selected !== null && this.selected + 1 < values.length) {
      ctx.strokeStyle = "rgb(129,182,76)";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(x(this.selected + 1), top);
      ctx.lineTo(x(this.selected + 1), top + ph);
      ctx.stroke();
    }
    // Badges stay whole at the graph's edges (a won or lost game ends there).
    const dot = 7;
    const inside = (v, low, high) => Math.min(high - dot - 1, Math.max(low + dot + 1, v));
    for (const [ply, grade] of this.grades) {
      if (!GRAPH_MARKS.includes(grade.grade) || ply + 1 >= values.length) continue;
      drawBadge(ctx, inside(x(ply + 1), left, left + pw), inside(y(values[ply + 1]), top, top + ph), dot, grade.grade, "rgb(30,29,27)");
    }
    ctx.restore();
    ctx.strokeStyle = "rgb(74,71,66)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.roundRect(left, top, pw, ph, 6);
    ctx.stroke();
  }

  _pgn() {
    const user = this.controller._userColour();
    const [white, black] = user === WHITE ? ["You", "Opponent"] : ["Opponent", "You"];
    return this.record.pgn({ grades: this.grades, evals: this.controller._evals, white, black });
  }

  async copyPgn() {
    if (!this.record) return;
    const text = this._pgn();
    try {
      await navigator.clipboard.writeText(text);
      $("review-status").textContent = "PGN copied to the clipboard.";
    } catch {
      $("review-status").textContent = "The browser blocked the clipboard. Use Download PGN instead.";
    }
  }

  savePgn() {
    if (!this.record) return;
    const now = new Date();
    const stamp = `${now.getFullYear()}-${pad2(now.getMonth() + 1)}-${pad2(now.getDate())} ${pad2(now.getHours())}${pad2(now.getMinutes())}`;
    const name = `DoBetter game ${stamp}.pgn`;
    const blob = new Blob([this._pgn()], { type: "application/x-chess-pgn" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    $("review-status").textContent = `Saved ${name}`;
  }
}
