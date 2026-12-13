"""Defensive security regression tests for the OWASP ASVS 5.0 / API Top 10 audit fixes.

Covers:
- H1: SSRF / unvalidated redirects in ``news_ingest.http_fetch`` and origin checks in
  ``publication_watch._check_document``.
- H3: Anonymous & consented-source entitlement + GOV-1 export-metering gaps in
  ``market_reads`` and ``publication_watch``.
- M1: ``Content-Disposition`` filename sanitization in ``csv_export`` and ``contract_id`` query
  validation in ``contracts``.
- M2: Desktop OIDC ``redirect_uri`` loopback restriction in ``enterprise_auth`` / ``auth`` API.
- L1: Malformed / negative ``Content-Length`` handling in ``POST /api/contracts/intake``.
"""

from __future__ import annotations

import io
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.api.csv_export import csv_response, file_response, report_response
from eurogas_nexus.application.news_ingest import FetchResult, http_fetch
from eurogas_nexus.application.projections.market_reads import (
    filter_entitled_opportunities,
    filter_entitled_rows,
    row_allowed,
)
from eurogas_nexus.application.publication_watch import (
    calendar_items,
    check_publication,
    source_status,
)
from eurogas_nexus.core.config import Settings
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import MarketQuoteRecord
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)
from eurogas_nexus.domain.publications.registry import watched_publication
from eurogas_nexus.governance.entitlement import ExportDecision
from eurogas_nexus.governance.usage import metering
from eurogas_nexus.security.identity import (
    ANONYMOUS_IDENTITY_SOURCE,
    AuthenticatedPrincipal,
    legacy_public_token_principal,
)
from tests.fixtures import consented_seed as seed
from tests.fixtures.news_seed import store
from tests.fixtures.publication_seed import PublicationFetcher

PUBLIC_TOKEN = "test-public-api-token"


# --------------------------------------------------------------------------- H1: SSRF & redirects


