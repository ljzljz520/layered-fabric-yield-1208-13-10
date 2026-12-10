"""Exact integer geometry primitives for contour containment.

All coordinates are fixed-point integers (the sample/benchmark generators
choose the unit); every predicate is exact -- no floating point in the
containment decisions -- so the C++ engine and the Python control checker
can be compared bit-for-bit on piece ids.

Containment semantics are closed-region: a piece contour lying on the layer
contour (edge touching / shared boundary) is still cuttable.
"""

from __future__ import annotations

from typing import Iterable, Sequence

Point = tuple[int, int]
Polygon = list[Point]


def cross3(
    ax: int, ay: int, bx: int, by: int, cx: int, cy: int
) -> int:
    """Cross product (B-A) x (C-A)."""
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def bbox_of(poly: Sequence[Point]) -> tuple[int, int, int, int]:
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return min(xs), min(ys), max(xs), max(ys)


def axis_aligned_rect_bounds(
    poly: Sequence[Point],
) -> tuple[int, int, int, int] | None:
    """Return the rectangle bounds when ``poly`` is exactly one axis-aligned
    rectangle with four vertices in boundary order; otherwise ``None``."""
    if len(poly) != 4:
        return None
    xs = {p[0] for p in poly}
    ys = {p[1] for p in poly}
    if len(xs) != 2 or len(ys) != 2:
        return None
    x0, x1 = sorted(xs)
    y0, y1 = sorted(ys)
    if set(poly) != {(x0, y0), (x1, y0), (x1, y1), (x0, y1)}:
        return None
    for i in range(4):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % 4]
        if ax != bx and ay != by:
            return None
    return x0, y0, x1, y1


def point_in_or_on(px: int, py: int, poly: Sequence[Point]) -> bool:
    """Closed point-in-polygon test with exact integer ray casting."""
    n = len(poly)
    inside = False
    for i in range(n):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % n]
        if cross3(ax, ay, bx, by, px, py) == 0:
            if (
                min(ax, bx) <= px <= max(ax, bx)
                and min(ay, by) <= py <= max(ay, by)
            ):
                return True
        if (ay > py) != (by > py):
            dy = by - ay
            num = (ax - px) * dy + (bx - ax) * (py - ay)
            # x_intersect > px  <=>  num / dy > 0
            if (num > 0) == (dy > 0):
                inside = not inside
    return inside


def segments_proper_cross(
    a: Point, b: Point, c: Point, d: Point
) -> bool:
    """True only for a transverse crossing in the interior of both segments.
    Endpoint contacts and collinear overlaps are not proper crossings."""
    ax, ay = a
    bx, by = b
    cx, cy = c
    dx, dy = d
    o1 = cross3(ax, ay, bx, by, cx, cy)
    o2 = cross3(ax, ay, bx, by, dx, dy)
    o3 = cross3(cx, cy, dx, dy, ax, ay)
    o4 = cross3(cx, cy, dx, dy, bx, by)
    ab = (o1 > 0 and o2 < 0) or (o1 < 0 and o2 > 0)
    cd = (o3 > 0 and o4 < 0) or (o3 < 0 and o4 > 0)
    return ab and cd


def contour_contains(
    layer: Sequence[Point],
    piece: Sequence[Point],
    rect_bounds: tuple[int, int, int, int] | None = None,
) -> bool:
    """Exact closed-contour inclusion: is every point of ``piece`` inside the
    closed region of ``layer``?

    Stages (identical in the C++ engine):
    1. Necessary bounding-box gate.
    2. Axis-aligned rectangular layer: the bbox gate is the exact predicate
       (a rectangle is convex and its bbox is its own extent).
    3. General simple polygon: every piece vertex must be in/on the layer and
       no piece edge may cross the layer boundary transversely.
    """
    if rect_bounds is None:
        rect_bounds = axis_aligned_rect_bounds(layer)
    lx0, ly0, lx1, ly1 = (
        rect_bounds if rect_bounds is not None else bbox_of(layer)
    )
    px0, py0, px1, py1 = bbox_of(piece)
    if px0 < lx0 or px1 > lx1 or py0 < ly0 or py1 > ly1:
        return False
    if rect_bounds is not None:
        return True

    for vx, vy in piece:
        if not point_in_or_on(vx, vy, layer):
            return False

    pn = len(piece)
    ln = len(layer)
    for i in range(pn):
        a = piece[i]
        b = piece[(i + 1) % pn]
        for j in range(ln):
            c = layer[j]
            d = layer[(j + 1) % ln]
            if segments_proper_cross(a, b, c, d):
                return False
    return True


def layer_edge_table(poly: Sequence[Point]) -> list[tuple[int, int, int, int]]:
    n = len(poly)
    return [
        (poly[i][0], poly[i][1], poly[(i + 1) % n][0], poly[(i + 1) % n][1])
        for i in range(n)
    ]
