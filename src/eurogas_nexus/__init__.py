"""Eurogas Nexus backend package."""

# Before any module of the package imports NumPy: BLAS and OpenMP read their thread limits once,
# when they load. One setting (EUROGAS_NEXUS_NUMERIC_THREADS, default 1) sets them all; a limit
# the operator set explicitly is kept. See eurogas_quant.core.numeric_threads.
from eurogas_quant.core.numeric_threads import apply_numeric_thread_limits as _apply_thread_limits

_apply_thread_limits()

__version__ = "0.1.0"

__all__ = ["__version__"]
