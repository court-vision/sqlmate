"""
Input validation for the SQL generator.

This codebase builds SQL by string concatenation, so every value the client
sends -- table, attribute, alias, aggregate, operator, comparison value, LIMIT,
sort column and direction -- reaches the query text directly. These helpers are
the choke point that keeps each of them to a shape that cannot change the
statement's meaning.

They are defence in depth, not the primary control. The control that actually
bounds this surface is the database role: sqlmate must connect as a
least-privilege user with SELECT on the exposed analytics schemas only and no
access whatsoever to `usr.*`. Validation can be bypassed by a call site that
forgets to use it; a role grant cannot.

`quote_literal` assumes `standard_conforming_strings = on` (the PostgreSQL
default since 9.1), under which doubling a single quote is the complete escape.
"""

import re
from typing import Collection

from sqlmate.backend.utils.constants import (
    SQLMATE_ALLOWED_SCHEMAS,
    SQLMATE_BLOCKED_TABLES,
)


class UnsafeQuery(ValueError):
    """A client-supplied fragment that is not safe to interpolate."""


class NotReadOnly(UnsafeQuery):
    """Generated SQL that would do more than read."""


# Operators the query builder UI can emit. SUBSTRING/PREFIX/SUFFIX are
# pseudo-operators that Constraint rewrites into LIKE.
ALLOWED_OPERATORS = frozenset({
    "=", "!=", "<", "<=", ">", ">=", "LIKE", "SUBSTRING", "PREFIX", "SUFFIX",
})

ALLOWED_AGGREGATES = frozenset({"SUM", "COUNT", "AVG", "MIN", "MAX"})

ALLOWED_SORTS = frozenset({"ASC", "DESC"})

# SQLMate's own schema and the databases' system ones, whatever the allowlist says.
# PostgreSQL's (pg_catalog, pg_toast) are caught by their reserved pg_ prefix.
_PRIVATE_SCHEMAS = frozenset({"sqlmate", "information_schema", "mysql", "performance_schema", "sys"})

# The prefix of every saved table; see utils/user_tables.py.
SAVED_TABLE_PREFIX = "u_"

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Explicit [0-9], not \d: Python's \d also matches Unicode decimal digits
# such as "\u0661\u0662\u0663", which Postgres rejects as a syntax error.
_NUMERIC = re.compile(r"-?[0-9]+(\.[0-9]+)?")

# Backstop only. This is a keyword scan over generated SQL: it does not list
# COPY (which reaches TO PROGRAM on a superuser connection) and cannot see past
# string concatenation. The controls that bound a query are the validation in
# this module, the public API proxy's rate limit, the private-only Railway
# network boundary, and above all the least-privilege database role SQLMate
# connects as.
_WRITE_PATTERN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|REPLACE|MERGE|GRANT|REVOKE)\b",
    re.IGNORECASE,
)

DEFAULT_LIMIT = 1000
MAX_LIMIT = 10_000


def assert_identifier(name: str, what: str = "identifier") -> str:
    """A bare SQL identifier: letters, digits and underscores, not starting with a digit."""
    if not isinstance(name, str) or not _IDENTIFIER.fullmatch(name):
        raise UnsafeQuery(f"Invalid {what}: {name!r}")
    return name


def assert_table(table_name: str, saved_tables: Collection[str] = ()) -> str:
    """A table this request may name.

    That is a `schema.table` in an exposed schema, or one of `saved_tables`: the
    caller's own saved tables, which the router has looked up for the signed-in
    user. An unqualified name is otherwise a table of the public schema, so it is
    refused unless that schema is exposed.
    """
    if not isinstance(table_name, str) or not table_name:
        raise UnsafeQuery("Missing table name")
    if table_name in saved_tables:
        return table_name

    parts = table_name.split(".")
    if len(parts) > 2:
        raise UnsafeQuery(f"Invalid table name: {table_name!r}")
    bare = assert_identifier(parts[-1], "table name")
    schema = assert_identifier(parts[0], "schema name") if len(parts) == 2 else "public"

    # An unquoted name means the same table in any case.
    blocked = {name.lower() for name in SQLMATE_BLOCKED_TABLES}
    if bare.lower() in blocked or table_name.lower() in blocked:
        raise UnsafeQuery(f"Table is not available: {table_name}")
    if len(parts) == 1 and bare.lower().startswith(("pg_", SAVED_TABLE_PREFIX)):
        raise UnsafeQuery(f"Table is not available: {table_name}")

    if schema.lower() in _PRIVATE_SCHEMAS or schema.lower().startswith("pg_"):
        raise UnsafeQuery(f"Schema is not available: {schema}")
    if SQLMATE_ALLOWED_SCHEMAS and schema not in SQLMATE_ALLOWED_SCHEMAS:
        raise UnsafeQuery(f"Schema is not available: {schema}")

    return table_name


def assert_aggregate(function: object) -> str:
    """One of the aggregates the query builder UI can emit, in capitals."""
    candidate = str(function or "").strip().upper()
    if candidate not in ALLOWED_AGGREGATES:
        raise UnsafeQuery(f"Invalid aggregate: {function!r}")
    return candidate


def assert_operator(operator: str) -> str:
    if operator not in ALLOWED_OPERATORS:
        raise UnsafeQuery(f"Invalid operator: {operator!r}")
    return operator


def sort_direction(value: object) -> str:
    """Normalise a sort direction, defaulting to ASC rather than trusting the input."""
    candidate = str(value or "").strip().upper()
    if candidate not in ALLOWED_SORTS:
        raise UnsafeQuery(f"Invalid sort direction: {value!r}")
    return candidate


def safe_limit(value: object, default: int = DEFAULT_LIMIT, maximum: int = MAX_LIMIT) -> int:
    """Coerce LIMIT to a bounded positive integer.

    This was interpolated raw, so a string reached the statement verbatim. The
    cap also keeps a single request from pulling the whole database into memory.
    """
    if value is None:
        return default
    try:
        limit = int(value)
    except (TypeError, ValueError):
        raise UnsafeQuery(f"Invalid limit: {value!r}")
    if limit < 1:
        raise UnsafeQuery(f"Invalid limit: {value!r}")
    return min(limit, maximum)


def quote_literal(value: object) -> str:
    """Quote a string literal for interpolation. See the module docstring's caveat."""
    text = str(value)
    if "\x00" in text:
        raise UnsafeQuery("Null byte in comparison value")
    return "'" + text.replace("'", "''") + "'"


def safe_numeric(value: object) -> str:
    """A numeric literal safe to interpolate.

    Stricter than `str.isnumeric()`, which accepts non-ASCII digit forms such as
    "\u0661\u0662\u0663" -- those pass the check and then fail as a syntax
    error in Postgres. Also permits the leading sign and decimal point that
    `isnumeric()` rejects, so negative and fractional stats work.
    """
    text = str(value).strip()
    if not _NUMERIC.fullmatch(text):
        raise UnsafeQuery(f"Invalid numeric value: {value!r}")
    return text


def assert_read_only(sql: str) -> str:
    """Refuse generated SQL that holds a write keyword."""
    match = _WRITE_PATTERN.search(sql)
    if match:
        raise NotReadOnly(f"Query rejected: '{match.group()}' statements are not allowed")
    return sql
