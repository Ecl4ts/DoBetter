// Settings with defaults and clamping, stored in the extension's local storage.
// Mirrors dobetter/config.py (minus the desktop-only parts).

export const APP_NAME = "DoBetter";
export const MAX_CANDIDATES = 10;

export const THINK_TIME_STEPS_MS = [
  100, 200, 300, 500, 750, 1000, 1500, 2000, 3000, 4000, 5000, 7000, 10000, 15000, 20000, 30000, 45000, 60000,
];

export function thinkTimeIndex(ms) {
  let best = 0;
  THINK_TIME_STEPS_MS.forEach((v, i) => {
    if (Math.abs(v - ms) < Math.abs(THINK_TIME_STEPS_MS[best] - ms)) best = i;
  });
  return best;
}

export function formatThinkTime(ms) {
  const s = ms / 1000;
  if (s < 10) return `${String(Number(s.toFixed(2)))} s`;
  return `${s.toFixed(0)} s`;
}

// Events that can play a sound -> [label, default sound].
export const SOUND_EVENTS = {
  opponent_move: ["Opponent moved", "staplebops-01"],
  best_move: ["Best move ready", "yup-01"],
  my_move: ["Your move detected", "none"],
  warning: ["Needs attention", "nope-03"],
  game_over: ["Game over", "alert-01"],
  hotkey: ["Shortcut pressed", "none"],
  mistake: ["You made a mistake or blunder", "none"],
  opponent_mistake: ["Opponent made a mistake or blunder", "none"],
};

export const HINT_MODES = ["off", "piece", "tactic"];
export const FEEDBACK_MODES = ["off", "mine", "both"];

export const BUNDLED_SOUNDS = [
  "staplebops-01", "staplebops-02", "staplebops-03", "staplebops-04", "staplebops-05", "staplebops-06", "staplebops-07",
  "bip-bop-03", "bip-bop-04", "bip-bop-06", "bip-bop-08", "bip-bop-09",
  "yup-01", "yup-03", "yup-04", "yup-05",
  "alert-01", "alert-02", "alert-04", "alert-05", "alert-06", "alert-07", "alert-08", "alert-10",
  "nope-02", "nope-03", "nope-05", "nope-08", "nope-11", "nope-12",
];

const FAMILIES = { staplebops: "Staple bop", "bip-bop": "Bip-bop", yup: "Yup", alert: "Alert", nope: "Nope" };

export function soundLabel(key) {
  if (key === "none") return "No sound";
  const m = /^([a-z-]+?)-(\d+)$/.exec(key);
  return m ? `${FAMILIES[m[1]] || m[1]} ${Number(m[2])}` : key;
}

// Keyboard shortcuts are extension commands; Chrome lets an extension suggest
// at most four keys, the rest are assigned in the browser's shortcut settings.
export const COMMAND_LABELS = {
  _execute_action: "Open DoBetter",
  scan_now: "Scan now",
  toggle_auto: "Toggle auto-follow",
  toggle_overlay: "Show/hide overlay",
  auto_detect: "Auto-detect board",
  select_board: "Select board",
  toggle_engine: "Stop/start engine",
  toggle_turn: "Switch side to move",
  flip_board: "Flip board",
  copy_fen: "Copy FEN",
  review_game: "Review game",
  hint_mode: "Hint mode (off / piece / tactic)",
};

