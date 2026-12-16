"""Alert grouping, materiality dead-band, and cooldown hysteresis for desk notices.

Pure domain module (zero DB/HTTP dependencies):
- Collapses cascading hub/feed alerts sharing the same ``root_cause_key`` into a
  single trader-first ``GroupedDeskNotice``.
- Suppresses sub-threshold noise below ``AlertPolicy(min_abs_pnl_eur, min_volume_mwh)``
  and duplicate re-fires inside ``cooldown_seconds``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any


def _require_finite(name: str, value: Any) -> float:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return num


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


@dataclass(frozen=True)
class AlertCandidate:
    """Single candidate alert prior to root-cause grouping and hysteresis."""

    alert_id: str
    root_cause_key: str
    hub: str
    pnl_impact_eur: float
    volume_mwh: float
    emitted_at_utc: datetime
    summary: str


@dataclass(frozen=True)
class AlertPolicy:
    """Materiality dead-band and cooldown hysteresis policy for desk alerts."""

    min_abs_pnl_eur: float = 5_000.0
    min_volume_mwh: float = 500.0
    cooldown_seconds: float = 1800.0

    def __post_init__(self) -> None:
        if _require_finite("min_abs_pnl_eur", self.min_abs_pnl_eur) < 0.0:
            raise ValueError("min_abs_pnl_eur must be non-negative")
        if _require_finite("min_volume_mwh", self.min_volume_mwh) < 0.0:
            raise ValueError("min_volume_mwh must be non-negative")
        if _require_finite("cooldown_seconds", self.cooldown_seconds) < 0.0:
            raise ValueError("cooldown_seconds must be non-negative")


@dataclass(frozen=True)
class GroupedDeskNotice:
    """Deduplicated, root-cause grouped notice ready for trader display."""

    root_cause_key: str
    alert_ids: tuple[str, ...]
    hubs: tuple[str, ...]
    alert_count: int
    total_pnl_impact_eur: float
    max_abs_pnl_impact_eur: float
    total_volume_mwh: float
    first_emitted_at_utc: datetime
    last_emitted_at_utc: datetime
    headline: str
    summaries: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "root_cause_key": self.root_cause_key,
            "alert_ids": list(self.alert_ids),
            "hubs": list(self.hubs),
            "alert_count": self.alert_count,
            "total_pnl_impact_eur": self.total_pnl_impact_eur,
            "max_abs_pnl_impact_eur": self.max_abs_pnl_impact_eur,
            "total_volume_mwh": self.total_volume_mwh,
            "first_emitted_at_utc": self.first_emitted_at_utc.isoformat(),
            "last_emitted_at_utc": self.last_emitted_at_utc.isoformat(),
            "headline": self.headline,
            "summaries": list(self.summaries),
        }


@dataclass(frozen=True)
class SuppressedAlert:
    """Audit record of a suppressed alert candidate and its suppression reason."""

    alert_id: str
    root_cause_key: str
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "alert_id": self.alert_id,
            "root_cause_key": self.root_cause_key,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class AlertGroupingResult:
    """Grouped desk notices, suppressed audit list, and updated cooldown state."""

    notices: tuple[GroupedDeskNotice, ...]
    suppressed: tuple[SuppressedAlert, ...]
    updated_last_emitted_by_root_cause: dict[str, datetime]
    total_candidates: int
    emitted_notice_count: int
    suppressed_count: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "notices": [n.as_dict() for n in self.notices],
            "suppressed": [s.as_dict() for s in self.suppressed],
            "updated_last_emitted_by_root_cause": {
                k: v.isoformat()
                for k, v in sorted(self.updated_last_emitted_by_root_cause.items())
            },
            "total_candidates": self.total_candidates,
            "emitted_notice_count": self.emitted_notice_count,
            "suppressed_count": self.suppressed_count,
        }


def group_and_suppress_alerts(
    candidates: Sequence[AlertCandidate],
    policy: AlertPolicy | None = None,
    *,
    prior_emitted_by_root_cause: Mapping[str, datetime] | None = None,
) -> AlertGroupingResult:
    """Group cascading alerts by ``root_cause_key`` and suppress noise/cooldown duplicates.

    1. Candidates within an active cooldown window from ``prior_emitted_by_root_cause``
       are suppressed with ``reason="cooldown_active"``.
    2. Remaining candidates are grouped by ``root_cause_key``. If the group's
       aggregate absolute PnL impact is below ``policy.min_abs_pnl_eur`` AND its
       total volume is below ``policy.min_volume_mwh``, all candidates in that
       group are suppressed with ``reason="below_materiality_threshold"``.
    3. Material groups emit one ``GroupedDeskNotice`` sorted by impact (largest first)
       and advance ``updated_last_emitted_by_root_cause[root_cause_key]``.
    """

    active_policy = policy if policy is not None else AlertPolicy()
    prior_map: dict[str, datetime] = {
        key: _as_utc(ts) for key, ts in (prior_emitted_by_root_cause or {}).items()
    }
    updated_last_emitted: dict[str, datetime] = dict(prior_map)

    by_root: dict[str, list[AlertCandidate]] = {}
    for cand in candidates:
        _require_finite(f"pnl_impact_eur[{cand.alert_id}]", cand.pnl_impact_eur)
        vol = _require_finite(f"volume_mwh[{cand.alert_id}]", cand.volume_mwh)
        if vol < 0.0:
            raise ValueError(f"volume_mwh for {cand.alert_id!r} must be non-negative")
        by_root.setdefault(cand.root_cause_key, []).append(cand)

    notices: list[GroupedDeskNotice] = []
    suppressed: list[SuppressedAlert] = []

    for root_cause_key in sorted(by_root):
        ordered = sorted(
            by_root[root_cause_key],
            key=lambda c: (_as_utc(c.emitted_at_utc), c.alert_id),
        )
        prior_ts = prior_map.get(root_cause_key)

        eligible: list[AlertCandidate] = []
        for cand in ordered:
            emitted_ts = _as_utc(cand.emitted_at_utc)
            if (
                prior_ts is not None
                and active_policy.cooldown_seconds > 0.0
                and (emitted_ts - prior_ts).total_seconds() < active_policy.cooldown_seconds
            ):
                suppressed.append(
                    SuppressedAlert(
                        alert_id=cand.alert_id,
                        root_cause_key=root_cause_key,
                        reason="cooldown_active",
                    )
                )
            else:
                eligible.append(cand)

        if not eligible:
            continue

        total_pnl = sum(c.pnl_impact_eur for c in eligible)
        sum_abs_pnl = sum(abs(c.pnl_impact_eur) for c in eligible)
        max_abs_pnl = max(abs(c.pnl_impact_eur) for c in eligible)
        total_vol = sum(c.volume_mwh for c in eligible)

        is_material = (
            max(abs(total_pnl), sum_abs_pnl) >= active_policy.min_abs_pnl_eur
            or total_vol >= active_policy.min_volume_mwh
        )
        if not is_material:
            for cand in eligible:
                suppressed.append(
                    SuppressedAlert(
                        alert_id=cand.alert_id,
                        root_cause_key=root_cause_key,
                        reason="below_materiality_threshold",
                    )
                )
            continue

        hubs = tuple(sorted({c.hub for c in eligible if c.hub}))
        first_ts = _as_utc(eligible[0].emitted_at_utc)
        last_ts = _as_utc(eligible[-1].emitted_at_utc)
        hub_label = ", ".join(hubs) if hubs else "multi-hub"
        headline = (
            f"[{root_cause_key}] {len(eligible)} alert(s) across {hub_label}: "
            f"PnL {total_pnl:+,.0f} EUR, volume {total_vol:,.0f} MWh"
        )
        notices.append(
            GroupedDeskNotice(
                root_cause_key=root_cause_key,
                alert_ids=tuple(c.alert_id for c in eligible),
                hubs=hubs,
                alert_count=len(eligible),
                total_pnl_impact_eur=total_pnl,
                max_abs_pnl_impact_eur=max_abs_pnl,
                total_volume_mwh=total_vol,
                first_emitted_at_utc=first_ts,
                last_emitted_at_utc=last_ts,
                headline=headline,
                summaries=tuple(c.summary for c in eligible),
            )
        )
        updated_last_emitted[root_cause_key] = last_ts

    notices.sort(
        key=lambda n: (
            -max(abs(n.total_pnl_impact_eur), n.max_abs_pnl_impact_eur),
            -n.total_volume_mwh,
            n.root_cause_key,
        )
    )

    return AlertGroupingResult(
        notices=tuple(notices),
        suppressed=tuple(suppressed),
        updated_last_emitted_by_root_cause=updated_last_emitted,
        total_candidates=len(candidates),
        emitted_notice_count=len(notices),
        suppressed_count=len(suppressed),
    )


__all__ = [
    "AlertCandidate",
    "AlertGroupingResult",
    "AlertPolicy",
    "GroupedDeskNotice",
    "SuppressedAlert",
    "group_and_suppress_alerts",
]
