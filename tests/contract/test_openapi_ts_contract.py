"""Contract test enforcing OpenAPI <-> Web TypeScript route and DTO parity."""

from __future__ import annotations

from scripts.ci.check_openapi_ts_drift import check_drift


def test_web_api_client_routes_and_quant_dtos_match_live_openapi() -> None:
    """Every Web API client route literal and Quant request DTO matches FastAPI OpenAPI."""

    report = check_drift()
    assert report.checked_calls >= 100, f"Expected >= 100 Web API calls, got {report.checked_calls}"
    assert report.checked_dtos == 5  # each compared field-for-field, nested objects included
    assert report.missing_routes == (), (
        "Web API client calls routes not declared in FastAPI OpenAPI:\n"
        + "\n".join(report.missing_routes)
    )
    assert report.dto_mismatches == (), (
        "Quant TypeScript DTO interfaces drifted from FastAPI Pydantic request models:\n"
        + "\n".join(report.dto_mismatches)
    )


def test_nested_request_objects_are_compared_not_only_top_level_fields() -> None:
    """A wrong field name inside a nested object or array row fails the check (Wave 21B drift)."""

    from scripts.ci.check_openapi_ts_drift import _compare_trees, _ts_interface_tree

    components = {
        "schemas": {
            "Row": {"properties": {"loaded_energy_mwh": {"type": "number"}}},
        }
    }
    schema = {
        "properties": {
            "rows": {"type": "array", "items": {"$ref": "#/components/schemas/Row"}},
            "one": {"anyOf": [{"$ref": "#/components/schemas/Row"}, {"type": "null"}]},
        }
    }
    good = (
        "export interface Req {\n  rows: RowDTO[];\n"
        "  one?: { loaded_energy_mwh: number } | null;\n}\n"
        "export interface RowDTO {\n  loaded_energy_mwh: number;\n}\n"
    )
    bad = good.replace("loaded_energy_mwh: number;\n}\n", "loaded_volume_mwh: number;\n}\n", 1)
    problems: list[str] = []
    _compare_trees("Req", schema, _ts_interface_tree(good, "Req"), components, problems)
    assert problems == []
    _compare_trees("Req", schema, _ts_interface_tree(bad, "Req"), components, problems)
    assert problems == [
        "Req.rows: missing_in_ts=['loaded_energy_mwh'], extra_in_ts=['loaded_volume_mwh']"
    ]
