"""The organisation's market access list over the wire (WB-12): read only, as imported."""

from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.application import import_contracts as contracts
from eurogas_nexus.db.base import Base

HEADER = "access_id,kind,party,status,valid_from,valid_to,party_name,reference"


def _clients(tmp_path, monkeypatch):
    database_url = f"sqlite+pysqlite:///{(tmp_path / 'access.sqlite').as_posix()}"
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
        for name, role in (("viewer", "VIEWER"), ("admin", "ADMIN")):
            principal = create_identity_principal(
                session, name=name, display_name=name, role=role, data_scopes=["*"]
            )
            _, bearers[name] = create_identity_api_key(
                session, principal.principal_id, scopes=["*"]
            )
        session.commit()
    app = create_app()
    clients = {
        name: TestClient(
            app,
            headers={"X-Eurogas-Api-Key": "test-public-api-token", "X-Eurogas-Identity": bearer},
        )
        for name, bearer in bearers.items()
    }
    clients["nobody"] = TestClient(app, headers={"X-Eurogas-Api-Key": "not-the-key"})
    return engine, clients


def test_the_list_reads_as_imported_and_cannot_be_written_here(tmp_path, monkeypatch) -> None:
    engine, clients = _clients(tmp_path, monkeypatch)

    empty = clients["viewer"].get("/api/settings/market-access")
    assert empty.status_code == 200, empty.text
    data = empty.json()["data"]
    assert data["rows"] == [] and data["planned"] == []
    assert data["not_recorded"] == ["hub", "tso", "terminal"]
    assert data["changed_at_utc"] is None
    assert data["contract_id"] == "etrm.market_access.v1"

    with Session(engine) as session:
        contracts.run_import(
            "etrm.market_access.v1",
            "\n".join(
                (
                    HEADER,
                    "ACC-HUB-0001,hub,TTF,active,,,,",
                    "ACC-HUB-0002,hub,TFF,active,,,,",
                    "ACC-TSO-0001,tso,GTS,active,2025-10-01,,,shipper EX-0417",
                    "ACC-TSO-0002,tso,Example Transport,suspended,,,,",
                    "ACC-CPY-0001,counterparty,Example Energy,ended,,2026-06-30,,",
                )
            )
            + "\n",
            system="etrm",
            session=session,
            commit=True,
            now=datetime(2026, 11, 17, 9, 0, tzinfo=UTC),
        )
        session.commit()

    read = clients["viewer"].get("/api/settings/market-access")
    assert read.status_code == 200, read.text
    data = read.json()["data"]
    rows = {row["access_id"]: row for row in data["rows"]}
    assert list(rows) == [
        "ACC-TSO-0002",
        "ACC-TSO-0001",
        "ACC-HUB-0002",
        "ACC-HUB-0001",
        "ACC-CPY-0001",
    ]
    assert data["planned"] == ["hub", "tso"] and data["not_recorded"] == ["terminal"]
    assert data["systems"] == ["ETRM"]
    assert data["changed_at_utc"].startswith("2026-11-17T09:00:00")
    assert rows["ACC-TSO-0001"] == {
        "access_id": "ACC-TSO-0001",
        "system": "ETRM",
        "kind": "tso",
        "party": "GTS",
        "party_name": None,
        "status": "active",
        "state": "in_force",
        "valid_from": "2025-10-01",
        "valid_to": None,
        "reference": "shipper EX-0417",
        "changed_at_utc": rows["ACC-TSO-0001"]["changed_at_utc"],
        "recognised": True,
    }
    assert rows["ACC-TSO-0002"]["state"] == "suspended"
    # A name the shipped network does not use is marked: it opens nothing in the plan.
    assert rows["ACC-TSO-0002"]["recognised"] is False
    assert rows["ACC-HUB-0001"]["recognised"] is True
    assert rows["ACC-HUB-0002"]["recognised"] is False
    assert rows["ACC-CPY-0001"]["recognised"] is None
    assert rows["ACC-CPY-0001"]["state"] == "ended"
    # The administrator reads the same list.
    assert (
        clients["admin"].get("/api/settings/market-access").json()["data"]["rows"] == data["rows"]
    )

    # A wrong key reads nothing; and there is no way to change the list from here.
    assert clients["nobody"].get("/api/settings/market-access").status_code in (401, 403)
    for method in ("put", "post", "delete"):
        answer = getattr(clients["admin"], method)("/api/settings/market-access")
        assert answer.status_code in (403, 404, 405), (method, answer.status_code)
