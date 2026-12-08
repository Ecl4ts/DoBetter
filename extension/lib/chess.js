// A small chess board with legal move generation, modelled on python-chess so
// the desktop app's tracking logic ports one-to-one.
//
// Squares are 0..63 with a1 = 0, b1 = 1, ..., h8 = 63 (python-chess order).
// Colours are booleans: WHITE = true, BLACK = false.

export const WHITE = true;
export const BLACK = false;
export const PAWN = 1;
export const KNIGHT = 2;
export const BISHOP = 3;
export const ROOK = 4;
export const QUEEN = 5;
export const KING = 6;

export const STARTING_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
export const STARTING_BOARD_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR";

// Castling rights, keyed by the rook's home square like python-chess.
export const CASTLE_K = 1; // h1
export const CASTLE_Q = 2; // a1
export const CASTLE_k = 4; // h8
export const CASTLE_q = 8; // a8
export const RIGHT_BITS = { K: CASTLE_K, Q: CASTLE_Q, k: CASTLE_k, q: CASTLE_q };
const RIGHT_ROOK_SQUARE = { 7: CASTLE_K, 0: CASTLE_Q, 63: CASTLE_k, 56: CASTLE_q };

export const STATUS_VALID = 0;
export const STATUS_NO_WHITE_KING = 1 << 0;
export const STATUS_NO_BLACK_KING = 1 << 1;
export const STATUS_TOO_MANY_KINGS = 1 << 2;
export const STATUS_TOO_MANY_WHITE_PAWNS = 1 << 3;
export const STATUS_TOO_MANY_BLACK_PAWNS = 1 << 4;
export const STATUS_PAWNS_ON_BACKRANK = 1 << 5;
export const STATUS_TOO_MANY_WHITE_PIECES = 1 << 6;
export const STATUS_TOO_MANY_BLACK_PIECES = 1 << 7;
export const STATUS_BAD_CASTLING_RIGHTS = 1 << 8;
export const STATUS_INVALID_EP_SQUARE = 1 << 9;
export const STATUS_OPPOSITE_CHECK = 1 << 10;
export const STATUS_EMPTY = 1 << 11;
export const STATUS_TOO_MANY_CHECKERS = 1 << 12;
export const STATUS_IMPOSSIBLE_CHECK = 1 << 13;

const TYPE_LETTERS = " pnbrqk";

export const squareFile = (sq) => sq & 7;
export const squareRank = (sq) => sq >> 3;
export const square = (file, rank) => rank * 8 + file;
export const squareName = (sq) => "abcdefgh"[sq & 7] + String((sq >> 3) + 1);

export function parseSquare(name) {
  if (typeof name !== "string" || name.length !== 2) throw new Error(`Bad square: ${name}`);
  const file = name.charCodeAt(0) - 97;
  const rank = name.charCodeAt(1) - 49;
  if (file < 0 || file > 7 || rank < 0 || rank > 7) throw new Error(`Bad square: ${name}`);
  return rank * 8 + file;
}

// Piece codes: type (1..6) plus 8 for black. 0 = empty.
export const pieceCode = (type, color) => type | (color ? 0 : 8);
export const codeType = (code) => code & 7;
export const codeColor = (code) => (code & 8) === 0;

export function codeSymbol(code) {
  const type = code & 7;
  if (!type || type > KING) return null;
  const letter = TYPE_LETTERS[type];
  return code & 8 ? letter : letter.toUpperCase();
}

export function symbolCode(symbol) {
  if (!symbol) return 0;
  const type = TYPE_LETTERS.indexOf(symbol.toLowerCase());
  if (type <= 0) throw new Error(`Bad piece symbol: ${symbol}`);
  return pieceCode(type, symbol === symbol.toUpperCase());
}

export class Move {
  constructor(from, to, promotion = 0) {
    this.from = from;
    this.to = to;
    this.promotion = promotion;
  }

  uci() {
    return squareName(this.from) + squareName(this.to) + (this.promotion ? TYPE_LETTERS[this.promotion] : "");
  }

