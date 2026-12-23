"""Read-only SQLite connection and schema extraction."""
import sqlite3

from askdb.config import DB_PATH, HIDDEN_COLUMNS


def connect() -> sqlite3.Connection:
    """Open the database read-only. The caller closes it."""
    return sqlite3.connect(f"{DB_PATH.as_uri()}?mode=ro", uri=True)


def get_schema(conn: sqlite3.Connection) -> dict[str, dict[str, str]]:
    """Return {table: {column: type}} without hidden columns."""
    rows = conn.execute(
        "SELECT m.name, c.name, c.type FROM sqlite_master m, pragma_table_info(m.name) c "
        "WHERE m.type = 'table' AND m.name NOT LIKE 'sqlite_%' ORDER BY m.name, c.cid"
    )
    schema: dict[str, dict[str, str]] = {}
    for table, column, type_ in rows:
        if column not in HIDDEN_COLUMNS:
            schema.setdefault(table, {})[column] = type_
    return schema


def get_foreign_keys(conn: sqlite3.Connection) -> list[tuple[str, str, str, str]]:
    """Return (table, column, referenced table, referenced column) for each key."""
    return conn.execute(
        'SELECT m.name, f."from", f."table", f."to" '
        "FROM sqlite_master m, pragma_foreign_key_list(m.name) f "
        "WHERE m.type = 'table' ORDER BY m.name, f.id"
    ).fetchall()
