"""Performance and memory gates for the native batch census.

Workload: 128 layers x 600000 pieces (76.8M contour inclusion pairs),
native engine pinned to 4 worker threads ("四核清点").

Measurements:

* Native time is measured inside a fresh worker subprocess around the single
  ``nls_batch_check`` call (library already loaded, input arrays built).
  Three fresh-process runs are reported; the gate uses the worst run and the
  headline is the median.
* The pure-Python control checker runs the identical workload in this
  process; the gate requires ``native_median < 0.30 * python_reference``.
* Memory is read from /proc/self/status (VmHWM peak RSS) in the native
  worker; the gate is peak added footprint <= 190 MiB.
* Native per-layer counts must equal the Python reference counts exactly.
"""

from __future__ import annotations

import json
import os
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .native import ensure_native_lib, native_batch, native_version, get_lib
from .reference import reference_check_flat_counts
from .workload import (
    BENCH_PIECES,
    BENCH_SEED,
    BENCH_LAYERS,
    build_benchmark_flat,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REPORT_PATH = PROJECT_ROOT / "reports" / "benchmark_report.json"

NATIVE_TIME_LIMIT_S = 1.5
RATIO_LIMIT = 0.30
MEMORY_LIMIT_MIB = 190.0
NATIVE_THREADS = 4


def _proc_status_kb() -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if ":" not in line:
                continue
            key, val = line.split(":", 1)
            if key in ("VmRSS", "VmHWM", "VmPeak", "VmSize"):
                out[key] = int(val.strip().split()[0])
    except FileNotFoundError:
        pass
    return out


def native_worker_main(out_path: str, threads: int = NATIVE_THREADS) -> int:
    """Entry point for ``python -m fabric_nesting.cli native-worker``."""
    ensure_native_lib()
    entry_status = _proc_status_kb()
    t_start = time.perf_counter()

    flat = build_benchmark_flat(seed=BENCH_SEED)

    # Touch the loaded library / ABI once outside the measured region.
    get_lib().nls_version()

    t0 = time.perf_counter()
    counts, _ = native_batch(flat, threads=threads, collect_ids=False)
    t1 = time.perf_counter()

    status = _proc_status_kb()
    ru = resource.getrusage(resource.RUSAGE_SELF)
    result = {
        "kind": "native",
        "seconds": t1 - t0,
        "native_seconds": t1 - t0,
        "threads": threads,
        "counts": [int(c) for c in counts],
        "vm_rss_kb": status.get("VmRSS"),
        "vm_hwm_kb": status.get("VmHWM"),
        "vm_peak_kb": status.get("VmPeak"),
        "rss_entry_kb": entry_status.get("VmRSS"),
        "ru_maxrss_kb": ru.ru_maxrss,
        "native_version": native_version(),
        "build_flat_plus_call_seconds": time.perf_counter() - t_start,
        "pid": os.getpid(),
    }
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result))
    return 0


def reference_worker_main(out_path: str) -> int:
    """Entry point for the pure-Python control checker on the full workload."""
    entry_status = _proc_status_kb()
    t_start = time.perf_counter()
    flat = build_benchmark_flat(seed=BENCH_SEED)

    t0 = time.perf_counter()
    counts = reference_check_flat_counts(flat)
    t1 = time.perf_counter()

    status = _proc_status_kb()
    ru = resource.getrusage(resource.RUSAGE_SELF)
    result = {
        "kind": "python-reference",
        "seconds": t1 - t0,
        "reference_seconds": t1 - t0,
        "counts": [int(c) for c in counts],
        "vm_hwm_kb": status.get("VmHWM"),
        "rss_entry_kb": entry_status.get("VmRSS"),
        "ru_maxrss_kb": ru.ru_maxrss,
        "build_flat_plus_check_seconds": time.perf_counter() - t_start,
        "pid": os.getpid(),
    }
    Path(out_path).write_text(json.dumps(result))
    return 0


def _run_worker(kind: str, extra_args: list[str], timeout: int) -> dict:
    fd, tmp = tempfile.mkstemp(prefix=f"nls_{kind}_", suffix=".json")
    os.close(fd)
    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "fabric_nesting.cli",
                f"{kind}-worker",
                "--out",
                tmp,
                *extra_args,
            ],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"{kind} worker failed rc={proc.returncode}\n"
                f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
            )
        return json.loads(Path(tmp).read_text())
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _run_native_worker(threads: int) -> dict:
    return _run_worker("native", ["--threads", str(threads)], timeout=300)


def _run_reference_worker() -> dict:
    return _run_worker("ref", [], timeout=900)


