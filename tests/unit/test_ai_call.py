"""The one AI call path (``application/ai_call.ask_model``) with fake providers, offline."""

from __future__ import annotations

import pytest

from eurogas_nexus.application import ai_call, ai_controls
from eurogas_nexus.application.ai_call import CIRCUIT, ask_model, preflight, transient
from eurogas_nexus.core.config import get_settings
from eurogas_nexus.core.shared_cache import MemoryCache, use_cache
from eurogas_nexus.llm.deepseek import ModelCallResult

MESSAGES = [
    {"role": "system", "content": "Rules."},
    {"role": "user", "content": "TTF 31.20 EUR/MWh, Norwegian outage at Troll."},
]


@pytest.fixture(autouse=True)
def _installation(monkeypatch):
    monkeypatch.setenv("EUROGAS_NEXUS_ENV", "development")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED", "true")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_BASE_URL", "https://models.example.test/v1")
    for name in ("EUROGAS_NEXUS_AI_PROVIDER_ORDER", "EUROGAS_NEXUS_AI_PROVIDER_DATA",
                 "EUROGAS_NEXUS_AI_FEATURE_SETTINGS", "RUNTIME_STORE_DATABASE_URL",
                 "EUROGAS_NEXUS_RUNTIME_DATABASE_URL", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(ai_call, "_sleep", lambda _seconds: None)
    get_settings.cache_clear()
    CIRCUIT.reset()
    use_cache(MemoryCache())
    yield
    use_cache(None)
    CIRCUIT.reset()
    get_settings.cache_clear()


class Fake:
    """A provider adapter that answers from a script and records every request."""

    def __init__(self, *replies: ModelCallResult):
        self.replies = list(replies)
        self.requests: list[dict] = []

    def __call__(self, **kwargs):
        self.requests.append(kwargs)
        if len(self.replies) > 1:
            return self.replies.pop(0)
        return self.replies[0]


OK = ModelCallResult(status="success", content="TTF rose on the Troll outage.",
                     input_tokens=120, output_tokens=12)


def _ask(fake, **kwargs):
    kwargs.setdefault("key_loader", lambda _provider: "test-key")
    kwargs.setdefault("aliases", None)
    kwargs.setdefault("check", lambda text: None)
    return ask_model("explain", MESSAGES, call={"max_tokens": 300, "temperature": 0.1},
                     calls={"primary": fake}, **kwargs)


def test_an_answer_carries_text_provider_usage_and_provenance():
    fake = Fake(OK)
    result = _ask(fake, check=lambda text: None)
    assert result.outcome == "answered" and result.text == OK.content
    assert (result.provider_name, result.attempts, result.fallback) == ("primary", 1,
                                                                        False)
    assert (result.input_tokens, result.output_tokens) == (120, 12)
    assert result.provenance["use"] == "explain" and result.provenance["status"] == "success"
    assert fake.requests[0]["max_tokens"] == 300 and fake.requests[0]["temperature"] == 0.1
    # The whole call has the use's hard time limit (interactive: 3 s by default).
    assert fake.requests[0]["timeout_seconds"] <= 3.0


def test_an_unregistered_feature_is_refused_before_anything_else():
    fake = Fake(OK)
    result = ask_model("free_text", MESSAGES, calls={"primary": fake},
                       key_loader=lambda _p: "k", aliases=None)
    assert (result.outcome, result.reason) == ("refused", "unregistered_feature")
    assert fake.requests == []


def test_the_installation_switch_and_the_use_switch_skip_without_a_request(monkeypatch):
    fake = Fake(OK)
    monkeypatch.setattr(ai_controls, "ai_use_enabled", lambda use, session=None: False)
    result = _ask(fake)
    assert (result.outcome, result.status) == ("skipped", "switched_off")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED", "false")
    get_settings.cache_clear()
    result = _ask(fake)
    assert (result.outcome, result.status) == ("skipped", "provider_disabled")
    assert fake.requests == []


def test_no_key_skips_and_preflight_says_so_first():
    fake = Fake(OK)
    assert preflight("explain", key_loader=lambda _p: None).status == "credential_missing"
    result = _ask(fake, key_loader=lambda _p: None)
    assert (result.outcome, result.status) == ("skipped", "credential_missing")
    assert fake.requests == []
    assert preflight("explain", key_loader=lambda _p: "k") is None


def test_the_controls_run_in_order(monkeypatch):
    seen: list[str] = []
    real_settings = get_settings()

    def settings():
        seen.append("installation_switch")
        return real_settings

    def enabled(use, session=None):
        seen.append("use_switch")
        return True

    def aliases(session=None):
        seen.append("minimise")
        return None

    def spent(feature, limit):
        seen.append("budget")
        return False

    def provider(**kwargs):
        seen.append("provider")
        return OK

    monkeypatch.setattr("eurogas_nexus.core.config.get_settings", settings)
    monkeypatch.setattr(ai_controls, "ai_use_enabled", enabled)
    monkeypatch.setattr(ai_controls, "counterparty_aliases", aliases)
    monkeypatch.setattr(ai_call, "_budget_spent", spent)
    result = ask_model("explain", MESSAGES, calls={"primary": provider},
                       key_loader=lambda _p: "k",
                       check=lambda text: seen.append("check"))
    assert result.answered
    assert seen == ["installation_switch", "use_switch", "minimise", "budget", "provider",
                    "check"]


def test_names_are_hidden_on_the_way_out_and_restored_before_the_check():
    from eurogas_nexus.application.ai_payloads import CounterpartyAliases

    fake = Fake(ModelCallResult(status="success", content="Counterparty A is on watch."))
    checked: list[str] = []
    result = ask_model(
        "explain",
        [{"role": "user", "content": "Northwind Gas Trading is at 85% of its line."}],
        calls={"primary": fake}, key_loader=lambda _p: "k",
        aliases=CounterpartyAliases(("Northwind Gas Trading",)),
        check=lambda text: checked.append(text),
    )
    assert "Northwind" not in fake.requests[0]["messages"][0]["content"]
    assert checked == ["Northwind Gas Trading is on watch."]
    assert result.text == "Northwind Gas Trading is on watch."


def test_a_text_the_check_refuses_is_refused_with_the_check_and_never_retried():
    fake = Fake(OK)

    class Verdict:
        ok, check, detail = False, "number", "number not in the evidence: 99"

    result = _ask(fake, check=lambda text: Verdict())
    assert (result.outcome, result.reason, result.text) == ("refused", "number", None)
    assert result.status == "success" and len(fake.requests) == 1


def test_a_content_refusal_by_the_provider_is_never_retried():
    fake = Fake(ModelCallResult(status="content_refused", error_code="stop_reason_refusal"))
    result = _ask(fake)
    assert (result.outcome, result.reason) == ("refused", "provider_refusal")
    assert len(fake.requests) == 1


def test_a_transient_error_is_retried_once_then_answered():
    fake = Fake(ModelCallResult(status="provider_http_error", error_code="http_503"), OK)
    result = _ask(fake)
    assert result.answered and result.attempts == 2 and len(fake.requests) == 2


def test_an_error_that_is_not_transient_fails_at_once():
    fake = Fake(ModelCallResult(status="provider_http_error", error_code="http_400"))
    result = _ask(fake)
    assert (result.outcome, result.reason, result.attempts) == ("failed", "http_400", 1)


@pytest.mark.parametrize(("status", "code", "expected"), [
    ("timeout", "ai_deadline_exceeded", True),
    ("provider_http_error", "http_429", True),
    ("provider_http_error", "http_529", True),
    ("provider_http_error", "http_401", False),
    ("provider_call_failed", "ConnectError", True),
    ("provider_call_failed", "KeyError", False),
    ("content_refused", "stop_reason_refusal", False),
    ("truncated", "stop_reason_max_tokens", False),
    ("credential_missing", "credential_missing", False),
])
def test_what_counts_as_transient(status, code, expected):
    assert transient(ModelCallResult(status=status, error_code=code)) is expected


def test_the_circuit_opens_after_repeated_failures_and_skips_the_provider():
    down = Fake(ModelCallResult(status="provider_http_error", error_code="http_503"))
    for _ in range(3):
        _ask(down)
    assert CIRCUIT.is_open("primary")
    before = len(down.requests)
    result = _ask(down)
    assert len(down.requests) == before
    assert (result.outcome, result.status) == ("failed", "circuit_open")


def test_the_daily_budget_is_spent_and_then_skips(monkeypatch):
    monkeypatch.setenv("EUROGAS_NEXUS_AI_FEATURE_SETTINGS", "explain.daily_calls=1")
    fake = Fake(OK)
    assert _ask(fake).answered
    second = _ask(fake)
    assert (second.outcome, second.reason) == ("skipped", "budget_spent")
    assert len(fake.requests) == 1


def test_feature_settings_may_only_lower_tokens_and_time(monkeypatch):
    monkeypatch.setenv("EUROGAS_NEXUS_AI_FEATURE_SETTINGS",
                       "explain.max_tokens=100;explain.timeout=1.5;answer.max_tokens=5")
    fake = Fake(OK)
    _ask(fake)
    assert fake.requests[0]["max_tokens"] == 100
    assert fake.requests[0]["timeout_seconds"] <= 1.5
    monkeypatch.setenv("EUROGAS_NEXUS_AI_FEATURE_SETTINGS", "explain.max_tokens=99999")
    _ask(fake)
    assert fake.requests[1]["max_tokens"] == 300


def test_the_deadline_bounds_every_attempt(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(ai_call, "_clock", lambda: now[0])

    def slow(**kwargs):
        now[0] += kwargs["timeout_seconds"]
        return ModelCallResult(status="timeout", error_code="ai_deadline_exceeded")

    result = ask_model("explain", MESSAGES, calls={"primary": slow},
                       key_loader=lambda _p: "k", aliases=None)
    assert result.outcome == "failed" and result.status == "timeout"
    assert now[0] - 100.0 <= 3.0 + 1e-9


# ------------------------------------------------------------------ licence stage (review)


def test_licensed_closes_never_go_to_a_hosted_provider_without_a_licence_that_allows_it():
    fake = Fake(OK)
    result = _ask(fake, sources={"EEX"})
    assert (result.outcome, result.reason, result.status) == ("refused", "licence:EEX",
                                                              "licence_refused")
    assert fake.requests == []


def test_a_vendor_named_in_the_text_is_checked_even_when_not_declared():
    fake = Fake(OK)
    result = ask_model("explain", [{"role": "user", "content": "TTF close 31.2 (Trayport)."}],
                       calls={"primary": fake}, key_loader=lambda _p: "k",
                       aliases=None)
    assert (result.outcome, result.reason) == ("refused", "licence:Trayport")
    assert fake.requests == []


def test_an_unknown_source_is_refused_for_a_hosted_provider():
    fake = Fake(OK)
    assert _ask(fake, sources={"SomeVendorFeed"}).reason == "licence:SomeVendorFeed"
    assert fake.requests == []


def test_public_and_simulated_sources_may_go():
    fake = Fake(OK)
    assert _ask(fake, sources={"ENTSOG", "GIE", "EEX_Sim", "Simulated price"}).answered


def test_a_licence_that_allows_redistribution_lets_the_data_go(monkeypatch):
    from eurogas_nexus.application import ai_licence

    monkeypatch.setattr(ai_licence, "redistributable",
                        lambda families, today=None: frozenset({"EEX"}) & set(families))
    fake = Fake(OK)
    assert _ask(fake, sources={"EEX"}).answered
    assert _ask(fake, sources={"EEX", "ICIS"}).reason == "licence:ICIS"


def test_a_model_on_the_firms_own_network_may_receive_licensed_data(monkeypatch):
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_BASE_URL", "http://10.20.0.5:8000/v1")
    fake = Fake(OK)
    assert _ask(fake, sources={"EEX", "Trayport"}).answered


def test_ask_withholds_closes_no_provider_may_receive(monkeypatch):
    from eurogas_nexus.application.ai_licence import withheld

    assert withheld({"EEX", "ENTSOG", "EEX_Sim"}) == {"EEX"}
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_BASE_URL", "http://10.20.0.5:8000/v1")
    assert withheld({"EEX"}) == set()


def test_the_governed_model_passes_declared_sources_to_the_licence_stage(monkeypatch):
    seen = {}

    def fake_ask(use, messages, **kwargs):
        seen.update(kwargs)
        return ai_call.AiResult(feature=use, outcome="answered", text="ok")

    monkeypatch.setattr(ai_call, "ask_model", fake_ask)
    monkeypatch.setattr(ai_controls, "counterparty_aliases", lambda session=None: None)
    model = ai_controls.governed_model("answer", budget={"max_tokens": 10})
    model.declare_sources({"EEX"})
    assert model(MESSAGES) == "ok"
    assert seen["sources"] == {"EEX"}


# ------------------------------------------------------------------- the call record


@pytest.fixture
def rows(monkeypatch):
    held: list[dict] = []
    monkeypatch.setattr(ai_call, "_store", held.append)
    return held


def test_every_outcome_writes_one_record(rows, monkeypatch):
    _ask(Fake(OK))
    _ask(Fake(OK), key_loader=lambda _p: None)
    _ask(Fake(OK), check=lambda text: "advice")
    _ask(Fake(ModelCallResult(status="provider_http_error", error_code="http_400")))
    ask_model("free_text", MESSAGES)
    assert [row["outcome"] for row in rows] == ["answered", "skipped", "refused", "failed",
                                               "refused"]
    first = rows[0]
    assert (first["feature"], first["provider"], first["attempts"]) == ("explain",
                                                                       "CONFIGURED", 1)
    assert (first["input_tokens"], first["output_tokens"]) == (120, 12)
    assert first["prompt_version"] == "explain-2026.11.24"
    assert rows[2]["reason"] == "advice"
    assert all("content" not in row and "text" not in row for row in rows)


def test_cost_comes_from_the_declared_price_table_and_is_never_guessed(rows, monkeypatch):
    from decimal import Decimal

    _ask(Fake(OK), principal_id="trader-1", correlation_id="req-1")
    assert (rows[0]["cost"], rows[0]["cost_currency"]) == (None, None)
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PRICES",
                       "primary:deepseek-v4-flash=0.27/1.10;"
                       "fallback:other-model-id=0.10/0.50 USD")
    _ask(Fake(OK))
    assert rows[1]["cost"] == Decimal("0.000046")  # 120 * 0.27 + 12 * 1.10, per million
    assert rows[1]["cost_currency"] == "USD"
    assert (rows[0]["principal_id"], rows[0]["correlation_id"]) == ("trader-1", "req-1")


# ------------------------------------------------- second endpoint (fallback), same adapter


@pytest.fixture
def two_providers(monkeypatch):
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PROVIDER_ORDER", "primary,fallback")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_FALLBACK_BASE_URL", "https://fallback.example.test/v1")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_FALLBACK_MODEL", "fallback-model-id")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_FALLBACK_PROVIDER_NAME", "fallbackco")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_FALLBACK_API_KEY", "test-only-key")
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PROVIDER_DATA", "fallback=market,book")


