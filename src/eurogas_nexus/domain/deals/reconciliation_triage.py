"""ETRM vs Nexus provisional trade reconciliation triage.

Enforces ``AGENTS.md`` Rule 8 / Decision D44:

- The firm's ETRM is the sole authoritative system of record for booked trades.
- Nexus holds a provisional intraday copy; when reconciled against ETRM bookings,
  the ETRM booking replaces the provisional copy and wins on any difference.
- Nexus never edits, cancels, or deletes a booking in the ETRM.
- Every triage report is advisory and requires human review
  (``human_review_required=True``).

Pure domain module: no database, no HTTP, no clock.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

BreakCategory = Literal[
    "MATCHED",
    "QTY_MISMATCH",
    "PRICE_MISMATCH",
    "SIDE_MISMATCH",
    "HUB_OR_DATES_MISMATCH",
    "COUNTERPARTY_MISMATCH",
    "MISSING_IN_ETRM",
    "MISSING_IN_NEXUS",
]

BreakSeverity = Literal["INFO", "WARN", "CRITICAL"]

ALL_BREAK_CATEGORIES: tuple[BreakCategory, ...] = (
    "MATCHED",
    "QTY_MISMATCH",
    "PRICE_MISMATCH",
    "SIDE_MISMATCH",
    "HUB_OR_DATES_MISMATCH",
    "COUNTERPARTY_MISMATCH",
    "MISSING_IN_ETRM",
    "MISSING_IN_NEXUS",
)


@dataclass(frozen=True, slots=True)
class ProvisionalTradeView:
    """Provisional intraday trade recorded in Nexus prior to ETRM confirmation."""

    external_reference: str
    side: str
    hub: str
    delivery_start: date
    delivery_end: date
    quantity_mwh: float
    price: float
    currency: str
    counterparty: str


@dataclass(frozen=True, slots=True)
class EtrmBookingView:
    """Authoritative booked trade read from the firm's ETRM (``etrm.bookings.v1``)."""

    external_reference: str
    side: str
    hub: str
    delivery_start: date
    delivery_end: date
    quantity_mwh: float
    price: float
    currency: str
    counterparty: str


@dataclass(frozen=True, slots=True)
class ReconciliationBreak:
    """One classified reconciliation outcome for an ``external_reference``."""

    external_reference: str
    category: BreakCategory
    severity: BreakSeverity
    qty_delta_mwh: float | None
    price_delta: float | None
    notional_delta: float | None
    advisory_resolution: str
    provisional_value: str | None = None
    etrm_value: str | None = None
    human_review_required: bool = True

    def as_dict(self) -> dict[str, Any]:
        """Serialize the reconciliation break item to a JSON-ready dictionary."""

        return {
            "external_reference": self.external_reference,
            "category": self.category,
            "severity": self.severity,
            "qty_delta_mwh": None if self.qty_delta_mwh is None else round(self.qty_delta_mwh, 6),
            "price_delta": None if self.price_delta is None else round(self.price_delta, 6),
            "notional_delta": (
                None if self.notional_delta is None else round(self.notional_delta, 4)
            ),
            "provisional_value": self.provisional_value,
            "etrm_value": self.etrm_value,
            "advisory_resolution": self.advisory_resolution,
            "human_review_required": self.human_review_required,
        }


@dataclass(frozen=True, slots=True)
class ReconciliationTriageReport:
    """Deterministic ETRM vs Nexus reconciliation triage report."""

    items: tuple[ReconciliationBreak, ...]
    matched_count: int
    break_count: int
    counts_by_category: dict[str, int]
    counts_by_severity: dict[str, int]
    authoritative_source: str = "ETRM"
    human_review_required: bool = True

    def as_dict(self) -> dict[str, Any]:
        """Serialize the triage report to a JSON-ready dictionary."""

        return {
            "authoritative_source": self.authoritative_source,
            "human_review_required": self.human_review_required,
            "matched_count": self.matched_count,
            "break_count": self.break_count,
            "counts_by_category": dict(self.counts_by_category),
            "counts_by_severity": dict(self.counts_by_severity),
            "items": [item.as_dict() for item in self.items],
        }


def _index_by_reference(
    records: Sequence[ProvisionalTradeView] | Sequence[EtrmBookingView],
    *,
    label: str,
) -> dict[str, Any]:
    """Index trade views by normalized ``external_reference`` while rejecting duplicates."""

    indexed: dict[str, Any] = {}
    for rec in records:
        ref = rec.external_reference.strip()
        if not ref:
            raise ValueError(f"{label} contains an empty external_reference")
        if ref in indexed:
            raise ValueError(f"Duplicate external_reference {ref!r} in {label}")
        indexed[ref] = rec
    return indexed


def _norm_token(value: str) -> str:
    return value.strip().upper()


