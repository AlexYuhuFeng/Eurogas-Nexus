"""Moved to Eurogas Quant as ``eurogas_quant.fundamentals.itp_reconciliation`` (issue #236).

An alias: importing this module gives the Eurogas Quant module itself, so every name, private
helper and monkeypatch acts on the one module. The imports are rewritten and this file removed
in step Q4.
"""

import sys

from eurogas_quant.fundamentals import itp_reconciliation as _moved

sys.modules[__name__] = _moved
