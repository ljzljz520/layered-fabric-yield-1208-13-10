"""Multi-layer fabric spreading / nesting contour census tool.

The native C++17 batch engine (``fabric_nesting.native``) is the production
path; ``fabric_nesting.reference`` is the independent pure-Python
piece-by-piece layer-by-layer control checker; ``fabric_nesting.samples``
holds the deliberately complex sample roll with its hand-counted ledger.
"""

from .native import native_batch, native_version, ensure_native_lib
from .reference import reference_check_specs, reference_check_flat
from .samples import crafted_sample
from .workload import build_benchmark_flat

__version__ = "1.0.0"

__all__ = [
    "native_batch",
    "native_version",
    "ensure_native_lib",
    "reference_check_specs",
    "reference_check_flat",
    "crafted_sample",
    "build_benchmark_flat",
    "__version__",
]
