"""Gas price calorific/FX conversion and curve roll-calendar validation.

Pure domain plumbing guards for European natural gas desks:

1. **Calorific & Delivery-Matched Forward FX Conversion** (:func:`convert_gas_price`):
   Converts between ``EUR/MWh``, ``GBP/MWh``, ``GBp/th`` (``p/th``), ``GBP/th``,
   ``USD/MMBtu``, ``EUR/MMBtu``, ``USD/MWh``, ``EUR/GJ``, and ``USD/GJ`` using
   standard conversion factors (:data:`MMBTU_PER_MWH`, :data:`THERMS_PER_MWH`,
   :data:`GJ_PER_MWH`), optional Gross-to-Net calorific adjustment
   (``gcv_ncv_ratio``), and explicit delivery-matched forward FX validation
   against the European gas standard **20th of M+1** payment date.
2. **Curve Roll Calendar Validation** (:func:`validate_curve_roll_calendar`):
   Checks Continental ``06:00 CET/CEST`` vs UK/NBP ``05:00 GMT/BST`` gas-day
   roll alignment, flags expired prompt/month contracts, and verifies 3-day /
   4-day bank-holiday-extended weekend (``WE``) blocks.

Pure domain module: no database, no HTTP, no clock. Advisory only.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

#: Standard International Steam Table (IT) energy conversion factors per MWh (GCV basis).
MMBTU_PER_MWH: float = 3.412141633
THERMS_PER_MWH: float = 34.12141633
GJ_PER_MWH: float = 3.6

#: Standard European gas payment day-of-month in delivery month M+1 (EFET / NBP / TTF convention).
EUROPEAN_GAS_PAYMENT_DAY: int = 20

#: Local wall-clock gas-day start hours (both equal 05:00 UTC winter / 04:00 UTC summer).
CONTINENTAL_GAS_DAY_START_HOUR_LOCAL: int = 6
UK_GAS_DAY_START_HOUR_LOCAL: int = 5

#: Hubs following the UK 05:00 GMT/BST local gas-day roll convention.
UK_GAS_DAY_HUBS: frozenset[str] = frozenset({"NBP", "UK", "GB", "BACTON_UK"})

_MONTH_CODE_RE = re.compile(r"^(?P<year>\d{4})-(?P<month>\d{2})$")

# Mapping normalized unit token -> (major_currency, currency_scale_to_major, energy_units_per_mwh)
_UNIT_SPECS: dict[str, tuple[str, float, float]] = {
    "EUR/MWH": ("EUR", 1.0, 1.0),
    "GBP/MWH": ("GBP", 1.0, 1.0),
    "USD/MWH": ("USD", 1.0, 1.0),
    "GBP/TH": ("GBP", 1.0, THERMS_PER_MWH),
    "GBP/THERM": ("GBP", 1.0, THERMS_PER_MWH),
    "P/TH": ("GBP", 0.01, THERMS_PER_MWH),
    "P/THERM": ("GBP", 0.01, THERMS_PER_MWH),
    "GBPENCE/TH": ("GBP", 0.01, THERMS_PER_MWH),
    "USD/MMBTU": ("USD", 1.0, MMBTU_PER_MWH),
    "EUR/MMBTU": ("EUR", 1.0, MMBTU_PER_MWH),
    "GBP/MMBTU": ("GBP", 1.0, MMBTU_PER_MWH),
    "EUR/GJ": ("EUR", 1.0, GJ_PER_MWH),
    "USD/GJ": ("USD", 1.0, GJ_PER_MWH),
    "GBP/GJ": ("GBP", 1.0, GJ_PER_MWH),
}


def _parse_unit(unit: str) -> tuple[str, float, float]:
    """Parse a gas price unit preserving case sensitivity for ``GBp`` (pence) vs ``GBP``."""

    cleaned = unit.strip()
    if cleaned in ("GBp/th", "GBp/therm"):
        return ("GBP", 0.01, THERMS_PER_MWH)
    upper = cleaned.upper()
    if upper in _UNIT_SPECS:
        return _UNIT_SPECS[upper]
    raise ValueError(f"Unsupported gas price unit: {unit!r}")


def _parse_date(value: date | str, *, field_name: str) -> date:
    """Parse a ``date`` or ISO ``YYYY-MM-DD`` string."""

    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError as exc:
            raise ValueError(f"Invalid ISO date for {field_name}: {value!r}") from exc
    raise TypeError(f"{field_name} must be a date or ISO string, got {type(value).__name__}")


def _parse_delivery_month(delivery_month: date | str) -> tuple[int, int]:
    """Resolve ``delivery_month`` (date, ``YYYY-MM``, or ``YYYY-MM-DD``) to ``(year, month)``."""

    if isinstance(delivery_month, date):
        return delivery_month.year, delivery_month.month
    if isinstance(delivery_month, str):
        stripped = delivery_month.strip()
        match = _MONTH_CODE_RE.match(stripped)
        if match:
            year = int(match.group("year"))
            month = int(match.group("month"))
            if not (1 <= month <= 12):
                raise ValueError(f"Invalid delivery_month: {delivery_month!r}")
            return year, month
        parsed = _parse_date(stripped, field_name="delivery_month")
        return parsed.year, parsed.month
    raise TypeError(
        f"delivery_month must be date or string, got {type(delivery_month).__name__}"
    )


def european_gas_payment_date(delivery_month: date | str) -> date:
    """Return the European gas standard settlement date (20th of M+1) for ``delivery_month``.

    Args:
        delivery_month: Delivery month as a ``date``, ``"YYYY-MM"``, or ``"YYYY-MM-DD"``.

    Returns:
        Calendar date representing the 20th day of the month immediately following
        ``delivery_month``.
    """

    year, month = _parse_delivery_month(delivery_month)
    if month == 12:
        return date(year + 1, 1, EUROPEAN_GAS_PAYMENT_DAY)
    return date(year, month + 1, EUROPEAN_GAS_PAYMENT_DAY)


@dataclass(frozen=True, slots=True)
class GasPriceConversionResult:
    """Result of calorific and delivery-matched forward FX gas price conversion.

    Attributes:
        source_price: Input quote in ``source_unit``.
        source_unit: Original price unit string.
        converted_price: Output price in ``target_unit``.
        target_unit: Target price unit string.
        fx_rate: Explicit forward FX multiplier (1 major source currency -> target currency).
        fx_payment_date: Value/settlement date of the supplied FX rate.
        expected_payment_date: European gas standard 20th-of-M+1 settlement date.
        delivery_month: Canonical ``YYYY-MM`` delivery month label.
        gcv_ncv_ratio: Calorific basis adjustment ratio applied (1.0 when both sides match).
        fx_date_aligned: ``True`` iff ``fx_payment_date == expected_payment_date``.
        warnings: Explicit warnings when FX settlement date or parameters are misaligned.
    """

    source_price: float
    source_unit: str
    converted_price: float
    target_unit: str
    fx_rate: float
    fx_payment_date: date
    expected_payment_date: date
    delivery_month: str
    gcv_ncv_ratio: float
    fx_date_aligned: bool
    warnings: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        """Serialize the conversion result to a JSON-ready dictionary."""

        return {
            "source_price": self.source_price,
            "source_unit": self.source_unit,
            "converted_price": round(self.converted_price, 6),
            "target_unit": self.target_unit,
            "fx_rate": self.fx_rate,
            "fx_payment_date": self.fx_payment_date.isoformat(),
            "expected_payment_date": self.expected_payment_date.isoformat(),
            "delivery_month": self.delivery_month,
            "gcv_ncv_ratio": self.gcv_ncv_ratio,
            "fx_date_aligned": self.fx_date_aligned,
            "warnings": list(self.warnings),
        }


def convert_gas_price(
    price: float,
    from_unit: str,
    to_unit: str,
    *,
    fx_rate: float,
    fx_payment_date: date | str,
    delivery_month: date | str,
    gcv_ncv_ratio: float = 1.0,
) -> GasPriceConversionResult:
    """Convert a gas price across energy/currency units with delivery-matched forward FX checks.

    Args:
        price: Input market or contract price in ``from_unit``.
        from_unit: Source unit (e.g. ``"GBp/th"``, ``"USD/MMBtu"``, ``"EUR/MWh"``, ``"EUR/GJ"``).
        to_unit: Target unit (e.g. ``"EUR/MWh"``, ``"GBp/th"``, ``"USD/MMBtu"``).
        fx_rate: Explicit forward FX rate converting 1 unit of major source currency into
            1 unit of major target currency (must be strictly positive).
        fx_payment_date: Settlement/value date of ``fx_rate`` (checked against the European
            gas standard 20th-of-M+1 payment date).
        delivery_month: Delivery month (``date``, ``"YYYY-MM"``, or ``"YYYY-MM-DD"``).
        gcv_ncv_ratio: Optional calorific basis multiplier (e.g. ``1.109`` for NCV->GCV
            conversion when comparing LCV/NCV to HCV/GCV hubs; default ``1.0``).

    Returns:
        :class:`GasPriceConversionResult` with converted price and FX alignment flags.

    Raises:
        ValueError: If numeric inputs are non-finite/non-positive or units are unknown.
    """

    price_f = float(price)
    fx_f = float(fx_rate)
    ratio_f = float(gcv_ncv_ratio)

    if not math.isfinite(price_f):
        raise ValueError(f"price must be finite, got {price!r}")
    if not math.isfinite(fx_f) or fx_f <= 0.0:
        raise ValueError(f"fx_rate must be finite and positive, got {fx_rate!r}")
    if not math.isfinite(ratio_f) or ratio_f <= 0.0:
        raise ValueError(f"gcv_ncv_ratio must be finite and positive, got {gcv_ncv_ratio!r}")

    from_ccy, from_scale, from_per_mwh = _parse_unit(from_unit)
    to_ccy, to_scale, to_per_mwh = _parse_unit(to_unit)

    fx_date = _parse_date(fx_payment_date, field_name="fx_payment_date")
    year, month = _parse_delivery_month(delivery_month)
    delivery_month_label = f"{year:04d}-{month:02d}"
    expected_pay_date = european_gas_payment_date(delivery_month_label)

    # Convert source price -> major source currency per MWh -> apply calorific ratio & FX -> target.
    source_major_per_mwh = price_f * from_scale * from_per_mwh * ratio_f
    target_major_per_mwh = source_major_per_mwh * fx_f
    converted_price = target_major_per_mwh / (to_scale * to_per_mwh)

    warnings: list[str] = []
    fx_date_aligned = fx_date == expected_pay_date
    if not fx_date_aligned:
        day_diff = (fx_date - expected_pay_date).days
        warnings.append(
            f"FX payment date {fx_date.isoformat()} does not match European gas standard "
            f"20th-of-M+1 settlement date {expected_pay_date.isoformat()} for delivery month "
            f"{delivery_month_label} (delta={day_diff:+d}d); use delivery-matched forward FX "
            f"to avoid FX carry/basis leakage."
        )
    if from_ccy == to_ccy and abs(fx_f - 1.0) > 1e-9:
        warnings.append(
            f"Same-currency conversion ({from_ccy} -> {to_ccy}) supplied non-unit fx_rate={fx_f}; "
            f"expected 1.0."
        )

    return GasPriceConversionResult(
        source_price=price_f,
        source_unit=from_unit.strip(),
        converted_price=converted_price,
        target_unit=to_unit.strip(),
        fx_rate=fx_f,
        fx_payment_date=fx_date,
        expected_payment_date=expected_pay_date,
        delivery_month=delivery_month_label,
        gcv_ncv_ratio=ratio_f,
        fx_date_aligned=fx_date_aligned,
        warnings=tuple(warnings),
    )


FindingSeverity = Literal["INFO", "WARN", "CRITICAL"]


@dataclass(frozen=True, slots=True)
class CurveRollProduct:
    """One quoted curve product checked by :func:`validate_curve_roll_calendar`.

    Attributes:
        product_code: Desk product label (e.g. ``"DA"``, ``"WE"``, ``"M+1"``, ``"2027-01"``).
        hub: Delivery hub identifier (e.g. ``"TTF"``, ``"THE"``, ``"NBP"``).
        delivery_start: First gas day of delivery (inclusive).
        delivery_end: Last gas day of delivery (inclusive).
        gas_day_start_hour_local: Optional local roll hour reported by the source feed
            (Continental = ``6`` for 06:00 CET/CEST; UK/NBP = ``5`` for 05:00 GMT/BST).
        product_kind: Optional explicit kind (``"DA"``, ``"WE"``, ``"MONTH"``, ``"BOM"``,
            ``"QUARTER"``, ``"SEASON"``); inferred from ``product_code`` when omitted.
    """

    product_code: str
    hub: str
    delivery_start: date
    delivery_end: date
    gas_day_start_hour_local: int | None = None
    product_kind: str = ""


@dataclass(frozen=True, slots=True)
class CurveRollFinding:
    """One roll-calendar or gas-day alignment finding."""

    code: str
    severity: FindingSeverity
    product_code: str
    hub: str
    message: str

    def as_dict(self) -> dict[str, Any]:
        """Serialize the finding to a plain dictionary."""

        return {
            "code": self.code,
            "severity": self.severity,
            "product_code": self.product_code,
            "hub": self.hub,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class CurveRollValidationReport:
    """Summary of curve roll-calendar, gas-day alignment, and holiday weekend checks."""

    trade_date: date
    checked_count: int
    findings: tuple[CurveRollFinding, ...]
    extended_weekends: tuple[dict[str, Any], ...]
    is_valid: bool

    def as_dict(self) -> dict[str, Any]:
        """Serialize the validation report to a JSON-ready dictionary."""

        return {
            "trade_date": self.trade_date.isoformat(),
            "checked_count": self.checked_count,
            "is_valid": self.is_valid,
            "findings": [item.as_dict() for item in self.findings],
            "extended_weekends": list(self.extended_weekends),
        }


def _expected_roll_hour_local(hub: str) -> int:
    """Return the expected local gas-day roll hour for ``hub``."""

    if hub.strip().upper() in UK_GAS_DAY_HUBS:
        return UK_GAS_DAY_START_HOUR_LOCAL
    return CONTINENTAL_GAS_DAY_START_HOUR_LOCAL


def _infer_product_kind(product_code: str, explicit_kind: str) -> str:
    """Infer normalized product kind from explicit hint or product code."""

    if explicit_kind.strip():
        return explicit_kind.strip().upper()
    code = product_code.strip().upper()
    if code in {"DA", "DAY_AHEAD", "DAY-AHEAD"} or code.startswith("DA_") or code.startswith("DA-"):
        return "DA"
    if code in {"WE", "WKND", "WEEKEND"} or code.startswith("WE_") or code.startswith("WE-"):
        return "WE"
    if code in {"BOM", "BALMO", "BALANCE_OF_MONTH"}:
        return "BOM"
    if (
        code in {"M+1", "M+2", "M+3", "FM", "FRONT_MONTH"}
        or code.startswith("M+")
        or _MONTH_CODE_RE.match(code) is not None
    ):
        return "MONTH"
    return "OTHER"


def _expected_weekend_block(
    anchor_saturday: date,
    holiday_set: frozenset[date],
) -> tuple[date, date]:
    """Expand a Saturday-Sunday weekend across contiguous preceding/following bank holidays."""

    start = anchor_saturday
    while (start - timedelta(days=1)) in holiday_set:
        start -= timedelta(days=1)

    end = anchor_saturday + timedelta(days=1)  # Sunday
    while (end + timedelta(days=1)) in holiday_set:
        end += timedelta(days=1)
    return start, end


def _find_anchor_saturday(delivery_start: date, delivery_end: date, trade_date: date) -> date:
    """Locate the Saturday anchored to a weekend contract (or next Saturday after trade_date)."""

    cursor = delivery_start
    while cursor <= delivery_end:
        if cursor.weekday() == 5:  # Saturday
            return cursor
        cursor += timedelta(days=1)
    days_until_sat = (5 - trade_date.weekday()) % 7
    if days_until_sat == 0:
        days_until_sat = 7
    return trade_date + timedelta(days=days_until_sat)


def _coerce_product(item: CurveRollProduct | Mapping[str, Any]) -> CurveRollProduct:
    """Accept either a :class:`CurveRollProduct` or a compatible mapping."""

    if isinstance(item, CurveRollProduct):
        return item
    if isinstance(item, Mapping):
        return CurveRollProduct(
            product_code=str(item["product_code"]),
            hub=str(item["hub"]),
            delivery_start=_parse_date(item["delivery_start"], field_name="delivery_start"),
            delivery_end=_parse_date(item["delivery_end"], field_name="delivery_end"),
            gas_day_start_hour_local=(
                None
                if item.get("gas_day_start_hour_local") is None
                else int(item["gas_day_start_hour_local"])
            ),
            product_kind=str(item.get("product_kind", "")),
        )
    raise TypeError(
        f"products entries must be CurveRollProduct or Mapping, got {type(item).__name__}"
    )


def validate_curve_roll_calendar(
    trade_date: date | str,
    products: Sequence[CurveRollProduct | Mapping[str, Any]],
    *,
    holidays: Iterable[date | str] = (),
) -> CurveRollValidationReport:
    """Validate curve roll alignment, gas-day roll hours, expiry, and holiday-extended weekends.

    Args:
        trade_date: As-of trading date.
        products: Quoted curve products to validate.
        holidays: Exchange/bank holiday dates used to detect 3-day or 4-day extended ``WE``
            weekend blocks (e.g. Good Friday + Sat + Sun + Easter Monday).

    Returns:
        :class:`CurveRollValidationReport` summarizing all findings and detected extended
        bank-holiday weekend blocks.
    """

    as_of = _parse_date(trade_date, field_name="trade_date")
    holiday_set = frozenset(_parse_date(h, field_name="holidays") for h in holidays)
    coerced = [_coerce_product(item) for item in products]

    findings: list[CurveRollFinding] = []
    extended_weekends: list[dict[str, Any]] = []

    for prod in coerced:
        hub_upper = prod.hub.strip().upper()
        kind = _infer_product_kind(prod.product_code, prod.product_kind)

        # 1. Continental 06:00 CET/CEST vs UK/NBP 05:00 GMT/BST gas-day roll check.
        expected_hour = _expected_roll_hour_local(hub_upper)
        actual_hour = prod.gas_day_start_hour_local
        if actual_hour is not None and actual_hour != expected_hour:
            region_label = (
                "UK/NBP (05:00 GMT/BST)" if expected_hour == 5 else "Continental (06:00 CET/CEST)"
            )
            findings.append(
                CurveRollFinding(
                    code="GAS_DAY_ROLL_MISMATCH",
                    severity="CRITICAL",
                    product_code=prod.product_code,
                    hub=hub_upper,
                    message=(
                        f"{hub_upper} requires {region_label} gas-day roll hour "
                        f"({expected_hour:02d}:00 local), got {actual_hour:02d}:00."
                    ),
                )
            )

        # 2. Basic delivery range validity and contract expiry checks.
        if prod.delivery_end < prod.delivery_start:
            findings.append(
                CurveRollFinding(
                    code="INVALID_DELIVERY_RANGE",
                    severity="CRITICAL",
                    product_code=prod.product_code,
                    hub=hub_upper,
                    message=(
                        f"delivery_end ({prod.delivery_end.isoformat()}) precedes "
                        f"delivery_start ({prod.delivery_start.isoformat()})."
                    ),
                )
            )
            continue

        if prod.delivery_end < as_of:
            findings.append(
                CurveRollFinding(
                    code="EXPIRED_CONTRACT",
                    severity="CRITICAL",
                    product_code=prod.product_code,
                    hub=hub_upper,
                    message=(
                        f"Contract delivery ended on {prod.delivery_end.isoformat()}, "
                        f"before trade_date {as_of.isoformat()}."
                    ),
                )
            )
        elif kind == "DA" and prod.delivery_start <= as_of:
            findings.append(
                CurveRollFinding(
                    code="EXPIRED_PROMPT_CONTRACT",
                    severity="CRITICAL",
                    product_code=prod.product_code,
                    hub=hub_upper,
                    message=(
                        f"Day-Ahead contract starts on {prod.delivery_start.isoformat()} "
                        f"(<= trade_date {as_of.isoformat()}); prompt contract has rolled/expired."
                    ),
                )
            )
        elif kind == "MONTH" and prod.delivery_start <= as_of:
            findings.append(
                CurveRollFinding(
                    code="EXPIRED_MONTH_CONTRACT",
                    severity="CRITICAL",
                    product_code=prod.product_code,
                    hub=hub_upper,
                    message=(
                        f"Forward month contract {prod.product_code} already entered delivery on "
                        f"{prod.delivery_start.isoformat()} (<= trade_date {as_of.isoformat()}); "
                        f"roll forward to next month or quote as BOM."
                    ),
                )
            )

        # 3. Extended bank-holiday weekend (WE) block validation (3-day / 4-day holiday weekends).
        if kind == "WE":
            anchor_sat = _find_anchor_saturday(prod.delivery_start, prod.delivery_end, as_of)
            exp_start, exp_end = _expected_weekend_block(anchor_sat, holiday_set)
            exp_days = (exp_end - exp_start).days + 1
            actual_days = (prod.delivery_end - prod.delivery_start).days + 1
            is_aligned = prod.delivery_start == exp_start and prod.delivery_end == exp_end

            if exp_days >= 3:
                extended_weekends.append(
                    {
                        "product_code": prod.product_code,
                        "hub": hub_upper,
                        "expected_start": exp_start.isoformat(),
                        "expected_end": exp_end.isoformat(),
                        "expected_days": exp_days,
                        "actual_start": prod.delivery_start.isoformat(),
                        "actual_end": prod.delivery_end.isoformat(),
                        "actual_days": actual_days,
                        "aligned": is_aligned,
                    }
                )

            if not is_aligned:
                actual_span = f"{prod.delivery_start.isoformat()}..{prod.delivery_end.isoformat()}"
                findings.append(
                    CurveRollFinding(
                        code="EXTENDED_WEEKEND_MISALIGNED",
                        severity="CRITICAL",
                        product_code=prod.product_code,
                        hub=hub_upper,
                        message=(
                            f"WE contract covers {actual_span} ({actual_days}d), "
                            f"but bank-holiday calendar requires "
                            f"{exp_start.isoformat()}..{exp_end.isoformat()} ({exp_days}d)."
                        ),
                    )
                )

    is_valid = all(item.severity != "CRITICAL" for item in findings)
    return CurveRollValidationReport(
        trade_date=as_of,
        checked_count=len(coerced),
        findings=tuple(findings),
        extended_weekends=tuple(extended_weekends),
        is_valid=is_valid,
    )