  equals(other) {
    return !!other && other.from === this.from && other.to === this.to && (other.promotion || 0) === (this.promotion || 0);
  }

  key() {
    return this.from | (this.to << 6) | ((this.promotion || 0) << 12);
  }

  static fromUci(text) {
    if (typeof text !== "string" || text.length < 4 || text.length > 5) throw new Error(`Bad UCI move: ${text}`);
    const from = parseSquare(text.slice(0, 2));
    const to = parseSquare(text.slice(2, 4));
    let promotion = 0;
    if (text.length === 5) {
      promotion = TYPE_LETTERS.indexOf(text[4].toLowerCase());
      if (promotion < KNIGHT || promotion > QUEEN) throw new Error(`Bad UCI move: ${text}`);
    }
    return new Move(from, to, promotion);
  }
}

// ---------------------------------------------------------------- tables
const KNIGHT_STEPS = [[1, 2], [2, 1], [2, -1], [1, -2], [-1, -2], [-2, -1], [-2, 1], [-1, 2]];
const KING_STEPS = [[1, 0], [1, 1], [0, 1], [-1, 1], [-1, 0], [-1, -1], [0, -1], [1, -1]];
const ROOK_DIRS = [[1, 0], [-1, 0], [0, 1], [0, -1]];
const BISHOP_DIRS = [[1, 1], [1, -1], [-1, 1], [-1, -1]];

function stepTable(steps) {
  const table = [];
  for (let sq = 0; sq < 64; sq++) {
    const f = sq & 7;
    const r = sq >> 3;
    const out = [];
    for (const [df, dr] of steps) {
      const nf = f + df;
      const nr = r + dr;
      if (nf >= 0 && nf < 8 && nr >= 0 && nr < 8) out.push(nr * 8 + nf);
    }
    table.push(out);
  }
  return table;
}

function rayTable(dirs) {
  const table = [];
  for (let sq = 0; sq < 64; sq++) {
    const rays = [];
    for (const [df, dr] of dirs) {
      const ray = [];
      let f = (sq & 7) + df;
      let r = (sq >> 3) + dr;
      while (f >= 0 && f < 8 && r >= 0 && r < 8) {
        ray.push(r * 8 + f);
        f += df;
        r += dr;
      }
      rays.push(ray);
    }
    table.push(rays);
  }
  return table;
}

const KNIGHT_TABLE = stepTable(KNIGHT_STEPS);
const KING_TABLE = stepTable(KING_STEPS);
const ROOK_RAYS = rayTable(ROOK_DIRS);
const BISHOP_RAYS = rayTable(BISHOP_DIRS);

const isDarkSquare = (sq) => ((sq & 7) + (sq >> 3)) % 2 === 0;

// ---------------------------------------------------------------- board
export class Board {
  constructor(fen = STARTING_FEN) {
    this.squares = new Int8Array(64);
    this.turn = WHITE;
    this.castling = 0;
    this.ep = -1;
    this.halfmove = 0;
    this.fullmove = 1;
    this.stack = [];
    if (fen !== null) this.setFen(fen);
  }

  copy({ stack = true } = {}) {
    const b = new Board(null);
    b.squares.set(this.squares);
    b.turn = this.turn;
    b.castling = this.castling;
    b.ep = this.ep;
    b.halfmove = this.halfmove;
    b.fullmove = this.fullmove;
    b.stack = stack ? this.stack.map((e) => ({ ...e })) : [];
    return b;
  }

