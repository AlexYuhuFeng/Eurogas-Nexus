"""SDK client for beach-delivered gas: ``GET /api/desk/beach/operations``.

Today's and tomorrow's gas day for every beach supply contract in the caller's books: the
expected flow, the seller's nomination, entry capacity held against need by stage, the next
booking deadline with its zone, the instruction to the scheduling agent and the quantity it
confirmed. Every figure carries its ``unit``, ``source`` and ``as_of``; a simulated figure says
so. Read only: the product records what a person did and sends nothing to anyone.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from eurogas_nexus_sdk._transport import SdkResult, api_url, get_envelope


class BeachFigure(BaseModel):
    """One quantity with its unit, where it came from and when.

    Attributes:
        value: The quantity as a decimal string; None when not available.
        unit: The contract's own unit (``th/d``, ``MWh/d``, ``kWh/h``) or the capacity unit.
        source: Where it came from (``entered by hand``, ``contract terms``, ...).
        as_of: ISO-8601 time it was recorded; None when it comes from the terms.
    """

    model_config = ConfigDict(extra="allow")

    value: str | None = None
    unit: str | None = None
    source: str | None = None
    as_of: str | None = None


class BeachCapacityStage(BaseModel):
    """One stage of the entry-capacity plan for the gas day.

    Attributes:
        key: Stage key (``annual``, ``monthly``, ``daily``).
        label: The desk's name for the stage.
        product: Capacity product (``annual`` ... ``within_day``).
        booked_by: Who books it (``desk``, ``scheduling_agent``, ``seller``).
        target_pct: Cumulative share of the expected flow held once the stage is booked.
        need: Capacity needed up to this stage.
        held: Capacity booked for this stage.
        held_to_here: Capacity held by this stage and the ones before it.
        shortfall: ``need - held_to_here`` (0 when covered).
        status: ``held``, ``not_open_yet``, ``open`` or ``closed_short``.
        unit: Capacity unit.
        closes_local: Booking window close, local time with offset.
        zone: The window's time zone (``Europe/London`` for GB, ``Europe/Berlin`` for
            continental points).
        closes_at_utc: The same close in UTC.
    """

    model_config = ConfigDict(extra="allow")

    key: str
    label: str
    product: str
    booked_by: str
    target_pct: str
    need: str
    held: str
    held_to_here: str
    shortfall: str
    status: str
    unit: str
    closes_local: str
    zone: str
    closes_at_utc: str


class BeachCapacity(BaseModel):
    """Capacity held against need for the gas day.

    Attributes:
        unit: Capacity unit.
        held: Total held.
        need: Need at the last stage.
        shortfall: Need less held (0 when covered).
        stages: Each stage of the plan.
        source: Where the bookings come from.
        as_of: Newest booking's update time; None without bookings.
        simulated: True when any booking is simulated.
    """

    model_config = ConfigDict(extra="allow")

    unit: str
    held: str
    need: str
    shortfall: str
    stages: list[BeachCapacityStage] = Field(default_factory=list)
    source: str | None = None
    as_of: str | None = None
    simulated: bool = False


class BeachOperationsRow(BaseModel):
    """One beach contract on one gas day.

    Attributes:
        contract_id: Contract id.
        contract_name: Contract name.
        hub: The hub the entry point feeds.
        expected_flow: The day's expected flow and its basis (nomination or contract quantity).
        nomination: ``status`` (``received`` / ``not_received``) with value, unit, source, as_of.
        capacity: Capacity held against need, by stage.
        next_deadline: The earliest open or coming stage still short, with its close and zone;
            None when nothing is short.
        overrun_if_unchanged: Overrun quantity and cost if nothing more is booked.
        instruction: The instruction to the scheduling agent: ``status`` (``not_prepared``,
            ``prepared``, ``sent``, ``confirmed``), who marked it sent and when.
        confirmed_quantity: The quantity the scheduling agent confirmed; None until recorded.
        allocation: The allocation once recorded; None before.
        simulated: True when a figure on the row is simulated.
    """

    model_config = ConfigDict(extra="allow")

    contract_id: str
    contract_name: str | None = None
    hub: str
    expected_flow: BeachFigure
    nomination: dict[str, Any]
    capacity: BeachCapacity
    next_deadline: dict[str, Any] | None = None
    overrun_if_unchanged: dict[str, Any] = Field(default_factory=dict)
    instruction: dict[str, Any] = Field(default_factory=dict)
    confirmed_quantity: BeachFigure | None = None
    allocation: BeachFigure | None = None
    simulated: bool = False


class BeachOperationsDay(BaseModel):
    """One gas day of the Operations read.

    Attributes:
        gas_day: Gas-day label (``YYYY-MM-DD``).
        label: ``today`` or ``tomorrow``.
        contracts: One row per beach contract delivering that day.
    """

    model_config = ConfigDict(extra="allow")

    gas_day: str
    label: str
    contracts: list[BeachOperationsRow] = Field(default_factory=list)


class BeachOperations(BaseModel):
    """The beach Operations read: today and tomorrow.

    Attributes:
        gas_days: Today's and tomorrow's gas day.
        as_of: ISO-8601 UTC time of the read.
        note: That the product records and sends nothing.
    """

    model_config = ConfigDict(extra="allow")

    gas_days: list[BeachOperationsDay] = Field(default_factory=list)
    as_of: str
    note: str | None = None


def fetch_beach_operations(base_url: str) -> BeachOperations:
    """Fetch the beach Operations read, returning only the payload data.

    Args:
        base_url: Operator-provided server root URL.

    Returns:
        Today's and tomorrow's gas day per beach contract.

    Raises:
        httpx.HTTPStatusError: If the backend responds with a non-2xx status.
    """
    return fetch_beach_operations_result(base_url).data


def fetch_beach_operations_result(base_url: str) -> SdkResult[BeachOperations]:
    """Fetch the beach Operations read together with backend response metadata.

    Args:
        base_url: Operator-provided server root URL.

    Returns:
        An SdkResult whose data holds the read and whose meta carries the backend envelope
        (warnings such as the simulated notice, source references).

    Raises:
        httpx.HTTPStatusError: If the backend responds with a non-2xx status.
        pydantic.ValidationError: If the payload is not the Operations read.
    """
    data, meta = get_envelope(api_url(base_url, "desk/beach/operations"), timeout_seconds=15.0)
    return SdkResult(BeachOperations.model_validate(data), meta)
