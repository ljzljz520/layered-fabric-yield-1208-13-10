"""Command line entry point for the multi-layer fabric nesting census tool.

Usage:
    python -m fabric_nesting.cli build
    python -m fabric_nesting.cli verify
    python -m fabric_nesting.cli bench [--runs 3]
    python -m fabric_nesting.cli all
    python -m fabric_nesting.cli assistant-review [--threads 4]
    python -m fabric_nesting.cli assistant-plan ORD-2026-001
    python -m fabric_nesting.cli assistant-serve [--host 127.0.0.1] [--port 8765]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .native import build_native, native_version

REPORTS_DIR = Path(__file__).resolve().parent.parent / "reports"


def _cmd_build(_args: argparse.Namespace) -> int:
    path = build_native(verbose=True)
    print(f"native engine ready: {path} ({native_version()})")
    return 0


def _cmd_verify(_args: argparse.Namespace) -> int:
    from .verify import run_verification

    report = run_verification(verbose=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (REPORTS_DIR / "verification_report.json").write_text(
        json.dumps(report.to_dict(), indent=2, default=str)
    )
    print(f"[verify] report -> {REPORTS_DIR / 'verification_report.json'}")
    return 0 if report.passed else 1


def _cmd_sample(args: argparse.Namespace) -> int:
    """Run the native engine on the prepared sample roll and print the exact
    per-layer cuttable piece ids (the tool's own production answer)."""
    from .flat import flat_from_specs
    from .native import native_batch
    from .samples import crafted_sample

    layers, pieces, _manual = crafted_sample()
    flat = flat_from_specs(layers, pieces)
    counts, ids = native_batch(flat, threads=args.threads, collect_ids=True)

    result = {}
    print("== native batch result on prepared sample roll ==")
    for li, layer in enumerate(layers):
        piece_ids = [pieces[i].piece_id for i in ids[li]]
        result[layer.layer_id] = {
            "role": layer.role,
            "cut_count": counts[li],
            "cuttable_piece_ids": piece_ids,
        }
        print(f"{layer.layer_id:16s} {layer.role:22s} "
              f"cut={counts[li]:2d}  {', '.join(piece_ids)}")

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out = REPORTS_DIR / "sample_native_result.json"
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(f"[sample] native result -> {out}")
    return 0


def _cmd_bench(args: argparse.Namespace) -> int:
    from .benchmark import run_benchmark

    kwargs = {"native_runs": args.runs, "verbose": True}
    if getattr(args, "report", None):
        kwargs["report_path"] = args.report
    report = run_benchmark(**kwargs)
    return 0 if report["passed"] else 1


def _cmd_all(args: argparse.Namespace) -> int:
    rc = _cmd_verify(argparse.Namespace())
    if rc != 0:
        return rc
    return _cmd_bench(args)


def _cmd_assistant_review(args: argparse.Namespace) -> int:
    from .assistant.reconcile import run_review

    report = run_review(
        verbose=True,
        report_path=args.report or (REPORTS_DIR / "assistant_review.json"),
        threads=args.threads,
    )
    return 0 if report.passed else 1


def _cmd_assistant_plan(args: argparse.Namespace) -> int:
    from .assistant.domain import REVIEW_ORDERS
    from .assistant.packing import plan_generation_seconds

    order = next((o for o in REVIEW_ORDERS if o.order_id == args.order_id),
                 None)
    if order is None:
        print(f"unknown order {args.order_id}; "
              f"choices: {', '.join(o.order_id for o in REVIEW_ORDERS)}")
        return 2
    plans, seconds = plan_generation_seconds(order, threads=args.threads)
    ranked = sorted(plans, key=lambda p: p.rank)
    print(f"== 补铺试排 {order.order_id} ({order.style.name}, "
          f"确认补齐 {order.confirmed_sets} 套) ==")
    print(f"generated {len(plans)} plans in {seconds * 1000:.1f} ms "
          f"({args.threads} threads)")
    print(f"{'rank':>4s} {'plan':9s} {'sets+':>5s} {'L':>3s} {'R':>3s} "
          f"{'cut':>7s} {'roll_mm':>8s}  name")
    for p in ranked:
        sp = p.set_preview
        print(f"{p.rank:4d} {p.plan_id:9s} {sp.gained_sets:5d} "
              f"{p.left_cut:3d} {p.right_cut:3d} "
              f"{len(p.cut_placement_index)}/{len(p.placements):<3d} "
              f"{p.roll_quota_mm:8d}  {p.strategy.name}")
    return 0


def _cmd_assistant_serve(args: argparse.Namespace) -> int:
    from .assistant.server import serve

    serve(host=args.host, port=args.port)
    return 0


def _cmd_native_worker(args: argparse.Namespace) -> int:
    from .benchmark import native_worker_main

    return native_worker_main(args.out, threads=args.threads)


def _cmd_ref_worker(args: argparse.Namespace) -> int:
    from .benchmark import reference_worker_main

    return reference_worker_main(args.out)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fabric_nesting",
        description="Multi-layer fabric spreading / contour containment census.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("build", help="compile the native C++17 engine")

    sub.add_parser("verify", help="three-way correctness verification")

    p_sample = sub.add_parser(
        "sample", help="run the native engine on the crafted sample roll"
    )
    p_sample.add_argument("--threads", type=int, default=4)

    p_bench = sub.add_parser("bench", help="run 128x600k performance/memory gates")
    p_bench.add_argument("--runs", type=int, default=3,
                        help="fresh native worker runs (default 3)")
    p_bench.add_argument("--report", default=None, help="JSON report path")

    p_all = sub.add_parser("all", help="verify then benchmark")
    p_all.add_argument("--runs", type=int, default=3)
    p_all.add_argument("--report", default=None)

    p_ar = sub.add_parser(
        "assistant-review",
        help="20-order re-lay assistant reconciliation + speed gates")
    p_ar.add_argument("--threads", type=int, default=4)
    p_ar.add_argument("--report", default=None, help="JSON report path")
    p_ar.set_defaults(func=_cmd_assistant_review)

    p_ap = sub.add_parser(
        "assistant-plan",
        help="generate and rank the 30 trial plans for one review order")
    p_ap.add_argument("order_id", help="e.g. ORD-2026-001")
    p_ap.add_argument("--threads", type=int, default=4)
    p_ap.set_defaults(func=_cmd_assistant_plan)

    p_as = sub.add_parser(
        "assistant-serve",
        help="serve the re-lay assistant web UI and HTTP API")
    p_as.add_argument("--host", default="127.0.0.1")
    p_as.add_argument("--port", type=int, default=8765)
    p_as.set_defaults(func=_cmd_assistant_serve)

    p_worker = sub.add_parser("native-worker", help=argparse.SUPPRESS)
    p_worker.add_argument("--out", required=True)
    p_worker.add_argument("--threads", type=int, default=4)

    p_ref_worker = sub.add_parser("ref-worker", help=argparse.SUPPRESS)
    p_ref_worker.add_argument("--out", required=True)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "build":
        return _cmd_build(args)
    if args.command == "verify":
        return _cmd_verify(args)
    if args.command == "sample":
        return _cmd_sample(args)
    if args.command == "bench":
        return _cmd_bench(args)
    if args.command == "all":
        return _cmd_all(args)
    if args.command == "assistant-review":
        return _cmd_assistant_review(args)
    if args.command == "assistant-plan":
        return _cmd_assistant_plan(args)
    if args.command == "assistant-serve":
        return _cmd_assistant_serve(args)
    if args.command == "native-worker":
        return _cmd_native_worker(args)
    if args.command == "ref-worker":
        return _cmd_ref_worker(args)
    parser.error(f"unknown command {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
