"""Immutable economic snapshot of one upstream resource contract revision.

S1a of the contract payment integration plan (repository
baseline ``1676b98``): the immutable economic payload a captured contract
revision persists, plus a strict mapping from today's legacy contract payload.
This module stays a pure domain contract — persistence is slice S1b
(baseline ``f396492``) and lives in ``db/repositories/route_cost.py``, which
stores this payload's canonical JSON/hash; no route, UI or startup wiring
exists.

Why: an upstream contract is currently one mutable row whose ``notes`` JSON
carries three economic costs, so a valuation cannot cite an immutable economic
record and a display rename is indistinguishable from a price change. The
snapshot separates them: :class:`ContractDisplayMetadata` holds what a desk
sees and never enters the economic hash;
:class:`UpstreamContractEconomicSnapshot` holds the economic content with an
explicit ``schema_version`` and a canonical deterministic hash suitable for
replay.

Boundaries and non-claims (see the plan's missing-input policy):

* No payment terms are inferred. In the default ``upstream-contract-
  revision/v1`` schema (also the schema every legacy mapping produces)
  ``payment_terms`` is always ``null``: the legacy lag integers are captured
  verbatim as legacy cash lags, never as dates, anchors, calendars or day
  counts. The v2 compatibility step (same complete field set) may carry terms
  only when a caller explicitly declares schema v2 and supplies a validated
  :class:`ContractPaymentTerms` value or ``null``; this module re-encodes that
  declaration strictly but never infers, defaults, resolves or converts one.
* No historical validity is invented. No effective/recorded date is part of
  the snapshot; the legacy row's ``updated_at_utc`` is the last row update
  time, not migration time, and it says nothing about when the economics
  applied. A capture time belongs to future persistence and the historic
  validity of these values is unknown.
* No business validation is duplicated. The payload carries no sign or range
  policy (the current write path refuses negative prices); the legacy mapper
  records stored values verbatim and never clamps them the way the optimizer's
  ``non_negative_number`` does. Missing optional values stay ``null``, never
  ``0``.
* No ontology type is added. Field names follow the existing
  ``UpstreamResourceContract`` binding and the current payload; no new
  ``StrEnum`` or ontology concept is introduced, so no ontology review is
  needed yet (plan section 2.6 keeps that decision open).
* No arithmetic moves. The legacy optimizer and its payloads are untouched.

Numeric discipline: economic values are exact ``Decimal`` values or ``None``;
``bool``, floats and non-finite values are refused by the payload. The single
place where a legacy binary float becomes a ``Decimal`` is the legacy mapping
helper, which uses the shortest round-trip decimal string (``str(float)``).
``legacy_float64`` is the legacy *capture precision ceiling*, not a claim that
every captured value was literally a float: legacy ints and exact decimal
strings convert losslessly and stay under the same ceiling label, because the
original typed precision of a value stored as a binary float is not
recoverable.

Canonical replay: every ``Decimal`` serializes as an exact decimal string, list
order is preserved, the schema version and ``payment_terms`` are always
included (``null``, or in v2 the strict nested ``contract-payment-terms/v1``
canonical document), and :meth:`UpstreamContractEconomicSnapshot.content_hash`
is SHA-256 over that canonical JSON (sorted keys, no insignificant whitespace,
UTF-8).
Serialization is memory-safe: a generous documented storage guard — never a
market or accounting rule — refuses a coefficient or plain-notation length
beyond what this schema could store *before* any value is formatted, so a
pathological value such as ``Decimal("1e999999999")`` cannot allocate
unbounded memory. Decoding is the strict inverse: it accepts only the exact
plain-notation spelling serialization produces (no whitespace padding,
underscores, plus sign or exponent notation). The hash is an integrity/identity
check for an immutable revision — never a signature.

Version compatibility (domain-only step, before any storage/write/read
integration): default construction and the legacy mapping stay v1 and v1
bytes/hashes are unchanged (pinned by a golden test). An explicit v2
construction accepts only a validated payment-terms value or ``null``, and the
canonical decoder dispatches on the exact schema version: every version
requires the exact complete field set including ``payment_terms`` (a missing
field is a field-set violation, never inherited from a parent revision), v1
requires ``null`` terms, and v2 requires ``null`` or a strict nested
``contract-payment-terms/v1`` canonical document. Unknown versions and invalid
terms fail closed with fixed sanitized codes and messages that never echo the
supplied content. No version is converted into another, no parent revision or
mutable row is consulted during decode, and this step claims no persistence,
write-path, read-path, date resolution, cash math or lifecycle integration.

Boundary with the current notes parser: ``db/repositories/route_cost.py`` and
``application/resource_pool.py`` parse the same notes column, but this pure
domain module must not import ``db``/``application`` (Architecture V2
dependency direction), so the JSON-object-or-empty semantics are re-implemented
here with one deliberate difference: a non-empty notes value that is not a JSON
object is recorded as an explicit mapping issue instead of being silently
treated as empty. ``tests/unit/test_contract_revision_payload.py`` asserts the
structured note field names stay in sync with the repository.

The module is pure domain code: the standard library plus the reviewed sibling
payment-terms domain module, no I/O, no clock, no randomness; identical inputs
produce byte-identical canonical JSON and hashes.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from typing import Self

from eurogas_nexus.domain.route_cost.payment_terms import (
    ContractPaymentTerms,
    ContractPaymentTermsError,
)

CONTRACT_REVISION_SCHEMA_VERSION = "upstream-contract-revision/v1"

#: Schema version that may carry explicitly declared payment terms. It is never
#: produced by default construction, the legacy mapping or any conversion: a
#: caller must declare it and supply a validated terms value or ``null``.
CONTRACT_REVISION_SCHEMA_VERSION_V2 = "upstream-contract-revision/v2"

#: Schema version that records the contract price currency. v1 and v2 predate
#: the currency and every price they hold is GBP/MWh, so their bytes and hashes
#: stay as they are; a contract priced in another currency is captured as v3,
#: which also may carry declared payment terms like v2.
CONTRACT_REVISION_SCHEMA_VERSION_V3 = "upstream-contract-revision/v3"

#: Schema version that records funding segments (#14): v3 plus
#: ``financing_tranches``, each a lender's principal (in the contract's currency) at
#: its own rate and day count. Produced only for a contract that declares segments, so
#: every v1-v3 revision keeps its bytes and hash.
CONTRACT_REVISION_SCHEMA_VERSION_V4 = "upstream-contract-revision/v4"

#: Schema version that records the contract kind: v4 plus
#: ``contract_kind``, the validated ``kind_terms``, ``unmodelled_terms`` and the
#: ``master_contract_id``; funding segments may be empty. Produced only for a row that has a
#: kind other than ``SUPPLY_GSA`` or any of the other three, so every row written before
#: kinds keeps its v1-v4 bytes and hash.
CONTRACT_REVISION_SCHEMA_VERSION_V5 = "upstream-contract-revision/v5"

#: Every version this module accepts. v1 and v2 declare the same complete field
#: set; v3 adds ``contract_price_currency``.
_REVIEWED_REVISION_SCHEMA_VERSIONS = frozenset(
    {
        CONTRACT_REVISION_SCHEMA_VERSION,
        CONTRACT_REVISION_SCHEMA_VERSION_V2,
        CONTRACT_REVISION_SCHEMA_VERSION_V3,
        CONTRACT_REVISION_SCHEMA_VERSION_V4,
        CONTRACT_REVISION_SCHEMA_VERSION_V5,
    }
)

#: Versions that record the price currency (v4 is a superset of v3).
_CURRENCY_SCHEMA_VERSIONS = frozenset(
    {
        CONTRACT_REVISION_SCHEMA_VERSION_V3,
        CONTRACT_REVISION_SCHEMA_VERSION_V4,
        CONTRACT_REVISION_SCHEMA_VERSION_V5,
    }
)
#: Versions that record funding segments (v5 may record none).
_TRANCHE_SCHEMA_VERSIONS = frozenset(
    {CONTRACT_REVISION_SCHEMA_VERSION_V4, CONTRACT_REVISION_SCHEMA_VERSION_V5}
)
_KIND_FIELDS = ("contract_kind", "kind_terms", "unmodelled_terms", "master_contract_id")
_DEFAULT_KIND = "SUPPLY_GSA"
_TRANCHES_FIELD = "financing_tranches"
_TRANCHE_DAY_COUNTS = frozenset({"ACT/365F", "ACT/360"})
_TRANCHE_FIELDS = frozenset({"lender", "principal", "annual_rate_pct", "day_count"})
_MAX_TRANCHES = 32

#: Currencies a contract price may be recorded in; v1/v2 imply GBP.
_CONTRACT_PRICE_CURRENCIES = frozenset({"GBP", "EUR", "USD"})
_PRICE_CURRENCY_FIELD = "contract_price_currency"

#: Reviewed capture-origin label for the first persistence slice (S1b): the
#: revision records what the mutable legacy row contained when a caller
#: explicitly captured it. It is *not* a claim about when those economics
#: applied; no effective date is recorded anywhere.
CAPTURE_ORIGIN_LEGACY_CAPTURE = "legacy_capture"

#: Reviewed provenance labels for the numeric representation of a snapshot.
#: ``legacy_float64`` is the legacy capture path's precision ceiling: a value
#: stored as a binary float (or a JSON number read back as one) is captured via
#: its shortest round-trip string and its original typed precision is not
#: recoverable. It does not mean every value was literally a float — legacy
#: ints and exact decimal strings convert losslessly and stay under this
#: ceiling. New captures use ``exact_decimal``.
SOURCE_PRECISION_EXACT_DECIMAL = "exact_decimal"
SOURCE_PRECISION_LEGACY_FLOAT64 = "legacy_float64"

_REVIEWED_SOURCE_PRECISIONS = frozenset(
    {SOURCE_PRECISION_EXACT_DECIMAL, SOURCE_PRECISION_LEGACY_FLOAT64}
)

#: Stable mapping-issue codes recorded inside the economic snapshot.
LEGACY_NOTES_NOT_STRUCTURED = "legacy_notes_not_structured_json"
LEGACY_STRUCTURED_VALUE_CONFLICT = "legacy_structured_value_conflict"

#: Stable refusal code for a decimal value outside the storage guards below.
DECIMAL_STORAGE_BOUNDS_EXCEEDED = "decimal_storage_bounds_exceeded"

#: Stable refusal code for a canonical-document decimal spelling that is not
#: the exact plain-notation text this module serializes.
CANONICAL_DECIMAL_NOT_CANONICAL = "canonical_decimal_not_canonical"

#: Generous serialization/storage guards — deliberately NOT market, credit or
#: accounting rules, and not tied to any business range. They only bound the
#: memory a single decimal value may demand when it becomes canonical
#: plain-notation text, so a pathological coefficient or exponent such as
#: ``Decimal("1e999999999")`` is refused before ``format(value, "f")`` can try
#: to allocate its multi-gigabyte plain representation. Realistic contract
#: values sit many orders of magnitude inside these bounds.
MAX_DECIMAL_COEFFICIENT_DIGITS = 10_000
MAX_DECIMAL_PLAIN_TEXT_LENGTH = 100_000

#: Legacy notes keys that hold economic costs. Must stay in sync with
#: ``db/repositories/route_cost.py::_STRUCTURED_NOTE_FIELDS``; the focused test
#: suite fails on drift.
_STRUCTURED_ECONOMIC_NOTE_FIELDS = (
    "variable_cost_gbp_mwh",
    "regas_fee_gbp_mwh",
    "fuel_loss_allowance_pct",
)

_REQUIRED_DECIMAL_FIELDS = (
    "delivery_quantity_mwh_per_day",
    "contract_price_gbp_mwh",
    "delivery_tolerance_pct",
    "nomination_tolerance_pct",
    "annual_financing_rate_pct",
)
_OPTIONAL_COLUMN_DECIMAL_FIELDS = (
    "tolerance_risk_allowance_gbp_mwh",
    "owned_entry_capacity_mwh_per_day",
    "owned_exit_capacity_mwh_per_day",
)
_OPTIONAL_DECIMAL_FIELDS = (
    *_OPTIONAL_COLUMN_DECIMAL_FIELDS,
    *_STRUCTURED_ECONOMIC_NOTE_FIELDS,
)
_DECIMAL_FIELD_NAMES = (*_REQUIRED_DECIMAL_FIELDS, *_OPTIONAL_DECIMAL_FIELDS)
_LAG_FIELD_NAMES = ("upstream_payment_lag_days", "screen_sale_cash_lag_days")
_TEXT_FIELD_NAMES = (
    "contract_id",
    "resource_type",
    "delivery_point_name",
    "gas_year",
    "settlement_frequency",
)
_LIST_FIELD_NAMES = ("allowed_exit_points", "eligible_sale_modes")
_CANONICAL_DOCUMENT_FIELDS = frozenset(
    {
        "schema_version",
        "payment_terms",
        "numeric_source_precision",
        "mapping_issues",
        *_TEXT_FIELD_NAMES,
        *_DECIMAL_FIELD_NAMES,
        *_LAG_FIELD_NAMES,
        *_LIST_FIELD_NAMES,
    }
)
_CANONICAL_DOCUMENT_FIELDS_V3 = _CANONICAL_DOCUMENT_FIELDS | {_PRICE_CURRENCY_FIELD}
_CANONICAL_DOCUMENT_FIELDS_V4 = _CANONICAL_DOCUMENT_FIELDS_V3 | {_TRANCHES_FIELD}
_CANONICAL_DOCUMENT_FIELDS_V5 = _CANONICAL_DOCUMENT_FIELDS_V4 | set(_KIND_FIELDS)


@dataclass(frozen=True)
class FinancingTrancheRecord:
    """One funding segment as recorded: lender, principal, rate and day count."""

    lender: str
    principal: Decimal
    annual_rate_pct: Decimal
    day_count: str = "ACT/365F"

    def __post_init__(self) -> None:
        lender = _required_text(self.lender, "financing_tranches.lender")
        if len(lender) > 128:
            raise ContractRevisionPayloadError(
                "tranche_lender_too_long", "financing_tranches.lender exceeds 128 characters"
            )
        principal = _finite_decimal(self.principal, "financing_tranches.principal")
        if principal <= 0:
            raise ContractRevisionPayloadError(
                "tranche_principal_not_positive", "financing_tranches.principal must be > 0"
            )
        rate = _finite_decimal(self.annual_rate_pct, "financing_tranches.annual_rate_pct")
        if rate < 0:
            raise ContractRevisionPayloadError(
                "tranche_rate_negative", "financing_tranches.annual_rate_pct must be >= 0"
            )
        if self.day_count not in _TRANCHE_DAY_COUNTS:
            raise ContractRevisionPayloadError(
                "tranche_day_count_unknown",
                f"financing_tranches.day_count must be one of {sorted(_TRANCHE_DAY_COUNTS)}",
            )

    def canonical_document(self) -> dict[str, object]:
        return {
            "lender": self.lender,
            "principal": _decimal_text(self.principal, "financing_tranches.principal"),
            "annual_rate_pct": _decimal_text(
                self.annual_rate_pct, "financing_tranches.annual_rate_pct"
            ),
            "day_count": self.day_count,
        }


def financing_tranches_from_payload(value: object) -> tuple[FinancingTrancheRecord, ...]:
    """Validate a caller's or stored list of segments into records (exact decimals)."""

    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise ContractRevisionPayloadError(
            "tranches_not_list", "financing_tranches must be a list of segments"
        )
    if len(value) > _MAX_TRANCHES:
        raise ContractRevisionPayloadError(
            "tranches_too_many", f"at most {_MAX_TRANCHES} financing segments"
        )
    records = []
    for item in value:
        if not isinstance(item, Mapping) or set(item) - _TRANCHE_FIELDS:
            raise ContractRevisionPayloadError(
                "tranche_fields_invalid",
                f"each segment has exactly the fields {sorted(_TRANCHE_FIELDS)}",
            )
        records.append(
            FinancingTrancheRecord(
                lender=item.get("lender"),
                principal=_legacy_decimal(item.get("principal"), "financing_tranches.principal"),
                annual_rate_pct=_legacy_decimal(
                    item.get("annual_rate_pct"), "financing_tranches.annual_rate_pct"
                ),
                day_count=item.get("day_count") or "ACT/365F",
            )
        )
    return tuple(records)


