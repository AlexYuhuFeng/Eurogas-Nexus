"""Gas Supply Swing & Take-or-Pay (ToP) Valuation and Optimal Nomination Engine.

European long-term and seasonal gas supply agreements (GSA) carry volume optionality:
- **DCQ** (Daily Contract Quantity) with daily bounds ``[min_dcq, max_dcq]``;
- **ACQ** (Annual/Period Contract Quantity) with **Min ACQ (Take-or-Pay level)** and **Max ACQ**;
- **Make-up Gas Bank**: volume paid for under ToP in prior periods that can be lifted later
  above ``min_acq`` at zero/reduced incremental cost;
- **Carry-Forward Bank**: volume lifted above ``min_acq`` in prior periods that reduces the
  current period's Take-or-Pay threshold;
- **ToP Deficiency Penalty**: fraction of contract price owed for shortfalls below effective ToP.

Given a forward price curve and contract price vector over ``T`` gas days, computes the
exact intrinsic optimal daily nomination schedule, Take-or-Pay shortfall/penalty, make-up
utilization, and swing optionality value over flat DCQ baseline.

Pure domain module: no DB, no HTTP, no clock. Advisory analytics only.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class SwingContractSpec:
    """Parameters of a gas supply Swing / Take-or-Pay contract."""

    dcq_mwh: float
    min_dcq_mwh: float
    max_dcq_mwh: float
    min_acq_mwh: float  # Take-or-Pay commitment over the period
    max_acq_mwh: float  # Maximum total volume allowed over the period
    top_penalty_pct: float = 100.0  # % of contract price payable on ToP deficiency
    carry_forward_mwh: float = 0.0  # prior excess lifts reducing current ToP floor
    makeup_bank_mwh: float = 0.0  # prior prepaid ToP gas liftable above ToP floor
    makeup_discount_pct: float = 100.0  # % discount on contract price for make-up lifts

    def __post_init__(self) -> None:
        if not (0.0 <= self.min_dcq_mwh <= self.dcq_mwh <= self.max_dcq_mwh):
            raise ValueError("Must satisfy 0 <= min_dcq_mwh <= dcq_mwh <= max_dcq_mwh")
        if self.min_acq_mwh < 0.0 or self.max_acq_mwh < self.min_acq_mwh:
            raise ValueError("Must satisfy 0 <= min_acq_mwh <= max_acq_mwh")
        if not (0.0 <= self.top_penalty_pct <= 100.0):
            raise ValueError("top_penalty_pct must be in [0, 100]")
        if not (0.0 <= self.makeup_discount_pct <= 100.0):
            raise ValueError("makeup_discount_pct must be in [0, 100]")


@dataclass(frozen=True)
class SwingValuationResult:
    """Optimal nomination schedule and economic breakdown of a Swing/ToP contract."""

    total_nominated_mwh: float
    effective_top_floor_mwh: float
    top_deficiency_mwh: float
    top_penalty_cost: float
    makeup_lifted_mwh: float
    new_carry_forward_mwh: float
    flat_dcq_value: float
    optimal_total_value: float
    swing_optionality_value: float
    daily_nominations_mwh: tuple[float, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "total_nominated_mwh": round(self.total_nominated_mwh, 2),
            "effective_top_floor_mwh": round(self.effective_top_floor_mwh, 2),
            "top_deficiency_mwh": round(self.top_deficiency_mwh, 2),
            "top_penalty_cost": round(self.top_penalty_cost, 2),
            "makeup_lifted_mwh": round(self.makeup_lifted_mwh, 2),
            "new_carry_forward_mwh": round(self.new_carry_forward_mwh, 2),
            "flat_dcq_value": round(self.flat_dcq_value, 2),
            "optimal_total_value": round(self.optimal_total_value, 2),
            "swing_optionality_value": round(self.swing_optionality_value, 2),
            "days": len(self.daily_nominations_mwh),
        }


def optimize_swing_nominations(
    spec: SwingContractSpec,
    market_prices: Sequence[float],
    contract_prices: Sequence[float] | float,
) -> SwingValuationResult:
    """Solve the exact intrinsic Swing + Take-or-Pay nomination LP by marginal-spread ordering.

    Because the objective is linear in daily lifts ``q_t in [min_dcq, max_dcq]`` subject to
    global volume constraints ``sum(q_t) <= max_acq`` and piecewise-linear ToP penalty below
    ``effective_top_floor = max(0, min_acq - carry_forward)``, sorting days by marginal net
    margin ``(market_t - contract_t)`` yields the globally optimal exact LP solution in
    ``O(T log T)`` without requiring an external solver.
    """

    n_days = len(market_prices)
    if n_days == 0:
        raise ValueError("market_prices must be non-empty")
    if isinstance(contract_prices, (int, float)):
        c_prices = [float(contract_prices)] * n_days
    else:
        c_prices = [float(p) for p in contract_prices]
        if len(c_prices) != n_days:
            raise ValueError("contract_prices must match length of market_prices")
    m_prices = [float(p) for p in market_prices]

    effective_top = max(0.0, spec.min_acq_mwh - spec.carry_forward_mwh)
    avg_contract_price = sum(c_prices) / n_days
    penalty_rate = avg_contract_price * (spec.top_penalty_pct / 100.0)

    # Start every day at min_dcq (mandatory minimum physical nomination).
    nominations = [float(spec.min_dcq_mwh)] * n_days
    total_nom = sum(nominations)

    if total_nom > spec.max_acq_mwh + 1e-9:
        raise ValueError("n_days * min_dcq_mwh exceeds max_acq_mwh (infeasible contract)")

    # Order days by descending marginal spread (market - contract).
    order = sorted(range(n_days), key=lambda idx: m_prices[idx] - c_prices[idx], reverse=True)
    headroom_cap = spec.max_acq_mwh - total_nom

    # Step 1: Allocate profitable discretionary lifts (spread > 0) up to max_acq.
    for idx in order:
        if headroom_cap <= 1e-12:
            break
        spread = m_prices[idx] - c_prices[idx]
        if spread <= 0.0:
            continue
        add = min(spec.max_dcq_mwh - nominations[idx], headroom_cap)
        if add > 0.0:
            nominations[idx] += add
            total_nom += add
            headroom_cap -= add

    # Step 2: If below effective Take-or-Pay floor, lift on least-negative-spread days whenever
    # lifting loses less money than paying the ToP deficiency penalty (i.e. spread > -penalty_rate).
    if total_nom < effective_top - 1e-9:
        shortfall = effective_top - total_nom
        for idx in order:
            if shortfall <= 1e-12 or headroom_cap <= 1e-12:
                break
            spread = m_prices[idx] - c_prices[idx]
            if spread > -penalty_rate:
                add = min(spec.max_dcq_mwh - nominations[idx], shortfall, headroom_cap)
                if add > 0.0:
                    nominations[idx] += add
                    total_nom += add
                    shortfall -= add
                    headroom_cap -= add

    # Step 3: Make-up gas bank can be lifted above effective ToP at discounted contract cost.
    makeup_lifted = 0.0
    if spec.makeup_bank_mwh > 0.0 and total_nom >= effective_top - 1e-9 and headroom_cap > 1e-9:
        makeup_remaining = min(spec.makeup_bank_mwh, headroom_cap)
        discount_factor = 1.0 - (spec.makeup_discount_pct / 100.0)
        for idx in order:
            if makeup_remaining <= 1e-12:
                break
            effective_cost = c_prices[idx] * discount_factor
            if m_prices[idx] - effective_cost > 0.0:
                add = min(spec.max_dcq_mwh - nominations[idx], makeup_remaining)
                if add > 0.0:
                    nominations[idx] += add
                    total_nom += add
                    makeup_lifted += add
                    makeup_remaining -= add
                    headroom_cap -= add

    top_deficiency = max(0.0, effective_top - total_nom)
    top_penalty_cost = top_deficiency * penalty_rate
    new_carry_forward = max(0.0, (total_nom - makeup_lifted) - effective_top)

    # Value of optimal schedule (make-up lifts receive the make-up discount on average).
    gross_margin = sum(nominations[i] * (m_prices[i] - c_prices[i]) for i in range(n_days))
    makeup_savings = makeup_lifted * avg_contract_price * (spec.makeup_discount_pct / 100.0)
    optimal_total_value = gross_margin + makeup_savings - top_penalty_cost

    # Baseline flat DCQ valuation (bounded by max_acq, subject to same ToP penalty).
    flat_daily = min(spec.dcq_mwh, spec.max_acq_mwh / n_days)
    flat_total = flat_daily * n_days
    flat_deficiency = max(0.0, effective_top - flat_total)
    flat_dcq_value = (
        sum(flat_daily * (m_prices[i] - c_prices[i]) for i in range(n_days))
        - flat_deficiency * penalty_rate
    )

    return SwingValuationResult(
        total_nominated_mwh=total_nom,
        effective_top_floor_mwh=effective_top,
        top_deficiency_mwh=top_deficiency,
        top_penalty_cost=top_penalty_cost,
        makeup_lifted_mwh=makeup_lifted,
        new_carry_forward_mwh=new_carry_forward,
        flat_dcq_value=flat_dcq_value,
        optimal_total_value=optimal_total_value,
        swing_optionality_value=optimal_total_value - flat_dcq_value,
        daily_nominations_mwh=tuple(nominations),
    )
