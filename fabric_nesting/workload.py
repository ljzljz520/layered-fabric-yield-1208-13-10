"""Deterministic benchmark workload: 128 fabric layers and 600000 pieces.

Layer mix (the same archetypes as the crafted sample, scaled x100):

* 96 full axis-aligned rectangles (整幅)
* 12 short-end rectangles ending at y=82000 (短端)
* 12 stepped layers with a 32000-unit short edge (带短边)
* 8 layers with a top rectangular notch (缺口)

Pieces live on a 1000 x 600 grid (exactly 600000), with deterministic jitter
and size variation; 80% axis-aligned rectangles, 16% rotated rectangles,
plus convex pentagons/hexagons so variable vertex counts are exercised.
"""

from __future__ import annotations

import math
import random
from array import array

from .flat import FlatBatch
from .samples import LayerSpec, rect

BENCH_SEED = 20261210
BENCH_LAYERS = 128
BENCH_PIECES = 600_000
GRID_COLS = 1000
GRID_ROWS = 600

CANVAS_W = 120_000
CANVAS_H = 90_000


def build_bench_layer_specs() -> list[LayerSpec]:
    layers: list[LayerSpec] = []
    for i in range(96):
        layers.append(
            LayerSpec(f"BLY-{i:03d}", "bench-full", rect(0, 0, CANVAS_W, CANVAS_H))
        )
    for i in range(96, 108):
        layers.append(
            LayerSpec(
                f"BLY-{i:03d}",
                "bench-short-end",
                rect(0, 0, CANVAS_W, 82_000),
            )
        )
    step_poly = [
        (0, 0),
        (CANVAS_W, 0),
        (CANVAS_W, 52_000),
        (88_000, 52_000),
        (88_000, CANVAS_H),
        (0, CANVAS_H),
    ]
    for i in range(108, 120):
        layers.append(LayerSpec(f"BLY-{i:03d}", "bench-short-edge", step_poly))
    notch_poly = [
        (0, 0),
        (CANVAS_W, 0),
        (CANVAS_W, CANVAS_H),
        (72_000, CANVAS_H),
        (72_000, 70_000),
        (48_000, 70_000),
        (48_000, CANVAS_H),
        (0, CANVAS_H),
    ]
    for i in range(120, 128):
        layers.append(LayerSpec(f"BLY-{i:03d}", "bench-notch", notch_poly))
    return layers


def build_benchmark_flat(
    seed: int = BENCH_SEED,
    cols: int = GRID_COLS,
    rows: int = GRID_ROWS,
) -> FlatBatch:
    """Build the compact benchmark batch. Piece ids are intentionally omitted
    (indices are the ids) to keep the 600k-piece footprint small."""
    layer_specs = build_bench_layer_specs()

    layer_xy: array = array("i")
    layer_off: array = array("i", [0])
    layer_ids: list[str] = []
    layer_kinds: list[str] = []
    for layer in layer_specs:
        for x, y in layer.polygon:
            layer_xy.append(x)
            layer_xy.append(y)
        layer_off.append(len(layer_xy) // 2)
        layer_ids.append(layer.layer_id)
        layer_kinds.append(layer.role)

    total = cols * rows
    rng = random.Random(seed)
    piece_xy: array = array("i")
    piece_off: array = array("i", [0])
    piece_bbox: array = array("i")

    for p in range(total):
        c = p % cols
        r = p // cols
        cx = c * 120 + 60 + rng.randint(-12, 12)
        cy = r * 150 + 75 + rng.randint(-12, 12)
        w = rng.randint(70, 110)
        h = rng.randint(90, 130)
        kind = p % 50

        if kind < 40:
            x0, x1 = cx - w // 2, cx + w // 2
            y0, y1 = cy - h // 2, cy + h // 2
            verts = (x0, y0, x1, y0, x1, y1, x0, y1)
        elif kind < 48:
            ang = ((p % 7) - 3) * 0.03
            ca, sa = math.cos(ang), math.sin(ang)
            hx, hy = w / 2.0, h / 2.0
            lx = (-hx, hx, hx, -hx)
            ly = (-hy, -hy, hy, hy)
            verts = []
            for k in range(4):
                verts.append(round(cx + lx[k] * ca - ly[k] * sa))
                verts.append(round(cy + lx[k] * sa + ly[k] * ca))
            verts = tuple(verts)
        elif kind == 48:
            x0, x1 = cx - w // 2, cx + w // 2
            y0, y1 = cy - h // 2, cy + h // 2
            clip = min(w, h) // 4
            verts = (
                x0, y0,
                x1, y0,
                x1, y1 - clip,
                x1 - clip, y1,
                x0, y1,
            )
        else:
            x0, x1 = cx - w // 2, cx + w // 2
            y0, y1 = cy - h // 2, cy + h // 2
            clip = min(w, h) // 4
            verts = (
                x0 + clip, y0,
                x1 - clip, y0,
                x1, y0 + clip,
                x1, y1 - clip,
                x1 - clip, y1,
                x0 + clip, y1,
                x0, y1 - clip,
                x0, y0 + clip,
            )

        piece_xy.extend(verts)
        piece_off.append(len(piece_xy) // 2)
        xs = verts[0::2]
        ys = verts[1::2]
        piece_bbox.extend((min(xs), min(ys), max(xs), max(ys)))

    return FlatBatch(
        layer_xy=layer_xy,
        layer_off=layer_off,
        piece_xy=piece_xy,
        piece_off=piece_off,
        piece_bbox=piece_bbox,
        layer_ids=layer_ids,
        piece_ids=None,
        layer_kinds=layer_kinds,
    )
