"""Deterministic round-robin test file sharding for hosted CI.

Splits all ``test_*.py`` files under a root directory (e.g. ``tests/unit`` or
``tests`` minus explicitly ignored subtrees) into ``shard_count`` balanced,
disjoint shards by sorted relative path index (``idx % shard_count == shard_index``).
Every newly added test file or directory is automatically covered by exactly one
shard without editing workflow files.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path


def _resolve_ignore(root: Path, entry: Path | str) -> Path:
    candidate = Path(entry)
    if candidate.is_absolute() or candidate.exists():
        return candidate.resolve()
    under_root = root / candidate
    if under_root.exists():
        return under_root.resolve()
    return candidate.resolve()


def select_shard_files(
    root: Path,
    *,
    shard_index: int,
    shard_count: int,
    ignore: Sequence[Path | str] = (),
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

    ignored_resolved = tuple(_resolve_ignore(root, item) for item in ignore if str(item).strip())
    files: list[str] = []
    for path in root.rglob("test_*.py"):
        if not path.is_file():
            continue
        if ignored_resolved:
            resolved = path.resolve()
            if any(resolved == ig or ig in resolved.parents for ig in ignored_resolved):
                continue
        files.append(path.as_posix())
    files.sort()
    return [path for idx, path in enumerate(files) if idx % shard_count == shard_index]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--shard-index", type=int, required=True)
    parser.add_argument("--shard-count", type=int, required=True)
    parser.add_argument("--ignore", action="append", default=[])
    args = parser.parse_args(argv)
    for path in select_shard_files(
        args.root,
        shard_index=args.shard_index,
        shard_count=args.shard_count,
        ignore=args.ignore,
    ):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
