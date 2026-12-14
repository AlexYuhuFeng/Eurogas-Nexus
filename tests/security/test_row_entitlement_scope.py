"""Row-level entitlement scope annotation tests (Gate 1)."""

from eurogas_nexus.governance.entitlement import (
    EntitlementScope,
    entitlement_scope_for_source,
)


def test_known_family_is_internal_research() -> None:
    assert (
        entitlement_scope_for_source("ENTSOG") == EntitlementScope.INTERNAL_RESEARCH.value
    )
    assert (
        entitlement_scope_for_source("ECB") == EntitlementScope.INTERNAL_RESEARCH.value
    )
    assert (
        entitlement_scope_for_source("operator-input")
        == EntitlementScope.INTERNAL_RESEARCH.value
    )


def test_simulated_sources_use_their_licensed_family() -> None:
    assert (
        entitlement_scope_for_source("EEX_Sim") == EntitlementScope.INTERNAL_RESEARCH.value
    )
    assert (
        entitlement_scope_for_source("ICE_OCM_Sim")
        == EntitlementScope.INTERNAL_RESEARCH.value
    )


def test_unknown_family_fails_closed() -> None:
    assert entitlement_scope_for_source("ICIS_Sim") == EntitlementScope.UNKNOWN.value
    assert entitlement_scope_for_source("SomeVendor") == EntitlementScope.UNKNOWN.value
    assert entitlement_scope_for_source("") == EntitlementScope.UNKNOWN.value


def test_market_rows_carry_entitlement_scope() -> None:
    from types import SimpleNamespace

    from eurogas_nexus.api.routes.public.market import _market_row

    row = _market_row(
        SimpleNamespace(
            observation_id="o1",
            market_venue="EEX",
            product="TTF day-ahead",
            price=31.0,
            unit="EUR/MWh",
            currency="EUR",
            period_start_utc=__import__("datetime").datetime(2026, 1, 1),
            period_end_utc=__import__("datetime").datetime(2026, 1, 2),
            observed_at_utc=__import__("datetime").datetime(2026, 1, 1),
            source_system="EEX_Sim",
            source_reference="sim:EEX",
            source_record_id="r1",
            freshness="live",
            quality_score=0.9,
            research_only=False,
            metadata_json={},
        )
    )
    assert row["entitlement_scope"] == EntitlementScope.INTERNAL_RESEARCH.value


def test_row_filter_decides_once_per_source_with_the_same_rows_and_usage(monkeypatch) -> None:
    """Rows of one source share a decision: the filter asks once per source system, keeps the
    same rows in the same order, and notes the same licensed families."""

    from eurogas_nexus.application.projections import market_reads
    from eurogas_nexus.governance.usage import metering
    from eurogas_nexus.security.identity import AuthenticatedPrincipal

    reader = AuthenticatedPrincipal(
        principal_id="p-x", name="p-x", principal_type="USER", role="ANALYST", status="ACTIVE",
        data_scopes=("EEX",), roles=("ANALYST",), auth_method="session",
    )
    rows = [
        {"n": n, "source_system": source}
        for n in range(100)
        for source in ("EEX", "ICE_ENDEX", "ENTSOG", None)
    ]
    expected = [row for row in rows if market_reads.row_allowed(reader, row["source_system"])]
    asked: list[object] = []
    original = market_reads.row_allowed

    def counting(principal, source):
        asked.append(source)
        return original(principal, source)

    monkeypatch.setattr(market_reads, "row_allowed", counting)
    with metering() as meter:
        kept = market_reads.filter_entitled_rows(reader, rows)
    assert kept == expected
    assert sorted(map(str, asked)) == sorted(map(str, {"EEX", "ICE_ENDEX", "ENTSOG", None}))
    assert meter.families == {"EEX"}
