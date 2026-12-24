"""Schema extraction."""
from sqlalchemy import Connection, inspect

from askdb.config import HIDDEN_COLUMNS, SAMPLE_COLUMNS
from askdb.db import run_sql


def get_schema(conn: Connection, include_hidden: bool = False) -> dict[str, dict[str, str]]:
    """Return {table: {column: type}}. Hidden columns are for the guardrails only, never for the prompt."""
    inspector = inspect(conn)
    return {
        table: {
            column["name"]: str(column["type"])
            for column in inspector.get_columns(table)
            if include_hidden or column["name"] not in HIDDEN_COLUMNS
        }
        for table in sorted(inspector.get_table_names())
    }


def get_foreign_keys(conn: Connection) -> list[tuple[str, str, str, str]]:
    """Return (table, column, referenced table, referenced column) for each key."""
    inspector = inspect(conn)
    return [
        (table, column, key["referred_table"], referred)
        for table in sorted(inspector.get_table_names())
        for key in inspector.get_foreign_keys(table)
        for column, referred in zip(key["constrained_columns"], key["referred_columns"])
    ]


def get_primary_keys(conn: Connection) -> dict[str, set[str]]:
    """Return {table: key columns}. Foreign keys point to these, so a join on them finds at most one row."""
    keys = inspect(conn).get_multi_pk_constraint()
    return {table: set(key["constrained_columns"]) for (_, table), key in keys.items()}


def get_sample_values(conn: Connection) -> dict[str, list[str]]:
    """Return {"table.column": every distinct value} for the columns in SAMPLE_COLUMNS."""
    return {
        f"{table}.{column}": list(run_sql(
            conn, f"SELECT DISTINCT {column} FROM {table} WHERE {column} IS NOT NULL ORDER BY 1"
        ).scalars())
        for table, column in SAMPLE_COLUMNS
    }