  // ------------------------------------------------------------ FEN
  setFen(fen) {
    const parts = String(fen).trim().split(/\s+/);
    if (parts.length < 1 || parts.length > 6) throw new Error("FEN must have 1 to 6 fields");
    const [placement, turn = "w", castling = "-", ep = "-", half = "0", full = "1"] = parts;
    const rows = placement.split("/");
    if (rows.length !== 8) throw new Error("FEN board must have 8 ranks");
    const squares = new Int8Array(64);
    rows.forEach((row, i) => {
      const rank = 7 - i;
      let file = 0;
      let lastDigit = false;
      for (const ch of row) {
        if (ch >= "1" && ch <= "8") {
          if (lastDigit) throw new Error("FEN has two digits in a row");
          file += Number(ch);
          lastDigit = true;
        } else {
          if (file > 7) throw new Error("FEN rank is too long");
          squares[rank * 8 + file] = symbolCode(ch);
          file += 1;
          lastDigit = false;
        }
      }
      if (file !== 8) throw new Error(`FEN rank ${8 - i} does not have 8 squares`);
    });
    if (turn !== "w" && turn !== "b") throw new Error("FEN side to move must be w or b");
    if (!/^(-|[KQkq]{1,4})$/.test(castling)) throw new Error("FEN castling field is invalid");
    if (ep !== "-" && !/^[a-h][36]$/.test(ep)) throw new Error("FEN en passant square is invalid");
    const halfmove = Number.parseInt(half, 10);
    const fullmove = Number.parseInt(full, 10);
    if (!Number.isFinite(halfmove) || halfmove < 0) throw new Error("FEN halfmove clock is invalid");
    if (!Number.isFinite(fullmove) || fullmove < 0) throw new Error("FEN fullmove number is invalid");
    this.squares = squares;
    this.turn = turn === "w";
    this.castling = 0;
    if (castling !== "-") for (const ch of castling) this.castling |= RIGHT_BITS[ch];
    this.ep = ep === "-" ? -1 : parseSquare(ep);
    this.halfmove = halfmove;
    this.fullmove = Math.max(1, fullmove);
    this.stack = [];
  }

  boardFen() {
    const rows = [];
    for (let rank = 7; rank >= 0; rank--) {
      let row = "";
      let empty = 0;
      for (let file = 0; file < 8; file++) {
        const code = this.squares[rank * 8 + file];
        if (!code) {
          empty += 1;
        } else {
          if (empty) row += empty;
          empty = 0;
          row += codeSymbol(code);
        }
      }
      if (empty) row += empty;
      rows.push(row);
    }
    return rows.join("/");
  }

  castlingText() {
    let out = "";
    if (this.castling & CASTLE_K) out += "K";
    if (this.castling & CASTLE_Q) out += "Q";
    if (this.castling & CASTLE_k) out += "k";
    if (this.castling & CASTLE_q) out += "q";
    return out;
  }

  epd() {
    const ep = this.hasLegalEnPassant() ? squareName(this.ep) : "-";
    return `${this.boardFen()} ${this.turn ? "w" : "b"} ${this.castlingText() || "-"} ${ep}`;
  }

  fen() {
    return `${this.epd()} ${this.halfmove} ${this.fullmove}`;
  }

  transpositionKey() {
    return this.epd();
  }

  // ------------------------------------------------------------ pieces
  pieceAt(sq) {
    return this.squares[sq];
  }

  symbolAt(sq) {
    return codeSymbol(this.squares[sq]);
  }

  setPieceAt(sq, symbolOrCode) {
    this.squares[sq] = typeof symbolOrCode === "number" ? symbolOrCode : symbolCode(symbolOrCode);
  }

  removePieceAt(sq) {
    this.squares[sq] = 0;
  }

  pieceMap() {
    const out = new Map();
    for (let sq = 0; sq < 64; sq++) if (this.squares[sq]) out.set(sq, this.squares[sq]);
    return out;
  }

  king(color) {
    const code = pieceCode(KING, color);
    for (let sq = 0; sq < 64; sq++) if (this.squares[sq] === code) return sq;
    return -1;
  }

