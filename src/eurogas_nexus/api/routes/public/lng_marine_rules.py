"""/api/lng/terminal-marine-rules: a terminal's own berthing rules, kept by hand and reviewed.

The firm enters what a terminal's published access code or marine rules state (slot length,
berthing window, the terminal's own wind, wave and visibility limits) and names the document;
a second person reviews it. The product never fetches the documents. Entering and reviewing
need the OPERATOR role (``SOURCE_RUN``, as the tariff register's review); both are audited.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from eurogas_nexus.api.routes.public.lng import (
    _actor,
    _register_error,
    _register_session,
    _runtime_env,
)

router = APIRouter(tags=["lng"])


class MarineRulesBody(BaseModel):
    """What one document states about one terminal's berthing (every figure as stated)."""

    model_config = ConfigDict(extra="forbid")

    window_kind: str = Field(pattern="^(tidal|daylight|none_stated)$")
    slot_days: float | None = Field(default=None, gt=0, le=14)
    tides_per_slot: int | None = Field(default=None, ge=1, le=20)
    tidal_hours_around_high_water: float | None = Field(default=None, ge=0, le=12)
    wind_limit_kn: float | None = Field(default=None, gt=0, le=80)
    wave_limit_hs_m: float | None = Field(default=None, gt=0, le=10)
    visibility_limit_m: float | None = Field(default=None, gt=0, le=20_000)
    document_title: str = Field(min_length=1, max_length=256)
    document_url: str = Field(min_length=1, max_length=500)
    document_issued_on: date | None = None
    effective_from: date | None = None
    note: str = Field(default="", max_length=400)
    review_due_on: date


@router.get("/api/lng/terminal-marine-rules")
def terminal_marine_rules(request: Request) -> dict:
    """Every entry with its document, who entered and reviewed it, and its review-due date."""

    from eurogas_nexus.application import lng_terminal_marine_rules as rules

    with _register_session() as session:
        return _runtime_env(rules.register_view(session))


@router.put("/api/lng/terminal-marine-rules/{terminal_id}")
def record_terminal_marine_rules(terminal_id: str, body: MarineRulesBody, request: Request) -> dict:
    """Enter a terminal's rules from its document (OPERATOR); a candidate until reviewed."""

    from eurogas_nexus.application import lng_terminal_marine_rules as rules
    from eurogas_nexus.application.lng_terminal_tariff_register import TariffRegisterError
    from eurogas_nexus.security.authorization import Permission

    actor = _actor(request, Permission.SOURCE_RUN)
    with _register_session() as session:
        try:
            payload = rules.record_rules(
                session, terminal_id, body.model_dump(), actor=actor
            )
        except TariffRegisterError as exc:
            session.rollback()
            raise _register_error(exc) from exc
        session.commit()
        return _runtime_env(payload)


@router.post("/api/lng/terminal-marine-rules/{rule_id}/review")
def review_terminal_marine_rules(rule_id: str, request: Request) -> dict:
    """Review an entry (OPERATOR; four eyes: never by whoever entered it)."""

    from eurogas_nexus.application import lng_terminal_marine_rules as rules
    from eurogas_nexus.application.lng_terminal_tariff_register import TariffRegisterError
    from eurogas_nexus.security.authorization import Permission

    actor = _actor(request, Permission.SOURCE_RUN)
    with _register_session() as session:
        try:
            payload = rules.review_rules(session, rule_id, reviewer=actor)
        except TariffRegisterError as exc:
            session.rollback()
            raise _register_error(exc) from exc
        session.commit()
        return _runtime_env(payload)
