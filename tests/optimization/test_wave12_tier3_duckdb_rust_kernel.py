"""Wave 12 (Tier 3) tests: Embedded DuckDB OLAP & Rust cdylib Compute Kernel parity."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from eurogas_nexus.application.research.duckdb_olap import (
    DailyClosePoint,
    DuckDbMarketOlap,
)
from eurogas_quant.compute_kernel import (
    boil_off_delivered_fast,
    ewma_scale_matrix_fast,
    tail_risk_fast,
)
from tests.support.rust_kernel import active_kernel_backend


def test_duckdb_olap_multi_year_spreads_seasonal_quantiles_corr_and_parquet(
    tmp_path: Path,
) -> None:
    rng = np.random.default_rng(42)
    start = date(2023, 1, 2)
    points: list[DailyClosePoint] = []

    ttf = 36.0
    the = 37.2
    nbp = 35.1
    for i in range(750):
        day = start + timedelta(days=i)
        shock = float(rng.normal(0.0, 0.9))
        ttf = max(10.0, ttf + shock)
        the = max(10.0, ttf + 1.25 + float(rng.normal(0.0, 0.35)))
        nbp = max(10.0, ttf - 0.90 + float(rng.normal(0.0, 0.70)))
        points.append(DailyClosePoint(day, "TTF", "M1", ttf, "ICE_ENDEX"))
        points.append(DailyClosePoint(day, "THE", "M1", the, "EEX"))
        points.append(DailyClosePoint(day, "NBP", "M1", nbp, "ICE_UK"))
        # Seasonal tenors at TTF: Winter trades ~5.5 EUR/MWh over Summer.
        points.append(DailyClosePoint(day, "TTF", "WIN", ttf + 5.5 + float(rng.normal(0.0, 0.4))))
        points.append(DailyClosePoint(day, "TTF", "SUM", ttf + float(rng.normal(0.0, 0.2))))

    with DuckDbMarketOlap() as olap:
        loaded = olap.load_daily_closes(points)
        assert loaded == len(points)

        summary = olap.cross_hub_spread_summary("THE", "TTF", "M1")
        assert summary.observations == 750
        assert summary.mean_eur_mwh is not None
        assert summary.mean_eur_mwh == pytest.approx(1.25, abs=0.15)
        assert summary.p05_eur_mwh is not None and summary.p95_eur_mwh is not None
        assert summary.p05_eur_mwh < summary.median_eur_mwh < summary.p95_eur_mwh
        assert summary.price_correlation is not None and summary.price_correlation > 0.95
        assert summary.z_score is not None
        assert summary.percentile_rank_pct is not None
        assert 0.0 <= summary.percentile_rank_pct <= 100.0
        assert summary.query_ms < 250.0

        seasonal = olap.seasonal_spread_quantiles("TTF", "WIN", "SUM")
        assert seasonal.observations == 750
        assert seasonal.mean_eur_mwh == pytest.approx(5.5, abs=0.2)

        corr = olap.rolling_correlation_matrix(["TTF", "THE", "NBP"], "M1", lookback_days=180)
        assert corr.hubs == ("TTF", "THE", "NBP")
        assert corr.matrix[0][0] == 1.0
        assert corr.matrix[0][1] is not None and corr.matrix[0][1] > 0.85
        assert corr.matrix[0][1] == pytest.approx(corr.matrix[1][0], abs=1e-9)

        # Round-trip Parquet export & reload into a fresh in-memory DuckDB engine.
        parquet_file = olap.export_parquet(tmp_path / "daily_closes.parquet")
        assert parquet_file.exists() and parquet_file.stat().st_size > 0

    with DuckDbMarketOlap() as olap2:
        reloaded = olap2.load_parquet(parquet_file)
        assert reloaded == len(points)
        summary2 = olap2.cross_hub_spread_summary("THE", "TTF", "M1")
        assert summary2.observations == 750
        assert summary2.mean_eur_mwh == pytest.approx(summary.mean_eur_mwh, rel=1e-9)


def test_rust_compute_kernel_bit_parity_with_numpy_fallback() -> None:
    # Without a built library both sides below are NumPy. The CI job that builds the crate sets
    # EUROGAS_EXPECT_RUST_KERNEL=1, and then this fails unless the Rust library is loaded.
    # More parity cases, shaped as the engines call them: test_rust_compute_kernel_parity.py.
    active_kernel_backend()

    rng = np.random.default_rng(99)
    moves = np.vstack(
        [
            rng.normal(0.0, 0.5, size=(200, 12)),
            rng.normal(0.0, 2.2, size=(60, 12)),
        ]
    )
    fast_ewma = ewma_scale_matrix_fast(moves, 0.94, force_numpy=False)
    np_ewma = ewma_scale_matrix_fast(moves, 0.94, force_numpy=True)
    assert np.allclose(fast_ewma, np_ewma, rtol=1e-11, atol=1e-11)

    pnl = rng.normal(0.0, 50_000.0, size=1000)
    fast_tail = tail_risk_fast(pnl, force_numpy=False)
    np_tail = tail_risk_fast(pnl, force_numpy=True)
    for a, b in zip(fast_tail, np_tail, strict=True):
        assert a == pytest.approx(b, rel=1e-11, abs=1e-9)

    fast_boil = boil_off_delivered_fast(1_000_000.0, 0.0012, 14, 3, force_numpy=False)
    np_boil = boil_off_delivered_fast(1_000_000.0, 0.0012, 14, 3, force_numpy=True)
    assert fast_boil[0] == pytest.approx(np_boil[0], rel=1e-12)
    assert fast_boil[1] == pytest.approx(np_boil[1], rel=1e-12)
