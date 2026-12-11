"""Deterministic geometric trial nesting for the re-lay assistant.

Thirty candidate plans are generated per order.  Every plan locks concrete
integer polygons (placement poses) on a trial board of candidate strips; the
actual cuttable counts are then produced by the native multi-layer engine
(:func:`fabric_nesting.native.native_batch`) -- this module never invents cut
counts from its packing heuristic.

The trial board lays each candidate strip out at its own y-offset so that one
FlatBatch can carry several independent strip contours as "layers" while the
exact contour checker decides containment piece by piece, layer by layer.
Width direction (x) is shared with the strip local frame, so the residual
width after a plan is a direct ``strip.width - max(cut x extent)`` value.
"""

from __future__ import annotations

import time
from array import array
from dataclasses import dataclass, field
from typing import Sequence

from ..flat import FlatBatch
from ..geometry import Polygon, bbox_of
from ..native import native_batch
from .domain import OrderCase, PieceKind, StripSpec, Style
from .sets import SetPreview, preview_sets

BOARD_GAP = 240
PLAN_COUNT = 30
NATIVE_THREADS = 4


@dataclass(frozen=True)
class Strategy:
    plan_id: str
    name: str
    scope: str            # all | residual | roll | recommended | first4 | subset_odd | subset_even
    orientation: str       # row | col
    gap: int
    rot_mode: str          # none | auto | force90
    safe_defects: bool
    priority: str         # input | size_desc | pair | kind
    roll_first: bool
    recommended: bool = False


def build_strategies() -> list[Strategy]:
    strategies: list[Strategy] = [
        Strategy(
            "PLAN-01",
            "助手推荐·余宽优先+余卷保底·安全排",
            scope="recommended", orientation="row", gap=6,
            rot_mode="auto", safe_defects=True, priority="pair",
            roll_first=True, recommended=True,
        ),
    ]
    scope_cn = {
        "all": "全部条带", "residual": "仅各层余宽", "roll": "仅仓库余卷",
        "first4": "前四条带", "subset_odd": "奇数条带", "subset_even": "偶数条带",
    }
    scope_cycle = ("all", "residual", "roll", "first4",
                   "subset_odd", "subset_even")
    for k in range(1, PLAN_COUNT):
        scope = scope_cycle[(k - 1) % len(scope_cycle)]
        orientation = "row" if k % 2 == 1 else "col"
        gap = (0, 4, 8, 12, 16)[k % 5]
        rot_mode = ("none", "auto", "force90")[k % 3]
        safe = (k % 4) != 0
        priority = ("input", "size_desc", "pair", "kind")[k % 4]
        roll_first = (k % 2 == 0)
        tag = "避缺安全" if safe else "贴边激进"
        rot_cn = {"none": "不转向", "auto": "自适应转90°",
                  "force90": "强制转90°"}[rot_mode]
        strategies.append(Strategy(
            f"PLAN-{k + 1:02d}",
            f"试排{k + 1:02d}·{scope_cn[scope]}·"
            f"{'横排' if orientation == 'row' else '纵列'}·"
            f"间距{gap}·{rot_cn}·{tag}",
            scope=scope, orientation=orientation, gap=gap,
            rot_mode=rot_mode, safe_defects=safe, priority=priority,
            roll_first=roll_first,
        ))
    return strategies


STRATEGIES: tuple[Strategy, ...] = tuple(build_strategies())


@dataclass
class Placement:
    item_id: str
    kind_id: str
    style_id: str
    side: str
    name: str
    strip_id: str
    local_poly: Polygon
    board_poly: Polygon


