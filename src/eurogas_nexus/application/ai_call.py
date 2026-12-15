"""The one way the product asks a language model (owner, 2026-12-15).

Every feature that wants model text calls :func:`ask_model`; nothing else may import a provider
adapter or call a model host (``tests/contract/test_ai_one_call_path.py``). The stages run in
this order for every call, and a stage that says no ends the call:

1. **Register.** The feature must be a use in ``domain/ai/register``; any other is refused.
2. **Gate.** The installation's switch (``llm_external_provider_enabled``), the
   administrator's master and per-use switches (``ai_controls.ai_use_enabled``, fails closed),
   and at least one provider that is set up, has its key, and may receive this payload's data
   classes (``llm/providers.may_receive``). Otherwise ``skipped``. :func:`preflight` runs the
   same stage alone, so a feature can show its rule text with ``ai=off`` before building a
   payload, exactly as before.
   **Licences.** The licensed source families behind the payload (declared by the feature in
   ``sources``, and every vendor family its text names) are checked per provider
   (``application/ai_licence``): a provider their licence does not let the data go to is not
   asked; none left is ``refused`` with ``licence:<family>`` and nothing leaves.
3. **Minimisation.** Counterparty names are replaced by aliases unless the administrator
   allows them (``ai_controls.counterparty_aliases``); the payload builders of each feature have
   already removed identifiers and deal-level rows.
4. **Budget.** A daily call limit per use, when the installation sets one; spent: ``skipped``.
5. **Cache.** The same minimised payload, prompt, model, controls version and caller answered
   within the use's time to live is served again (``application/ai_cache``): ``cache=hit``,
   no tokens, no cost, and stage 7 still runs on it. Only a text the feature's check passed
   here is kept, so a call with no check is never cached.
6. **Providers.** In the configured order: a hard deadline for the whole call (the use's
   timing, ``llm/provider.call_timeout_seconds``, or a lower per-use setting), a bounded retry
   with jitter on a transient error only, then the next provider with the same payload. A
   content refusal by the provider is ``refused`` and never retried or sent elsewhere; any
   other failure that is not transient is ``failed`` at once.
7. **Post-checks.** Aliases are put back, then the feature's own check of the text
   (``check``: ``ai_style.answer_verdict`` and the like) runs; a text it refuses is ``refused``
   with the check's name. Features whose check lives in evaluated prompt code (the register's
   ``prompt_refs``) keep running it on the returned text, unchanged.
8. **Recording.** The provenance facts (``ai_controls.provenance``: prompt version and
   fingerprint, model, input and output hashes) come back on the result for the feature's audit
   row, as before; and every call, whatever its outcome, writes one ``ai_call_records`` row
   (use, provider, model, tokens, cost from the declared price table, latency, outcome,
   principal, correlation id; no text).

Speech to text (dictation into the search bar) has its own entry, :func:`transcribe_speech`,
which runs the same stages wherever they apply to a clip of audio; see its docstring.

The result is typed (:class:`AiResult`): ``answered``, ``skipped`` with a reason, ``refused``
with the check, or ``failed`` with the cause, plus the provider's own status for the warnings
each feature already writes.

模型调用唯一入口：登记、开关、最小化、预算、供应商（超时、重试、回退）、文本校验、记录。
"""

from __future__ import annotations

import functools
import random
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

#: Attempts on one provider before the next is tried (the first call plus one retry).
MAX_ATTEMPTS_PER_PROVIDER = 2
#: An attempt is not started with less time than this left before the deadline.
MIN_ATTEMPT_SECONDS = 0.25
#: First retry waits about this long (with jitter), the next twice as long; never past the deadline.
RETRY_BASE_SECONDS = 0.2
#: With a further provider to fall back to, one attempt gets at most this share of the time left.
ATTEMPT_SHARE_WITH_FALLBACK = 0.6

FEATURE_SETTINGS_ENV = "EUROGAS_NEXUS_AI_FEATURE_SETTINGS"
PRICES_ENV = "EUROGAS_NEXUS_AI_PRICES"

#: Adapter failures that come from the reply, not the network: retrying sends the same request.
_NOT_TRANSIENT_ERRORS = frozenset(
    {"KeyError", "IndexError", "TypeError", "ValueError", "JSONDecodeError", "empty_reply"}
)

_sleep = time.sleep
_clock = time.monotonic


@dataclass(frozen=True)
class AiResult:
    """What one :func:`ask_model` call came to."""

    feature: str
    #: ``answered``, ``skipped``, ``refused`` or ``failed``.
    outcome: str
    text: str | None = None
    #: skipped: why; refused: the check; failed: the cause.
    reason: str = ""
    detail: str = ""
    #: The provider adapter's status of the last attempt (``success``, ``timeout``,
    #: ``provider_http_error``...), or the gate's status when skipped.
    status: str = ""
    error_code: str | None = None
    #: The provider's recorded label (the endpoint's configured name, e.g. ``DEEPSEEK``) and
    #: its slot name (``primary``, ``fallback``).
    provider: str | None = None
    provider_name: str | None = None
    model: str | None = None
    cache: str = "off"
    fallback: bool = False
    attempts: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int = 0
    #: ``ai_controls.provenance`` of the call sent, for the feature's audit row.
    provenance: dict[str, Any] | None = None
    #: Speech to text: seconds and bytes of audio sent (in place of input tokens), and the
    #: language the provider said it heard.
    audio_seconds: float | None = None
    audio_bytes: int | None = None
    language: str | None = None

    @property
    def answered(self) -> bool:
        return self.outcome == "answered"


@dataclass(frozen=True)
class Skip:
    status: str
    error_code: str
    reason: str