  // ------------------------------------------------------------ attacks
  attackers(color, sq) {
    const out = [];
    const s = this.squares;
    const pawn = pieceCode(PAWN, color);
    const f = sq & 7;
    // A white pawn attacks upwards, so it sits one rank below the target.
    const pr = (sq >> 3) + (color ? -1 : 1);
    if (pr >= 0 && pr < 8) {
      if (f > 0 && s[pr * 8 + f - 1] === pawn) out.push(pr * 8 + f - 1);
      if (f < 7 && s[pr * 8 + f + 1] === pawn) out.push(pr * 8 + f + 1);
    }
    const knight = pieceCode(KNIGHT, color);
    for (const from of KNIGHT_TABLE[sq]) if (s[from] === knight) out.push(from);
    const king = pieceCode(KING, color);
    for (const from of KING_TABLE[sq]) if (s[from] === king) out.push(from);
    const rook = pieceCode(ROOK, color);
    const bishop = pieceCode(BISHOP, color);
    const queen = pieceCode(QUEEN, color);
    for (const ray of ROOK_RAYS[sq]) {
      for (const from of ray) {
        const code = s[from];
        if (!code) continue;
        if (code === rook || code === queen) out.push(from);
        break;
      }
    }
    for (const ray of BISHOP_RAYS[sq]) {
      for (const from of ray) {
        const code = s[from];
        if (!code) continue;
        if (code === bishop || code === queen) out.push(from);
        break;
      }
    }
    return out;
  }

  isAttackedBy(color, sq) {
    const s = this.squares;
    const f = sq & 7;
    const pr = (sq >> 3) + (color ? -1 : 1);
    const pawn = pieceCode(PAWN, color);
    if (pr >= 0 && pr < 8) {
      if (f > 0 && s[pr * 8 + f - 1] === pawn) return true;
      if (f < 7 && s[pr * 8 + f + 1] === pawn) return true;
    }
    const knight = pieceCode(KNIGHT, color);
    for (const from of KNIGHT_TABLE[sq]) if (s[from] === knight) return true;
    const king = pieceCode(KING, color);
    for (const from of KING_TABLE[sq]) if (s[from] === king) return true;
    const rook = pieceCode(ROOK, color);
    const bishop = pieceCode(BISHOP, color);
    const queen = pieceCode(QUEEN, color);
    for (const ray of ROOK_RAYS[sq]) {
      for (const from of ray) {
        const code = s[from];
        if (!code) continue;
        if (code === rook || code === queen) return true;
        break;
      }
    }
    for (const ray of BISHOP_RAYS[sq]) {
      for (const from of ray) {
        const code = s[from];
        if (!code) continue;
        if (code === bishop || code === queen) return true;
        break;
      }
    }
    return false;
  }

  checkers() {
    const king = this.king(this.turn);
    return king < 0 ? [] : this.attackers(!this.turn, king);
  }

  isCheck() {
    const king = this.king(this.turn);
    return king >= 0 && this.isAttackedBy(!this.turn, king);
  }

  // ------------------------------------------------------------ moves
  pseudoLegalMoves() {
    const moves = [];
    const s = this.squares;
    const us = this.turn;
    const colorBit = us ? 0 : 8;
    const isOurs = (code) => code !== 0 && (code & 8) === colorBit;
    const isTheirs = (code) => code !== 0 && (code & 8) !== colorBit;
    const forward = us ? 8 : -8;
    const startRank = us ? 1 : 6;
    const promoRank = us ? 7 : 0;

    const addPawn = (from, to) => {
      if (to >> 3 === promoRank) {
        for (const p of [QUEEN, ROOK, BISHOP, KNIGHT]) moves.push(new Move(from, to, p));
      } else {
        moves.push(new Move(from, to));
      }
    };

    for (let from = 0; from < 64; from++) {
      const code = s[from];
      if (!isOurs(code)) continue;
      const type = code & 7;
      if (type === PAWN) {
        const one = from + forward;
        if (one >= 0 && one < 64 && !s[one]) {
          addPawn(from, one);
          const two = one + forward;
          if (from >> 3 === startRank && !s[two]) moves.push(new Move(from, two));
        }
        const f = from & 7;
        for (const df of [-1, 1]) {
          if (f + df < 0 || f + df > 7) continue;
          const to = one + df;
          if (to < 0 || to > 63) continue;
          if (isTheirs(s[to])) addPawn(from, to);
          else if (to === this.ep && !s[to]) moves.push(new Move(from, to));
        }
      } else if (type === KNIGHT || type === KING) {
        const table = type === KNIGHT ? KNIGHT_TABLE : KING_TABLE;
        for (const to of table[from]) if (!isOurs(s[to])) moves.push(new Move(from, to));
      } else {
        const rays = [];
        if (type === ROOK || type === QUEEN) rays.push(...ROOK_RAYS[from]);
        if (type === BISHOP || type === QUEEN) rays.push(...BISHOP_RAYS[from]);
        for (const ray of rays) {
          for (const to of ray) {
            const target = s[to];
            if (!target) {
              moves.push(new Move(from, to));
              continue;
            }
            if (isTheirs(target)) moves.push(new Move(from, to));
            break;
          }
        }
      }
    }
    this._castlingMoves(moves);
    return moves;
  }

