"""P-17: which writes need two people, the setting that says so, and migration 0081."""

from __future__ import annotations

import pytest

from eurogas_nexus.application.audit_service import governed_actions
from eurogas_nexus.domain.settings.preferences import (
    SettingsError,
    validate_organisation_defaults,
)
from eurogas_nexus.governance.four_eyes import (
    FOUR_EYES_SETTING,
    FOUR_EYES_WRITES,
    FourEyesSettingError,
    four_eyes_in_force,
    validate_four_eyes,
)


def test_the_money_and_risk_writes_need_two_people_by_default():
    in_force = four_eyes_in_force(None)
    # Credit lines and mandates are not listed: risk keeps them in the ETRM and they arrive
    # by import (owner decision, 4 Dec 2026), so nobody proposes or approves one here.
    assert in_force == {
        "risk.hedge_approval.update": True,
        "market.firm_marks.update": True,
        "lng.terminal_terms.update": True,
        "lng.freight_route": True,
        "desk.benchmark_methodology.update": True,
    }
    # Each is a governed write, and so is each step of a proposal.
    assert set(in_force) <= governed_actions()
    assert {
        "change_request.propose",
        "change_request.approve",
        "change_request.reject",
        "change_request.withdraw",
    } <= governed_actions()
    # Limits, bands and marks are approved by the risk function; desk data by the desk.
    approvers = {write.action: write.approver for write in FOUR_EYES_WRITES}
    assert approvers["risk.hedge_approval.update"] == "risk_function"
    assert approvers["market.firm_marks.update"] == "risk_function"
    assert approvers["lng.terminal_terms.update"] == "desk"


def test_a_bad_stored_setting_never_switches_the_control_off():
    band = "risk.hedge_approval.update"
    assert four_eyes_in_force({band: "no"})[band]
    assert four_eyes_in_force([band])[band]
    assert four_eyes_in_force({band: False})[band] is False
    assert "access.user.create" not in four_eyes_in_force({"access.user.create": True})
    # A row stored before the credit-line and mandate edits were removed is ignored.
    stale = four_eyes_in_force({"risk.credit_line.update": False, "risk.mandate.update": False})
    assert "risk.credit_line.update" not in stale and "risk.mandate.update" not in stale
    assert all(stale.values())


def test_the_setting_names_listed_writes_with_true_or_false():
    assert validate_four_eyes({"lng.freight_route": False}) == {"lng.freight_route": False}
    for bad in ({}, {"access.user.create": False}, {"lng.freight_route": "off"}, ["x"]):
        with pytest.raises(FourEyesSettingError):
            validate_four_eyes(bad)
    accepted = validate_organisation_defaults({FOUR_EYES_SETTING: {"lng.freight_route": False}})
    assert accepted == {FOUR_EYES_SETTING: {"lng.freight_route": False}}
    with pytest.raises(SettingsError):
        validate_organisation_defaults({FOUR_EYES_SETTING: {"nope": True}})