@dataclass(frozen=True)
class _Slot:
    name: str
    label: str
    model: str
    api_key: str | None
    call: Callable[..., Any]
    #: A model on the firm's own network: licensed data stays inside the firm.
    on_premises: bool = False
    #: The circuit breaker's key; the slot's name unless set (speech calls have their own).
    circuit: str = ""
    #: The speech dialect (``core/llm_endpoint.SPEECH_DIALECTS``) of a speech slot.
    dialect: str = ""

    @property
    def breaker(self) -> str:
        return self.circuit or self.name


@dataclass
class _Plan:
    item: Any
    skip: Skip | None = None
    slots: list[_Slot] = field(default_factory=list)


# ------------------------------------------------------------------------ feature settings


def feature_settings(feature: str, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The installation's settings for one use from ``EUROGAS_NEXUS_AI_FEATURE_SETTINGS``.

    Entries ``<use>.<key>=<value>`` separated by ``;``: ``ttl`` (seconds a text may be served
    again), ``daily_calls`` (provider calls a day), ``max_tokens`` and ``timeout`` (seconds;
    both may only lower what the use has), ``model.<provider>`` (the model that provider runs
    for the use). A value that does not read is ignored.
    """

    import os

    env = os.environ if environ is None else environ
    found: dict[str, Any] = {}
    for entry in str(env.get(FEATURE_SETTINGS_ENV) or "").split(";"):
        key, _, value = entry.partition("=")
        use, _, setting = key.strip().partition(".")
        value = value.strip()
        if use != feature or not setting or not value:
            continue
        if setting.startswith("model."):
            found.setdefault("models", {})[setting[6:].strip().lower()] = value[:128]
            continue
        try:
            number = float(value)
        except ValueError:
            continue
        if number < 0:
            continue
        if setting in {"ttl", "daily_calls", "max_tokens"}:
            found[setting] = int(number)
        elif setting == "timeout":
            found[setting] = number
    return found


def price_for(provider_name: str | None, model: str | None,
              environ: Mapping[str, str] | None = None) -> tuple[Any, Any, str] | None:
    """``(input, output, currency)`` per million tokens from ``EUROGAS_NEXUS_AI_PRICES``.

    Entries ``<provider>:<model>=<input>/<output>[ <currency>]`` separated by ``;`` (currency
    USD when not written). ``None`` when the model has no declared price: cost is then
    unknown, never guessed.
    """

    import os
    from decimal import Decimal, InvalidOperation

    if not provider_name or not model:
        return None
    env = os.environ if environ is None else environ
    for entry in str(env.get(PRICES_ENV) or "").split(";"):
        key, _, value = entry.partition("=")
        if key.strip() != f"{provider_name}:{model}":
            continue
        amounts, _, currency = value.strip().partition(" ")
        given_in, _, given_out = amounts.partition("/")
        try:
            price_in, price_out = Decimal(given_in.strip()), Decimal(given_out.strip())
        except InvalidOperation:
            return None
        if price_in < 0 or price_out < 0:
            return None
        code = (currency.strip() or "USD").upper()
        return price_in, price_out, code[:3]
    return None


def audio_price_for(provider_name: str | None, model: str | None,
                    environ: Mapping[str, str] | None = None) -> tuple[Any, str] | None:
    """``(price per second, currency)`` of a speech model from ``EUROGAS_NEXUS_AI_PRICES``.

    Entries ``<provider>:<model>=<price>/hour``, ``/min`` or ``/s`` (``[ <currency>]``, USD when not
    written). ``None`` when none is declared: the cost is then unknown, never guessed.
    """

    import os
    from decimal import Decimal, InvalidOperation

    if not provider_name or not model:
        return None
    env = os.environ if environ is None else environ
    for entry in str(env.get(PRICES_ENV) or "").split(";"):
        key, _, value = entry.partition("=")
        if key.strip() != f"{provider_name}:{model}":
            continue
        amount, _, currency = value.strip().partition(" ")
        given, _, unit = amount.partition("/")
        per = {"hour": 3600, "h": 3600, "min": 60, "s": 1}.get(unit.strip().lower())
        if per is None:
            return None
        try:
            price = Decimal(given.strip())
        except InvalidOperation:
            return None
        if price < 0:
            return None
        return price / per, (currency.strip() or "USD").upper()[:3]
    return None


def call_cost(result: AiResult) -> tuple[Any, str | None]:
    """The call's cost and currency; ``(0, None)`` for a cache hit, ``(None, None)`` unknown."""

    from decimal import Decimal

    if result.cache == "hit":
        return Decimal(0), None
    if result.audio_seconds is not None:
        audio = audio_price_for(result.provider_name, result.model)
        if audio is not None:
            cost = audio[0] * Decimal(str(result.audio_seconds))
            return cost.quantize(Decimal("0.000001")), audio[1]
    if result.input_tokens is None or result.output_tokens is None:
        return None, None
    price = price_for(result.provider_name, result.model)
    if price is None:
        return None, None
    price_in, price_out, currency = price
    cost = (price_in * result.input_tokens + price_out * result.output_tokens) / Decimal(1_000_000)
    return cost.quantize(Decimal("0.000001")), currency


def record_row(result: AiResult, *, principal_id: str | None,
               correlation_id: str | None) -> dict[str, Any]:
    """The ``ai_call_records`` row of one call."""

    from datetime import UTC, datetime
    from decimal import Decimal
    from uuid import uuid4

    from eurogas_nexus.domain.ai.register import AI_USES_BY_NAME

    item = AI_USES_BY_NAME.get(result.feature)
    cost, currency = call_cost(result)
    return {
        "record_id": f"aicall-{uuid4().hex}",
        "created_at_utc": datetime.now(UTC),
        "feature": result.feature[:64],
        "outcome": result.outcome,
        "reason": (result.reason or "")[:160],
        "provider": (result.provider or None) and result.provider[:64],
        "model": (result.model or None) and result.model[:128],
        "cache": result.cache,
        "fallback": result.fallback,
        "attempts": result.attempts,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "cost": cost,
        "cost_currency": currency,
        "latency_ms": result.latency_ms,
        "principal_id": (principal_id or None) and principal_id[:64],
        "correlation_id": (correlation_id or None) and str(correlation_id)[:64],
        "prompt_version": item.prompt_version if item is not None else None,
        "audio_seconds": (None if result.audio_seconds is None
                          else Decimal(str(round(float(result.audio_seconds), 2)))),
        "audio_bytes": result.audio_bytes,
    }


def _store(row: dict[str, Any]) -> None:
    """Write one call record in a session of its own; never fails the call (logged)."""

    import logging

    from eurogas_nexus.db.session import resolve_database_url

    if resolve_database_url() is None:
        return
    try:
        from eurogas_nexus.db.models import AiCallRecord
        from eurogas_nexus.db.session import get_session_factory

        with get_session_factory()() as session:
            session.add(AiCallRecord(**row))
            session.commit()
    except Exception as exc:  # noqa: BLE001 - the audit row with provenance still stands
        logging.getLogger(__name__).warning("ai call record not written: %s",
                                            exc.__class__.__name__)


# ---------------------------------------------------------------------------- gate and plan


def _payload_classes(item: Any, session: Any | None) -> frozenset[str]:
    from eurogas_nexus.application.ai_controls import ai_sharing

    shared = {name for name, on in ai_sharing(session).items() if on}
    return frozenset(item.data_classes) | shared


def _slot_key(name: str, key_loader: Callable[[str], str | None] | None) -> str | None:
    """The key a call to ``name`` sends; ``None``: the provider is not available."""

    from eurogas_nexus.llm import providers

    if name == providers.PRIMARY:
        from eurogas_nexus.application.ai_controls import provider_key

        return provider_key(key_loader)
    from eurogas_nexus.llm.provider import key_required

    return providers.provider_key(name) or (None if key_required(slot=name) else "")


def _plan(feature: str, *, session: Any | None,
          key_loader: Callable[[str], str | None] | None,
          calls: Mapping[str, Callable[..., Any]] | None = None) -> _Plan:
    from eurogas_nexus.application.ai_controls import ai_use_enabled
    from eurogas_nexus.core.config import get_settings
    from eurogas_nexus.domain.ai.register import AI_USES_BY_NAME
    from eurogas_nexus.llm import providers

    item = AI_USES_BY_NAME.get(feature)
    if item is None or not item.calls_model:
        return _Plan(item, Skip("refused", "unregistered_feature", "unregistered_feature"))
    if not get_settings().llm_external_provider_enabled:
        return _Plan(item, Skip("provider_disabled", "LLM_PROVIDER_DISABLED_IN_PROFILE",
                                "provider_disabled"))
    if not ai_use_enabled(feature, session):
        return _Plan(item, Skip("switched_off", "ai_use_switched_off", "switched_off"))
    classes = _payload_classes(item, session)
    settings = feature_settings(feature)
    slots: list[_Slot] = []
    withheld = False
    for name in providers.provider_order():
        if not providers.may_receive(name, classes):
            withheld = True
            continue
        if name != providers.PRIMARY and not providers.provider_configured(name):
            continue  # a second endpoint the installation did not set up: one provider
        key = _slot_key(name, key_loader)
        if key is None:
            continue
        chosen = settings.get("models", {}).get(name)
        model = chosen or providers.default_model(name)
        call = (calls or {}).get(name) or providers.provider_call(name)
        # An endpoint runs its configured model unless the installation chose one for this
        # use and this provider.
        slots.append(_Slot(name, providers.provider_label(name), model, key,
                           _bind_model(call, chosen), providers.provider_on_premises(name)))
    if not slots:
        if withheld:
            return _Plan(item, Skip("data_not_allowed", "provider_data_class", "data_class"))
        return _Plan(item, Skip("credential_missing", "credential_missing", "no_provider"))
    return _Plan(item, None, slots)


def _bind_model(call: Callable[..., Any], model: str | None) -> Callable[..., Any]:
    """The adapter call with the installation's per-use model, if it chose one."""

    if model is None:
        return call
    return lambda **kwargs: call(model=model, **kwargs)


def _primary_label() -> str | None:
    from eurogas_nexus.llm import providers

    order = providers.provider_order()
    return providers.provider_label(order[0]) if order else None


def provider_places() -> list[bool]:
    """For each provider in the configured order that is set up: whether it is on premises."""

    from eurogas_nexus.llm import providers

    return [providers.provider_on_premises(name) for name in providers.provider_order()
            if providers.provider_configured(name)]


def second_provider_ready() -> bool:
    """Whether a provider other than the primary is in the order and could be called."""

    from eurogas_nexus.llm import providers
    from eurogas_nexus.llm.provider import key_required

    return any(name != providers.PRIMARY and providers.provider_configured(name)
               and (providers.provider_key(name) or not key_required(slot=name))
               for name in providers.provider_order())


def provider_status() -> list[dict[str, Any]]:
    """Every provider the call path may try, in order, and whether it is set up (no key)."""

    from eurogas_nexus.llm import providers

    return [
        {"name": name, "label": providers.provider_label(name),
         "configured": providers.provider_configured(name),
         "on_premises": providers.provider_on_premises(name)}
        for name in providers.provider_order()
    ]


def preflight(feature: str, *, session: Any | None = None,
              key_loader: Callable[[str], str | None] | None = None) -> Skip | None:
    """Why :func:`ask_model` would skip this use now, or ``None`` (stages 1-2 only)."""

    return _plan(feature, session=session, key_loader=key_loader).skip


# ------------------------------------------------------------------------------- budget


def _budget_key(feature: str) -> str:
    from datetime import UTC, datetime

    return f"egn:ai:calls:{feature}:{datetime.now(UTC).date().isoformat()}"


def _budget_spent(feature: str, limit: int | None) -> bool:
    """Whether the use's daily call limit is reached (no limit: never). Fails closed."""

    if limit is None:
        return False
    from eurogas_nexus.core.shared_cache import SharedCacheUnavailable, shared_cache

    try:
        held = shared_cache().get(_budget_key(feature))
    except SharedCacheUnavailable:
        return True
    return int(held or 0) >= limit


def _budget_count(feature: str, limit: int | None) -> None:
    if limit is None:
        return
    from eurogas_nexus.core.shared_cache import SharedCacheUnavailable, shared_cache

    try:
        shared_cache().incr(_budget_key(feature), ttl_seconds=2 * 86_400)
    except SharedCacheUnavailable:
        pass


# ---------------------------------------------------------------------------- providers


def transient(result: Any) -> bool:
    """Whether a failed attempt may succeed if sent again (network, timeout, 429, 5xx)."""

    status, code = result.status, str(result.error_code or "")
    if status == "timeout":
        return True
    if status == "provider_http_error":
        try:
            number = int(code.removeprefix("http_"))
        except ValueError:
            return False
        return number in {408, 409, 425, 429} or number >= 500
    if status == "provider_call_failed":
        return code not in _NOT_TRANSIENT_ERRORS
    return False


class _Circuit:
    """Per-provider breaker, in this process: open after ``failures`` transient failures in a
    row, for ``open_seconds``; then one call is let through (half open)."""

    failures = 5
    open_seconds = 30.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: dict[str, tuple[int, float]] = {}

    def is_open(self, name: str) -> bool:
        with self._lock:
            count, until = self._state.get(name, (0, 0.0))
            return count >= self.failures and _clock() < until

    def failed(self, name: str) -> None:
        with self._lock:
            count, _ = self._state.get(name, (0, 0.0))
            count += 1
            until = _clock() + self.open_seconds if count >= self.failures else 0.0
            self._state[name] = (count, until)

    def succeeded(self, name: str) -> None:
        with self._lock:
            self._state.pop(name, None)

    def reset(self) -> None:
        with self._lock:
            self._state.clear()


CIRCUIT = _Circuit()


def _call_providers(slots: list[_Slot], sent: list[dict[str, str]], *, max_tokens: int,
                    temperature: float | None, deadline: float) -> tuple[Any, _Slot | None, int,
                                                                          bool]:
    """``(last result, slot that gave it, attempts, fell back)``; never past ``deadline``."""

    def request(budget: float) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"messages": sent, "max_tokens": max_tokens,
                                  "timeout_seconds": budget}
        if temperature is not None:
            kwargs["temperature"] = temperature
        return kwargs

    return _attempts(slots, request, deadline=deadline)