def _canonical_tranches(value: object) -> tuple[FinancingTrancheRecord, ...]:
    """Decode the canonical v4 segment list strictly (exact decimal strings)."""

    if not isinstance(value, list) or not value or len(value) > _MAX_TRANCHES:
        raise ContractRevisionPayloadError(
            "canonical_tranches_invalid",
            "financing_tranches must be a non-empty list in upstream-contract-revision/v4",
        )
    records = []
    for item in value:
        if not isinstance(item, Mapping) or set(item) != _TRANCHE_FIELDS:
            raise ContractRevisionPayloadError(
                "canonical_tranches_invalid", "a segment does not have the canonical fields"
            )
        records.append(
            FinancingTrancheRecord(
                lender=item["lender"],
                principal=_canonical_decimal(item["principal"], "financing_tranches.principal"),
                annual_rate_pct=_canonical_decimal(
                    item["annual_rate_pct"], "financing_tranches.annual_rate_pct"
                ),
                day_count=item["day_count"],
            )
        )
    return tuple(records)


class ContractRevisionPayloadError(ValueError):
    """Deterministic refusal to build, map or decode a revision payload.

    Attributes:
        code: Stable machine-readable refusal code.
        detail: Human-readable explanation of the refused value.
    """

    def __init__(self, code: str, detail: str) -> None:
        """Build the refusal from a stable code and a human-readable detail."""

        self.code = code
        self.detail = detail
        super().__init__(f"{code} ({detail})")