@dataclass
class Plan:
    order_id: str
    strategy: Strategy
    selected_strips: list[StripSpec]
    y_offsets: dict[str, int]
    placements: list[Placement]
    unplaced: list[str]
    rank: int = 0
    batch_strips: list[StripSpec] = field(default_factory=list)
    flat: FlatBatch | None = None
    cut_indices_by_strip: dict[str, list[int]] = field(default_factory=dict)
    cut_placement_index: set[int] = field(default_factory=set)
    added_cut: dict[str, int] = field(default_factory=dict)
    left_cut: int = 0
    right_cut: int = 0
    center_cut: int = 0
    remaining_width: dict[str, int] = field(default_factory=dict)
    roll_usage_mm: dict[str, int] = field(default_factory=dict)
    roll_quota_mm: int = 0
    set_preview: SetPreview | None = None
    native_seconds: float = 0.0
    evaluated: bool = False

    @property
    def plan_id(self) -> str:
        return self.strategy.plan_id

    def to_dict(self) -> dict:
        sp = self.set_preview
        cut_set = self.cut_placement_index
        strips_out = []
        for s in self.batch_strips:
            placements = []
            for pidx, p in enumerate(self.placements):
                if p.strip_id != s.strip_id:
                    continue
                placements.append({
                    "item_id": p.item_id,
                    "kind_id": p.kind_id,
                    "name": p.name,
                    "side": p.side,
                    "local_polygon": list(p.local_poly),
                    "cut": pidx in cut_set,
                })
            strips_out.append({
                **s.to_dict(),
                "y_offset_mm": self.y_offsets[s.strip_id],
                "remaining_width_mm": self.remaining_width.get(
                    s.strip_id, s.width),
                "placements": placements,
            })
        return {
            "plan_id": self.plan_id,
            "name": self.strategy.name,
            "recommended": self.strategy.recommended,
            "rank": self.rank,
            "strategy": {
                "scope": self.strategy.scope,
                "orientation": self.strategy.orientation,
                "gap_mm": self.strategy.gap,
                "rot_mode": self.strategy.rot_mode,
                "safe_defects": self.strategy.safe_defects,
                "priority": self.strategy.priority,
                "roll_first": self.strategy.roll_first,
            },
            "strips": strips_out,
            "unplaced": list(self.unplaced),
            "placement_total": len(self.placements),
            "cut_total": len(self.cut_placement_index),
            "left_cut": self.left_cut,
            "right_cut": self.right_cut,
            "center_cut": self.center_cut,
            "added_cut": dict(self.added_cut),
            "remaining_width": dict(self.remaining_width),
            "roll_usage_mm": dict(self.roll_usage_mm),
            "roll_quota_mm": self.roll_quota_mm,
            "sets": sp.to_dict() if sp is not None else None,
            "native_seconds": round(self.native_seconds, 6),
        }


def rotate_normalized(poly: Polygon, turns: int) -> Polygon:
    """Rotate by ``turns*90`` degrees (CCW in the x-right/y-up frame) and
    translate the result so its bbox minimum is (0, 0).  Every coordinate
    stays an exact integer."""
    pts = list(poly)
    for _ in range(turns % 4):
        pts = [(-y, x) for x, y in pts]
    minx = min(x for x, _ in pts)
    miny = min(y for _, y in pts)
    return [(x - minx, y - miny) for x, y in pts]


def _pose_candidates(kind: PieceKind, rot_mode: str) -> list[tuple[Polygon, int, int]]:
    if rot_mode == "none":
        turns_list = [0]
    elif rot_mode == "force90":
        turns_list = [1]
    else:  # auto: prefer identity, then 90-degree
        turns_list = [0, 1]
    out = []
    seen = set()
    for t in turns_list:
        poly = rotate_normalized(kind.polygon, t)
        w, h = bbox_of(poly)[2] - bbox_of(poly)[0], bbox_of(poly)[3] - bbox_of(poly)[1]
        key = (tuple(poly), w, h)
        if key in seen:
            continue
        seen.add(key)
        out.append((poly, w, h))
    return out


@dataclass
class _Item:
    item_id: str
    kind: PieceKind
    instance: int