def _attempts(slots: list[_Slot], request: Callable[[float], dict[str, Any]], *,
              deadline: float) -> tuple[Any, _Slot | None, int, bool]:
    """Stage 6 for any request: per slot a bounded retry on a transient error, then the next
    slot, all within one ``deadline``; ``request(budget)`` builds the adapter's arguments."""

    from eurogas_nexus.llm.deepseek import ModelCallResult

    last: Any = ModelCallResult(status="circuit_open", error_code="every_provider_circuit_open")
    used: _Slot | None = None
    attempts = 0
    tried = 0
    for index, slot in enumerate(slots):
        if CIRCUIT.is_open(slot.breaker):
            continue
        tried += 1
        has_next = index < len(slots) - 1
        for attempt in range(MAX_ATTEMPTS_PER_PROVIDER):
            remaining = deadline - _clock()
            if remaining < MIN_ATTEMPT_SECONDS:
                if attempts == 0:
                    last = ModelCallResult(status="timeout", error_code="ai_deadline_exceeded")
                return last, used, attempts, tried > 1
            budget = remaining * ATTEMPT_SHARE_WITH_FALLBACK if has_next else remaining
            kwargs = {"api_key": slot.api_key, **request(budget)}
            attempts += 1
            last, used = slot.call(**kwargs), slot
            if last.status == "success":
                CIRCUIT.succeeded(slot.breaker)
                return last, used, attempts, tried > 1
            if not transient(last):
                # A refusal, a bad request, a missing key: the same everywhere; no fallback.
                return last, used, attempts, tried > 1
            CIRCUIT.failed(slot.breaker)
            if attempt + 1 < MAX_ATTEMPTS_PER_PROVIDER and not CIRCUIT.is_open(slot.breaker):
                pause = RETRY_BASE_SECONDS * (2 ** attempt) * random.uniform(0.5, 1.5)
                pause = min(pause, max(0.0, deadline - _clock() - MIN_ATTEMPT_SECONDS))
                if pause > 0:
                    _sleep(pause)
            else:
                break
    return last, used, attempts, tried > 1


