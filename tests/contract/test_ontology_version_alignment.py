"""Ontology version and OWL/GRM parity contract tests.

The ontology carries its own semantic version (``current_ontology_version``), bumped when
its meaning changes; it does not follow application releases.
"""

from pathlib import Path

from eurogas_nexus.domain.ontology.semantic_kernel import current_ontology_version
from eurogas_nexus.domain.ontology.vocabulary import GRM_PROCESSES, GRM_ROLES

ROOT = Path(__file__).resolve().parents[2]
CANONICAL_VERSION = current_ontology_version().label().removeprefix("v")


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def test_owl_ttl_version_is_canonical() -> None:
    ttl = _read("docs/ontology/eurogas-nexus-grm.ttl")

    assert f'owl:versionInfo "{CANONICAL_VERSION}"' in ttl


def test_grm_role_identifiers_match_turtle() -> None:
    ttl = _read("docs/ontology/eurogas-nexus-grm.ttl")

    for role in GRM_ROLES:
        assert f":{role} " in ttl


def test_grm_process_identifiers_match_turtle() -> None:
    ttl = _read("docs/ontology/eurogas-nexus-grm.ttl")

    for process in GRM_PROCESSES:
        assert f":{process} " in ttl
