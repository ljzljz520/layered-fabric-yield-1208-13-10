"""Independent rigorous containment oracle used only by the test suite.

Instead of the fast "all vertices + proper edge crossings" predicate, this
subdivides every piece edge at ALL its intersections with the layer boundary
(exact Fraction arithmetic), then tests the midpoint of each open interval
with an exact rational ray cast.  Between two consecutive boundary crossings
segment membership in a simple polygon is constant, so this decides contour
inclusion with no degenerate-case ambiguity.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Sequence

from fabric_nesting.geometry import Point, Polygon, cross3, point_in_or_on


def _point_in_poly_frac(px: Fraction, py: Fraction, poly: Polygon) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % n]
        if cross3(ax, ay, bx, by, px, py) == 0:
            if min(ax, bx) <= px <= max(ax, bx) and min(ay, by) <= py <= max(ay, by):
                return True
        if (ay > py) != (by > py):
            dy = by - ay
            num = (ax - px) * dy + (bx - ax) * (py - ay)
            if (num > 0) == (dy > 0):
                inside = not inside
    return inside


def _boundary_on_frac(px: Fraction, py: Fraction, poly: Polygon) -> bool:
    n = len(poly)
    for i in range(n):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % n]
        if cross3(ax, ay, bx, by, px, py) == 0 and (
            min(ax, bx) <= px <= max(ax, bx)
            and min(ay, by) <= py <= max(ay, by)
        ):
            return True
    return False


def _critical_t(a: Point, b: Point, layer: Polygon) -> set[Fraction]:
    ax, ay = a
    bx, by = b
    rx, ry = bx - ax, by - ay
    r2 = rx * rx + ry * ry
    ts: set[Fraction] = {Fraction(0), Fraction(1)}

    for i in range(len(layer)):
        cx, cy = layer[i]
        dx, dy = layer[(i + 1) % len(layer)]
        sx, sy = dx - cx, dy - cy
        qx, qy = cx - ax, cy - ay
        denom = rx * sy - ry * sx
        if denom != 0:
            t = Fraction(qx * sy - qy * sx, denom)
            u = Fraction(qx * ry - qy * rx, denom)
            if 0 <= t <= 1 and 0 <= u <= 1:
                ts.add(t)
        else:
            # Parallel: collinear only if C lies on line AB.
            if qx * ry - qy * rx != 0:
                continue
            for px, py in ((cx, cy), (dx, dy)):
                t = Fraction((px - ax) * rx + (py - ay) * ry, r2)
                if 0 <= t <= 1:
                    ts.add(t)
    return ts


def segment_inside_closed(a: Point, b: Point, layer: Polygon) -> bool:
    if not point_in_or_on(a[0], a[1], layer):
        return False
    if not point_in_or_on(b[0], b[1], layer):
        return False

    ax, ay = a
    bx, by = b
    rx, ry = bx - ax, by - ay
    cuts = sorted(_critical_t(a, b, layer))
    for t0, t1 in zip(cuts, cuts[1:]):
        tm = (t0 + t1) / 2
        mx = Fraction(ax) + tm * rx
        my = Fraction(ay) + tm * ry
        if _boundary_on_frac(mx, my, layer):
            continue  # interval runs along the layer boundary
        if not _point_in_poly_frac(mx, my, layer):
            return False
    return True


def rigorous_contains(layer: Polygon, piece: Polygon) -> bool:
    n = len(piece)
    for i in range(n):
        if not segment_inside_closed(piece[i], piece[(i + 1) % n], layer):
            return False
    return True
