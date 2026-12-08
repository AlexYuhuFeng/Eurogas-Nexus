"""Route-permission enforcement dependency (every profile).

Enforces identity requirements declared in the permission registry
(``eurogas_nexus.security.permissions``).

Two different callers reach an OPERATOR/ADMIN route, and they are held to different things:

* an **authenticated** caller (session, identity key, validated OIDC token) is the acting operator
  itself, so it needs no further proof of who it is - ``request.state.actor`` is its own name;
* the **compatibility** caller (the deployment token, which identifies the deployment rather than a
  person) must name the acting operator explicitly with ``X-Eurogas-Principal``.

READ/GOVERNED/PUBLIC routes need only the credential the caller already presented.

本模块把"路由路径 → 所需身份"的映射与执行分离：映射在
``security.permissions`` 登记表声明，这里只负责按结果强制校验。
"""

from fastapi import HTTPException, Request

from eurogas_nexus.domain.identity.principal import (
    PrincipalValidationError,
    normalize_principal,
)
from eurogas_nexus.security.identity import legacy_public_token_principal, role_allows
from eurogas_nexus.security.permissions import (
    Permission,
    permission_for_path,
    role_for_permission,
)

PRINCIPAL_HEADER = "X-Eurogas-Principal"
_AUDIT_READ_PATHS = frozenset({"/api/audit", "/api/audit/verify"})
# Deterministic risk/middle-office read/valuation endpoints that REVIEWER (e.g. demo.risk)
# may access via fine-grained ``risk.limits.read`` + ``review.record`` without granting
# paid LLM spend authority (``analysis.query``) or front-office write rights.
_RISK_ANALYTICS_GOVERNED_PATHS = frozenset(
    {
        "/api/reports/portfolio",
        "/api/research/cash-valuation",
        "/api/research/spreads/evaluate",
    }
)
# Risk-limit mutation prefixes where linear ROLE_RANK (ANALYST > REVIEWER) must NEVER
# silently authorize front-office traders; enforced at the route gate itself.
_RISK_LIMIT_MUTATION_PREFIXES = (
    "/api/portfolio/credit-lines/",
    "/api/portfolio/trader-mandates/",
    "/api/portfolio/hedge-approvals/",
)
_RISK_LIMIT_MUTATION_EXACT = frozenset({"/api/opportunities/settings"})


def _allows_audit_reader(request: Request, identity) -> bool:
    """Permit read-only audit inspection (GET /api/audit, GET /api/audit/verify) for
    principals granted ``audit.read`` (e.g. Compliance via ``PERM:audit.read``) without
    granting ADMIN user-management or audit-mutation routes (checkpoint/prune)."""

    if request.method.upper() != "GET" or request.url.path not in _AUDIT_READ_PATHS:
        return False
    from eurogas_nexus.security.authorization import Permission as FinePermission
    from eurogas_nexus.security.authorization import authorize

    return authorize(identity, FinePermission.AUDIT_READ).allowed


def _allows_capability_override(request: Request, identity, permission: Permission) -> bool:
    """Evaluate non-linear fine-grained capabilities that intentionally bypass ROLE_RANK.

    1. ``REVIEWER`` / Risk Manager with ``analysis.query`` may invoke governed analytical
       reads/valuations (``/api/analysis/query``, ``/api/reports/portfolio``,
       ``/api/research/cash-valuation``, ``/api/research/spreads/evaluate``).
    2. Independent Valuation Control (IPV) principals granted ``PERM:valuation.mark.write``
       may submit official marks via ``PUT /api/market/firm-marks`` without holding
       front-office ``ANALYST`` or ``RESEARCHER``.
    """

    from eurogas_nexus.security.authorization import Permission as FinePermission
    from eurogas_nexus.security.authorization import authorize

    path = request.url.path
    method = request.method.upper()
    if permission is Permission.GOVERNED and path in _RISK_ANALYTICS_GOVERNED_PATHS:
        return (
            authorize(identity, FinePermission.ANALYSIS_QUERY).allowed
            or (
                authorize(identity, FinePermission.RISK_LIMITS_READ).allowed
                and authorize(identity, FinePermission.REVIEW_RECORD).allowed
            )
        )
    if (
        permission is Permission.GOVERNED
        and method == "PUT"
        and path == "/api/market/firm-marks"
    ):
        return authorize(identity, FinePermission.VALUATION_MARK_WRITE).allowed
    return False


