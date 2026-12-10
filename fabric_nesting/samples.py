"""The deliberately complex sample roll used for correctness verification.

Stack (canonical order, first spread ply at index 0 = the 首层):

* LY-FULL-A    首层整幅                 -- full 1200 x 900 rectangle
* LY-SHORTEDGE-B 次层带短边             -- stepped L outline: the far width is
                                          shortened to x <= 880 above y=520,
                                          leaving a 320-unit short edge
* LY-NOTCH-C   中间夹层缺了口子         -- top edge has a rectangular notch
                                          x in [480,720], y in [700,900]
* LY-FULL-D    整幅复幅                 -- another full rectangle
* LY-SHORTEND-E 次层? 短端层            -- spread ends at y=820 (short length)
* LY-NOTCH2-F  底边缺口夹层             -- bottom notch x in [150,330],
                                          y in [0,180]

Thirty-one pieces are placed so that every feature has a deliberate
witness: pieces wholly inside a defect, pieces crossing a defect edge, and
pieces touching a boundary / a concave corner (closed-contour inclusion must
still count them).  ``MANUAL_EXCLUSIONS`` is the hand-counted ledger: for
each layer it lists the piece ids that the transparent-sample overlay shows
*not* cuttable.  Everything else is cuttable.  Expected counts are asserted
independently in the verification pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass

from .geometry import Polygon


@dataclass(frozen=True)
class LayerSpec:
    layer_id: str
    role: str
    polygon: Polygon
    note: str = ""


@dataclass(frozen=True)
class PieceSpec:
    piece_id: str
    polygon: Polygon
    tag: str = ""


def rect(x0: int, y0: int, x1: int, y1: int) -> Polygon:
    """Axis-aligned rectangle with CCW boundary order."""
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def build_layers() -> list[LayerSpec]:
    return [
        LayerSpec(
            "LY-FULL-A",
            "首层·整幅",
            rect(0, 0, 1200, 900),
            "full-width first ply, no defect",
        ),
        LayerSpec(
            "LY-SHORTEDGE-B",
            "次层·带短边",
            [
                (0, 0),
                (1200, 0),
                (1200, 520),
                (880, 520),
                (880, 900),
                (0, 900),
            ],
            "stepped outline; short edge (880,520)-(1200,520)",
        ),
        LayerSpec(
            "LY-NOTCH-C",
            "中间夹层·顶部缺口",
            [
                (0, 0),
                (1200, 0),
                (1200, 900),
                (720, 900),
                (720, 700),
                (480, 700),
                (480, 900),
                (0, 900),
            ],
            "rectangular mouth cut from the top edge",
        ),
        LayerSpec(
            "LY-FULL-D",
            "整幅·复幅",
            rect(0, 0, 1200, 900),
            "second full-width ply",
        ),
        LayerSpec(
            "LY-SHORTEND-E",
            "短端层·铺布长度收短",
            rect(0, 0, 1200, 820),
            "layer ends at y=820 instead of y=900",
        ),
        LayerSpec(
            "LY-NOTCH2-F",
            "夹层·底边缺口",
            [
                (0, 0),
                (150, 0),
                (150, 180),
                (330, 180),
                (330, 0),
                (1200, 0),
                (1200, 900),
                (0, 900),
            ],
            "rectangular mouth cut from the bottom edge",
        ),
    ]


def build_pieces() -> list[PieceSpec]:
    pieces: list[PieceSpec] = []

    # P01..P12: 6 columns x 2 rows inside the universal safe band
    # y in [240,460], x starts 60 + 180*c; every layer covers this band.
    for row in range(2):
        y0 = 240 + row * 160
        for col in range(6):
            x0 = 60 + col * 180
            pid = f"P{row * 6 + col + 1:02d}"
            pieces.append(
                PieceSpec(pid, rect(x0, y0, x0 + 120, y0 + 60), "universal grid")
            )

    specials: list[tuple[str, Polygon, str]] = [
        ("P13", rect(950, 600, 1100, 750), "sits inside SHORTEDGE missing corner"),
        ("P14", rect(520, 740, 680, 800), "sits inside top notch"),
        ("P15", rect(100, 840, 300, 880), "beyond SHORTEND y=820"),
        ("P16", rect(180, 40, 300, 150), "sits inside bottom notch"),
        ("P17", rect(950, 480, 1080, 560), "crosses the short-edge step"),
        ("P18", rect(540, 660, 660, 740), "crosses top notch inner edge"),
        ("P19", rect(120, 60, 200, 140), "crosses bottom notch side wall"),
        ("P20", rect(300, 790, 440, 850), "crosses SHORTEND end edge"),
        ("P21", rect(560, 0, 700, 100), "touches outer bottom edge"),
        ("P22", rect(500, 640, 700, 700), "touches top notch inner edge"),
        ("P23", rect(900, 440, 1100, 520), "touches the short edge segment"),
        ("P24", rect(330, 40, 410, 160), "touches bottom notch side wall"),
        ("P25", rect(2000, 100, 2100, 200), "entirely outside to the right"),
        ("P26", rect(200, 1000, 400, 1100), "entirely outside above"),
        (
            "P27",
            [(600, 320), (660, 380), (600, 440), (540, 380)],
            "rotated diamond in universal band",
        ),
        (
            "P28",
            [
                (1000, 260),
                (1120, 260),
                (1120, 360),
                (1060, 360),
                (1060, 420),
                (1000, 420),
            ],
            "concave L-shaped piece in universal band",
        ),
        (
            "P29",
            [(600, 695), (655, 750), (600, 805), (545, 750)],
            "rotated diamond probing top notch",
        ),
        ("P30", rect(720, 620, 800, 700), "vertex exactly on notch concave corner"),
        ("P31", rect(880, 420, 1000, 520), "vertex exactly on step concave corner"),
    ]
    for pid, poly, tag in specials:
        pieces.append(PieceSpec(pid, poly, tag))

    return pieces


ALL_PIECE_IDS = [f"P{i:02d}" for i in range(1, 32)]

# Hand-counted exclusions per layer (transparent overlay manual tally).
MANUAL_EXCLUSIONS: dict[str, set[str]] = {
    "LY-FULL-A": {"P25", "P26"},
    "LY-SHORTEDGE-B": {"P13", "P17", "P25", "P26"},
    "LY-NOTCH-C": {"P14", "P18", "P29", "P25", "P26"},
    "LY-FULL-D": {"P25", "P26"},
    "LY-SHORTEND-E": {"P15", "P20", "P25", "P26"},
    "LY-NOTCH2-F": {"P16", "P19", "P25", "P26"},
}

# Independent numeric tally checked by the verifier.
MANUAL_COUNTS: dict[str, int] = {
    "LY-FULL-A": 29,
    "LY-SHORTEDGE-B": 27,
    "LY-NOTCH-C": 26,
    "LY-FULL-D": 29,
    "LY-SHORTEND-E": 27,
    "LY-NOTCH2-F": 27,
}


def manual_cuttable_ids(layer_id: str) -> list[str]:
    bad = MANUAL_EXCLUSIONS[layer_id]
    return [pid for pid in ALL_PIECE_IDS if pid not in bad]


def crafted_sample():
    """Return ``(layers, pieces, manual)`` for the prepared sample roll."""
    layers = build_layers()
    pieces = build_pieces()
    manual = {lid: manual_cuttable_ids(lid) for lid in MANUAL_EXCLUSIONS}
    return layers, pieces, manual
