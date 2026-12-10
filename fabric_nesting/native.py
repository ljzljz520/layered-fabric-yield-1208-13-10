"""ctypes binding to the native C++17 batch census engine.

The shared library is built from ``native/nls_core.cpp`` by
:func:`build_native` (also invoked automatically on first use if the library
is missing).  All hot data stays in compact ``array('i')`` buffers and is
passed to C without copying.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from pathlib import Path

from .flat import FlatBatch, buffer_address

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parent
SOURCE_PATH = PACKAGE_DIR / "native" / "nls_core.cpp"
BUILD_DIR = PROJECT_ROOT / "build"
DEFAULT_LIB_PATH = BUILD_DIR / "libnls.so"

_lib: ctypes.CDLL | None = None


def library_candidates() -> list[Path]:
    candidates: list[Path] = []
    env_path = os.environ.get("FABRIC_NESTING_LIB")
    if env_path:
        candidates.append(Path(env_path))
    candidates.append(DEFAULT_LIB_PATH)
    candidates.append(PACKAGE_DIR / "native" / "libnls.so")
    return candidates


def find_library() -> Path | None:
    for path in library_candidates():
        if path.exists():
            return path
    return None


def build_native(verbose: bool = True) -> Path:
    """Compile the native engine with g++ -O3. Returns the library path."""
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    cmd = [
        "g++",
        "-O3",
        "-std=c++17",
        "-shared",
        "-fPIC",
        "-pthread",
        str(SOURCE_PATH),
        "-o",
        str(DEFAULT_LIB_PATH),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        if verbose:
            sys.stderr.write(proc.stdout)
            sys.stderr.write(proc.stderr)
        raise RuntimeError(
            f"native build failed ({cmd[0]}); is g++ installed?\n{proc.stderr}"
        )
    if verbose:
        print(f"[native] built {DEFAULT_LIB_PATH}")
    return DEFAULT_LIB_PATH


def ensure_native_lib() -> Path:
    path = find_library()
    if path is not None:
        return path
    return build_native()


def get_lib() -> ctypes.CDLL:
    global _lib
    if _lib is None:
        path = ensure_native_lib()
        lib = ctypes.CDLL(str(path))
        lib.nls_batch_check.argtypes = [
            ctypes.c_void_p,  # layer_xy
            ctypes.c_void_p,  # layer_off
            ctypes.c_int,     # n_layers
            ctypes.c_void_p,  # piece_xy
            ctypes.c_void_p,  # piece_off
            ctypes.c_int,     # n_pieces
            ctypes.c_void_p,  # piece_bbox
            ctypes.POINTER(ctypes.c_int64),  # out_counts
            ctypes.POINTER(ctypes.c_int32),  # out_ids
            ctypes.c_int,     # ids_stride
            ctypes.c_int,     # n_threads
        ]
        lib.nls_batch_check.restype = ctypes.c_int
        lib.nls_version.argtypes = []
        lib.nls_version.restype = ctypes.c_char_p
        _lib = lib
    return _lib


def native_version() -> str:
    return get_lib().nls_version().decode("utf-8")


def _ptr(arr) -> ctypes.c_void_p:
    return ctypes.c_void_p(buffer_address(arr))


def native_batch(
    flat: FlatBatch,
    threads: int = 4,
    collect_ids: bool = False,
) -> tuple[list[int], list[list[int]] | None]:
    """Run the native batch check.

    In count mode (``collect_ids=False``) returns ``(counts, None)``.
    In id mode returns ``(counts, per_layer_piece_indices)`` where each inner
    list is ascending piece index.
    """
    lib = get_lib()
    n_layers = flat.n_layers()
    n_pieces = flat.n_pieces()

    counts_arr = (ctypes.c_int64 * n_layers)()
    ids_arr = None
    if collect_ids:
        ids_arr = (ctypes.c_int32 * (n_layers * n_pieces))()

    rc = lib.nls_batch_check(
        _ptr(flat.layer_xy),
        _ptr(flat.layer_off),
        n_layers,
        _ptr(flat.piece_xy),
        _ptr(flat.piece_off),
        n_pieces,
        _ptr(flat.piece_bbox),
        counts_arr,
        ids_arr,
        n_pieces if ids_arr is not None else 0,
        threads,
    )
    if rc != 0:
        raise RuntimeError(f"nls_batch_check failed with code {rc}")

    counts = [int(counts_arr[i]) for i in range(n_layers)]
    if ids_arr is None:
        return counts, None

    per_layer: list[list[int]] = []
    for li in range(n_layers):
        base = li * n_pieces
        per_layer.append(
            [int(ids_arr[base + p]) for p in range(counts[li])]
        )
    return counts, per_layer