export function defaultConfig() {
  return {
    board: {
      flipped: false, // the board is shown with Black at the bottom
      user_color: "white",
      side_to_move: "white",
    },
    engine: {
      // "full": Stockfish 19 with its big network (strongest, ~99 MB).
      // "lite": the small network, quicker to start on slow machines.
      variant: "full",
      depth: 18,
      movetime_ms: 2000,
      multipv: 1,
      hash_mb: 64,
      // Analyse the opponent's likely replies while they think.
      ponder: true,
      // On your turn, prefer a move that plays on over a repetition draw,
      // unless it is clearly worse.
      avoid_repetition: true,
      // While the tab or the panel is hidden: no thinking on the opponent's
      // turn and slower board checks.
      power_saver: true,
    },
    capture: {
      auto_follow: true,
      // Safety re-check of the board when the page gives no change signal.
      poll_ms: 2500,
      pixel_change_threshold: 0.35,
      // Look for a board as soon as the panel opens or the page loads.
      auto_detect: true,
    },
    overlay: {
      enabled: true,
      color: "#81B64C",
      width: 10,
      opacity: 0.85,
      show_hud: true,
      only_my_turn: true,
      show_opponent_best: false,
      show_coordinates: false,
      arrows: 3,
      color_2: "#F2A93B",
      color_3: "#4FA3E8",
      animate: true,
      candidates: 5,
      color_candidates: "#B07CE8",
      keep_candidates: true,
      outline_board: false,
      color_outline: "#81B64C",
      show_buttons: true,
      // Evaluation bar beside the board.
      eval_bar: true,
      // off = arrows as usual; piece = only light up the piece to move;
      // tactic = only say whether there is a tactic (no move shown).
      hint_mode: "off",
      // Whether hint mode still shows the score.
      hint_score: true,
      // Grade badge (best, good, mistake...) on the last move:
      // off | mine (your moves) | both (yours and the opponent's).
      move_feedback: "both",
      // 2 = configs still on the old "mine" default were moved to "both" once.
      feedback_version: 2,
      // Name of the opening under the board.
      show_opening: true,
    },
    recognition: {
      score_threshold: 0.7,
      cluster_threshold: 0.95,
      learn_during_play: true,
      trained: false,
    },
    ui: {
      show_advanced: false,
      sounds_enabled: false,
      sounds: Object.fromEntries(Object.entries(SOUND_EVENTS).map(([k, [, v]]) => [k, v])),
      sound_volume: 80,
      last_seen_version: "",
    },
  };
}

const num = (v, d, lo, hi, int = true) => {
  let n = Number(v);
  if (!Number.isFinite(n)) n = d;
  if (int) n = Math.trunc(n);
  return Math.max(lo, Math.min(hi, n));
};
const bool = (v, d) => (typeof v === "boolean" ? v : d);
const colour = (v, d) => (typeof v === "string" && /^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(v) ? v : d);

