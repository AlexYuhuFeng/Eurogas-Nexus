"""Tests for Wave 14 observability (metrics + OTel spans) and 6-shard test selection."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from eurogas_nexus.application import process_metrics
from eurogas_nexus.application.quant_bulkhead import BulkheadFullError, QuantBulkheadExecutor
from eurogas_nexus.application.whole_book_cache import WholeBookSolveCache, solve_cached
from eurogas_nexus.core import tracing
from scripts.ci.select_test_shard import select_shard_files


class _FakeSpan:
    def __init__(self, name: str) -> None:
        self.name = name
        self.attributes: dict[str, Any] = {}

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value


class _FakeTracer:
    def __init__(self) -> None:
        self.spans: list[_FakeSpan] = []

    @contextmanager
    def start_as_current_span(self, name: str):
        span = _FakeSpan(name)
        self.spans.append(span)
        yield span


def _metric_value(text: str, prefix: str) -> float:
    for line in text.splitlines():
        if line.startswith(prefix):
            return float(line.rsplit(" ", 1)[1])
    return 0.0


def test_tracing_start_span_noop_when_disabled_and_records_safe_scalars_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracing.reset_for_tests()
    with tracing.start_span("noop.span", {"a": 1}) as span:
        assert span is None

    fake = _FakeTracer()
    monkeypatch.setattr(tracing, "_TRACER", fake)
    with tracing.start_span(
        "quant.test",
        {
            "job": "lng_milp",
            "count": 4,
            "ok": True,
            "ratio": 0.75,
            "ignored_dict": {"secret": "never"},
            "ignored_none": None,
        },
    ) as span:
        assert span is fake.spans[0]

    assert len(fake.spans) == 1
    assert fake.spans[0].name == "quant.test"
    assert fake.spans[0].attributes == {
        "job": "lng_milp",
        "count": 4,
        "ok": True,
        "ratio": 0.75,
    }


def test_quant_bulkhead_emits_prometheus_metrics_and_otel_spans(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeTracer()
    monkeypatch.setattr(tracing, "_TRACER", fake)

    before = process_metrics.render()
    comp_prefix = 'eurogas_quant_bulkhead_jobs_total{job="wave14_ok",outcome="completed"} '
    fail_prefix = 'eurogas_quant_bulkhead_jobs_total{job="wave14_fail",outcome="failed"} '
    rej_prefix = 'eurogas_quant_bulkhead_jobs_total{job="wave14_rej",outcome="rejected"} '
    dur_prefix = 'eurogas_quant_bulkhead_duration_seconds_count{job="wave14_ok"} '

    before_comp = _metric_value(before, comp_prefix)
    before_fail = _metric_value(before, fail_prefix)
    before_rej = _metric_value(before, rej_prefix)
    before_dur = _metric_value(before, dur_prefix)

    gate = threading.Event()
    started = threading.Event()

    def _blocking() -> str:
        started.set()
        gate.wait(timeout=5.0)
        return "done"

    def _boom() -> None:
        raise ValueError("synthetic failure")

    with QuantBulkheadExecutor(max_workers=1, max_queued=0) as bulkhead:
        assert bulkhead.run("wave14_ok", lambda: 42) == 42
        with pytest.raises(ValueError, match="synthetic failure"):
            bulkhead.run("wave14_fail", _boom)

        fut = bulkhead.submit("wave14_hold", _blocking)
        assert started.wait(timeout=2.0)
        with pytest.raises(BulkheadFullError):
            bulkhead.submit("wave14_rej", lambda: None)
        gate.set()
        assert fut.result(timeout=5.0) == "done"

    after = process_metrics.render()
    assert _metric_value(after, comp_prefix) == before_comp + 1.0
    assert _metric_value(after, fail_prefix) == before_fail + 1.0
    assert _metric_value(after, rej_prefix) == before_rej + 1.0
    assert _metric_value(after, dur_prefix) == before_dur + 1.0
    assert "eurogas_quant_bulkhead_active " in after
    assert "eurogas_quant_bulkhead_queued " in after

    span_names = [s.name for s in fake.spans]
    assert span_names.count("quant.bulkhead.run") == 3
    jobs = [s.attributes.get("quant.job") for s in fake.spans]
    assert "wave14_ok" in jobs
    assert "wave14_fail" in jobs
    assert "wave14_hold" in jobs


@dataclass(frozen=True)
class _DummyComposed:
    token: str


@dataclass(frozen=True)
class _DummySolved:
    composed: _DummyComposed
    late: bool
    value: float


def test_whole_book_cache_emits_prometheus_metrics_and_otel_spans(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from eurogas_nexus.application import whole_book_run

    fake = _FakeTracer()
    monkeypatch.setattr(tracing, "_TRACER", fake)

    calls = 0

    def _fake_digest(composed: _DummyComposed) -> str:
        return f"digest:{composed.token}"

    def _fake_solve(
        composed: _DummyComposed,
        *,
        read_ms: float = 0.0,
        started: float | None = None,
        budget: float | None = None,
    ) -> _DummySolved:
        nonlocal calls
        calls += 1
        return _DummySolved(
            composed=composed,
            late=(composed.token == "partial"),
            value=100.0 + calls,
        )

    monkeypatch.setattr(whole_book_run, "inputs_digest", _fake_digest)
    monkeypatch.setattr(whole_book_run, "solve", _fake_solve)

    before = process_metrics.render()
    miss_p = 'eurogas_whole_book_cache_events_total{outcome="miss"} '
    hit_p = 'eurogas_whole_book_cache_events_total{outcome="hit"} '
    stored_p = 'eurogas_whole_book_cache_events_total{outcome="stored"} '
    skip_p = 'eurogas_whole_book_cache_events_total{outcome="skipped_partial"} '

    b_miss = _metric_value(before, miss_p)
    b_hit = _metric_value(before, hit_p)
    b_stored = _metric_value(before, stored_p)
    b_skip = _metric_value(before, skip_p)

    cache = WholeBookSolveCache(max_entries=4)
    first = solve_cached(_DummyComposed("complete"), cache=cache)
    second = solve_cached(_DummyComposed("complete"), cache=cache)
    partial = solve_cached(_DummyComposed("partial"), cache=cache)

    assert first.value == second.value
    assert partial.late is True
    assert calls == 2

    after = process_metrics.render()
    assert _metric_value(after, miss_p) == b_miss + 2.0
    assert _metric_value(after, hit_p) == b_hit + 1.0
    assert _metric_value(after, stored_p) == b_stored + 1.0
    assert _metric_value(after, skip_p) == b_skip + 1.0

    cache_spans = [s for s in fake.spans if s.name == "quant.whole_book.solve_cached"]
    assert len(cache_spans) == 3
    assert [s.attributes["quant.cache_hit"] for s in cache_spans] == [False, True, False]


def test_select_test_shard_supports_ignore_subtrees(tmp_path: Path) -> None:
    for rel in (
        "unit/test_a.py",
        "unit/test_b.py",
        "api/test_c.py",
        "contract/test_d.py",
        "contract/test_e.py",
        "optimization/test_f.py",
        "release/test_g.py",
    ):
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# test\n", encoding="utf-8")

    shard0 = select_shard_files(
        tmp_path,
        shard_index=0,
        shard_count=2,
        ignore=(tmp_path / "unit", tmp_path / "api"),
    )
    shard1 = select_shard_files(
        tmp_path,
        shard_index=1,
        shard_count=2,
        ignore=(tmp_path / "unit", tmp_path / "api"),
    )
    combined = sorted(shard0 + shard1)
    assert len(combined) == len(set(combined)) == 4
    assert all("/unit/" not in p and "/api/" not in p for p in combined)
    assert len(shard0) == 2 and len(shard1) == 2
