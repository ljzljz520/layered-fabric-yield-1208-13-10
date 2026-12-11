"""Domain catalog: garment styles with left/right BOM, the 20 confirmed
review orders, per-layer residual-width strips and warehouse leftover rolls.

All geometry is integer fixed-point millimetres.  Left/right panels are distinct
mirrored contours (not the same id reused), so the strict set ledger can never
mistake an isolated left piece for a complete set.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Sequence

from ..geometry import Polygon


def rect_poly(x0: int, y0: int, x1: int, y1: int) -> Polygon:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def mirror_x(poly: Polygon, width: int) -> Polygon:
    """Mirror a shape across its own vertical centre line x=width/2 using the
    exact integer bbox width (the source is normalised with minx == 0)."""
    return [(width - x, y) for x, y in poly]


@dataclass(frozen=True)
class PieceKind:
    kind_id: str
    style_id: str
    name: str
    side: str  # "L" | "R" | "C" (centre / unpaired)
    polygon: Polygon

    @property
    def width(self) -> int:
        return max(x for x, _ in self.polygon) - min(x for x, _ in self.polygon)

    @property
    def height(self) -> int:
        return max(y for _, y in self.polygon) - min(y for _, y in self.polygon)


@dataclass(frozen=True)
class BomLine:
    kind_id: str
    per_set: int


@dataclass(frozen=True)
class Style:
    style_id: str
    name: str
    bom: tuple[BomLine, ...]
    kinds: dict[str, PieceKind]

    def kind(self, kind_id: str) -> PieceKind:
        return self.kinds[kind_id]

    def paired_sides(self) -> tuple[str, ...]:
        return tuple(k.side for line in self.bom for k in [self.kinds[line.kind_id]])


def _kind(style_id: str, kind_id: str, name: str, side: str,
          poly: Polygon) -> PieceKind:
    return PieceKind(kind_id=kind_id, style_id=style_id, name=name,
                     side=side, polygon=tuple(poly))


def build_styles() -> dict[str, Style]:
    styles: dict[str, Style] = {}

    # ---- Jacket 夹克: shaped body panels with neck notch + tapered sleeves -
    jk_body_r: Polygon = [
        (0, 0), (380, 0), (380, 640), (262, 640),
        (232, 560), (148, 560), (118, 640), (0, 640),
    ]
    jk_sleeve_r: Polygon = [(0, 0), (204, 0), (246, 520), (42, 520)]
    jk_collar = rect_poly(0, 0, 268, 112)
    jk_kinds = {
        "JK-BODY-L": _kind("STY-JK", "JK-BODY-L", "左衣身片", "L",
                           mirror_x(jk_body_r, 380)),
        "JK-BODY-R": _kind("STY-JK", "JK-BODY-R", "右衣身片", "R", jk_body_r),
        "JK-SLV-L": _kind("STY-JK", "JK-SLV-L", "左袖片", "L",
                          mirror_x(jk_sleeve_r, 246)),
        "JK-SLV-R": _kind("STY-JK", "JK-SLV-R", "右袖片", "R", jk_sleeve_r),
        "JK-COLLAR": _kind("STY-JK", "JK-COLLAR", "领片", "C", jk_collar),
    }
    styles["STY-JK"] = Style(
        "STY-JK", "夹克",
        (BomLine("JK-BODY-L", 1), BomLine("JK-BODY-R", 1),
         BomLine("JK-SLV-L", 1), BomLine("JK-SLV-R", 1),
         BomLine("JK-COLLAR", 1)),
        jk_kinds,
    )

    # ---- Shirt 衬衫: simpler panels ---------------------------------------
    sh_front_r: Polygon = [
        (0, 0), (340, 0), (340, 600), (236, 600),
        (212, 536), (128, 536), (104, 600), (0, 600),
    ]
    sh_sleeve_r: Polygon = [(0, 0), (186, 0), (224, 480), (38, 480)]
    sh_collar = rect_poly(0, 0, 240, 92)
    sh_kinds = {
        "SH-FRONT-L": _kind("STY-SH", "SH-FRONT-L", "左前片", "L",
                            mirror_x(sh_front_r, 340)),
        "SH-FRONT-R": _kind("STY-SH", "SH-FRONT-R", "右前片", "R", sh_front_r),
        "SH-SLV-L": _kind("STY-SH", "SH-SLV-L", "左袖片", "L",
                          mirror_x(sh_sleeve_r, 224)),
        "SH-SLV-R": _kind("STY-SH", "SH-SLV-R", "右袖片", "R", sh_sleeve_r),
        "SH-COLLAR": _kind("STY-SH", "SH-COLLAR", "领座", "C", sh_collar),
    }
    styles["STY-SH"] = Style(
        "STY-SH", "衬衫",
        (BomLine("SH-FRONT-L", 1), BomLine("SH-FRONT-R", 1),
         BomLine("SH-SLV-L", 1), BomLine("SH-SLV-R", 1),
         BomLine("SH-COLLAR", 1)),
        sh_kinds,
    )

    # ---- Trousers 长裤: paired leg panels + waistband ----------------------
    tr_leg_r: Polygon = [
        (0, 0), (300, 0), (300, 760), (214, 760),
        (182, 700), (118, 700), (86, 760), (0, 760),
    ]
    tr_waist = rect_poly(0, 0, 360, 96)
    tr_kinds = {
        "TR-LEG-L": _kind("STY-TR", "TR-LEG-L", "左裤片", "L",
                          mirror_x(tr_leg_r, 300)),
        "TR-LEG-R": _kind("STY-TR", "TR-LEG-R", "右裤片", "R", tr_leg_r),
        "TR-WAIST": _kind("STY-TR", "TR-WAIST", "腰头", "C", tr_waist),
    }
    styles["STY-TR"] = Style(
        "STY-TR", "长裤",
        (BomLine("TR-LEG-L", 1), BomLine("TR-LEG-R", 1),
         BomLine("TR-WAIST", 1)),
        tr_kinds,
    )

    # ---- Dress 连衣裙: paired bodice + flared skirt -----------------------
    dr_bodice_r: Polygon = [
        (0, 0), (300, 0), (300, 420), (214, 420),
        (188, 360), (112, 360), (86, 420), (0, 420),
    ]
    dr_skirt_r: Polygon = [(60, 0), (360, 0), (420, 700), (0, 700)]
    dr_kinds = {
        "DR-BODICE-L": _kind("STY-DR", "DR-BODICE-L", "左上身片", "L",
                             mirror_x(dr_bodice_r, 300)),
        "DR-BODICE-R": _kind("STY-DR", "DR-BODICE-R", "右上身片", "R",
                             dr_bodice_r),
        "DR-SKIRT-L": _kind("STY-DR", "DR-SKIRT-L", "左裙片", "L",
                            mirror_x(dr_skirt_r, 420)),
        "DR-SKIRT-R": _kind("STY-DR", "DR-SKIRT-R", "右裙片", "R",
                            dr_skirt_r),
    }
    styles["STY-DR"] = Style(
        "STY-DR", "连衣裙",
        (BomLine("DR-BODICE-L", 1), BomLine("DR-BODICE-R", 1),
         BomLine("DR-SKIRT-L", 1), BomLine("DR-SKIRT-R", 1)),
        dr_kinds,
    )
    return styles


STYLES: dict[str, Style] = build_styles()


@dataclass(frozen=True)
class StripSpec:
    """One candidate supplemental spreading strip (a trial-batch layer).

    ``width`` is the transverse 余宽 / 布幅 width in mm (x extent); ``length``
    is the available spreading length (y extent).  ``defect`` selects the
    outline archetype so the edge-by-edge reference checker has real contours
    to verify instead of only rectangle bbox gates.
    """

    strip_id: str
    label: str
    origin: str          # "residual" (current ply 余宽) | "roll" (仓库余卷)
    ref_id: str          # source ply id or roll id
    width: int
    length: int
    defect: str          # rect | step | notch_top | notch_side | clip
    param: int           # deterministic defect parameter (mm)
    roll_id: str | None = None

    def to_dict(self) -> dict:
        return {
            "strip_id": self.strip_id,
            "label": self.label,
            "origin": self.origin,
            "ref_id": self.ref_id,
            "width_mm": self.width,
            "length_mm": self.length,
            "defect": self.defect,
            "roll_id": self.roll_id,
            "polygon": strip_polygon(self),
        }


def strip_polygon(strip: StripSpec) -> Polygon:
    w, l, p = strip.width, strip.length, strip.param
    d = strip.defect
    if d == "rect":
        return rect_poly(0, 0, w, l)
    if d == "step":
        sy = l - p                      # step horizontal height
        sx = max(w // 2, w - p * 2)     # vertical step x
        return [(0, 0), (w, 0), (w, sy), (sx, sy), (sx, l), (0, l)]
    if d == "notch_top":
        nd = min(p, l // 5)
        nx0 = max(20, (w - p * 2) // 2)
        nx1 = min(w - 20, nx0 + p)
        ny = l - nd
        return [(0, 0), (w, 0), (w, l), (nx1, l), (nx1, ny),
                (nx0, ny), (nx0, l), (0, l)]
    if d == "notch_side":
        nd = min(p, w // 3)            # depth into the width
        ny0 = l // 3
        ny1 = l // 3 + p
        return [(0, 0), (w, 0), (w, ny0), (w - nd, ny0),
                (w - nd, ny1), (w, ny1), (w, l), (0, l)]
    if d == "clip":
        c = min(p, w // 4, l // 4)
        return [(0, 0), (w, 0), (w, l - c), (w - c, l), (0, l)]
    raise ValueError(f"unknown defect archetype {d!r}")


def safe_arena(strip: StripSpec) -> tuple[int, int]:
    """Axis-aligned packing arena guaranteed inside the strip outline
    (closed-region semantics).  Aggressive strategies ignore it and pack the
    full bbox, letting the native contour engine reject trespassing poses."""
    w, l, p = strip.width, strip.length, strip.param
    d = strip.defect
    if d in ("rect",):
        return w, l
    if d == "step":
        sx = max(w // 2, w - p * 2)
        return sx, l
    if d == "notch_top":
        nd = min(p, l // 5)
        return w, l - nd
    if d == "notch_side":
        nd = min(p, w // 3)
        return w - nd, l
    if d == "clip":
        c = min(p, w // 4, l // 4)
        return w - c, l
    return w, l


@dataclass(frozen=True)
class ShortageLine:
    kind_id: str
    qty: int

    def to_dict(self) -> dict:
        return {"kind_id": self.kind_id, "qty": self.qty}


@dataclass(frozen=True)
class OrderCase:
    order_id: str
    title: str
    style_id: str
    confirmed_sets: int          # independent ledger: wave must add this many
    shortage: tuple[ShortageLine, ...]
    stray: dict[str, int]        # 现场落单片（含孤立左片），按 kind 计数
    strips: tuple[StripSpec, ...]
    note: str = ""

    @property
    def style(self) -> Style:
        return STYLES[self.style_id]

    def to_summary(self) -> dict:
        return {
            "order_id": self.order_id,
            "title": self.title,
            "style_id": self.style_id,
            "style_name": self.style.name,
            "confirmed_sets": self.confirmed_sets,
            "shortage": [s.to_dict() for s in self.shortage],
            "stray": dict(self.stray),
            "stray_left": sum(
                q for kid, q in self.stray.items()
                if self.style.kinds[kid].side == "L"
            ),
            "strip_count": len(self.strips),
            "residual_widths_mm": [
                s.width for s in self.strips if s.origin == "residual"
            ],
            "note": self.note,
        }


@dataclass
class RollSpec:
    roll_id: str
    name: str
    width_mm: int
    remaining_mm: int           # 余卷额度（只有出库扣减才变）

    def to_dict(self) -> dict:
        return {
            "roll_id": self.roll_id,
            "name": self.name,
            "width_mm": self.width_mm,
            "remaining_mm": self.remaining_mm,
        }


WORKSHOP_ROLLS: tuple[RollSpec, ...] = (
    RollSpec("ROLL-A1", "全棉斜纹余卷 A1", 1500, 18600),
    RollSpec("ROLL-A2", "涤棉府绸余卷 A2", 1440, 12400),
    RollSpec("ROLL-B1", "牛仔布余卷 B1", 1600, 24000),
    RollSpec("ROLL-B2", "里布余卷 B2", 1500, 9800),
)

_DEFECT_CYCLE = ("step", "notch_top", "rect", "notch_side", "clip", "step")
_STYLE_CYCLE = ("STY-JK", "STY-SH", "STY-TR", "STY-DR")


def _build_order(index: int, rng: random.Random) -> OrderCase:
    style_id = _STYLE_CYCLE[index % len(_STYLE_CYCLE)]
    style = STYLES[style_id]
    confirmed = rng.randint(2, 6)

    # Deterministic workshop residual strips: five current-ply 余宽 bands
    # with varied outlines, plus two warehouse leftover-roll strips.
    strips: list[StripSpec] = []
    for j in range(5):
        width = rng.randint(560, 900)
        length = rng.randint(2400, 3200)
        defect = _DEFECT_CYCLE[(index + j) % len(_DEFECT_CYCLE)]
        param = {
            "step": rng.randint(120, 260),
            "notch_top": rng.randint(120, 260),
            "notch_side": rng.randint(90, 200),
            "clip": rng.randint(120, 260),
            "rect": 0,
        }[defect]
        strips.append(StripSpec(
            strip_id=f"S{index + 1:02d}-R{j + 1}",
            label=f"当前层余宽条带 {j + 1}（{defect}）",
            origin="residual",
            ref_id=f"PLY-{index + 1:02d}-{j + 1}",
            width=width, length=length, defect=defect, param=param,
        ))
    for j, roll in enumerate(WORKSHOP_ROLLS[:2]):
        length = rng.randint(2600, 3400)
        defect = ("rect", "step")[j]
        param = 0 if defect == "rect" else rng.randint(160, 300)
        strips.append(StripSpec(
            strip_id=f"S{index + 1:02d}-W{j + 1}",
            label=f"余卷 {roll.roll_id} 补铺段",
            origin="roll",
            ref_id=roll.roll_id,
            width=roll.width_mm,
            length=length,
            defect=defect,
            param=param,
            roll_id=roll.roll_id,
        ))

    # 现场落单片：每单都有若干落单左片（孤立、无配对右片），其中一部分
    # 恰好覆盖本单 confirmed 套数所需的左件，使补铺欠件里不再排左片——
    # 这正是“孤立左片不得充套”的复核陷阱。
    stray: dict[str, int] = {}
    left_kinds = [line.kind_id for line in style.bom
                  if style.kinds[line.kind_id].side == "L"]
    if left_kinds:
        lk = left_kinds[index % len(left_kinds)]
        # 0..2 套的左片量流落现场，多数超过 confirmed 需求，形成孤立富余。
        stray[lk] = confirmed + rng.randint(0, 3)

    # 欠件 = 配齐 confirmed 套所需、扣除现场可用件后的净缺口。
    shortage: list[ShortageLine] = []
    for line in style.bom:
        need = line.per_set * confirmed
        have = stray.get(line.kind_id, 0)
        gap = max(0, need - have)
        if gap > 0:
            shortage.append(ShortageLine(line.kind_id, gap))

    note = ""
    if stray:
        lk = next(iter(stray))
        note = (f"现场有 {stray[lk]} 片落单{style.kind(lk).name}，"
                f"无配对右件，单独不成套")
    return OrderCase(
        order_id=f"ORD-2026-{index + 1:03d}",
        title=f"{style.name}补铺复核单 {index + 1:02d}",
        style_id=style_id,
        confirmed_sets=confirmed,
        shortage=tuple(shortage),
        stray=stray,
        strips=tuple(strips),
        note=note,
    )


def build_review_catalog(seed: int = 20261211) -> list[OrderCase]:
    """The fixed campaign: 20 orders already independently confirmed
    completable by the workshop ledger."""
    rng = random.Random(seed)
    return [_build_order(i, rng) for i in range(20)]


REVIEW_ORDERS: tuple[OrderCase, ...] = tuple(build_review_catalog())