def _ask_two(primary, second, **kwargs):
    kwargs.setdefault("key_loader", lambda _provider: "test-key")
    kwargs.setdefault("aliases", None)
    return ask_model("explain", MESSAGES, call={"max_tokens": 300},
                     calls={"primary": primary, "fallback": second}, **kwargs)


def test_a_transient_failure_falls_back_with_the_same_payload(two_providers):
    down = Fake(ModelCallResult(status="provider_http_error", error_code="http_503"))
    second = Fake(OK)
    result = _ask_two(down, second)
    assert result.answered and result.fallback
    assert (result.provider, result.provider_name, result.model) == (
        "FALLBACKCO", "fallback", "fallback-model-id")
    assert len(down.requests) == 2  # the first call and one retry
    assert second.requests[0]["messages"] == down.requests[0]["messages"]
    assert second.requests[0]["api_key"] == "test-only-key"


@pytest.mark.parametrize("reply", [
    ModelCallResult(status="content_refused", error_code="stop_reason_refusal"),
    ModelCallResult(status="provider_http_error", error_code="http_400"),
    ModelCallResult(status="truncated", error_code="stop_reason_max_tokens"),
])
def test_a_refusal_or_a_bad_request_never_falls_back(two_providers, reply):
    second = Fake(OK)
    result = _ask_two(Fake(reply), second)
    assert not result.answered and second.requests == []


