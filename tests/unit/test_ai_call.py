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
    return ask_model("explain", MESSAGES, call={"max_tokens": 300, "temperature": 0.1},
                     calls={"openai_compatible": fake}, **kwargs)


def test_an_answer_carries_text_provider_usage_and_provenance():
    fake = Fake(OK)
    result = _ask(fake, check=lambda text: None)
    assert result.outcome == "answered" and result.text == OK.content
    assert (result.provider_name, result.attempts, result.fallback) == ("openai_compatible", 1,
                                                                        False)
    assert (result.input_tokens, result.output_tokens) == (120, 12)
    assert result.provenance["use"] == "explain" and result.provenance["status"] == "success"
    assert fake.requests[0]["max_tokens"] == 300 and fake.requests[0]["temperature"] == 0.1
    # The whole call has the use's hard time limit (interactive: 3 s by default).
    assert fake.requests[0]["timeout_seconds"] <= 3.0


def test_an_unregistered_feature_is_refused_before_anything_else():
    fake = Fake(OK)
    result = ask_model("free_text", MESSAGES, calls={"openai_compatible": fake},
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
    result = ask_model("explain", MESSAGES, calls={"openai_compatible": provider},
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
        calls={"openai_compatible": fake}, key_loader=lambda _p: "k",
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
    assert CIRCUIT.is_open("openai_compatible")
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

    result = ask_model("explain", MESSAGES, calls={"openai_compatible": slow},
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
                       calls={"openai_compatible": fake}, key_loader=lambda _p: "k",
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
                       "openai_compatible:deepseek-v4-flash=0.27/1.10;"
                       "anthropic:claude-haiku-5-5=0.10/0.50 USD")
    _ask(Fake(OK))
    assert rows[1]["cost"] == Decimal("0.000046")  # 120 * 0.27 + 12 * 1.10, per million
    assert rows[1]["cost_currency"] == "USD"
    assert (rows[0]["principal_id"], rows[0]["correlation_id"]) == ("trader-1", "req-1")
