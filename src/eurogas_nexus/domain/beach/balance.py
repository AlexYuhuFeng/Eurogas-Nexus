"""A beach contract's part in its book's balance at the hub for one gas day.

The book's lines at the hub are the ones "My gas day" reads (``application/gas_day``): the
beach intake (this contract's line), the book's other gas in (other contracts, LNG send-out,
storage withdrawals, purchases) and its gas out (sales, offtake, injections). The imbalance is
``in - out``; it is long when positive and short when negative. Its cash-out cost is the
imbalance at the published or approved premium (short) or discount (long), as the gas-day
balance prices it. Quantities conserve: ``beach in + other in - out = imbalance``.

海滩合同对枢纽日平衡的贡献：海滩入气、其他进气、出售与不平衡量（守恒），及其结算成本。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

MWH = Decimal("0.001")


@dataclass(frozen=True)
class BalanceLine:
    ref: str
    direction: str  # "in" | "out"
    mwh: Decimal
    kind: str
    label: str
    basis: str


def contribution(contract_ref: str, lines: Iterable[BalanceLine]) -> dict[str, Any]:
    """The beach intake, the book's other gas in and out at the hub, and the imbalance."""

    beach = Decimal(0)
    other_in = Decimal(0)
    out = Decimal(0)
    rows = []
    for line in lines:
        if line.direction == "in" and line.ref == contract_ref:
            beach += line.mwh
            role = "beach_intake"
        elif line.direction == "in":
            other_in += line.mwh
            role = "other_in"
        else:
            out += line.mwh
            role = "out"
        rows.append({"ref": line.ref, "role": role, "kind": line.kind, "label": line.label,
                     "mwh": str(line.mwh.quantize(MWH)), "basis": line.basis})
    imbalance = beach + other_in - out
    return {
        "beach_intake_mwh": beach,
        "other_in_mwh": other_in,
        "out_mwh": out,
        "imbalance_mwh": imbalance,
        "state": "long" if imbalance > 0 else ("short" if imbalance < 0 else "flat"),
        "lines": rows,
    }


__all__ = ["BalanceLine", "contribution"]