/** Merge stored data over the defaults and clamp every field. */
export function sanitize(data) {
  const d = defaultConfig();
  const src = data && typeof data === "object" ? data : {};
  const section = (name) => (src[name] && typeof src[name] === "object" ? src[name] : {});
  const b = section("board");
  const e = section("engine");
  const c = section("capture");
  const o = section("overlay");
  const r = section("recognition");
  const u = section("ui");
  const cfg = d;

  cfg.board.flipped = bool(b.flipped, d.board.flipped);
  cfg.board.user_color = ["white", "black"].includes(b.user_color) ? b.user_color : d.board.user_color;
  cfg.board.side_to_move = ["white", "black"].includes(b.side_to_move) ? b.side_to_move : d.board.side_to_move;

  cfg.engine.variant = ["full", "lite"].includes(e.variant) ? e.variant : d.engine.variant;
  cfg.engine.depth = num(e.depth, d.engine.depth, 1, 30);
  cfg.engine.movetime_ms = num(e.movetime_ms, d.engine.movetime_ms, 100, 60000);
  cfg.engine.multipv = num(e.multipv, d.engine.multipv, 1, 3);
  cfg.engine.hash_mb = num(e.hash_mb, d.engine.hash_mb, 16, 512);
  cfg.engine.ponder = bool(e.ponder, d.engine.ponder);
  cfg.engine.avoid_repetition = bool(e.avoid_repetition, d.engine.avoid_repetition);
  cfg.engine.power_saver = bool(e.power_saver, d.engine.power_saver);

  cfg.capture.auto_follow = bool(c.auto_follow, d.capture.auto_follow);
  cfg.capture.poll_ms = num(c.poll_ms, d.capture.poll_ms, 600, 30000);
  cfg.capture.pixel_change_threshold = num(c.pixel_change_threshold, d.capture.pixel_change_threshold, 0, 20, false);
  cfg.capture.auto_detect = bool(c.auto_detect, d.capture.auto_detect);

  cfg.overlay.width = num(o.width, d.overlay.width, 3, 24);
  cfg.overlay.arrows = num(o.arrows, d.overlay.arrows, 1, 3);
  cfg.overlay.candidates = num(o.candidates, d.overlay.candidates, 0, MAX_CANDIDATES);
  cfg.overlay.opacity = num(o.opacity, d.overlay.opacity, 0.15, 1, false);
  for (const name of ["color", "color_2", "color_3", "color_candidates", "color_outline"]) {
    cfg.overlay[name] = colour(o[name], d.overlay[name]);
  }
  for (const name of [
    "enabled", "show_hud", "only_my_turn", "show_opponent_best", "show_coordinates", "animate", "keep_candidates",
    "outline_board", "show_buttons", "eval_bar", "show_opening", "hint_score",
  ]) {
    cfg.overlay[name] = bool(o[name], d.overlay[name]);
  }
  cfg.overlay.hint_mode = HINT_MODES.includes(o.hint_mode) ? o.hint_mode : d.overlay.hint_mode;
  cfg.overlay.move_feedback = FEEDBACK_MODES.includes(o.move_feedback) ? o.move_feedback : d.overlay.move_feedback;
  // 26.3.0 graded only your own moves by default. Rating the opponent's
  // moves too is the default now; "My moves" chosen again afterwards is kept.
  if (o.feedback_version !== 2 && cfg.overlay.move_feedback === "mine") cfg.overlay.move_feedback = "both";
  cfg.overlay.feedback_version = 2;

  cfg.recognition.score_threshold = num(r.score_threshold, d.recognition.score_threshold, 0.4, 0.95, false);
  cfg.recognition.cluster_threshold = num(r.cluster_threshold, d.recognition.cluster_threshold, 0.8, 0.995, false);
  cfg.recognition.learn_during_play = bool(r.learn_during_play, d.recognition.learn_during_play);
  cfg.recognition.trained = bool(r.trained, d.recognition.trained);

  cfg.ui.show_advanced = bool(u.show_advanced, d.ui.show_advanced);
  cfg.ui.sounds_enabled = bool(u.sounds_enabled, d.ui.sounds_enabled);
  cfg.ui.sound_volume = num(u.sound_volume, d.ui.sound_volume, 0, 100);
  cfg.ui.last_seen_version = typeof u.last_seen_version === "string" ? u.last_seen_version.slice(0, 32) : "";
  const chosen = u.sounds && typeof u.sounds === "object" ? u.sounds : {};
  for (const event of Object.keys(SOUND_EVENTS)) {
    const key = chosen[event];
    if (key === "none" || BUNDLED_SOUNDS.includes(key)) cfg.ui.sounds[event] = key;
  }
  return cfg;
}

/** Storage backed by the extension's storage.local (or any { get, set } with the same API). */
export class Store {
  constructor(area) {
    this.area = area;
    this.timers = {};
  }

  async loadConfig() {
    const got = await this.area.get("config");
    return sanitize(got.config);
  }

  async loadTemplates() {
    const got = await this.area.get("templates");
    return got.templates || null;
  }

  /** Debounced write so a burst of changes costs one storage call. */
  save(key, valueFn, delay = 400) {
    clearTimeout(this.timers[key]?.id);
    const write = () => {
      delete this.timers[key];
      this.area.set({ [key]: valueFn() }).catch(() => {});
    };
    this.timers[key] = { id: setTimeout(write, delay), write };
  }

  /** Write everything still waiting (the panel is closing). */
  flush() {
    for (const { id, write } of Object.values(this.timers)) {
      clearTimeout(id);
      write();
    }
  }
}
