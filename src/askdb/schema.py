"""Schema extraction."""
from sqlalchemy import Connection, inspect

from askdb.config import HIDDEN_COLUMNS


def get_schema(conn: Connection) -> dict[str, dict[str, str]]:
    """Return {table: {column: type}} without hidden columns."""
    inspector = inspect(conn)
    return {
        table: {
            column["name"]: str(column["type"])
            for column in inspector.get_columns(table)
            if column["name"] not in HIDDEN_COLUMNS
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