# ------------------------------------------------------------------------------ checks


def _verdict(found: Any) -> tuple[bool, str, str]:
    """A feature check's answer as ``(ok, check, detail)``: ``None`` passes, a string names
    the refusing check, an object with ``ok``/``check``/``detail`` is read as such."""

    if found is None:
        return True, "", ""
    if isinstance(found, str):
        return (not found), found, ""
    return bool(found.ok), str(getattr(found, "check", "") or ""), str(
        getattr(found, "detail", "") or "")


# ----------------------------------------------------------------------------- the call


_UNSET: Any = object()


def ask_model(
    feature: str,
    messages: list[dict[str, str]],
    *,
    call: Mapping[str, Any] | None = None,
    check: Callable[[str], Any] | None = None,
    principal_id: str | None = None,
    correlation_id: str | None = None,
    session: Any | None = None,
    key_loader: Callable[[str], str | None] | None = None,
    aliases: Any = _UNSET,
    calls: Mapping[str, Callable[..., Any]] | None = None,
    sources: Any = None,
    refused_text: bool = False,
) -> AiResult:
    """Ask the model for ``feature`` with ``messages``, through every stage (module doc).

    ``call``: the use's call budget (``max_tokens``, ``temperature``; ``ai_style.NOTE_CALL``...).
    ``check``: the feature's check of the returned text (stage 7). ``aliases``: the counterparty
    aliases to use (a feature that calls several times keeps one set); by default the stored
    ones unless names may be sent. ``calls``: provider adapters by name, replacing the real
    ones (tests and the monitoring worker's injected transport only). ``sources``: the source
    labels the payload was built from, for the licence stage (which also reads the licensed
    family names written in the messages, so it runs whether or not they are declared).
    ``refused_text``: hand back the text the check refused (the governed model only, whose
    feature runs the same check itself and shows its own refusal, as before).

    A text is kept for the same input again only when ``check`` ran here and passed.
    """

    from eurogas_nexus.application import ai_cache
    from eurogas_nexus.application.ai_controls import (
        call_timeout_for,
        counterparty_aliases,
        provenance,
    )

    started = _clock()
    plan = _plan(feature, session=session, key_loader=key_loader, calls=calls)

    def finish(**values: Any) -> AiResult:
        result = AiResult(feature=feature,
                          latency_ms=int(round((_clock() - started) * 1000)), **values)
        _store(record_row(result, principal_id=principal_id, correlation_id=correlation_id))
        return result

    if plan.skip is not None:
        if plan.skip.status == "refused":
            return finish(outcome="refused", reason=plan.skip.reason, status="refused",
                          error_code=plan.skip.error_code)
        # Nothing left; the audit row still names the use, its versions and what was asked.
        return finish(outcome="skipped", reason=plan.skip.reason, status=plan.skip.status,
                      error_code=plan.skip.error_code, provider=_primary_label(),
                      provenance=provenance(feature, messages=messages, output=None,
                                            status=plan.skip.status))
    settings = feature_settings(feature)

    # Stage 2b, licences: a provider the payload's licensed data may not go to is not asked.
    from eurogas_nexus.application import ai_licence

    # The sources the feature declared, and every vendor family the text names: the stage
    # runs on every call, declared or not.
    families = {str(item) for item in (sources or ()) if str(item).strip()}
    families |= ai_licence.named_families(messages)
    if families:
        blocked: set[str] = set()
        kept = []
        for slot in plan.slots:
            decision = ai_licence.decide(families, on_premises=slot.on_premises)
            if decision.allowed:
                kept.append(slot)
            blocked |= set(decision.blocked)
        if not kept:
            first = sorted(blocked)[0] if blocked else "unknown"
            return finish(outcome="refused", reason=f"licence:{first}",
                          detail="licensed data may not be sent to any configured provider: "
                          + ", ".join(sorted(blocked)),
                          status="licence_refused", error_code="licence_not_allowed",
                          provider=_primary_label(),
                          provenance=provenance(feature, messages=messages, output=None,
                                                status="licence_refused"))
        plan.slots = kept

    # Stage 3: what leaves.
    if aliases is _UNSET:
        aliases = counterparty_aliases(session)
    sent = aliases.hide_messages(messages) if aliases is not None else messages

    # Stage 4: the daily limit.
    limit = settings.get("daily_calls")
    if _budget_spent(feature, limit):
        return finish(outcome="skipped", reason="budget_spent", status="budget_spent",
                      error_code="ai_daily_call_limit", provider=_primary_label(),
                      provenance=provenance(feature, messages=sent, output=None,
                                            status="budget_spent"))

    # Stage 5: the same input answered before, for this caller (application/ai_cache).
    budget = dict(call or {})
    max_tokens = int(budget.get("max_tokens") or 1600)
    if settings.get("max_tokens"):
        max_tokens = min(max_tokens, settings["max_tokens"])
    temperature = budget.get("temperature")
    ttl = int(settings.get("ttl", plan.item.cache_ttl_seconds))
    keys = _cache_keys(plan, feature, sent, {"max_tokens": max_tokens,
                                              "temperature": temperature},
                       session=session, scope=principal_id) if ttl > 0 else {}
    for slot in plan.slots:
        key = keys.get(slot.name)
        entry = ai_cache.get(key) if key else None
        if entry is None:
            continue
        hit = {
            "status": "success", "error_code": None, "provider": entry.get("provider"),
            "provider_name": slot.name, "model": entry.get("model"), "attempts": 0,
            "fallback": False, "cache": "hit",
        }
        record = provenance(feature, messages=sent, output=entry["text"], status="cache_hit",
                            model_id=entry.get("model"))
        return _answer(entry["text"], aliases, check, finish, record, hit,
                       refused_text=refused_text)

    # Stage 6: providers within one deadline.
    timeout = call_timeout_for(feature)
    if settings.get("timeout"):
        timeout = min(timeout, settings["timeout"])
    _budget_count(feature, limit)
    result, slot, attempts, fell_back = _call_providers(
        plan.slots, sent, max_tokens=max_tokens, temperature=temperature,
        deadline=started + timeout)
    model = slot.model if slot else None
    common = {
        "status": result.status, "error_code": result.error_code,
        "provider": slot.label if slot else None,
        "provider_name": slot.name if slot else None, "model": model, "attempts": attempts,
        "fallback": fell_back, "cache": "miss" if keys else "off",
        "input_tokens": getattr(result, "input_tokens", None),
        "output_tokens": getattr(result, "output_tokens", None),
    }
    raw = result.content if result.status == "success" else None
    record = provenance(feature, messages=sent, output=raw, status=result.status,
                        model_id=model)

    if result.status == "content_refused":
        return finish(outcome="refused", reason="provider_refusal", provenance=record,
                      **common)
    if raw is None:
        # Nothing is kept: a failure, a timeout or a refusal is never served again.
        return finish(outcome="failed", reason=result.error_code or result.status,
                      provenance=record, **common)
    answered = _answer(raw, aliases, check, finish, record, common, refused_text=refused_text)
    key = keys.get(slot.name) if slot is not None else None
    if answered.answered and key and check is not None:
        ai_cache.put(key, {"text": raw, "provider": slot.label, "model": slot.model,
                           "created_at": _now_iso()}, ttl)
    return answered


