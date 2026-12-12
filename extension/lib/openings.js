// Opening names for board positions (port of chess_helper/opening_names.py).
//
// The names come from the lichess-org/chess-openings list (public domain,
// CC0), shipped as data/openings.tsv: one line per position keyed by its EPD
// (the FEN without the move counters), so transpositions are recognised too.
// The panel loads the file once with loadOpenings(); tests call
// OPENINGS.load(text) with the file read from disk.

export class OpeningBook {
  constructor(text = "") {
    this.table = new Map();
    if (text) this.load(text);
  }

  load(text) {
    const table = new Map();
    for (const line of String(text).split(/\r?\n/)) {
      if (!line || line.startsWith("#")) continue;
      const parts = line.split("\t");
      if (parts.length >= 3) table.set(parts[0], { eco: parts[1], name: parts[2] });
    }
    this.table = table;
    return this;
  }

  get size() {
    return this.table.size;
  }

  /** {eco, name} of the position on ``board``, or null. */
  lookup(board) {
    try {
      return this.table.get(board.epd()) || null;
    } catch {
      return null;
    }
  }

  isBook(board) {
    return this.lookup(board) !== null;
  }

  /** The name of the last board in ``boards`` that has one. */
  deepest(boards) {
    let found = null;
    for (const board of boards) {
      const hit = this.lookup(board);
      if (hit) found = hit;
    }
    return found;
  }
}

/** The book the review code uses (empty until loaded). */
export const OPENINGS = new OpeningBook();

/** Fetch data/openings.tsv into OPENINGS. Never throws. */
export async function loadOpenings(url) {
  try {
    const response = await fetch(url);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    OPENINGS.load(await response.text());
  } catch (error) {
    console.info("No opening names:", error);
  }
  return OPENINGS;
}
