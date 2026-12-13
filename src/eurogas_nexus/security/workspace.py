"""Each person's workspace: the start page and the pages that sit in it, in order.

Composition only, like the experience profile: a place a person may not open is never offered,
never stored and dropped when it is read, and the backend authorises every request on every page
whatever the workspace says. :data:`WORKSPACE_GRANTS_AUTHORITY` is ``False``.

Three layers decide what a person gets (owner, 2026-12-04):

1. the person's own choice (``start_place`` and ``workspace_places`` in their preferences);
2. their job's default: the organisation's ``job_workspaces`` setting where the administrator
   set one, else :data:`JOB_WORKSPACE_DEFAULTS` below, the one landing table;
3. the global fallback, :data:`GLOBAL_WORKSPACE` (the Board), or for a person without a
   commercial role :data:`ADMINISTRATION_WORKSPACE`.

A page left out of the workspace stays reachable from Ctrl K and from links on other pages: the
workspace decides the tabs and the landing, never what can be opened.

The place catalogue mirrors the web client's navigation (``clients/web/src/app/navigation/
modeNavigation.ts``: one place per mode task, ``<mode>.<task>``) plus the administration pages;
``tests/contract/test_workspace_place_catalogue.py`` keeps the two equal.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from eurogas_nexus.security.capabilities import (
    ASSIGNMENT_CAPABILITIES,
    COMMERCIAL_CAPABILITIES,
    Capability,
    FunctionalAssignment,
    build_experience_profile,
    capabilities_for_principal,
)
from eurogas_nexus.security.identity import AuthenticatedPrincipal

#: A workspace composes; it never grants.
WORKSPACE_GRANTS_AUTHORITY = False

#: Personal preference keys (``/api/me/preferences``).
START_PLACE_KEY = "start_place"
WORKSPACE_PLACES_KEY = "workspace_places"
WORKSPACE_PREFERENCE_KEYS = frozenset({START_PLACE_KEY, WORKSPACE_PLACES_KEY})

#: Organisation setting (``/api/settings/organisation``): job function -> its default.
JOB_WORKSPACES_SETTING = "job_workspaces"


@dataclass(frozen=True, slots=True)
class Place:
    """One page a workspace can hold.

    ``permissions``: any one of them opens a commercial place (none listed: any commercial
    identity). An administration place opens for an identity holding an administration
    capability (:data:`ADMINISTRATION_CAPABILITIES`).
    """

    place_id: str
    page: str
    page_task: str | None = None
    permissions: tuple[str, ...] = ()
    administration: bool = False


def _task(mode: str, task: str, page: str, page_task: str, *permissions: str) -> Place:
    return Place(f"{mode}.{task}", page, page_task, tuple(permissions))


#: Every place, in the client's navigation order. Mirrors ``PRODUCT_MODES`` (contract test).
PLACES: tuple[Place, ...] = (
    _task("opportunities", "board", "market", "board", "market.read"),
    _task("opportunities", "auctions", "market", "auctions", "market.read", "portfolio.read"),
    _task("opportunities", "netback", "market", "netback", "market.read", "portfolio.read"),
    _task("opportunities", "prices", "market", "curves", "market.read"),
    _task("opportunities", "network", "market", "network", "market.read"),
    _task("opportunities", "all", "scenario", "opportunities", "portfolio.read"),
    _task("operations", "gasday", "market", "operations", "portfolio.read"),
    _task("operations", "today", "market", "overview", "market.read"),
    _task("operations", "delivery", "contracts", "delivery", "portfolio.read"),
    _task(
        "operations", "nominations", "scenario", "nomination", "portfolio.read", "scenario.create"
    ),
    _task("operations", "storage", "scenario", "dispatch", "portfolio.read", "scenario.create"),
    _task("operations", "cargoes", "market", "cargoes", "market.read", "portfolio.read"),
    _task("book", "position", "contracts", "overview", "portfolio.read"),
    _task("book", "limits", "contracts", "exposure", "portfolio.read"),
    _task("book", "trades", "contracts", "trades", "portfolio.read"),
    _task("book", "close", "contracts", "deals", "portfolio.read"),
    _task("book", "review", "scenario", "review", "review.read", "review.record"),
    _task("contracts", "contracts", "contracts", "resources", "portfolio.read"),
    _task("analysis", "fundamentals", "research", "fundamentals", "market.read"),
    _task("analysis", "spreads", "research", "spreads", "market.read"),
    _task("analysis", "reports", "research", "reports", "market.read"),
    # The control plane: an administrator without a commercial role starts among these.
    Place("access", "access", administration=True),
    Place("sources", "sources", administration=True),
    Place("runtime", "runtime", administration=True),
)  # fmt: skip

PLACES_BY_ID: dict[str, Place] = {place.place_id: place for place in PLACES}

#: Capabilities that open the administration pages (the client's ``ADMINISTRATION_CAPABILITIES``
#: in ``app/experience/experienceProfile.ts``; the contract test keeps them equal).
ADMINISTRATION_CAPABILITIES: frozenset[Capability] = frozenset(
    {
        Capability.ACCESS_MANAGE,
        Capability.API_KEYS_MANAGE,
        Capability.PROVIDER_INGESTION_OPERATE,
        Capability.PROVIDER_BACKFILL_OPERATE,
        Capability.PROVIDER_CREDENTIAL_MANAGE,
        Capability.PROVIDER_CERTIFICATION_MANAGE,
    }
)


@dataclass(frozen=True, slots=True)
class WorkspaceLayout:
    """A start place and the ordered places of a workspace; the start is one of the places."""

    start_place: str
    places: tuple[str, ...]

    def to_payload(self) -> dict[str, object]:
        return {"start_place": self.start_place, "places": list(self.places)}


def _layout(start: str, *places: str) -> WorkspaceLayout:
    return WorkspaceLayout(start, (start, *places))


#: The one landing table: where each job function starts and the pages in its workspace. The
#: administrator can replace any row for the organisation (``job_workspaces``); the person's own
#: choice wins over both. Earlier this was ``ASSIGNMENT_HOME`` (one page each) beside a client
#: copy in ``roleComposition.ts``; both are gone.
JOB_WORKSPACE_DEFAULTS: dict[FunctionalAssignment, WorkspaceLayout] = {
    # The small desk's trader starts on the Board, the one screen beside the trading screen
    # (SMALL_DESK_PLAN step 4); Trades next, where every trade lands as it is done (D44). Where
    # the desk runs its own operations, the administrator sets the trader's start page to
    # Operations -> Gas day in Organisation.
    FunctionalAssignment.TRADER: _layout(
        "opportunities.board", "book.trades", "operations.gasday", "book.position", "book.limits",
        "book.close",
    ),
    # The analyst starts from the physical picture (owner, 2026-11-19).
    FunctionalAssignment.HQ_BUSINESS_ANALYST: _layout(
        "analysis.fundamentals", "analysis.spreads", "analysis.reports", "opportunities.board"
    ),
    FunctionalAssignment.QUANT_RESEARCHER: _layout(
        "analysis.spreads", "analysis.fundamentals", "analysis.reports", "opportunities.board"
    ),
    FunctionalAssignment.RISK_MANAGER: _layout(
        "book.limits", "book.position", "book.close", "book.review", "opportunities.board"
    ),
    FunctionalAssignment.FINANCE_SETTLEMENT: _layout(
        "book.limits", "book.position", "book.close", "operations.delivery", "contracts.contracts"
    ),
    FunctionalAssignment.LEGAL_COMPLIANCE: _layout(
        "book.review", "contracts.contracts", "analysis.reports"
    ),
    FunctionalAssignment.MANAGEMENT: _layout(
        "book.position", "book.limits", "book.review", "opportunities.board"
    ),
    FunctionalAssignment.REVIEWER_MANAGEMENT: _layout(
        "book.review", "book.limits", "book.position", "opportunities.board"
    ),
    FunctionalAssignment.DATA_OPERATOR: _layout("sources", "runtime"),
    FunctionalAssignment.PLATFORM_ADMINISTRATOR: _layout("access", "sources", "runtime"),
    FunctionalAssignment.ORIGINATOR: _layout(
        "opportunities.all", "opportunities.board", "contracts.contracts", "book.position"
    ),
    # Operations' one rolling timeline (stage 2), then delivery performance and the book.
    FunctionalAssignment.OPERATIONS: _layout(
        "operations.gasday", "operations.delivery", "book.position", "contracts.contracts"
    ),
}

#: With no job function (or none of its pages open to the person): the Board and the area tabs.
GLOBAL_WORKSPACE = _layout(
    "opportunities.board", "operations.gasday", "book.position", "book.limits", "book.close"
)
#: The global fallback for an identity without a commercial role.
ADMINISTRATION_WORKSPACE = _layout("sources", "runtime", "access")


class WorkspaceError(ValueError):
    """A workspace choice outside the catalogue, or one the person may not open."""


@dataclass(frozen=True, slots=True)
class PlaceAccess:
    """What one principal may open: the inputs of :meth:`can_open`, nothing else."""

    permissions: frozenset[str]
    commercial: bool
    administration: bool

    @classmethod
    def of(cls, principal: AuthenticatedPrincipal) -> PlaceAccess:
        from eurogas_nexus.security.authorization import permissions_for_principal

        capabilities = capabilities_for_principal(principal)
        return cls(
            permissions=frozenset(item.value for item in permissions_for_principal(principal)),
            commercial=bool(capabilities & COMMERCIAL_CAPABILITIES),
            administration=bool(capabilities & ADMINISTRATION_CAPABILITIES),
        )

    def can_open(self, place_id: str) -> bool:
        place = PLACES_BY_ID.get(place_id)
        if place is None:
            return False
        if place.administration:
            return self.administration
        if not self.commercial:
            return False
        return not place.permissions or bool(self.permissions & set(place.permissions))

    def offered(self) -> list[str]:
        """Every place this person may open, in catalogue order (what the editor offers)."""

        return [place.place_id for place in PLACES if self.can_open(place.place_id)]


# ------------------------------------------------------------------ validation


def _place_list(value: Any, what: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise WorkspaceError(f"{what} must be a non-empty list of pages")
    if len(value) > len(PLACES):
        raise WorkspaceError(f"{what} holds at most {len(PLACES)} pages")
    if any(not isinstance(item, str) for item in value):
        raise WorkspaceError(f"{what} must be a list of page ids")
    if len(set(value)) != len(value):
        raise WorkspaceError(f"{what} names a page twice")
    unknown = [item for item in value if item not in PLACES_BY_ID]
    if unknown:
        raise WorkspaceError(f"{unknown[0]!r} is not a page")
    return tuple(value)


def validate_personal_workspace(
    patch: Mapping[str, Any],
    stored: Mapping[str, Any],
    access: PlaceAccess,
    fallback: WorkspaceLayout | None,
) -> dict[str, Any]:
    """Check a preferences patch's ``start_place`` / ``workspace_places`` for one person.

    Refuses an unknown page, a page the person may not open, and a start page that is not one of
    the workspace's pages (the submitted list, else the stored one, else ``fallback``, the job's or
    the global default). ``null`` clears a choice. Returns the accepted entries of ``patch``.
    """

    accepted: dict[str, Any] = {}
    places: tuple[str, ...] | None
    if WORKSPACE_PLACES_KEY in patch:
        raw = patch[WORKSPACE_PLACES_KEY]
        if raw is None:
            places = None
            accepted[WORKSPACE_PLACES_KEY] = None
        else:
            places = _place_list(raw, WORKSPACE_PLACES_KEY)
            refused = [item for item in places if not access.can_open(item)]
            if refused:
                raise WorkspaceError(f"{refused[0]!r} is not a page you can open")
            accepted[WORKSPACE_PLACES_KEY] = list(places)
    else:
        kept = stored.get(WORKSPACE_PLACES_KEY)
        places = tuple(kept) if isinstance(kept, list) else None
    if places is None:
        places = fallback.places if fallback is not None else ()
    if START_PLACE_KEY in patch:
        start = patch[START_PLACE_KEY]
        if start is None:
            accepted[START_PLACE_KEY] = None
            return accepted
        if not isinstance(start, str) or start not in PLACES_BY_ID:
            raise WorkspaceError(f"{start!r} is not a page")
        if not access.can_open(start):
            raise WorkspaceError(f"{start!r} is not a page you can open")
    else:
        start = stored.get(START_PLACE_KEY)
    if isinstance(start, str) and start not in places:
        raise WorkspaceError("start_place must be one of the pages in workspace_places")
    if START_PLACE_KEY in patch:
        accepted[START_PLACE_KEY] = start
    return accepted


def _job_is_commercial(job: FunctionalAssignment) -> bool:
    return bool(ASSIGNMENT_CAPABILITIES[job] & COMMERCIAL_CAPABILITIES)


def validate_job_workspaces(value: Any) -> dict[str, dict[str, Any] | None]:
    """The organisation's job defaults: ``{JOB: {"start_place", "places"} | null}``.

    A job without a commercial role (data operator, platform administrator) starts among the
    administration pages. ``null`` puts the built-in default back for that job.
    """

    if not isinstance(value, Mapping) or not value:
        raise WorkspaceError(f"{JOB_WORKSPACES_SETTING} must map job functions to a workspace")
    accepted: dict[str, dict[str, Any] | None] = {}
    for key, entry in value.items():
        try:
            job = FunctionalAssignment(str(key))
        except ValueError as exc:
            raise WorkspaceError(f"{key!r} is not a job function") from exc
        if entry is None:
            accepted[job.value] = None
            continue
        if not isinstance(entry, Mapping) or set(entry) != {"start_place", "places"}:
            raise WorkspaceError(f"{job.value} must have start_place and places")
        places = _place_list(entry["places"], f"{job.value} places")
        start = entry["start_place"]
        if start not in places:
            raise WorkspaceError(f"{job.value}: the start page must be one of its pages")
        if not _job_is_commercial(job):
            business = [item for item in places if not PLACES_BY_ID[item].administration]
            if business:
                raise WorkspaceError(
                    f"{job.value} has no commercial role: {business[0]!r} is not offered"
                )
        accepted[job.value] = {"start_place": start, "places": list(places)}
    return accepted


# ------------------------------------------------------------------ resolution


def _stored_layout(entry: Any) -> WorkspaceLayout | None:
    """A stored job default, tolerated only when it still reads as one."""

    if not isinstance(entry, Mapping):
        return None
    places = entry.get("places")
    start = entry.get("start_place")
    if not isinstance(places, list) or not all(isinstance(item, str) for item in places):
        return None
    if not isinstance(start, str) or start not in places:
        return None
    return WorkspaceLayout(start, tuple(places))


def job_defaults(organisation_value: Any = None) -> dict[str, WorkspaceLayout]:
    """Every job function's default: the organisation's where set, else the built-in one."""

    overrides = organisation_value if isinstance(organisation_value, Mapping) else {}
    table: dict[str, WorkspaceLayout] = {}
    for job, built_in in JOB_WORKSPACE_DEFAULTS.items():
        table[job.value] = _stored_layout(overrides.get(job.value)) or built_in
    return table


def job_function_of(principal: AuthenticatedPrincipal) -> FunctionalAssignment | None:
    """The job function whose default applies: the first declared one the role supports."""

    profile = build_experience_profile(principal)
    if profile.declared_job_functions and profile.functional_assignments:
        return profile.functional_assignments[0]
    return None


@dataclass(frozen=True, slots=True)
class EffectiveWorkspace:
    """What takes effect for one person, and where each part came from."""

    start_place: str | None
    places: tuple[str, ...]
    #: ``personal``, ``job`` or ``global``: where the start place came from.
    source: str
    job_function: str | None
    job_default: WorkspaceLayout | None
    offered: tuple[str, ...]

    def page_address(self) -> tuple[str, str | None] | None:
        """The start place as a page address (``workspace``, ``task``)."""

        place = PLACES_BY_ID.get(self.start_place or "")
        return (place.page, place.page_task) if place else None

    def to_payload(self) -> dict[str, object]:
        return {
            "start_place": self.start_place,
            "places": list(self.places),
            "source": self.source,
            "job_function": self.job_function,
            "job_default": self.job_default.to_payload() if self.job_default else None,
            "offered": list(self.offered),
            "grants_authority": WORKSPACE_GRANTS_AUTHORITY,
        }


def _openable(items: Iterable[str], access: PlaceAccess) -> tuple[str, ...]:
    return tuple(dict.fromkeys(item for item in items if access.can_open(item)))


def resolve_workspace(
    access: PlaceAccess,
    personal: Mapping[str, Any],
    job: FunctionalAssignment | None,
    organisation_job_workspaces: Any = None,
) -> EffectiveWorkspace:
    """The person's choice over the job default over the global fallback, page by page.

    Pages the person may no longer open drop out wherever they came from; a workspace left with
    nothing falls back a layer. The start place is the first of the person's, the job's and the
    global start that is in the workspace, else the workspace's first page.
    """

    job_default = job_defaults(organisation_job_workspaces).get(job.value) if job else None
    fallback = GLOBAL_WORKSPACE if access.commercial else ADMINISTRATION_WORKSPACE
    stored_places = personal.get(WORKSPACE_PLACES_KEY)
    layers: list[tuple[str, tuple[str, ...]]] = []
    if isinstance(stored_places, list):
        layers.append(("personal", _openable(stored_places, access)))
    if job_default is not None:
        layers.append(("job", _openable(job_default.places, access)))
    layers.append(("global", _openable(fallback.places, access)))
    places: tuple[str, ...] = ()
    for _, candidate in layers:
        if candidate:
            places = candidate
            break
    starts: list[tuple[str, object]] = [("personal", personal.get(START_PLACE_KEY))]
    if job_default is not None:
        starts.append(("job", job_default.start_place))
    starts.append(("global", fallback.start_place))
    start: str | None = None
    source = "global"
    for origin, candidate in starts:
        if isinstance(candidate, str) and candidate in places:
            start, source = candidate, origin
            break
    if start is None and places:
        start = places[0]
        source = next(origin for origin, candidate in layers if candidate == places)
    return EffectiveWorkspace(
        start_place=start,
        places=places,
        source=source,
        job_function=job.value if job else None,
        job_default=job_default,
        offered=tuple(access.offered()),
    )


def workspace_for(
    principal: AuthenticatedPrincipal,
    personal: Mapping[str, Any],
    organisation_job_workspaces: Any = None,
) -> EffectiveWorkspace:
    """:func:`resolve_workspace` for one authenticated principal."""

    return resolve_workspace(
        PlaceAccess.of(principal),
        personal,
        job_function_of(principal),
        organisation_job_workspaces,
    )


def fallback_layout(
    access: PlaceAccess,
    job: FunctionalAssignment | None,
    organisation_job_workspaces: Any = None,
) -> WorkspaceLayout:
    """What the person's workspace is when they have chosen nothing (the job's, else global)."""

    effective = resolve_workspace(access, {}, job, organisation_job_workspaces)
    return WorkspaceLayout(effective.start_place or "", effective.places)