def run_benchmark(
    native_runs: int = 3,
    report_path: Path | str = REPORT_PATH,
    verbose: bool = True,
) -> dict:
    ensure_native_lib()
    report_path = Path(report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)

    def log(msg: str) -> None:
        if verbose:
            print(msg, flush=True)

    log(f"[bench] workload: {BENCH_LAYERS} layers x {BENCH_PIECES} pieces "
        f"= {BENCH_LAYERS * BENCH_PIECES:,} pair checks; seed={BENCH_SEED}")

    # ---- native runs in fresh worker processes (measured first, while the
    #      machine is idle apart from this orchestrator) ------------------
    worker_results = []
    for i in range(native_runs):
        log(f"[bench] native worker run {i + 1}/{native_runs} "
            f"({NATIVE_THREADS} threads) ...")
        wr = _run_native_worker(NATIVE_THREADS)
        worker_results.append(wr)
        log(f"          native call {wr['native_seconds'] * 1000:.1f} ms, "
            f"peak RSS {wr.get('vm_hwm_kb', 0) / 1024:.1f} MiB")

    # ---- pure-Python control in its own process (identical workload) -----
    log("[bench] running pure-Python reference worker (single thread) ...")
    ref_worker = _run_reference_worker()
    ref_seconds = ref_worker["reference_seconds"]
    ref_counts = ref_worker["counts"]
    ref_hwm_mib = (ref_worker.get("vm_hwm_kb") or 0) / 1024.0
    log(f"[bench] python reference: {ref_seconds:.3f}s "
        f"(total contained {sum(ref_counts):,}, peak RSS {ref_hwm_mib:.1f} MiB)")

    native_times = [w["native_seconds"] for w in worker_results]
    native_median = statistics.median(native_times)
    native_min = min(native_times)
    native_max = max(native_times)

    # ---- parity of the big workload --------------------------------------
    parity_ok = all(w["counts"] == ref_counts for w in worker_results)
    if not parity_ok:
        for w in worker_results:
            diffs = [
                (i, a, b)
                for i, (a, b) in enumerate(zip(w["counts"], ref_counts))
                if a != b
            ]
            log(f"[bench] COUNT MISMATCH worker pid={w['pid']} "
                f"first diffs: {diffs[:5]}")

    # ---- memory -----------------------------------------------------------
    hwm_kb = max(w.get("vm_hwm_kb") or 0 for w in worker_results)
    entry_kb = max(w.get("rss_entry_kb") or 0 for w in worker_results)
    peak_mib = hwm_kb / 1024.0
    added_mib = max(0.0, (hwm_kb - entry_kb) / 1024.0)

    # ---- gates ------------------------------------------------------------
    time_gate = native_max < NATIVE_TIME_LIMIT_S
    ratio = native_median / ref_seconds
    ratio_gate = ratio < RATIO_LIMIT
    mem_gate = peak_mib <= MEMORY_LIMIT_MIB and added_mib <= MEMORY_LIMIT_MIB
    passed = time_gate and ratio_gate and mem_gate and parity_ok

    report = {
        "passed": passed,
        "workload": {
            "layers": BENCH_LAYERS,
            "pieces": BENCH_PIECES,
            "pair_checks": BENCH_LAYERS * BENCH_PIECES,
            "seed": BENCH_SEED,
            "native_threads": NATIVE_THREADS,
        },
        "gates": {
            "native_max_seconds_limit": NATIVE_TIME_LIMIT_S,
            "native_max_seconds": native_max,
            "time_pass": time_gate,
            "ratio_limit": RATIO_LIMIT,
            "ratio_native_median_over_reference": ratio,
            "ratio_pass": ratio_gate,
            "memory_limit_mib": MEMORY_LIMIT_MIB,
            "native_peak_rss_mib": peak_mib,
            "native_added_vs_entry_mib": added_mib,
            "memory_pass": mem_gate,
            "count_parity_pass": parity_ok,
        },
        "timing": {
            "python_reference_seconds": ref_seconds,
            "native_runs_seconds": native_times,
            "native_median_seconds": native_median,
            "native_min_seconds": native_min,
            "native_max_seconds": native_max,
        },
        "memory": {
            "native_worker_peak_rss_mib_per_run": [
                round((w.get("vm_hwm_kb") or 0) / 1024.0, 2)
                for w in worker_results
            ],
            "native_worker_added_mib_per_run": [
                round(
                    max(0.0, (w.get("vm_hwm_kb") or 0) -
                        (w.get("rss_entry_kb") or 0)) / 1024.0, 2
                )
                for w in worker_results
            ],
            "python_reference_worker_peak_rss_mib": round(ref_hwm_mib, 2),
        },
        "counts_python_reference": ref_counts,
        "native_version": worker_results[0].get("native_version"),
        "environment": {
            "python": sys.version.split()[0],
            "cpu_count": os.cpu_count(),
            "platform": sys.platform,
        },
    }
    report_path.write_text(json.dumps(report, indent=2))

    if verbose:
        log("")
        log("== benchmark gates ==")
        log(f"native median/max : {native_median * 1000:.1f} / "
            f"{native_max * 1000:.1f} ms  (limit {NATIVE_TIME_LIMIT_S * 1000:.0f} ms) "
            f"-> {'PASS' if time_gate else 'FAIL'}")
        log(f"python reference  : {ref_seconds:.3f} s")
        log(f"ratio native/ref  : {ratio:.4f}  (limit < {RATIO_LIMIT:.2f}) "
            f"-> {'PASS' if ratio_gate else 'FAIL'}")
        log(f"native peak RSS   : {peak_mib:.1f} MiB, added vs entry "
            f"{added_mib:.1f} MiB (limit {MEMORY_LIMIT_MIB:.0f} MiB) "
            f"-> {'PASS' if mem_gate else 'FAIL'}")
        log(f"count parity      : {'PASS' if parity_ok else 'FAIL'} "
            f"(128 per-layer counts identical)")
        log(f"report written    : {report_path}")
        log("BENCH " + ("PASSED" if passed else "FAILED"))
    return report
