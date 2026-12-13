"""Weather-adjusted demand nowcast — research-only."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime


@dataclass(frozen=True)
class NowcastInput:
    """Weather-adjusted nowcast input.

    Attributes:
        market: Market label.
        period_start_utc / period_end_utc: Forecast window (ISO).
        base_demand_boe_d: Base demand, boe/d.
        hdd / cdd: Weather inputs.
        hdd_sensitivity_boe_per_deg: HDD sensitivity.
        cdd_sensitivity_boe_per_deg: CDD sensitivity.
    """

    market: str
    period_start_utc: str = ""
    period_end_utc: str = ""
    base_demand_boe_d: float = 0.0
    hdd: float = 0.0
    cdd: float = 0.0
    hdd_sensitivity_boe_per_deg: float = 150000.0
    cdd_sensitivity_boe_per_deg: float = 50000.0


@dataclass(frozen=True)
class NowcastOutput:
    """Weather-adjusted nowcast output (research-only envelope).

    Attributes:
        market: Market label.
        period_start_utc / period_end_utc: Forecast window.
        base_demand_boe_d: Base demand.
        hdd_adjustment_boe_d / cdd_adjustment_boe_d: Weather deltas.
        weather_adjustment_boe_d: Total weather delta.
        adjusted_demand_boe_d: Final demand.
        hdd / cdd: Weather inputs.
        assumptions / missing_inputs / warnings: Transparency fields.
        source_references / lineage: Provenance.
        research_only / human_review_required: Always True.
        generated_at_utc: Generation time (ISO).
    """

    market: str
    period_start_utc: str
    period_end_utc: str
    base_demand_boe_d: float
    hdd_adjustment_boe_d: float
    cdd_adjustment_boe_d: float
    weather_adjustment_boe_d: float
    adjusted_demand_boe_d: float
    hdd: float
    cdd: float
    assumptions: list[str] = field(default_factory=list)
    missing_inputs: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    source_references: list[str] = field(default_factory=list)
    lineage: list[str] = field(default_factory=list)
    research_only: bool = True
    human_review_required: bool = True
    generated_at_utc: str = field(
        default_factory=lambda: datetime.now(UTC).isoformat()
    )


def compute_nowcast(input_: NowcastInput) -> NowcastOutput:
    """Adjust base demand by HDD/CDD weather sensitivity.

    Higher HDD → more heating demand → upward adjustment.
    Higher CDD → more cooling demand → upward adjustment.
    """
    missing: list[str] = []
    warnings: list[str] = []

    if not input_.market:
        missing.append("market is required.")
    if input_.base_demand_boe_d <= 0:
        missing.append("base_demand_boe_d must be positive.")
    if input_.hdd < 0 or input_.cdd < 0:
        # A degree day is max(0, base - T) or max(0, T - base): never negative. A negative
        # value is a sign error upstream and would move demand the wrong way.
        missing.append("hdd and cdd must be non-negative degree days.")

    hdd_adj = input_.hdd * input_.hdd_sensitivity_boe_per_deg
    cdd_adj = input_.cdd * input_.cdd_sensitivity_boe_per_deg
    weather_adj = hdd_adj + cdd_adj
    adjusted = input_.base_demand_boe_d + weather_adj

    if adjusted < 0:
        warnings.append("Adjusted demand is negative — check inputs.")

    return NowcastOutput(
        market=input_.market,
        period_start_utc=input_.period_start_utc,
        period_end_utc=input_.period_end_utc,
        base_demand_boe_d=input_.base_demand_boe_d,
        hdd_adjustment_boe_d=hdd_adj,
        cdd_adjustment_boe_d=cdd_adj,
        weather_adjustment_boe_d=weather_adj,
        adjusted_demand_boe_d=adjusted,
        hdd=input_.hdd,
        cdd=input_.cdd,
        assumptions=[
            f"HDD sensitivity: {input_.hdd_sensitivity_boe_per_deg:g} boe/d per "
            "degree-day (default 150000).",
            f"CDD sensitivity: {input_.cdd_sensitivity_boe_per_deg:g} boe/d per "
            "degree-day (default 50000).",
            "Linear adjustment model — real demand response is non-linear.",
        ],
        missing_inputs=missing,
        warnings=warnings,
        source_references=["operator-input"],
        lineage=["nowcast-computation"],
    )


# 1 boe = 5.8 MMBtu ≈ 1.69981 MWh (standard IEA / European gas thermal conversion).
BOE_TO_MWH: float = 1.69981


@dataclass(frozen=True)
class EuropeanGasNowcastInput:
    """European natural gas weather-adjusted demand nowcast input in native MWh/d.

    Unlike legacy oil-industry ``boe/d`` inputs, European gas desks (TTF/THE/NBP/PEG/PSV)
    schedule daily balancing and storage nominations in ``MWh/d`` (or ``GWh/d``).
    """

    market: str
    period_start_utc: str = ""
    period_end_utc: str = ""
    base_demand_mwh_d: float = 0.0
    hdd: float = 0.0
    cdd: float = 0.0
    hdd_sensitivity_mwh_per_deg: float = 250_000.0
    cdd_sensitivity_mwh_per_deg: float = 85_000.0


@dataclass(frozen=True)
class EuropeanGasNowcastOutput:
    """European gas weather-adjusted nowcast output in native ``MWh/d`` and ``GWh/d``."""

    market: str
    period_start_utc: str
    period_end_utc: str
    unit: str
    base_demand_mwh_d: float
    hdd_adjustment_mwh_d: float
    cdd_adjustment_mwh_d: float
    weather_adjustment_mwh_d: float
    adjusted_demand_mwh_d: float
    adjusted_demand_gwh_d: float
    hdd: float
    cdd: float
    assumptions: list[str] = field(default_factory=list)
    missing_inputs: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    research_only: bool = True
    human_review_required: bool = True
    generated_at_utc: str = field(
        default_factory=lambda: datetime.now(UTC).isoformat()
    )


def compute_european_gas_nowcast(input_: EuropeanGasNowcastInput) -> EuropeanGasNowcastOutput:
    """Compute a European gas demand nowcast natively in ``MWh/d`` (and ``GWh/d``)."""
    missing: list[str] = []
    warnings: list[str] = []
    if not input_.market:
        missing.append("market is required.")
    if input_.base_demand_mwh_d <= 0:
        missing.append("base_demand_mwh_d must be positive.")
    if input_.hdd < 0 or input_.cdd < 0:
        missing.append("hdd and cdd must be non-negative degree days.")

    hdd_adj = input_.hdd * input_.hdd_sensitivity_mwh_per_deg
    cdd_adj = input_.cdd * input_.cdd_sensitivity_mwh_per_deg
    weather_adj = hdd_adj + cdd_adj
    adjusted = input_.base_demand_mwh_d + weather_adj
    if adjusted < 0:
        warnings.append("Adjusted demand is negative — check inputs.")

    return EuropeanGasNowcastOutput(
        market=input_.market,
        period_start_utc=input_.period_start_utc,
        period_end_utc=input_.period_end_utc,
        unit="MWh/d",
        base_demand_mwh_d=input_.base_demand_mwh_d,
        hdd_adjustment_mwh_d=hdd_adj,
        cdd_adjustment_mwh_d=cdd_adj,
        weather_adjustment_mwh_d=weather_adj,
        adjusted_demand_mwh_d=adjusted,
        adjusted_demand_gwh_d=round(adjusted / 1000.0, 6),
        hdd=input_.hdd,
        cdd=input_.cdd,
        assumptions=[
            f"HDD sensitivity: {input_.hdd_sensitivity_mwh_per_deg:g} MWh/d per degree-day.",
            f"CDD sensitivity: {input_.cdd_sensitivity_mwh_per_deg:g} MWh/d per degree-day.",
            "Linear gas-day demand model — pair with nonlinear_demand for winter tail convexity.",
        ],
        missing_inputs=missing,
        warnings=warnings,
    )