  _castlingMoves(moves) {
    const us = this.turn;
    const s = this.squares;
    const home = us ? 4 : 60;
    if (s[home] !== pieceCode(KING, us)) return;
    const them = !us;
    const rook = pieceCode(ROOK, us);
    const kBit = us ? CASTLE_K : CASTLE_k;
    const qBit = us ? CASTLE_Q : CASTLE_q;
    if (this.castling & kBit && s[home + 3] === rook && !s[home + 1] && !s[home + 2]) {
      if (!this.isAttackedBy(them, home) && !this.isAttackedBy(them, home + 1) && !this.isAttackedBy(them, home + 2)) {
        moves.push(new Move(home, home + 2));
      }
    }
    if (this.castling & qBit && s[home - 4] === rook && !s[home - 1] && !s[home - 2] && !s[home - 3]) {
      if (!this.isAttackedBy(them, home) && !this.isAttackedBy(them, home - 1) && !this.isAttackedBy(them, home - 2)) {
        moves.push(new Move(home, home - 2));
      }
    }
  }

  legalMoves() {
    const us = this.turn;
    const out = [];
    for (const move of this.pseudoLegalMoves()) {
      this.push(move);
      const king = this.king(us);
      const legal = king < 0 || !this.isAttackedBy(!us, king);
      this.pop();
      if (legal) out.push(move);
    }
    return out;
  }

  hasLegalMove() {
    const us = this.turn;
    for (const move of this.pseudoLegalMoves()) {
      this.push(move);
      const king = this.king(us);
      const legal = king < 0 || !this.isAttackedBy(!us, king);
      this.pop();
      if (legal) return true;
    }
    return false;
  }

  isLegal(move) {
    if (!move) return false;
    return this.legalMoves().some((m) => m.equals(move));
  }

  isCastling(move) {
    const code = this.squares[move.from];
    return (code & 7) === KING && Math.abs((move.to & 7) - (move.from & 7)) === 2;
  }

  isEnPassant(move) {
    const code = this.squares[move.from];
    return (code & 7) === PAWN && move.to === this.ep && (move.to & 7) !== (move.from & 7) && !this.squares[move.to];
  }

  isCapture(move) {
    return !!this.squares[move.to] || this.isEnPassant(move);
  }

