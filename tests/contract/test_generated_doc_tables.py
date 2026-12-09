"""Tables that operator and compliance documents quote from code are generated, not hand-kept.

The retention schedule (``DATA_CLASSES``) and the demo's sign-in tables (``TESTERS``,
``TESTER_SHOWS`` and the example test accounts) are written into their documents by
``scripts/docs/generate_doc_tables.py``; a code change without a regenerated table fails here.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_generated_document_tables_are_current() -> None:
    completed = subprocess.run(
        [sys.executable, "scripts/docs/generate_doc_tables.py", "--check"],
        cwd=ROOT, capture_output=True, text=True, timeout=120, check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
