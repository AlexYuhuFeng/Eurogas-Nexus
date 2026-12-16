"""Deterministic round-robin test file sharding for hosted CI.

Splits all ``test_*.py`` files under a root directory (e.g. ``tests/unit``) into
``shard_count`` balanced, disjoint shards by sorted relative path index
(``idx % shard_count == shard_index``). Every newly added test file is
automatically covered by exactly one shard without editing workflow files.
"""

from __future__ import annotations

import argparse
from pathlib import Path


def select_shard_files(
    root: Path,
    *,
    shard_index: int,
    shard_count: int,
) -> list[str]:
    """Return sorted POSIX paths for ``shard_index`` of ``shard_count`` under ``root``."""

    if isinstance(shard_count, bool) or shard_count < 1:
        raise ValueError(f"shard_count must be >= 1, got {shard_count}")
    if isinstance(shard_index, bool) or shard_index < 0 or shard_index >= shard_count:
        raise ValueError(
            f"shard_index must be in [0, {shard_count - 1}], got {shard_index}"
        )
    if not root.is_dir():
        raise ValueError(f"test root directory does not exist: {root}")

    files = sorted(p.as_posix() for p in root.rglob("test_*.py") if p.is_file())
    return [path for idx, path in enumerate(files) if idx % shard_count == shard_index]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--shard-index", type=int, required=True)
    parser.add_argument("--shard-count", type=int, required=True)
    args = parser.parse_args(argv)
    for path in select_shard_files(
        args.root,
        shard_index=args.shard_index,
        shard_count=args.shard_count,
    ):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
