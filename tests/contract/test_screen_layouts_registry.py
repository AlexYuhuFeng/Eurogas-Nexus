"""The server's panel registry for a person's arrangement equals the web client's declaration.

The client lays panels out from ``clients/web/src/app/workspace/opportunitiesWorkspace.ts``; the
server validates a saved arrangement against ``SCREEN_PANELS``. If they drift, a saved panel is
dropped or a size clamped differently on each side, so the one declaration is checked here.
"""

import re
from pathlib import Path

from eurogas_nexus.domain.settings.screen_layouts import (
    GRID_COLUMNS,
    SCREEN_PANELS,
    SCREEN_VARIANTS,
)

ROOT = Path(__file__).resolve().parents[2]
DECLARATION = ROOT / "clients/web/src/app/workspace/opportunitiesWorkspace.ts"
PANEL = re.compile(
    r'\{ id: "(?P<id>\w+)", cols: \[(?P<c0>\d+), (?P<c1>\d+), \d+\], '
    r"rows: \[(?P<r0>\d+), (?P<r1>\d+), \d+\]"
)


def test_the_opportunities_registry_equals_the_client_declaration():
    source = DECLARATION.read_text(encoding="utf-8")
    declared = {
        m["id"]: (int(m["c0"]), int(m["c1"]), int(m["r0"]), int(m["r1"]))
        for m in PANEL.finditer(source)
    }
    served = {
        panel: (limits.min_cols, limits.max_cols, limits.min_rows, limits.max_rows)
        for panel, limits in SCREEN_PANELS["opportunities"].items()
    }
    assert declared == served
    assert f"columns: {GRID_COLUMNS}," in source


def test_the_server_keeps_an_arrangement_for_each_variant_the_client_declares():
    source = DECLARATION.read_text(encoding="utf-8")
    block = source[source.index("variants: {") :]
    declared = set(re.findall(r"^    (\w+): \{", block, re.MULTILINE))
    assert set(SCREEN_VARIANTS["opportunities"]) == {"wide"} | declared
