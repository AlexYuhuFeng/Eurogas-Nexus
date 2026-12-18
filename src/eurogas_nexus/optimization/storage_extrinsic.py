"""Moved to Eurogas Quant as ``eurogas_quant.optimization.storage_extrinsic`` (issue #236).

An alias: importing this module gives the Eurogas Quant module itself, so every name, private
helper and monkeypatch acts on the one module. The imports are rewritten and this file removed
in step Q4.
"""

import sys

from eurogas_quant.optimization import storage_extrinsic as _moved

sys.modules[__name__] = _moved
