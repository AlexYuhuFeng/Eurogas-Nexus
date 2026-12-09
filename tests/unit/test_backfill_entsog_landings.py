"""Regression tests for scripts/ops/backfill_entsog_landings.py window compliance."""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path

from eurogas_nexus.ingestion.entsog_transport import validate_entsog_window

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ops" / "backfill_entsog_landings.py"


def _load():
    spec = importlib.util.spec_from_file_location("backfill_entsog_landings", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_every_planned_window_passes_validate_entsog_window() -> None:
    mod = _load()
    for today in (date(2026, 12, 8), date(2026, 10, 2), date(2026, 3, 1)):
        windows = mod.quarter_windows(5, today)
        assert windows
        for w in windows:
            # Must never raise EntsogWindowError (0 < (last - first).days <= 31).
            validated = validate_entsog_window(w.first.isoformat(), w.last.isoformat())
            assert validated == {"from": w.first.isoformat(), "to": w.last.isoformat()}


def test_split_valid_entsog_windows_chunks_long_and_single_day_windows() -> None:
    mod = _load()
    long_win = mod.Window(date(2026, 1, 1), date(2026, 3, 31))
    chunks = mod.split_valid_entsog_windows(long_win)
    assert len(chunks) == 3
    for w in chunks:
        validate_entsog_window(w.first.isoformat(), w.last.isoformat())

    one_day = mod.Window(date(2026, 10, 1), date(2026, 10, 1))
    one_chunks = mod.split_valid_entsog_windows(one_day)
    assert len(one_chunks) == 1
    validate_entsog_window(one_chunks[0].first.isoformat(), one_chunks[0].last.isoformat())