def test_a_text_the_check_refuses_is_not_sent_elsewhere(two_providers):
    second = Fake(OK)
    result = _ask_two(Fake(OK), second, check=lambda text: "advice")
    assert (result.outcome, result.reason) == ("refused", "advice")
    assert second.requests == []


def test_an_open_circuit_goes_straight_to_the_next_provider(two_providers):
    down = Fake(ModelCallResult(status="timeout", error_code="ai_deadline_exceeded"))
    for _ in range(3):
        _ask_two(down, Fake(OK))
    assert CIRCUIT.is_open("primary")
    calls_before = len(down.requests)
    result = _ask_two(down, Fake(OK))
    assert result.answered and result.provider_name == "fallback"
    assert len(down.requests) == calls_before


def test_the_fallback_receives_nothing_until_its_data_is_named(monkeypatch, two_providers):
    monkeypatch.delenv("EUROGAS_NEXUS_AI_PROVIDER_DATA")
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PROVIDER_ORDER", "fallback")
    second = Fake(OK)

    def ask():
        return ask_model("explain", MESSAGES, calls={"fallback": second},
                         key_loader=lambda _p: None, aliases=None)

    result = ask()
    assert (result.outcome, result.status) == ("skipped", "data_not_allowed")
    assert second.requests == []
    # A data class it is not given keeps a use away from it too.
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PROVIDER_DATA", "fallback=public")
    assert ask().status == "data_not_allowed"
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PROVIDER_DATA", "fallback=market,book")
    assert ask().answered


