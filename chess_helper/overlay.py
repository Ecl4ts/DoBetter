from __future__ import annotations

import math
from typing import Optional, Sequence

import chess
from PySide6.QtCore import QElapsedTimer, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from .vision import index_for_square


def square_rect(square: int, board_rect: QRectF, flipped: bool = False) -> QRectF:
    idx = index_for_square(square)
    if flipped:
        idx = 63 - idx
    row, col = divmod(idx, 8)
    cell = board_rect.width() / 8.0
    return QRectF(
        board_rect.left() + col * cell,
        board_rect.top() + row * cell,
        cell,
        cell,
    )


def _unit(a: QPointF, b: QPointF) -> tuple[float, float, float]:
    dx, dy = b.x() - a.x(), b.y() - a.y()
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return 0.0, 0.0, 0.0
    return dx / length, dy / length, length


def _ink_for(colour: QColor) -> QColor:
    """Dark or white text, whichever reads better on ``colour``."""
    return QColor(30, 29, 27) if colour.lightness() > 150 else QColor(255, 255, 255)


def _ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def _ease_out_back(t: float) -> float:
    t = max(0.0, min(1.0, t))
    c1 = 1.9
    return 1.0 + (c1 + 1.0) * (t - 1.0) ** 3 + c1 * (t - 1.0) ** 2


def draw_landing_ripple(
    painter: QPainter,
    board_rect: QRectF,
    square: int,
    colour: QColor,
    t: float,
    flipped: bool = False,
) -> None:
    """A ring that spreads out of the target square as the arrow lands
    (``t`` runs 0..1 over the ripple's life)."""
    if not 0.0 <= t < 1.0:
        return
    cell = board_rect.width() / 8.0
    rect = square_rect(square, board_rect, flipped)
    grow = _ease_out_cubic(t)
    pad = cell * 0.42 * grow
    alpha = int(220 * (1.0 - t) ** 1.5)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    pen = QPen(QColor(colour.red(), colour.green(), colour.blue(), alpha), max(2.0, cell * 0.08 * (1.0 - t) + 1.0))
    painter.setPen(pen)
    painter.drawRoundedRect(rect.adjusted(-pad, -pad, pad, pad), cell * 0.12 + pad * 0.6, cell * 0.12 + pad * 0.6)
    painter.restore()


def _truncate_route(route: list[QPointF], fraction: float) -> list[QPointF]:
    """The first ``fraction`` (0..1) of a polyline, measured by length."""
    lengths = [_unit(a, b)[2] for a, b in zip(route, route[1:])]
    remaining = sum(lengths) * max(0.0, min(1.0, fraction))
    out = [route[0]]
    for (a, b), length in zip(zip(route, route[1:]), lengths):
        if length <= 1e-6:
            continue
        if remaining >= length - 1e-6:
            out.append(b)
            remaining -= length
            continue
        if remaining > 0.5:
            t = remaining / length
            out.append(QPointF(a.x() + (b.x() - a.x()) * t, a.y() + (b.y() - a.y()) * t))
        break
    return out


def _is_knight_move(from_square: int, to_square: int) -> bool:
    dx = abs(chess.square_file(from_square) - chess.square_file(to_square))
    dy = abs(chess.square_rank(from_square) - chess.square_rank(to_square))
    return sorted((dx, dy)) == [1, 2]


def arrow_route(
    from_square: int,
    to_square: int,
    board_rect: QRectF,
    flipped: bool = False,
    offset: float = 0.0,
    start_gap: float = 0.18,
    tip_gap: float = 0.10,
    knight_short_first: bool = False,
) -> list[QPointF]:
    """Centre line of an arrow, from just off the moving piece to the tip.

    Knight moves are an L (long leg first, or short leg first when
    ``knight_short_first``, used to keep two knight arrows apart). ``offset`` shifts a straight
    arrow sideways by that many pixels (used to pull overlapping arrows
    apart); ``start_gap`` / ``tip_gap`` are in cells and say how far from
    the square centres the arrow starts and where its tip stops.
    """
    cell = board_rect.width() / 8.0
    src = square_rect(from_square, board_rect, flipped).center()
    dst = square_rect(to_square, board_rect, flipped).center()
    if _unit(src, dst)[2] <= 0:
        return []
    points = [src]
    if _is_knight_move(from_square, to_square):
        if (abs(dst.x() - src.x()) > abs(dst.y() - src.y())) != knight_short_first:
            points.append(QPointF(dst.x(), src.y()))
        else:
            points.append(QPointF(src.x(), dst.y()))
    points.append(dst)
    if offset and len(points) == 2:
        nx, ny = _canonical_normal(points[0], points[1])
        points = [QPointF(p.x() + nx * offset, p.y() + ny * offset) for p in points]
    ux, uy, _ = _unit(points[0], points[1])
    points[0] = QPointF(points[0].x() + ux * cell * start_gap, points[0].y() + uy * cell * start_gap)
    lx, ly, _ = _unit(points[-2], points[-1])
    points[-1] = QPointF(points[-1].x() - lx * cell * tip_gap, points[-1].y() - ly * cell * tip_gap)
    return points


def _canonical_normal(a: QPointF, b: QPointF) -> tuple[float, float]:
    """Unit normal of the line a-b that is the same for b-a, so offsets of
    arrows pointing opposite ways along one line are comparable."""
    ux, uy, _ = _unit(a, b)
    if ux < -1e-9 or (abs(ux) <= 1e-9 and uy < 0):
        ux, uy = -ux, -uy
    return -uy, ux


def _point_segment_distance(p: QPointF, a: QPointF, b: QPointF) -> float:
    dx, dy = b.x() - a.x(), b.y() - a.y()
    length2 = dx * dx + dy * dy
    if length2 <= 1e-9:
        return math.hypot(p.x() - a.x(), p.y() - a.y())
    t = max(0.0, min(1.0, ((p.x() - a.x()) * dx + (p.y() - a.y()) * dy) / length2))
    return math.hypot(p.x() - (a.x() + dx * t), p.y() - (a.y() + dy * t))


def _point_route_distance(p: QPointF, route: Sequence[QPointF]) -> float:
    return min((_point_segment_distance(p, a, b) for a, b in zip(route, route[1:])), default=1e9)


def _point_along(route: Sequence[QPointF], fraction: float) -> QPointF:
    cut = _truncate_route(list(route), fraction)
    return cut[-1] if cut else route[0]


