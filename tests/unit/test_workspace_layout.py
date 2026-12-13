"""Each person's workspace: their choice over the job default over the Board (owner, 2026-12-04)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from eurogas_nexus.security.capabilities import FunctionalAssignment
from eurogas_nexus.security.identity import AuthenticatedPrincipal
from eurogas_nexus.security.workspace import (
    ADMINISTRATION_WORKSPACE,
    GLOBAL_WORKSPACE,
    JOB_WORKSPACE_DEFAULTS,
    PLACES_BY_ID,
    WORKSPACE_GRANTS_AUTHORITY,
    PlaceAccess,
    WorkspaceError,
    WorkspaceLayout,
    fallback_layout,
    job_defaults,
    resolve_workspace,
    validate_job_workspaces,
    validate_personal_workspace,
    workspace_for,
)


def _principal(
    role: str, *, jobs: tuple[str, ...] = (), roles: tuple[str, ...] = ()
) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        principal_id=f"p-{role.lower()}",
        name=role.lower(),
        principal_type="USER",
        role=role,
        status="ACTIVE",
        data_scopes=("*",),
        roles=roles or (role,),
        job_functions=jobs,
    )


TRADER = _principal("ANALYST", jobs=("TRADER",))
ADMIN = _principal("ADMIN", jobs=("PLATFORM_ADMINISTRATOR",))


def test_the_one_landing_table_is_well_formed() -> None:
    assert WORKSPACE_GRANTS_AUTHORITY is False
    assert set(JOB_WORKSPACE_DEFAULTS) == set(FunctionalAssignment)
    for job, layout in JOB_WORKSPACE_DEFAULTS.items():
        assert layout.start_place in layout.places, job
        assert len(set(layout.places)) == len(layout.places), job
        assert set(layout.places) <= set(PLACES_BY_ID), job
    # Owner, 2026-12-04: the trader starts on the Board, the administrator on Access.
    assert JOB_WORKSPACE_DEFAULTS[FunctionalAssignment.TRADER].start_place == "opportunities.board"
    assert (
        JOB_WORKSPACE_DEFAULTS[FunctionalAssignment.PLATFORM_ADMINISTRATOR].start_place == "access"
    )
    assert GLOBAL_WORKSPACE.start_place == "opportunities.board"
    assert all(PLACES_BY_ID[item].administration for item in ADMINISTRATION_WORKSPACE.places)


def test_job_default_applies_when_the_person_chose_nothing() -> None:
    effective = workspace_for(TRADER, {})
    assert effective.source == "job"
    assert effective.start_place == "opportunities.board"
    assert effective.places == JOB_WORKSPACE_DEFAULTS[FunctionalAssignment.TRADER].places
    assert effective.page_address() == ("market", "board")
    assert effective.to_payload()["grants_authority"] is False


def test_the_persons_choice_wins_over_the_job_default() -> None:
    personal = {
        "start_place": "book.close",
        "workspace_places": ["book.close", "opportunities.board"],
    }
    effective = workspace_for(TRADER, personal)
    assert (effective.start_place, effective.source) == ("book.close", "personal")
    assert effective.places == ("book.close", "opportunities.board")


def test_no_job_function_falls_back_to_the_board() -> None:
    effective = workspace_for(_principal("ANALYST"), {})
    assert (effective.start_place, effective.source) == ("opportunities.board", "global")
    assert effective.job_function is None and effective.job_default is None


def test_an_administrator_without_a_commercial_role_starts_among_the_admin_pages() -> None:
    effective = workspace_for(ADMIN, {})
    assert effective.start_place == "access"
    assert set(effective.offered) == {"access", "sources", "runtime"}
    undeclared = workspace_for(_principal("ADMIN"), {})
    assert undeclared.start_place == "sources"
    assert set(undeclared.places) <= {"access", "sources", "runtime"}


def test_a_page_the_role_can_no_longer_open_drops_out() -> None:
    # Chosen while the person held ANALYST; now only OPERATOR (prices, no book).
    personal = {
        "start_place": "book.position",
        "workspace_places": ["book.position", "analysis.spreads", "opportunities.board"],
    }
    operator = _principal("OPERATOR")
    effective = workspace_for(operator, personal)
    assert effective.places == ("analysis.spreads", "opportunities.board")
    assert "book.position" not in effective.offered
    # The stale start falls back to the global start, which is still in the person's list.
    assert (effective.start_place, effective.source) == ("opportunities.board", "global")
    book_only = workspace_for(
        operator, {"start_place": "book.limits", "workspace_places": ["book.limits"]}
    )
    # Nothing left of the person's list: the global fallback, with the Board.
    assert (book_only.start_place, book_only.source) == ("opportunities.board", "global")
    assert "book.limits" not in book_only.places


def test_a_stale_start_falls_back_to_the_job_start_then_the_first_page() -> None:
    access = PlaceAccess.of(_principal("VIEWER"))
    effective = resolve_workspace(
        access,
        {
            "start_place": "operations.nominations",
            "workspace_places": ["book.position", "book.limits"],
        },
        FunctionalAssignment.MANAGEMENT,
    )
    assert (effective.start_place, effective.source) == ("book.position", "job")
    first = resolve_workspace(
        access, {"workspace_places": ["book.limits", "contracts.contracts"]}, None
    )
    assert (first.start_place, first.source) == ("book.limits", "personal")


def test_organisation_job_defaults_replace_the_built_in_row() -> None:
    organisation = {
        "TRADER": {
            "start_place": "operations.gasday",
            "places": ["operations.gasday", "opportunities.board"],
        }
    }
    table = job_defaults(organisation)
    assert table["TRADER"] == WorkspaceLayout(
        "operations.gasday", ("operations.gasday", "opportunities.board")
    )
    assert table["RISK_MANAGER"] == JOB_WORKSPACE_DEFAULTS[FunctionalAssignment.RISK_MANAGER]
    effective = workspace_for(TRADER, {}, organisation)
    assert (effective.start_place, effective.source) == ("operations.gasday", "job")
    # A malformed stored row is ignored, never trusted.
    assert (
        job_defaults({"TRADER": {"start_place": "x", "places": []}})["TRADER"]
        == JOB_WORKSPACE_DEFAULTS[FunctionalAssignment.TRADER]
    )


def test_personal_choices_are_validated_against_what_the_person_can_open() -> None:
    access = PlaceAccess.of(_principal("VIEWER"))
    fallback = fallback_layout(access, None)
    ok = validate_personal_workspace(
        {
            "start_place": "book.position",
            "workspace_places": ["book.position", "opportunities.board"],
        },
        {},
        access,
        fallback,
    )
    assert ok == {
        "start_place": "book.position",
        "workspace_places": ["book.position", "opportunities.board"],
    }
    cases = [
        ({"workspace_places": ["nowhere"]}, "is not a page"),
        ({"workspace_places": ["access"]}, "can open"),
        ({"workspace_places": []}, "non-empty"),
        ({"workspace_places": ["book.position", "book.position"]}, "twice"),
        ({"start_place": "book.close", "workspace_places": ["book.position"]}, "one of the pages"),
        ({"start_place": "analysis.reports"}, "one of the pages"),  # not in the fallback workspace
        ({"start_place": 3}, "is not a page"),
    ]
    for patch, message in cases:
        with pytest.raises(WorkspaceError, match=message):
            validate_personal_workspace(patch, {}, access, fallback)
    # A start page alone is checked against the stored list.
    stored = {"workspace_places": ["book.limits", "book.close"]}
    assert validate_personal_workspace({"start_place": "book.close"}, stored, access, fallback) == {
        "start_place": "book.close"
    }
    # A new list that leaves the stored start out is refused; null clears both.
    with pytest.raises(WorkspaceError):
        validate_personal_workspace(
            {"workspace_places": ["book.limits"]},
            {**stored, "start_place": "book.close"},
            access,
            fallback,
        )
    assert validate_personal_workspace(
        {"start_place": None, "workspace_places": None}, stored, access, fallback
    ) == {
        "start_place": None,
        "workspace_places": None,
    }


def test_job_workspace_settings_are_validated() -> None:
    accepted = validate_job_workspaces(
        {
            "TRADER": {
                "start_place": "operations.gasday",
                "places": ["opportunities.board", "operations.gasday"],
            },
            "RISK_MANAGER": None,
        }
    )
    assert (
        accepted["TRADER"]["start_place"] == "operations.gasday"
        and accepted["RISK_MANAGER"] is None
    )
    for value, message in [
        ({"CEO": None}, "not a job function"),
        (
            {"TRADER": {"start_place": "book.close", "places": ["opportunities.board"]}},
            "start page",
        ),
        ({"TRADER": {"places": ["opportunities.board"]}}, "start_place and places"),
        (
            {
                "PLATFORM_ADMINISTRATOR": {
                    "start_place": "access",
                    "places": ["access", "book.position"],
                }
            },
            "no commercial role",
        ),
        ({}, "must map"),
    ]:
        with pytest.raises(WorkspaceError, match=message):
            validate_job_workspaces(value)


def test_an_operator_cannot_store_a_page_of_the_book() -> None:
    access = PlaceAccess.of(_principal("OPERATOR"))
    with pytest.raises(WorkspaceError, match="can open"):
        validate_personal_workspace(
            {"workspace_places": ["book.position"]}, {}, access, fallback_layout(access, None)
        )


def test_the_workspace_never_widens_what_a_role_opens() -> None:
    for role in ("VIEWER", "REVIEWER", "ANALYST", "OPERATOR", "ADMIN", "SCHEDULER", "RESEARCHER"):
        principal = _principal(role)
        access = PlaceAccess.of(principal)
        everything = {"workspace_places": list(PLACES_BY_ID)}
        effective = workspace_for(principal, everything)
        assert set(effective.places) <= set(access.offered()), role
        for job in FunctionalAssignment:
            declared = replace(principal, job_functions=(job.value,))
            assert set(workspace_for(declared, {}).places) <= set(access.offered()), (role, job)
