"""Moved to Eurogas Quant as ``eurogas_quant.optimization`` (issue #236).

The package stays so that each of its modules resolves to its alias (one module object, shared
with Eurogas Quant); its own names are Eurogas Quant's. Removed in step Q4.
"""

from eurogas_quant.optimization import *  # noqa: F403
from eurogas_quant.optimization import __all__  # noqa: F401
