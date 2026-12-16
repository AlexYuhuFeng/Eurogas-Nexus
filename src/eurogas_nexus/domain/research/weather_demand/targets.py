"""Demand target rows and their effective-label clock evidence."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from eurogas_nexus.domain.ontology.vocabulary import (
    DemandTargetQuality,
    TargetScope,
)
from eurogas_nexus.domain.research.weather_demand._common import (
    DEMAND_TARGET_LABEL_METHOD_VERSION,
    FINAL_TARGET_TRUTH_LABEL,
    MAX_DEMAND_VALUE,
    DemandTargetLabelBasis,
    DemandTargetLabelBasisError,
    WeatherDemandInputError,
    _canonical_hash,
    _integer,
    _number,
    _text,
    _utc,
)


@dataclass(frozen=True)
class DemandTargetRow:
    """One native-unit actual demand revision with actual receipt and label clocks.

    ``available_at`` is always the immutable actual receipt. ``label_at`` is an
    optional separate provider-applicability clock used only under the explicit
    nondefault research basis; it never replaces or rewrites the receipt.
    """

    gas_day: date
    scope: TargetScope
    region: str
    unit: str
    value: float
    quality: DemandTargetQuality
    revision: int
    revision_id: str
    available_at: datetime
    source_ref: str
    label_at: datetime | None = None
    label_basis: DemandTargetLabelBasis = DemandTargetLabelBasis.ACTUAL_RECEIPT

    def __post_init__(self) -> None:
        if not isinstance(self.gas_day, date) or isinstance(self.gas_day, datetime):
            raise WeatherDemandInputError("gas_day must be a date")
        if not date(2000, 1, 1) <= self.gas_day <= date(2100, 12, 31):
            raise WeatherDemandInputError("gas_day is outside the supported range")
        object.__setattr__(self, "scope", TargetScope(self.scope))
        object.__setattr__(self, "quality", DemandTargetQuality(self.quality))
        object.__setattr__(self, "region", _text(self.region, "region"))
        object.__setattr__(self, "unit", _text(self.unit, "unit").upper())
        object.__setattr__(
            self,
            "value",
            _number(self.value, "value", minimum=0.0, maximum=MAX_DEMAND_VALUE),
        )
        object.__setattr__(
            self, "revision", _integer(self.revision, "revision", minimum=1, maximum=1_000_000)
        )
        object.__setattr__(self, "revision_id", _text(self.revision_id, "revision_id"))
        object.__setattr__(self, "available_at", _utc(self.available_at, "available_at"))
        object.__setattr__(self, "source_ref", _text(self.source_ref, "source_ref"))
        try:
            basis = DemandTargetLabelBasis(self.label_basis)
        except (TypeError, ValueError) as exc:
            raise DemandTargetLabelBasisError("unsupported demand target label basis") from exc
        object.__setattr__(self, "label_basis", basis)
        if self.label_at is not None:
            try:
                label_at = _utc(self.label_at, "label_at")
            except WeatherDemandInputError as exc:
                raise DemandTargetLabelBasisError(str(exc)) from exc
            object.__setattr__(self, "label_at", label_at)
        if basis is DemandTargetLabelBasis.ACTUAL_RECEIPT:
            if self.label_at is not None:
                raise DemandTargetLabelBasisError(
                    "actual-receipt label basis cannot carry a separate label clock"
                )
            return
        if self.label_at is None:
            raise DemandTargetLabelBasisError(
                "retrospective provider-applicability basis requires an explicit label_at"
            )
        if self.label_at > self.available_at:
            raise DemandTargetLabelBasisError(
                "retrospective label clock cannot follow the actual receipt"
            )


@dataclass(frozen=True)
class DemandTargetLabelFact:
    """Complete immutable target-revision and label-clock fact for one revision."""

    gas_day: date
    scope: TargetScope
    region: str
    unit: str
    value: float
    quality: DemandTargetQuality
    revision: int
    revision_id: str
    available_at: datetime
    label_at: datetime
    label_basis: DemandTargetLabelBasis
    source_ref: str

    def __post_init__(self) -> None:
        if not isinstance(self.gas_day, date) or isinstance(self.gas_day, datetime):
            raise DemandTargetLabelBasisError("label fact gas_day must be a date")
        if not date(2000, 1, 1) <= self.gas_day <= date(2100, 12, 31):
            raise DemandTargetLabelBasisError("label fact gas_day is outside the supported range")
        object.__setattr__(self, "scope", TargetScope(self.scope))
        object.__setattr__(self, "quality", DemandTargetQuality(self.quality))
        object.__setattr__(self, "region", _text(self.region, "region"))
        object.__setattr__(self, "unit", _text(self.unit, "unit").upper())
        object.__setattr__(
            self,
            "value",
            _number(self.value, "value", minimum=0.0, maximum=MAX_DEMAND_VALUE),
        )
        object.__setattr__(
            self,
            "revision",
            _integer(self.revision, "revision", minimum=1, maximum=1_000_000),
        )
        object.__setattr__(self, "revision_id", _text(self.revision_id, "revision_id"))
        try:
            available_at = _utc(self.available_at, "available_at")
            label_at = _utc(self.label_at, "label_at")
        except WeatherDemandInputError as exc:
            raise DemandTargetLabelBasisError(str(exc)) from exc
        object.__setattr__(self, "available_at", available_at)
        object.__setattr__(self, "label_at", label_at)
        try:
            basis = DemandTargetLabelBasis(self.label_basis)
        except (TypeError, ValueError) as exc:
            raise DemandTargetLabelBasisError("unsupported demand target label basis") from exc
        if basis is DemandTargetLabelBasis.ACTUAL_RECEIPT:
            raise DemandTargetLabelBasisError(
                "label facts require an explicit nondefault label basis"
            )
        object.__setattr__(self, "label_basis", basis)
        if label_at > available_at:
            raise DemandTargetLabelBasisError(
                "retrospective label clock cannot follow the actual receipt"
            )
        object.__setattr__(self, "source_ref", _text(self.source_ref, "source_ref"))

    @classmethod
    def from_row(cls, row: DemandTargetRow) -> DemandTargetLabelFact:
        """Build a complete fact from an explicitly labelled nondefault row."""

        if not isinstance(row, DemandTargetRow):
            raise DemandTargetLabelBasisError("unsupported demand target row type")
        if (
            row.label_basis is DemandTargetLabelBasis.ACTUAL_RECEIPT
            or row.label_at is None
        ):
            raise DemandTargetLabelBasisError(
                "a label fact requires an explicit nondefault row label basis and clock"
            )
        return cls(
            gas_day=row.gas_day,
            scope=row.scope,
            region=row.region,
            unit=row.unit,
            value=row.value,
            quality=row.quality,
            revision=row.revision,
            revision_id=row.revision_id,
            available_at=row.available_at,
            label_at=row.label_at,
            label_basis=row.label_basis,
            source_ref=row.source_ref,
        )


def _target_label_fact_payload(fact: DemandTargetLabelFact) -> dict[str, object]:
    """Return a deterministic JSON-safe identity for one complete label fact."""

    return {
        "gas_day": fact.gas_day.isoformat(),
        "scope": fact.scope.value,
        "region": fact.region,
        "unit": fact.unit,
        "value": fact.value,
        "quality": fact.quality.value,
        "revision": fact.revision,
        "revision_id": fact.revision_id,
        "available_at": fact.available_at.isoformat(),
        "label_at": fact.label_at.isoformat(),
        "label_basis": fact.label_basis.value,
        "source_ref": fact.source_ref,
    }


def _target_label_policy_hash_for_basis(basis: DemandTargetLabelBasis) -> str:
    """Return the stable policy-hash identity for one explicit label basis."""

    return _canonical_hash(
        {
            "schema": "demand-target-label-policy/v1",
            "label_method": DEMAND_TARGET_LABEL_METHOD_VERSION,
            "target_label_basis": basis.value,
        }
    )


@dataclass(frozen=True)
class DemandTargetLabelEvidence:
    """Complete nondefault label-clock evidence; never a lone basis string.

    ``revision_facts`` retains every actual-receipt-admitted target revision and
    its derived label clock. ``final_truth`` is the separate analysis-as-of
    truth used only for scoring. Both are bound by model and selection hashes.
    """

    basis: DemandTargetLabelBasis
    policy_hash: str
    analysis_as_of: datetime
    revision_facts: tuple[DemandTargetLabelFact, ...]
    final_truth: tuple[DemandTargetLabelFact, ...] = ()
    label_method: str = DEMAND_TARGET_LABEL_METHOD_VERSION
    final_truth_label: str = FINAL_TARGET_TRUTH_LABEL

    def __post_init__(self) -> None:
        try:
            basis = DemandTargetLabelBasis(self.basis)
        except (TypeError, ValueError) as exc:
            raise DemandTargetLabelBasisError("unsupported demand target label basis") from exc
        if basis is DemandTargetLabelBasis.ACTUAL_RECEIPT:
            raise DemandTargetLabelBasisError(
                "label evidence requires an explicit nondefault label basis"
            )
        object.__setattr__(self, "basis", basis)
        object.__setattr__(self, "policy_hash", _text(self.policy_hash, "policy_hash"))
        expected_policy_hash = _target_label_policy_hash_for_basis(basis)
        if self.policy_hash != expected_policy_hash:
            raise DemandTargetLabelBasisError(
                "label evidence policy hash does not match its explicit basis and method"
            )
        try:
            analysis_as_of = _utc(self.analysis_as_of, "analysis_as_of")
        except WeatherDemandInputError as exc:
            raise DemandTargetLabelBasisError(str(exc)) from exc
        object.__setattr__(self, "analysis_as_of", analysis_as_of)
        object.__setattr__(self, "label_method", _text(self.label_method, "label_method"))
        if self.label_method != DEMAND_TARGET_LABEL_METHOD_VERSION:
            raise DemandTargetLabelBasisError("unsupported demand target label method")
        object.__setattr__(
            self,
            "final_truth_label",
            _text(self.final_truth_label, "final_truth_label"),
        )
        if self.final_truth_label != FINAL_TARGET_TRUTH_LABEL:
            raise DemandTargetLabelBasisError("unsupported final target truth label")
        facts = tuple(self.revision_facts)
        if not facts:
            raise DemandTargetLabelBasisError(
                "complete target revision and clock facts are required"
            )
        if any(not isinstance(fact, DemandTargetLabelFact) for fact in facts):
            raise DemandTargetLabelBasisError("unsupported target label fact type")
        if any(fact.label_basis is not basis for fact in facts):
            raise DemandTargetLabelBasisError("target label facts mix label bases")
        ordered = tuple(
            sorted(facts, key=lambda fact: (fact.gas_day, fact.revision, fact.revision_id))
        )
        ordered_set = set(ordered)
        if len(ordered_set) != len(ordered):
            raise DemandTargetLabelBasisError("duplicate target label facts are not allowed")
        if len({(fact.gas_day, fact.revision) for fact in ordered}) != len(ordered):
            raise DemandTargetLabelBasisError(
                "duplicate target gas-day/revision facts are not allowed"
            )
        if len({(fact.scope, fact.region, fact.unit) for fact in ordered}) != 1:
            raise DemandTargetLabelBasisError(
                "target label facts mix target scope, region or native unit"
            )
        for fact in ordered:
            if fact.available_at > analysis_as_of:
                raise DemandTargetLabelBasisError(
                    "target label fact actual receipt follows the analysis cutoff"
                )
        object.__setattr__(self, "revision_facts", ordered)
        final = tuple(self.final_truth)
        if any(not isinstance(fact, DemandTargetLabelFact) for fact in final):
            raise DemandTargetLabelBasisError("unsupported final target truth fact type")
        if any(fact.label_basis is not basis for fact in final):
            raise DemandTargetLabelBasisError("final target truth facts mix label bases")
        if any(fact not in ordered_set for fact in final):
            raise DemandTargetLabelBasisError(
                "final target truth fact is not present in the complete revision facts"
            )
        final_days = [fact.gas_day for fact in final]
        if len(set(final_days)) != len(final_days):
            raise DemandTargetLabelBasisError(
                "final target truth contains duplicate gas days"
            )
        for fact in final:
            if fact.available_at > analysis_as_of or fact.label_at > analysis_as_of:
                raise DemandTargetLabelBasisError(
                    "final target truth was not known at the analysis cutoff"
                )
        expected_final = _expected_analysis_final_truth(ordered)
        if tuple(sorted(final, key=_label_fact_sort_key)) != expected_final:
            raise DemandTargetLabelBasisError(
                "final target truth must contain exactly the latest eligible revision "
                "for every gas day in the complete revision facts"
            )
        object.__setattr__(
            self,
            "final_truth",
            tuple(
                sorted(
                    final,
                    key=lambda fact: (fact.gas_day, fact.revision, fact.revision_id),
                )
            ),
        )


def _target_label_evidence_payload(
    evidence: DemandTargetLabelEvidence,
) -> dict[str, object]:
    """Return a deterministic JSON-safe identity for complete label evidence."""

    return {
        "basis": evidence.basis.value,
        "policy_hash": evidence.policy_hash,
        "analysis_as_of": evidence.analysis_as_of.isoformat(),
        "label_method": evidence.label_method,
        "final_truth_label": evidence.final_truth_label,
        "revision_facts": [
            _target_label_fact_payload(fact) for fact in evidence.revision_facts
        ],
        "final_truth": [_target_label_fact_payload(fact) for fact in evidence.final_truth],
    }


def _label_fact_sort_key(fact: DemandTargetLabelFact) -> tuple[date, int, str]:
    return (fact.gas_day, fact.revision, fact.revision_id)


def _expected_analysis_final_truth(
    facts: tuple[DemandTargetLabelFact, ...],
) -> tuple[DemandTargetLabelFact, ...]:
    """Derive the latest eligible revision fact for every gas day.

    The explicit effective label clock is authoritative. The derived integer rank
    may identify the winner only when it increases monotonically with that clock
    for every analysis-as-of-admitted revision of the gas day. Equal clocks for
    competing publications remain ambiguous and are refused.
    """

    grouped: dict[date, list[DemandTargetLabelFact]] = {}
    for fact in facts:
        grouped.setdefault(fact.gas_day, []).append(fact)

    expected: list[DemandTargetLabelFact] = []
    for gas_day in sorted(grouped):
        day_facts = grouped[gas_day]
        by_clock: dict[datetime, DemandTargetLabelFact] = {}
        for fact in day_facts:
            previous = by_clock.get(fact.label_at)
            if previous is not None and previous != fact:
                raise DemandTargetLabelBasisError(
                    "equal effective label clocks for competing target publications "
                    "at the analysis cutoff"
                )
            by_clock[fact.label_at] = fact
        ordered = sorted(day_facts, key=_label_fact_sort_key)
        for previous, current in zip(ordered[:-1], ordered[1:], strict=True):
            if current.label_at <= previous.label_at:
                raise DemandTargetLabelBasisError(
                    "target revision rank must increase monotonically with the "
                    "effective label clock for each gas day"
                )
        latest_revision = max(fact.revision for fact in day_facts)
        winners = [fact for fact in day_facts if fact.revision == latest_revision]
        if len(winners) != 1:
            raise DemandTargetLabelBasisError(
                "ambiguous latest target revision at the analysis cutoff"
            )
        expected.append(winners[0])
    return tuple(sorted(expected, key=_label_fact_sort_key))