def _answer(raw: str, aliases: Any, check: Callable[[str], Any] | None,
            finish: Callable[..., AiResult], record: dict[str, Any],
            common: dict[str, Any], *, refused_text: bool = False) -> AiResult:
    """Stage 7: names back, then the feature's check (fresh answers and cache hits alike)."""

    text = aliases.restore(raw) if aliases is not None and raw else raw
    if check is not None:
        ok, name, detail = _verdict(check(text))
        if not ok:
            return finish(outcome="refused", reason=name, detail=detail,
                          text=text if refused_text else None, provenance=record, **common)
    return finish(outcome="answered", text=text, provenance=record, **common)


@functools.lru_cache(maxsize=64)
def _fingerprint(use: str) -> str:
    """The use's prompt fingerprint (prompt source does not change in a running process)."""

    from eurogas_nexus.application.ai_controls import prompt_fingerprint

    return prompt_fingerprint(use)


def _now_iso() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat()


def _cache_keys(plan: _Plan, feature: str, sent: list[dict[str, str]], call: dict[str, Any],
                *, session: Any | None, scope: str | None) -> dict[str, str]:
    """The cache key per provider slot; none without a caller to scope it to."""

    if not scope:
        return {}
    from eurogas_nexus.application import ai_cache
    from eurogas_nexus.application.ai_controls import ai_sharing

    fingerprint = _fingerprint(plan.item.use)
    sharing = ai_sharing(session)
    return {
        slot.name: ai_cache.cache_key(
            feature=feature, prompt_version=plan.item.prompt_version,
            prompt_fingerprint=fingerprint, provider=slot.name, model=slot.model, sent=sent,
            call=call, sharing=sharing, scope=scope)
        for slot in plan.slots
    }