  push(move) {
    const s = this.squares;
    const code = s[move.from];
    const type = code & 7;
    const entry = {
      move,
      captured: s[move.to],
      castling: this.castling,
      ep: this.ep,
      halfmove: this.halfmove,
      fullmove: this.fullmove,
      epCapture: -1,
      rookFrom: -1,
      rookTo: -1,
    };
    let reset = type === PAWN || !!s[move.to];
    // En passant removes the pawn beside the destination.
    if (type === PAWN && move.to === this.ep && (move.to & 7) !== (move.from & 7) && !s[move.to]) {
      const victim = move.to + (this.turn ? -8 : 8);
      entry.epCapture = victim;
      entry.captured = s[victim];
      s[victim] = 0;
      reset = true;
    }
    s[move.to] = move.promotion ? pieceCode(move.promotion, this.turn) : code;
    s[move.from] = 0;
    if (type === KING && Math.abs((move.to & 7) - (move.from & 7)) === 2) {
      const rank = move.from & 56;
      const kingside = (move.to & 7) === 6;
      entry.rookFrom = rank + (kingside ? 7 : 0);
      entry.rookTo = rank + (kingside ? 5 : 3);
      s[entry.rookTo] = s[entry.rookFrom];
      s[entry.rookFrom] = 0;
    }
    // Rights are lost when the king moves or a rook square is touched.
    if (type === KING) this.castling &= this.turn ? ~(CASTLE_K | CASTLE_Q) : ~(CASTLE_k | CASTLE_q);
    const fromBit = RIGHT_ROOK_SQUARE[move.from];
    const toBit = RIGHT_ROOK_SQUARE[move.to];
    if (fromBit) this.castling &= ~fromBit;
    if (toBit) this.castling &= ~toBit;
    this.ep = type === PAWN && Math.abs(move.to - move.from) === 16 ? (move.to + move.from) >> 1 : -1;
    this.halfmove = reset ? 0 : this.halfmove + 1;
    if (!this.turn) this.fullmove += 1;
    this.turn = !this.turn;
    this.stack.push(entry);
  }

  pop() {
    const entry = this.stack.pop();
    if (!entry) throw new Error("pop from empty move stack");
    const s = this.squares;
    const move = entry.move;
    this.turn = !this.turn;
    const moved = move.promotion ? pieceCode(PAWN, this.turn) : s[move.to];
    s[move.from] = moved;
    if (entry.epCapture >= 0) {
      s[move.to] = 0;
      s[entry.epCapture] = entry.captured;
    } else {
      s[move.to] = entry.captured;
    }
    if (entry.rookFrom >= 0) {
      s[entry.rookFrom] = s[entry.rookTo];
      s[entry.rookTo] = 0;
    }
    this.castling = entry.castling;
    this.ep = entry.ep;
    this.halfmove = entry.halfmove;
    this.fullmove = entry.fullmove;
    return move;
  }

  hasLegalEnPassant() {
    if (this.ep < 0) return false;
    const pawn = pieceCode(PAWN, this.turn);
    const f = this.ep & 7;
    const r = (this.ep >> 3) + (this.turn ? -1 : 1);
    if (r < 0 || r > 7) return false;
    for (const df of [-1, 1]) {
      if (f + df < 0 || f + df > 7) continue;
      const from = r * 8 + f + df;
      if (this.squares[from] !== pawn) continue;
      const move = new Move(from, this.ep);
      const us = this.turn;
      this.push(move);
      const king = this.king(us);
      const ok = king < 0 || !this.isAttackedBy(!us, king);
      this.pop();
      if (ok) return true;
    }
    return false;
  }

  // ------------------------------------------------------------ SAN
  san(move) {
    const s = this.squares;
    const code = s[move.from];
    const type = code & 7;
    let text;
    if (this.isCastling(move)) {
      text = (move.to & 7) === 6 ? "O-O" : "O-O-O";
    } else {
      const capture = this.isCapture(move);
      if (type === PAWN) {
        text = capture ? "abcdefgh"[move.from & 7] + "x" : "";
        text += squareName(move.to);
        if (move.promotion) text += "=" + TYPE_LETTERS[move.promotion].toUpperCase();
      } else {
        text = TYPE_LETTERS[type].toUpperCase();
        const others = this.legalMoves().filter(
          (m) => m.to === move.to && m.from !== move.from && s[m.from] === code,
        );
        if (others.length) {
          const sameFile = others.some((m) => (m.from & 7) === (move.from & 7));
          const sameRank = others.some((m) => m.from >> 3 === move.from >> 3);
          if (!sameFile) text += "abcdefgh"[move.from & 7];
          else if (!sameRank) text += String((move.from >> 3) + 1);
          else text += squareName(move.from);
        }
        if (capture) text += "x";
        text += squareName(move.to);
      }
    }
    this.push(move);
    if (this.isCheck()) text += this.hasLegalMove() ? "+" : "#";
    this.pop();
    return text;
  }

