"""Correctness verification pipeline.

Three-way comparison on the prepared sample roll:

1. hand-counted transparent-sample ledger (``samples.MANUAL_*``);
2. the pure-Python piece-by-piece layer-by-layer reference checker;
3. the native C++ batch engine.

The six layers are re-stacked in every one of the 720 permutations (plus the
canonical order), and results are compared keyed by stable layer id -- so
flipping the top/bottom order can neither reorder nor drop a result.

A deterministic fuzz campaign adds random orthogonal/rectangular layers and
pieces with cross-checks between the spec reference, the flat reference and
the native engine.
"""

from __future__ import annotations

import itertools
import math
import random
from dataclasses import asdict, dataclass, field

from .flat import flat_from_specs
from .native import native_batch, ensure_native_lib
from .reference import reference_check_specs, reference_check_flat
from .samples import MANUAL_COUNTS, LayerSpec, PieceSpec, crafted_sample


@dataclass
class VerifyReport:
    passed: bool = True
    sample_layers: int = 0
    sample_pieces: int = 0
    canonical: dict = field(default_factory=dict)
    permutations_checked: int = 0
    permutation_failures: list = field(default_factory=list)
    fuzz_batches: int = 0
    fuzz_pairs: int = 0
    fuzz_failures: list = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _native_id_map(flat, native_counts, native_ids) -> dict[str, list[str]]:
    piece_ids = flat.piece_ids
    out: dict[str, list[str]] = {}
    for li, layer_id in enumerate(flat.layer_ids):
        indices = native_ids[li]
        if piece_ids is not None:
            out[layer_id] = [piece_ids[i] for i in indices]
        else:
            out[layer_id] = [f"#{i}" for i in indices]
    return out


def _compare_maps(expected: dict[str, list[str]], actual: dict[str, list[str]]):
    problems = []
    for lid in expected:
        exp = sorted(expected[lid])
        got = sorted(actual.get(lid, []))
        if exp != got:
            missing = [x for x in exp if x not in got]
            extra = [x for x in got if x not in exp]
            problems.append(
                {"layer": lid, "missing": missing, "extra": extra,
                 "expected_count": len(exp), "actual_count": len(got)}
            )
    for lid in actual:
        if lid not in expected:
            problems.append({"layer": lid, "unexpected_layer": True})
    return problems