# ------------------------------------------------------------------------- speech to text

#: What a dictation call sends beside the clip, for the use's fingerprint and evaluation
#: record: the endpoint's speech model, a JSON reply, no prompt and no language, so the model
#: detects it (mixed English and Chinese speech), unless the caller names one.
TRANSCRIPTION_REQUEST: dict[str, Any] = {
    "api": "OpenAI-compatible audio transcription, multipart form",
    "fields": ("file", "model", "response_format=json", "language only when named"),
    "prompt": None,
    "reply": "the text heard, placed in the search box for the person to check and send",
}
#: The clip types dictation accepts (what browsers' MediaRecorder writes, and WAV/MP3).
AUDIO_TYPES = frozenset({"audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/wav"})
#: A clip is refused above this size, whatever its length (30 s of speech at the browser's
#: low bitrate is about 120 kB).
MAX_AUDIO_BYTES = 2 * 1024 * 1024
DEFAULT_SPEECH_MAX_SECONDS = 30.0
SPEECH_MAX_SECONDS_ENV = "EUROGAS_NEXUS_AI_SPEECH_MAX_SECONDS"
#: The longest text kept from one clip (30 s of fast speech is well under it).
MAX_TRANSCRIPT_CHARS = 2000


def speech_max_seconds(environ: Mapping[str, str] | None = None) -> float:
    """The longest clip accepted (``EUROGAS_NEXUS_AI_SPEECH_MAX_SECONDS``, 5 to 60 s)."""

    import os

    env = os.environ if environ is None else environ
    try:
        value = float(str(env.get("EUROGAS_NEXUS_AI_SPEECH_MAX_SECONDS") or "").strip())
    except ValueError:
        return DEFAULT_SPEECH_MAX_SECONDS
    return value if 5.0 <= value <= 60.0 else DEFAULT_SPEECH_MAX_SECONDS


def audio_type(content_type: str | None) -> str | None:
    """The clip's base type if dictation accepts it (``audio/webm;codecs=opus`` is webm)."""

    base = str(content_type or "").partition(";")[0].strip().lower()
    aliases = {"audio/x-wav": "audio/wav", "audio/wave": "audio/wav", "audio/mp3": "audio/mpeg",
               "audio/x-m4a": "audio/mp4", "audio/m4a": "audio/mp4"}
    base = aliases.get(base, base)
    return base if base in AUDIO_TYPES else None


def wav_seconds(audio: bytes) -> float | None:
    """The length of a PCM WAV clip from its header, or ``None`` when it does not read."""

    if len(audio) < 44 or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        return None
    byte_rate = int.from_bytes(audio[28:32], "little")
    if byte_rate <= 0:
        return None
    return max(0.0, (len(audio) - 44) / byte_rate)


