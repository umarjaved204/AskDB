"""Database tests: read-only connection and schema extraction."""
import sqlite3
from contextlib import closing

import pytest

from askdb.config import HIDDEN_COLUMNS
from askdb.db import connect, get_foreign_keys, get_schema


@pytest.fixture
def conn():
    with closing(connect()) as c:
        yield c


@pytest.mark.parametrize("sql", [
    "DELETE FROM Customer",
    "UPDATE Artist SET Name = 'x'",
    "INSERT INTO Genre VALUES (999, 'x')",
    "DROP TABLE Invoice",
    "CREATE TABLE hacked (id INTEGER)",
])
def test_writes_fail(conn, sql):
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute(sql)


def test_schema_has_all_tables_and_types(conn):
    schema = get_schema(conn)
    assert set(schema) == {
        "Album", "Artist", "Customer", "Employee", "Genre", "Invoice",
        "InvoiceLine", "MediaType", "Playlist", "PlaylistTrack", "Track",
    }
    assert schema["Artist"] == {"ArtistId": "INTEGER", "Name": "NVARCHAR(120)"}


def test_schema_leaves_out_exactly_the_hidden_columns(conn):
    real = {r[0] for r in conn.execute(
        "SELECT c.name FROM sqlite_master m, pragma_table_info(m.name) c WHERE m.type = 'table'"
    )}
    shown = {column for columns in get_schema(conn).values() for column in columns}
    assert HIDDEN_COLUMNS <= real  # catches typos in the hidden list
    assert shown == real - HIDDEN_COLUMNS


def test_foreign_keys(conn):
    keys = get_foreign_keys(conn)
    assert len(keys) == 11
    assert ("Customer", "SupportRepId", "Employee", "EmployeeId") in keys
