// DoBetter in-page script: finds board elements, keeps the watched board's
// position, draws the move overlay and tells the side panel when the board
// changes. Injected on demand by the side panel (chrome.scripting).
// The drawing follows dobetter/overlay.py.

(() => {
  const PREVIOUS = window.__doBetter;
  if (PREVIOUS && PREVIOUS.alive()) return;
  if (PREVIOUS) PREVIOUS.dispose();
  // An overlay left behind by a reloaded extension can no longer be reached
  // (up to 26.4.0 it had the app's old name).
  for (const stale of document.querySelectorAll("dobetter-overlay, chess-helper-overlay")) stale.remove();

  const NS = "http://www.w3.org/2000/svg";
  const FLASH_MS = 1800;
  const ANIM_STAGGER_MS = 130;
  const ANIM_GROW_MS = 420;
  const HUD_ROW = 38;
  const HUD_ALT_ROW = 20;

  let anchor = null; // { el, frac: [fx, fy, fw, fh], last: rect } or { doc: [x, y, w, h], last }
  let candidates = new Map();
  let model = null;
  let shortcuts = [];
  let capturing = false;
  let flashUntil = 0;
  let animStart = 0;
  let animKey = "";
  let rafId = 0;
  let observer = null;
  let resizeObserver = null;
  let activityTimer = 0;
  let activityFirst = 0;
  let keybindsOpen = false;
  let selecting = null;
  let disposed = false;

  // ------------------------------------------------------------------ DOM
  const host = document.createElement("dobetter-overlay");
  host.style.cssText =
    "position:fixed;inset:0;width:100vw;height:100vh;pointer-events:none;z-index:2147483647;display:block;contain:strict;";
  const root = host.attachShadow({ mode: "closed" });
  root.innerHTML = `
    <style>
      :host { all: initial; }
      * { box-sizing: border-box; font-family: "Segoe UI", Roboto, "Noto Sans", Arial, sans-serif; }
      svg { position: absolute; inset: 0; width: 100%; height: 100%; overflow: visible; }
      .hud { position: absolute; display: none; background: rgba(43,41,38,0.94); border: 1px solid rgba(74,71,66,0.82);
             border-radius: 6px; color: #bababa; pointer-events: none; overflow: hidden; }
      .hud .bar { position: absolute; left: 8px; top: 8px; bottom: 8px; width: 3px; border-radius: 1.5px; }
      .hud .label { position: absolute; left: 18px; right: 10px; top: 4px; height: 13px; display: flex; gap: 12px; align-items: baseline;
                    white-space: nowrap; overflow: hidden; font-size: 10px; font-weight: 700; color: #8c8a86; letter-spacing: .02em; }
      .hud .label .note { font-weight: 400; letter-spacing: 0; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
      .hud.hint .move { font-size: 14px; font-weight: 600; min-width: 0; flex: 0 1 auto; }
      .hud .row { position: absolute; left: 18px; right: 10px; top: 15px; height: 20px; display: flex; align-items: center; gap: 14px; white-space: nowrap; }
      .hud .move { font-size: 18px; font-weight: 700; color: #fff; min-width: 46px; overflow: hidden; text-overflow: ellipsis; }
      .hud.muted .move { font-size: 15px; font-weight: 400; color: #bababa; min-width: 0; }
      .hud .eval { font-size: 13px; }
      .hud .meta { font-size: 12px; color: #8c8a86; overflow: hidden; text-overflow: ellipsis; flex: 1; }
      .hud .alts { position: absolute; left: 18px; right: 10px; top: ${HUD_ROW - 4}px; height: ${HUD_ALT_ROW}px; display: flex; align-items: center; gap: 14px; font-size: 12px; white-space: nowrap; }
      .hud .alt { display: inline-flex; align-items: center; gap: 6px; }
      .hud .disc { width: 14px; height: 14px; border-radius: 50%; color: #111; font-size: 10px; font-weight: 700; display: inline-flex; align-items: center; justify-content: center; }
      .buttons { display: flex; gap: 4px; pointer-events: auto; margin-left: auto; }
      .buttons button { width: 26px; height: 24px; border-radius: 5px; border: 1px solid #4a4742; background: #3a3835; color: #bababa;
                        font-size: 13px; line-height: 1; cursor: pointer; padding: 0; }
      .buttons button:hover { background: #45423e; color: #fff; }
      .buttons button.on { background: #4a543a; color: #fff; border-color: #81b64c; }
      .keys { position: absolute; display: none; min-width: 260px; background: rgba(43,41,38,0.97); border: 1px solid #4a4742; border-radius: 8px;
              color: #bababa; font-size: 12px; padding: 10px 12px; pointer-events: auto; box-shadow: 0 8px 30px rgba(0,0,0,.45); }
      .keys h3 { margin: 0 0 8px; font-size: 13px; color: #fff; display: flex; justify-content: space-between; align-items: center; }
      .keys h3 button { border: 0; background: none; color: #bababa; font-size: 16px; cursor: pointer; }
      .keys table { border-collapse: collapse; width: 100%; }
      .keys td { padding: 3px 0; }
      .keys td + td { text-align: right; color: #fff; padding-left: 16px; }
      .keys .muted { color: #8c8a86; }
      .keys a { color: #81b64c; cursor: pointer; display: inline-block; margin-top: 8px; }
      .select { position: absolute; inset: 0; pointer-events: auto; cursor: crosshair; background: rgba(0,0,0,0.25); display: none; }
      .select .tip { position: absolute; left: 50%; top: 16px; transform: translateX(-50%); background: #2b2926; color: #fff; border: 1px solid #4a4742;
                     border-radius: 6px; padding: 8px 12px; font-size: 13px; }
      .select .box { position: absolute; border: 2px solid #81b64c; background: rgba(129,182,76,0.12); display: none; }
    </style>
    <svg aria-hidden="true">
      <defs>
        <filter id="glow" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="4" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
      </defs>
      <g class="board"></g>
    </svg>
    <div class="hud"><div class="bar"></div><div class="label"><span class="lab"></span><span class="note"></span></div>
      <div class="row"><span class="move"></span><span class="eval"></span><span class="meta"></span>
        <span class="buttons">
          <button data-action="auto_detect" title="Auto-detect board">⟳</button>
          <button data-action="toggle_turn" title="Switch side to move">⇄</button>
          <button data-action="hint_mode" title="Hint mode (off / piece / tactic)">?</button>
          <button data-action="review_game" title="Review game">≡</button>
          <button data-action="keybinds" title="Keyboard shortcuts">⌨</button>
        </span></div>
      <div class="alts"></div></div>
    <div class="keys"><h3><span>Keyboard shortcuts</span><button data-action="close-keys" title="Close">×</button></h3>
      <table></table><a data-action="open-shortcuts">Change shortcuts…</a></div>
    <div class="select"><div class="tip">Drag a rectangle tightly around the 8×8 board · Esc cancels</div><div class="box"></div></div>`;
  const svg = root.querySelector("svg");
  const layer = root.querySelector("g.board");
  const hud = root.querySelector(".hud");
  const keys = root.querySelector(".keys");
  const selectLayer = root.querySelector(".select");
  const selectBox = root.querySelector(".select .box");
  (document.documentElement || document.body).appendChild(host);

  const send = (msg) => {
    try {
      chrome.runtime.sendMessage({ ...msg, source: "dobetter-page" }).catch(() => {});
    } catch {
      dispose(); // the extension was reloaded or removed
    }
  };

  root.addEventListener("click", (event) => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const action = button.dataset.action;
    if (action === "keybinds") {
      keybindsOpen = !keybindsOpen;
      render();
    } else if (action === "close-keys") {
      keybindsOpen = false;
      render();
    } else if (action === "open-shortcuts") {
      send({ type: "button", action: "open_shortcuts" });
    } else {
      send({ type: "button", action });
    }
  });

  // ------------------------------------------------------------------ geometry
  const viewport = () => [window.innerWidth, window.innerHeight];

  function rectOf(el) {
    const r = el.getBoundingClientRect();
    return [r.left, r.top, r.width, r.height];
  }

  function visibleEnough(r) {
    const [vw, vh] = viewport();
    const ix = Math.max(0, Math.min(r[0] + r[2], vw) - Math.max(r[0], 0));
    const iy = Math.max(0, Math.min(r[1] + r[3], vh) - Math.max(r[1], 0));
    return ix * iy >= 0.85 * r[2] * r[3];
  }

  function findCandidates() {
    const found = new Set();
    const selectors = [
      "cg-board", "cg-container", "wc-chess-board", "chess-board", "[class*='board' i]", "[id*='board' i]", "canvas", "svg", "img",
    ];
    for (const el of document.querySelectorAll(selectors.join(","))) found.add(el);
    // Elements stacked under a grid of points catch boards with unusual markup.
    const [vw, vh] = viewport();
    for (let i = 1; i < 8; i++) {
      for (let j = 1; j < 8; j++) {
        for (const el of document.elementsFromPoint((vw * i) / 8, (vh * j) / 8)) {
          if (el !== host) found.add(el);
        }
      }
    }
    const seen = new Set();
    const list = [];
    for (const el of found) {
      if (el === host || el.closest?.("dobetter-overlay")) continue;
      const r = rectOf(el);
      if (r[2] < 120 || r[3] < 120) continue;
      if (Math.abs(r[2] - r[3]) > 0.06 * Math.max(r[2], r[3])) continue;
      if (!visibleEnough(r)) continue;
      const key = r.map((v) => Math.round(v / 3)).join(",");
      if (seen.has(key)) continue;
      seen.add(key);
      list.push({ el, rect: r, area: r[2] * r[3] });
    }
    list.sort((a, b) => b.area - a.area);
    candidates = new Map();
    return list.slice(0, 40).map((c, i) => {
      candidates.set(i + 1, c.el);
      return { id: i + 1, rect: c.rect, area: c.area };
    });
  }

  function setAnchor(id, rect) {
    let el = id ? candidates.get(id) : null;
    if (!el) {
      // A dragged rectangle: anchor it to the smallest element around it so
      // it follows scrolling and resizing.
      const cx = rect[0] + rect[2] / 2;
      const cy = rect[1] + rect[3] / 2;
      let bestArea = Infinity;
      for (const e of document.elementsFromPoint(cx, cy)) {
        if (e === host || e === document.documentElement || e === document.body) continue;
        const r = rectOf(e);
        const contains = r[0] <= rect[0] + 4 && r[1] <= rect[1] + 4 && r[0] + r[2] >= rect[0] + rect[2] - 4 && r[1] + r[3] >= rect[1] + rect[3] - 4;
        const area = r[2] * r[3];
        if (contains && area < bestArea && area < 4 * rect[2] * rect[3]) {
          bestArea = area;
          el = e;
        }
      }
    }
    if (el) {
      const r = rectOf(el);
      anchor = {
        el,
        frac: [(rect[0] - r[0]) / r[2], (rect[1] - r[1]) / r[3], rect[2] / r[2], rect[3] / r[3]],
        last: rect,
      };
    } else {
      anchor = { doc: [rect[0] + scrollX, rect[1] + scrollY, rect[2], rect[3]], last: rect };
    }
    watchBoard();
    render();
  }

  function boardRect() {
    if (!anchor) return null;
    if (anchor.el) {
      if (!anchor.el.isConnected) {
        // Single-page apps replace the board element: find its successor.
        const last = anchor.last;
        const next = findCandidates()
          .map((c) => ({ c, d: Math.abs(c.rect[0] - last[0]) + Math.abs(c.rect[1] - last[1]) + Math.abs(c.rect[2] - last[2]) }))
          .sort((a, b) => a.d - b.d)[0];
        if (next && next.d < 24) {
          anchor.el = candidates.get(next.c.id);
          const r = next.c.rect;
          anchor.frac = [(last[0] - r[0]) / r[2], (last[1] - r[1]) / r[3], last[2] / r[2], last[3] / r[3]];
          watchBoard();
        } else {
          anchor = null;
          unwatchBoard();
          send({ type: "boardLost" });
          return null;
        }
      }
      const r = rectOf(anchor.el);
      const f = anchor.frac;
      anchor.last = [r[0] + f[0] * r[2], r[1] + f[1] * r[3], f[2] * r[2], f[3] * r[3]];
    } else {
      const d = anchor.doc;
      anchor.last = [d[0] - scrollX, d[1] - scrollY, d[2], d[3]];
    }
    return anchor.last;
  }

  // --------------------------------------------------------------- orientation
  // Which colour the page shows at the bottom of the board: "white", "black"
  // or null when it can't tell. Boards that print their coordinates as text
  // give it away by where "1"/"8" and "a"/"h" sit, however the pieces stand;
  // lichess and chess.com also mark a turned board with a class.
  const COORD_CHARS = "12345678abcdefgh";

  function labelRoot(rect) {
    let root = anchor.el;
    for (let i = 0; i < 4 && root.parentElement; i++) {
      const parent = root.parentElement;
      if (parent === document.body || parent === document.documentElement) break;
      const r = rectOf(parent);
      if (r[2] > rect[2] * 1.6 || r[3] > rect[3] * 1.6) break;
      root = parent;
    }
    return root;
  }

  function labelsBottom(rect) {
    const sq = rect[2] / 8;
    const spots = {};
    const root = labelRoot(rect);
    const scopes = [root];
    if (root.shadowRoot) scopes.push(root.shadowRoot);
    if (anchor.el !== root && anchor.el.shadowRoot) scopes.push(anchor.el.shadowRoot);
    for (const scope of scopes) {
      for (const el of scope.querySelectorAll("*")) {
        if (el.childElementCount) continue;
        const text = (el.textContent || "").trim().toLowerCase();
        if (text.length !== 1 || !COORD_CHARS.includes(text)) continue;
        const b = el.getBoundingClientRect();
        // Some sites give each label a box a whole square long (lichess).
        if (!b.width || !b.height || b.width > 1.1 * sq || b.height > 1.1 * sq) continue;
        const cx = b.left + b.width / 2;
        const cy = b.top + b.height / 2;
        if (cx < rect[0] - 0.7 * sq || cx > rect[0] + rect[2] + 0.7 * sq) continue;
        if (cy < rect[1] - 0.7 * sq || cy > rect[1] + rect[3] + 0.7 * sq) continue;
        (spots[text] ||= []).push([cx, cy]);
      }
    }
    const at = (ch, k) => (spots[ch] ? spots[ch].reduce((s, p) => s + p[k], 0) / spots[ch].length : null);
    let ranks = null;
    let files = null;
    const y1 = at("1", 1);
    const y8 = at("8", 1);
    if (y1 !== null && y8 !== null && Math.abs(y1 - y8) > 2 * sq) ranks = y1 > y8 ? "white" : "black";
    const xa = at("a", 0);
    const xh = at("h", 0);
    if (xa !== null && xh !== null && Math.abs(xh - xa) > 2 * sq) files = xa < xh ? "white" : "black";
    if (ranks && files && ranks !== files) return null;
    return ranks || files;
  }

  function screenBottom(rect) {
    if (!rect || !anchor || !anchor.el || !anchor.el.isConnected) return null;
    try {
      const fromLabels = labelsBottom(rect);
      if (fromLabels) return fromLabels;
      const el = anchor.el;
      const cg = el.closest?.(".cg-wrap") || el.querySelector?.(".cg-wrap");
      if (cg?.classList.contains("orientation-black")) return "black";
      if (cg?.classList.contains("orientation-white")) return "white";
      const cc = el.closest?.("wc-chess-board, chess-board") || el.querySelector?.("wc-chess-board, chess-board");
      if (cc?.classList.contains("flipped")) return "black";
    } catch {
      // An odd page: the board image decides instead.
    }
    return null;
  }

  // ------------------------------------------------------------------ watching
  function domTracking() {
    return !!(anchor && anchor.el && anchor.el.getElementsByTagName("*").length >= 8);
  }

  function activity() {
    const now = Date.now();
    if (!activityTimer) activityFirst = now;
    clearTimeout(activityTimer);
    // Wait for the page to go quiet (animations), but not forever.
    const wait = Math.max(0, Math.min(150, 700 - (now - activityFirst)));
    activityTimer = setTimeout(() => {
      activityTimer = 0;
      send({ type: "activity" });
    }, wait);
  }

  function watchBoard() {
    unwatchBoard();
    if (!anchor || !anchor.el) return;
    observer = new MutationObserver(() => {
      if (!capturing) activity();
    });
    observer.observe(anchor.el, { subtree: true, childList: true, attributes: true, characterData: true });
    resizeObserver = new ResizeObserver(() => render());
    resizeObserver.observe(anchor.el);
  }

  function unwatchBoard() {
    observer?.disconnect();
    resizeObserver?.disconnect();
    observer = null;
    resizeObserver = null;
  }

  const onUserInput = (event) => {
    if (!anchor || event.composedPath().includes(host)) return;
    setTimeout(activity, 120);
  };
  const onLayout = () => render();
  document.addEventListener("pointerup", onUserInput, true);
  document.addEventListener("keyup", onUserInput, true);
  document.addEventListener("drop", onUserInput, true);
  window.addEventListener("scroll", onLayout, { passive: true, capture: true });
  window.addEventListener("resize", onLayout, { passive: true });
  const layoutTimer = setInterval(() => {
    if (anchor) render();
  }, 500);

  // ------------------------------------------------------------------ drawing
  const indexForSquare = (sq) => (7 - (sq >> 3)) * 8 + (sq & 7);

  function squareCentre(sq, board, flipped) {
    let idx = indexForSquare(sq);
    if (flipped) idx = 63 - idx;
    const cell = board[2] / 8;
    return [board[0] + ((idx & 7) + 0.5) * cell, board[1] + ((idx >> 3) + 0.5) * cell];
  }

  function squareRect(sq, board, flipped) {
    let idx = indexForSquare(sq);
    if (flipped) idx = 63 - idx;
    const cell = board[2] / 8;
    return [board[0] + (idx & 7) * cell, board[1] + (idx >> 3) * cell, cell, cell];
  }

  const unit = (a, b) => {
    const dx = b[0] - a[0];
    const dy = b[1] - a[1];
    const len = Math.hypot(dx, dy);
    return len <= 1e-9 ? [0, 0, 0] : [dx / len, dy / len, len];
  };

  function isKnightMove(from, to) {
    const dx = Math.abs((from & 7) - (to & 7));
    const dy = Math.abs((from >> 3) - (to >> 3));
    return (dx === 1 && dy === 2) || (dx === 2 && dy === 1);
  }

  function arrowRoute(from, to, board, flipped, startGap = 0.18, tipGap = 0.1) {
    const cell = board[2] / 8;
    const src = squareCentre(from, board, flipped);
    const dst = squareCentre(to, board, flipped);
    if (unit(src, dst)[2] <= 0) return [];
    const points = [src];
    if (isKnightMove(from, to)) {
      if (Math.abs(dst[0] - src[0]) > Math.abs(dst[1] - src[1])) points.push([dst[0], src[1]]);
      else points.push([src[0], dst[1]]);
    }
    points.push(dst);
    const [ux, uy] = unit(points[0], points[1]);
    points[0] = [points[0][0] + ux * cell * startGap, points[0][1] + uy * cell * startGap];
    const n = points.length;
    const [lx, ly] = unit(points[n - 2], points[n - 1]);
    points[n - 1] = [points[n - 1][0] - lx * cell * tipGap, points[n - 1][1] - ly * cell * tipGap];
    return points;
  }

  function truncateRoute(route, fraction) {
    let total = 0;
    for (let i = 1; i < route.length; i++) total += unit(route[i - 1], route[i])[2];
    let remaining = total * fraction;
    const out = [route[0]];
    for (let i = 1; i < route.length; i++) {
      const [ux, uy, len] = unit(route[i - 1], route[i]);
      if (remaining >= len) {
        out.push(route[i]);
        remaining -= len;
      } else {
        out.push([route[i - 1][0] + ux * remaining, route[i - 1][1] + uy * remaining]);
        break;
      }
    }
    return out;
  }

  function pointAlong(route, fraction) {
    const t = truncateRoute(route, fraction);
    return t[t.length - 1];
  }

  /** Outline of the whole arrow (shaft and head) as one polygon. */
  function arrowPolygon(from, to, board, flipped, width, progress = 1) {
    const cell = board[2] / 8;
    if (progress <= 0) return null;
    let points = arrowRoute(from, to, board, flipped);
    if (points.length < 2) return null;
    if (progress < 1) {
      points = truncateRoute(points, progress);
      if (points.length < 2) return null;
    }
    const tip = points[points.length - 1];
    const [lx, ly, lastLeg] = unit(points[points.length - 2], tip);
    if (lastLeg <= 0.5) return null;
    let shaft = Math.max(3, Math.min(width, cell * 0.26));
    let headW = Math.max(shaft * 2.3, cell * 0.3);
    let headL = headW * 0.8;
    const limit = lastLeg * 0.6;
    if (headL > limit) {
      const scale = limit / headL;
      headL = limit;
      headW *= scale;
      shaft = Math.min(shaft, headW * 0.55);
    }
    const base = [tip[0] - lx * headL, tip[1] - ly * headL];
    const line = [...points.slice(0, -1), base];
    const half = shaft / 2;
    const normals = [];
    for (let i = 1; i < line.length; i++) {
      const [ux, uy] = unit(line[i - 1], line[i]);
      normals.push([-uy, ux]);
    }
    if (!normals.length) return null;
    const left = [];
    const right = [];
    line.forEach((p, i) => {
      let nx;
      let ny;
      let scale = 1;
      if (i === 0) [nx, ny] = normals[0];
      else if (i === line.length - 1) [nx, ny] = normals[normals.length - 1];
      else {
        const [ax, ay] = normals[i - 1];
        const [bx, by] = normals[i];
        nx = ax + bx;
        ny = ay + by;
        const d = 1 + ax * bx + ay * by;
        scale = d > 1e-6 ? 1 / d : 1;
      }
      left.push([p[0] + nx * half * scale, p[1] + ny * half * scale]);
      right.push([p[0] - nx * half * scale, p[1] - ny * half * scale]);
    });
    const [nx, ny] = normals[normals.length - 1];
    const hh = headW / 2;
    const outline = [...left, [base[0] + nx * hh, base[1] + ny * hh], tip, [base[0] - nx * hh, base[1] - ny * hh], ...right.reverse()];
    return outline.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
  }

  function el(name, attrs, parent) {
    const node = document.createElementNS(NS, name);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
    parent.appendChild(node);
    return node;
  }

  const easeOut = (t) => 1 - Math.pow(1 - Math.min(1, Math.max(0, t)), 3);

  function render() {
    if (disposed) return;
    cancelAnimationFrame(rafId);
    rafId = 0;
    layer.replaceChildren();
    const board = boardRect();
    const show = model && model.visible && board && !selecting;
    host.style.display = show || selecting ? "block" : "none";
    if (!show) {
      hud.style.display = "none";
      keys.style.display = "none";
      return;
    }
    const s = model.style;
    const now = performance.now();
    const flashing = now < flashUntil;
    let animating = flashing;

    // Board frame: always while the overlay is on, or when asked to stay.
    if (model.content || s.outline || flashing) {
      const strength = flashing ? 1 : 0.55;
      el("rect", {
        x: board[0] - 1.5, y: board[1] - 1.5, width: board[2] + 3, height: board[3] + 3, rx: 3,
        fill: "none", stroke: s.colorOutline, "stroke-width": flashing ? 3 : 2, opacity: strength, filter: "url(#glow)",
      }, layer);
    }

    if (model.content) {
      if (model.key !== animKey) {
        animKey = model.key;
        animStart = now;
      }
      const progressFor = (order) => {
        if (!s.animate || !model.key) return 1;
        return easeOut((now - animStart - order * ANIM_STAGGER_MS) / ANIM_GROW_MS);
      };
      const g = el("g", { opacity: s.opacity }, layer);
      if (model.hint) drawHint(model.hint.square, board, s.color, g);
      // Engine candidates: thin, faint.
      for (const c of model.candidates || []) {
        const pts = arrowPolygon(c.from, c.to, board, model.flipped, Math.max(3, s.width * 0.45));
        if (pts) el("polygon", { points: pts, fill: s.colorCandidates, opacity: 0.55 }, g);
      }
      if (model.best) {
        for (const sq of [model.best.from, model.best.to]) {
          const r = squareRect(sq, board, model.flipped);
          el("rect", { x: r[0], y: r[1], width: r[2], height: r[3], fill: s.color, opacity: 0.22 }, g);
        }
      }
      const alts = model.alternatives || [];
      [...alts].reverse().forEach((a) => {
        const order = a.n - 1;
        const p = progressFor(order);
        if (p < 1) animating = true;
        const pts = arrowPolygon(a.from, a.to, board, model.flipped, s.width * 0.8, p);
        if (!pts) return;
        el("polygon", { points: pts, fill: a.color, opacity: 0.8, stroke: "rgba(0,0,0,0.3)", "stroke-width": 1 }, g);
        if (p >= 1) {
          const route = arrowRoute(a.from, a.to, board, model.flipped);
          const at = pointAlong(route, 0.55);
          const radius = Math.max(7, board[2] / 8 * 0.14);
          el("circle", { cx: at[0], cy: at[1], r: radius, fill: a.color, stroke: "rgba(0,0,0,0.45)", "stroke-width": 1 }, g);
          const t = el("text", { x: at[0], y: at[1] + radius * 0.38, "text-anchor": "middle", "font-size": radius * 1.15, "font-weight": 700, fill: "#111" }, g);
          t.textContent = String(a.n);
        }
      });
      if (model.best) {
        const p = progressFor(0);
        if (p < 1) animating = true;
        const pts = arrowPolygon(model.best.from, model.best.to, board, model.flipped, s.width, p);
        if (pts) el("polygon", { points: pts, fill: s.color, stroke: "rgba(0,0,0,0.35)", "stroke-width": 1.2 }, g);
      }
      if (model.badge) drawBadge(model.badge, board, layer);
      if (model.evalBar) drawEvalBar(model.evalBar, board, Math.max(0.8, s.opacity), layer);
      if (s.showCoordinates) {
        const cell = board[2] / 8;
        for (let i = 0; i < 8; i++) {
          const file = "abcdefgh"[model.flipped ? 7 - i : i];
          const rank = String(model.flipped ? i + 1 : 8 - i);
          const tf = el("text", { x: board[0] + i * cell + cell - 4, y: board[1] + board[3] - 4, "text-anchor": "end", "font-size": 11, fill: "#fff", stroke: "#000", "stroke-width": 0.6 }, g);
          tf.textContent = file;
          const tr = el("text", { x: board[0] + 3, y: board[1] + i * cell + 12, "font-size": 11, fill: "#fff", stroke: "#000", "stroke-width": 0.6 }, g);
          tr.textContent = rank;
        }
      }
    }
    svg.style.visibility = capturing ? "hidden" : "visible";
    drawHud(board);
    if (animating) rafId = requestAnimationFrame(render);
  }

  /** The square of the piece to move (hint mode). */
  function drawHint(sq, board, color, parent) {
    const r = squareRect(sq, board, model.flipped);
    const border = Math.max(3, r[2] * 0.08);
    el("rect", { x: r[0], y: r[1], width: r[2], height: r[3], fill: color, opacity: 0.43 }, parent);
    el("rect", {
      x: r[0] + border / 2, y: r[1] + border / 2, width: r[2] - border, height: r[3] - border,
      fill: "none", stroke: color, "stroke-width": border,
    }, parent);
  }

  /** The grade of the last move: a disc at the top right of its square,
   * with the grade's icon (shapes in a 24 x 24 box, from lib/review.js). */
  function drawBadge(badge, board, parent) {
    const r = squareRect(badge.square, board, model.flipped);
    const radius = Math.max(8, r[2] * 0.2);
    const cx = r[0] + r[2] - radius * 0.55;
    const cy = r[1] + radius * 0.55;
    el("circle", { cx, cy, r: radius, fill: badge.color, stroke: "rgba(255,255,255,0.92)", "stroke-width": Math.max(1.2, radius * 0.12) }, parent);
    if (Array.isArray(badge.icon) && badge.icon.length) {
      const box = radius * 1.56;
      const g = el("g", { transform: `translate(${cx - box / 2} ${cy - box / 2}) scale(${box / 24})`, fill: "#fff" }, parent);
      for (const shape of badge.icon) {
        if (shape[0] === "fill") el("path", { d: shape[1] }, g);
        else if (shape[0] === "stroke") {
          el("path", {
            d: shape[1], fill: "none", stroke: "#fff", "stroke-width": shape[2],
            "stroke-linecap": "round", "stroke-linejoin": "round",
          }, g);
        } else if (shape[0] === "rect") {
          el("rect", { x: shape[1], y: shape[2], width: shape[3], height: shape[4], rx: shape[5], ry: shape[5] }, g);
        }
      }
      return;
    }
    const symbol = badge.symbol || "";
    const size = Math.max(6, radius * (symbol.length < 2 ? 1.15 : 0.95));
    const t = el("text", {
      x: cx, y: cy, "text-anchor": "middle", "dominant-baseline": "central", "font-size": size, "font-weight": 700, fill: "#fff",
    }, parent);
    t.textContent = symbol;
  }

  /** Evaluation bar beside the board: left of it, or right when the board
   * touches the window's left edge. White's share grows from White's side. */
  function drawEvalBar(bar, board, opacity, parent) {
    const width = Math.max(10, board[2] / 36);
    const gap = Math.max(4, width * 0.35);
    let x = board[0] - gap - width;
    if (x < 2) x = board[0] + board[2] + gap;
    const y = board[1];
    const h = board[3];
    const g = el("g", { opacity }, parent);
    el("rect", { x, y, width, height: h, rx: 3, fill: "rgb(64,61,57)", stroke: "rgba(30,29,27,0.9)", "stroke-width": 1 }, g);
    if (bar.white === null || bar.white === undefined) return;
    const part = (h * Math.max(0, Math.min(100, bar.white))) / 100;
    const top = model.flipped ? y : y + h - part;
    el("rect", { x, y: top, width, height: part, rx: 3, fill: "rgb(240,240,236)" }, g);
    el("line", { x1: x, y1: y + h / 2, x2: x + width, y2: y + h / 2, stroke: "rgba(129,182,76,0.8)", "stroke-width": 1 }, g);
    if (!bar.text) return;
    const whiteAhead = bar.white >= 50;
    const atBottom = whiteAhead !== !!model.flipped;
    const size = Math.max(6, width * 0.42);
    const t = el("text", {
      x: x + width / 2,
      y: atBottom ? y + h - 3 : y + 3 + size,
      "text-anchor": "middle",
      "font-size": size,
      "font-weight": 700,
      fill: whiteAhead ? "rgb(43,41,38)" : "rgb(235,235,230)",
    }, g);
    t.textContent = bar.text;
  }

  function drawHud(board) {
    const s = model.style;
    const info = model.hud;
    if (!model.content || !s.showHud || !info) {
      hud.style.display = "none";
      keys.style.display = "none";
      return;
    }
    const alts = info.alternatives || [];
    const height = HUD_ROW + (alts.length ? HUD_ALT_ROW : 0);
    const [vw, vh] = viewport();
    let top = board[1] + board[3] + 8;
    if (top + height > vh - 4) top = board[1] - 8 - height;
    if (top < 4) top = board[1] + board[3] - height - 6;
    hud.style.display = "block";
    hud.style.left = `${Math.max(4, Math.min(board[0], vw - board[2] - 4))}px`;
    hud.style.top = `${top}px`;
    hud.style.width = `${board[2]}px`;
    hud.style.height = `${height}px`;
    hud.classList.toggle("muted", !!info.muted);
    hud.classList.toggle("hint", !!info.hint);
    hud.querySelector(".bar").style.background = info.muted ? "#6e6c68" : s.color;
    hud.querySelector(".label .lab").textContent = info.label;
    const note = hud.querySelector(".label .note");
    note.textContent = model.note ? model.note.text : "";
    note.style.color = model.note && model.note.color ? model.note.color : "#8c8a86";
    note.title = note.textContent;
    hud.querySelector(".move").textContent = info.headline || "—";
    const ev = hud.querySelector(".eval");
    ev.textContent = info.eval || "";
    ev.style.color = /^\+|^M/.test(info.eval || "") ? "#81b64c" : /^-/.test(info.eval || "") ? "#bababa" : "#8c8a86";
    hud.querySelector(".meta").textContent = info.meta || "";
    const buttons = hud.querySelector(".buttons");
    buttons.style.display = s.showButtons ? "flex" : "none";
    // Keep the note on the label row clear of the buttons.
    hud.querySelector(".label").style.right = s.showButtons ? `${buttons.offsetWidth + 16}px` : "10px";
    buttons.querySelector("[data-action=keybinds]").classList.toggle("on", keybindsOpen);
    const hintButton = buttons.querySelector("[data-action=hint_mode]");
    hintButton.classList.toggle("on", !!model.hintMode && model.hintMode !== "off");
    hintButton.title = `Hint mode: ${model.hintMode || "off"} (off / piece / tactic)`;
    const swap = buttons.querySelector("[data-action=toggle_turn]");
    swap.title = model.turn ? `Switch side to move (${model.turn} to move)` : "Switch side to move";
    const row = hud.querySelector(".alts");
    row.replaceChildren();
    for (const a of alts) {
      const span = document.createElement("span");
      span.className = "alt";
      const disc = document.createElement("span");
      disc.className = "disc";
      disc.style.background = a.color;
      disc.textContent = String(a.n);
      const text = document.createElement("span");
      text.textContent = `${a.san} ${a.eval}`;
      span.append(disc, text);
      row.appendChild(span);
    }
    hud.style.pointerEvents = "none";

    if (keybindsOpen) {
      const table = keys.querySelector("table");
      table.replaceChildren();
      for (const { label, key } of shortcuts) {
        const tr = document.createElement("tr");
        const a = document.createElement("td");
        a.textContent = label;
        const b = document.createElement("td");
        b.textContent = key || "not set";
        if (!key) b.className = "muted";
        tr.append(a, b);
        table.appendChild(tr);
      }
      keys.style.display = "block";
      const w = keys.offsetWidth;
      const h = keys.offsetHeight;
      keys.style.left = `${Math.max(4, Math.min(board[0] + board[2] / 2 - w / 2, vw - w - 4))}px`;
      keys.style.top = `${Math.max(4, Math.min(board[1] + board[3] / 2 - h / 2, vh - h - 4))}px`;
    } else {
      keys.style.display = "none";
    }
  }

  // ------------------------------------------------------------------ selecting
  function startSelect() {
    return new Promise((resolve) => {
      if (selecting) selecting.finish(null);
      let start = null;
      const finish = (rect) => {
        selectLayer.style.display = "none";
        selectBox.style.display = "none";
        selectLayer.removeEventListener("pointerdown", down);
        selectLayer.removeEventListener("pointermove", move);
        selectLayer.removeEventListener("pointerup", up);
        window.removeEventListener("keydown", key, true);
        selecting = null;
        render();
        resolve(rect ? { rect, viewport: viewport() } : null);
      };
      const box = (e) => {
        const x = Math.min(start[0], e.clientX);
        const y = Math.min(start[1], e.clientY);
        return [x, y, Math.abs(e.clientX - start[0]), Math.abs(e.clientY - start[1])];
      };
      const down = (e) => {
        start = [e.clientX, e.clientY];
        selectLayer.setPointerCapture(e.pointerId);
      };
      const move = (e) => {
        if (!start) return;
        const r = box(e);
        Object.assign(selectBox.style, { display: "block", left: `${r[0]}px`, top: `${r[1]}px`, width: `${r[2]}px`, height: `${r[3]}px` });
      };
      const up = (e) => {
        if (!start) return;
        const r = box(e);
        start = null;
        if (r[2] >= 40 && r[3] >= 40) finish(r);
        else selectBox.style.display = "none";
      };
      const key = (e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          finish(null);
        }
      };
      selecting = { finish };
      host.style.display = "block";
      selectLayer.style.display = "block";
      selectLayer.addEventListener("pointerdown", down);
      selectLayer.addEventListener("pointermove", move);
      selectLayer.addEventListener("pointerup", up);
      window.addEventListener("keydown", key, true);
      render();
    });
  }

  // ------------------------------------------------------------------ messages
  const frames = (n) =>
    new Promise((resolve) => {
      const timeout = setTimeout(resolve, 120);
      const step = () => {
        if (--n <= 0) {
          clearTimeout(timeout);
          resolve();
        } else requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    });

  function status() {
    return { ok: true, hasBoard: !!anchor, domTracking: domTracking(), viewport: viewport(), url: location.href };
  }

  async function handle(msg) {
    switch (msg.type) {
      case "ping":
      case "status":
        return status();
      case "findCandidates":
        return { viewport: viewport(), candidates: findCandidates() };
      case "setAnchor":
        setAnchor(msg.id, msg.rect);
        return status();
      case "clear":
        anchor = null;
        unwatchBoard();
        render();
        return status();
      case "prepareCapture": {
        const rect = boardRect();
        const drawn = svg.style.visibility !== "hidden" && layer.childNodes.length > 0;
        capturing = true;
        svg.style.visibility = "hidden";
        if (drawn) await frames(2);
        return { rect, viewport: viewport(), bottom: screenBottom(rect) };
      }
      case "endCapture":
        capturing = false;
        svg.style.visibility = "visible";
        return { ok: true };
      case "startSelect":
        return startSelect();
      case "overlay":
        model = msg.model;
        shortcuts = msg.shortcuts || [];
        render();
        return { ok: true };
      case "flash":
        flashUntil = performance.now() + FLASH_MS;
        render();
        return { ok: true };
      default:
        return { ok: false };
    }
  }

  const listener = (msg, _sender, sendResponse) => {
    if (!msg || msg.target !== "dobetter-page") return false;
    handle(msg).then(sendResponse, (error) => sendResponse({ ok: false, error: String(error) }));
    return true;
  };
  chrome.runtime.onMessage.addListener(listener);

  function dispose() {
    if (disposed) return;
    disposed = true;
    unwatchBoard();
    clearInterval(layoutTimer);
    clearTimeout(activityTimer);
    cancelAnimationFrame(rafId);
    document.removeEventListener("pointerup", onUserInput, true);
    document.removeEventListener("keyup", onUserInput, true);
    document.removeEventListener("drop", onUserInput, true);
    window.removeEventListener("scroll", onLayout, true);
    window.removeEventListener("resize", onLayout);
    try {
      chrome.runtime.onMessage.removeListener(listener);
    } catch {
      // the extension context is already gone
    }
    host.remove();
  }

  window.__doBetter = {
    alive: () => {
      try {
        return !disposed && !!chrome.runtime?.id;
      } catch {
        return false;
      }
    },
    dispose,
  };
})();