def _required_text(value: object, name: str) -> str:
    """Return one required, non-blank text field.

    Args:
        value: Raw field value.
        name: Field name used in refusal details.

    Returns:
        The text exactly as supplied (never stripped or coerced).

    Raises:
        ContractRevisionPayloadError: When the value is missing, not a string
            or blank.
    """

    if value is None:
        raise ContractRevisionPayloadError(
            "text_field_missing", f"{name} is required and must not be None"
        )
    if not isinstance(value, str):
        raise ContractRevisionPayloadError(
            "text_not_string", f"{name} must be str, got {type(value).__name__}"
        )
    if not value.strip():
        raise ContractRevisionPayloadError(
            "text_field_blank", f"{name} must not be blank"
        )
    return value


def _optional_text(value: object, name: str) -> str | None:
    """Return one optional text field: ``None`` when absent, validated otherwise."""

    if value is None:
        return None
    return _required_text(value, name)


def _decimal_storage_guard(value: Decimal, name: str) -> None:
    """Refuse one finite decimal outside the storage guards, before formatting.

    Inspects ``value.as_tuple()`` only: the coefficient digit count and the
    plain-notation length are computed with integer arithmetic, so checking a
    pathological value such as ``Decimal("1e999999999")`` is cheap and cannot
    allocate. The projection is a conservative upper bound of
    ``len(format(value, "f"))`` and is exact for every value except zero with a
    positive exponent, which the guard refuses beyond the bound rather than
    relying on the formatter's "0" special case. Zero is not exempt:
    ``Decimal("0e999999999")`` and ``Decimal("0e-999999999")`` are both
    refused.

    The bounds are storage/serialization guards, never market or accounting
    rules: realistic contract values sit many orders of magnitude inside them,
    and they exist only so serializing a revision cannot allocate unbounded
    memory.

    Raises:
        ContractRevisionPayloadError: With code
            :data:`DECIMAL_STORAGE_BOUNDS_EXCEEDED` when the coefficient digit
            count or the projected plain-notation length exceeds the guard.
    """

    sign, digits, exponent = value.as_tuple()
    coefficient_digits = len(digits)
    if exponent >= 0:
        projected_length = coefficient_digits + exponent
    elif coefficient_digits > -exponent:
        projected_length = coefficient_digits + 1
    else:
        projected_length = 2 - exponent
    if sign:
        projected_length += 1
    if (
        coefficient_digits > MAX_DECIMAL_COEFFICIENT_DIGITS
        or projected_length > MAX_DECIMAL_PLAIN_TEXT_LENGTH
    ):
        raise ContractRevisionPayloadError(
            DECIMAL_STORAGE_BOUNDS_EXCEEDED,
            f"{name} has {coefficient_digits} coefficient digits and needs up"
            f" to {projected_length} plain-notation characters; the storage"
            f" guard allows {MAX_DECIMAL_COEFFICIENT_DIGITS} digits and"
            f" {MAX_DECIMAL_PLAIN_TEXT_LENGTH} characters",
        )


def _finite_decimal(value: object, name: str) -> Decimal:
    """Return one exact finite ``Decimal`` inside the storage guards.

    Refuses bool, float, text, non-finite values and decimals whose coefficient
    or plain-notation length exceeds the storage guard.

    任何非 ``Decimal`` 表示（含 bool/float/str/int）或非有限值都拒绝，避免
    把不可恢复的二进制精度伪装成精确值；旧浮点转换只允许发生在旧数据映射
    路径（``_legacy_decimal``）。超出存储上界的系数或指数同样拒绝，避免
    格式化时分配巨量内存。
    """

    if isinstance(value, bool):
        raise ContractRevisionPayloadError(
            "number_bool_rejected", f"{name} is a bool; booleans are never numbers here"
        )
    if not isinstance(value, Decimal):
        raise ContractRevisionPayloadError(
            "number_not_decimal",
            f"{name} must be an exact Decimal, got {type(value).__name__}",
        )
    if not value.is_finite():
        raise ContractRevisionPayloadError(
            "number_non_finite", f"{name} must be finite, got {value}"
        )
    _decimal_storage_guard(value, name)
    return value