def triage_etrm_reconciliation(
    provisional: Sequence[ProvisionalTradeView],
    etrm_bookings: Sequence[EtrmBookingView],
    *,
    qty_tol_mwh: float = 0.5,
    price_tol: float = 0.005,
) -> ReconciliationTriageReport:
    """Reconcile Nexus provisional trades against authoritative ETRM bookings.

    Matches records one-to-one by ``external_reference`` and classifies every
    difference into explicit operational break categories with exact numeric
    deltas and Rule 8 / D44 advisory resolution guidance (ETRM always wins;
    Nexus never mutates ETRM bookings).

    Args:
        provisional: Provisional intraday trades captured in Nexus.
        etrm_bookings: Authoritative booked trades synced from the firm's ETRM.
        qty_tol_mwh: Maximum absolute quantity rounding tolerance in MWh (default ``0.5``).
        price_tol: Maximum absolute price rounding tolerance per unit (default ``0.005``).

    Returns:
        :class:`ReconciliationTriageReport` with deterministic item ordering and
        ``human_review_required=True``.

    Raises:
        ValueError: If tolerances are negative or duplicate/empty references exist.
    """

    if qty_tol_mwh < 0.0:
        raise ValueError(f"qty_tol_mwh must be non-negative, got {qty_tol_mwh!r}")
    if price_tol < 0.0:
        raise ValueError(f"price_tol must be non-negative, got {price_tol!r}")

    prov_map = _index_by_reference(provisional, label="provisional")
    etrm_map = _index_by_reference(etrm_bookings, label="etrm_bookings")

    all_refs = sorted(set(prov_map) | set(etrm_map))
    items: list[ReconciliationBreak] = []

    for ref in all_refs:
        prov = prov_map.get(ref)
        etrm = etrm_map.get(ref)

        if prov is not None and etrm is None:
            items.append(
                ReconciliationBreak(
                    external_reference=ref,
                    category="MISSING_IN_ETRM",
                    severity="CRITICAL",
                    qty_delta_mwh=-float(prov.quantity_mwh),
                    price_delta=None,
                    notional_delta=-float(prov.quantity_mwh) * float(prov.price),
                    provisional_value=(
                        f"{prov.side} {prov.quantity_mwh} MWh @ {prov.price} {prov.currency}"
                    ),
                    etrm_value=None,
                    advisory_resolution=(
                        "Trade exists in Nexus provisional blotter only and is not booked in the "
                        "ETRM. Verify with trader/middle office and book in the firm's ETRM if "
                        "executed; ETRM is the sole authoritative record and wins on any "
                        "difference (AGENTS.md Rule 8 / D44)."
                    ),
                    human_review_required=True,
                )
            )
            continue

        if prov is None and etrm is not None:
            items.append(
                ReconciliationBreak(
                    external_reference=ref,
                    category="MISSING_IN_NEXUS",
                    severity="WARN",
                    qty_delta_mwh=float(etrm.quantity_mwh),
                    price_delta=None,
                    notional_delta=float(etrm.quantity_mwh) * float(etrm.price),
                    provisional_value=None,
                    etrm_value=(
                        f"{etrm.side} {etrm.quantity_mwh} MWh @ {etrm.price} {etrm.currency}"
                    ),
                    advisory_resolution=(
                        "Authoritative booking exists in the ETRM with no matching provisional "
                        "copy in Nexus. ETRM wins on any difference; accept the ETRM booking into "
                        "Nexus after human review (Nexus never mutates the ETRM, AGENTS.md Rule 8)."
                    ),
                    human_review_required=True,
                )
            )
            continue

        assert prov is not None and etrm is not None
        qty_delta = float(etrm.quantity_mwh) - float(prov.quantity_mwh)
        same_currency = _norm_token(prov.currency) == _norm_token(etrm.currency)
        price_delta = float(etrm.price) - float(prov.price) if same_currency else None
        notional_delta = (
            float(etrm.quantity_mwh) * float(etrm.price)
            - float(prov.quantity_mwh) * float(prov.price)
            if same_currency
            else None
        )

        ref_breaks: list[ReconciliationBreak] = []

        if _norm_token(prov.side) != _norm_token(etrm.side):
            ref_breaks.append(
                ReconciliationBreak(
                    external_reference=ref,
                    category="SIDE_MISMATCH",
                    severity="CRITICAL",
                    qty_delta_mwh=qty_delta,
                    price_delta=price_delta,
                    notional_delta=notional_delta,
                    provisional_value=prov.side,
                    etrm_value=etrm.side,
                    advisory_resolution=(
                        f"Buy/sell side differs (Nexus={prov.side!r} vs ETRM={etrm.side!r}). "
                        "ETRM wins on any difference; replace the Nexus provisional copy with the "
                        "ETRM booking after trader confirmation (AGENTS.md Rule 8 / D44)."
                    ),
                    human_review_required=True,
                )
            )

        if (
            _norm_token(prov.hub) != _norm_token(etrm.hub)
            or prov.delivery_start != etrm.delivery_start
            or prov.delivery_end != etrm.delivery_end
        ):
            prov_desc = (
                f"{prov.hub} {prov.delivery_start.isoformat()}..{prov.delivery_end.isoformat()}"
            )
            etrm_desc = (
                f"{etrm.hub} {etrm.delivery_start.isoformat()}..{etrm.delivery_end.isoformat()}"
            )
            ref_breaks.append(
                ReconciliationBreak(
                    external_reference=ref,
                    category="HUB_OR_DATES_MISMATCH",
                    severity="CRITICAL",
                    qty_delta_mwh=qty_delta,
                    price_delta=price_delta,
                    notional_delta=notional_delta,
                    provisional_value=prov_desc,
                    etrm_value=etrm_desc,
                    advisory_resolution=(
                        f"Delivery hub or dates differ (Nexus={prov_desc} vs ETRM={etrm_desc}). "
                        "ETRM wins on any difference; adopt the ETRM booking into Nexus after "
                        "human review (Nexus never edits ETRM bookings, AGENTS.md Rule 8)."
                    ),
                    human_review_required=True,
                )
            )

        if abs(qty_delta) > qty_tol_mwh:
            ref_breaks.append(
                ReconciliationBreak(
                    external_reference=ref,
                    category="QTY_MISMATCH",
                    severity="CRITICAL",
                    qty_delta_mwh=qty_delta,
                    price_delta=price_delta,
                    notional_delta=notional_delta,
                    provisional_value=f"{prov.quantity_mwh} MWh",
                    etrm_value=f"{etrm.quantity_mwh} MWh",
                    advisory_resolution=(
                        f"Quantity differs by {qty_delta:+.3f} MWh (tolerance={qty_tol_mwh} MWh). "
                        "ETRM wins on any difference; supersede the Nexus provisional volume with "
                        "the authoritative ETRM booking after human review (AGENTS.md Rule 8)."
                    ),
                    human_review_required=True,
                )
            )

        if (not same_currency) or (price_delta is not None and abs(price_delta) > price_tol):
            price_severity: BreakSeverity = (
                "CRITICAL"
                if (not same_currency or abs(price_delta or 0.0) >= 0.50)
                else "WARN"
            )
            delta_text = (
                f"currency mismatch ({prov.currency} vs {etrm.currency})"
                if not same_currency
                else f"{price_delta:+.4f} {etrm.currency} (tolerance={price_tol})"
            )
            ref_breaks.append(
                ReconciliationBreak(
                    external_reference=ref,
                    category="PRICE_MISMATCH",
                    severity=price_severity,
                    qty_delta_mwh=qty_delta,
                    price_delta=price_delta,
                    notional_delta=notional_delta,
                    provisional_value=f"{prov.price} {prov.currency}",
                    etrm_value=f"{etrm.price} {etrm.currency}",
                    advisory_resolution=(
                        f"Price/currency break: {delta_text}. ETRM wins on any difference; "
                        "supersede the Nexus provisional mark with the authoritative ETRM booking "
                        "after trader review (AGENTS.md Rule 8 / D44)."
                    ),
                    human_review_required=True,
                )
            )

        if _norm_token(prov.counterparty) != _norm_token(etrm.counterparty):
            ref_breaks.append(
                ReconciliationBreak(
                    external_reference=ref,
                    category="COUNTERPARTY_MISMATCH",
                    severity="WARN",
                    qty_delta_mwh=qty_delta,
                    price_delta=price_delta,
                    notional_delta=notional_delta,
                    provisional_value=prov.counterparty,
                    etrm_value=etrm.counterparty,
                    advisory_resolution=(
                        f"Counterparty differs (Nexus={prov.counterparty!r} vs "
                        f"ETRM={etrm.counterparty!r}). ETRM wins on any difference; update Nexus "
                        "view from the ETRM booking after review (AGENTS.md Rule 8)."
                    ),
                    human_review_required=True,
                )
            )

        if not ref_breaks:
            items.append(
                ReconciliationBreak(
                    external_reference=ref,
                    category="MATCHED",
                    severity="INFO",
                    qty_delta_mwh=qty_delta,
                    price_delta=price_delta,
                    notional_delta=notional_delta,
                    provisional_value=f"{prov.quantity_mwh} MWh @ {prov.price} {prov.currency}",
                    etrm_value=f"{etrm.quantity_mwh} MWh @ {etrm.price} {etrm.currency}",
                    advisory_resolution=(
                        "Provisional Nexus trade matches authoritative ETRM booking within "
                        "tolerance; ETRM remains the sole system of record (AGENTS.md Rule 8)."
                    ),
                    human_review_required=True,
                )
            )
        else:
            items.extend(ref_breaks)

    counts_by_category: dict[str, int] = {cat: 0 for cat in ALL_BREAK_CATEGORIES}
    counts_by_severity: dict[str, int] = {"INFO": 0, "WARN": 0, "CRITICAL": 0}
    for item in items:
        counts_by_category[item.category] += 1
        counts_by_severity[item.severity] += 1

    matched_count = counts_by_category["MATCHED"]
    break_count = len(items) - matched_count

    return ReconciliationTriageReport(
        items=tuple(items),
        matched_count=matched_count,
        break_count=break_count,
        counts_by_category=counts_by_category,
        counts_by_severity=counts_by_severity,
        authoritative_source="ETRM",
        human_review_required=True,
    )
