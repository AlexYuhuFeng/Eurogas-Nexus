"""Physical gas microstructure: PRISMA/RBP auctions, NC TAR multipliers, and renomination clocks.

Pure domain module (zero DB/HTTP dependencies):
- Explicit ACER NC TAR (Commission Regulation (EU) 2017/460 Art. 13) short-term
  capacity tariff multiplier bounds and PRISMA/RBP CAM NC auction calendar metadata.
  Unknown annual tariffs are rejected rather than silently fabricated; omitted
  short-term multipliers explicitly flag the result as indicative at the NC TAR
  bound midpoint alongside the full legal min/max band.
- Within-day TSO renomination clock rules for GTS, THE, Fluxys, GRTgaz, and
  National Gas (2-hour full-hour lead time, pro-rata remaining-hour volume bounds).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

#: ACER NC TAR short-term capacity multiplier bounds (min, max) by CAM product.
NC_TAR_MULTIPLIER_BOUNDS: dict[str, tuple[float, float]] = {
    "ANNUAL": (1.0, 1.0),
    "QUARTERLY": (1.1, 1.5),
    "MONTHLY": (1.25, 1.5),
    "DAILY": (1.5, 3.0),
    "WITHIN_DAY": (1.5, 3.0),
}


@dataclass(frozen=True)
class CapacityAuctionSchedule:
    """Standard CAM NC capacity auction slot metadata on PRISMA / RBP."""

    product_kind: str
    platforms: tuple[str, ...]
    cadence: str
    auction_open_rule: str
    bidding_window_utc: str
    nc_tar_min_multiplier: float
    nc_tar_max_multiplier: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "product_kind": self.product_kind,
            "platforms": list(self.platforms),
            "cadence": self.cadence,
            "auction_open_rule": self.auction_open_rule,
            "bidding_window_utc": self.bidding_window_utc,
            "nc_tar_min_multiplier": self.nc_tar_min_multiplier,
            "nc_tar_max_multiplier": self.nc_tar_max_multiplier,
        }


PRISMA_RBP_AUCTION_SCHEDULE: dict[str, CapacityAuctionSchedule] = {
    "ANNUAL": CapacityAuctionSchedule(
        product_kind="ANNUAL",
        platforms=("PRISMA", "RBP"),
        cadence="yearly",
        auction_open_rule="First Monday of July (up to 15 gas years ahead)",
        bidding_window_utc="07:00 UTC (summer) / 08:00 UTC (winter) ascending clock",
        nc_tar_min_multiplier=1.0,
        nc_tar_max_multiplier=1.0,
    ),
    "QUARTERLY": CapacityAuctionSchedule(
        product_kind="QUARTERLY",
        platforms=("PRISMA", "RBP"),
        cadence="quarterly",
        auction_open_rule="First Monday of August, November, February, May",
        bidding_window_utc="07:00 UTC (summer) / 08:00 UTC (winter) ascending clock",
        nc_tar_min_multiplier=1.1,
        nc_tar_max_multiplier=1.5,
    ),
    "MONTHLY": CapacityAuctionSchedule(
        product_kind="MONTHLY",
        platforms=("PRISMA", "RBP"),
        cadence="monthly",
        auction_open_rule="Third Monday of the month preceding delivery",
        bidding_window_utc="07:00 UTC (summer) / 08:00 UTC (winter) ascending clock",
        nc_tar_min_multiplier=1.25,
        nc_tar_max_multiplier=1.5,
    ),
    "DAILY": CapacityAuctionSchedule(
        product_kind="DAILY",
        platforms=("PRISMA", "RBP"),
        cadence="daily",
        auction_open_rule="Every gas day D-1 for delivery on gas day D",
        bidding_window_utc="14:30-15:00 UTC (summer) / 15:30-16:00 UTC (winter) uniform price",
        nc_tar_min_multiplier=1.5,
        nc_tar_max_multiplier=3.0,
    ),
    "WITHIN_DAY": CapacityAuctionSchedule(
        product_kind="WITHIN_DAY",
        platforms=("PRISMA", "RBP"),
        cadence="hourly",
        auction_open_rule="Rolling hourly auctions from 18:00 UTC D-1 through D",
        bidding_window_utc="30-minute hourly windows; effective at H+4 / H+2 per TSO",
        nc_tar_min_multiplier=1.5,
        nc_tar_max_multiplier=3.0,
    ),
}


@dataclass(frozen=True)
class ShortTermCapacityQuote:
    """Short-term capacity reserve price breakdown under ACER NC TAR rules."""

    product_kind: str
    annual_reserve_eur_mwh: float
    seasonal_factor: float
    short_term_multiplier: float
    multiplier_source: str
    nc_tar_min_multiplier: float
    nc_tar_max_multiplier: float
    interruptible_discount_pct: float
    effective_reserve_eur_mwh: float
    min_bound_reserve_eur_mwh: float
    max_bound_reserve_eur_mwh: float
    is_indicative: bool
    human_review_required: bool
    warnings: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "product_kind": self.product_kind,
            "annual_reserve_eur_mwh": self.annual_reserve_eur_mwh,
            "seasonal_factor": self.seasonal_factor,
            "short_term_multiplier": self.short_term_multiplier,
            "multiplier_source": self.multiplier_source,
            "nc_tar_min_multiplier": self.nc_tar_min_multiplier,
            "nc_tar_max_multiplier": self.nc_tar_max_multiplier,
            "interruptible_discount_pct": self.interruptible_discount_pct,
            "effective_reserve_eur_mwh": self.effective_reserve_eur_mwh,
            "min_bound_reserve_eur_mwh": self.min_bound_reserve_eur_mwh,
            "max_bound_reserve_eur_mwh": self.max_bound_reserve_eur_mwh,
            "is_indicative": self.is_indicative,
            "human_review_required": self.human_review_required,
            "warnings": list(self.warnings),
        }


def _normalise_product_kind(product_kind: str) -> str:
    normalised = str(product_kind or "").strip().upper().replace("-", "_").replace(" ", "_")
    if normalised == "WITHINDAY":
        normalised = "WITHIN_DAY"
    if normalised == "YEARLY":
        normalised = "ANNUAL"
    if normalised not in NC_TAR_MULTIPLIER_BOUNDS:
        valid = ", ".join(sorted(NC_TAR_MULTIPLIER_BOUNDS))
        raise ValueError(
            f"Unsupported capacity product_kind {product_kind!r}; expected one of: {valid}"
        )
    return normalised


def _require_finite(name: str, value: Any) -> float:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return num


def price_short_term_capacity(
    annual_reserve_eur_mwh: float,
    product_kind: str,
    *,
    seasonal_factor: float = 1.0,
    short_term_multiplier: float | None = None,
    interruptible_discount_pct: float = 0.0,
) -> ShortTermCapacityQuote:
    """Price a standard CAM capacity product from a known annual reserve tariff.

    Never fabricates an unknown annual tariff (rejects ``None``, negative, or
    non-finite values). Enforces ACER NC TAR legal multiplier bounds per product.
    When ``short_term_multiplier`` is omitted for a non-annual product, prices
    at the explicit NC TAR bound midpoint while returning the full legal range
    and flagging ``is_indicative=True`` and ``human_review_required=True``.
    """

    base_tariff = _require_finite("annual_reserve_eur_mwh", annual_reserve_eur_mwh)
    if base_tariff < 0.0:
        raise ValueError(
            f"annual_reserve_eur_mwh must be non-negative, got {annual_reserve_eur_mwh}"
        )
    seasonal = _require_finite("seasonal_factor", seasonal_factor)
    if seasonal <= 0.0:
        raise ValueError(f"seasonal_factor must be positive, got {seasonal_factor}")
    discount_pct = _require_finite("interruptible_discount_pct", interruptible_discount_pct)
    if not (0.0 <= discount_pct <= 100.0):
        raise ValueError(
            f"interruptible_discount_pct must be in [0, 100], got {interruptible_discount_pct}"
        )

    product = _normalise_product_kind(product_kind)
    min_mult, max_mult = NC_TAR_MULTIPLIER_BOUNDS[product]
    warnings: list[str] = []

    if short_term_multiplier is None:
        if product == "ANNUAL":
            mult = 1.0
            source = "annual_base"
            is_indicative = False
            human_review = False
        else:
            mult = (min_mult + max_mult) / 2.0
            source = "nc_tar_bound_midpoint"
            is_indicative = True
            human_review = True
            warnings.append(
                f"TSO short-term multiplier not supplied for {product}; priced at ACER NC TAR "
                f"midpoint {mult:.3f}x (bounds {min_mult:.2f}x-{max_mult:.2f}x) — verify "
                "against published TSO/PRISMA tariff."
            )
    else:
        mult = _require_finite("short_term_multiplier", short_term_multiplier)
        if mult < min_mult - 1e-12 or mult > max_mult + 1e-12:
            raise ValueError(
                f"short_term_multiplier {mult} for {product} is outside ACER NC TAR bounds "
                f"[{min_mult}, {max_mult}]"
            )
        source = "operator_published"
        is_indicative = False
        human_review = False

    discount_factor = 1.0 - (discount_pct / 100.0)
    effective = base_tariff * mult * seasonal * discount_factor
    min_bound = base_tariff * min_mult * seasonal * discount_factor
    max_bound = base_tariff * max_mult * seasonal * discount_factor

    return ShortTermCapacityQuote(
        product_kind=product,
        annual_reserve_eur_mwh=base_tariff,
        seasonal_factor=seasonal,
        short_term_multiplier=mult,
        multiplier_source=source,
        nc_tar_min_multiplier=min_mult,
        nc_tar_max_multiplier=max_mult,
        interruptible_discount_pct=discount_pct,
        effective_reserve_eur_mwh=effective,
        min_bound_reserve_eur_mwh=min_bound,
        max_bound_reserve_eur_mwh=max_bound,
        is_indicative=is_indicative,
        human_review_required=human_review,
        warnings=tuple(warnings),
    )


@dataclass(frozen=True)
class TsoRenominationRule:
    """Within-day renomination clock and hourly-rate rules for a European TSO."""

    tso: str
    country: str
    lead_time_hours: int
    full_hour_alignment: bool = True
    min_hourly_share: float = 0.0
    max_hourly_share: float = 1.0
    notes: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "tso": self.tso,
            "country": self.country,
            "lead_time_hours": self.lead_time_hours,
            "full_hour_alignment": self.full_hour_alignment,
            "min_hourly_share": self.min_hourly_share,
            "max_hourly_share": self.max_hourly_share,
            "notes": self.notes,
        }


TSO_RENOMINATION_RULES: dict[str, TsoRenominationRule] = {
    "GTS": TsoRenominationRule(
        tso="GTS",
        country="NL",
        lead_time_hours=2,
        full_hour_alignment=True,
        notes="TTF/GTS BAL NC within-day renomination effective at full hour + 2h.",
    ),
    "THE": TsoRenominationRule(
        tso="THE",
        country="DE",
        lead_time_hours=2,
        full_hour_alignment=True,
        notes="THE market-area within-day renomination effective at full hour + 2h.",
    ),
    "FLUXYS": TsoRenominationRule(
        tso="FLUXYS",
        country="BE",
        lead_time_hours=2,
        full_hour_alignment=True,
        notes="ZTP/Fluxys Belgium within-day renomination effective at full hour + 2h.",
    ),
    "GRTGAZ": TsoRenominationRule(
        tso="GRTGAZ",
        country="FR",
        lead_time_hours=2,
        full_hour_alignment=True,
        notes="PEG/GRTgaz (NaTran) within-day renomination effective at full hour + 2h.",
    ),
    "NATIONAL_GAS": TsoRenominationRule(
        tso="NATIONAL_GAS",
        country="GB",
        lead_time_hours=2,
        full_hour_alignment=True,
        notes="NBP/National Gas NTS within-day renomination effective at full hour + 2h.",
    ),
}


@dataclass(frozen=True)
class RenominationEnvelope:
    """Feasible remaining-day renomination volume bounds under TSO clock rules."""

    tso: str
    now_utc: datetime
    gate_hour_utc: datetime
    first_editable_hour_utc: datetime
    gas_day_start_utc: datetime
    gas_day_end_utc: datetime
    gas_day_hours: int
    locked_hours: int
    remaining_editable_hours: int
    window_open: bool
    scheduled_daily_mwh: float
    capacity_daily_mwh: float
    locked_mwh: float
    min_daily_mwh: float
    max_daily_mwh: float
    max_turn_down_mwh: float
    max_turn_up_mwh: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "tso": self.tso,
            "now_utc": self.now_utc.isoformat(),
            "gate_hour_utc": self.gate_hour_utc.isoformat(),
            "first_editable_hour_utc": self.first_editable_hour_utc.isoformat(),
            "gas_day_start_utc": self.gas_day_start_utc.isoformat(),
            "gas_day_end_utc": self.gas_day_end_utc.isoformat(),
            "gas_day_hours": self.gas_day_hours,
            "locked_hours": self.locked_hours,
            "remaining_editable_hours": self.remaining_editable_hours,
            "window_open": self.window_open,
            "scheduled_daily_mwh": self.scheduled_daily_mwh,
            "capacity_daily_mwh": self.capacity_daily_mwh,
            "locked_mwh": self.locked_mwh,
            "min_daily_mwh": self.min_daily_mwh,
            "max_daily_mwh": self.max_daily_mwh,
            "max_turn_down_mwh": self.max_turn_down_mwh,
            "max_turn_up_mwh": self.max_turn_up_mwh,
        }


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def compute_renomination_envelope(
    tso: str,
    *,
    now_utc: datetime,
    gas_day_start_utc: datetime,
    gas_day_hours: int = 24,
    scheduled_daily_mwh: float,
    capacity_daily_mwh: float,
) -> RenominationEnvelope:
    """Compute exact remaining editable hours and feasible ``[min_daily_mwh, max_daily_mwh]``.

    Applies the TSO's full-hour gate alignment and lead time (typically 2h) to
    partition the gas day into locked hours (already flowed or inside the lead
    window) and editable remaining hours, then computes pro-rata volume bounds.
    """

    tso_key = str(tso or "").strip().upper().replace(" ", "_").replace("-", "_")
    rule = TSO_RENOMINATION_RULES.get(tso_key)
    if rule is None:
        supported = ", ".join(sorted(TSO_RENOMINATION_RULES))
        raise ValueError(f"Unknown TSO {tso!r}; supported TSOs: {supported}")

    if isinstance(gas_day_hours, bool) or gas_day_hours not in (23, 24, 25):
        raise ValueError(f"gas_day_hours must be 23, 24, or 25 (DST-aware), got {gas_day_hours}")

    scheduled = _require_finite("scheduled_daily_mwh", scheduled_daily_mwh)
    capacity = _require_finite("capacity_daily_mwh", capacity_daily_mwh)
    if scheduled < 0.0:
        raise ValueError(f"scheduled_daily_mwh must be non-negative, got {scheduled}")
    if capacity < 0.0:
        raise ValueError(f"capacity_daily_mwh must be non-negative, got {capacity}")
    if scheduled > capacity + 1e-9:
        raise ValueError(
            f"scheduled_daily_mwh ({scheduled}) exceeds capacity_daily_mwh ({capacity})"
        )

    now = _as_utc(now_utc)
    day_start = _as_utc(gas_day_start_utc)
    day_end = day_start + timedelta(hours=gas_day_hours)

    if rule.full_hour_alignment:
        if now.minute == 0 and now.second == 0 and now.microsecond == 0:
            gate = now
        else:
            gate = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    else:
        gate = now

    first_editable = max(day_start, gate + timedelta(hours=rule.lead_time_hours))
    if first_editable >= day_end:
        remaining_hours = 0
    else:
        remaining_hours = min(
            gas_day_hours,
            int((day_end - first_editable).total_seconds() // 3600),
        )
    locked_hours = gas_day_hours - remaining_hours

    scheduled_hourly = scheduled / gas_day_hours
    capacity_hourly = capacity / gas_day_hours
    locked_mwh = scheduled_hourly * locked_hours
    min_daily = locked_mwh + (rule.min_hourly_share * capacity_hourly * remaining_hours)
    max_daily = locked_mwh + (rule.max_hourly_share * capacity_hourly * remaining_hours)

    return RenominationEnvelope(
        tso=rule.tso,
        now_utc=now,
        gate_hour_utc=gate,
        first_editable_hour_utc=first_editable,
        gas_day_start_utc=day_start,
        gas_day_end_utc=day_end,
        gas_day_hours=gas_day_hours,
        locked_hours=locked_hours,
        remaining_editable_hours=remaining_hours,
        window_open=remaining_hours > 0,
        scheduled_daily_mwh=scheduled,
        capacity_daily_mwh=capacity,
        locked_mwh=locked_mwh,
        min_daily_mwh=min_daily,
        max_daily_mwh=max_daily,
        max_turn_down_mwh=max(0.0, scheduled - min_daily),
        max_turn_up_mwh=max(0.0, max_daily - scheduled),
    )


__all__ = [
    "NC_TAR_MULTIPLIER_BOUNDS",
    "PRISMA_RBP_AUCTION_SCHEDULE",
    "TSO_RENOMINATION_RULES",
    "CapacityAuctionSchedule",
    "RenominationEnvelope",
    "ShortTermCapacityQuote",
    "TsoRenominationRule",
    "compute_renomination_envelope",
    "price_short_term_capacity",
]
