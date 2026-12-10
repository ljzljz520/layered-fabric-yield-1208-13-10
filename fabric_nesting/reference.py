"""Pure-Python reference checker -- the control implementation.

Two entry points share one exact contour-inclusion semantics:

* :func:`reference_check_specs` is the readable piece-by-piece, layer-by-layer
  checker over ``LayerSpec``/``PieceSpec`` objects.  It is the designated
  oracle used for every correctness comparison (crafted sample under all
  stack permutations and deterministic fuzz batches).
* :func:`reference_check_flat` runs the same staged predicate over the compact
  :class:`~fabric_nesting.flat.FlatBatch` arrays.  It exists so the performance
  comparison against the native batch engine uses the identical 128 x 600000
  workload without Python object-per-coordinate overhead.  Its counts are
  cross-checked against the spec checker on small batches and against the
  native engine on the full benchmark.
"""

from __future__ import annotations

from typing import Sequence

from .flat import FlatBatch
from .geometry import (
    axis_aligned_rect_bounds,
    bbox_of,
    contour_contains,
    layer_edge_table,
)
from .samples import LayerSpec, PieceSpec


def reference_check_specs(
    layers: Sequence[LayerSpec], pieces: Sequence[PieceSpec]
) -> dict[str, list[str]]:
    """Return ``{layer_id: [cuttable piece_id in input order]}``."""
    result: dict[str, list[str]] = {}
    for layer in layers:
        rect_bounds = axis_aligned_rect_bounds(layer.polygon)
        cut: list[str] = []
        for piece in pieces:
            if contour_contains(layer.polygon, piece.polygon, rect_bounds):
                cut.append(piece.piece_id)
        result[layer.layer_id] = cut
    return result


def _generic_flat_ok(
    pxy: Sequence[int],
    poff: Sequence[int],
    p: int,
    edges: Sequence[tuple[int, int, int, int]],
    layer_n: int,
) -> bool:
    base = poff[p] * 2
    pn = poff[p + 1] - poff[p]

    for k in range(pn):
        px = pxy[base + 2 * k]
        py = pxy[base + 2 * k + 1]
        inside = False
        on_boundary = False
        for ax, ay, bx, by in edges:
            cr = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
            if cr == 0:
                if (
                    min(ax, bx) <= px <= max(ax, bx)
                    and min(ay, by) <= py <= max(ay, by)
                ):
                    on_boundary = True
                    break
            if (ay > py) != (by > py):
                dy = by - ay
                num = (ax - px) * dy + (bx - ax) * (py - ay)
                if (num > 0) == (dy > 0):
                    inside = not inside
        if on_boundary:
            continue
        if not inside:
            return False

    for i in range(pn):
        ax = pxy[base + 2 * i]
        ay = pxy[base + 2 * i + 1]
        j = (i + 1) % pn
        bx = pxy[base + 2 * j]
        by = pxy[base + 2 * j + 1]
        ab_x0 = min(ax, bx)
        ab_x1 = max(ax, bx)
        ab_y0 = min(ay, by)
        ab_y1 = max(ay, by)
        for cx, cy, dx, dy in edges:
            if (
                ab_x1 < min(cx, dx)
                or ab_x0 > max(cx, dx)
                or ab_y1 < min(cy, dy)
                or ab_y0 > max(cy, dy)
            ):
                continue
            o1 = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
            o2 = (bx - ax) * (dy - ay) - (by - ay) * (dx - ax)
            o3 = (dx - cx) * (ay - cy) - (dy - cy) * (ax - cx)
            o4 = (dx - cx) * (by - cy) - (dy - cy) * (bx - cx)
            ab_cross = (o1 > 0 and o2 < 0) or (o1 < 0 and o2 > 0)
            cd_cross = (o3 > 0 and o4 < 0) or (o3 < 0 and o4 > 0)
            if ab_cross and cd_cross:
                return False
    return True


def reference_check_flat(
    flat: FlatBatch, collect_ids: bool = False
) -> tuple[list[int], list[list[int]] | None]:
    """Run the control checker over a flat batch.

    Returns per-layer counts and, when ``collect_ids`` is true, the matched
    piece indices (ascending).
    """
    n_layers = flat.n_layers()
    n_pieces = flat.n_pieces()

    pxy = list(flat.piece_xy)
    pbb = list(flat.piece_bbox)
    poff = list(flat.piece_off)

    layer_meta: list[tuple[tuple[int, int, int, int], bool, list, int]] = []
    for li in range(n_layers):
        poly = flat.layer_polygon(li)
        rect_bounds = axis_aligned_rect_bounds(poly)
        bounds = rect_bounds if rect_bounds is not None else bbox_of(poly)
        layer_meta.append(
            (bounds, rect_bounds is not None, layer_edge_table(poly), len(poly))
        )

    counts = [0] * n_layers
    id_lists: list[list[int]] | None = (
        [[] for _ in range(n_layers)] if collect_ids else None
    )

    for li, (bounds, is_rect, edges, layer_n) in enumerate(layer_meta):
        lx0, ly0, lx1, ly1 = bounds
        if is_rect:
            cnt = 0
            ids = id_lists[li] if id_lists is not None else None
            for p in range(n_pieces):
                k = p * 4
                if (
                    pbb[k] >= lx0
                    and pbb[k + 2] <= lx1
                    and pbb[k + 1] >= ly0
                    and pbb[k + 3] <= ly1
                ):
                    cnt += 1
                    if ids is not None:
                        ids.append(p)
            counts[li] = cnt
        else:
            cnt = 0
            ids = id_lists[li] if id_lists is not None else None
            for p in range(n_pieces):
                k = p * 4
                if (
                    pbb[k] < lx0
                    or pbb[k + 2] > lx1
                    or pbb[k + 1] < ly0
                    or pbb[k + 3] > ly1
                ):
                    continue
                if _generic_flat_ok(pxy, poff, p, edges, layer_n):
                    cnt += 1
                    if ids is not None:
                        ids.append(p)
            counts[li] = cnt

    return counts, id_lists


def reference_check_flat_counts(flat: FlatBatch) -> list[int]:
    counts, _ = reference_check_flat(flat, collect_ids=False)
    return counts