class _FakeHttpResponse:
    def __init__(self, status: int, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self._body = body
        self.headers = headers or {}

    def read(self, n: int = -1) -> bytes:
        return self._body[:n] if n >= 0 else self._body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def test_h1_http_fetch_rejects_non_https_userinfo_and_private_ips(monkeypatch) -> None:
    called: list[str] = []

    def fail_build_opener(*_handlers):
        class _Opener:
            def open(self, req, timeout=0):
                called.append(req.full_url)
                return _FakeHttpResponse(200, b"ok")

        return _Opener()

    monkeypatch.setattr(urllib.request, "build_opener", fail_build_opener)

    for url, expected_error in (
        ("http://example.com/feed.xml", "https only"),
        ("https://user:pass@example.com/feed.xml", "userinfo not allowed"),
        ("https://127.0.0.1/admin", "private ip not allowed"),
        ("https://169.254.169.254/latest/meta-data/", "private ip not allowed"),
        ("https://10.0.0.1/internal", "private ip not allowed"),
        ("https://[::1]/local", "private ip not allowed"),
        ("https://localhost/local", "private host not allowed"),
    ):
        res = http_fetch(url, {})
        assert res == FetchResult(0, b"", {"error": expected_error})
    assert called == []


def test_h1_http_fetch_validates_every_redirect_hop_and_blocks_downgrade_or_ssrf(
    monkeypatch,
) -> None:
    seen_handlers: list[type] = []

    def _redirect_response(url: str, location: str) -> urllib.error.HTTPError:
        return urllib.error.HTTPError(
            url, 302, "Found", {"Location": location}, fp=io.BytesIO(b"")
        )

    def make_opener(responses: list[object]):
        def _build_opener(*handlers):
            seen_handlers.extend(type(h) for h in handlers)

            class _Opener:
                def open(self, req, timeout=0):
                    nxt = responses.pop(0)
                    if isinstance(nxt, Exception):
                        raise nxt
                    return nxt

            return _Opener()

        return _build_opener

    # 1. Downgrade redirect to http:// is rejected without opening the second hop.
    monkeypatch.setattr(
        urllib.request,
        "build_opener",
        make_opener([_redirect_response("https://a.example/start", "http://a.example/plain")]),
    )
    downgrade = http_fetch("https://a.example/start", {})
    assert downgrade == FetchResult(0, b"", {"error": "https only"})
    assert urllib.request.ProxyHandler in seen_handlers

    # 2. Redirect to cloud metadata IP is rejected before connecting.
    monkeypatch.setattr(
        urllib.request,
        "build_opener",
        make_opener(
            [_redirect_response("https://a.example/start", "https://169.254.169.254/latest")]
        ),
    )
    ssrf = http_fetch("https://a.example/start", {})
    assert ssrf == FetchResult(0, b"", {"error": "private ip not allowed"})

    # 3. Redirect chains past 5 hops are capped.
    hops = [
        _redirect_response(f"https://a.example/{i}", f"https://a.example/{i + 1}")
        for i in range(6)
    ]
    monkeypatch.setattr(urllib.request, "build_opener", make_opener(hops))
    too_many = http_fetch("https://a.example/0", {})
    assert too_many.status == 0 and too_many.headers["error"] == "too many redirects"

    # 4. Valid HTTPS redirect succeeds while respecting max_bytes.
    monkeypatch.setattr(
        urllib.request,
        "build_opener",
        make_opener(
            [
                _redirect_response("https://a.example/0", "/1"),
                _FakeHttpResponse(200, b"hello", {"Content-Type": "text/plain"}),
            ]
        ),
    )
    ok = http_fetch("https://a.example/0", {}, max_bytes=10)
    assert ok.status == 200 and ok.body == b"hello"


def test_h1_check_document_rejects_cross_origin_or_userinfo_located_url(tmp_path) -> None:
    _url, engine = store(tmp_path, "doc_origin.sqlite")
    entsog = watched_publication("entsog-cam-auction-calendar")
    evil_html = (
        b"<html><body><ul><li><a href='https://user:pw@www.entsog.eu/"
        b"Auction_Calendar_2026-2027.xlsx'>cal</a></li></ul></body></html>"
    )
    cross_html = (
        b"<html><body><ul><li><a href='https://attacker.example/"
        b"Auction_Calendar_2026-2027.xlsx'>cal</a></li></ul></body></html>"
    )
    http_html = (
        b"<html><body><ul><li><a href='http://www.entsog.eu/"
        b"Auction_Calendar_2026-2027.xlsx'>cal</a></li></ul></body></html>"
    )
    now = datetime(2026, 3, 2, 9, 0, tzinfo=UTC)

    # First two are rejected directly by _check_document's urlsplit origin check;
    # the cross-origin URL is also tested via eex-trading-calendar's locate parser
    # or monkeypatched locate to verify _check_document itself enforces origin.
    from eurogas_nexus.application import publication_watch

    for html in (evil_html, http_html):
        fetcher = PublicationFetcher({}, page=html)
        with Session(engine) as session:
            outcome = check_publication(session, entsog, fetch=fetcher, now=now, force=True)
            assert outcome.status == "unreachable"
            assert "publisher HTTPS origin" in outcome.detail
            assert fetcher.calls == [
                "https://www.entsog.eu/robots.txt",
                entsog.url,
            ]

    orig_parser = publication_watch.PARSERS[entsog.parser]
    publication_watch.PARSERS[entsog.parser] = replace(
        orig_parser,
        locate=lambda _body, _base: "https://attacker.example/cal.xlsx",
    )
    try:
        fetcher = PublicationFetcher({}, page=cross_html)
        with Session(engine) as session:
            outcome = check_publication(session, entsog, fetch=fetcher, now=now, force=True)
            assert outcome.status == "unreachable"
            assert "publisher HTTPS origin" in outcome.detail
            assert fetcher.calls == [
                "https://www.entsog.eu/robots.txt",
                entsog.url,
            ]
    finally:
        publication_watch.PARSERS[entsog.parser] = orig_parser


# -------------------------------------------------- H3: Anonymous & Consented Entitlement + GOV-1


def test_h3_legacy_public_token_meters_consented_and_licensed_reads_and_blocks_anonymous(
    tmp_path,
) -> None:
    _url, engine = store(tmp_path, "h3_market.sqlite")
    now = datetime(2026, 3, 3, 12, 0, tzinfo=UTC)
    legacy = legacy_public_token_principal()
    anonymous = replace(legacy, identity_source=ANONYMOUS_IDENTITY_SOURCE)

    with Session(engine) as session:
        session.add_all(
            [
                MarketQuoteRecord(
                    quote_id="q-the",
                    source_system="THE",
                    venue="THE",
                    instrument_id="the-da",
                    hub="THE",
                    product="within-day",
                    delivery_start_utc=now,
                    delivery_end_utc=now + timedelta(days=1),
                    bid_price=30.0,
                    ask_price=30.5,
                    currency="EUR",
                    unit="EUR/MWh",
                    observed_at_utc=now,
                    received_at_utc=now,
                    source_reference="t",
                    freshness="live",
                    quality_score=1.0,
                    simulated=False,
                ),
                MarketQuoteRecord(
                    quote_id="q-entsog",
                    source_system="ENTSOG",
                    venue="ENTSOG",
                    instrument_id="ttf-da",
                    hub="TTF",
                    product="day-ahead",
                    delivery_start_utc=now,
                    delivery_end_utc=now + timedelta(days=1),
                    bid_price=29.0,
                    ask_price=29.5,
                    currency="EUR",
                    unit="EUR/MWh",
                    observed_at_utc=now,
                    received_at_utc=now,
                    source_reference="t",
                    freshness="live",
                    quality_score=1.0,
                    simulated=False,
                ),
            ]
        )
        session.commit()

        opp_rows = [
            {
                "opportunity_id": "opp-consented",
                "buy_quote_id": "q-the",
                "sell_quote_id": "q-entsog",
            },
            {
                "opportunity_id": "opp-public",
                "buy_quote_id": "q-entsog",
                "sell_quote_id": "q-entsog",
            },
        ]
        # Anonymous caller with legacy_public_token must not see consented opportunity.
        anon_opps = filter_entitled_opportunities(session, anonymous, opp_rows)
        assert [row["opportunity_id"] for row in anon_opps] == ["opp-public"]

        # Legacy public token reading consented rows / opportunities meters the consented family
        # so CSV export marks it RESTRICTED instead of ALLOWED.
        with metering() as meter:
            assert row_allowed(legacy, "THE") is True
            assert "THE" in meter.families
        with metering() as meter:
            kept = filter_entitled_rows(legacy, [{"source_system": "MIBGAS"}])
            assert len(kept) == 1 and "MIBGAS" in meter.families
            resp = csv_response(kept, report="consented-test")
            assert resp.headers["X-Eurogas-Export-Decision"] == ExportDecision.RESTRICTED.value
            assert "internal-use-only" in resp.headers["X-Eurogas-Export-Restrictions"]

        with metering() as meter:
            legacy_opps = filter_entitled_opportunities(session, legacy, opp_rows)
            assert len(legacy_opps) == 2
            assert "THE" in meter.families


def test_h3_anonymous_caller_excludes_consented_calendars_slots_and_summaries(tmp_path) -> None:
    _url, engine = store(tmp_path, "h3_pub.sqlite")
    now = datetime(2026, 12, 10, 9, tzinfo=UTC)
    anonymous = replace(
        legacy_public_token_principal(), identity_source=ANONYMOUS_IDENTITY_SOURCE
    )
    identified = AuthenticatedPrincipal(
        principal_id="u-1",
        name="analyst",
        principal_type="USER",
        role="ANALYST",
        status="ACTIVE",
        data_scopes=(),
        auth_method="identity_key",
    )

    with Session(engine) as session:
        cal_fetch = seed.ConsentedFetcher(
            {
                seed.EEX_CAL_PAGE: seed.eex_calendar_page(),
                seed.EEX_GAS_XLSX: seed.eex_gas_xlsx(
                    [(datetime(2026, 12, 25).date(), "Christmas day")]
                ),
            }
        )
        check_publication(
            session,
            watched_publication("eex-trading-calendar"),
            fetch=cal_fetch,
            now=now,
            pause=lambda _s: None,
        )
        slot_fetch = seed.ConsentedFetcher(
            {
                seed.FLUXYS_MARKET: seed.fluxys_market_page(seed.FLUXYS_NEWS),
                seed.FLUXYS_NEWS: seed.fluxys_news(),
            }
        )
        check_publication(
            session,
            watched_publication("fluxys-lng-zeebrugge-slots"),
            fetch=slot_fetch,
            now=datetime(2027, 1, 10, 9, tzinfo=UTC),
            pause=lambda _s: None,
        )
        session.commit()

        # Anonymous caller gets hand-maintained fallback (not fetched consented EEX calendar)
        # and no consented operator slot notices.
        anon_cal = calendar_items(session, now=now, days=45, principal=anonymous)
        eex_closed = [i for i in anon_cal if i["key"] == "closed:EEX:2026-12-25"]
        assert eex_closed and eex_closed[0]["source"]["basis"] == "hand_maintained"
        assert not [
            i
            for i in calendar_items(
                session, now=datetime(2027, 1, 10, 9, tzinfo=UTC), days=30, principal=anonymous
            )
            if i["kind"] == "slot_offer"
        ]

        # Identified caller sees both fetched consented calendar and slot offers.
        id_cal = calendar_items(session, now=now, days=45, principal=identified)
        eex_id = [i for i in id_cal if i["key"] == "closed:EEX:2026-12-25"]
        assert eex_id and eex_id[0]["source"]["basis"] == "fetched"
        assert [
            i
            for i in calendar_items(
                session, now=datetime(2027, 1, 10, 9, tzinfo=UTC), days=30, principal=identified
            )
            if i["kind"] == "slot_offer"
        ]

        # source_status redacts record_summary for consented publications when anonymous.
        anon_status = {
            r["publication_id"]: r for r in source_status(session, now=now, principal=anonymous)
        }
        id_status = {
            r["publication_id"]: r for r in source_status(session, now=now, principal=identified)
        }
        assert anon_status["eex-trading-calendar"]["record_summary"] is None
        assert id_status["eex-trading-calendar"]["record_summary"] is not None


# ------------------------------------------------------------------ M1: Content-Disposition & query


def test_m1_csv_export_sanitizes_content_disposition_filenames() -> None:
    evil = 'bad"; filename="evil.exe\r\nX-Injected: 1/../../etc/passwd'
    for resp in (
        csv_response([{"a": 1}], report=evil),
        report_response([{"a": 1}], report=evil, format="xlsx"),
        file_response(b"abc", media_type="text/plain", file_name=evil, file_format="txt"),
    ):
        cd = resp.headers["Content-Disposition"]
        assert "\r" not in cd and "\n" not in cd
        assert cd.count('"') == 2
        assert "X-Injected" not in resp.headers
        assert "/" not in cd and "\\" not in cd and ";" not in cd.split('filename="', 1)[1]

    blank_resp = file_response(
        b"abc", media_type="text/plain", file_name="...///", file_format="txt"
    )
    assert blank_resp.headers["Content-Disposition"] == 'attachment; filename="export"'


def test_m1_delivery_performance_rejects_injected_contract_id(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "m1.sqlite"
    url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("EUROGAS_NEXUS_PUBLIC_API_TOKEN", PUBLIC_TOKEN)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)

    with Session(engine) as session:
        p = create_identity_principal(
            session, name="analyst", display_name="Analyst", role="ANALYST", data_scopes=["*"]
        )
        _k, bearer = create_identity_api_key(
            session, p.principal_id, display_name="k", scopes=["*"]
        )
        session.commit()

    client = TestClient(create_app(Settings(api_profile="release")))
    headers = {"X-Eurogas-Api-Key": PUBLIC_TOKEN, "X-Eurogas-Identity": bearer}
    bad = client.get(
        '/api/contracts/delivery-performance?contract_id=foo";filename=evil.csv',
        headers=headers,
    )
    assert bad.status_code == 422


# ------------------------------------------- M2: the desktop OIDC loopback endpoints are retired


def test_m2_desktop_oidc_endpoints_are_gone(tmp_path, monkeypatch) -> None:
    """The Tauri desktop client is retired: its loopback PKCE endpoints no longer exist.

    They were the only caller-supplied ``redirect_uri`` entry points, so the browser flow's
    server-configured redirect is now the only one (the loopback validation went with them).
    """

    db_path = tmp_path / "m2.sqlite"
    url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("EUROGAS_NEXUS_OIDC_ISSUER", "https://idp.example.test")
    monkeypatch.setenv("EUROGAS_NEXUS_OIDC_CLIENT_ID", "eurogas-nexus")
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)

    client = TestClient(create_app(Settings(api_profile="release")))
    for path in ("/api/auth/oidc/desktop/login", "/api/auth/oidc/desktop/token"):
        res = client.post(
            path,
            json={
                "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
                "code_verifier": "desktop-verifier-desktop-verifier-desktop-verifier-123",
                "redirect_uri": "http://127.0.0.1:4242/callback",
            },
        )
        assert res.status_code == 404, (path, res.status_code)


