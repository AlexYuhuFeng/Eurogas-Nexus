"""AI gate for ``benchmark_methodology_draft``: recorded replies through the product's checks.

Each case is a pasted notice (invented publishers and wording), a recorded model reply and what
the product keeps and sets aside. Offline: no model is called. The model only proposes: a value
is kept when its field is one the model may propose, its quotation is in the notice and the
record still reads with it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from eurogas_nexus.application.benchmark_methodology import (
    DRAFT_RULES,
    draft_from_notice,
    draft_messages,
    seeds,
)

CASES = json.loads(
    (Path(__file__).resolve().parent / "benchmark_methodology_draft_cases.json").read_text(
        encoding="utf-8")
)["cases"]


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_recorded_reply_is_checked(case):
    held = seeds()[case["series"]]
    seen: list[list[dict[str, str]]] = []

    def model(messages):
        seen.append(messages)
        return case["reply"]

    result = draft_from_notice(case["notice"], held, model)
    assert result["ai"] == case["ai"]
    assert [change["field"] for change in result["changes"]] == case["kept"]
    assert [item["field"] for item in result["set_aside"]] == case["set_aside"]
    # The model saw the rules and the notice, and nothing is kept without its quotation.
    assert seen and seen[0][0]["content"] == DRAFT_RULES
    assert case["notice"].strip() in seen[0][1]["content"]
    for change in result["changes"]:
        assert change["quote"]
    if result["changes"]:
        assert result["proposed"]["series"] == case["series"]
        assert {item["field"] for item in result["differences"]} == set(case["kept"])
    else:
        assert result["proposed"] is None


def test_no_model_proposes_nothing():
    held = seeds()["pvb-da"]
    result = draft_from_notice("From 1 May 2027 the day-ahead price changes.", held, None)
    assert result["ai"] == "off" and result["proposed"] is None
    assert len(result["notice_sha256"]) == 64


def test_messages_carry_the_record_not_other_fields():
    held = seeds()["nbp-da-assessment"]
    messages = draft_messages("A notice.", held)
    material = messages[1]["content"]
    assert "definition_en" not in material and "public_source" not in material
    assert "nbp-da-assessment" in material
