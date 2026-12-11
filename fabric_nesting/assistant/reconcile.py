"""Two-engine reconciliation for the locked candidate plans.

The campaign reviews the fixed 20 confirmed-completable orders.  For every one
of the 20 x 30 candidate plans the placement poses are already locked in the
:class:`~fabric_nesting.assistant.packing.Plan`.  For each order its 30
locked plans are consolidated into one disjoint-block audit board
(:func:`build_order_audit`); then, on the *same* consolidated batches:

1. the native C++ multi-layer engine produces per-layer cut placement ids;
2. the synchronous pure-Python reference checker
   (:func:`fabric_nesting.reference.reference_check_flat`, piece-by-piece,
   layer-by-layer exact outline-edge checks) produces its own id maps;
3. ids are sliced back to each plan and compared raw per strip, and the
   derived per-style left/right counts and per-strip remaining fabric widths
   are compared exactly -- 严丝合缝;
4. the consolidated native result is also checked against the per-plan product
   evaluations used by the interactive 30-plan response (block translation
   must not change any verdict);
5. whole-batch check times are compared: the production path must save at
   least 75% of the reference time (native/ref ratio <= 0.25).

The object-level spec reference (:func:`reference_check_specs`) is additionally
run on each order's recommended plan as a third, independent oracle.
"""

from __future__ import annotations

