"""A copy of ``alembic/`` with three test revisions after the v1.0 baseline.

The gated-upgrade tests need pending revisions of each kind; the real tree has two revisions
(the baseline and 0002), so they run against this copy: a reversible ALTER of
``job_records``, a no-op and an irreversible revision, in that order.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BASELINE = "0001_v1_0_baseline"
#: The real chain's head: the synthetic revisions follow it.
REAL_HEAD = "0002_lng_terminal_marine_rules"
_SYNTHETIC = {
    "0002_t_reversible": (
        REAL_HEAD,
        "reversible",
        "    op.add_column('job_records', sa.Column('scratch_note', sa.String(16)))\n",
        "    op.drop_column('job_records', 'scratch_note')\n",
    ),
    "0003_t_noop": ("0002_t_reversible", "no-op", "    pass\n", "    pass\n"),
    "0004_t_irreversible": (
        "0003_t_noop",
        "irreversible",
        "    pass\n",
        "    raise RuntimeError('test revision cannot be undone')\n",
    ),
}


@pytest.fixture()
def synthetic_chain(tmp_path, monkeypatch):
    """This tree's migrations plus three test revisions; the gated upgrade reads the copy."""

    from eurogas_nexus.application import database_upgrade

    shutil.copy(ROOT / "alembic.ini", tmp_path / "alembic.ini")
    shutil.copytree(
        ROOT / "alembic", tmp_path / "alembic", ignore=shutil.ignore_patterns("__pycache__")
    )
    for revision, (parent, reversibility, up, down) in _SYNTHETIC.items():
        (tmp_path / "alembic" / "versions" / f"{revision}.py").write_text(
            f'"""Synthetic test revision {revision}."""\n'
            "import sqlalchemy as sa\n\nfrom alembic import op\n\n"
            f'revision = "{revision}"\ndown_revision = "{parent}"\n'
            f'branch_labels = None\ndepends_on = None\nreversibility = "{reversibility}"\n'
            'reversibility_note = "test revision"\n\n\n'
            f"def upgrade() -> None:\n{up}\n\ndef downgrade() -> None:\n{down}",
            encoding="utf-8",
        )
    monkeypatch.setattr(database_upgrade, "ROOT", tmp_path)
    return tmp_path
