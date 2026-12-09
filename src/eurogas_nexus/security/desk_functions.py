"""Institutional European gas trading desk function taxonomy and SoD conflict matrix.

Maps commercial trading-house functions (aligned with OpenLink Endur, ION Allegro,
Brady Igloo, and European gas desk governance) onto Eurogas Nexus roles, fine-grained
permissions, and mandatory segregation-of-duties (SoD) incompatibility pairs.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from eurogas_nexus.security.authorization import Permission
from eurogas_nexus.security.identity import Role


class DeskFunction(StrEnum):
    """Canonical institutional functions on a European gas & LNG trading desk."""

    TRADER = "TRADER"
    ORIGINATOR = "ORIGINATOR"
    SCHEDULER_OPS = "SCHEDULER_OPS"
    MARKET_RISK = "MARKET_RISK"
    CREDIT_RISK = "CREDIT_RISK"
    VALUATION_CONTROL = "VALUATION_CONTROL"
    SETTLEMENTS_BACK_OFFICE = "SETTLEMENTS_BACK_OFFICE"
    COMPLIANCE_REMIT = "COMPLIANCE_REMIT"
    QUANT_RESEARCH = "QUANT_RESEARCH"
    IT_ADMIN = "IT_ADMIN"


# Legacy UI/demo job_function labels normalized into canonical DeskFunction values.
_FUNCTION_ALIASES: dict[str, DeskFunction] = {
    "TRADER": DeskFunction.TRADER,
    "ORIGINATOR": DeskFunction.ORIGINATOR,
    "OPERATIONS": DeskFunction.SCHEDULER_OPS,
    "SCHEDULER": DeskFunction.SCHEDULER_OPS,
    "SCHEDULER_OPS": DeskFunction.SCHEDULER_OPS,
    "RISK_MANAGER": DeskFunction.MARKET_RISK,
    "MARKET_RISK": DeskFunction.MARKET_RISK,
    "CREDIT_RISK": DeskFunction.CREDIT_RISK,
    "VALUATION_CONTROL": DeskFunction.VALUATION_CONTROL,
    "PRODUCT_CONTROL": DeskFunction.VALUATION_CONTROL,
    "IPV": DeskFunction.VALUATION_CONTROL,
    "FINANCE_SETTLEMENT": DeskFunction.SETTLEMENTS_BACK_OFFICE,
    "SETTLEMENTS_BACK_OFFICE": DeskFunction.SETTLEMENTS_BACK_OFFICE,
    "LEGAL_COMPLIANCE": DeskFunction.COMPLIANCE_REMIT,
    "COMPLIANCE_REMIT": DeskFunction.COMPLIANCE_REMIT,
    "QUANT_RESEARCHER": DeskFunction.QUANT_RESEARCH,
    "QUANT_RESEARCH": DeskFunction.QUANT_RESEARCH,
    "HQ_BUSINESS_ANALYST": DeskFunction.QUANT_RESEARCH,
    "PLATFORM_ADMINISTRATOR": DeskFunction.IT_ADMIN,
    "DATA_OPERATOR": DeskFunction.IT_ADMIN,
    "IT_ADMIN": DeskFunction.IT_ADMIN,
}


@dataclass(frozen=True, slots=True)
class DeskFunctionProfile:
    """Authoritative capability and role profile for one institutional function."""

    function: DeskFunction
    base_role: Role
    explicit_permissions: frozenset[Permission] = frozenset()
    commercial_front_office: bool = False
    independent_control: bool = False


DESK_FUNCTION_PROFILES: dict[DeskFunction, DeskFunctionProfile] = {
    DeskFunction.TRADER: DeskFunctionProfile(
        function=DeskFunction.TRADER,
        base_role=Role.ANALYST,
        commercial_front_office=True,
    ),
    DeskFunction.ORIGINATOR: DeskFunctionProfile(
        function=DeskFunction.ORIGINATOR,
        base_role=Role.ANALYST,
        commercial_front_office=True,
    ),
    DeskFunction.SCHEDULER_OPS: DeskFunctionProfile(
        function=DeskFunction.SCHEDULER_OPS,
        base_role=Role.SCHEDULER,
    ),
    DeskFunction.MARKET_RISK: DeskFunctionProfile(
        function=DeskFunction.MARKET_RISK,
        base_role=Role.REVIEWER,
        explicit_permissions=frozenset({Permission.RISK_LIMITS_READ, Permission.ANALYSIS_QUERY}),
        independent_control=True,
    ),
    DeskFunction.CREDIT_RISK: DeskFunctionProfile(
        function=DeskFunction.CREDIT_RISK,
        base_role=Role.REVIEWER,
        explicit_permissions=frozenset({Permission.RISK_LIMITS_READ, Permission.ANALYSIS_QUERY}),
        independent_control=True,
    ),
    DeskFunction.VALUATION_CONTROL: DeskFunctionProfile(
        function=DeskFunction.VALUATION_CONTROL,
        base_role=Role.REVIEWER,
        explicit_permissions=frozenset(
            {
                Permission.RISK_LIMITS_READ,
                Permission.ANALYSIS_QUERY,
                Permission.VALUATION_MARK_WRITE,
            }
        ),
        independent_control=True,
    ),
    DeskFunction.SETTLEMENTS_BACK_OFFICE: DeskFunctionProfile(
        function=DeskFunction.SETTLEMENTS_BACK_OFFICE,
        base_role=Role.VIEWER,
        explicit_permissions=frozenset({Permission.PORTFOLIO_READ}),
        independent_control=True,
    ),
    DeskFunction.COMPLIANCE_REMIT: DeskFunctionProfile(
        function=DeskFunction.COMPLIANCE_REMIT,
        base_role=Role.REVIEWER,
        explicit_permissions=frozenset({Permission.AUDIT_READ}),
        independent_control=True,
    ),
    DeskFunction.QUANT_RESEARCH: DeskFunctionProfile(
        function=DeskFunction.QUANT_RESEARCH,
        base_role=Role.RESEARCHER,
        explicit_permissions=frozenset({Permission.ANALYSIS_QUERY}),
    ),
    DeskFunction.IT_ADMIN: DeskFunctionProfile(
        function=DeskFunction.IT_ADMIN,
        base_role=Role.ADMIN,
    ),
}

#: Mandatory Segregation-of-Duties (SoD) incompatible function pairs.
INCOMPATIBLE_FUNCTION_PAIRS: tuple[tuple[DeskFunction, DeskFunction, str], ...] = (
    (
        DeskFunction.TRADER,
        DeskFunction.MARKET_RISK,
        "Front-office traders cannot hold independent market risk limit authority.",
    ),
    (
        DeskFunction.TRADER,
        DeskFunction.CREDIT_RISK,
        "Front-office traders cannot approve counterparty credit lines on their own deals.",
    ),
    (
        DeskFunction.TRADER,
        DeskFunction.VALUATION_CONTROL,
        "Front-office traders cannot hold independent IPV valuation control authority.",
    ),
    (
        DeskFunction.TRADER,
        DeskFunction.SETTLEMENTS_BACK_OFFICE,
        "Front-office traders cannot hold back-office settlement/reconciliation authority.",
    ),
    (
        DeskFunction.ORIGINATOR,
        DeskFunction.CREDIT_RISK,
        "Deal originators cannot approve counterparty credit lines on originated contracts.",
    ),
    (
        DeskFunction.ORIGINATOR,
        DeskFunction.VALUATION_CONTROL,
        "Deal originators cannot hold independent IPV valuation control authority.",
    ),
    (
        DeskFunction.TRADER,
        DeskFunction.COMPLIANCE_REMIT,
        "Front-office traders cannot hold independent REMIT surveillance & compliance review.",
    ),
    (
        DeskFunction.IT_ADMIN,
        DeskFunction.TRADER,
        "Platform/IT administrators must remain separated from commercial trading roles.",
    ),
)


def normalize_desk_functions(
    raw_functions: tuple[str, ...] | list[str] | set[str],
) -> frozenset[DeskFunction]:
    """Normalize raw job_functions labels into canonical DeskFunction values."""

    resolved: set[DeskFunction] = set()
    for raw in raw_functions or ():
        key = str(raw).strip().upper()
        if not key:
            continue
        mapped = _FUNCTION_ALIASES.get(key)
        if mapped is not None:
            resolved.add(mapped)
    return frozenset(resolved)


def desk_function_conflicts(
    raw_functions: tuple[str, ...] | list[str] | set[str],
) -> list[dict[str, str]]:
    """Return all mandatory institutional SoD conflicts present in ``raw_functions``."""

    held = normalize_desk_functions(raw_functions)
    conflicts: list[dict[str, str]] = []
    for left, right, reason in INCOMPATIBLE_FUNCTION_PAIRS:
        if left in held and right in held:
            conflicts.append(
                {
                    "code": "segregation_of_duties",
                    "left": left.value,
                    "right": right.value,
                    "message": reason,
                }
            )
    return conflicts
