"""A person's panel arrangement per screen (``screen_layouts`` in ``/api/me/preferences``).

A screen declares its panels in the web client (``clients/web/src/app/workspace``); a person
moves, resizes and hides them, and the arrangement follows them to another device. It is
presentation only: it grants nothing and changes no figure.

The client is never trusted. A stored value is exactly ``{"v": 1, "panels": [{"id", "c", "r",
"h"?}]}``: the version is checked, a panel the screen does not declare is ignored, a repeated
one is dropped, each size is clamped to the panel's limits, and the count and the size of the
whole value are capped. A screen that is not registered here is ignored. The registry below is
the same as the declarations in the web client; ``tests/contract/test_screen_layouts_registry.py``
keeps them equal.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from eurogas_nexus.domain.settings.preferences import SettingsError

#: The preference key.
SCREEN_LAYOUTS_KEY = "screen_layouts"

#: The version of the stored shape. A value of any other version is refused, never guessed at.
LAYOUT_VERSION = 2

#: The version before arrangements were kept per window variant; still accepted.
LEGACY_LAYOUT_VERSION = 1

#: The grid every registered screen is laid out on.
GRID_COLUMNS = 12

#: Bounds on what one person can store, whatever a client sends.
MAX_PANELS_PER_SCREEN = 24
MAX_LAYOUT_BYTES = 2048
MAX_SCREENS = 16


@dataclass(frozen=True, slots=True)
class PanelLimits:
    """The smallest and largest span a panel may take (grid columns and rows)."""

    min_cols: int
    max_cols: int
    min_rows: int
    max_rows: int


def _panel(cols: tuple[int, int], rows: tuple[int, int]) -> PanelLimits:
    return PanelLimits(cols[0], cols[1], rows[0], rows[1])


#: Screen id -> panel id -> limits. Mirrors ``OPPORTUNITIES_SPEC`` in the web client.
SCREEN_PANELS: dict[str, dict[str, PanelLimits]] = {
    "opportunities": {
        "prices": _panel((6, 12), (3, 8)),
        "opportunities": _panel((3, 12), (2, 8)),
        "spreads": _panel((3, 12), (2, 8)),
        "chart": _panel((3, 12), (2, 8)),
        "fundamentals": _panel((2, 12), (2, 8)),
        "due": _panel((2, 6), (1, 6)),
        "deadlines": _panel((2, 6), (1, 6)),
        "news": _panel((2, 12), (2, 8)),
    },
}


#: Screen id -> the window variants an arrangement is kept for ("wide" is the built-in board).
SCREEN_VARIANTS: dict[str, tuple[str, ...]] = {"opportunities": ("wide", "desk")}


def _span(value: Any, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise SettingsError("a panel size must be a finite number")
    return max(low, min(high, int(round(value))))


def _panel_records(screen: str, label: str, items: Any) -> list[dict[str, Any]]:
    """One arrangement's panels, canonical: known panels once each, sizes clamped."""

    panels = SCREEN_PANELS[screen]
    if not isinstance(items, list):
        raise SettingsError(f"{label} must be a list")
    if len(items) > MAX_PANELS_PER_SCREEN:
        raise SettingsError(f"{label} holds at most {MAX_PANELS_PER_SCREEN} panels")
    seen: set[str] = set()
    kept: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, Mapping):
            raise SettingsError(f"{label} must hold objects")
        panel_id = item.get("id")
        limits = panels.get(panel_id) if isinstance(panel_id, str) else None
        if limits is None or panel_id in seen:
            continue  # a panel the screen does not (or no longer) declare, or a repeat
        seen.add(panel_id)
        entry: dict[str, Any] = {
            "id": panel_id,
            "c": _span(item.get("c"), limits.min_cols, min(limits.max_cols, GRID_COLUMNS)),
            "r": _span(item.get("r"), limits.min_rows, limits.max_rows),
        }
        if item.get("h") in (1, True):
            entry["h"] = 1
        kept.append(entry)
    return kept


def validate_screen_layout(screen: str, value: Any) -> dict[str, Any] | None:
    """The canonical value of one screen's arrangement, or ``None`` when nothing usable is left.

    Version 2 holds one arrangement per window variant (``SCREEN_VARIANTS``; a variant the
    screen does not have is ignored), so the narrower desktop's choices never become the wide
    board's. Version 1 (one list for every variant) is still accepted and kept as it came.

    Raises:
        SettingsError: the shape is wrong, the version is not one of these, or the value is too big.
    """

    label = f"{SCREEN_LAYOUTS_KEY}.{screen}"
    if not isinstance(value, Mapping):
        raise SettingsError(f"{label} must be an object")
    version = value.get("v")
    if isinstance(version, bool) or version not in (LEGACY_LAYOUT_VERSION, LAYOUT_VERSION):
        raise SettingsError(f"{label} must have version {LAYOUT_VERSION}")
    if version == LEGACY_LAYOUT_VERSION:
        kept = _panel_records(screen, f"{label}.panels", value.get("panels"))
        layout: dict[str, Any] = {"v": LEGACY_LAYOUT_VERSION, "panels": kept}
        if not kept:
            return None
    else:
        variants = value.get("variants")
        if not isinstance(variants, Mapping):
            raise SettingsError(f"{label}.variants must be an object")
        out: dict[str, list[dict[str, Any]]] = {}
        for name in SCREEN_VARIANTS[screen]:
            if name in variants:
                kept = _panel_records(screen, f"{label}.variants.{name}", variants[name])
                if kept:
                    out[name] = kept
        if not out:
            return None
        layout = {"v": LAYOUT_VERSION, "variants": out}
    if len(json.dumps(layout, separators=(",", ":"))) > MAX_LAYOUT_BYTES:
        raise SettingsError(f"{label} is too large")
    return layout


def merge_screen_layouts(stored: Any, patch: Any) -> dict[str, dict[str, Any]] | None:
    """The person's layouts after a patch: ``{screen: layout | null}`` or ``null`` for all.

    ``null`` (the whole key) clears every screen; a screen set to ``null`` goes back to the
    built-in arrangement. A screen that is not registered is ignored. Returns ``None`` when no
    screen is left (the key is then removed from the preferences).

    Raises:
        SettingsError: the patch is not an object, names too many screens, or a layout is invalid.
    """

    if patch is None:
        return None
    if not isinstance(patch, Mapping):
        raise SettingsError(f"{SCREEN_LAYOUTS_KEY} must be an object")
    if len(patch) > MAX_SCREENS:
        raise SettingsError(f"{SCREEN_LAYOUTS_KEY} names too many screens")
    merged: dict[str, dict[str, Any]] = {
        screen: layout
        for screen, layout in (stored if isinstance(stored, Mapping) else {}).items()
        if screen in SCREEN_PANELS and isinstance(layout, Mapping)
    }
    for screen, value in patch.items():
        if screen not in SCREEN_PANELS:
            continue
        if value is None:
            merged.pop(screen, None)
            continue
        layout = validate_screen_layout(screen, value)
        if layout is None:
            merged.pop(screen, None)
        else:
            merged[screen] = layout
    return merged or None