def test_each_provider_runs_the_model_the_feature_settings_name_for_it(monkeypatch, two_providers):
    monkeypatch.setenv("EUROGAS_NEXUS_AI_FEATURE_SETTINGS",
                       "explain.model.primary=model-one;explain.model.fallback=model-two")
    down = Fake(ModelCallResult(status="provider_http_error", error_code="http_503"))
    second = Fake(OK)
    result = _ask_two(down, second)
    assert down.requests[0]["model"] == "model-one"
    assert second.requests[0]["model"] == "model-two"
    assert result.model == "model-two"
    # Without a per-use choice each endpoint runs its own configured model.
    monkeypatch.delenv("EUROGAS_NEXUS_AI_FEATURE_SETTINGS")
    CIRCUIT.reset()
    other = Fake(OK)
    assert _ask_two(Fake(ModelCallResult(status="provider_http_error", error_code="http_503")),
                    other).model == "fallback-model-id"
    assert "model" not in other.requests[0]


def test_a_private_fallback_needs_no_key_and_a_hosted_one_without_it_is_unavailable(
        monkeypatch, two_providers):
    monkeypatch.delenv("EUROGAS_NEXUS_LLM_FALLBACK_API_KEY")
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PROVIDER_ORDER", "fallback")
    second = Fake(OK)
    result = ask_model("explain", MESSAGES, calls={"fallback": second},
                       key_loader=lambda _p: None, aliases=None)
    assert (result.outcome, result.status) == ("skipped", "credential_missing")
    assert second.requests == []
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_FALLBACK_BASE_URL", "http://10.20.0.6:8000/v1")
    result = ask_model("explain", MESSAGES, calls={"fallback": second},
                       key_loader=lambda _p: None, aliases=None)
    assert result.answered and second.requests[0]["api_key"] == ""


