"""Row-level entitlement scope annotation tests (Gate 1)."""

import pytest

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


def _per_row_reference(principal, rows, source_key="source_system"):
    """The filter as it was before decisions were shared: ``row_allowed`` on every row (legacy
    token: every row's consent decision first, then each kept row's note)."""

    from eurogas_nexus.application.projections import market_reads
    from eurogas_nexus.security.identity import consented_row_allowed

    if principal.auth_method == "legacy_public_token":
        kept = [row for row in rows if consented_row_allowed(principal, row.get(source_key))]
        for row in kept:
            market_reads._note_legacy_read(row.get(source_key))
        return kept
    return [row for row in rows if market_reads.row_allowed(principal, row.get(source_key))]


def _readers():
    from dataclasses import replace

    from eurogas_nexus.security.identity import (
        ANONYMOUS_IDENTITY_SOURCE,
        AuthenticatedPrincipal,
        legacy_public_token_principal,
    )

    scoped = AuthenticatedPrincipal(
        principal_id="p-x", name="p-x", principal_type="USER", role="ANALYST", status="ACTIVE",
        data_scopes=("EEX", "ICE_OCM"), roles=("ANALYST",), auth_method="session",
    )
    every = replace(scoped, principal_id="p-all", name="p-all", data_scopes=("*",))
    token = legacy_public_token_principal()
    anonymous = replace(token, identity_source=ANONYMOUS_IDENTITY_SOURCE)
    return {"scoped": scoped, "every_family": every, "token": token, "anonymous": anonymous}


@pytest.mark.parametrize("who", ["scoped", "every_family", "token", "anonymous"])
def test_the_shared_decision_notes_exactly_what_the_per_row_check_noted(monkeypatch, who):
    """Licensed-use metering is a record of each read (GOV-1): deciding once per source must
    keep the same rows and note the same families, as many times, in the same order, as checking
    every row did - several rows per source, several sources, a consented family, an unknown
    vendor, a denied source, a public one and a row with no source."""

    from eurogas_nexus.application.projections import market_reads
    from eurogas_nexus.domain.publications.consents import consented_source_families
    from eurogas_nexus.governance import usage

    consented = sorted(consented_source_families())
    sources = ["EEX", "EEX_Sim", "ICE_OCM", "ICE_ENDEX", "UNKNOWN_VENDOR", "ENTSOG", None, ""]
    sources += consented[:1]
    rows = [{"n": n, "source_system": sources[(n * 7) % len(sources)]} for n in range(60)]
    principal = _readers()[who]

    noted: list[str] = []
    monkeypatch.setattr(usage, "note_licensed_read", noted.append)
    expected = _per_row_reference(principal, rows)
    expected_notes = list(noted)
    noted.clear()
    kept = market_reads.filter_entitled_rows(principal, rows)

    assert kept == expected
    assert noted == expected_notes
    assert len(noted) > 0 or who == "anonymous"


def test_the_storage_read_notes_each_row_it_reads(monkeypatch):
    """The storage aggregation's filter is the same shared decision with a note per row."""

    from types import SimpleNamespace

    from eurogas_nexus.application.projections import market_reads
    from eurogas_nexus.governance import usage

    principal = _readers()["scoped"]
    families = ("EEX", "GIE", "ICE_ENDEX")
    rows = [SimpleNamespace(n=n, source_system=families[n % 3]) for n in range(9)]
    noted: list[str] = []
    monkeypatch.setattr(usage, "note_licensed_read", noted.append)
    expected = [row for row in rows if market_reads.row_allowed(principal, row.source_system)]
    expected_notes = list(noted)
    noted.clear()
    kept = market_reads.rows_allowed(principal, rows, lambda row: row.source_system)
    assert kept == expected and noted == expected_notes == ["EEX", "EEX", "EEX"]
