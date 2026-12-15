"""Whether a payload's licensed data may go to a model provider (stage of ``ai_call``).

The caller's own entitlement is applied when the facts are read (``daily_rows``,
``filter_rows_for_principal``...): a person only ever has their own entitled rows. This module
answers the second question, per source family and per provider, before anything leaves:
does the source's licence allow the data to be sent there? The licence model is the one the
file exports use (``governance/entitlement.file_export_decision``,
``market_data_licences.redistribution_allowed``):

* a public family (``security/identity.PUBLIC_BASELINE_SOURCE_FAMILIES``) may go anywhere;
* a simulated price (``*_Sim``, ``Simulated price``) is the product's own number, no vendor's;
* a commercially licensed family (``domain/dataops/entitlement.COMMERCIAL_SOURCE_FAMILIES``)
  or one fetched under a publisher's written consent stays inside the firm: it may go to a
  model on the firm's own network (``llm/provider.private_endpoint``), and to a hosted provider
  only while a current licence lets derived figures leave the firm (``redistribution_allowed``;
  never for a consented family);
* any other label is not known to the register and goes nowhere outside the firm (fail closed).

A payload whose families a provider may not receive is not sent to it; when no provider may
receive it, ``ask_model`` refuses with ``licence:<family>``. Features that can drop the facts
instead (the Ask box) use :func:`withheld` first.

AI 许可检查：许可数据只发往公司内部模型，或许可允许对外再分发时才发往外部供应商。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from eurogas_nexus.domain.ontology.provenance import is_simulated

SIMULATED_LABELS = frozenset({"simulated", "simulated price"})


def family_of(source: str) -> str:
    """The licence family of a source label (``EEX_Sim`` stays marked simulated)."""

    return str(source or "").strip()


def _simulated(label: str) -> bool:
    return is_simulated(label) or label.casefold() in SIMULATED_LABELS


def _public() -> frozenset[str]:
    from eurogas_nexus.security.identity import PUBLIC_BASELINE_SOURCE_FAMILIES

    return frozenset(item.upper() for item in PUBLIC_BASELINE_SOURCE_FAMILIES)


def _licensed() -> frozenset[str]:
    from eurogas_nexus.domain.dataops.entitlement import COMMERCIAL_SOURCE_FAMILIES
    from eurogas_nexus.domain.publications.consents import consented_source_families

    return frozenset(item.upper() for item in (*COMMERCIAL_SOURCE_FAMILIES,
                                                *consented_source_families()))


def _consented() -> frozenset[str]:
    from eurogas_nexus.domain.publications.consents import consented_source_families

    return frozenset(item.upper() for item in consented_source_families())


def redistributable(families: Iterable[str], today: date | None = None) -> frozenset[str]:
    """Of these families (upper case), those with a current licence that allows derived
    figures to leave the firm. No store: none."""

    wanted = {item.upper() for item in families} - _consented()
    if not wanted:
        return frozenset()
    from eurogas_nexus.db.session import resolve_database_url

    if resolve_database_url() is None:
        return frozenset()
    try:
        from eurogas_nexus.db.models import MarketDataLicenceRecord
        from eurogas_nexus.db.session import get_session_factory

        day = today or datetime.now(UTC).date()
        found: set[str] = set()
        with get_session_factory()() as session:
            for row in session.query(MarketDataLicenceRecord):
                family = str(row.source_family).upper()
                current = row.valid_from <= day and (row.valid_to is None or row.valid_to >= day)
                if family in wanted and current and bool(row.redistribution_allowed):
                    found.add(family)
        return frozenset(found)
    except Exception:  # noqa: BLE001 - an unreadable licence register allows nothing out
        return frozenset()


@dataclass(frozen=True)
class LicenceDecision:
    allowed: bool
    #: The families this provider may not receive.
    blocked: tuple[str, ...] = ()


def decide(sources: Iterable[str], *, on_premises: bool,
           redistributable_families: frozenset[str] | None = None) -> LicenceDecision:
    """Whether a payload built from ``sources`` may go to one provider."""

    labels = {family_of(item) for item in sources if family_of(item)}
    public, licensed = _public(), _licensed()
    pending: dict[str, str] = {}
    blocked: set[str] = set()
    for label in labels:
        if _simulated(label):
            continue
        key = label.upper()
        if key in public:
            continue
        if key in licensed:
            if not on_premises:
                pending[key] = label
            continue
        if not on_premises:
            # Not in the register: not known to be free to leave the firm.
            blocked.add(label)
    if pending:
        keys = frozenset(pending)
        allowed = (redistributable(keys) if redistributable_families is None
                   else redistributable_families & keys)
        blocked |= {pending[key] for key in keys - set(allowed)}
    return LicenceDecision(not blocked, tuple(sorted(blocked)))


def named_families(messages: list[dict[str, str]]) -> set[str]:
    """Vendor families named in the outgoing text, as written (``EEX``, ``Trayport``...): the
    check for a payload whose feature did not declare its sources treats a payload that names
    a vendor's family as holding its data. Consented families are not read from text (their
    labels are hub codes too, such as ``THE``); a feature declares them."""

    from eurogas_nexus.domain.dataops.entitlement import COMMERCIAL_SOURCE_FAMILIES

    text = " ".join(str(item.get("content") or "") for item in messages)
    return {
        family
        for family in COMMERCIAL_SOURCE_FAMILIES
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(family)}(?![A-Za-z0-9])", text)
    }


def sources_in(value: Any) -> set[str]:
    """The licence-relevant source labels anywhere in a feature's facts: every
    ``source_system`` value, and every label (``EEX:TTF:month-ahead``, ``ICIS``) whose first
    part names a licensed, public or simulated family. Record references (``remit:...``,
    ``credit-line:...``) name no family and are left out."""

    public, licensed = _public(), _licensed()
    found: set[str] = set()

    def label(text: str) -> None:
        head = text.split(":", 1)[0].strip()
        if not head:
            return
        if head.upper() in licensed or head.upper() in public or _simulated(head):
            found.add(head)

    def walk(item: Any, key: str = "") -> None:
        if isinstance(item, dict):
            for name, inner in item.items():
                walk(inner, str(name))
        elif isinstance(item, list | tuple | set | frozenset):
            for inner in item:
                walk(inner, key)
        elif isinstance(item, str):
            if key == "source_system" and item.strip():
                found.add(item.strip())
            else:
                label(item)

    walk(value)
    return found


def declare_to(model: Any, sources: set[str]) -> None:
    """Tell a governed model the sources of the payload it is about to send (a plain callable,
    as in tests, takes no declaration)."""

    declare = getattr(model, "declare_sources", None)
    if declare is not None:
        declare(sources)


def declare_check_to(model: Any, check: Any) -> None:
    """Tell a governed model the feature's check of its next text (see ``declare_to``)."""

    declare = getattr(model, "declare_check", None)
    if declare is not None:
        declare(check)


def withheld(sources: Iterable[str], *, session: Any | None = None) -> set[str]:
    """The source labels no configured provider may receive (``ai_call``'s order): facts
    built from them are to be kept off the payload."""

    from eurogas_nexus.application.ai_call import provider_places

    places = provider_places()
    labels = {family_of(item) for item in sources if family_of(item)}
    if not places:
        return set()
    out = set()
    for label in labels:
        if all(not decide([label], on_premises=on_prem).allowed for on_prem in places):
            out.add(label)
    return out


__all__ = [
    "LicenceDecision",
    "declare_check_to",
    "declare_to",
    "decide",
    "named_families",
    "redistributable",
    "sources_in",
    "withheld",
]