# ---------------------------------------------------------- L1: Malformed Content-Length on intake


def test_l1_contract_intake_rejects_malformed_or_negative_content_length(
    tmp_path, monkeypatch
) -> None:
    db_path = tmp_path / "l1.sqlite"
    url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("EUROGAS_NEXUS_PUBLIC_API_TOKEN", PUBLIC_TOKEN)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)

    with Session(engine) as session:
        p = create_identity_principal(
            session, name="analyst", display_name="Analyst", role="ANALYST", data_scopes=["*"]
        )
        _k, bearer = create_identity_api_key(
            session, p.principal_id, display_name="k", scopes=["*"]
        )
        session.commit()

    # Exercise the route handler directly with a forged Content-Length header
    # because httpx/TestClient rejects non-numeric Content-Length before ASGI dispatch.
    import asyncio

    from fastapi import HTTPException
    from starlette.requests import Request

    from eurogas_nexus.api.routes.public.contracts import post_contract_intake

    for bad_len in ("not-a-number", "-5"):
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/contracts/intake",
            "headers": [(b"content-length", bad_len.encode("ascii"))],
            "query_string": b"",
        }
        req = Request(scope)
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(post_contract_intake(req))
        assert exc_info.value.status_code == 400
        assert exc_info.value.detail["code"] == "invalid_content_length"
