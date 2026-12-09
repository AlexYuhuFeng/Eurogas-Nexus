"""REMIT Inside-Information & Regulated Infrastructure Chinese Wall Enforcement.

European integrated energy groups (operating both regulated TSO/storage/LNG infrastructure
and proprietary gas trading desks) must enforce strict information barriers under EU REMIT
(Regulation (EU) 1227/2011) and the Gas Unbundling Directives (2009/73/EC & (EU) 2024/1789).

Data scopes carry wall memberships using the ``WALL:<wall_id>`` prefix:
- ``WALL:REGULATED_INFRA`` — Regulated TSO/SSO/LSO personnel with pre-publication asset data.
- ``WALL:PROP_TRADING`` — Proprietary trading desk personnel.
- ``WALL:REMIT_INSIDE_INFO`` — Authorized insiders cleared to view pre-disclosure UMM drafts.

Fail-closed rules:
1. A principal cannot simultaneously hold mutually exclusive walls (``REGULATED_INFRA`` and
   ``PROP_TRADING``) without triggering an explicit compliance violation.
2. Accessing a wall-restricted resource requires explicit membership in that wall (a wildcard
   ``*`` commercial scope NEVER bypasses a Chinese Wall barrier).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

WALL_PREFIX = "WALL:"

WALL_REGULATED_INFRA = "REGULATED_INFRA"
WALL_PROP_TRADING = "PROP_TRADING"
WALL_REMIT_INSIDE_INFO = "REMIT_INSIDE_INFO"

#: Mutually exclusive Chinese Wall pairs under EU energy unbundling & REMIT.
MUTUALLY_EXCLUSIVE_WALLS: tuple[tuple[str, str, str], ...] = (
    (
        WALL_REGULATED_INFRA,
        WALL_PROP_TRADING,
        "EU gas unbundling & REMIT forbid simultaneous access to regulated infrastructure "
        "non-public operations and proprietary trading desks.",
    ),
)


@dataclass(frozen=True, slots=True)
class ChineseWallDecision:
    """Result of evaluating a Chinese Wall barrier check."""

    allowed: bool
    code: str
    wall: str
    principal_walls: tuple[str, ...]
    message: str


def extract_walls(identity: Any) -> frozenset[str]:
    """Extract normalized ``WALL:<id>`` memberships from ``identity.data_scopes``."""

    scopes = getattr(identity, "data_scopes", ()) or ()
    walls: set[str] = set()
    for raw in scopes:
        text = str(raw).strip()
        if text.upper().startswith(WALL_PREFIX):
            wall_id = text[len(WALL_PREFIX) :].strip().upper()
            if wall_id:
                walls.add(wall_id)
    return frozenset(walls)


def wall_membership_conflicts(identity: Any) -> list[dict[str, str]]:
    """Detect conflicting Chinese Wall memberships on a single principal."""

    held = extract_walls(identity)
    conflicts: list[dict[str, str]] = []
    for left, right, message in MUTUALLY_EXCLUSIVE_WALLS:
        if left in held and right in held:
            conflicts.append(
                {
                    "code": "chinese_wall_conflict",
                    "left": f"{WALL_PREFIX}{left}",
                    "right": f"{WALL_PREFIX}{right}",
                    "message": message,
                }
            )
    return conflicts


def check_chinese_wall(identity: Any, required_wall: str) -> ChineseWallDecision:
    """Evaluate whether ``identity`` may cross into ``required_wall``.

    Wildcard ``*`` scopes never grant Chinese Wall clearance; explicit ``WALL:<id>``
    membership is required and must be free of mutually exclusive wall conflicts.
    """

    target = required_wall.strip().upper()
    if target.startswith(WALL_PREFIX):
        target = target[len(WALL_PREFIX) :]
    held = extract_walls(identity)
    sorted_held = tuple(sorted(held))

    conflicts = wall_membership_conflicts(identity)
    if conflicts:
        return ChineseWallDecision(
            allowed=False,
            code="chinese_wall_conflict",
            wall=target,
            principal_walls=sorted_held,
            message=conflicts[0]["message"],
        )

    # Explicitly refuse proprietary traders touching regulated infra non-public resources.
    for left, right, message in MUTUALLY_EXCLUSIVE_WALLS:
        if (target == left and right in held) or (target == right and left in held):
            return ChineseWallDecision(
                allowed=False,
                code="chinese_wall_barrier",
                wall=target,
                principal_walls=sorted_held,
                message=message,
            )

    if target not in held:
        return ChineseWallDecision(
            allowed=False,
            code="chinese_wall_clearance_required",
            wall=target,
            principal_walls=sorted_held,
            message=(
                f"Access to {WALL_PREFIX}{target} requires explicit Chinese Wall clearance; "
                "wildcard scopes do not cross REMIT/unbundling barriers."
            ),
        )

    return ChineseWallDecision(
        allowed=True,
        code="ok",
        wall=target,
        principal_walls=sorted_held,
        message="Cleared.",
    )