def verify_crafted_sample(verbose: bool = True) -> VerifyReport:
    ensure_native_lib()
    layers, pieces, manual = crafted_sample()
    report = VerifyReport(
        sample_layers=len(layers), sample_pieces=len(pieces)
    )

    # ---- canonical order: three-way comparison -------------------------
    ref_map = reference_check_specs(layers, pieces)
    flat = flat_from_specs(layers, pieces)
    native_counts, native_ids = native_batch(flat, threads=4, collect_ids=True)
    native_map = _native_id_map(flat, native_counts, native_ids)

    flat_counts, flat_ids = reference_check_flat(flat, collect_ids=True)
    flat_map = _native_id_map(flat, flat_counts, flat_ids)

    canonical_rows = []
    canonical_problems = []
    for layer in layers:
        lid = layer.layer_id
        if MANUAL_COUNTS[lid] != len(manual[lid]):
            canonical_problems.append({
                "checker": "manual_ledger_constant",
                "layer": lid,
                "expected_count": MANUAL_COUNTS[lid],
                "ledger_count": len(manual[lid]),
            })
        row = {
            "layer_id": lid,
            "role": layer.role,
            "manual": len(manual[lid]),
            "python_ref": len(ref_map[lid]),
            "flat_ref": len(flat_map[lid]),
            "native": len(native_map[lid]),
            "manual_ids": manual[lid],
        }
        canonical_rows.append(row)
        for name, got in (
            ("python_ref", ref_map[lid]),
            ("flat_ref", flat_map[lid]),
            ("native", native_map[lid]),
        ):
            problems = _compare_maps({lid: manual[lid]}, {lid: got})
            if problems:
                canonical_problems.append({"checker": name, **problems[0]})
        if ref_map[lid] != native_map[lid]:
            canonical_problems.append(
                {"checker": "ref_vs_native", "layer": lid,
                 "ref": ref_map[lid], "native": native_map[lid]}
            )

    report.canonical = {"rows": canonical_rows, "problems": canonical_problems}
    if canonical_problems:
        report.passed = False

    if verbose:
        print("== 样卷逐层清点（规范顺序） ==")
        print(f"{'layer':16s} {'role':22s} {'manual':>6s} {'pyref':>6s} "
              f"{'flat':>6s} {'native':>6s}")
        for row in canonical_rows:
            print(f"{row['layer_id']:16s} {row['role']:22s} "
                  f"{row['manual']:6d} {row['python_ref']:6d} "
                  f"{row['flat_ref']:6d} {row['native']:6d}")
        if canonical_problems:
            print("CANONICAL MISMATCHES:")
            for p in canonical_problems:
                print(" ", p)
        else:
            print("canonical order: manual == Python reference == flat "
                  "reference == native (ids and counts identical)")

    # ---- every stacking-order permutation --------------------------------
    perm_failures = []
    checked = 0
    for perm in itertools.permutations(range(len(layers))):
        perm_layers = [layers[i] for i in perm]
        perm_ref = reference_check_specs(perm_layers, pieces)
        perm_flat = flat_from_specs(perm_layers, pieces)
        p_counts, p_ids = native_batch(
            perm_flat, threads=4, collect_ids=True
        )
        p_native = _native_id_map(perm_flat, p_counts, p_ids)

        problems = _compare_maps(manual, perm_ref)
        problems += _compare_maps(perm_ref, p_native)
        if problems:
            perm_failures.append(
                {"perm": [layers[i].layer_id for i in perm], "problems": problems}
            )
            if len(perm_failures) >= 5:
                break
        checked += 1

    report.permutations_checked = checked
    report.permutation_failures = perm_failures
    if perm_failures:
        report.passed = False
    if verbose:
        print(f"stacking permutations checked: {checked}/"
              f"{len(list(itertools.permutations(range(len(layers)))))} "
              f"failures={len(perm_failures)}")

    # ---- deterministic fuzz parity ---------------------------------------
    fuzz_batches, fuzz_pairs, fuzz_failures = _fuzz_parity(verbose=verbose)
    report.fuzz_batches = fuzz_batches
    report.fuzz_pairs = fuzz_pairs
    report.fuzz_failures = fuzz_failures
    if fuzz_failures:
        report.passed = False

    if verbose:
        print(f"fuzz batches: {fuzz_batches}, layer-piece pairs: {fuzz_pairs}, "
              f"failures: {len(fuzz_failures)}")
        if report.passed:
            print("VERIFY PASSED: per-layer cuttable ids and counts match "
                  "the manual tally on every order.")
        else:
            print("VERIFY FAILED")
    return report


