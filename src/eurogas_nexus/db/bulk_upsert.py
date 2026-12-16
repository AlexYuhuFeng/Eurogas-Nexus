"""Chunked single-statement bulk upsert helper for PostgreSQL and SQLite.

Replaces per-row ``session.merge()`` loops (each of which issues a round-trip
``SELECT`` + ``INSERT``/``UPDATE``) with chunked ``INSERT ... ON CONFLICT DO UPDATE``
statements. Deduplicates intra-batch conflict-key collisions (last row wins) so
PostgreSQL never raises ``CardinalityViolation: ON CONFLICT DO UPDATE command
cannot affect row a second time``, and groups rows by key-set so omitted column
defaults (Python callables, scalars, and SQL ``server_default``) are preserved
rather than overwritten with ``NULL``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy.orm import Session

_SQLITE_MAX_PARAMS = 30_000
_POSTGRES_MAX_PARAMS = 60_000


def _expire_cached_instances(session: Session, model: type[Any]) -> None:
    """Expire clean cached ORM instances of ``model`` after a Core bulk upsert."""

    identity_map = getattr(session, "identity_map", None)
    if not identity_map:
        return
    for obj in list(identity_map.values()):
        if isinstance(obj, model):
            session.expire(obj)


def bulk_upsert_rows(
    session: Session,
    model: type[Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    conflict_columns: Sequence[str] | None = None,
    chunk_size: int = 500,
) -> int:
    """Bulk-upsert ``rows`` into ``model.__table__`` using dialect-native conflict handling.

    Args:
        session: Active SQLAlchemy session; caller manages commit/rollback.
        model: Declarative ORM model class whose table receives the rows.
        rows: Sequence of column-name -> value mappings.
        conflict_columns: Conflict target column names; defaults to the table's
            primary key columns.
        chunk_size: Maximum rows per multi-row ``INSERT`` statement (default 500).

    Returns:
        ``len(rows)`` (the number of input rows accepted).
    """

    if chunk_size < 1:
        raise ValueError(f"chunk_size must be at least 1, got {chunk_size}")
    if not rows:
        return 0

    table = model.__table__
    table_columns = {col.name: col for col in table.columns}
    if conflict_columns is None:
        conflict_cols = tuple(col.name for col in table.primary_key.columns)
    else:
        conflict_cols = tuple(conflict_columns)

    if not conflict_cols:
        raise ValueError(f"{model.__name__} defines no primary key or conflict_columns")
    unknown_conflict = [col for col in conflict_cols if col not in table_columns]
    if unknown_conflict:
        raise ValueError(
            f"Unknown conflict column(s) for {table.name}: {', '.join(unknown_conflict)}"
        )
    conflict_set = set(conflict_cols)

    # Deduplicate within-batch conflict-key collisions (last row wins) so PostgreSQL
    # ON CONFLICT DO UPDATE never hits CardinalityViolation.
    dedup: dict[tuple[Any, ...], dict[str, Any]] = {}
    for raw in rows:
        unknown = [key for key in raw if key not in table_columns]
        if unknown:
            raise ValueError(
                f"Unknown column(s) for {table.name}: {', '.join(sorted(unknown))}"
            )
        missing_conflict = [col for col in conflict_cols if col not in raw]
        if missing_conflict:
            raise KeyError(
                f"Row missing conflict column(s) for {table.name}: {', '.join(missing_conflict)}"
            )
        conflict_key = tuple(raw[col] for col in conflict_cols)
        dedup[conflict_key] = dict(raw)

    dedup_rows = list(dedup.values())

    bind = session.get_bind()
    dialect_name = getattr(getattr(bind, "dialect", None), "name", "") or ""

    if dialect_name in {"postgresql", "sqlite"}:
        if (
            getattr(session, "new", None)
            or getattr(session, "dirty", None)
            or getattr(session, "deleted", None)
        ):
            session.flush()

        if dialect_name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert as dialect_insert

            max_params = _POSTGRES_MAX_PARAMS
        else:
            from sqlalchemy.dialects.sqlite import insert as dialect_insert

            max_params = _SQLITE_MAX_PARAMS

        # Group rows by exact provided key-set so every multi-row INSERT has a uniform
        # column list and omitted columns retain Python/SQL defaults on insert and
        # existing values on conflict update.
        groups: dict[frozenset[str], list[dict[str, Any]]] = {}
        for row in dedup_rows:
            groups.setdefault(frozenset(row.keys()), []).append(row)

        table_col_order = tuple(col.name for col in table.columns)
        for key_set, group_rows in groups.items():
            present_cols = tuple(col for col in table_col_order if col in key_set)
            update_cols = tuple(col for col in present_cols if col not in conflict_set)
            effective_chunk = max(
                1, min(chunk_size, max_params // max(1, len(present_cols)))
            )
            for start in range(0, len(group_rows), effective_chunk):
                chunk = group_rows[start : start + effective_chunk]
                stmt = dialect_insert(table).values(chunk)
                if update_cols:
                    stmt = stmt.on_conflict_do_update(
                        index_elements=list(conflict_cols),
                        set_={col: stmt.excluded[col] for col in update_cols},
                    )
                else:
                    stmt = stmt.on_conflict_do_nothing(
                        index_elements=list(conflict_cols)
                    )
                session.execute(stmt)

        _expire_cached_instances(session, model)
        session.flush()
        return len(rows)

    # Portable ORM fallback for any other dialect.
    for row in dedup_rows:
        session.merge(model(**row))
    session.flush()
    return len(rows)


__all__ = ["bulk_upsert_rows"]