def _overlap_length(route_a: Sequence[QPointF], route_b: Sequence[QPointF], spacing: float) -> float:
    """How much of two arrows' centre lines run on top of each other: the
    summed length of segment pairs that are parallel and closer than
    ``spacing``. Arrows that merely cross at an angle don't count."""
    total = 0.0
    for a0, a1 in zip(route_a, route_a[1:]):
        ux, uy, la = _unit(a0, a1)
        if la <= 0:
            continue
        for b0, b1 in zip(route_b, route_b[1:]):
            vx, vy, lb = _unit(b0, b1)
            if lb <= 0 or abs(ux * vy - uy * vx) > 0.05:
                continue
            # Perpendicular distance between the two lines.
            if abs((b0.x() - a0.x()) * -uy + (b0.y() - a0.y()) * ux) >= spacing:
                continue
            pa = sorted((a0.x() * ux + a0.y() * uy, a1.x() * ux + a1.y() * uy))
            pb = sorted((b0.x() * ux + b0.y() * uy, b1.x() * ux + b1.y() * uy))
            total += max(0.0, min(pa[1], pb[1]) - max(pa[0], pb[0]))
    return total


def layout_arrows(
    moves: Sequence[tuple[int, int]],
    widths: Sequence[float],
    board_rect: QRectF,
    flipped: bool = False,
) -> list[dict]:
    """Geometry for a set of arrows (best first) so they stay readable.

    The best move is always drawn plainly. Each runner-up tries a few
    variants and keeps the one that runs on top of the earlier arrows least:
    straight arrows can shift sideways (e2-e3 next to e2-e4, two rook moves
    down one file), knight arrows can take the other L (Nf5 and Nf3 from d4
    would otherwise share their first leg). A runner-up aimed at a square
    another arrow already points at stops its tip a little earlier so the
    heads don't sit on top of each other.

    Returns one dict per arrow with the keyword arguments for
    :func:`arrow_route` / :func:`arrow_polygon` (``offset``, ``start_gap``,
    ``tip_gap``, ``knight_short_first``).
    """
    cell = board_rect.width() / 8.0
    placed: list[dict] = []
    routes: list[list[QPointF]] = []
    for i, (frm, to) in enumerate(moves):
        base = {"offset": 0.0, "start_gap": 0.18, "tip_gap": 0.10, "knight_short_first": False}
        if i > 0 and any(oto == to for _, oto in moves[:i]):
            base["tip_gap"] = 0.30
        variants = [dict(base)]
        if i > 0:
            if _is_knight_move(frm, to):
                variants.append(dict(base, knight_short_first=True))
            else:
                step = max(widths[i], max(widths[:i])) + max(3.0, cell * 0.05)
                for k in (1, -1, 2, -2):
                    variants.append(dict(base, offset=k * step))
        best, best_score = variants[0], None
        for order, geo in enumerate(variants):
            route = arrow_route(frm, to, board_rect, flipped, **geo)
            score = sum(
                _overlap_length(route, routes[j], (widths[i] + widths[j]) / 2.0 + 2.0) for j in range(i)
            )
            score += order * 0.01  # ties go to the plainer variant
            if best_score is None or score < best_score - 1e-6:
                best, best_score = geo, score
        placed.append(best)
        routes.append(arrow_route(frm, to, board_rect, flipped, **best))
    return placed


def badge_positions(
    routes: Sequence[Sequence[QPointF]],
    widths: Sequence[float],
    board_rect: QRectF,
    radius: float,
) -> list[Optional[QPointF]]:
    """Where to put the numbered badge of each runner-up arrow (index 0, the
    best move, gets None): the spot along its own route that is furthest from
    the other arrows, their heads and the other badges."""
    out: list[Optional[QPointF]] = [None]
    chosen: list[QPointF] = []
    for i in range(1, len(routes)):
        route = routes[i]
        if len(route) < 2:
            out.append(None)
            continue
        best_point, best_score = None, -1.0
        length = sum(_unit(a, b)[2] for a, b in zip(route, route[1:]))
        if length < radius * 5.0:
            # Too short to carry a badge on the shaft without hiding it:
            # sit it on the tail, over the moving piece's side of the square.
            fractions: tuple[float, ...] = (0.0,)
        else:
            fractions = (0.5, 0.4, 0.6, 0.3, 0.7, 0.22, 0.78, 0.0)
        for fraction in fractions:
            p = _point_along(route, fraction)
            score = 1e9
            for j, other in enumerate(routes):
                if j == i or len(other) < 2:
                    continue
                need = radius + widths[j] / 2.0 + 2.0
                score = min(score, _point_route_distance(p, other) / need)
                score = min(score, math.hypot(p.x() - other[-1].x(), p.y() - other[-1].y()) / (radius * 2.2))
            for q in chosen:
                score = min(score, math.hypot(p.x() - q.x(), p.y() - q.y()) / (radius * 2.4))
            # Keep clear of its own head as well.
            score = min(score, math.hypot(p.x() - route[-1].x(), p.y() - route[-1].y()) / (radius * 2.0))
            if score >= 1.0:
                best_point = p
                break
            if score > best_score:
                best_point, best_score = p, score
        out.append(best_point)
        if best_point is not None:
            chosen.append(best_point)
    return out


def arrow_polygon(
    from_square: int,
    to_square: int,
    board_rect: QRectF,
    flipped: bool,
    width: float,
    progress: float = 1.0,
    offset: float = 0.0,
    start_gap: float = 0.18,
    tip_gap: float = 0.10,
    knight_short_first: bool = False,
) -> QPolygonF:
    """Outline of the whole arrow (shaft and head) as one polygon.

    Filling a single outline keeps the tip sharp: a stroked line with a
    separate head polygon let the line's round cap poke past the point, the
    overlap showed as a darker seam, and on one-square moves the head could be
    longer than the shaft. Knight moves are drawn as an L, like chess sites
    do, so the head always lines up with the last leg.

    ``progress`` below 1 gives the arrow part-way through growing out of the
    moving piece: the route is cut at that fraction of its length and the
    head sits at the cut. ``offset`` / gaps: see :func:`arrow_route`.
    """
    cell = board_rect.width() / 8.0
    if progress <= 0.0:
        return QPolygonF()
    points = arrow_route(
        from_square, to_square, board_rect, flipped, offset, start_gap, tip_gap, knight_short_first
    )
    if len(points) < 2:
        return QPolygonF()
    if progress < 1.0:
        points = _truncate_route(points, progress)
        if len(points) < 2:
            return QPolygonF()
    tip = points[-1]
    lx, ly, last_leg = _unit(points[-2], tip)
    if last_leg <= 0.5:
        return QPolygonF()

    shaft = max(3.0, min(float(width), cell * 0.26))
    head_w = max(shaft * 2.3, cell * 0.30)
    head_l = head_w * 0.80
    # Never let the head swallow the shaft (one-square moves, thick arrows).
    limit = last_leg * 0.60
    if head_l > limit:
        scale = limit / head_l
        head_l, head_w = limit, head_w * scale
        shaft = min(shaft, head_w * 0.55)
    base = QPointF(tip.x() - lx * head_l, tip.y() - ly * head_l)
    line = points[:-1] + [base]

    half = shaft / 2.0
    normals = []
    for a, b in zip(line, line[1:]):
        ux, uy, _ = _unit(a, b)
        normals.append((-uy, ux))
    left: list[QPointF] = []
    right: list[QPointF] = []
    for i, point in enumerate(line):
        if i == 0:
            nx, ny = normals[0]
            scale = 1.0
        elif i == len(line) - 1:
            nx, ny = normals[-1]
            scale = 1.0
        else:
            # Mitred corner between the two legs.
            ax, ay = normals[i - 1]
            bx, by = normals[i]
            nx, ny = ax + bx, ay + by
            dot = 1.0 + ax * bx + ay * by
            scale = 1.0 / dot if dot > 1e-6 else 1.0
        left.append(QPointF(point.x() + nx * half * scale, point.y() + ny * half * scale))
        right.append(QPointF(point.x() - nx * half * scale, point.y() - ny * half * scale))

    nx, ny = normals[-1]
    head_half = head_w / 2.0
    outline = left + [
        QPointF(base.x() + nx * head_half, base.y() + ny * head_half),
        tip,
        QPointF(base.x() - nx * head_half, base.y() - ny * head_half),
    ] + list(reversed(right))
    return QPolygonF(outline)


