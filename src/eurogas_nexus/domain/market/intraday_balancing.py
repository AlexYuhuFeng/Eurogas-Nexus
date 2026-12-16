"""Within-day hourly imbalance and TSO linepack tolerance rules (TTF / THE / NBP).

Complements daily whole-book cut-offs (``WB-17`` / ``WB-18``) with European TSO within-day
hourly balancing mechanics:

* **THE (Germany — Trading Hub Europe)**: hourly cumulative imbalance against the contractual
  tolerance band (``±tolerance_pct`` of daily entry/exit, e.g. 7.5% WDO/flexibility band)
  with within-day flexibility charge (``flexibility_fee_eur_mwh``) on hourly exceedances.
* **TTF (Netherlands — GTS POS / SBS)**: tracks shipper hourly Portfolio Imbalance Signal
  (``POS``) against the GTS System Balance Signal (``SBS`` zone: ``dark_green``,
  ``light_green``, ``yellow``, ``orange``, ``red``) and flags mandatory within-day balancing
  intervention when the shipper aggravates a stressed system zone.
* **NBP (UK — National Gas OCM / Linepack)**: tracks cumulative within-day entry vs. exit
  against linepack operating envelope and computes end-of-day System Marginal Buy / Sell
  (``SBP`` / ``SSP``) cash-out exposure.

Pure domain analytics: no DB, no HTTP, no clock. Advisory only (``AGENTS.md`` Rule 8).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

# Deliberately limited to the three European TSO intraday balancing rulebooks implemented here
# (THE WDO tolerance, TTF GTS POS/SBS, NBP National Gas OCM); not a general hub list.
TsoRegime = Literal["THE", "TTF", "NBP"]
GtsSbsZone = Literal["dark_green", "light_green", "yellow", "orange", "red"]


@dataclass(frozen=True, slots=True)
class HourlyProfilePoint:
    """One gas-day hour's scheduled entry and exit energy (MWh)."""

    hour_index: int  # 0..23 (or 0..22 / 0..24 on DST transition days)
    entry_mwh: float
    exit_mwh: float

    def __post_init__(self) -> None:
        if self.hour_index < 0 or self.hour_index > 24:
            raise ValueError("hour_index must be in [0, 24]")
        if not math.isfinite(self.entry_mwh) or self.entry_mwh < 0.0:
            raise ValueError("entry_mwh must be finite and non-negative")
        if not math.isfinite(self.exit_mwh) or self.exit_mwh < 0.0:
            raise ValueError("exit_mwh must be finite and non-negative")


@dataclass(frozen=True, slots=True)
class IntradayBalancingRule:
    """Explicit TSO within-day tolerance and charge parameters (never fabricated)."""

    regime: TsoRegime
    hourly_tolerance_pct: float = 0.075  # e.g. 7.5% of daily volume for THE WDO
    hourly_tolerance_floor_mwh: float = 0.0
    within_day_charge_per_mwh: float = 0.0  # THE flexibility fee / GTS WDO fee
    eod_long_cashout_price: float | None = None
    eod_short_cashout_price: float | None = None
    gts_sbs_zone: GtsSbsZone = "dark_green"
    gts_system_short: bool = False  # True if overall GTS system is short (negative SBS)

    def __post_init__(self) -> None:
        if not (0.0 <= self.hourly_tolerance_pct <= 1.0):
            raise ValueError("hourly_tolerance_pct must lie in [0, 1]")
        if self.hourly_tolerance_floor_mwh < 0.0 or self.within_day_charge_per_mwh < 0.0:
            raise ValueError("tolerance floor and within-day charge must be non-negative")


@dataclass(frozen=True, slots=True)
class HourlyImbalancePoint:
    """Hour-by-hour cumulative imbalance, tolerance headroom, and breach state."""

    hour_index: int
    hourly_net_mwh: float
    cumulative_imbalance_mwh: float
    tolerance_band_mwh: float
    breach_mwh: float
    within_day_charge: float
    action_required: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "hour_index": self.hour_index,
            "hourly_net_mwh": round(self.hourly_net_mwh, 3),
            "cumulative_imbalance_mwh": round(self.cumulative_imbalance_mwh, 3),
            "tolerance_band_mwh": round(self.tolerance_band_mwh, 3),
            "breach_mwh": round(self.breach_mwh, 3),
            "within_day_charge": round(self.within_day_charge, 2),
            "action_required": self.action_required,
        }