  // ------------------------------------------------------------ game end
  isCheckmate() {
    return this.isCheck() && !this.hasLegalMove();
  }

  isStalemate() {
    return !this.isCheck() && !this.hasLegalMove();
  }

  hasInsufficientMaterial(color) {
    const s = this.squares;
    let own = 0;
    let knights = 0;
    let bishops = false;
    for (let sq = 0; sq < 64; sq++) {
      const code = s[sq];
      if (!code || codeColor(code) !== color) continue;
      own += 1;
      const type = code & 7;
      if (type === PAWN || type === ROOK || type === QUEEN) return false;
      if (type === KNIGHT) knights += 1;
      if (type === BISHOP) bishops = true;
    }
    if (knights) {
      // King and knight against a bare king (or only queens): no mate.
      if (own > 2) return false;
      for (let sq = 0; sq < 64; sq++) {
        const code = s[sq];
        if (code && codeColor(code) !== color && (code & 7) !== KING && (code & 7) !== QUEEN) return false;
      }
      return true;
    }
    if (bishops) {
      let dark = false;
      let light = false;
      for (let sq = 0; sq < 64; sq++) {
        const code = s[sq];
        if (!code) continue;
        const type = code & 7;
        if (type === PAWN || type === KNIGHT) return false;
        if (type === BISHOP) {
          if (isDarkSquare(sq)) dark = true;
          else light = true;
        }
      }
      return !(dark && light);
    }
    return true;
  }

  isInsufficientMaterial() {
    return this.hasInsufficientMaterial(WHITE) && this.hasInsufficientMaterial(BLACK);
  }

  isFiftyMoves() {
    return this.halfmove >= 100 && this.hasLegalMove();
  }

  isRepetition(count = 3) {
    const key = this.transpositionKey();
    let seen = 1;
    const board = this.copy();
    while (board.stack.length) {
      board.pop();
      if (board.transpositionKey() === key) {
        seen += 1;
        if (seen >= count) return true;
      }
    }
    return false;
  }

  isGameOver({ claimDraw = false } = {}) {
    if (!this.hasLegalMove()) return true;
    if (this.isInsufficientMaterial()) return true;
    if (this.halfmove >= 150) return true;
    if (claimDraw && (this.halfmove >= 100 || this.isRepetition(3))) return true;
    return this.isRepetition(5);
  }

  result({ claimDraw = false } = {}) {
    if (this.isCheckmate()) return this.turn ? "0-1" : "1-0";
    if (this.isGameOver({ claimDraw })) return "1/2-1/2";
    return "*";
  }