import datetime
import json
import os
import platform
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..native import native_version, native_batch
from ..reference import reference_check_flat, reference_check_specs
from ..samples import LayerSpec, PieceSpec
from .domain import REVIEW_ORDERS, OrderCase
from .packing import (
    NATIVE_THREADS,
    Plan,
    build_order_audit,
    derive_cut,
    generate_plans,
    slice_plan_ids,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
REPORT_PATH = PROJECT_ROOT / "reports" / "assistant_review.json"

PLAN_SPEED_LIMIT_S = 2.0
TIME_SAVING_LIMIT = 0.75          # >= 75% saved
RATIO_LIMIT = 1.0 - TIME_SAVING_LIMIT   # native / reference <= 0.25


@dataclass
class StyleReconcileRow:
    order_id: str
    style_id: str
    chosen_plan_id: str
    confirmed_sets: int
    chosen_gained_sets: int
    chosen_after_sets: int
    completion_pass: bool
    native_left: int
    reference_left: int
    native_right: int
    reference_right: int
    left_match: bool
    right_match: bool
    width_rows: list[dict] = field(default_factory=list)
    widths_match: bool = True
    id_map_match: bool = True
    spec_reference_match: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ReviewReport:
    passed: bool = True
    generated_at: str = ""
    orders_total: int = 20
    plans_per_order: int = 30
    total_plans: int = 600
    total_reconciled_batches: int = 0
    audit_batches: int = 0
    audit_total_layers: int = 0
    audit_total_pieces: int = 0
    audit_pair_checks: int = 0
    plan_generation_seconds: dict = field(default_factory=dict)
    plan_generation_max_seconds: float = 0.0
    plan_speed_pass: bool = False
    completion_rows: list[dict] = field(default_factory=list)
    all_orders_completable: bool = False
    reconciliation: dict = field(default_factory=dict)
    style_rows: list[dict] = field(default_factory=list)
    timing: dict = field(default_factory=dict)
    gates: dict = field(default_factory=dict)
    native_version: str = ""
    environment: dict = field(default_factory=dict)
    report_path: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _compare_id_maps(plan: Plan, native_ids, ref_ids) -> list[dict]:
    problems = []
    for li, strip in enumerate(plan.batch_strips):
        n = [int(i) for i in native_ids[li]]
        r = [int(i) for i in ref_ids[li]]
        if n != r:
            problems.append({
                "order_id": plan.order_id,
                "plan_id": plan.plan_id,
                "strip_id": strip.strip_id,
                "native_ids": n[:50],
                "reference_ids": r[:50],
            })
    return problems


def _strip_poly(strip):
    from .domain import strip_polygon
    return strip_polygon(strip)


def _spec_crosscheck(order: OrderCase, plan: Plan, local_native_ids) -> bool:
    """Third-way oracle over LayerSpec/PieceSpec objects on the locked plan."""
    layers = [
        LayerSpec(strip.strip_id, strip.origin,
                  [(x, y + plan.y_offsets[strip.strip_id])
                   for x, y in _strip_poly(strip)])
        for strip in plan.batch_strips
    ]
    pieces = [
        PieceSpec(p.item_id, list(p.board_poly), p.kind_id)
        for p in plan.placements
    ]
    ref_map = reference_check_specs(layers, pieces)
    native_map = {
        strip.strip_id: [plan.placements[i].item_id for i in local_native_ids[li]]
        for li, strip in enumerate(plan.batch_strips)
    }
    for lid, ids in native_map.items():
        if sorted(ids) != sorted(ref_map.get(lid, [])):
            return False
    return True


def run_review(
    verbose: bool = True,
    report_path: Path | str | None = REPORT_PATH,
    orders: list[OrderCase] | None = None,
    threads: int = NATIVE_THREADS,
    write: bool = True,
) -> ReviewReport:
    cases = list(orders or REVIEW_ORDERS)
    report = ReviewReport(
        generated_at=datetime.datetime.now().isoformat(timespec="seconds"),
        orders_total=len(cases),
        native_version=native_version(),
        environment={
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "platform": platform.system(),
            "native_threads": threads,
        },
    )

    # ---- 1) generate + native-evaluate 30 plans per order, time the spell -
    campaign: list[tuple[OrderCase, list[Plan], float]] = []
    gen_times: dict[str, float] = {}
    gen_max = 0.0
    for order in cases:
        t0 = time.perf_counter()
        plans = generate_plans(order, threads=threads)
        dt = time.perf_counter() - t0
        gen_times[order.order_id] = round(dt, 4)
        gen_max = max(gen_max, dt)
        campaign.append((order, plans, dt))
    report.plan_generation_seconds = gen_times
    report.plan_generation_max_seconds = round(gen_max, 4)
    report.plan_speed_pass = gen_max < PLAN_SPEED_LIMIT_S
    report.total_plans = len(cases) * 30

    # ---- 2) consolidate locked plans into per-order audit boards ----------
    audits = []
    for order, plans, _dt in campaign:
        audit = build_order_audit(order.order_id, plans)
        audits.append((order, plans, audit))
        report.audit_total_layers += audit.flat.n_layers()
        report.audit_total_pieces += audit.flat.n_pieces()
        report.audit_pair_checks += audit.flat.n_layers() * audit.flat.n_pieces()
    report.audit_batches = len(audits)
    report.total_reconciled_batches = report.total_plans

    # ---- 3) timed dual-engine run over the same locked audit boards ------
    t_n0 = time.perf_counter()
    audit_native: list = []
    for _order, _plans, audit in audits:
        _counts, ids = native_batch(audit.flat, threads=threads,
                                    collect_ids=True)
        audit_native.append(ids)
    native_seconds = time.perf_counter() - t_n0

    t_r0 = time.perf_counter()
    audit_reference: list = []
    for _order, _plans, audit in audits:
        _counts, ids = reference_check_flat(audit.flat, collect_ids=True)
        audit_reference.append(ids)
    reference_seconds = time.perf_counter() - t_r0

    ratio = native_seconds / reference_seconds if reference_seconds > 0 else 1.0
    saved_fraction = 1.0 - ratio
    time_saving_pass = saved_fraction >= TIME_SAVING_LIMIT

    # ---- 4) exact parity, plan by plan -----------------------------------
    id_mismatches: list[dict] = []
    aggregate_mismatches: list[dict] = []
    consolidation_mismatches: list[dict] = []
    spec_mismatch_orders: list[str] = []
    style_rows: list[StyleReconcileRow] = []
    completion_rows: list[dict] = []
    all_completable = True
    reconciled_plans = 0

    for (order, plans, audit), n_global, r_global in zip(
            audits, audit_native, audit_reference):
        for plan in plans:
            reconciled_plans += 1
            local_n = slice_plan_ids(audit, plan, n_global)
            local_r = slice_plan_ids(audit, plan, r_global)

            problems = _compare_id_maps(plan, local_n, local_r)
            if problems:
                id_mismatches.extend(problems[:2])

            nd = derive_cut(plan, local_n)
            rd = derive_cut(plan, local_r)
            if (nd.added_cut != rd.added_cut or nd.left_cut != rd.left_cut
                    or nd.right_cut != rd.right_cut
                    or nd.remaining_width != rd.remaining_width
                    or nd.roll_usage_mm != rd.roll_usage_mm):
                aggregate_mismatches.append({
                    "order_id": plan.order_id, "plan_id": plan.plan_id,
                    "native": {"left": nd.left_cut, "right": nd.right_cut,
                               "added": nd.added_cut,
                               "width": nd.remaining_width},
                    "reference": {"left": rd.left_cut, "right": rd.right_cut,
                                  "added": rd.added_cut,
                                  "width": rd.remaining_width},
                })

            # Consolidated-board native verdict must equal the per-plan
            # product evaluation (translation-only block consolidation).
            if (nd.added_cut != plan.added_cut
                    or nd.remaining_width != plan.remaining_width
                    or nd.left_cut != plan.left_cut
                    or nd.right_cut != plan.right_cut):
                consolidation_mismatches.append({
                    "order_id": plan.order_id, "plan_id": plan.plan_id,
                    "consolidated": {"left": nd.left_cut,
                                      "right": nd.right_cut,
                                      "added": nd.added_cut},
                    "per_plan": {"left": plan.left_cut,
                                 "right": plan.right_cut,
                                 "added": plan.added_cut},
                })

        # ---- per-order completion + per-style LR / width row --------------
        chosen = next(p for p in plans if p.strategy.recommended)
        top = min(plans, key=lambda p: p.rank)
        sp = chosen.set_preview
        completion_pass = (
            sp is not None and sp.gained_sets == order.confirmed_sets
            and sp.after_sets == order.confirmed_sets and sp.covered
        )
        all_completable = all_completable and completion_pass
        completion_rows.append({
            "order_id": order.order_id,
            "style_id": order.style_id,
            "style_name": order.style.name,
            "confirmed_sets": order.confirmed_sets,
            "chosen_plan_id": chosen.plan_id,
            "chosen_plan_name": chosen.strategy.name,
            "rank_top_plan_id": top.plan_id,
            "rank_top_gained_sets": (top.set_preview.gained_sets
                                     if top.set_preview else 0),
            "chosen_gained_sets": sp.gained_sets if sp else 0,
            "chosen_after_sets": sp.after_sets if sp else 0,
            "strict_rule": "BOM 全部件配齐；孤立左片不计套",
            "completion_pass": completion_pass,
            "chosen_roll_quota_mm": chosen.roll_quota_mm,
            "chosen_cut": f"{len(chosen.cut_placement_index)}/"
                          f"{len(chosen.placements)}",
        })

        cn = slice_plan_ids(audit, chosen, n_global)
        cr = slice_plan_ids(audit, chosen, r_global)
        nd = derive_cut(chosen, cn)
        rd = derive_cut(chosen, cr)
        width_rows = []
        widths_match = True
        for strip in chosen.batch_strips:
            nw = nd.remaining_width.get(strip.strip_id, strip.width)
            rw = rd.remaining_width.get(strip.strip_id, strip.width)
            match = nw == rw
            widths_match = widths_match and match
            width_rows.append({
                "strip_id": strip.strip_id,
                "origin": strip.origin,
                "nominal_width_mm": strip.width,
                "native_remaining_width_mm": nw,
                "reference_remaining_width_mm": rw,
                "match": match,
            })
        id_match = _compare_id_maps(chosen, cn, cr) == []
        spec_ok = _spec_crosscheck(order, chosen, cn)
        if not spec_ok:
            spec_mismatch_orders.append(order.order_id)
        style_rows.append(StyleReconcileRow(
            order_id=order.order_id,
            style_id=order.style_id,
            chosen_plan_id=chosen.plan_id,
            confirmed_sets=order.confirmed_sets,
            chosen_gained_sets=sp.gained_sets if sp else 0,
            chosen_after_sets=sp.after_sets if sp else 0,
            completion_pass=completion_pass,
            native_left=nd.left_cut, reference_left=rd.left_cut,
            native_right=nd.right_cut, reference_right=rd.right_cut,
            left_match=nd.left_cut == rd.left_cut,
            right_match=nd.right_cut == rd.right_cut,
            width_rows=width_rows,
            widths_match=widths_match,
            id_map_match=id_match,
            spec_reference_match=spec_ok,
        ).to_dict())

    parity_pass = (
        reconciled_plans == report.total_plans
        and not id_mismatches and not aggregate_mismatches
        and not consolidation_mismatches and not spec_mismatch_orders
    )
    report.completion_rows = completion_rows
    report.all_orders_completable = all_completable
    report.style_rows = style_rows
    report.reconciliation = {
        "plans_reconciled": reconciled_plans,
        "audit_boards": report.audit_batches,
        "checker": "reference_check_flat (piece-by-piece, layer-by-layer "
                   "exact outline-edge predicates) on the same locked "
                   "consolidated audit boards; reference_check_specs on "
                   "each recommended plan",
        "id_map_mismatch_count": len(id_mismatches),
        "id_map_mismatches": id_mismatches[:20],
        "aggregate_mismatch_count": len(aggregate_mismatches),
        "aggregate_mismatches": aggregate_mismatches[:20],
        "consolidation_mismatch_count": len(consolidation_mismatches),
        "consolidation_mismatches": consolidation_mismatches[:20],
        "spec_reference_mismatch_orders": spec_mismatch_orders,
        "per_style_rows": style_rows,
        "exact_match": parity_pass,
    }
    report.timing = {
        "native_check_seconds": round(native_seconds, 4),
        "reference_check_seconds": round(reference_seconds, 4),
        "ratio_native_over_reference": round(ratio, 4),
        "saved_fraction": round(saved_fraction, 4),
        "required_saved_fraction": TIME_SAVING_LIMIT,
        "ratio_limit": RATIO_LIMIT,
        "time_saving_pass": time_saving_pass,
        "audit_pair_checks": report.audit_pair_checks,
        "plan_generation_limit_seconds": PLAN_SPEED_LIMIT_S,
        "plan_generation_max_seconds": report.plan_generation_max_seconds,
        "plan_speed_pass": report.plan_speed_pass,
    }
    gates = {
        "twenty_orders_completable": all_completable,
        "reconciliation_exact": parity_pass,
        "computation_saving_75pct": time_saving_pass,
        "plans_30_within_2s_quadcore": report.plan_speed_pass,
        "plan_count_per_order": 30,
        "orders_reviewed": len(cases),
    }
    report.gates = gates
    report.passed = all(gates.values())

    if write and report_path is not None:
        path = Path(report_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report.to_dict(), indent=2,
                                   ensure_ascii=False, default=str))
        report.report_path = str(path)

    if verbose:
        _print_summary(report)
    return report


