"""Database tests: read-only role and schema extraction. They need the database running."""
import json
from pathlib import Path

import pytest
from sqlalchemy.exc import DBAPIError

from askdb.config import HIDDEN_COLUMNS
from askdb.db import connect, run_sql
from askdb.schema import get_foreign_keys, get_schema
from test_guardrails import SCHEMA

PHASE1 = json.loads((Path(__file__).parent / "fixtures" / "phase1_queries.json").read_text(encoding="utf-8"))
WRITES = [
    "DELETE FROM customer",
    "UPDATE artist SET name = 'x'",
    "INSERT INTO genre VALUES (999, 'x')",
    "DROP TABLE invoice",
    "CREATE TABLE hacked (id INTEGER)",
    "CREATE TEMP TABLE hacked (id INTEGER)",
]


@pytest.fixture
def conn():
    with connect() as c:
        yield c


@pytest.mark.parametrize("sql", WRITES)
def test_writes_fail(conn, sql):
    with pytest.raises(DBAPIError, match="read-only transaction|permission denied|must be owner"):
        run_sql(conn, sql)


@pytest.mark.parametrize("sql", WRITES)
def test_role_cannot_write_even_outside_read_only_mode(conn, sql):
    run_sql(conn, "SET TRANSACTION READ WRITE")
    with pytest.raises(DBAPIError, match="permission denied|must be owner"):
        run_sql(conn, sql)


def test_several_statements_fail(conn):
    with pytest.raises(DBAPIError, match="multiple commands"):
        run_sql(conn, "SELECT 1; SELECT 2")


def test_schema_has_all_tables_and_types(conn):
    schema = get_schema(conn)
    assert set(schema) == {
        "album", "artist", "customer", "employee", "genre", "invoice",
        "invoice_line", "media_type", "playlist", "playlist_track", "track",
    }
    assert schema["artist"] == {"artist_id": "INTEGER", "name": "VARCHAR(120)"}


def test_schema_and_role_leave_out_exactly_the_hidden_columns(conn):
    columns = run_sql(conn, """
        SELECT c.relname, a.attname, has_column_privilege(c.oid, a.attnum, 'SELECT')
        FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
        WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
          AND a.attnum > 0 AND NOT a.attisdropped
    """).all()
    assert HIDDEN_COLUMNS <= {column for _, column, _ in columns}  # catches typos in the hidden list
    visible = {(table, column) for table, column, _ in columns if column not in HIDDEN_COLUMNS}
    assert {(table, column) for table, column, readable in columns if readable} == visible
    assert {(table, column) for table, names in get_schema(conn).items() for column in names} == visible


def test_guardrail_schema_has_every_column(conn):
    assert get_schema(conn, include_hidden=True) == SCHEMA


@pytest.mark.parametrize("query", [q for q in PHASE1 if q["expects"] == "rows"], ids=lambda q: q["question"])
def test_phase1_queries_return_the_expected_rows(conn, query):
    rows = [[None if value is None else str(value) for value in row] for row in run_sql(conn, query["sql"])]
    assert rows == query["rows"]


def test_foreign_keys(conn):
    keys = get_foreign_keys(conn)
    assert len(keys) == 11
    assert ("customer", "support_rep_id", "employee", "employee_id") in keys
