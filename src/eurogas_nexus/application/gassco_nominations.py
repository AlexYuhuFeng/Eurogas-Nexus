"""Gassco exit nominations: store the published figures and read the day's latest.

Storage keeps a row only when the figure for an exit point and gas day changes, so the table
is the day's revisions (``db/models/gassco_nominations``). The read returns, per exit point,
the latest figure of a gas day, the figure it replaced and the previous gas day's last
figure: what moved today, and against yesterday.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from eurogas_nexus.db.models.gassco_nominations import GasscoExitNominationRecord as Row
from eurogas_nexus.ingestion.gassco_nominations_feed import ExitNomination

SOURCE_SYSTEM = "GASSCO"
ATTRIBUTION = "Source: Gassco"


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _record_id(item: ExitNomination) -> str:
    key = f"{item.gas_day.isoformat()}|{item.exit_point}|{item.published_at_utc.isoformat()}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def store_exit_nominations(
    session: Session,
    nominations: Iterable[ExitNomination],
    *,
    now: datetime,
    source_reference: str,
) -> dict[str, int]:
    """Add a row for each figure that is new or differs from the last one stored.

    ``inserted``: the first figure held for that point and gas day; ``revised``: a later
    figure that differs from the last; ``unchanged``: the same figure, or one published no
    later than the figure already held.
    """

    counts = {"inserted": 0, "revised": 0, "unchanged": 0}
    for item in nominations:
        held = session.execute(
            select(Row)
            .where(Row.gas_day == item.gas_day, Row.exit_point == item.exit_point)
            .order_by(Row.published_at_utc.desc())
            .limit(1)
        ).scalar_one_or_none()
        if held is not None and (
            held.nomination == item.nomination
            or _utc(held.published_at_utc) >= item.published_at_utc
        ):
            counts["unchanged"] += 1
            continue
        session.add(Row(
            record_id=_record_id(item),
            gas_day=item.gas_day,
            exit_point=item.exit_point,
            is_total=item.is_total,
            nomination=item.nomination,
            value_text=item.value_text,
            unit=item.unit,
            published_at_utc=item.published_at_utc,
            source_system=SOURCE_SYSTEM,
            source_reference=source_reference[:160],
            ingested_at_utc=now,
        ))
        session.flush()
        counts["revised" if held is not None else "inserted"] += 1
    return counts


def _latest_two(rows: list[Row]) -> dict[str, list[Row]]:
    by_point: dict[str, list[Row]] = {}
    for row in sorted(rows, key=lambda r: _utc(r.published_at_utc), reverse=True):
        held = by_point.setdefault(row.exit_point, [])
        if len(held) < 2:
            held.append(row)
    return by_point


def load_exit_nominations(session: Session, *, gas_day: date | None = None) -> list[dict[str, Any]]:
    """The latest figure per exit point for a gas day (default: the newest day held).

    Exit points by size, Gassco's own total last. ``previous_nomination`` is the figure this
    one replaced on the same gas day and ``previous_day_nomination`` the last figure of the
    gas day before; each is None when none is held, never 0.
    """

    day = gas_day or session.execute(select(func.max(Row.gas_day))).scalar()
    if day is None:
        return []
    today = _latest_two(list(session.execute(select(Row).where(Row.gas_day == day)).scalars()))
    before = _latest_two(list(
        session.execute(select(Row).where(Row.gas_day == day - timedelta(days=1))).scalars()
    ))
    rows: list[dict[str, Any]] = []
    for point, held in today.items():
        latest = held[0]
        replaced = held[1].nomination if len(held) > 1 else None
        prior_day = before[point][0].nomination if point in before else None
        rows.append({
            "gas_day": latest.gas_day.isoformat(),
            "exit_point": point,
            "is_total": bool(latest.is_total),
            "nomination": latest.nomination,
            "unit": latest.unit,
            "published_at_utc": _utc(latest.published_at_utc).isoformat(),
            "previous_nomination": replaced,
            "change": None if replaced is None else round(latest.nomination - replaced, 6),
            "previous_day_nomination": prior_day,
            "day_on_day": (
                None if prior_day is None else round(latest.nomination - prior_day, 6)
            ),
            "source_system": latest.source_system,
            "source_reference": latest.source_reference,
            "attribution": ATTRIBUTION,
        })
    rows.sort(key=lambda r: (r["is_total"], -r["nomination"], r["exit_point"]))
    return rows
