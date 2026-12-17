"""Replace a name for a test in every whole-book module that holds it.

A function looks a global name up in the module it is defined in. The whole-book engine
(``optimization/whole_book*.py``) and run (``application/whole_book_*.py``) are split across
several modules, each importing what it calls, so replacing ``solve`` or ``_highs`` on one
module leaves the copies the others hold untouched. A test that means "the run's ``solve``
is this" replaces it in each module of that side that holds the name, whichever module the
caller now lives in.
"""

from __future__ import annotations

from types import ModuleType
from typing import Any

import pytest

from eurogas_nexus.application import (
    whole_book_assemble,
    whole_book_assets,
    whole_book_endings,
    whole_book_run,
    whole_book_terms,
)
from eurogas_nexus.optimization import (
    whole_book,
    whole_book_arcs,
    whole_book_lp,
    whole_book_solution,
    whole_book_types,
)

ENGINE_MODULES: tuple[ModuleType, ...] = (
    whole_book,
    whole_book_arcs,
    whole_book_lp,
    whole_book_solution,
    whole_book_types,
)
RUN_MODULES: tuple[ModuleType, ...] = (
    whole_book_run,
    whole_book_assemble,
    whole_book_assets,
    whole_book_endings,
    whole_book_terms,
)


def _replace(
    monkeypatch: pytest.MonkeyPatch, modules: tuple[ModuleType, ...], name: str, value: Any
) -> None:
    holders = [module for module in modules if name in vars(module)]
    if not holders:
        raise AttributeError(f"no whole-book module holds {name!r}")
    for module in holders:
        monkeypatch.setattr(module, name, value)


def replace_in_engine(monkeypatch: pytest.MonkeyPatch, name: str, value: Any) -> None:
    """Replace ``name`` in every engine module (``optimization/whole_book*``) holding it."""

    _replace(monkeypatch, ENGINE_MODULES, name, value)


def replace_in_run(monkeypatch: pytest.MonkeyPatch, name: str, value: Any) -> None:
    """Replace ``name`` in every run module (``application/whole_book_*``) holding it."""

    _replace(monkeypatch, RUN_MODULES, name, value)
