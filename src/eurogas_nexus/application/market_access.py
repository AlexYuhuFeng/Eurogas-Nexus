"""The organisation's market access, as the ETRM's list says it (WB-12).

Where the organisation is registered to act (TSOs, LNG terminals, storage operators, hubs,
platforms) and who it has onboarded is kept outside this platform: the ETRM is its record.
The ``etrm.market_access.v1`` import (``application/import_contracts.py``) lands a read copy
in ``erp_references`` under the kind ``access``; this module reads that copy and answers
whether an access is in force on a gas day. Nothing here is edited from a screen, and nothing
registers, applies or onboards anywhere.

The whole-book run plans only on access in force: hub trades at the hubs listed, new capacity
with the TSOs listed, what a terminal offers at the terminals listed. A kind with no row
recorded is not limited, and the run says so: an empty list is never read as "no access
anywhere". What the firm already holds (a booking, a slot, a contract) is a position, not an
access, and is planned whatever the list says.

组织的市场准入（TSO、接收站、储气、枢纽、平台、交易对手）：ETRM 为准，此处只读其导入副本。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from eurogas_nexus.reference_data.outage_aliases import name_key

KINDS = ("tso", "terminal", "storage", "hub", "platform", "counterparty")
STATUSES = ("active", "pending", "suspended", "ended")
#: The kind the read copy is kept under in ``erp_references``.
REFERENCE_KIND = "access"
#: The kinds the whole-book run plans on; the others are kept and shown.
PLANNED_KINDS = ("hub", "tso", "terminal")

_WHY = {
    "missing": "not on the access list",
    "pending": "access pending",
    "suspended": "access suspended",
    "ended": "access ended",
    "not_started": "access not in force yet",
    "expired": "access no longer in force",
}


def _day(value: Any) -> date | None:
    return date.fromisoformat(str(value)) if value else None


@dataclass(frozen=True, slots=True)
class Access:
    """One row of the list, as imported."""

    access_id: str
    system: str
    kind: str
    party: str
    status: str
    valid_from: date | None = None
    valid_to: date | None = None
    party_name: str = ""
    reference: str = ""
    changed_at: datetime | None = None

    def state(self, on: date) -> str:
        """``in_force`` on gas day ``on``, or why not (a key of the reasons said)."""

        if self.status != "active":
            return self.status
        if self.valid_from is not None and on < self.valid_from:
            return "not_started"
        if self.valid_to is not None and on > self.valid_to:
            return "expired"
        return "in_force"

    def as_dict(self, on: date) -> dict[str, Any]:
        return {
            "access_id": self.access_id,
            "system": self.system,
            "kind": self.kind,
            "party": self.party,
            "party_name": self.party_name or None,
            "status": self.status,
            "state": self.state(on),
            "valid_from": self.valid_from.isoformat() if self.valid_from else None,
            "valid_to": self.valid_to.isoformat() if self.valid_to else None,
            "reference": self.reference or None,
            "changed_at_utc": self.changed_at.isoformat() if self.changed_at else None,
        }


class AccessList:
    """The rows held, and whether an access is in force on a gas day."""

    def __init__(self, rows: Iterable[Access] = ()) -> None:
        self.rows: tuple[Access, ...] = tuple(rows)
        self._by: dict[tuple[str, str], list[Access]] = {}
        for row in self.rows:
            for name in {row.party, row.party_name}:
                if name_key(name):
                    self._by.setdefault((row.kind, name_key(name)), []).append(row)
        self._kinds = {row.kind for row in self.rows}

    def recorded(self, kind: str) -> bool:
        """Whether the list holds any row of the kind; a kind not recorded is not limited."""

        return kind in self._kinds

    def not_recorded(self, kinds: Iterable[str] = PLANNED_KINDS) -> list[str]:
        return [kind for kind in kinds if kind not in self._kinds]

    def state(self, kind: str, names: str | Iterable[str], on: date) -> str:
        """``in_force`` when the kind is not recorded or any of ``names`` is in force on the
        gas day; else the reason of the nearest row, ``missing`` when none is listed.

        ``names`` are the ways the party is named here (a terminal's id and its name; each
        TSO a leg names when two share a point): one of them in force is enough.
        """

        if kind not in self._kinds:
            return "in_force"
        wanted = [names] if isinstance(names, str) else list(names)
        found = [row for name in wanted for row in self._by.get((kind, name_key(name)), [])]
        states = [row.state(on) for row in found]
        if "in_force" in states:
            return "in_force"
        for reason in ("suspended", "pending", "not_started", "expired", "ended"):
            if reason in states:
                return reason
        return "missing"

    def open(self, kind: str, names: str | Iterable[str], on: date) -> bool:
        return self.state(kind, names, on) == "in_force"

    @staticmethod
    def said(state: str) -> str:
        """The reason in words, as a plan's note says it."""

        return _WHY.get(state, _WHY["missing"])

    def digest_rows(self) -> list[tuple[str, ...]]:
        """What the plan depends on, for the digest a changed list runs the book again by."""

        return sorted(
            (
                row.system,
                row.access_id,
                row.kind,
                name_key(row.party),
                name_key(row.party_name),
                row.status,
                str(row.valid_from or ""),
                str(row.valid_to or ""),
            )
            for row in self.rows
            if row.kind in PLANNED_KINDS
        )