def _transcription_plan(feature: str, *, session: Any | None,
                        key_loader: Callable[[str], str | None] | None,
                        calls: Mapping[str, Callable[..., Any]] | None = None) -> _Plan:
    """Stages 1-2 for a clip: register, switches, speech endpoints that may receive it."""

    from eurogas_nexus.application.ai_controls import ai_sharing, ai_use_enabled
    from eurogas_nexus.core.config import get_settings
    from eurogas_nexus.domain.ai.register import AI_USES_BY_NAME
    from eurogas_nexus.llm import providers

    item = AI_USES_BY_NAME.get(feature)
    if item is None or not item.calls_model or item.timing != "speech":
        return _Plan(item, Skip("refused", "unregistered_feature", "unregistered_feature"))
    if not get_settings().llm_external_provider_enabled:
        return _Plan(item, Skip("provider_disabled", "LLM_PROVIDER_DISABLED_IN_PROFILE",
                                "provider_disabled"))
    if not ai_use_enabled(feature, session):
        return _Plan(item, Skip("switched_off", "ai_use_switched_off", "switched_off"))
    order = providers.transcription_order()
    if not order:
        return _Plan(item, Skip("not_configured", "speech_not_configured", "not_configured"))
    classes = _payload_classes(item, session)
    # Stage 3 for audio: names cannot be replaced by aliases in a recording, so a clip leaves
    # the firm's network only when the administrator allows counterparty names to be sent.
    names_allowed = bool(ai_sharing(session).get("counterparty_names"))
    settings = feature_settings(feature)
    slots: list[_Slot] = []
    withheld = names_withheld = False
    for name in order:
        if not providers.may_receive(name, classes):
            withheld = True
            continue
        on_premises = providers.provider_on_premises(name)
        if not on_premises and not names_allowed:
            names_withheld = True
            continue
        key = _slot_key(name, key_loader)
        if key is None:
            continue
        dialect = providers.transcription_dialect(name)
        # A dialect that names no model records its own label; a per-use model is not sent.
        chosen = None if dialect.model_label else settings.get("models", {}).get(name)
        call = (calls or {}).get(name) or providers.transcription_call(name)
        slots.append(_Slot(name, providers.provider_label(name),
                           chosen or providers.transcription_model(name), key,
                           _bind_model(call, chosen), on_premises, circuit=f"speech:{name}",
                           dialect=dialect.name))
    if not slots:
        if names_withheld:
            return _Plan(item, Skip("data_not_allowed", "counterparty_names_not_allowed",
                                    "counterparty_names"))
        if withheld:
            return _Plan(item, Skip("data_not_allowed", "provider_data_class", "data_class"))
        return _Plan(item, Skip("credential_missing", "credential_missing", "no_provider"))
    return _Plan(item, None, slots)


def transcription_preflight(feature: str = "voice_dictation", *, session: Any | None = None,
                            key_loader: Callable[[str], str | None] | None = None
                            ) -> Skip | None:
    """Why :func:`transcribe_speech` would skip now, or ``None`` (stages 1-2 only)."""

    return _transcription_plan(feature, session=session, key_loader=key_loader).skip


def dictation_state(*, role_denied: bool = False,
                    key_loader: Callable[[str], str | None] | None = None) -> dict[str, Any]:
    """Whether dictation can be used now, why not, and who would hear it (never raises).

    ``reason``: ``on``, ``role``, or the skip reason of :func:`transcription_preflight`
    (``provider_disabled``, ``switched_off``, ``not_configured``, ``counterparty_names``,
    ``data_class``, ``no_provider``). ``provider``: the label of the first endpoint that would
    be asked, for the privacy line the person reads before speaking. Grants nothing.
    """

    try:
        plan = _transcription_plan("voice_dictation", session=None, key_loader=key_loader)
    except Exception:  # noqa: BLE001 - an incomplete set-up reads as unavailable
        return {"available": False, "reason": "switched_off", "provider": None,
                "max_seconds": speech_max_seconds()}
    reason = plan.skip.reason if plan.skip is not None else ("role" if role_denied else "on")
    first = plan.slots[0] if plan.slots else None
    return {
        "available": reason == "on",
        "reason": reason,
        "provider": first.label if first is not None and reason == "on" else None,
        "on_premises": bool(first.on_premises) if first is not None else False,
        "max_seconds": speech_max_seconds(),
    }


