"""A person's panel arrangement: validated, bounded, versioned; the client is never trusted."""

import json

import pytest

from eurogas_nexus.domain.settings.preferences import SettingsError
from eurogas_nexus.domain.settings.screen_layouts import (
    MAX_LAYOUT_BYTES,
    MAX_PANELS_PER_SCREEN,
    SCREEN_PANELS,
    merge_screen_layouts,
    validate_screen_layout,
)


def _layout(*panels, v=1):
    return {"v": v, "panels": list(panels)}


def test_a_valid_layout_is_kept_in_its_order_with_hidden_marks():
    layout = _layout(
        {"id": "news", "c": 4, "r": 3},
        {"id": "prices", "c": 7, "r": 4, "h": 1},
        {"id": "due", "c": 2, "r": 2, "h": True},
    )
    assert validate_screen_layout("opportunities", layout) == {
        "v": 1,
        "panels": [
            {"id": "news", "c": 4, "r": 3},
            {"id": "prices", "c": 7, "r": 4, "h": 1},
            {"id": "due", "c": 2, "r": 2, "h": 1},
        ],
    }


def test_unknown_panels_and_repeats_are_ignored_not_refused():
    layout = _layout(
        {"id": "prices", "c": 7, "r": 4},
        {"id": "removed_long_ago", "c": 3, "r": 3},
        {"id": "prices", "c": 12, "r": 8},
        {"id": 7, "c": 3, "r": 3},
        {"id": "__proto__", "c": 3, "r": 3},
    )
    assert validate_screen_layout("opportunities", layout) == {
        "v": 1,
        "panels": [{"id": "prices", "c": 7, "r": 4}],
    }


def test_sizes_are_clamped_to_each_panels_limits():
    limits = SCREEN_PANELS["opportunities"]
    layout = _layout(
        {"id": "prices", "c": 1, "r": 99},
        {"id": "due", "c": 500, "r": -4},
        {"id": "news", "c": 2.6, "r": 3.4},
    )
    panels = {p["id"]: p for p in validate_screen_layout("opportunities", layout)["panels"]}
    assert (panels["prices"]["c"], panels["prices"]["r"]) == (
        limits["prices"].min_cols,
        limits["prices"].max_rows,
    )
    assert (panels["due"]["c"], panels["due"]["r"]) == (
        limits["due"].max_cols,
        limits["due"].min_rows,
    )
    assert (panels["news"]["c"], panels["news"]["r"]) == (3, 3)


@pytest.mark.parametrize(
    "bad",
    [
        "prices",
        [],
        {"v": 2, "panels": []},
        {"v": True, "panels": []},
        {"v": 1},
        {"v": 1, "panels": "prices"},
        {"v": 1, "panels": ["prices"]},
        {"v": 1, "panels": [{"id": "prices", "c": "wide", "r": 3}]},
        {"v": 1, "panels": [{"id": "prices", "c": True, "r": 3}]},
        {"v": 1, "panels": [{"id": "prices", "c": None, "r": 3}]},
        {"v": 1, "panels": [{"id": "prices", "c": float("inf"), "r": 3}]},
        {"v": 1, "panels": [{"id": "prices", "c": 6, "r": float("-inf")}]},
        {"v": 1, "panels": [{"id": "prices", "c": float("nan"), "r": 3}]},
    ],
)
def test_a_wrong_shape_or_version_is_refused(bad):
    with pytest.raises(SettingsError):
        validate_screen_layout("opportunities", bad)


def test_the_number_of_panels_and_the_size_are_capped():
    too_many = _layout(
        *({"id": "prices", "c": 7, "r": 4} for _ in range(MAX_PANELS_PER_SCREEN + 1))
    )
    with pytest.raises(SettingsError):
        validate_screen_layout("opportunities", too_many)
    assert MAX_LAYOUT_BYTES >= len(
        json.dumps(
            {
                "v": 1,
                "panels": [
                    {"id": name, "c": 12, "r": 8, "h": 1} for name in SCREEN_PANELS["opportunities"]
                ],
            },
            separators=(",", ":"),
        )
    ), "every registered panel must fit the cap with room to spare"


def test_nothing_usable_left_means_no_layout():
    assert validate_screen_layout("opportunities", _layout({"id": "gone", "c": 3, "r": 3})) is None
    assert validate_screen_layout("opportunities", _layout()) is None


def test_merge_sets_one_screen_clears_it_and_ignores_unregistered_screens():
    first = merge_screen_layouts(None, {"opportunities": _layout({"id": "news", "c": 3, "r": 4})})
    assert first == {"opportunities": {"v": 1, "panels": [{"id": "news", "c": 3, "r": 4}]}}
    # an unregistered screen is dropped silently, the stored one stays
    again = merge_screen_layouts(first, {"nowhere": _layout({"id": "x", "c": 1, "r": 1})})
    assert again == first
    # null puts the built-in arrangement back; with nothing left the key is gone
    assert merge_screen_layouts(first, {"opportunities": None}) is None
    assert merge_screen_layouts(first, None) is None


def test_merge_refuses_a_patch_that_is_not_an_object():
    for bad in ("opportunities", ["opportunities"], 3):
        with pytest.raises(SettingsError):
            merge_screen_layouts(None, bad)


def test_version_two_keeps_one_arrangement_per_window_variant():
    layout = {
        "v": 2,
        "variants": {
            "desk": [{"id": "prices", "c": 99, "r": 4}, {"id": "gone", "c": 3, "r": 3}],
            "wide": [{"id": "news", "c": 4, "r": 3, "h": 1}],
            "phone": [{"id": "prices", "c": 6, "r": 4}],
        },
    }
    assert validate_screen_layout("opportunities", layout) == {
        "v": 2,
        "variants": {
            "wide": [{"id": "news", "c": 4, "r": 3, "h": 1}],
            "desk": [{"id": "prices", "c": 12, "r": 4}],
        },
    }
    only_desk = {"v": 2, "variants": {"desk": [{"id": "prices", "c": 7, "r": 4}]}}
    assert set(validate_screen_layout("opportunities", only_desk)["variants"]) == {"desk"}
    assert validate_screen_layout("opportunities", {"v": 2, "variants": {"phone": []}}) is None


@pytest.mark.parametrize(
    "bad",
    [
        {"v": 3, "variants": {}},
        {"v": 2},
        {"v": 2, "variants": []},
        {"v": 2, "variants": {"desk": "prices"}},
        {"v": 2, "variants": {"desk": [{"id": "prices", "c": float("inf"), "r": 3}]}},
        {"v": 2, "variants": {"desk": [{"id": "prices", "c": 6, "r": 4}] * 40}},
    ],
)
def test_a_wrong_version_two_value_is_refused(bad):
    with pytest.raises(SettingsError):
        validate_screen_layout("opportunities", bad)