def _print_summary(report: ReviewReport) -> None:
    t = report.timing
    print("== 铺布调整助手 · 20 单复核 ==")
    print(f"订单 {report.orders_total} 份，每单 {report.plans_per_order} 方案，"
          f"对账方案 {report.total_plans}，合并对账板 {report.audit_batches} "
          f"（{report.audit_total_layers} 层 × {report.audit_total_pieces} 件，"
          f"{report.audit_pair_checks:,} 对）")
    print(f"30 方案生成最慢单: {report.plan_generation_max_seconds:.3f}s "
          f"(限 {PLAN_SPEED_LIMIT_S}s, {report.environment.get('native_threads')} 线程) "
          f"-> {'PASS' if report.plan_speed_pass else 'FAIL'}")
    done = sum(1 for r in report.completion_rows if r["completion_pass"])
    print(f"确认可补齐订单: {done}/{report.orders_total} "
          f"-> {'PASS' if report.all_orders_completable else 'FAIL'}")
    rec = report.reconciliation
    print(f"对账严格一致: id 差异 {rec['id_map_mismatch_count']}, "
          f"聚合差异 {rec['aggregate_mismatch_count']}, "
          f"合并板一致性差异 {rec['consolidation_mismatch_count']}, "
          f"spec 参照差异订单 {len(rec['spec_reference_mismatch_orders'])} "
          f"-> {'PASS' if rec['exact_match'] else 'FAIL'}")
    print(f"整批计时: native {t['native_check_seconds']:.3f}s vs "
          f"参照版 {t['reference_check_seconds']:.3f}s, "
          f"ratio={t['ratio_native_over_reference']:.4f}, "
          f"省时 {t['saved_fraction'] * 100:.1f}% "
          f"(要求 ≥ {TIME_SAVING_LIMIT * 100:.0f}%) "
          f"-> {'PASS' if t['time_saving_pass'] else 'FAIL'}")
    for row in report.style_rows:
        wm = "✓" if row["widths_match"] and row["left_match"] and row["right_match"] else "✗"
        print(f"  {row['order_id']} {row['style_id']} {row['chosen_plan_id']} "
              f"成套+{row['chosen_gained_sets']} "
              f"L {row['native_left']}={row['reference_left']} "
              f"R {row['native_right']}={row['reference_right']} "
              f"余宽对账 {wm}")
    print("ASSISTANT REVIEW " + ("PASSED" if report.passed else "FAILED"))
    if report.report_path:
        print(f"[assistant-review] report -> {report.report_path}")