def transcribe_speech(
    feature: str,
    audio: bytes,
    *,
    content_type: str,
    seconds: float | None = None,
    language: str | None = None,
    principal_id: str | None = None,
    correlation_id: str | None = None,
    session: Any | None = None,
    key_loader: Callable[[str], str | None] | None = None,
    calls: Mapping[str, Callable[..., Any]] | None = None,
) -> AiResult:
    """Turn one spoken clip into text for ``feature`` (dictation), through the same stages.

    1. **Register**: the use must be registered with the ``speech`` timing.
    2. **Gate**: the installation switch, the master and per-use switches (dictation is off
       until an administrator switches it on), and at least one endpoint with a speech model
       (:func:`llm.providers.transcription_order`) that may receive the use's data classes
       and has its key. **Licences**: the stage is about licensed market data in a payload;
       a recording of the person's own voice carries none by construction, so it runs with
       no sources and leaves every endpoint in place.
    3. **Minimisation**: audio cannot have names replaced by aliases, so an endpoint off the
       firm's network is used only when the administrator allows counterparty names to be
       sent; otherwise ``skipped`` (``counterparty_names``). The clip's type, size and length
       are checked (``refused`` with ``audio_type``, ``audio_too_large``, ``audio_too_long``).
    4. **Budget**: the use's daily call limit, as for text.
    5. **Cache**: none. A recording is not repeatable input, and nothing of it is kept.
    6. **Providers**: one deadline (the ``speech`` timing, ``EUROGAS_NEXUS_AI_SPEECH_TIMEOUT_
       SECONDS``, or a lower per-use setting), a bounded retry on a transient error, then the
       next endpoint with a speech model; a circuit breaker per endpoint for speech calls.
    7. **Post-check**: none on the words (the person reads and edits them before anything is
       asked); the text is trimmed and capped at :data:`MAX_TRANSCRIPT_CHARS`.
    8. **Recording**: the provenance facts (hash of the audio, hash of the text, never either
       itself) and one ``ai_call_records`` row with the seconds and bytes of audio in place of
       tokens and the cost from a per-minute or per-second price, if one is declared.

    ``seconds``: the clip's length as the browser measured it (a WAV clip's header is read
    instead); the provider's own figure, if it gives one, is what is recorded.
    """

    from eurogas_nexus.application.ai_controls import call_timeout_for, provenance

    started = _clock()
    size = len(audio)
    kind = audio_type(content_type)
    length = wav_seconds(audio) if kind == "audio/wav" else None
    # A WAV clip's length is its header's: the browser's figure is trusted for no other type
    # (and a WAV whose header does not read is refused below).
    if kind != "audio/wav" and seconds is not None and seconds >= 0:
        length = float(seconds)
    sent = {"audio_sha256": _sha256_bytes(audio), "audio_bytes": size,
            "content_type": kind or "unsupported", "language": language or "auto"}

    def finish(**values: Any) -> AiResult:
        values.setdefault("audio_bytes", size)
        values.setdefault("audio_seconds", length)
        result = AiResult(feature=feature,
                          latency_ms=int(round((_clock() - started) * 1000)), **values)
        _store(record_row(result, principal_id=principal_id, correlation_id=correlation_id))
        return result

    plan = _transcription_plan(feature, session=session, key_loader=key_loader, calls=calls)
    if plan.skip is not None:
        if plan.skip.status == "refused":
            return finish(outcome="refused", reason=plan.skip.reason, status="refused",
                          error_code=plan.skip.error_code)
        return finish(outcome="skipped", reason=plan.skip.reason, status=plan.skip.status,
                      error_code=plan.skip.error_code,
                      provenance=provenance(feature, messages=sent, output=None,
                                            status=plan.skip.status))
    refusal = None
    if kind is None:
        refusal = "audio_type"
    elif size == 0:
        refusal = "audio_empty"
    elif kind == "audio/wav" and length is None:
        refusal = "audio_invalid"
    elif size > MAX_AUDIO_BYTES:
        refusal = "audio_too_large"
    elif length is not None and length > speech_max_seconds() + 1.0:
        refusal = "audio_too_long"
    if language is not None and not (len(language) == 2 and language.isascii()
                                     and language.isalpha() and language.islower()):
        refusal = refusal or "language_invalid"
    usable = plan.slots
    if not refusal:
        usable, refusal = _slots_accepting(plan.slots, kind, audio, length)
    if refusal:
        return finish(outcome="refused", reason=refusal, status="refused",
                      error_code=refusal,
                      provenance=provenance(feature, messages=sent, output=None,
                                            status="refused"))
    settings = feature_settings(feature)
    limit = settings.get("daily_calls")
    if _budget_spent(feature, limit):
        return finish(outcome="skipped", reason="budget_spent", status="budget_spent",
                      error_code="ai_daily_call_limit", provider=plan.slots[0].label,
                      provenance=provenance(feature, messages=sent, output=None,
                                            status="budget_spent"))
    timeout = call_timeout_for(feature)
    if settings.get("timeout"):
        timeout = min(timeout, settings["timeout"])
    _budget_count(feature, limit)

    def request(budget: float) -> dict[str, Any]:
        return {"audio": audio, "content_type": kind, "language": language,
                "timeout_seconds": budget}

    result, slot, attempts, fell_back = _attempts(usable, request,
                                                  deadline=started + timeout)
    reported = getattr(result, "seconds", None)
    common = {
        "status": result.status, "error_code": result.error_code,
        "provider": slot.label if slot else None,
        "provider_name": slot.name if slot else None,
        "model": slot.model if slot else None, "attempts": attempts, "fallback": fell_back,
        "input_tokens": getattr(result, "input_tokens", None),
        "output_tokens": getattr(result, "output_tokens", None),
        "audio_seconds": reported if reported is not None else length,
        "language": getattr(result, "language", None),
    }
    raw = result.content if result.status == "success" else None
    text = None if raw is None else " ".join(str(raw).split())[:MAX_TRANSCRIPT_CHARS]
    record = provenance(feature, messages=sent, output=text, status=result.status,
                        model_id=common["model"])
    if result.status == "content_refused":
        return finish(outcome="refused", reason="provider_refusal", provenance=record, **common)
    if text is None:
        return finish(outcome="failed", reason=result.error_code or result.status,
                      provenance=record, **common)
    return finish(outcome="answered", text=text, provenance=record, **common)


def _slots_accepting(slots: list[_Slot], kind: str | None, audio: bytes,
                     length: float | None) -> tuple[list[_Slot], str | None]:
    """The speech slots whose dialect can take this clip, before any connection is opened.

    A clip in a format, size or length one endpoint's dialect does not take is a capability
    mismatch, not a provider refusal: the loop goes on to the next endpoint that takes it. If
    none does, the reason says which limit stopped the last one.
    """

    from eurogas_nexus.llm.provider import SPEECH_DIALECTS, dialect_accepts

    usable: list[_Slot] = []
    reason = "audio_format_unsupported"
    for slot in slots:
        dialect = SPEECH_DIALECTS[slot.dialect or "openai"]
        if not dialect_accepts(dialect, kind or "", audio):
            reason = "audio_format_unsupported"
        elif dialect.max_bytes is not None and len(audio) > dialect.max_bytes:
            reason = "audio_too_large"
        elif (dialect.max_seconds is not None and length is not None
              and length > dialect.max_seconds + 1.0):
            reason = "audio_too_long"
        else:
            usable.append(slot)
    return (usable, None) if usable else ([], reason)


def _sha256_bytes(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


__all__ = [
    "AUDIO_TYPES",
    "AiResult",
    "CIRCUIT",
    "MAX_AUDIO_BYTES",
    "TRANSCRIPTION_REQUEST",
    "audio_price_for",
    "audio_type",
    "dictation_state",
    "speech_max_seconds",
    "transcribe_speech",
    "transcription_preflight",
    "FEATURE_SETTINGS_ENV",
    "PRICES_ENV",
    "call_cost",
    "price_for",
    "record_row",
    "Skip",
    "ask_model",
    "feature_settings",
    "preflight",
    "provider_places",
    "provider_status",
    "second_provider_ready",
    "transient",
]