def _optional_finite_decimal(value: object, name: str) -> Decimal | None:
    """Return ``None`` for an absent optional value, else one exact finite Decimal."""

    if value is None:
        return None
    return _finite_decimal(value, name)


def _lag_days(value: object, name: str) -> int:
    """Return one whole-day lag count; refuse bools, floats and other types."""

    if isinstance(value, bool) or not isinstance(value, int):
        raise ContractRevisionPayloadError(
            "lag_days_not_int",
            f"{name} must be a whole number of days, got {type(value).__name__}",
        )
    return value


def _required_lag_days(value: object, name: str) -> int:
    """Return one required whole-day lag, refusing ``None`` as missing."""

    if value is None:
        raise ContractRevisionPayloadError(
            "lag_days_missing",
            f"{name} is required by the current contract schema but is missing",
        )
    return _lag_days(value, name)


def _frozen_text_tuple(value: object, name: str) -> tuple[str, ...]:
    """Copy a sequence of strings into a fresh tuple without altering entries.

    Raises:
        ContractRevisionPayloadError: When the value is not a non-string
            sequence or contains a non-string entry.
    """

    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise ContractRevisionPayloadError(
            "text_list_not_sequence",
            f"{name} must be a sequence of strings, got {type(value).__name__}",
        )
    items: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str):
            raise ContractRevisionPayloadError(
                "text_list_item_not_string",
                f"{name}[{index}] must be str, got {type(item).__name__}",
            )
        items.append(item)
    return tuple(items)


def _required_text_list(value: object, name: str) -> tuple[str, ...]:
    """Return one required ordered string list, refusing ``None`` as missing."""

    if value is None:
        raise ContractRevisionPayloadError(
            "list_field_missing",
            f"{name} is required by the current contract schema but is missing",
        )
    return _frozen_text_tuple(value, name)


def _plain_decimal_text(value: Decimal, name: str) -> str:
    """Serialize one finite decimal in exact plain notation, memory-safely.

    ``format(value, "f")`` is exact (no rounding) and independent of the ambient
    decimal context; unlike ``str(Decimal)`` it never uses exponent notation, so
    a canonical document reads the same to any parser. The storage guard runs
    first, so formatting a pathological value cannot allocate unbounded memory.

    Raises:
        ContractRevisionPayloadError: When the value is not finite or exceeds
            the storage guards.
    """

    if not value.is_finite():
        raise ContractRevisionPayloadError(
            "number_non_finite", f"{name} must be finite, got {value}"
        )
    _decimal_storage_guard(value, name)
    return format(value, "f")


def _decimal_text(value: Decimal | None, name: str) -> str | None:
    """Serialize one optional value as an exact plain-notation decimal string."""

    if value is None:
        return None
    return _plain_decimal_text(value, name)


@dataclass(frozen=True, slots=True)
class ContractDisplayMetadata:
    """Display side of one legacy contract: never part of the economic hash.

    Attributes:
        contract_name: Operator-visible contract name.
        operator_notes: The stored notes text exactly as read (JSON text or free
            text), or ``None`` when the notes column is empty. Document
            references, tags and operator prose currently live inside this text;
            they are display metadata and never change the economic snapshot.
    """

    contract_name: str
    operator_notes: str | None = None

    def __post_init__(self) -> None:
        """Validate the display fields without altering them."""

        _required_text(self.contract_name, "contract_name")
        _optional_text(self.operator_notes, "operator_notes")


