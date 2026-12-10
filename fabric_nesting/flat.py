"""Compact flat-array batch representation shared by the Python control
checker and the native C++ engine.

Coordinates are packed as interleaved int32 (x, y) pairs. Offsets count
vertices (so coordinate array length is ``2 * offset[-1]``). Piece bounding
boxes are precomputed as interleaved (minx, miny, maxx, maxy).

Using ``array('i')`` keeps a 600k-piece batch at a few tens of MiB instead
of hundreds of MiB of Python integer objects, and the C ABI consumes the
buffers directly with zero copying.
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass, field
from typing import Sequence

from .geometry import Polygon, bbox_of


@dataclass
class FlatBatch:
    layer_xy: array
    layer_off: array
    piece_xy: array
    piece_off: array
    piece_bbox: array
    layer_ids: list[str]
    piece_ids: list[str] | None = None
    layer_kinds: list[str] = field(default_factory=list)

    def n_layers(self) -> int:
        return len(self.layer_off) - 1

    def n_pieces(self) -> int:
        return len(self.piece_off) - 1

    def layer_polygon(self, li: int) -> Polygon:
        start = self.layer_off[li]
        end = self.layer_off[li + 1]
        xy = self.layer_xy
        return [(xy[2 * k], xy[2 * k + 1]) for k in range(start, end)]

    def piece_polygon(self, pi: int) -> Polygon:
        start = self.piece_off[pi]
        end = self.piece_off[pi + 1]
        xy = self.piece_xy
        return [(xy[2 * k], xy[2 * k + 1]) for k in range(start, end)]


def _append_polygon(xy: array, off: array, poly: Polygon) -> None:
    for x, y in poly:
        xy.append(int(x))
        xy.append(int(y))
    off.append(len(xy) // 2)


def flat_from_specs(
    layers: Sequence["object"], pieces: Sequence["object"]
) -> FlatBatch:
    """Build a FlatBatch from objects exposing ``layer_id``/``polygon`` and
    ``piece_id``/``polygon`` (LayerSpec / PieceSpec)."""
    layer_xy: array = array("i")
    layer_off: array = array("i", [0])
    layer_ids: list[str] = []
    layer_kinds: list[str] = []
    for layer in layers:
        _append_polygon(layer_xy, layer_off, layer.polygon)
        layer_ids.append(layer.layer_id)
        layer_kinds.append(getattr(layer, "role", ""))

    piece_xy: array = array("i")
    piece_off: array = array("i", [0])
    piece_bbox: array = array("i")
    piece_ids: list[str] = []
    for piece in pieces:
        _append_polygon(piece_xy, piece_off, piece.polygon)
        piece_ids.append(piece.piece_id)
        piece_bbox.extend(bbox_of(piece.polygon))

    return FlatBatch(
        layer_xy=layer_xy,
        layer_off=layer_off,
        piece_xy=piece_xy,
        piece_off=piece_off,
        piece_bbox=piece_bbox,
        layer_ids=layer_ids,
        piece_ids=piece_ids,
        layer_kinds=layer_kinds,
    )


def buffer_address(arr: array) -> int:
    return arr.buffer_info()[0]