def _queue_items(order: OrderCase, strat: Strategy) -> list[_Item]:
    style = order.style
    items: list[_Item] = []
    for line in order.shortage:
        kind = style.kinds[line.kind_id]
        for inst in range(line.qty):
            items.append(_Item(f"{line.kind_id}#{inst + 1:02d}", kind, inst))

    bom_index = {line.kind_id: i for i, line in enumerate(style.bom)}
    if strat.priority == "size_desc":
        items.sort(key=lambda it: (
            -(it.kind.width * it.kind.height), it.item_id))
    elif strat.priority == "kind":
        items.sort(key=lambda it: (bom_index.get(it.kind.kind_id, 99),
                                   it.instance))
    elif strat.priority == "pair":
        items.sort(key=lambda it: (
            bom_index.get(it.kind.kind_id, 99) // 2,
            bom_index.get(it.kind.kind_id, 99), it.instance))
    else:  # input order already follows BOM expansion
        pass
    return items


def _select_strips(order: OrderCase, scope: str, roll_first: bool) -> list[StripSpec]:
    strips = list(order.strips)
    residual = [s for s in strips if s.origin == "residual"]
    rolls = [s for s in strips if s.origin == "roll"]
    if scope == "all":
        selected = strips
    elif scope == "residual":
        selected = residual
    elif scope == "roll":
        selected = rolls
    elif scope == "recommended":
        selected = residual + rolls[:1]
    elif scope == "first4":
        selected = strips[:4]
    elif scope == "subset_odd":
        selected = [s for i, s in enumerate(strips) if i % 2 == 1]
    elif scope == "subset_even":
        selected = [s for i, s in enumerate(strips) if i % 2 == 0]
    else:
        selected = strips
    if roll_first:
        selected = sorted(selected, key=lambda s: 0 if s.origin == "roll" else 1)
    return selected


def _translate(poly: Polygon, dx: int, dy: int) -> Polygon:
    return [(x + dx, y + dy) for x, y in poly]


def _pack_rows(strip: StripSpec, items: list[_Item], strat: Strategy,
               safe_w: int, safe_h: int) -> tuple[list[tuple[_Item, Polygon]], list[_Item]]:
    """Shelf packing flowing along +x; rows stack along +y."""
    placed: list[tuple[_Item, Polygon]] = []
    leftover: list[_Item] = []
    gap = strat.gap
    x = 0
    y = 0
    row_h = 0
    for item in items:
        chosen = None
        wrapped = False
        for poly, pw, ph in _pose_candidates(item.kind, strat.rot_mode):
            if pw <= safe_w - x and y + max(row_h, ph) <= safe_h:
                chosen = (poly, pw, ph)
                break
        if chosen is None and x > 0:
            # wrap to a new row and retry
            y += row_h + gap
            x = 0
            row_h = 0
            wrapped = True
            for poly, pw, ph in _pose_candidates(item.kind, strat.rot_mode):
                if pw <= safe_w and y + ph <= safe_h:
                    chosen = (poly, pw, ph)
                    break
        if chosen is None:
            leftover.append(item)
            continue
        poly, pw, ph = chosen
        placed.append((item, _translate(poly, x, y)))
        x += pw + gap
        row_h = max(row_h, ph)
        if wrapped:
            pass
    return placed, leftover


def _pack_cols(strip: StripSpec, items: list[_Item], strat: Strategy,
               safe_w: int, safe_h: int) -> tuple[list[tuple[_Item, Polygon]], list[_Item]]:
    """Column packing flowing along +y; columns stack along +x."""
    placed: list[tuple[_Item, Polygon]] = []
    leftover: list[_Item] = []
    gap = strat.gap
    x = 0
    y = 0
    col_w = 0
    for item in items:
        chosen = None
        for poly, pw, ph in _pose_candidates(item.kind, strat.rot_mode):
            if ph <= safe_h - y and x + max(col_w, pw) <= safe_w:
                chosen = (poly, pw, ph)
                break
        if chosen is None and y > 0:
            x += col_w + gap
            y = 0
            col_w = 0
            for poly, pw, ph in _pose_candidates(item.kind, strat.rot_mode):
                if ph <= safe_h and x + pw <= safe_w:
                    chosen = (poly, pw, ph)
                    break
        if chosen is None:
            leftover.append(item)
            continue
        poly, pw, ph = chosen
        placed.append((item, _translate(poly, x, y)))
        y += ph + gap
        col_w = max(col_w, pw)
    return placed, leftover


