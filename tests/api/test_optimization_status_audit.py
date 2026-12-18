"""Every status the optimization engines can return maps onto a known StatusKind."""

from __future__ import annotations

from typing import get_args

from eurogas_nexus.api.routes.public.optimization import _status_kind
from eurogas_nexus.domain.ontology.vocabulary import StatusKind
from eurogas_quant.optimization.models import OptimizationStatus


def test_each_engine_status_has_a_status_kind() -> None:
    for status in get_args(OptimizationStatus):
        assert _status_kind(status) != StatusKind.UNKNOWN.value, status


def test_uneconomic_is_a_partial_outcome() -> None:
    assert _status_kind("uneconomic") == StatusKind.PARTIAL.value