def test_an_unsafe_or_incomplete_fallback_endpoint_is_unavailable_not_an_error(
        monkeypatch, two_providers):
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_FALLBACK_BASE_URL", "http://hosted.example.test/v1")
    assert _ask_two(Fake(OK), Fake(OK)).provider_name == "primary"
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_FALLBACK_BASE_URL", "https://fallback.example.test/v1")
    monkeypatch.delenv("EUROGAS_NEXUS_LLM_FALLBACK_MODEL")
    down = Fake(ModelCallResult(status="provider_http_error", error_code="http_503"))
    second = Fake(OK)
    assert not _ask_two(down, second).answered and second.requests == []


def test_a_provider_name_not_in_the_endpoint_table_is_ignored(monkeypatch):
    from eurogas_nexus.llm import providers

    monkeypatch.setenv("EUROGAS_NEXUS_AI_PROVIDER_ORDER", "primary,somevendor,fallback,primary")
    assert providers.provider_order() == ("primary", "fallback")


def test_the_runtime_works_with_zero_one_or_two_providers(monkeypatch, two_providers):
    assert _ask_two(Fake(OK), Fake(OK)).answered
    monkeypatch.delenv("EUROGAS_NEXUS_LLM_FALLBACK_BASE_URL")
    assert _ask_two(Fake(OK), Fake(OK)).provider_name == "primary"
    result = _ask_two(Fake(OK), Fake(OK), key_loader=lambda _p: None)
    assert (result.outcome, result.status) == ("skipped", "credential_missing")


def test_licensed_data_still_goes_only_where_its_licence_allows(two_providers, monkeypatch):
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_BASE_URL", "http://10.20.0.5:8000/v1")
    on_premises = Fake(ModelCallResult(status="timeout", error_code="ai_deadline_exceeded"))
    hosted = Fake(OK)
    result = _ask_two(on_premises, hosted, sources={"EEX"})
    # The firm's own model may take EEX closes; the hosted one may not, so no fallback.
    assert not result.answered and hosted.requests == []


# ------------------------------------------------------------------------------ cache


def test_the_same_input_for_the_same_caller_is_served_once(monkeypatch):
    fake = Fake(OK)
    first = _ask(fake, principal_id="trader-1")
    second = _ask(fake, principal_id="trader-1", check=lambda text: None)
    assert (first.cache, second.cache) == ("miss", "hit")
    assert second.text == first.text and len(fake.requests) == 1
    assert second.attempts == 0 and second.input_tokens is None
    assert second.provenance["status"] == "cache_hit"