def build_plan(order: OrderCase, strat: Strategy) -> Plan:
    from .domain import safe_arena

    selected = _select_strips(order, strat.scope, strat.roll_first)
    y_offsets: dict[str, int] = {}
    cursor = 0
    for s in selected:
        y_offsets[s.strip_id] = cursor
        cursor += s.length + BOARD_GAP

    plan = Plan(
        order_id=order.order_id, strategy=strat,
        selected_strips=selected, y_offsets=y_offsets,
        placements=[], unplaced=[],
    )

    queue = _queue_items(order, strat)
    for strip in selected:
        if not queue:
            break
        if strat.safe_defects:
            arena_w, arena_h = safe_arena(strip)
        else:
            arena_w, arena_h = strip.width, strip.length
        if strat.orientation == "row":
            packed, queue = _pack_rows(strip, queue, strat, arena_w, arena_h)
        else:
            packed, queue = _pack_cols(strip, queue, strat, arena_w, arena_h)
        y_off = y_offsets[strip.strip_id]
        for item, local_poly in packed:
            board_poly = _translate(local_poly, 0, y_off)
            plan.placements.append(Placement(
                item_id=item.item_id,
                kind_id=item.kind.kind_id,
                style_id=item.kind.style_id,
                side=item.kind.side,
                name=item.kind.name,
                strip_id=strip.strip_id,
                local_poly=local_poly,
                board_poly=board_poly,
            ))
        if packed:
            plan.batch_strips.append(strip)
    plan.unplaced = [it.item_id for it in queue]
    return plan


