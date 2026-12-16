"""Contract test enforcing OpenAPI <-> Web TypeScript route and DTO parity."""

from __future__ import annotations

from scripts.ci.check_openapi_ts_drift import check_drift


def test_web_api_client_routes_and_quant_dtos_match_live_openapi() -> None:
    """Every Web API client route literal and Quant request DTO matches FastAPI OpenAPI."""

    report = check_drift()
    assert report.checked_calls >= 100, f"Expected >= 100 Web API calls, got {report.checked_calls}"
    assert report.checked_dtos == 5
    assert report.missing_routes == (), (
        "Web API client calls routes not declared in FastAPI OpenAPI:\n"
        + "\n".join(report.missing_routes)
    )
    assert report.dto_mismatches == (), (
        "Quant TypeScript DTO interfaces drifted from FastAPI Pydantic request models:\n"
        + "\n".join(report.dto_mismatches)
    )
