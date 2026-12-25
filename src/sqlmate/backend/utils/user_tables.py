"""
Python replacements for the MySQL stored procedures (save_user_table,
process_tables_to_drop) and the before_delete_user_tables trigger.

These functions work identically on MySQL and PostgreSQL via SQLAlchemy.
"""

import re
from typing import Iterable

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from sqlmate.backend.classes.http import QueryParams
from sqlmate.backend.classes.metadata import metadata
from sqlmate.backend.utils.db import session_scope
from sqlmate.backend.utils.guard import SAVED_TABLE_PREFIX, UnsafeQuery
from sqlmate.cli.setup.db_setup import generate_db_schema_json

_NAME = re.compile(r"[A-Za-z0-9_]+")


def saved_table(clerk_user_id: str, table_name: str) -> str:
    """The table one user's saved result lives in, `u_<clerk id>_<name>`, in the sqlmate schema.

    Every statement that touches a saved table takes its name from here, so it can
    only ever name one of that user's own.
    """
    if not isinstance(clerk_user_id, str) or not _NAME.fullmatch(clerk_user_id):
        raise UnsafeQuery("Invalid user")
    if not isinstance(table_name, str) or not _NAME.fullmatch(table_name):
        raise UnsafeQuery("A table name takes letters, digits and underscores only")
    return f"{SAVED_TABLE_PREFIX}{clerk_user_id}_{table_name}"


def saved_tables_named(query_params: Iterable[QueryParams]) -> set[str]:
    """The saved tables a query names, whoever they belong to."""
    return {details.table for details in query_params if details.table.startswith(SAVED_TABLE_PREFIX)}


def own_saved_tables(named: set[str], clerk_user_id: str) -> set[str]:
    """Those of `named` that this user has saved, with their column types read for the query."""
    if not named:
        return set()
    with session_scope("sqlmate") as session:
        result = session.execute(
            text("SELECT table_name FROM sqlmate.user_tables WHERE clerk_user_id = :clerk_user_id"),
            {"clerk_user_id": clerk_user_id},
        )
        names = [row[0] for row in result.fetchall()]
    own = named & {saved_table(clerk_user_id, name) for name in names if _NAME.fullmatch(name)}
    for table_name in own:
        metadata.add_table(table_name)
    return own


def list_user_tables(clerk_user_id: str) -> list[dict]:
    """A user's saved tables, each with the `table` and `columns` that GET /schema gives the others."""
    with session_scope("sqlmate") as session:
        rows = session.execute(
            text("SELECT table_name, created_at FROM sqlmate.user_tables WHERE clerk_user_id = :clerk_user_id"),
            {"clerk_user_id": clerk_user_id},
        ).fetchall()
    tables = [(name, created_at, saved_table(clerk_user_id, name)) for name, created_at in rows if _NAME.fullmatch(name)]
    schema = generate_db_schema_json(metadata.saved_columns([table for _, _, table in tables]))
    return [
        {"table_name": name, "created_at": created_at, **table_schema}
        for (name, created_at, _), table_schema in zip(tables, schema)
    ]


def save_user_table(session, clerk_user_id: str, table_name: str, created_at: str, query: str) -> None:
    """
    Create a user table from a query and register it in sqlmate.user_tables.

    `query` is SQL from generators.compile_query, never text a client sent.

    Raises:
        IntegrityError: If the table name already exists for this user.
        UnsafeQuery: If the table name contains invalid characters.
    """
    full_table_name = f"sqlmate.{saved_table(clerk_user_id, table_name)}"

    # Check for duplicate
    result = session.execute(
        text("SELECT COUNT(*) FROM sqlmate.user_tables WHERE clerk_user_id = :clerk_user_id AND table_name = :table_name"),
        {"clerk_user_id": clerk_user_id, "table_name": table_name},
    )
    if result.scalar() > 0:
        raise IntegrityError("Table already exists", params=None, orig=None)

    # Create the table from the query
    session.execute(text(f"CREATE TABLE {full_table_name} AS {query}"))

    # Insert mapping into user_tables
    session.execute(
        text("INSERT INTO sqlmate.user_tables (clerk_user_id, table_name, created_at) VALUES (:clerk_user_id, :table_name, :created_at)"),
        {"clerk_user_id": clerk_user_id, "table_name": table_name, "created_at": created_at},
    )


def drop_user_tables(session, clerk_user_id: str, table_names: list[str]) -> list[str]:
    """
    Drop one or more user tables and remove their user_tables entries.

    Returns:
        List of table names that were successfully dropped.
    """
    dropped = []
    for table_name in table_names:
        try:
            full_table_name = f"sqlmate.{saved_table(clerk_user_id, table_name)}"
        except UnsafeQuery:
            continue

        # Drop the physical table
        session.execute(text(f"DROP TABLE IF EXISTS {full_table_name}"))

        # Remove the mapping
        session.execute(
            text("DELETE FROM sqlmate.user_tables WHERE clerk_user_id = :clerk_user_id AND table_name = :table_name"),
            {"clerk_user_id": clerk_user_id, "table_name": table_name},
        )
        dropped.append(table_name)

    return dropped