def build_plan_flat(plan: Plan) -> FlatBatch:
    """Pack the locked board polygons into the compact FlatBatch ABI arrays."""
    layer_xy: array = array("i")
    layer_off: array = array("i", [0])
    layer_ids: list[str] = []
    layer_kinds: list[str] = []
    for strip in plan.batch_strips:
        poly = [(x, y + plan.y_offsets[strip.strip_id])
                for x, y in _strip_local_polygon(strip)]
        for x, y in poly:
            layer_xy.append(int(x))
            layer_xy.append(int(y))
        layer_off.append(len(layer_xy) // 2)
        layer_ids.append(strip.strip_id)
        layer_kinds.append(strip.origin)

    piece_xy: array = array("i")
    piece_off: array = array("i", [0])
    piece_bbox: array = array("i")
    piece_ids: list[str] = []
    for p in plan.placements:
        for x, y in p.board_poly:
            piece_xy.append(int(x))
            piece_xy.append(int(y))
        piece_off.append(len(piece_xy) // 2)
        x0, y0, x1, y1 = bbox_of(p.board_poly)
        piece_bbox.extend((x0, y0, x1, y1))
        piece_ids.append(p.item_id)

    return FlatBatch(
        layer_xy=layer_xy, layer_off=layer_off,
        piece_xy=piece_xy, piece_off=piece_off,
        piece_bbox=piece_bbox,
        layer_ids=layer_ids, piece_ids=piece_ids,
        layer_kinds=layer_kinds,
    )


def _strip_local_polygon(strip: StripSpec) -> Polygon:
    from .domain import strip_polygon
    return strip_polygon(strip)


@dataclass
class CutDerivation:
    cut_by_strip: dict[str, list[int]]
    cut_union: set[int]
    added_cut: dict[str, int]
    left_cut: int
    right_cut: int
    center_cut: int
    remaining_width: dict[str, int]
    roll_usage_mm: dict[str, int]
    roll_quota_mm: int


def derive_cut(plan: Plan, ids_per_layer: Sequence[Sequence[int]]) -> CutDerivation:
    """Derive cut counters / widths / roll usage from per-layer cut indices.

    Pure in the sense that it only reads ``plan`` geometry; the same function
    is used for native and reference id maps so reconciliation compares
    identical accounting on both results.
    """
    cut_by_strip: dict[str, list[int]] = {}
    cut_union: set[int] = set()
    for li, strip in enumerate(plan.batch_strips):
        idxs = [int(i) for i in ids_per_layer[li]]
        cut_by_strip[strip.strip_id] = idxs
        for pidx in idxs:
            cut_union.add(pidx)

    added: dict[str, int] = {}
    left = right = center = 0
    for pidx in cut_union:
        p = plan.placements[pidx]
        added[p.kind_id] = added.get(p.kind_id, 0) + 1
        if p.side == "L":
            left += 1
        elif p.side == "R":
            right += 1
        else:
            center += 1

    remaining: dict[str, int] = {}
    roll_usage: dict[str, int] = {}
    for strip in plan.batch_strips:
        idxs = cut_by_strip.get(strip.strip_id, [])
        used_x = 0
        used_y = 0
        for pidx in idxs:
            p = plan.placements[pidx]
            used_x = max(used_x, max(x for x, _ in p.local_poly))
            used_y = max(used_y, max(y for _, y in p.local_poly))
        remaining[strip.strip_id] = strip.width - used_x
        if strip.origin == "roll" and strip.roll_id is not None and used_y > 0:
            roll_usage[strip.roll_id] = max(
                roll_usage.get(strip.roll_id, 0), used_y)
    return CutDerivation(
        cut_by_strip=cut_by_strip, cut_union=cut_union, added_cut=added,
        left_cut=left, right_cut=right, center_cut=center,
        remaining_width=remaining, roll_usage_mm=roll_usage,
        roll_quota_mm=sum(roll_usage.values()),
    )


def aggregate_cut(plan: Plan, ids_per_layer: Sequence[Sequence[int]]) -> CutDerivation:
    """Run :func:`derive_cut` and store the result on the plan."""
    d = derive_cut(plan, ids_per_layer)
    plan.cut_indices_by_strip = d.cut_by_strip
    plan.cut_placement_index = d.cut_union
    plan.added_cut = d.added_cut
    plan.left_cut = d.left_cut
    plan.right_cut = d.right_cut
    plan.center_cut = d.center_cut
    plan.remaining_width = d.remaining_width
    plan.roll_usage_mm = d.roll_usage_mm
    plan.roll_quota_mm = d.roll_quota_mm
    return d


def evaluate_plan(plan: Plan, order: OrderCase,
                  threads: int = NATIVE_THREADS) -> Plan:
    flat = build_plan_flat(plan)
    plan.flat = flat
    t0 = time.perf_counter()
    _counts, ids = native_batch(flat, threads=threads, collect_ids=True)
    plan.native_seconds = time.perf_counter() - t0
    aggregate_cut(plan, ids or [])
    shortage = {line.kind_id: line.qty for line in order.shortage}
    plan.set_preview = preview_sets(
        order.style, dict(order.stray), plan.added_cut, shortage)
    plan.evaluated = True
    return plan


def rank_plans(plans: Sequence[Plan]) -> list[Plan]:
    ordered = sorted(
        plans,
        key=lambda p: (
            -(p.set_preview.gained_sets if p.set_preview else 0),
            p.roll_quota_mm,
            len(p.unplaced),
            p.plan_id,
        ),
    )
    for rank, p in enumerate(ordered, start=1):
        p.rank = rank
    return ordered


def plan_board_height(plan: Plan) -> int:
    return max(
        plan.y_offsets[s.strip_id] + s.length
        for s in plan.selected_strips
    )


@dataclass
class AuditBatch:
    """One order's 30 locked plans consolidated into a single trial board.

    Each plan occupies a disjoint y block (block shift only -- poses and strip
    contours keep their locked relative geometry).  The maps let callers slice
    the engine's global per-layer ids back into per-plan local indices.
    """

    order_id: str
    flat: FlatBatch
    plan_layer_range: dict[str, tuple[int, int]]
    plan_piece_base: dict[str, int]
    layer_owner: list[tuple[str, int]]
    piece_owner: list[tuple[str, int]]
    block_offsets: dict[str, int]


def build_order_audit(order_id: str, plans: Sequence[Plan],
                      block_gap: int = 800) -> AuditBatch:
    layer_xy: array = array("i")
    layer_off: array = array("i", [0])
    layer_ids: list[str] = []
    layer_kinds: list[str] = []
    piece_xy: array = array("i")
    piece_off: array = array("i", [0])
    piece_bbox: array = array("i")
    piece_ids: list[str] = []

    plan_layer_range: dict[str, tuple[int, int]] = {}
    plan_piece_base: dict[str, int] = {}
    layer_owner: list[tuple[str, int]] = []
    piece_owner: list[tuple[str, int]] = []
    block_offsets: dict[str, int] = {}

    block_y = 0
    for plan in plans:
        pid = plan.plan_id
        block_offsets[pid] = block_y
        l0 = len(layer_off) - 1
        for local_li, strip in enumerate(plan.batch_strips):
            for x, y in _strip_local_polygon(strip):
                layer_xy.append(int(x))
                layer_xy.append(int(y + plan.y_offsets[strip.strip_id]
                                  + block_y))
            layer_off.append(len(layer_xy) // 2)
            layer_ids.append(f"{pid}:{strip.strip_id}")
            layer_kinds.append(strip.origin)
            layer_owner.append((pid, local_li))
        l1 = len(layer_off) - 1
        plan_layer_range[pid] = (l0, l1)

        p0 = len(piece_off) - 1
        for local_pi, p in enumerate(plan.placements):
            for x, y in p.board_poly:
                piece_xy.append(int(x))
                piece_xy.append(int(y + block_y))
            piece_off.append(len(piece_xy) // 2)
            x0, y0, x1, y1 = bbox_of(
                [(x, y + block_y) for x, y in p.board_poly])
            piece_bbox.extend((x0, y0, x1, y1))
            piece_ids.append(f"{pid}:{p.item_id}")
            piece_owner.append((pid, local_pi))
        plan_piece_base[pid] = p0

        block_y += plan_board_height(plan) + block_gap

    flat = FlatBatch(
        layer_xy=layer_xy, layer_off=layer_off,
        piece_xy=piece_xy, piece_off=piece_off,
        piece_bbox=piece_bbox,
        layer_ids=layer_ids, piece_ids=piece_ids,
        layer_kinds=layer_kinds,
    )
    return AuditBatch(
        order_id=order_id, flat=flat,
        plan_layer_range=plan_layer_range,
        plan_piece_base=plan_piece_base,
        layer_owner=layer_owner, piece_owner=piece_owner,
        block_offsets=block_offsets,
    )


def slice_plan_ids(audit: AuditBatch, plan: Plan,
                   global_ids: Sequence[Sequence[int]]) -> list[list[int]]:
    """Slice consolidated engine ids into the plan's local layer indices
    (piece indices rebased to ``plan.placements``)."""
    l0, l1 = audit.plan_layer_range[plan.plan_id]
    p0 = audit.plan_piece_base[plan.plan_id]
    return [
        [int(g) - p0 for g in global_ids[gl]]
        for gl in range(l0, l1)
    ]


def generate_plans(order: OrderCase, threads: int = NATIVE_THREADS,
                   evaluate: bool = True) -> list[Plan]:
    """Build and (by default) native-evaluate all 30 candidate plans."""
    plans = [build_plan(order, strat) for strat in STRATEGIES]
    if evaluate:
        for plan in plans:
            evaluate_plan(plan, order, threads=threads)
        rank_plans(plans)
    return plans


def plan_generation_seconds(order: OrderCase, threads: int = NATIVE_THREADS
                            ) -> tuple[list[Plan], float]:
    t0 = time.perf_counter()
    plans = generate_plans(order, threads=threads)
    return plans, time.perf_counter() - t0