def test_a_hit_is_recorded_with_zero_cost(rows):
    fake = Fake(OK)
    _ask(fake, principal_id="trader-1")
    _ask(fake, principal_id="trader-1")
    assert [row["cache"] for row in rows] == ["miss", "hit"]
    assert rows[1]["cost"] == 0 and rows[1]["input_tokens"] is None


def test_a_hit_is_only_served_to_the_caller_whose_facts_built_it():
    fake = Fake(OK)
    _ask(fake, principal_id="trader-1")
    other = _ask(fake, principal_id="trader-2")
    assert other.cache == "miss" and len(fake.requests) == 2
    # No caller, no cache.
    _ask(fake)
    _ask(fake)
    assert len(fake.requests) == 4


def test_the_gates_run_before_a_hit_is_served(monkeypatch):
    fake = Fake(OK)
    _ask(fake, principal_id="trader-1")
    monkeypatch.setattr(ai_controls, "ai_use_enabled", lambda use, session=None: False)
    assert _ask(fake, principal_id="trader-1").outcome == "skipped"
    monkeypatch.undo()


def test_the_check_runs_on_a_hit():
    fake = Fake(OK)
    _ask(fake, principal_id="trader-1")
    result = _ask(fake, principal_id="trader-1", check=lambda text: "number")
    assert (result.outcome, result.cache, result.reason) == ("refused", "hit", "number")


@pytest.mark.parametrize("change", ["facts", "model", "sharing", "controls", "prompt"])
def test_the_key_changes_with_what_shaped_the_text(monkeypatch, change):
    from eurogas_nexus.application import ai_cache

    fake = Fake(OK)
    _ask(fake, principal_id="trader-1")
    messages = MESSAGES
    if change == "facts":
        messages = [MESSAGES[0], {"role": "user", "content": "TTF 31.25 EUR/MWh."}]
    elif change == "model":
        monkeypatch.setenv("EUROGAS_NEXUS_AI_FEATURE_SETTINGS",
                           "explain.model.primary=other-model")
    elif change == "sharing":
        monkeypatch.setattr(ai_controls, "ai_sharing",
                            lambda session=None: {"counterparty_names": True, "deal_level": True})
    elif change == "controls":
        monkeypatch.setattr(ai_cache, "CONTROLS_VERSION", "next")
    elif change == "prompt":
        monkeypatch.setattr(ai_call, "_fingerprint", lambda use: "changed")
    result = ask_model("explain", messages, call={"max_tokens": 300, "temperature": 0.1},
                       calls={"primary": fake}, key_loader=lambda _p: "k",
                       aliases=None, principal_id="trader-1", check=lambda text: None)
    assert result.cache == "miss" and len(fake.requests) == 2


def test_failures_are_never_kept():
    down = Fake(ModelCallResult(status="provider_http_error", error_code="http_400"))
    _ask(down, principal_id="trader-1")
    result = _ask(Fake(OK), principal_id="trader-1")
    assert result.cache == "miss"


def test_a_use_with_no_time_to_live_is_never_cached():
    fake = Fake(OK)
    for _ in range(2):
        ask_model("contract_terms_draft", MESSAGES, calls={"primary": fake},
                  key_loader=lambda _p: "k", aliases=None, principal_id="trader-1",
                  check=lambda text: None)
    assert len(fake.requests) == 2


def test_the_local_cache_is_bounded(monkeypatch):
    from eurogas_nexus.application import ai_cache

    monkeypatch.setattr(ai_cache, "LOCAL_MAX_ENTRIES", 3)
    for index in range(5):
        ai_cache.put(f"k{index}", {"text": "t"}, 60)
    assert ai_cache.get("k0") is None and ai_cache.get("k4") is not None


def test_a_call_without_a_check_is_never_kept():
    fake = Fake(OK)
    for _ in range(2):
        ask_model("explain", MESSAGES, calls={"primary": fake},
                  key_loader=lambda _p: "k", aliases=None, principal_id="trader-1")
    assert len(fake.requests) == 2


def test_a_refused_text_is_not_kept_and_the_governed_model_still_gets_it():
    fake = Fake(OK)
    first = _ask(fake, principal_id="trader-1", check=lambda text: "number")
    assert first.text is None
    again = _ask(fake, principal_id="trader-1", check=lambda text: "number",
                 refused_text=True)
    assert again.cache == "miss" and again.text == OK.content and len(fake.requests) == 2