  // ------------------------------------------------------------ validity
  status() {
    let errors = STATUS_VALID;
    const s = this.squares;
    let any = false;
    const kings = { true: 0, false: 0 };
    const pawns = { true: 0, false: 0 };
    const pieces = { true: 0, false: 0 };
    for (let sq = 0; sq < 64; sq++) {
      const code = s[sq];
      if (!code) continue;
      any = true;
      const color = codeColor(code);
      pieces[color] += 1;
      const type = code & 7;
      if (type === KING) kings[color] += 1;
      if (type === PAWN) {
        pawns[color] += 1;
        if (sq < 8 || sq >= 56) errors |= STATUS_PAWNS_ON_BACKRANK;
      }
    }
    if (!any) errors |= STATUS_EMPTY;
    if (!kings[true]) errors |= STATUS_NO_WHITE_KING;
    if (!kings[false]) errors |= STATUS_NO_BLACK_KING;
    if (kings[true] + kings[false] > 2) errors |= STATUS_TOO_MANY_KINGS;
    if (pawns[true] > 8) errors |= STATUS_TOO_MANY_WHITE_PAWNS;
    if (pawns[false] > 8) errors |= STATUS_TOO_MANY_BLACK_PAWNS;
    if (pieces[true] > 16) errors |= STATUS_TOO_MANY_WHITE_PIECES;
    if (pieces[false] > 16) errors |= STATUS_TOO_MANY_BLACK_PIECES;
    if (this.castling !== this._cleanCastling()) errors |= STATUS_BAD_CASTLING_RIGHTS;
    if (this.ep >= 0) {
      const wantRank = this.turn ? 5 : 2;
      const pawnSq = this.ep + (this.turn ? -8 : 8);
      const behind = this.ep + (this.turn ? 8 : -8);
      if (this.ep >> 3 !== wantRank || s[pawnSq] !== pieceCode(PAWN, !this.turn) || s[this.ep] || s[behind]) {
        errors |= STATUS_INVALID_EP_SQUARE;
      }
    }
    if (!(errors & (STATUS_NO_WHITE_KING | STATUS_NO_BLACK_KING | STATUS_TOO_MANY_KINGS))) {
      const theirKing = this.king(!this.turn);
      if (theirKing >= 0 && this.isAttackedBy(this.turn, theirKing)) errors |= STATUS_OPPOSITE_CHECK;
      const checkers = this.checkers();
      if (checkers.length > 2) errors |= STATUS_TOO_MANY_CHECKERS;
      else if (checkers.length === 2 && checkers.every((sq) => (s[sq] & 7) === PAWN)) errors |= STATUS_IMPOSSIBLE_CHECK;
    }
    return errors;
  }

  _cleanCastling() {
    const s = this.squares;
    let rights = this.castling;
    if (s[4] !== pieceCode(KING, WHITE)) rights &= ~(CASTLE_K | CASTLE_Q);
    if (s[60] !== pieceCode(KING, BLACK)) rights &= ~(CASTLE_k | CASTLE_q);
    if (s[7] !== pieceCode(ROOK, WHITE)) rights &= ~CASTLE_K;
    if (s[0] !== pieceCode(ROOK, WHITE)) rights &= ~CASTLE_Q;
    if (s[63] !== pieceCode(ROOK, BLACK)) rights &= ~CASTLE_k;
    if (s[56] !== pieceCode(ROOK, BLACK)) rights &= ~CASTLE_q;
    return rights;
  }

  isValid() {
    return this.status() === STATUS_VALID;
  }

  perft(depth) {
    if (depth === 0) return 1;
    let nodes = 0;
    for (const move of this.legalMoves()) {
      if (depth === 1) {
        nodes += 1;
        continue;
      }
      this.push(move);
      nodes += this.perft(depth - 1);
      this.pop();
    }
    return nodes;
  }
}

export function describeStatus(status) {
  if (status === STATUS_VALID) return "";
  const names = [
    [STATUS_EMPTY, "The board is empty"],
    [STATUS_NO_WHITE_KING, "White king is missing"],
    [STATUS_NO_BLACK_KING, "Black king is missing"],
    [STATUS_TOO_MANY_KINGS, "Too many kings"],
    [STATUS_TOO_MANY_WHITE_PAWNS, "Too many white pawns"],
    [STATUS_TOO_MANY_BLACK_PAWNS, "Too many black pawns"],
    [STATUS_TOO_MANY_WHITE_PIECES, "Too many white pieces"],
    [STATUS_TOO_MANY_BLACK_PIECES, "Too many black pieces"],
    [STATUS_PAWNS_ON_BACKRANK, "Pawns on the back rank"],
    [STATUS_BAD_CASTLING_RIGHTS, "Invalid castling rights"],
    [STATUS_INVALID_EP_SQUARE, "Invalid en passant square"],
    [STATUS_OPPOSITE_CHECK, "The side not to move is in check"],
    [STATUS_TOO_MANY_CHECKERS, "Too many pieces giving check"],
    [STATUS_IMPOSSIBLE_CHECK, "Position contains an impossible check"],
  ];
  const reasons = names.filter(([bit]) => status & bit).map(([, text]) => text);
  return reasons.join(", ") || "Position is not legal";
}