def draw_square_highlights(
    painter: QPainter,
    board_rect: QRectF,
    from_square: int,
    to_square: int,
    colour: QColor,
    flipped: bool = False,
    from_fade: float = 1.0,
    to_fade: float = 1.0,
) -> None:
    """Tint and outline the from- and to-squares of a move.

    ``from_fade`` / ``to_fade`` (0..1) scale each square's strength; the
    overlay uses them to fade the squares in while the arrow grows."""
    cell = board_rect.width() / 8.0
    border = max(3.0, cell * 0.07)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for square, fill_alpha, line_alpha, fade in (
        (from_square, 90, 200, from_fade),
        (to_square, 135, 255, to_fade),
    ):
        fade = max(0.0, min(1.0, fade))
        if fade <= 0.0:
            continue
        fill_alpha, line_alpha = int(fill_alpha * fade), int(line_alpha * fade)
        rect = square_rect(square, board_rect, flipped)
        fill = QColor(colour)
        fill.setAlpha(fill_alpha)
        painter.fillRect(rect, fill)
        # Coloured frame, with a thin light line inside it so the box still
        # stands out when the accent matches the board's own colours.
        inset = border / 2.0
        pen = QPen(QColor(colour.red(), colour.green(), colour.blue(), line_alpha), border)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen)
        painter.drawRect(rect.adjusted(inset, inset, -inset, -inset))
        inner = max(1.0, border * 0.3)
        edge = border + inner / 2.0
        light = QPen(QColor(255, 255, 255, int((170 if square == to_square else 120) * fade)), inner)
        light.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(light)
        painter.drawRect(rect.adjusted(edge, edge, -edge, -edge))
    painter.restore()


def draw_move_arrow(
    painter: QPainter,
    board_rect: QRectF,
    from_square: int,
    to_square: int,
    colour: QColor,
    width: int,
    flipped: bool = False,
    highlight: bool = True,
    progress: float = 1.0,
    offset: float = 0.0,
    start_gap: float = 0.18,
    tip_gap: float = 0.10,
    rim_alpha: int = 70,
    knight_short_first: bool = False,
) -> None:
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if highlight:
        draw_square_highlights(painter, board_rect, from_square, to_square, colour, flipped)

    polygon = arrow_polygon(
        from_square, to_square, board_rect, flipped, width, progress, offset, start_gap, tip_gap,
        knight_short_first,
    )
    if not polygon.isEmpty():
        # A dark rim keeps the arrow readable on same-coloured squares and
        # separates arrows where they cross.
        rim = QPen(QColor(0, 0, 0, rim_alpha), 1.2 if rim_alpha <= 70 else 1.8)
        rim.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(rim)
        painter.setBrush(QColor(colour.red(), colour.green(), colour.blue(), 230))
        painter.drawPolygon(polygon, Qt.FillRule.WindingFill)
    painter.restore()


def draw_arrow_badge(
    painter: QPainter,
    board_rect: QRectF,
    from_square: int,
    to_square: int,
    number: int,
    colour: QColor,
    flipped: bool = False,
    scale: float = 1.0,
    centre: Optional[QPointF] = None,
) -> None:
    """Small numbered disc on an arrow's shaft (2 = second best, ...).

    ``scale`` lets the badge pop in once its arrow has finished growing;
    ``centre`` overrides the default spot (see :func:`badge_positions`)."""
    if scale <= 0.01:
        return
    radius = badge_radius(board_rect) * scale
    if centre is not None:
        _draw_badge_disc(painter, centre, radius, number, colour)
        return
    src = square_rect(from_square, board_rect, flipped).center()
    dst = square_rect(to_square, board_rect, flipped).center()
    dx = abs(chess.square_file(from_square) - chess.square_file(to_square))
    dy = abs(chess.square_rank(from_square) - chess.square_rank(to_square))
    if sorted((dx, dy)) == [1, 2]:
        # The corner of the L.
        if abs(dst.x() - src.x()) > abs(dst.y() - src.y()):
            centre = QPointF(dst.x(), src.y())
        else:
            centre = QPointF(src.x(), dst.y())
    else:
        centre = QPointF((src.x() + dst.x()) / 2.0, (src.y() + dst.y()) / 2.0)
    _draw_badge_disc(painter, centre, radius, number, colour)


def badge_radius(board_rect: QRectF) -> float:
    return max(7.0, board_rect.width() / 8.0 * 0.165)


def _draw_badge_disc(painter: QPainter, centre: QPointF, radius: float, number: int, colour: QColor) -> None:
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QPen(QColor(255, 255, 255, 230), max(1.2, radius * 0.14)))
    painter.setBrush(QColor(colour.red(), colour.green(), colour.blue(), 245))
    painter.drawEllipse(centre, radius, radius)
    font = painter.font()
    font.setFamily("Segoe UI")
    font.setBold(True)
    font.setPixelSize(max(4, int(radius * 1.25)))
    painter.setFont(font)
    painter.setPen(_ink_for(colour))
    painter.drawText(
        QRectF(centre.x() - radius, centre.y() - radius, radius * 2, radius * 2),
        Qt.AlignmentFlag.AlignCenter,
        str(number),
    )
    painter.restore()


def draw_move_on_image(
    rgb,
    from_square: int,
    to_square: int,
    colour: str | QColor,
    width: float,
    flipped: bool = False,
):
    """Return a copy of an RGB board image (numpy array) with the move's
    highlights and arrow drawn exactly as the on-screen overlay draws them."""
    import numpy as np
    from PySide6.QtGui import QImage

    src = np.ascontiguousarray(rgb[:, :, :3], dtype=np.uint8)
    h, w = src.shape[:2]
    image = QImage(src.data, w, h, 3 * w, QImage.Format.Format_RGB888).convertToFormat(
        QImage.Format.Format_ARGB32
    )
    accent = QColor(colour)
    if not accent.isValid():
        accent = QColor("#81B64C")
    painter = QPainter(image)
    try:
        draw_move_arrow(painter, QRectF(0, 0, w, h), from_square, to_square, accent, width, flipped)
    finally:
        painter.end()
    rgb_image = image.convertToFormat(QImage.Format.Format_RGB888)
    stride = rgb_image.bytesPerLine()
    buf = np.frombuffer(rgb_image.constBits(), dtype=np.uint8, count=stride * h)
    return buf.reshape(h, stride)[:, : w * 3].reshape(h, w, 3).copy()


