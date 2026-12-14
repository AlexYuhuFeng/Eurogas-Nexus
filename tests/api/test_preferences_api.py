"""Personal preferences follow the principal; organisation defaults belong to admins."""

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.db.base import Base


def _clients(tmp_path, monkeypatch):
    database_url = f"sqlite+pysqlite:///{(tmp_path / 'prefs.sqlite').as_posix()}"
    engine = create_engine(database_url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", database_url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    from eurogas_nexus.db.repositories.identity import (
        create_identity_api_key,
        create_identity_principal,
    )

    bearers = {}
    with Session(engine) as session:
        for name, role in (("trader", "ANALYST"), ("other", "ANALYST"), ("admin", "ADMIN")):
            principal = create_identity_principal(
                session, name=name, display_name=name, role=role, data_scopes=["*"]
            )
            _, bearers[name] = create_identity_api_key(
                session, principal.principal_id, scopes=["*"]
            )
        session.commit()
    app = create_app()
    return {
        name: TestClient(
            app,
            headers={
                "X-Eurogas-Api-Key": "test-public-api-token",
                "X-Eurogas-Identity": bearer,
            },
        )
        for name, bearer in bearers.items()
    }


def test_preferences_are_per_person_and_merge_over_organisation_defaults(tmp_path, monkeypatch):
    clients = _clients(tmp_path, monkeypatch)
    initial = clients["trader"].get("/api/me/preferences")
    assert initial.status_code == 200, initial.text
    assert initial.json()["data"]["effective"]["theme"] == "light"

    saved = clients["trader"].put(
        "/api/me/preferences", json={"theme": "dark", "market_board_layout": "ladder"}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["data"]["personal"] == {"theme": "dark", "market_board_layout": "ladder"}
    # Another person is untouched.
    assert clients["other"].get("/api/me/preferences").json()["data"]["personal"] == {}

    org = clients["admin"].put(
        "/api/settings/organisation", json={"market_view": "network", "theme": "light"}
    )
    assert org.status_code == 200, org.text
    effective = clients["trader"].get("/api/me/preferences").json()["data"]["effective"]
    assert effective["theme"] == "dark"  # personal wins
    assert effective["market_view"] == "network"  # organisation default applies

    cleared = clients["trader"].put("/api/me/preferences", json={"theme": None})
    assert cleared.json()["data"]["effective"]["theme"] == "light"


def test_bad_values_and_non_admin_organisation_writes_are_refused(tmp_path, monkeypatch):
    clients = _clients(tmp_path, monkeypatch)
    bad = clients["trader"].put("/api/me/preferences", json={"theme": "neon"})
    assert bad.status_code == 422
    assert bad.json()["detail"]["code"] == "preference_invalid"
    denied = clients["trader"].put("/api/settings/organisation", json={"theme": "dark"})
    assert denied.status_code == 403
    assert clients["trader"].get("/api/settings/organisation").status_code == 200


def test_strip_thresholds_round_trip_and_unknown_keys_are_refused(tmp_path, monkeypatch):
    clients = _clients(tmp_path, monkeypatch)
    saved = clients["trader"].put(
        "/api/me/preferences",
        json={"strip_outage_gwh_d": "100", "strip_focus_hubs": "NBP", "strip_quiet_line": "off"},
    )
    assert saved.status_code == 200, saved.text
    effective = saved.json()["data"]["effective"]
    assert effective["strip_outage_gwh_d"] == "100"
    assert effective["strip_outage_share_pct"] == "50"
    assert effective["strip_focus_hubs"] == "NBP"
    unknown = clients["trader"].put("/api/me/preferences", json={"strip_marquee": "on"})
    assert unknown.status_code == 422
    assert unknown.json()["detail"]["code"] == "preference_invalid"
    org = clients["admin"].put("/api/settings/organisation", json={"strip_price_move_pct": "3"})
    assert org.status_code == 200, org.text
    assert clients["other"].get("/api/me/preferences").json()["data"]["effective"][
        "strip_price_move_pct"
    ] == "3"
    personal_only = clients["admin"].put(
        "/api/settings/organisation", json={"strip_hidden": "outage:x@a"}
    )
    assert personal_only.status_code == 422


def _workspace_clients(tmp_path, monkeypatch):
    """A trader (ANALYST, declared TRADER), an operator, and a platform administrator."""

    database_url = f"sqlite+pysqlite:///{(tmp_path / 'workspace.sqlite').as_posix()}"
    engine = create_engine(database_url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", database_url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    from eurogas_nexus.db.repositories.identity import (
        create_identity_api_key,
        create_identity_principal,
    )

    bearers = {}
    people = (
        ("trader", "ANALYST", ["TRADER"]),
        ("operator", "OPERATOR", []),
        ("admin", "ADMIN", ["PLATFORM_ADMINISTRATOR"]),
    )
    with Session(engine) as session:
        for name, role, jobs in people:
            principal = create_identity_principal(
                session, name=name, display_name=name, role=role, data_scopes=["*"]
            )
            principal.job_functions = jobs
            _, bearers[name] = create_identity_api_key(
                session, principal.principal_id, scopes=["*"]
            )
        session.commit()
    app = create_app()
    return {
        name: TestClient(
            app,
            headers={
                "X-Eurogas-Api-Key": "test-public-api-token",
                "X-Eurogas-Identity": bearer,
            },
        )
        for name, bearer in bearers.items()
    }


def test_workspace_falls_back_from_the_person_to_the_job_to_the_board(tmp_path, monkeypatch):
    clients = _workspace_clients(tmp_path, monkeypatch)
    me = clients["trader"].get("/api/me").json()["data"]
    assert me["workspace"]["start_place"] == "opportunities.board"
    assert me["workspace"]["source"] == "job"
    assert me["workspace"]["job_function"] == "TRADER"
    assert me["workspace"]["grants_authority"] is False
    assert me["experience"]["home"] == {"workspace": "market", "task": "board"}
    # The administrator starts on Access; the operator (no job function) on the Board.
    admin = clients["admin"].get("/api/me").json()["data"]["workspace"]
    assert admin["start_place"] == "access"
    assert set(admin["offered"]) == {"access", "sources", "runtime"}
    operator = clients["operator"].get("/api/me").json()["data"]["workspace"]
    assert (operator["start_place"], operator["source"]) == ("opportunities.board", "global")

    # The person's choice wins.
    saved = clients["trader"].put(
        "/api/me/preferences",
        json={"start_place": "book.close", "workspace_places": ["book.close", "book.limits"]},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["data"]["workspace"]["start_place"] == "book.close"
    me = clients["trader"].get("/api/me").json()["data"]
    assert me["workspace"]["places"] == ["book.close", "book.limits"]
    assert me["experience"]["home"] == {"workspace": "contracts", "task": "deals"}

    # The organisation's job default wins over the built-in one, not over the person.
    org = clients["admin"].put(
        "/api/settings/organisation",
        json={
            "job_workspaces": {
                "TRADER": {
                    "start_place": "operations.gasday",
                    "places": ["operations.gasday", "opportunities.board"],
                }
            }
        },
    )
    assert org.status_code == 200, org.text
    assert org.json()["data"]["job_workspace_defaults"]["TRADER"]["start_place"] == (
        "operations.gasday"
    )
    assert clients["trader"].get("/api/me").json()["data"]["workspace"]["start_place"] == (
        "book.close"
    )
    # Reset to my job's default: the organisation's row for the job.
    reset = clients["trader"].put(
        "/api/me/preferences", json={"start_place": None, "workspace_places": None}
    )
    assert reset.status_code == 200, reset.text
    workspace = reset.json()["data"]["workspace"]
    assert (workspace["start_place"], workspace["source"]) == ("operations.gasday", "job")
    assert "start_place" not in reset.json()["data"]["personal"]

    # The administrator puts the built-in row back.
    back = clients["admin"].put(
        "/api/settings/organisation", json={"job_workspaces": {"TRADER": None}}
    )
    assert back.status_code == 200, back.text
    assert back.json()["data"]["job_workspace_defaults"]["TRADER"]["start_place"] == (
        "opportunities.board"
    )
    assert clients["trader"].get("/api/me").json()["data"]["workspace"]["start_place"] == (
        "opportunities.board"
    )


def test_workspace_choices_outside_the_role_are_refused(tmp_path, monkeypatch):
    clients = _workspace_clients(tmp_path, monkeypatch)
    for body in (
        {"workspace_places": ["nowhere"]},
        {"workspace_places": ["access"]},
        {"start_place": "book.close", "workspace_places": ["book.limits"]},
        {"workspace_places": "book.limits"},
    ):
        refused = clients["trader"].put("/api/me/preferences", json=body)
        assert refused.status_code == 422, body
        assert refused.json()["detail"]["code"] == "preference_invalid"
    # An operator holds no book: a book page is not theirs to keep.
    book = clients["operator"].put(
        "/api/me/preferences", json={"workspace_places": ["book.position"]}
    )
    assert book.status_code == 422
    # An administrator without a commercial role picks among Access, Data sources and Runtime.
    admin = clients["admin"].put(
        "/api/me/preferences",
        json={"start_place": "runtime", "workspace_places": ["runtime", "access"]},
    )
    assert admin.status_code == 200, admin.text
    assert admin.json()["data"]["workspace"]["start_place"] == "runtime"
    assert (
        clients["admin"]
        .put("/api/me/preferences", json={"workspace_places": ["opportunities.board"]})
        .status_code
        == 422
    )
    # Only an administrator edits job defaults, and only with pages the job can hold.
    assert (
        clients["trader"]
        .put(
            "/api/settings/organisation",
            json={
                "job_workspaces": {
                    "TRADER": {"start_place": "book.close", "places": ["book.close"]}
                }
            },
        )
        .status_code
        == 403
    )
    bad = clients["admin"].put(
        "/api/settings/organisation",
        json={
            "job_workspaces": {
                "PLATFORM_ADMINISTRATOR": {
                    "start_place": "access",
                    "places": ["access", "book.close"],
                }
            }
        },
    )
    assert bad.status_code == 422
    assert bad.json()["detail"]["code"] == "setting_invalid"
    personal = clients["admin"].put("/api/settings/organisation", json={"start_place": "access"})
    assert personal.status_code == 422


def test_screen_layouts_are_personal_validated_and_follow_the_person(tmp_path, monkeypatch):
    clients = _clients(tmp_path, monkeypatch)
    layout = {
        "v": 1,
        "panels": [
            {"id": "news", "c": 4, "r": 3},
            {"id": "prices", "c": 99, "r": 4},
            {"id": "not_a_panel", "c": 3, "r": 3},
            {"id": "due", "c": 2, "r": 2, "h": 1},
        ],
    }
    saved = clients["trader"].put(
        "/api/me/preferences", json={"screen_layouts": {"opportunities": layout}}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["data"]["personal"]["screen_layouts"]["opportunities"] == {
        "v": 1,
        "panels": [
            {"id": "news", "c": 4, "r": 3},
            {"id": "prices", "c": 12, "r": 4},
            {"id": "due", "c": 2, "r": 2, "h": 1},
        ],
    }
    # Read back on another device (a fresh request), and never shown to another person.
    assert clients["trader"].get("/api/me/preferences").json()["data"]["personal"]["screen_layouts"]
    assert (
        "screen_layouts"
        not in clients["other"].get("/api/me/preferences").json()["data"]["personal"]
    )
    # Other preferences merge alongside it without disturbing it.
    clients["trader"].put("/api/me/preferences", json={"theme": "dark"})
    personal = clients["trader"].get("/api/me/preferences").json()["data"]["personal"]
    assert personal["theme"] == "dark" and "opportunities" in personal["screen_layouts"]
    # It is not an organisation default.
    refused = clients["admin"].put("/api/settings/organisation", json={"screen_layouts": {}})
    assert refused.status_code == 422
    # null puts the built-in arrangement back.
    cleared = clients["trader"].put(
        "/api/me/preferences", json={"screen_layouts": {"opportunities": None}}
    )
    assert "screen_layouts" not in cleared.json()["data"]["personal"]


def test_a_bad_screen_layout_is_refused_and_changes_nothing(tmp_path, monkeypatch):
    clients = _clients(tmp_path, monkeypatch)
    good = {"v": 1, "panels": [{"id": "prices", "c": 6, "r": 4}]}
    assert (
        clients["trader"]
        .put("/api/me/preferences", json={"screen_layouts": {"opportunities": good}})
        .status_code
        == 200
    )
    for bad in (
        {"opportunities": {"v": 2, "panels": []}},
        {"opportunities": {"v": 1, "panels": "prices"}},
        {"opportunities": {"v": 1, "panels": [{"id": "prices", "c": "x", "r": 1}]}},
        {"opportunities": {"v": 1, "panels": [{"id": "prices", "c": 6, "r": 4}] * 40}},
        ["opportunities"],
    ):
        response = clients["trader"].put("/api/me/preferences", json={"screen_layouts": bad})
        assert response.status_code == 422, (bad, response.text)
        assert response.json()["detail"]["code"] == "preference_invalid"
    stored = (
        clients["trader"].get("/api/me/preferences").json()["data"]["personal"]["screen_layouts"]
    )
    assert stored["opportunities"]["panels"] == [{"id": "prices", "c": 6, "r": 4}]


def test_a_version_two_layout_round_trips_and_version_one_is_still_read(tmp_path, monkeypatch):
    clients = _clients(tmp_path, monkeypatch)
    v2 = {"v": 2, "variants": {"desk": [{"id": "chart", "c": 3, "r": 4, "h": 1}]}}
    body = {"screen_layouts": {"opportunities": v2}}
    saved = clients["trader"].put("/api/me/preferences", json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["data"]["personal"]["screen_layouts"]["opportunities"] == v2
    v1 = {"v": 1, "panels": [{"id": "prices", "c": 6, "r": 4}]}
    body = {"screen_layouts": {"opportunities": v1}}
    again = clients["other"].put("/api/me/preferences", json=body)
    assert again.json()["data"]["personal"]["screen_layouts"]["opportunities"] == v1
