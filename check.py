"""Convenience entry point: verify + unit tests + assistant review + bench."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def run(cmd: list[str]) -> int:
    print(f"\n$ {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd, cwd=str(ROOT))
    return proc.returncode


if __name__ == "__main__":
    rc = run([sys.executable, "-m", "fabric_nesting.cli", "verify"])
    if rc == 0:
        rc = run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"])
    if rc == 0:
        rc = run([sys.executable, "-m", "fabric_nesting.cli",
                  "assistant-review", "--threads", "4"])
    if rc == 0:
        rc = run([sys.executable, "-m", "fabric_nesting.cli", "bench"])
    sys.exit(rc)
