"""The file contracts Eurogas Nexus shares with the Eurogas ETRM are machine-checked.

``etrm.bookings.v1`` and ``etrm.market_access.v1`` are written by another repository and read
here. ``contracts/<id>.json`` is the contract as code defines it, ``contracts/<id>.sample.csv``
one canonical (invented) file. The Eurogas ETRM repository pins a copy of both and tests its
producer against them, so a change on either side fails a test instead of drifting silently.
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import json
from pathlib import Path

import pytest

from eurogas_nexus.application.import_contracts import (
    ImportContractError,
    contract_for,
    run_import,
)

ROOT = Path(__file__).resolve().parents[2]
CONTRACT_DIR = ROOT / "contracts"
SHARED = ("etrm.bookings.v1", "etrm.market_access.v1")

_spec = importlib.util.spec_from_file_location(
    "generate_contract_files", ROOT / "scripts" / "ci" / "generate_contract_files.py"
)
assert _spec is not None and _spec.loader is not None
generator = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(generator)

# What the Eurogas ETRM pins (its contracts/ directory and tests/test_shared_contracts.py).
# Change a contract and these fail here; then copy the regenerated files to the ETRM repository
# and update the same hashes there: both repositories move together.
ETRM_PINNED_SHA256 = {
    "etrm.bookings.v1.json": ("c83530f1299cfc68ec70abb98832ccc03e1d984707767de5648632594718f2e3"),
    "etrm.bookings.v1.sample.csv": (
        "a477c1d32d2e05c5326bff7121b74e7808a543e1266991223b4f6a37b131b39d"
    ),
    "etrm.market_access.v1.json": (
        "040109495f7615796d6d90cb984a603a273d3dbcfdc539026733a76ff6cec658"
    ),
    "etrm.market_access.v1.sample.csv": (
        "d124477847c012bd6f00da70348aeeef178901d37bb6cc637387be5c14000441"
    ),
}
# The columns eurogas_etrm.access.COLUMNS writes, in order (the ETRM's export_csv header).
ETRM_MARKET_ACCESS_COLUMNS = (
    "access_id", "kind", "party", "status", "valid_from", "valid_to", "party_name", "reference",
)  # fmt: skip


def _text(name: str) -> str:
    return (CONTRACT_DIR / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("contract_id", SHARED)
def test_committed_contract_file_matches_code(contract_id: str) -> None:
    assert _text(f"{contract_id}.json") == generator.render(contract_id), (
        f"the contract changed: bump the version or regenerate with {generator.REGENERATE}, "
        "then copy contracts/ to the Eurogas ETRM repository and update both pins together"
    )


@pytest.mark.parametrize("contract_id", SHARED)
def test_contract_file_is_deterministic_json(contract_id: str) -> None:
    text = _text(f"{contract_id}.json")
    document = json.loads(text)
    assert text == json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    assert document["contract_id"] == contract_id
    assert document["sample_file"] == f"{contract_id}.sample.csv"
    assert "invented" in document["description"]
    assert document["required_columns"] == [
        column["name"] for column in document["columns"] if column["required"]
    ]


@pytest.mark.parametrize("contract_id", SHARED)
def test_sample_header_is_the_contract_columns_in_order(contract_id: str) -> None:
    header = next(csv.reader(io.StringIO(_text(f"{contract_id}.sample.csv"))))
    assert header == [column.name for column in contract_for(contract_id).columns]


@pytest.mark.parametrize("contract_id", SHARED)
def test_sample_passes_the_import_check(contract_id: str) -> None:
    report = run_import(contract_id, _text(f"{contract_id}.sample.csv"), system="SAMPLE")
    assert not report.file_refused and not report.refused, report.refused
    assert report.rows > 0 and report.accepted == report.rows


@pytest.mark.parametrize("contract_id", SHARED)
def test_sample_with_a_required_column_dropped_is_refused(contract_id: str) -> None:
    rows = list(csv.reader(io.StringIO(_text(f"{contract_id}.sample.csv"))))
    required = contract_for(contract_id).required[0]
    drop = rows[0].index(required)
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows([r[:drop] + r[drop + 1 :] for r in rows])
    with pytest.raises(ImportContractError) as raised:
        run_import(contract_id, out.getvalue(), system="SAMPLE")
    assert raised.value.code == "column_missing"


def test_pinned_copies_are_the_committed_files() -> None:
    sums = {
        name: hashlib.sha256((CONTRACT_DIR / name).read_bytes()).hexdigest()
        for name in ETRM_PINNED_SHA256
    }
    assert sums == ETRM_PINNED_SHA256, (
        "a shared contract file changed: copy contracts/ to the Eurogas ETRM repository and "
        "update the SHA-256 pins there and in this test together"
    )


def test_market_access_contract_lists_exactly_the_columns_the_etrm_writes() -> None:
    document = json.loads(_text("etrm.market_access.v1.json"))
    assert tuple(column["name"] for column in document["columns"]) == ETRM_MARKET_ACCESS_COLUMNS
