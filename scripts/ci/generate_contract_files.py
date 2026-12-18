#!/usr/bin/env python
"""Write the machine-readable cross-repository file contracts from code.

``etrm.bookings.v1`` and ``etrm.market_access.v1`` are files another repository (the Eurogas
ETRM, the connective layer to the firm's ETRM) writes and Eurogas Nexus reads. The contract is
defined in ``src/eurogas_nexus/application/import_contracts.py``; this script writes it to
``contracts/<contract_id>.json`` so the other repository can pin a copy and test against it.

Usage (from the repository root):

    python scripts/ci/generate_contract_files.py           # rewrite the files
    python scripts/ci/generate_contract_files.py --check   # exit 1 when a file is stale
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "src", ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

CONTRACT_DIR = ROOT / "contracts"
#: The contracts another repository writes for Nexus to read, with what is said of the sample.
SHARED_CONTRACTS = ("etrm.bookings.v1", "etrm.market_access.v1")
REGENERATE = "python scripts/ci/generate_contract_files.py"
SAMPLE_NOTE = (
    "The canonical sample file is invented: every name, id and number in it is made up and "
    "stands for no real firm, counterparty or trade."
)


def sample_name(contract_id: str) -> str:
    return f"{contract_id}.sample.csv"


def contract_document(contract_id: str) -> dict[str, Any]:
    """The contract as a deterministic, JSON-ready document."""

    from eurogas_nexus.application.import_contracts import FORBIDDEN_COLUMNS, contract_for

    contract = contract_for(contract_id)
    return {
        "contract_id": contract.contract_id,
        "name": contract.name,
        "version": contract.version,
        "title": contract.title,
        "key": contract.key,
        "format": "CSV, UTF-8 (a byte-order mark is accepted), header row, comma-separated",
        "columns": [column.as_dict() for column in contract.columns],
        "required_columns": list(contract.required),
        "forbidden_columns": sorted(FORBIDDEN_COLUMNS),
        "forbidden_column_rule": "a file with a forbidden column, or a column whose name "
        "suggests a password, token, key or certificate, is refused whole",
        "sample_file": sample_name(contract.contract_id),
        "description": f"{contract.notes} {SAMPLE_NOTE}",
        "regenerate": REGENERATE,
    }


def render(contract_id: str) -> str:
    return json.dumps(contract_document(contract_id), indent=2, ensure_ascii=False) + "\n"


def file_for(contract_id: str) -> Path:
    return CONTRACT_DIR / f"{contract_id}.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 when a file is stale")
    args = parser.parse_args(argv)
    stale = []
    for contract_id in SHARED_CONTRACTS:
        target = file_for(contract_id)
        text = render(contract_id)
        if args.check:
            if not target.exists() or target.read_text(encoding="utf-8") != text:
                stale.append(target.name)
        else:
            CONTRACT_DIR.mkdir(exist_ok=True)
            target.write_text(text, encoding="utf-8", newline="\n")
    if stale:
        print(
            f"the contract changed: bump the version or regenerate with {REGENERATE} "
            f"(stale: {', '.join(stale)})",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