@dataclass(frozen=True, slots=True)
class UpstreamContractEconomicSnapshot:
    """Immutable economic content of one upstream contract revision (S1a).

    Every field is economic or structural contract content. Display metadata is
    deliberately absent (:class:`ContractDisplayMetadata`), and so are dates:
    no effective/recorded validity is recorded, and payment terms are never
    inferred from the legacy lag integers. The default
    ``upstream-contract-revision/v1`` schema (also what the legacy mapping
    produces) always stores ``payment_terms: null``; only an explicit,
    caller-declared ``upstream-contract-revision/v2`` snapshot may carry a
    validated :class:`ContractPaymentTerms` value or ``null``, and it is never
    derived from v1 automatically.

    Attributes:
        contract_id: Stable upstream contract identity (the existing
            ``upstream_resource_contracts.contract_id``).
        resource_type: Resource type classification; it determines the delivery
            mode when the resource pool is composed.
        delivery_point_name: Delivery point of the contract.
        gas_year: Gas year the contract is captured for.
        delivery_quantity_mwh_per_day: Daily delivery quantity (exact decimal).
        contract_price_gbp_mwh: All-in contract price (exact decimal).
        settlement_frequency: Settlement frequency tag as recorded.
        upstream_payment_lag_days: Legacy upstream payment lag in whole days,
            captured verbatim. It is *not* a payment term, date rule, calendar
            or day count and must never be converted into a date here.
        screen_sale_cash_lag_days: Legacy screen-sale cash lag in whole days,
            captured verbatim with the same non-claim.
        delivery_tolerance_pct: Delivery tolerance percentage.
        nomination_tolerance_pct: Nomination tolerance percentage.
        annual_financing_rate_pct: Annual financing rate percentage used by the
            legacy early-cash allowance.
        allowed_exit_points: Ordered allowed exit points; order is preserved.
        eligible_sale_modes: Ordered eligible sale modes; order is preserved.
        tolerance_risk_allowance_gbp_mwh: Optional tolerance risk allowance;
            ``None`` means not recorded, never ``0``.
        owned_entry_capacity_mwh_per_day: Optional owned entry capacity;
            ``None`` means not recorded, never ``0``.
        owned_exit_capacity_mwh_per_day: Optional owned exit capacity; ``None``
            means not recorded, never ``0``.
        variable_cost_gbp_mwh: Optional variable cost, captured from the legacy
            structured notes when present; ``None`` means unknown, never ``0``.
        regas_fee_gbp_mwh: Optional regas fee, same null-not-zero rule.
        fuel_loss_allowance_pct: Optional fuel-loss allowance, same rule.
        numeric_source_precision: Provenance label for the numeric
            representation of the decimals in this snapshot (see
            ``SOURCE_PRECISION_*``); ``legacy_float64`` labels the legacy
            capture ceiling, not a per-value type check.
        mapping_issues: Ordered stable codes describing how the legacy mapping
            had to qualify this record (for example unparseable notes).
        schema_version: Reviewed payload schema version, included in the hash.
            Defaults to ``upstream-contract-revision/v1``; v2 must be requested
            explicitly and is required to carry payment terms.
        payment_terms: ``None`` (no declaration) or, in v2 only, a validated
            :class:`ContractPaymentTerms` value. v1 refuses non-null terms, so
            ``None`` is always explicit unavailability, never an omitted value
            or an inferred schedule.
    """

    contract_id: str
    resource_type: str
    delivery_point_name: str
    gas_year: str
    delivery_quantity_mwh_per_day: Decimal
    contract_price_gbp_mwh: Decimal
    settlement_frequency: str
    upstream_payment_lag_days: int
    screen_sale_cash_lag_days: int
    delivery_tolerance_pct: Decimal
    nomination_tolerance_pct: Decimal
    annual_financing_rate_pct: Decimal
    allowed_exit_points: tuple[str, ...]
    eligible_sale_modes: tuple[str, ...]
    tolerance_risk_allowance_gbp_mwh: Decimal | None = None
    owned_entry_capacity_mwh_per_day: Decimal | None = None
    owned_exit_capacity_mwh_per_day: Decimal | None = None
    variable_cost_gbp_mwh: Decimal | None = None
    regas_fee_gbp_mwh: Decimal | None = None
    fuel_loss_allowance_pct: Decimal | None = None
    numeric_source_precision: str = SOURCE_PRECISION_EXACT_DECIMAL
    mapping_issues: tuple[str, ...] = ()
    schema_version: str = field(
        default=CONTRACT_REVISION_SCHEMA_VERSION, kw_only=True
    )
    payment_terms: ContractPaymentTerms | None = field(default=None, kw_only=True)
    #: ISO currency of ``contract_price_gbp_mwh`` (the field name predates it).
    #: Only v3 may record a currency other than GBP.
    contract_price_currency: str = field(default="GBP", kw_only=True)
    #: Funding segments; non-empty only in v4 and v5.
    financing_tranches: tuple[FinancingTrancheRecord, ...] = field(default=(), kw_only=True)
    #: Contract kind and its typed terms (v5 only; see ``domain/contracts/kinds.py``).
    contract_kind: str = field(default=_DEFAULT_KIND, kw_only=True)
    #: The validated typed terms as canonical JSON text (sorted keys), or ``None``.
    kind_terms_json: str | None = field(default=None, kw_only=True)
    unmodelled_terms: str | None = field(default=None, kw_only=True)
    master_contract_id: str | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        """Validate every field and deep-freeze the sequence fields.

        Raises:
            ContractRevisionPayloadError: When a required field is missing, a
                numeric value is not an exact finite ``Decimal`` (bools and
                floats included), a lag is not a whole number, a list entry is
                not a string, the schema version or source precision is
                unknown, v1 was given non-null payment terms, or v2 was given
                an untyped payment-terms object.
        """

        for name in _TEXT_FIELD_NAMES:
            _required_text(getattr(self, name), name)
        for name in _REQUIRED_DECIMAL_FIELDS:
            if getattr(self, name) is None:
                raise ContractRevisionPayloadError(
                    "number_field_missing", f"{name} is required and must not be None"
                )
            _finite_decimal(getattr(self, name), name)
        for name in _OPTIONAL_DECIMAL_FIELDS:
            _optional_finite_decimal(getattr(self, name), name)
        for name in _LAG_FIELD_NAMES:
            _lag_days(getattr(self, name), name)
        for name in _LIST_FIELD_NAMES:
            object.__setattr__(
                self, name, _frozen_text_tuple(getattr(self, name), name)
            )
        object.__setattr__(
            self,
            "mapping_issues",
            _frozen_text_tuple(self.mapping_issues, "mapping_issues"),
        )
        precision = self.numeric_source_precision
        if not isinstance(precision, str) or precision not in _REVIEWED_SOURCE_PRECISIONS:
            raise ContractRevisionPayloadError(
                "source_precision_unknown",
                f"numeric_source_precision must be one of "
                f"{sorted(_REVIEWED_SOURCE_PRECISIONS)}, got {precision!r}",
            )
        version = self.schema_version
        if not isinstance(version, str) or version not in _REVIEWED_REVISION_SCHEMA_VERSIONS:
            raise ContractRevisionPayloadError(
                "schema_version_unknown",
                "schema_version must be one of the reviewed revision schema"
                f" versions {sorted(_REVIEWED_REVISION_SCHEMA_VERSIONS)}",
            )
        currency = self.contract_price_currency
        if not isinstance(currency, str) or currency not in _CONTRACT_PRICE_CURRENCIES:
            raise ContractRevisionPayloadError(
                "price_currency_unknown",
                f"contract_price_currency must be one of"
                f" {sorted(_CONTRACT_PRICE_CURRENCIES)}, got {currency!r}",
            )
        tranches = tuple(self.financing_tranches)
        if not all(isinstance(item, FinancingTrancheRecord) for item in tranches):
            raise ContractRevisionPayloadError(
                "tranches_not_typed", "financing_tranches must be FinancingTrancheRecord values"
            )
        object.__setattr__(self, "financing_tranches", tranches)
        if (tranches and version not in _TRANCHE_SCHEMA_VERSIONS) or (
            version == CONTRACT_REVISION_SCHEMA_VERSION_V4 and not tranches
        ):
            raise ContractRevisionPayloadError(
                "tranches_need_v4",
                f"financing segments are recorded in {CONTRACT_REVISION_SCHEMA_VERSION_V4}"
                f" (which requires at least one) or {CONTRACT_REVISION_SCHEMA_VERSION_V5}",
            )
        if version != CONTRACT_REVISION_SCHEMA_VERSION_V5 and _has_kind_content(self):
            raise ContractRevisionPayloadError(
                "kind_needs_v5",
                f"a contract kind and its terms are recorded only in"
                f" {CONTRACT_REVISION_SCHEMA_VERSION_V5}",
            )
        _required_text(self.contract_kind, "contract_kind")
        if currency != "GBP" and version not in _CURRENCY_SCHEMA_VERSIONS:
            raise ContractRevisionPayloadError(
                "price_currency_needs_v3",
                f"a {currency} price is recorded only in"
                f" {CONTRACT_REVISION_SCHEMA_VERSION_V3}; v1 and v2 prices are GBP",
            )
        if version == CONTRACT_REVISION_SCHEMA_VERSION:
            if self.payment_terms is not None:
                raise ContractRevisionPayloadError(
                    "payment_terms_present",
                    f"payment_terms must be null in {CONTRACT_REVISION_SCHEMA_VERSION};"
                    f" declare {CONTRACT_REVISION_SCHEMA_VERSION_V2} explicitly to"
                    " carry validated declared terms",
                )
        elif self.payment_terms is not None and not isinstance(
            self.payment_terms, ContractPaymentTerms
        ):
            raise ContractRevisionPayloadError(
                "payment_terms_not_typed",
                "payment_terms must be null or a validated ContractPaymentTerms"
                " value; a raw mapping or any other object is never accepted as"
                " declared terms",
            )

    def canonical_document(self) -> dict[str, object]:
        """Return the canonical, JSON-ready body of this snapshot.

        Every ``Decimal`` becomes an exact decimal string, lists keep their
        recorded order, and the schema version and ``payment_terms`` are always
        present (``null``, or in v2 a fresh strict nested
        ``contract-payment-terms/v1`` document). The returned dict and its
        lists are fresh copies.

        Returns:
            A JSON-ready document whose key set is fixed by this schema version.
        """

        document: dict[str, object] = {
            "schema_version": self.schema_version,
            "contract_id": self.contract_id,
            "resource_type": self.resource_type,
            "delivery_point_name": self.delivery_point_name,
            "gas_year": self.gas_year,
            "settlement_frequency": self.settlement_frequency,
            "upstream_payment_lag_days": self.upstream_payment_lag_days,
            "screen_sale_cash_lag_days": self.screen_sale_cash_lag_days,
            "allowed_exit_points": list(self.allowed_exit_points),
            "eligible_sale_modes": list(self.eligible_sale_modes),
            "numeric_source_precision": self.numeric_source_precision,
            "mapping_issues": list(self.mapping_issues),
            "payment_terms": (
                None
                if self.payment_terms is None
                else self.payment_terms.canonical_document()
            ),
        }
        for name in _DECIMAL_FIELD_NAMES:
            document[name] = _decimal_text(getattr(self, name), name)
        if self.schema_version in _CURRENCY_SCHEMA_VERSIONS:
            document[_PRICE_CURRENCY_FIELD] = self.contract_price_currency
        if self.schema_version in _TRANCHE_SCHEMA_VERSIONS:
            document[_TRANCHES_FIELD] = [
                tranche.canonical_document() for tranche in self.financing_tranches
            ]
        if self.schema_version == CONTRACT_REVISION_SCHEMA_VERSION_V5:
            document["contract_kind"] = self.contract_kind
            document["kind_terms"] = (
                None if self.kind_terms_json is None else json.loads(self.kind_terms_json)
            )
            document["unmodelled_terms"] = self.unmodelled_terms
            document["master_contract_id"] = self.master_contract_id
        return document

    def canonical_json(self) -> str:
        """Return the canonical JSON text hashed by :meth:`content_hash`."""

        return json.dumps(
            self.canonical_document(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )

    def content_hash(self) -> str:
        """Return ``sha256:<hex>`` over the canonical JSON of this snapshot.

        The hash covers the recorded economic content — schema version, stable
        contract identity, every captured field, numeric source precision and
        mapping issues, plus the declared payment terms in v2 — and deliberately
        excludes display metadata. It is independent of payload key order and
        of the ambient decimal context, and it is an integrity/identity check
        for an immutable revision, never a signature.
        """

        digest = hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()
        return f"sha256:{digest}"

    @classmethod
    def from_canonical_document(cls, document: Mapping[str, object]) -> Self:
        """Rebuild a snapshot from a canonical document (strict decode).

        Strict so a persisted revision cannot be silently half-read: the field
        set must match exactly, decimal fields must be exact strings (never
        JSON numbers), list entries must be strings, lags must be integers, and
        ``payment_terms`` must match the declared version — ``null`` for v1,
        ``null`` or one strict nested ``contract-payment-terms/v1`` canonical
        document for v2. The version identifier is dispatched on exactly:
        unknown versions and invalid nested terms fail closed with fixed
        sanitized codes, and a missing field is a field-set violation, never
        inherited from a parent revision or the mutable row.

        Args:
            document: A document produced by :meth:`canonical_document` (or the
                parsed form of :meth:`canonical_json`).

        Returns:
            The rebuilt snapshot.

        Raises:
            ContractRevisionPayloadError: When the document is not a valid
                canonical snapshot of this schema version.
        """

        if not isinstance(document, Mapping):
            raise ContractRevisionPayloadError(
                "canonical_not_mapping",
                f"document must be a mapping, got {type(document).__name__}",
            )
        keys = set(document)
        expected = {
            CONTRACT_REVISION_SCHEMA_VERSION_V3: _CANONICAL_DOCUMENT_FIELDS_V3,
            CONTRACT_REVISION_SCHEMA_VERSION_V4: _CANONICAL_DOCUMENT_FIELDS_V4,
            CONTRACT_REVISION_SCHEMA_VERSION_V5: _CANONICAL_DOCUMENT_FIELDS_V5,
        }.get(document.get("schema_version"), _CANONICAL_DOCUMENT_FIELDS)
        if keys != expected:
            missing = sorted(str(key) for key in expected - keys)
            unexpected = sorted(str(key) for key in keys - expected)
            raise ContractRevisionPayloadError(
                "canonical_field_set_mismatch",
                f"missing={missing} unexpected={unexpected}",
            )
        version = document["schema_version"]
        if not isinstance(version, str) or version not in _REVIEWED_REVISION_SCHEMA_VERSIONS:
            raise ContractRevisionPayloadError(
                "canonical_schema_version_unknown",
                "schema_version must be one of the reviewed revision schema"
                f" versions {sorted(_REVIEWED_REVISION_SCHEMA_VERSIONS)}",
            )
        if version == CONTRACT_REVISION_SCHEMA_VERSION:
            if document["payment_terms"] is not None:
                raise ContractRevisionPayloadError(
                    "canonical_payment_terms_present",
                    "canonical payment_terms must be null in"
                    f" {CONTRACT_REVISION_SCHEMA_VERSION}",
                )
            terms: ContractPaymentTerms | None = None
        else:
            terms = _canonical_payment_terms(document["payment_terms"])
        numbers = {
            name: _canonical_decimal(document[name], name)
            for name in _DECIMAL_FIELD_NAMES
        }
        lags: dict[str, int] = {}
        for name in _LAG_FIELD_NAMES:
            value = document[name]
            if isinstance(value, bool) or not isinstance(value, int):
                raise ContractRevisionPayloadError(
                    "canonical_lag_not_int",
                    f"{name} must be a JSON integer, got {type(value).__name__}",
                )
            lags[name] = value
        precision = document["numeric_source_precision"]
        if not isinstance(precision, str) or precision not in _REVIEWED_SOURCE_PRECISIONS:
            raise ContractRevisionPayloadError(
                "canonical_source_precision_unknown",
                f"numeric_source_precision is {precision!r}",
            )
        return cls(
            contract_id=_required_text(document["contract_id"], "contract_id"),
            resource_type=_required_text(document["resource_type"], "resource_type"),
            delivery_point_name=_required_text(
                document["delivery_point_name"], "delivery_point_name"
            ),
            gas_year=_required_text(document["gas_year"], "gas_year"),
            settlement_frequency=_required_text(
                document["settlement_frequency"], "settlement_frequency"
            ),
            allowed_exit_points=_frozen_text_tuple(
                document["allowed_exit_points"], "allowed_exit_points"
            ),
            eligible_sale_modes=_frozen_text_tuple(
                document["eligible_sale_modes"], "eligible_sale_modes"
            ),
            mapping_issues=_frozen_text_tuple(
                document["mapping_issues"], "mapping_issues"
            ),
            numeric_source_precision=precision,
            schema_version=version,
            payment_terms=terms,
            contract_price_currency=(
                document[_PRICE_CURRENCY_FIELD]
                if version in _CURRENCY_SCHEMA_VERSIONS
                else "GBP"
            ),
            financing_tranches=(
                _canonical_tranches(document[_TRANCHES_FIELD])
                if version == CONTRACT_REVISION_SCHEMA_VERSION_V4
                or (version == CONTRACT_REVISION_SCHEMA_VERSION_V5 and document[_TRANCHES_FIELD])
                else ()
            ),
            **_canonical_kind_fields(document, version),
            **numbers,
            **lags,
        )


def _has_kind_content(snapshot: UpstreamContractEconomicSnapshot) -> bool:
    return (
        snapshot.contract_kind != _DEFAULT_KIND
        or snapshot.kind_terms_json is not None
        or snapshot.unmodelled_terms is not None
        or snapshot.master_contract_id is not None
    )


def kind_terms_text(value: object) -> str | None:
    """Canonical JSON text of a typed-terms mapping (sorted keys), or ``None``."""

    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ContractRevisionPayloadError(
            "kind_terms_not_mapping", "kind_terms must be a JSON object or null"
        )
    try:
        return json.dumps(
            dict(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
    except (TypeError, ValueError) as exc:
        raise ContractRevisionPayloadError(
            "kind_terms_not_json", "kind_terms is not plain JSON"
        ) from exc


def _optional_text_value(value: object, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ContractRevisionPayloadError(
            "canonical_text_invalid", f"{name} must be a string or null"
        )
    return value


def _canonical_kind_fields(document: Mapping[str, object], version: str) -> dict[str, object]:
    """Decode the v5 kind fields; defaults for an older version."""

    if version != CONTRACT_REVISION_SCHEMA_VERSION_V5:
        return {}
    return {
        "contract_kind": _required_text(document["contract_kind"], "contract_kind"),
        "kind_terms_json": kind_terms_text(document["kind_terms"]),
        "unmodelled_terms": _optional_text_value(document["unmodelled_terms"], "unmodelled_terms"),
        "master_contract_id": _optional_text_value(
            document["master_contract_id"], "master_contract_id"
        ),
    }


def _canonical_decimal(value: object, name: str) -> Decimal | None:
    """Decode one canonical decimal field: exact plain-notation string or ``null``.

    The string must equal the text this module serializes. Whitespace padding,
    underscores, an explicit plus sign and exponent notation are non-canonical
    spellings and are refused, so decoding is a true round trip of the exact
    ``format(parsed, "f")`` output rather than a loose parse.
    """

    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise ContractRevisionPayloadError(
            "canonical_decimal_not_string",
            f"{name} must be an exact decimal string or null, got"
            f" {type(value).__name__}",
        )
    if not value:
        raise ContractRevisionPayloadError(
            "canonical_decimal_not_string", f"{name} must not be an empty decimal string"
        )
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        raise ContractRevisionPayloadError(
            "canonical_decimal_invalid",
            f"{name} text {value!r} is not a decimal number",
        ) from exc
    if not parsed.is_finite():
        raise ContractRevisionPayloadError(
            "number_non_finite", f"{name} text {value!r} is not finite"
        )
    canonical = _plain_decimal_text(parsed, name)
    if canonical != value:
        raise ContractRevisionPayloadError(
            CANONICAL_DECIMAL_NOT_CANONICAL,
            f"{name} text {value!r} is not the canonical plain-notation"
            " spelling; whitespace, underscores, a plus sign and exponent"
            " notation are not accepted, and the text must equal what"
            " serialization produces",
        )
    return parsed


def _canonical_payment_terms(value: object) -> ContractPaymentTerms | None:
    """Decode one v2 ``payment_terms`` value: ``null`` or a strict S2a document.

    The nested document is validated by the reviewed payment-terms module's own
    strict decoder (exact field sets, reviewed vocabulary, canonical spellings,
    bounds), so a raw mapping can never bypass validation and no field is
    filled from a default, a parent revision or the mutable row. Anything else
    — a non-mapping value or a document the nested decoder refuses — fails
    closed with one fixed code and message: the nested refusal's code, labels
    and any rejected contents are deliberately not propagated, so no untrusted
    content can reach a caller through this path.
    """

    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ContractRevisionPayloadError(
            "canonical_payment_terms_invalid",
            "payment_terms must be null or a canonical contract-payment-terms"
            " document object",
        )
    try:
        return ContractPaymentTerms.from_canonical_document(value)
    except ContractPaymentTermsError:
        raise ContractRevisionPayloadError(
            "canonical_payment_terms_invalid",
            "payment_terms is not a valid canonical contract-payment-terms"
            " document",
        ) from None


def _legacy_decimal(value: object, name: str) -> Decimal:
    """Convert one legacy stored numeric into an exact ``Decimal``.

    This is the single place where a legacy binary ``float`` becomes a
    ``Decimal``: it uses the shortest round-trip decimal string (``str(value)``),
    which preserves the recorded value but cannot recover the original typed
    decimal precision (``Decimal(0.1) != Decimal("0.1")``). Ints and exact
    decimal strings convert without loss; ``bool``, non-finite and unsupported
    types refuse instead of being coerced.
    """

    if isinstance(value, bool):
        raise ContractRevisionPayloadError(
            "number_bool_rejected", f"{name} is a bool; booleans are never numbers here"
        )
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ContractRevisionPayloadError(
                "number_non_finite", f"{name} is {value!r} and cannot be captured exactly"
            )
        return Decimal(str(value))
    if isinstance(value, str):
        try:
            parsed = Decimal(value.strip())
        except InvalidOperation as exc:
            raise ContractRevisionPayloadError(
                "number_text_invalid", f"{name} text {value!r} is not a decimal number"
            ) from exc
        if not parsed.is_finite():
            raise ContractRevisionPayloadError(
                "number_non_finite", f"{name} text {value!r} is not finite"
            )
        return parsed
    raise ContractRevisionPayloadError(
        "number_unsupported_type",
        f"{name} has unsupported type {type(value).__name__}",
    )


def _legacy_optional_decimal(value: object, name: str) -> Decimal | None:
    """Return an exact Decimal for a present legacy value, or ``None`` when absent."""

    if value is None:
        return None
    return _legacy_decimal(value, name)


def _legacy_notes(
    value: object,
) -> tuple[str | None, Mapping[str, object] | None, str | None]:
    """Split a legacy notes value into display text and structured JSON object.

    Returns:
        ``(operator_notes_text, structured_notes_or_None, issue_code_or_None)``.
        A non-empty value that is not a JSON object yields an explicit issue
        instead of an empty dict, so structured costs are never silently erased.
    """

    if value is None:
        return None, None, None
    if isinstance(value, Mapping):
        # Synthetic mapping input (the runtime column is Text): render a
        # display-only canonical text; economics are read from the mapping.
        text = json.dumps(
            dict(value), sort_keys=True, ensure_ascii=False, default=str
        )
        return text, value, None
    if isinstance(value, str):
        if not value.strip():
            return None, None, None
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return value, None, LEGACY_NOTES_NOT_STRUCTURED
        if not isinstance(parsed, dict):
            return value, None, LEGACY_NOTES_NOT_STRUCTURED
        return value, parsed, None
    return None, None, LEGACY_NOTES_NOT_STRUCTURED


def _legacy_structured_number(
    contract: Mapping[str, object],
    structured_notes: Mapping[str, object] | None,
    name: str,
    issues: list[str],
) -> Decimal | None:
    """Resolve one structured notes cost with the current parser's precedence.

    The top-level payload field wins (matching
    ``application/resource_pool.py::portfolio_resource_from_contract``); when a
    *different* value also sits in the notes JSON, the conflict is recorded as
    ``LEGACY_STRUCTURED_VALUE_CONFLICT`` rather than silently discarded.
    """

    from_payload = _legacy_optional_decimal(contract.get(name), name)
    from_notes = (
        _legacy_optional_decimal(structured_notes.get(name), f"notes.{name}")
        if structured_notes is not None
        else None
    )
    if from_payload is not None and from_notes is not None and from_payload != from_notes:
        issues.append(LEGACY_STRUCTURED_VALUE_CONFLICT)
    return from_payload if from_payload is not None else from_notes


@dataclass(frozen=True, slots=True)
class LegacyContractSnapshot:
    """One legacy contract split into display metadata and economic content.

    Attributes:
        display_metadata: What a desk sees; never part of the economic hash.
        economic_snapshot: Immutable economic content for the future revision.
    """

    display_metadata: ContractDisplayMetadata
    economic_snapshot: UpstreamContractEconomicSnapshot


def map_legacy_contract_payload(contract: Mapping[str, object]) -> LegacyContractSnapshot:
    """Map one current upstream-contract payload into its two parts.

    Accepts the payload shapes the runtime already produces: the repository read
    payload (structured notes costs merged to the top level) and a stored record
    whose ``notes`` text still carries the costs, with the current parser's
    precedence (top-level field first, then notes). The mapping is strict and
    non-guessing:

    * required fields of the current (NOT NULL) contract schema must be present
      and well-typed, or the mapping refuses;
    * optional fields and absent structured-note costs stay ``None``, never
      ``0`` (the legacy optimizer's absent-is-zero behaviour is untouched);
    * ``bool``, non-finite and unparseable numeric values refuse instead of
      being coerced or dropped;
    * non-empty notes that are not a JSON object do not erase costs: costs stay
      ``None`` and ``LEGACY_NOTES_NOT_STRUCTURED`` is recorded, so an explicit
      top-level cost can still be captured;
    * the snapshot is labelled ``legacy_float64``: that is the legacy capture
      path's precision ceiling (a value stored as a binary float cannot be
      recovered exactly), not a claim that every value was literally a float —
      legacy ints and exact decimal strings convert losslessly;
    * lists keep their recorded order and are copied into fresh tuples.

    The legacy row's ``updated_at_utc`` is deliberately not captured: it is the
    last row update time, not migration time, and it says nothing about when
    the economics applied. A capture time belongs to future persistence and the
    historic validity of the values is unknown, so this schema version records
    no dates at all.

    Args:
        contract: Legacy contract payload mapping (repository read payload or
            stored record shape).

    Returns:
        The display metadata and the immutable economic snapshot.

    Raises:
        ContractRevisionPayloadError: When the payload is not a mapping or a
            required field is missing, blank, of the wrong type, a bool or a
            non-finite number.
    """

    if not isinstance(contract, Mapping):
        raise ContractRevisionPayloadError(
            "payload_not_mapping",
            f"legacy contract payload must be a mapping, got {type(contract).__name__}",
        )

    notes_text, structured_notes, notes_issue = _legacy_notes(contract.get("notes"))
    issues: list[str] = []
    if notes_issue is not None:
        issues.append(notes_issue)

    display_metadata = ContractDisplayMetadata(
        contract_name=_required_text(contract.get("contract_name"), "contract_name"),
        operator_notes=notes_text,
    )

    numbers: dict[str, Decimal | None] = {}
    for name in _REQUIRED_DECIMAL_FIELDS:
        if name not in contract or contract[name] is None:
            raise ContractRevisionPayloadError(
                "number_field_missing",
                f"{name} is required by the current contract schema but is missing",
            )
        numbers[name] = _legacy_decimal(contract[name], name)
    for name in _OPTIONAL_COLUMN_DECIMAL_FIELDS:
        numbers[name] = _legacy_optional_decimal(contract.get(name), name)
    for name in _STRUCTURED_ECONOMIC_NOTE_FIELDS:
        numbers[name] = _legacy_structured_number(
            contract, structured_notes, name, issues
        )
    raw_currency = contract.get(_PRICE_CURRENCY_FIELD)
    currency = "GBP" if raw_currency is None else raw_currency
    tranches = financing_tranches_from_payload(contract.get(_TRANCHES_FIELD))
    kind = contract.get("contract_kind") or _DEFAULT_KIND
    kind_fields = {
        "contract_kind": kind,
        "kind_terms_json": kind_terms_text(contract.get("kind_terms")),
        "unmodelled_terms": _optional_text_value(
            contract.get("unmodelled_terms") or None, "unmodelled_terms"
        ),
        "master_contract_id": _optional_text_value(
            contract.get("master_contract_id") or None, "master_contract_id"
        ),
    }
    has_kind = (
        kind != _DEFAULT_KIND
        or kind_fields["kind_terms_json"] is not None
        or kind_fields["unmodelled_terms"] is not None
        or kind_fields["master_contract_id"] is not None
    )

    economic_snapshot = UpstreamContractEconomicSnapshot(
        contract_id=_required_text(contract.get("contract_id"), "contract_id"),
        resource_type=_required_text(contract.get("resource_type"), "resource_type"),
        delivery_point_name=_required_text(
            contract.get("delivery_point_name"), "delivery_point_name"
        ),
        gas_year=_required_text(contract.get("gas_year"), "gas_year"),
        settlement_frequency=_required_text(
            contract.get("settlement_frequency"), "settlement_frequency"
        ),
        allowed_exit_points=_required_text_list(
            contract.get("allowed_exit_points"), "allowed_exit_points"
        ),
        eligible_sale_modes=_required_text_list(
            contract.get("eligible_sale_modes"), "eligible_sale_modes"
        ),
        upstream_payment_lag_days=_required_lag_days(
            contract.get("upstream_payment_lag_days"), "upstream_payment_lag_days"
        ),
        screen_sale_cash_lag_days=_required_lag_days(
            contract.get("screen_sale_cash_lag_days"), "screen_sale_cash_lag_days"
        ),
        numeric_source_precision=SOURCE_PRECISION_LEGACY_FLOAT64,
        mapping_issues=tuple(issues),
        # A GBP contract maps exactly as before (v1); another currency needs v3, and
        # funding segments need v4.
        schema_version=(
            CONTRACT_REVISION_SCHEMA_VERSION_V5
            if has_kind
            else CONTRACT_REVISION_SCHEMA_VERSION_V4
            if tranches
            else CONTRACT_REVISION_SCHEMA_VERSION
            if currency == "GBP"
            else CONTRACT_REVISION_SCHEMA_VERSION_V3
        ),
        contract_price_currency=currency,
        financing_tranches=tranches,
        **(kind_fields if has_kind else {}),
        **numbers,
    )
    return LegacyContractSnapshot(
        display_metadata=display_metadata,
        economic_snapshot=economic_snapshot,
    )


def with_declared_payment_terms(
    snapshot: UpstreamContractEconomicSnapshot,
    payment_terms: ContractPaymentTerms,
) -> UpstreamContractEconomicSnapshot:
    """Return the same economics as an explicit v2 snapshot carrying the terms.

    This is the only conversion the S2b persistence integration performs: a
    captured legacy payload (always mapped as v1) is re-encoded as
    ``upstream-contract-revision/v2`` with one already-validated
    :class:`ContractPaymentTerms` declaration. Nothing else changes - the
    decimals, list order, source precision and mapping issues stay exactly as
    mapped - and no v1 snapshot is ever mutated: the returned snapshot is a new
    immutable value. A caller must not use this to upgrade v1 evidence in
    place; the persisted v1 rows keep their bytes and hashes.

    Args:
        snapshot: The mapped economic snapshot whose economics are preserved.
        payment_terms: The validated declaration the v2 snapshot carries.

    Returns:
        A new v2 snapshot with identical economics and the declared terms.

    Raises:
        ContractRevisionPayloadError: When ``payment_terms`` is not a validated
            :class:`ContractPaymentTerms` value.
    """

    if not isinstance(payment_terms, ContractPaymentTerms):
        raise ContractRevisionPayloadError(
            "payment_terms_not_typed",
            "payment_terms must be a validated ContractPaymentTerms value; a raw"
            " mapping or any other object is never accepted as declared terms",
        )
    return replace(
        snapshot,
        # v3 already carries terms and the currency; v1 becomes v2.
        schema_version=(
            snapshot.schema_version
            if snapshot.schema_version in _CURRENCY_SCHEMA_VERSIONS
            else CONTRACT_REVISION_SCHEMA_VERSION_V2
        ),
        payment_terms=payment_terms,
    )