def read_access(session) -> AccessList:
    """The read copy of the list (every system's rows; normally one system sends it)."""

    from eurogas_nexus.db.models import ErpReferenceRecord

    rows = []
    for record in (
        session.query(ErpReferenceRecord)
        .filter(ErpReferenceRecord.kind == REFERENCE_KIND)
        .order_by(ErpReferenceRecord.reference_id)
    ):
        fields = record.fields or {}
        if fields.get("kind") not in KINDS or fields.get("status") not in STATUSES:
            continue
        rows.append(
            Access(
                access_id=record.external_id,
                system=record.system,
                kind=str(fields["kind"]),
                party=str(fields.get("party") or ""),
                status=str(fields["status"]),
                valid_from=_day(fields.get("valid_from")),
                valid_to=_day(fields.get("valid_to")),
                party_name=str(fields.get("party_name") or ""),
                reference=str(fields.get("reference") or ""),
                changed_at=record.last_changed_at_utc,
            )
        )
    return AccessList(rows)


def _known_names() -> dict[str, set[str]]:
    """The hubs and operators the shipped network names, to check a row's name against."""

    from eurogas_nexus.reference_data.network_adjacency import shipped_market_area_graph

    graph = shipped_market_area_graph()
    return {
        "hub": {name_key(code) for code in graph.hub_codes},
        "tso": {name_key(name) for name in graph.operator_names.values()},
    }


def access_document(session, today: date) -> dict[str, Any]:
    """The list for the Settings screen: every row with its state on today's gas day.

    ``recognised`` says whether a hub's code or a TSO's name (either of the row's two names)
    is one the shipped network uses: the plan looks an operator up by that name, so a row
    under another spelling limits nothing it was meant to open. ``None`` where the platform
    holds no list of names to check against (terminals, storage, platforms, counterparties).
    """

    held = read_access(session)
    known = _known_names()

    def recognised(row: Access) -> bool | None:
        names = known.get(row.kind)
        if names is None:
            return None
        return any(name_key(name) in names for name in (row.party, row.party_name) if name)

    order = {kind: index for index, kind in enumerate(KINDS)}
    rows = sorted(
        held.rows, key=lambda row: (order[row.kind], name_key(row.party_name or row.party))
    )
    changed = [row.changed_at for row in rows if row.changed_at is not None]
    return {
        "gas_day": today.isoformat(),
        "rows": [{**row.as_dict(today), "recognised": recognised(row)} for row in rows],
        "systems": sorted({row.system for row in rows}),
        "changed_at_utc": max(changed).isoformat() if changed else None,
        #: The kinds the plan is limited by, and those it is not for want of any row.
        "planned": [kind for kind in PLANNED_KINDS if held.recorded(kind)],
        "not_recorded": held.not_recorded(),
        "contract_id": "etrm.market_access.v1",
    }


__all__ = [
    "KINDS",
    "PLANNED_KINDS",
    "REFERENCE_KIND",
    "STATUSES",
    "Access",
    "AccessList",
    "access_document",
    "read_access",
]
