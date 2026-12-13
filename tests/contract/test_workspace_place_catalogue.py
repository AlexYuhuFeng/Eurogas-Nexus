"""The server's workspace place catalogue is the web client's navigation, page for page.

The server validates a person's ``start_place`` and ``workspace_places`` against
``security/workspace.py`` (``PLACES``); the client lays the shell out from
``clients/web/src/app/navigation/modeNavigation.ts`` (``PRODUCT_MODES``) and
``workspacePlaces.ts`` (the administration pages). Client tests never read backend sources
(FF1), so the parity is checked from this side: same place ids, in the same order, each with
the same page address and the same permissions; the same administration pages; the same
capabilities that open them. The landing table lives on the server only: the client's role
composition registry carries no landing or shortlist.
"""

from __future__ import annotations

import re
from pathlib import Path

from eurogas_nexus.security.workspace import (
    ADMINISTRATION_CAPABILITIES,
    JOB_WORKSPACE_DEFAULTS,
    PLACES,
    PLACES_BY_ID,
)

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "clients" / "web" / "src"
MODE_NAVIGATION = WEB / "app" / "navigation" / "modeNavigation.ts"
WORKSPACE_PLACES = WEB / "app" / "navigation" / "workspacePlaces.ts"
EXPERIENCE_PROFILE = WEB / "app" / "experience" / "experienceProfile.ts"
ROLE_COMPOSITION = WEB / "app" / "experience" / "roleComposition.ts"

MODE_START = re.compile(r'^  \{\n    id: "(?P<mode>[a-z]+)",', re.MULTILINE)
TASK_START = re.compile(r'\{\s*id: "(?P<task>[a-z]+)",')


def _client_places() -> list[tuple[str, str, str | None, tuple[str, ...]]]:
    text = MODE_NAVIGATION.read_text(encoding="utf-8")
    block = text[text.index("export const PRODUCT_MODES") : text.index("const modeById")]
    starts = list(MODE_START.finditer(block))
    places = []
    for index, match in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(block)
        body = block[match.start() : end]
        tasks_body = body[body.index("tasks: [") :]
        task_starts = list(TASK_START.finditer(tasks_body))
        for position, task in enumerate(task_starts):
            stop = (
                task_starts[position + 1].start()
                if position + 1 < len(task_starts)
                else len(tasks_body)
            )
            entry = tasks_body[task.start() : stop]
            page = re.search(r'\bpage: "([a-z]+)"', entry)
            page_task = re.search(r'\bpageTask: "([a-z]+)"', entry)
            permissions = re.search(r"\bpermissions: \[([^\]]*)\]", entry)
            assert page, entry
            places.append(
                (
                    f"{match['mode']}.{task['task']}",
                    page.group(1),
                    page_task.group(1) if page_task else None,
                    tuple(re.findall(r'"([a-z_.]+)"', permissions.group(1))) if permissions else (),
                )
            )
    return places


def test_every_mode_task_is_a_place_with_the_same_address_and_permissions() -> None:
    client = _client_places()
    assert len(client) > 10
    server = [
        (place.place_id, place.page, place.page_task, place.permissions)
        for place in PLACES
        if not place.administration
    ]
    assert server == client


def test_the_administration_pages_and_what_opens_them_match() -> None:
    text = WORKSPACE_PLACES.read_text(encoding="utf-8")
    declared = re.search(r"export const ADMINISTRATION_PLACES = \[([^\]]*)\]", text)
    assert declared
    client = re.findall(r'"([a-z]+)"', declared.group(1))
    assert client == [place.place_id for place in PLACES if place.administration]
    profile = EXPERIENCE_PROFILE.read_text(encoding="utf-8")
    block = profile[profile.index("export const ADMINISTRATION_CAPABILITIES") :]
    block = block[: block.index("];")]
    assert set(re.findall(r'"([a-z_.]+)"', block)) == {
        item.value for item in ADMINISTRATION_CAPABILITIES
    }


def test_the_landing_table_is_the_servers_only() -> None:
    registry = ROLE_COMPOSITION.read_text(encoding="utf-8")
    assert not re.search(r"^\s+landing: ", registry, re.MULTILINE)
    assert not re.search(r"^\s+shortlist: ", registry, re.MULTILINE)
    assert "composedLanding" not in registry
    for layout in JOB_WORKSPACE_DEFAULTS.values():
        assert set(layout.places) <= set(PLACES_BY_ID)