DEFAULT_SECOND = "#F2A93B"
DEFAULT_THIRD = "#4FA3E8"
DEFAULT_CANDIDATE = "#B07CE8"
DEFAULT_OUTLINE = "#81B64C"

# Arrow entrance animation, in milliseconds.
ANIM_STAGGER_MS = 130.0  # delay between the best, second and third arrow
ANIM_GROW_MS = 420.0     # an arrow growing from the piece to its target
ANIM_FADE_MS = 150.0     # fade-in of an arrow and of the highlighted squares
ANIM_RIPPLE_MS = 520.0   # ring spreading out of the best move's target square
ANIM_BADGE_MS = 260.0    # numbered badge popping in
ANIM_TOTAL_MS = 2 * ANIM_STAGGER_MS + ANIM_GROW_MS + max(ANIM_RIPPLE_MS, ANIM_BADGE_MS) + 40.0

FLASH_MS = 1800.0  # frame drawn around a newly found board
GLOW_REACH = 20.0  # how far the board frame's glow fades out, in pixels


def paint_glow_frame(
    painter: QPainter, frame: QRectF, colour: QColor, strength: float = 1.0, line_width: float = 2.5
) -> None:
    """A neon-style rounded frame: a soft halo fading outwards, the solid
    line, and a thin bright core. ``strength`` (0–1) scales everything.

    Only thin strokes along the edge are drawn (no full-board fill), so this
    stays cheap during the 60 fps arrow animation."""
    strength = max(0.0, min(1.0, strength))
    if strength <= 0.0:
        return
    painter.setBrush(Qt.BrushStyle.NoBrush)
    halo = QColor(colour)
    step = 1.5
    reach = GLOW_REACH
    d = reach
    while d > 0.0:
        fall = math.exp(-((d / (reach * 0.5)) ** 2))
        halo.setAlphaF(0.5 * fall * strength)
        painter.setPen(QPen(halo, step + 0.6))
        painter.drawRoundedRect(frame.adjusted(-d, -d, d, d), 5.0 + d, 5.0 + d)
        d -= step
    # A little glow on the inside edge too, so the line looks lit from within.
    for inset, alpha in ((2.0, 0.38), (4.0, 0.2), (6.0, 0.08)):
        halo.setAlphaF(alpha * strength)
        painter.setPen(QPen(halo, 2.2))
        painter.drawRoundedRect(frame.adjusted(inset, inset, -inset, -inset), 4.0, 4.0)
    line = QColor(colour)
    line.setAlphaF(0.95 * strength)
    painter.setPen(QPen(line, line_width))
    painter.drawRoundedRect(frame, 5.0, 5.0)
    core = QColor(colour).lighter(155)
    core.setAlphaF(0.85 * strength)
    painter.setPen(QPen(core, max(1.0, line_width * 0.4)))
    painter.drawRoundedRect(frame, 5.0, 5.0)

HUD_ROW = 38.0
HUD_ALT_ROW = 20.0


def hud_height(alternatives: Sequence[tuple[int, str, str]] = ()) -> float:
    return HUD_ROW + (HUD_ALT_ROW if alternatives else 0.0)


def _eval_colour(eval_text: str) -> QColor:
    return QColor(129, 182, 76, 255) if eval_text.startswith("+") else QColor(186, 186, 186, 255)


def draw_hud(
    painter: QPainter,
    panel: QRectF,
    label: str,
    headline: str,
    eval_text: str,
    meta: str,
    accent: QColor,
    muted: bool = False,
    alternatives: Sequence[tuple] = (),
    reserve_right: float = 0.0,
    note: str = "",
    note_colour: Optional[QColor] = None,
) -> None:
    """Panel under the board.

    ``note`` is a short line at the end of the label row (the opening's
    name, or how the last move was graded).

    ``reserve_right`` keeps the end of row 1 free for the overlay buttons.

    Row 1: small label, then the move (or a grey status message such as
    "Waiting for opponent's move…"), its evaluation and engine details.
    Row 2 (only with runner-up arrows): "(2) Nf3 +0.31   (3) d4 +0.20", each
    number on a disc in its arrow's colour; entries are (number, san, eval[, colour]).
    """
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    x, y, width, height = panel.x(), panel.y(), panel.width(), panel.height()

    painter.setPen(QPen(QColor(74, 71, 66, 210), 1))
    painter.setBrush(QColor(43, 41, 38, 238))
    painter.drawRoundedRect(panel, 6, 6)

    accent = QColor(accent)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(accent if not muted else QColor(110, 108, 104))
    painter.drawRoundedRect(QRectF(x + 8, y + 8, 3, height - 16), 1.5, 1.5)

    label_font = painter.font()
    label_font.setFamily("Segoe UI")
    label_font.setPointSizeF(7.5)
    label_font.setBold(True)
    painter.setFont(label_font)
    painter.setPen(QColor(140, 138, 134, 255))
    painter.drawText(
        QRectF(x + 18, y + 5, width - 26, 12),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        label,
    )
    if note:
        label_width = QFontMetricsF(label_font).horizontalAdvance(label)
        note_font = QFont(label_font)
        note_font.setBold(False)
        note_font.setPointSizeF(7.5)
        note_left = x + 18 + label_width + 12
        note_right = x + width - 10 - max(0.0, reserve_right)
        if note_right - note_left > 30:
            painter.setFont(note_font)
            painter.setPen(QColor(note_colour) if note_colour is not None else QColor(140, 138, 134, 255))
            text = QFontMetricsF(note_font).elidedText(note, Qt.TextElideMode.ElideRight, note_right - note_left)
            painter.drawText(
                QRectF(note_left, y + 5, note_right - note_left, 12),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                text,
            )

    left = x + 18
    right = x + width - 10 - max(0.0, reserve_right)
    alt_right = x + width - 10
    move_font = painter.font()
    move_font.setPointSizeF(11.5 if muted else 13.5)
    move_font.setBold(not muted)
    painter.setFont(move_font)
    painter.setPen(QColor(186, 186, 186, 255) if muted else QColor(255, 255, 255, 255))
    move_text = headline or "—"
    move_metrics = QFontMetricsF(move_font)
    move_text = move_metrics.elidedText(move_text, Qt.TextElideMode.ElideRight, max(0.0, right - left))
    move_width = move_metrics.horizontalAdvance(move_text)
    painter.drawText(
        QRectF(left, y + 15, max(0.0, right - left), 20),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        move_text,
    )
    # Lay the rest out from the measured text so long SAN (e.g. "exd8=Q+")
    # or DPI scaling can never overlap the evaluation.
    cursor = left + max(move_width, 0.0 if muted else 46.0) + 14

    info_font = painter.font()
    info_font.setPointSizeF(9.5)
    info_font.setBold(False)
    painter.setFont(info_font)
    metrics = QFontMetricsF(info_font)
    if eval_text and cursor < right:
        painter.setPen(_eval_colour(eval_text))
        painter.drawText(
            QRectF(cursor, y + 15, right - cursor, 20),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            eval_text,
        )
        cursor += metrics.horizontalAdvance(eval_text) + 14
    painter.setPen(QColor(140, 138, 134, 255))
    if meta and cursor < right:
        meta = metrics.elidedText(meta, Qt.TextElideMode.ElideRight, right - cursor)
        painter.drawText(
            QRectF(cursor, y + 15, right - cursor, 20),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            meta,
        )

    if alternatives:
        right = alt_right
        row = QRectF(left, y + HUD_ROW - 4, right - left, HUD_ALT_ROW)
        cursor = row.left()
        bold = QFont(info_font)
        bold.setBold(True)
        bold_metrics = QFontMetricsF(bold)
        for entry in alternatives:
            number, san, value = entry[0], entry[1], entry[2]
            if cursor >= right:
                break
            dot = QColor(entry[3]) if len(entry) > 3 else QColor(140, 138, 134)
            # Numbered disc in the arrow's own colour, matching the board.
            r = 7.0
            centre = QPointF(cursor + r, row.center().y())
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(dot)
            painter.drawEllipse(centre, r, r)
            small = QFont(bold)
            small.setPixelSize(10)
            painter.setFont(small)
            painter.setPen(_ink_for(dot))
            painter.drawText(QRectF(centre.x() - r, centre.y() - r, 2 * r, 2 * r), Qt.AlignmentFlag.AlignCenter, f"{number}")
            cursor += 2 * r + 6
            pieces = [
                (san, bold, QColor(225, 225, 225, 255)),
                (value, info_font, _eval_colour(value) if value else QColor(140, 138, 134)),
            ]
            for text, font, colour in pieces:
                if not text or cursor >= right:
                    continue
                painter.setFont(font)
                painter.setPen(colour)
                painter.drawText(
                    QRectF(cursor, row.top(), right - cursor, row.height()),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    text,
                )
                fm = bold_metrics if font is bold else metrics
                cursor += fm.horizontalAdvance(text) + 6
            cursor += 14
    painter.restore()