@dataclass(frozen=True, slots=True)
class IntradayBalancingAssessment:
    """Complete within-day hourly imbalance and linepack tolerance assessment."""

    regime: TsoRegime
    daily_entry_mwh: float
    daily_exit_mwh: float
    eod_imbalance_mwh: float
    tolerance_band_mwh: float
    peak_abs_cumulative_imbalance_mwh: float
    breach_hours: int
    total_hourly_breach_mwh: float
    estimated_within_day_charges: float
    estimated_eod_cashout_amount: float | None
    status: Literal["OK", "WATCH", "BREACH"]
    advisory_note: str
    hourly_trajectory: tuple[HourlyImbalancePoint, ...]
    human_review_required: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "regime": self.regime,
            "daily_entry_mwh": round(self.daily_entry_mwh, 3),
            "daily_exit_mwh": round(self.daily_exit_mwh, 3),
            "eod_imbalance_mwh": round(self.eod_imbalance_mwh, 3),
            "tolerance_band_mwh": round(self.tolerance_band_mwh, 3),
            "peak_abs_cumulative_imbalance_mwh": round(self.peak_abs_cumulative_imbalance_mwh, 3),
            "breach_hours": self.breach_hours,
            "total_hourly_breach_mwh": round(self.total_hourly_breach_mwh, 3),
            "estimated_within_day_charges": round(self.estimated_within_day_charges, 2),
            "estimated_eod_cashout_amount": (
                None
                if self.estimated_eod_cashout_amount is None
                else round(self.estimated_eod_cashout_amount, 2)
            ),
            "status": self.status,
            "advisory_note": self.advisory_note,
            "hourly_trajectory": [pt.as_dict() for pt in self.hourly_trajectory],
            "human_review_required": self.human_review_required,
        }


def assess_intraday_balancing(
    hourly_profile: Sequence[HourlyProfilePoint],
    rule: IntradayBalancingRule,
) -> IntradayBalancingAssessment:
    """Evaluate hourly cumulative imbalance against TSO within-day tolerance rules."""

    if not hourly_profile:
        raise ValueError("hourly_profile must be non-empty")

    ordered = sorted(hourly_profile, key=lambda p: p.hour_index)
    daily_entry = sum(p.entry_mwh for p in ordered)
    daily_exit = sum(p.exit_mwh for p in ordered)
    daily_scale = max(daily_entry, daily_exit)
    tol_band = max(rule.hourly_tolerance_floor_mwh, daily_scale * rule.hourly_tolerance_pct)

    cumulative = 0.0
    peak_abs = 0.0
    breach_hours = 0
    total_breach = 0.0
    total_wd_charges = 0.0
    trajectory: list[HourlyImbalancePoint] = []

    for pt in ordered:
        net = pt.entry_mwh - pt.exit_mwh
        cumulative += net
        abs_cum = abs(cumulative)
        peak_abs = max(peak_abs, abs_cum)

        # Regime-specific breach evaluation.
        if rule.regime == "TTF":
            # GTS POS/SBS: breaches in orange/red when shipper aggravates system imbalance,
            # or whenever shipper exceeds its explicit tolerance band.
            aggravates = (rule.gts_system_short and cumulative < -1e-6) or (
                not rule.gts_system_short and cumulative > 1e-6
            )
            if rule.gts_sbs_zone in ("orange", "red") and aggravates:
                breach = abs_cum
            else:
                breach = max(0.0, abs_cum - tol_band)
        else:
            # THE (WDO hourly tolerance band) & NBP (within-day linepack envelope).
            breach = max(0.0, abs_cum - tol_band)

        charge = breach * rule.within_day_charge_per_mwh
        action = breach > 1e-6
        if action:
            breach_hours += 1
            total_breach += breach
            total_wd_charges += charge

        trajectory.append(
            HourlyImbalancePoint(
                hour_index=pt.hour_index,
                hourly_net_mwh=net,
                cumulative_imbalance_mwh=cumulative,
                tolerance_band_mwh=tol_band,
                breach_mwh=breach,
                within_day_charge=charge,
                action_required=action,
            )
        )

    eod_imbalance = cumulative
    eod_cashout: float | None = None
    if eod_imbalance > 1e-6 and rule.eod_long_cashout_price is not None:
        eod_cashout = eod_imbalance * rule.eod_long_cashout_price
    elif eod_imbalance < -1e-6 and rule.eod_short_cashout_price is not None:
        eod_cashout = eod_imbalance * rule.eod_short_cashout_price
    elif abs(eod_imbalance) <= 1e-6:
        eod_cashout = 0.0

    if breach_hours > 0:
        status: Literal["OK", "WATCH", "BREACH"] = "BREACH"
        note = (
            f"{rule.regime} within-day tolerance breached in {breach_hours} hour(s) "
            f"(peak |POS| {peak_abs:,.1f} MWh vs band {tol_band:,.1f} MWh); "
            "review intraday re-nomination or within-day hub trade before next cut-off."
        )
    elif tol_band > 0.0 and peak_abs >= 0.80 * tol_band:
        status = "WATCH"
        note = (
            f"{rule.regime} peak hourly imbalance ({peak_abs:,.1f} MWh) exceeds 80% of "
            f"tolerance band ({tol_band:,.1f} MWh)."
        )
    else:
        status = "OK"
        note = f"{rule.regime} hourly profile remains within tolerance band ({tol_band:,.1f} MWh)."

    return IntradayBalancingAssessment(
        regime=rule.regime,
        daily_entry_mwh=daily_entry,
        daily_exit_mwh=daily_exit,
        eod_imbalance_mwh=eod_imbalance,
        tolerance_band_mwh=tol_band,
        peak_abs_cumulative_imbalance_mwh=peak_abs,
        breach_hours=breach_hours,
        total_hourly_breach_mwh=total_breach,
        estimated_within_day_charges=total_wd_charges,
        estimated_eod_cashout_amount=eod_cashout,
        status=status,
        advisory_note=note,
        hourly_trajectory=tuple(trajectory),
    )