def _enforce_non_linear_review_gate(request: Request, identity) -> None:
    """Block front-office ANALYST from passing risk-limit mutations via linear ROLE_RANK."""

    method = request.method.upper()
    path = request.url.path
    if method != "PUT":
        return
    is_risk_limit_mutation = path in _RISK_LIMIT_MUTATION_EXACT or any(
        path.startswith(prefix) for prefix in _RISK_LIMIT_MUTATION_PREFIXES
    )
    if not is_risk_limit_mutation:
        return
    # Legacy deployment token compatibility callers are governed inside route handlers.
    if getattr(identity, "auth_method", None) == "legacy_public_token":
        return
    from eurogas_nexus.security.segregation import risk_function_refusal

    refusal = risk_function_refusal(identity, what="Risk limits and thresholds")
    if refusal is not None:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "identity_role_forbidden",
                **refusal,
            },
        )


async def require_route_permission(request: Request) -> None:
    """Enforce permission-based identity requirements on public routes.

    按权限登记表对当前路径执行身份要求的强制校验。

    Args:
        request: The incoming FastAPI request.

    Returns:
        None when the path needs no operator identity or the principal is
        valid.

    Raises:
        HTTPException: 500 ``permission_not_declared`` when the path is not
            registered in the permission table (a deployment bug, not a
            client error); 401 ``operator_principal_missing`` when a
            compatibility caller reaches an OPERATOR route with no principal
            header; 403 ``operator_principal_invalid`` when the header value is
            invalid.
    """

    try:
        permission = permission_for_path(request.url.path, request.method)
    except KeyError as exc:
        # 路径未登记权限：服务端配置缺陷，必须以 500 显式暴露而非静默放行。
        raise HTTPException(
            status_code=500,
            detail={
                "error": "permission_not_declared",
                "message": f"No permission declared for path {request.url.path!r}.",
            },
        ) from exc

    identity = getattr(request.state, "identity", legacy_public_token_principal())
    required_role = role_for_permission(permission)
    allowed_by_role = role_allows(identity.role, required_role)
    if not allowed_by_role and (
        _allows_audit_reader(request, identity)
        or _allows_capability_override(request, identity, permission)
    ):
        allowed_by_role = True
    if not allowed_by_role:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "identity_role_forbidden",
                "message": (
                    f"Route permission {permission.value!r} requires role "
                    f"{required_role!r}; authenticated identity has role "
                    f"{identity.role!r}."
                ),
            },
        )
    _enforce_non_linear_review_gate(request, identity)

    if permission not in {Permission.OPERATOR, Permission.ADMIN}:
        return

    if getattr(request.state, "identity_authenticated", False) or (
        identity.auth_method == "identity_key"
    ):
        # An authenticated caller *is* the acting operator: a session, an identity key or a
        # validated OIDC token already names who is acting, and the C13 rule records that identity
        # as the actor rather than any caller-supplied claim. Demanding the header here would add a
        # spoofable value that changes nothing - and it would break the browser, which cannot send
        # it: the administration surfaces read ADMIN routes from a session, so before owner decision
        # D1 installed this gate in every profile those reads passed in development and, in release,
        # they were answered by the compatibility principal.
        request.state.actor = identity.name
        return

    from eurogas_nexus.security.deployment_token import (
        SERVICE,
        SERVICE_ACTOR,
        claimed_actor,
        token_mode,
    )

    if token_mode() == SERVICE:
        # The deployment token is a service principal: it cannot name who acts (H3).
        request.state.actor = SERVICE_ACTOR
        return

    principal = request.headers.get(PRINCIPAL_HEADER)
    try:
        normalized = normalize_principal(principal)
    except PrincipalValidationError as exc:
        missing = not (principal or "").strip()
        # 缺失与非法区分状态码：401 表示"未提供身份"，403 表示"身份无效"。
        raise HTTPException(
            status_code=401 if missing else 403,
            detail={
                "error": (
                    "operator_principal_missing" if missing else "operator_principal_invalid"
                ),
                "message": (
                    "OPERATOR routes require a valid X-Eurogas-Principal header "
                    "identifying the acting operator."
                ),
                "reason": str(exc),
            },
        ) from exc
    # Deprecated legacy mode: the name is a claim by whoever holds the token, recorded as
    # such (``public-api@alice``) so the audit trail never presents it as verified (H3).
    request.state.actor = claimed_actor(SERVICE_ACTOR, normalized)