class OverlayWindow(QWidget):
    """Click-through, capture-excluded overlay: best-move arrow, runner-ups and panel."""

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setStyleSheet("background: transparent;")
        self._board_rect = QRectF()
        self._flipped = False
        self._from_square: Optional[int] = None
        self._to_square: Optional[int] = None
        self._accent = QColor("#81B64C")
        self._width = 10
        self._opacity = 0.85
        self._show_hud = True
        self._show_coords = False
        # (from, to, san, eval) for the runner-up moves, second best first.
        self._alternatives: list[tuple[int, int, str, str]] = []
        self._headline = ""
        self._eval_text = ""
        self._meta = ""
        self._muted = False
        self._label = "BEST MOVE"
        self._capture_excluded = False
        # Best, second and third arrow colours.
        self._colours = [QColor("#81B64C"), QColor(DEFAULT_SECOND), QColor(DEFAULT_THIRD)]
        # Arrow animation: a clock, the time the current arrows started
        # growing (None = draw them complete) and a ~60 fps repaint timer
        # that only runs while something is moving.
        self._animate = True
        self._clock = QElapsedTimer()
        self._clock.start()
        self._anim_start: Optional[int] = None
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._anim_tick)
        # Other moves the engine is weighing: (from, to), its favourite first.
        self._candidates: list[tuple[int, int]] = []
        self._candidate_colour = QColor(DEFAULT_CANDIDATE)
        # False = draw only the board frame (overlay switched off).
        self._content_visible = True
        self._outline_always = False
        self._outline_colour = QColor(DEFAULT_OUTLINE)
        self._flash_start: Optional[int] = None
        self._flash_timer = QTimer(self)
        self._flash_timer.setInterval(16)
        self._flash_timer.timeout.connect(self._flash_tick)
        # Arrow geometry for the current arrows; recomputed only when they change.
        self._layout_key: Optional[tuple] = None
        self._layout: tuple[list[dict], list[list[QPointF]], list[Optional[QPointF]]] = ([], [], [])
        # Room kept free at the end of the panel for the clickable buttons.
        self._button_reserve = 0.0
        # Evaluation bar beside the board: White's winning chance (0..100,
        # None = unknown) and the score written on it.
        self._bar_enabled = False
        self._bar_white: Optional[float] = None
        self._bar_text = ""
        # Hint mode: one square lit (the piece to move) instead of arrows.
        self._hint_square: Optional[int] = None
        # Grade of the last move: (square, symbol, colour) drawn as a badge.
        self._badge: Optional[tuple[int, str, QColor]] = None
        # Short line in the panel's label row.
        self._note = ""
        self._note_colour: Optional[QColor] = None

    def set_button_reserve(self, pixels: float) -> None:
        pixels = max(0.0, float(pixels))
        if pixels != self._button_reserve:
            self._button_reserve = pixels
            self.update()

    def board_rect(self) -> QRectF:
        """The watched board, in this window's coordinates."""
        return QRectF(self._board_rect)

    def hud_rect(self) -> Optional[QRectF]:
        """Where the move panel is drawn (None when it is hidden)."""
        if not self._show_hud or not self._content_visible or self._board_rect.isNull():
            return None
        return self._hud_rect()

    def configure(
        self,
        board_rect: QRectF,
        flipped: bool,
        colour: str,
        width: int,
        opacity: float,
        show_hud: bool,
        show_coords: bool,
        runner_up_colours: Sequence[str] = (),
        animate: bool = True,
        candidate_colour: str = DEFAULT_CANDIDATE,
        outline: bool = False,
        outline_colour: str = DEFAULT_OUTLINE,
    ) -> None:
        self._board_rect = QRectF(board_rect)
        self._flipped = flipped
        c = QColor(colour)
        self._accent = c if c.isValid() else QColor("#81B64C")
        extra = list(runner_up_colours) + [DEFAULT_SECOND, DEFAULT_THIRD][len(runner_up_colours):]
        self._colours = [self._accent]
        for value, fallback in zip(extra[:2], (DEFAULT_SECOND, DEFAULT_THIRD)):
            q = QColor(value)
            self._colours.append(q if q.isValid() else QColor(fallback))
        q = QColor(candidate_colour)
        self._candidate_colour = q if q.isValid() else QColor(DEFAULT_CANDIDATE)
        self._outline_always = bool(outline)
        q = QColor(outline_colour)
        self._outline_colour = q if q.isValid() else QColor(DEFAULT_OUTLINE)
        self._animate = bool(animate)
        if not self._animate:
            self._stop_animation()
        self._width = max(3, int(width))
        self._opacity = max(0.15, min(1.0, float(opacity)))
        self._show_hud = show_hud
        self._show_coords = show_coords
        self.update()

    def shown_move(self) -> Optional[tuple[int, int]]:
        """The move whose arrow is on screen right now, if any."""
        if self.isVisible() and self._from_square is not None and self._to_square is not None:
            return self._from_square, self._to_square
        return None

    def set_move(
        self,
        from_square: int,
        to_square: int,
        san: str,
        eval_text: str,
        meta: str,
        label: str = "BEST MOVE",
        alternatives: Sequence[tuple[int, int, str, str]] = (),
        candidates: Sequence[tuple[int, int]] = (),
    ) -> None:
        """Show a finished suggestion: the best arrow plus runner-ups, and
        optionally the engine's other candidate moves as thin arrows.

        The arrows grow in when they differ from the ones already on screen;
        refreshing the panel with the same suggestion does not replay it."""
        new_arrows = [(from_square, to_square)] + [(a[0], a[1]) for a in alternatives]
        if new_arrows != self._arrow_list():
            self._start_animation()
        self._from_square = from_square
        self._to_square = to_square
        self._hint_square = None
        self._alternatives = list(alternatives)
        self._candidates = [(int(f), int(t)) for f, t in candidates]
        self._headline = san
        self._eval_text = eval_text
        self._meta = meta
        self._muted = False
        self._label = label
        self.update()

    def set_message(
        self, label: str, text: str, meta: str = "", candidates: Sequence[tuple[int, int]] = ()
    ) -> None:
        """Show the panel with a status line and no suggestion; ``candidates``
        are the moves the engine is weighing right now (thin arrows)."""
        self._stop_animation()
        self._from_square = None
        self._to_square = None
        self._hint_square = None
        self._alternatives = []
        self._candidates = [(int(f), int(t)) for f, t in candidates]
        self._headline = text
        self._eval_text = ""
        self._meta = meta
        self._muted = True
        self._label = label
        self.update()

    def set_hint(self, square: Optional[int], label: str, text: str, eval_text: str = "", meta: str = "") -> None:
        """Hint mode: light up only the piece to move (or nothing, for the
        "is there a tactic" hint), no arrows."""
        self._stop_animation()
        self._from_square = None
        self._to_square = None
        self._alternatives = []
        self._candidates = []
        self._hint_square = None if square is None else int(square)
        self._headline = text
        self._eval_text = eval_text
        self._meta = meta
        self._muted = False
        self._label = label
        self.update()

    def set_eval_bar(self, enabled: bool, white_percent: Optional[float] = None, text: str = "") -> None:
        enabled = bool(enabled)
        white = None if white_percent is None else max(0.0, min(100.0, float(white_percent)))
        if (enabled, white, text) != (self._bar_enabled, self._bar_white, self._bar_text):
            self._bar_enabled, self._bar_white, self._bar_text = enabled, white, text
            self.update()

    def set_badge(self, square: Optional[int], symbol: str = "", colour: str = "") -> None:
        """Grade badge on ``square`` (None removes it)."""
        badge = None if square is None else (int(square), symbol, QColor(colour or "#81B64C"))
        old = self._badge
        if (badge is None) != (old is None) or (
            badge is not None and old is not None and (badge[0], badge[1], badge[2].name()) != (old[0], old[1], old[2].name())
        ):
            self._badge = badge
            self.update()

    def set_note(self, text: str, colour: Optional[str] = None) -> None:
        q = QColor(colour) if colour else None
        if text != self._note or (q.name() if q else None) != (self._note_colour.name() if self._note_colour else None):
            self._note = text
            self._note_colour = q
            self.update()

    def eval_bar_rect(self) -> QRectF:
        """Where the evaluation bar goes: left of the board, or right of it
        when the board touches the screen's left edge."""
        board = self._board_rect
        width = max(10.0, board.width() / 36.0)
        gap = max(4.0, width * 0.35)
        x = board.left() - gap - width
        if x < 2.0:
            x = board.right() + gap
        return QRectF(x, board.top(), width, board.height())

    def _arrow_list(self) -> list[tuple[int, int]]:
        if self._from_square is None or self._to_square is None:
            return []
        return [(self._from_square, self._to_square)] + [(a[0], a[1]) for a in self._alternatives]

    def candidate_moves(self) -> list[tuple[int, int]]:
        return list(self._candidates)

    def set_content_visible(self, visible: bool) -> None:
        """False: the overlay is switched off and only the board frame shows."""
        visible = bool(visible)
        if visible != self._content_visible:
            self._content_visible = visible
            if not visible:
                self._stop_animation()
            self.update()

    def content_visible(self) -> bool:
        return self._content_visible

    FLASH_MS = FLASH_MS

    def flash_outline(self) -> None:
        """Draw a pulsing frame around the board for a moment."""
        self._flash_start = self._clock.elapsed()
        self._flash_timer.start()
        self.update()

    def outline_flashing(self) -> bool:
        return self._flash_start is not None and self._flash_elapsed() < FLASH_MS

    def _flash_elapsed(self) -> float:
        if self._flash_start is None:
            return 1e9
        return float(self._clock.elapsed() - self._flash_start)

    def _flash_tick(self) -> None:
        if self._flash_elapsed() >= FLASH_MS:
            self._flash_start = None
            self._flash_timer.stop()
        area = self._arrow_area()
        if area.isEmpty():
            self.update()
        else:
            self.update(area)

    def _arrow_layout(
        self, moves: list[tuple[int, int]], widths: list[float]
    ) -> tuple[list[dict], list[list[QPointF]], list[Optional[QPointF]]]:
        """Geometry, routes and badge spots, cached while the arrows stay put
        (an animation frame would otherwise redo the layout 60 times a second)."""
        rect = self._board_rect
        key = (
            tuple(moves), tuple(round(w, 2) for w in widths),
            (rect.x(), rect.y(), rect.width(), rect.height()), self._flipped,
        )
        if key != self._layout_key:
            geometry = layout_arrows(moves, widths, rect, self._flipped)
            routes = [arrow_route(f, t, rect, self._flipped, **g) for (f, t), g in zip(moves, geometry)]
            badges = badge_positions(routes, widths, rect, badge_radius(rect))
            self._layout_key = key
            self._layout = (geometry, routes, badges)
        return self._layout

    def _candidate_width(self) -> float:
        return max(3.0, self._width * 0.55)

    def _start_animation(self) -> None:
        if not self._animate:
            self._anim_start = None
            return
        self._anim_start = self._clock.elapsed()
        self._anim_timer.start()

    def _stop_animation(self) -> None:
        self._anim_start = None
        self._anim_timer.stop()

    def _anim_elapsed(self) -> float:
        """Milliseconds since the arrows started growing (large = finished)."""
        if self._anim_start is None:
            return 1e9
        return float(self._clock.elapsed() - self._anim_start)

    def _arrow_area(self) -> QRect:
        """Screen area the arrows, badges and landing ripple can reach."""
        # (also covers the glowing board frame and its flash: up to
        # 19 px gap + GLOW_REACH + pen outside the board)
        margin = max(19.0 + GLOW_REACH + 4.0, self._board_rect.width() / 16.0 + self._width + 8.0)
        area = self._board_rect.adjusted(-margin, -margin, margin, margin).toAlignedRect()
        return area.intersected(self.rect())

    def _anim_tick(self) -> None:
        if self._anim_elapsed() > ANIM_TOTAL_MS:
            self._stop_animation()
        # Only the board area changes while the arrows grow: repainting just
        # that part (and handing only it to Windows) costs about a third of a
        # full-screen frame.
        area = self._arrow_area()
        if area.isEmpty():
            self.update()
        else:
            self.update(area)

    def _hud_rect(self) -> QRectF:
        area = self._board_rect
        width = min(max(300.0, area.width()), 460.0)
        height = hud_height(self._hud_alternatives())
        x = area.center().x() - width / 2.0
        if area.bottom() + 6 + height <= self.height():
            y = area.bottom() + 6
        elif area.top() - 6 - height >= 0:
            y = area.top() - 6 - height
        else:
            y = area.top() + 6
        return QRectF(x, y, width, height)

    def _hud_alternatives(self) -> list[tuple[int, str, str, QColor]]:
        return [
            (n, san, value, self._colours[min(n - 1, len(self._colours) - 1)])
            for n, (_, _, san, value) in enumerate(self._alternatives, start=2)
        ]

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._capture_excluded:
            from .winutil import set_overlay_styles

            set_overlay_styles(int(self.winId()))
            self._capture_excluded = True

    def paintEvent(self, event) -> None:
        if self._board_rect.isNull() or self._board_rect.width() <= 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setOpacity(self._opacity)

        if self._content_visible:
            if self._hint_square is not None:
                self._paint_hint(painter)
            if self._from_square is not None and self._to_square is not None:
                self._paint_arrows(painter, self._anim_elapsed())
            elif self._candidates:
                self._paint_candidates(painter, self._candidates, [])
            if self._badge is not None:
                self._paint_badge(painter)
            if self._bar_enabled:
                self._paint_eval_bar(painter)

            if self._show_coords:
                self._paint_coords(painter)

        self._paint_outline(painter)

        if not self._content_visible:
            painter.end()
            return
        hud = self._hud_rect() if self._show_hud else QRectF()
        # Animation frames repaint only the board area; skip the panel when
        # it lies outside the part being redrawn.
        if self._show_hud and hud.intersects(QRectF(event.rect())):
            painter.setOpacity(1.0)
            draw_hud(
                painter,
                hud,
                self._label,
                self._headline,
                self._eval_text,
                self._meta,
                self._accent,
                self._muted,
                self._hud_alternatives(),
                self._button_reserve,
                self._note,
                self._note_colour,
            )
        painter.end()

    def _paint_hint(self, painter: QPainter) -> None:
        rect = square_rect(self._hint_square, self._board_rect, self._flipped)
        cell = rect.width()
        border = max(3.0, cell * 0.08)
        painter.save()
        fill = QColor(self._accent)
        fill.setAlpha(110)
        painter.fillRect(rect, fill)
        pen = QPen(QColor(self._accent), border)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        inset = border / 2.0
        painter.drawRect(rect.adjusted(inset, inset, -inset, -inset))
        painter.restore()

    def _paint_badge(self, painter: QPainter) -> None:
        square, symbol, colour = self._badge
        rect = square_rect(square, self._board_rect, self._flipped)
        radius = max(8.0, rect.width() * 0.2)
        centre = QPointF(rect.right() - radius * 0.55, rect.top() + radius * 0.55)
        painter.save()
        painter.setOpacity(1.0)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(255, 255, 255, 235), max(1.2, radius * 0.12)))
        painter.setBrush(colour)
        painter.drawEllipse(centre, radius, radius)
        font = painter.font()
        font.setFamily("Segoe UI")
        font.setBold(True)
        font.setPixelSize(max(6, int(radius * (1.15 if len(symbol) < 2 else 0.95))))
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(
            QRectF(centre.x() - radius, centre.y() - radius, radius * 2, radius * 2),
            Qt.AlignmentFlag.AlignCenter,
            symbol,
        )
        painter.restore()

    def _paint_eval_bar(self, painter: QPainter) -> None:
        bar = self.eval_bar_rect()
        painter.save()
        painter.setOpacity(max(0.8, self._opacity))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(30, 29, 27, 230), 1))
        painter.setBrush(QColor(64, 61, 57, 235))
        painter.drawRoundedRect(bar, 3, 3)
        white = self._bar_white
        if white is not None:
            share = white / 100.0
            h = bar.height() * share
            # White's part grows from White's side of the board.
            if self._flipped:
                part = QRectF(bar.left(), bar.top(), bar.width(), h)
            else:
                part = QRectF(bar.left(), bar.bottom() - h, bar.width(), h)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(240, 240, 236, 245))
            painter.drawRoundedRect(part, 3, 3)
            # Midline.
            painter.setPen(QPen(QColor(129, 182, 76, 200), 1))
            mid = bar.center().y()
            painter.drawLine(QPointF(bar.left(), mid), QPointF(bar.right(), mid))
            if self._bar_text:
                font = painter.font()
                font.setFamily("Segoe UI")
                font.setBold(True)
                font.setPixelSize(max(6, int(bar.width() * 0.42)))
                painter.setFont(font)
                white_ahead = white >= 50.0
                at_bottom = white_ahead != self._flipped
                box = QRectF(bar.left() - 4, 0, bar.width() + 8, bar.width() * 0.9)
                if at_bottom:
                    box.moveBottom(bar.bottom() - 2)
                else:
                    box.moveTop(bar.top() + 2)
                painter.setPen(QColor(43, 41, 38) if white_ahead else QColor(235, 235, 230))
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, self._bar_text)
        painter.restore()

    def _paint_arrows(self, painter: QPainter, t: float) -> None:
        """Draw the suggestion ``t`` ms into its entrance animation.

        Timeline per arrow (runner-ups start a little later): it fades in and
        grows out of the moving piece with an ease-out, the target square
        lights up as the tip lands with a ring rippling out of it (best move),
        and the numbered badges pop in last.
        """
        rect, flipped = self._board_rect, self._flipped
        base = self._opacity
        arrows = [(self._from_square, self._to_square, self._width, 0)] + [
            (frm, to, max(3.0, self._width * 0.7), rank)
            for rank, (frm, to, _, _) in enumerate(self._alternatives, start=1)
        ]
        # Pull overlapping arrows apart and find clear spots for the badges.
        # The candidate arrows are laid out after the main ones, so they
        # dodge them without moving them.
        main = [(f, to) for f, to, _, _ in arrows]
        candidates = [m for m in self._candidates if m not in main]
        geometry, routes, badges = self._arrow_layout(
            main + candidates,
            [w for _, _, w, _ in arrows] + [self._candidate_width()] * len(candidates),
        )
        if candidates:
            # Underneath everything, fading in with the best arrow.
            painter.save()
            painter.setOpacity(base * min(1.0, max(0.0, t) / ANIM_FADE_MS) if t < ANIM_FADE_MS else base)
            self._paint_candidates(painter, candidates, geometry[len(main):], top_rank=0)
            painter.restore()

        def phase(rank: int) -> float:
            return t - rank * ANIM_STAGGER_MS

        def colour(rank: int) -> QColor:
            return self._colours[min(rank, len(self._colours) - 1)]

        # Best move's squares go underneath every arrow.
        local = phase(0)
        from_fade = min(1.0, local / ANIM_FADE_MS)
        to_fade = min(1.0, max(0.0, (local - ANIM_GROW_MS * 0.85) / ANIM_FADE_MS))
        painter.save()
        draw_square_highlights(
            painter, rect, self._from_square, self._to_square, colour(0), flipped, from_fade, to_fade
        )
        painter.restore()

        # Runner-ups first (third, then second) so the best arrow is on top.
        for frm, to, width, rank in reversed(arrows):
            local = phase(rank)
            if local <= 0:
                continue
            progress = _ease_out_cubic(local / ANIM_GROW_MS)
            painter.save()
            painter.setOpacity(base * (0.85 if rank else 1.0) * min(1.0, local / ANIM_FADE_MS))
            g = geometry[rank]
            draw_move_arrow(
                painter, rect, frm, to, colour(rank), width, flipped,
                highlight=False, progress=progress,
                offset=g["offset"], start_gap=g["start_gap"], tip_gap=g["tip_gap"],
                knight_short_first=g["knight_short_first"],
                rim_alpha=150 if len(arrows) > 1 else 70,
            )
            painter.restore()

        ripple = (phase(0) - ANIM_GROW_MS * 0.9) / ANIM_RIPPLE_MS
        if 0.0 <= ripple < 1.0:
            draw_landing_ripple(painter, rect, self._to_square, colour(0), ripple, flipped)

        for frm, to, _, rank in arrows[1:]:
            pop = (phase(rank) - ANIM_GROW_MS * 0.8) / ANIM_BADGE_MS
            if pop > 0:
                draw_arrow_badge(
                    painter, rect, frm, to, rank + 1, colour(rank), flipped, _ease_out_back(pop), badges[rank]
                )

    def _paint_candidates(
        self,
        painter: QPainter,
        moves: Sequence[tuple[int, int]],
        geometry: Sequence[dict],
        top_rank: Optional[int] = 0,
    ) -> None:
        """Thin arrows in the candidate colour, the engine's favourite most
        solid. ``geometry`` empty = lay them out here."""
        if not moves:
            return
        rect, flipped = self._board_rect, self._flipped
        width = self._candidate_width()
        if not geometry:
            geometry = self._arrow_layout(list(moves), [width] * len(moves))[0]
        base = painter.opacity()
        count = len(moves)
        for rank in range(count - 1, -1, -1):
            frm, to = moves[rank]
            g = geometry[rank]
            fade = 1.0 - 0.45 * (rank / max(1, count - 1)) if count > 1 else 1.0
            painter.save()
            painter.setOpacity(base * 0.85 * fade)
            draw_move_arrow(
                painter, rect, frm, to, self._candidate_colour,
                int(round(width * (1.25 if rank == top_rank and count > 1 else 1.0))), flipped,
                highlight=False,
                offset=g["offset"], start_gap=g["start_gap"], tip_gap=g["tip_gap"],
                knight_short_first=g["knight_short_first"], rim_alpha=120,
            )
            painter.restore()

    def _paint_outline(self, painter: QPainter) -> None:
        """The board's frame: steady while the overlay is on (or always, with
        "Outline the board" ticked), and a short pulse after a board is found."""
        flash = self._flash_elapsed()
        flashing = flash < FLASH_MS
        steady = self._content_visible or self._outline_always
        if not (flashing or steady):
            return
        rect = self._board_rect
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if steady:
            painter.setOpacity(max(0.35, self._opacity))
            paint_glow_frame(painter, rect.adjusted(-3, -3, 3, 3), self._outline_colour)
        if flashing:
            # Snap in from slightly outside the board, pulse, then fade out.
            settle = _ease_out_cubic(min(1.0, flash / 320.0))
            gap = 3.0 + (1.0 - settle) * 16.0
            fade_in = min(1.0, flash / 140.0)
            fade_out = min(1.0, max(0.0, (FLASH_MS - flash) / 450.0))
            pulse = 0.75 + 0.25 * math.cos(flash / 1000.0 * 2.0 * math.pi * 1.6)
            alpha = fade_in * fade_out * pulse
            painter.setOpacity(1.0)
            frame = rect.adjusted(-gap, -gap, gap, gap)
            paint_glow_frame(painter, frame, self._outline_colour, strength=alpha, line_width=3.5)
            inner = QColor(255, 255, 255, int(170 * alpha))
            painter.setPen(QPen(inner, 1.0))
            painter.drawRoundedRect(frame.adjusted(2.5, 2.5, -2.5, -2.5), 4, 4)
        painter.restore()

    def _paint_coords(self, painter: QPainter) -> None:
        painter.save()
        font = painter.font()
        font.setFamily("Segoe UI")
        font.setPointSizeF(8.0)
        font.setBold(True)
        painter.setFont(font)
        cell = self._board_rect.width() / 8.0
        painter.setPen(QColor(255, 255, 255, 150))
        for i in range(8):
            # Screen column/row i shows file a..h and rank 8..1, reversed when
            # the board is viewed from Black's side.
            file_char = chr(ord("h") - i) if self._flipped else chr(ord("a") + i)
            rank_char = str(i + 1) if self._flipped else str(8 - i)
            painter.drawText(
                QRectF(
                    self._board_rect.left() + i * cell + 3,
                    self._board_rect.bottom() - cell + 3,
                    cell - 6,
                    cell - 6,
                ),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
                file_char,
            )
            painter.drawText(
                QRectF(
                    self._board_rect.left() + 3,
                    self._board_rect.top() + i * cell + 3,
                    cell - 6,
                    cell - 6,
                ),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                rank_char,
            )
        painter.restore()
