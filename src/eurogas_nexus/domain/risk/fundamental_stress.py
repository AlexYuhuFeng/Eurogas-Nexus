"""Moved to Eurogas Quant as ``eurogas_quant.risk.fundamental_stress`` (issue #236).

An alias: importing this module gives the Eurogas Quant module itself, so every name, private
helper and monkeypatch acts on the one module. The imports are rewritten and this file removed
in step Q4.
"""

import sys

from eurogas_quant.risk import fundamental_stress as _moved

sys.modules[__name__] = _moved
