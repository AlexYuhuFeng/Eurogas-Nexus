"""Route cost computation — research-only, no execution semantics."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

#: 1 MWh = 3.41214163 MMBtu (``eurogas_quant/market/units.py``) and 1 boe = 5.8 MMBtu, so one
#: barrel of oil equivalent is 5.8 / 3.41214163 = 1.6998 MWh. A cost per boe is the cost
#: per MWh times the MWh in one boe.
MWH_PER_BOE = 5.8 / 3.41214163
#: The only unit the components are summed in; anything else is refused, not added.
SUMMED_UNIT = "EUR/MWh"
SUMMED_CURRENCY = "EUR"


@dataclass(frozen=True)
class CostComponent:
    """A single cost element on a route."""

    component_type: str  # "tariff", "fuel", "transport", "regas", "storage", "fx", "other"
    amount: float
    unit: str = "EUR/MWh"
    currency: str = "EUR"
    description: str = ""


@dataclass(frozen=True)
class RouteCostInput:
    """Input for route cost computation."""

    route_name: str
    from_node_id: str
    to_node_id: str
    components: list[CostComponent] = field(default_factory=list)
    route_km: float | None = None


@dataclass(frozen=True)
class RouteCostOutput:
    """Computed route cost with required research metadata."""

    route_name: str
    from_node_id: str
    to_node_id: str
    total_cost_eur_mwh: float
    total_cost_boe: float
    components: list[CostComponent]
    route_km: float | None = None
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

    @property
    def is_partial(self) -> bool:
        """Whether inputs are missing or warnings were raised."""

        return bool(self.missing_inputs or self.warnings)


def compute_route_cost(input_: RouteCostInput) -> RouteCostOutput:
    """Compute the total cost for a route from its components.

    Sums the EUR/MWh component amounts to produce total_cost_eur_mwh; a
    component in any other unit or currency is not added (it is reported in
    ``missing_inputs``), because adding pence per therm or GBP to EUR/MWh is a
    wrong number, not an approximation. ``total_cost_boe`` is the same cost per
    barrel of oil equivalent: EUR/MWh x 1.6998 MWh/boe.

    The factor was 0.1706 (labelled "1 MWh = 0.1706 boe"), which is the boe in
    one MMBtu, and was multiplied where a per-boe cost needs the MWh in one boe:
    the per-boe figure came out 10x too small (2.35 EUR/MWh gave 0.40, not 3.99).
    """
    missing: list[str] = []
    warnings: list[str] = []
    assumptions: list[str] = [
        "Cost components are additive.",
        "Cost per boe uses 1 boe = 5.8 MMBtu = 1.6998 MWh (1 MWh = 3.41214163 MMBtu).",
        "FX components are applied at the rate provided.",
    ]

    if not input_.route_name:
        missing.append("route_name is required.")
    if not input_.from_node_id:
        missing.append("from_node_id is required.")
    if not input_.to_node_id:
        missing.append("to_node_id is required.")
    if not input_.components:
        warnings.append("No cost components provided; total cost is zero.")

    summed = []
    for component in input_.components:
        if (
            component.unit.strip().casefold() != SUMMED_UNIT.casefold()
            or component.currency.strip().upper() != SUMMED_CURRENCY
        ):
            missing.append(
                f"{component.component_type} component in {component.currency} "
                f"{component.unit} was not added: convert it to {SUMMED_UNIT} first."
            )
            continue
        summed.append(component)
    total_eur_mwh = sum(c.amount for c in summed)
    total_boe = total_eur_mwh * MWH_PER_BOE

    return RouteCostOutput(
        route_name=input_.route_name,
        from_node_id=input_.from_node_id,
        to_node_id=input_.to_node_id,
        total_cost_eur_mwh=round(total_eur_mwh, 4),
        total_cost_boe=round(total_boe, 4),
        components=input_.components,
        route_km=input_.route_km,
        assumptions=assumptions,
        missing_inputs=missing,
        warnings=warnings,
        source_references=["operator-input"],
        lineage=["route-cost-computation"],
        research_only=True,
        human_review_required=bool(missing or warnings),
    )