def _random_layer(rng: random.Random, idx: int) -> LayerSpec:
    kind = rng.randrange(5)
    W = rng.randint(600, 2400)
    H = rng.randint(500, 1800)
    if kind == 0:
        poly = [(0, 0), (W, 0), (W, H), (0, H)]
        role = "fuzz-full"
    elif kind == 1:  # top notch
        nx0 = rng.randint(40, max(41, W - 320))
        nw = rng.randint(80, min(500, W - nx0 - 20))
        nd = rng.randint(50, max(51, H - 120))
        nx1, ny = nx0 + nw, H - nd
        poly = [(0, 0), (W, 0), (W, H), (nx1, H), (nx1, ny),
                (nx0, ny), (nx0, H), (0, H)]
        role = "fuzz-notch-top"
    elif kind == 2:  # bottom notch
        nx0 = rng.randint(40, max(41, W - 320))
        nw = rng.randint(80, min(500, W - nx0 - 20))
        nd = rng.randint(50, max(51, H - 120))
        nx1, ny = nx0 + nw, nd
        poly = [(0, 0), (nx0, 0), (nx0, ny), (nx1, ny), (nx1, 0),
                (W, 0), (W, H), (0, H)]
        role = "fuzz-notch-bottom"
    elif kind == 3:  # stepped short edge
        sy = rng.randint(H // 3, 2 * H // 3)
        sx = rng.randint(W // 2, W - 80)
        poly = [(0, 0), (W, 0), (W, sy), (sx, sy), (sx, H), (0, H)]
        role = "fuzz-step"
    else:  # rectangle with one clipped corner (convex hexagon)
        clip = rng.randint(40, min(300, W // 4, H // 4))
        poly = [(0, 0), (W, 0), (W, H - clip), (W - clip, H),
                (0, H)]
        role = "fuzz-clipped"
    return LayerSpec(f"FZ-L{idx}", role, poly)


def _random_piece(rng: random.Random, idx: int) -> PieceSpec:
    kind = rng.randrange(6)
    x = rng.randint(-300, 2100)
    y = rng.randint(-200, 1600)
    w = rng.randint(40, 260)
    h = rng.randint(40, 220)
    if kind == 0:
        poly = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
        tag = "fuzz-rect"
    elif kind == 1:  # rotated rect, integer-rounded
        ang = rng.uniform(-0.6, 0.6)
        ca, sa = math.cos(ang), math.sin(ang)
        hx, hy = w / 2, h / 2
        cx, cy = x + w / 2, y + h / 2
        poly = []
        for lx, ly in ((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)):
            poly.append((round(cx + lx * ca - ly * sa),
                         round(cy + lx * sa + ly * ca)))
        tag = "fuzz-rotated"
    elif kind == 2:  # diamond
        cx, cy = x + w // 2, y + h // 2
        poly = [(cx, y), (x + w, cy), (cx, y + h), (x, cy)]
        tag = "fuzz-diamond"
    elif kind == 3:  # L-shaped concave piece
        poly = [(x, y), (x + w, y), (x + w, y + h // 2),
                (x + w // 2, y + h // 2), (x + w // 2, y + h), (x, y + h)]
        tag = "fuzz-l"
    elif kind == 4:  # pentagon
        c = min(w, h) // 4
        poly = [(x, y), (x + w, y), (x + w, y + h - c),
                (x + w - c, y + h), (x, y + h)]
        tag = "fuzz-pent"
    else:  # triangle
        poly = [(x, y), (x + w, y), (x + w // 2, y + h)]
        tag = "fuzz-tri"
    return PieceSpec(f"FZ-P{idx}", poly, tag)


def _fuzz_parity(verbose: bool = True):
    rng = random.Random(0x5EED_1234)
    batches = 48
    total_pairs = 0
    failures = []
    for b in range(batches):
        layers = [_random_layer(rng, i) for i in range(rng.randint(1, 6))]
        pieces = [_random_piece(rng, i) for i in range(rng.randint(1, 48))]
        total_pairs += len(layers) * len(pieces)

        ref_map = reference_check_specs(layers, pieces)
        flat = flat_from_specs(layers, pieces)
        counts, ids = native_batch(flat, threads=4, collect_ids=True)
        native_map = _native_id_map(flat, counts, ids)
        f_counts, f_ids = reference_check_flat(flat, collect_ids=True)
        flat_map = _native_id_map(flat, f_counts, f_ids)

        for lid in ref_map:
            if sorted(ref_map[lid]) != sorted(native_map[lid]):
                failures.append({
                    "batch": b, "layer": lid,
                    "ref": sorted(ref_map[lid]),
                    "native": sorted(native_map[lid]),
                    "layers": [l.polygon for l in layers],
                    "pieces": [p.polygon for p in pieces],
                })
                if len(failures) >= 3:
                    return batches, total_pairs, failures
            if sorted(ref_map[lid]) != sorted(flat_map[lid]):
                failures.append({
                    "batch": b, "layer": lid, "checker": "flat",
                    "ref": sorted(ref_map[lid]),
                    "flat": sorted(flat_map[lid]),
                })
                if len(failures) >= 3:
                    return batches, total_pairs, failures
    return batches, total_pairs, failures


def run_verification(verbose: bool = True) -> VerifyReport:
    return verify_crafted_sample(verbose=verbose)
