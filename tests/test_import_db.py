"""The database for imported files: separate roles, and Chinook stays out of reach. The database tests need both
import passwords in .env and the roles from db/init/03_imported.sql."""
import json
import os

import psycopg
import pytest
from dotenv import dotenv_values

from add_import_passwords import NAMES, add_passwords
from askdb import pipeline
from askdb.config import DB_HOST, DB_NAME, DB_PORT, IMPORT_DB_NAME
from askdb.db import connect, run_sql
from askdb.generate import SQLReply
from askdb.guardrails import audit

PASSWORDS = {
    "askdb_readonly": "READONLY_DB_PASSWORD",
    "askdb_import_writer": "IMPORT_WRITER_DB_PASSWORD",
    "askdb_import_readonly": "IMPORT_READONLY_DB_PASSWORD",
}
needs_import = pytest.mark.skipif(not all(os.getenv(name) for name in NAMES), reason="CSV import is not set up")


def log_in(user, database):
    return psycopg.connect(host=DB_HOST, port=DB_PORT, user=user, password=os.getenv(PASSWORDS[user]),
                           dbname=database, connect_timeout=5, autocommit=True)


@pytest.fixture
def table():
    """A small table in a schema of its own, so that a real import is not touched."""
    with log_in("askdb_import_writer", IMPORT_DB_NAME) as conn:
        conn.execute("DROP SCHEMA IF EXISTS askdb_test CASCADE")
        conn.execute("CREATE SCHEMA askdb_test")
        try:
            conn.execute("CREATE TABLE askdb_test.item AS SELECT 1 AS id")
            yield "askdb_test.item"
        finally:
            conn.execute("DROP SCHEMA askdb_test CASCADE")


@needs_import
@pytest.mark.parametrize("user, database", [
    ("askdb_import_writer", DB_NAME), ("askdb_import_readonly", DB_NAME), ("askdb_readonly", IMPORT_DB_NAME),
    *((user, database) for user in PASSWORDS for database in ("postgres", "template1")),
])
def test_each_role_reaches_only_its_own_database(user, database):
    with pytest.raises(psycopg.OperationalError, match="permission denied for database"):
        log_in(user, database)


@needs_import
def test_the_import_reader_reads_what_the_writer_made(table):
    with connect(IMPORT_DB_NAME) as conn:
        assert run_sql(conn, f"SELECT id FROM {table}").scalar_one() == 1
        assert run_sql(conn, "SHOW transaction_read_only").scalar_one() == "on"


@needs_import
@pytest.mark.parametrize("sql", [
    "INSERT INTO {} VALUES (2)", "UPDATE {} SET id = 2", "DELETE FROM {}", "TRUNCATE {}", "DROP TABLE {}",
    "CREATE TABLE public.hacked (id INTEGER)", "CREATE TABLE askdb_test.hacked (id INTEGER)",
    "CREATE TEMP TABLE hacked (id INTEGER)", "CREATE SCHEMA hacked",
])
def test_the_import_reader_cannot_write_even_outside_read_only_mode(table, sql):
    with log_in("askdb_import_readonly", IMPORT_DB_NAME) as conn:
        conn.execute("SET default_transaction_read_only = off")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(sql.format(table))


@needs_import
def test_the_pipeline_asks_the_chosen_database_and_logs_no_rows_of_an_import(monkeypatch):
    monkeypatch.setattr(pipeline, "generate_sql", lambda *args: SQLReply(
        answerable=True, interpretations=[], sql="SELECT CURRENT_CATALOG AS name", explanation="Why", confidence=0.9,
        tables=[], columns=[]))
    monkeypatch.setattr(pipeline, "get_sample_values", lambda conn: {})
    # Without any table there is no import to ask about.
    monkeypatch.setattr(pipeline, "get_schema", lambda conn, include_hidden=False: {"item": {"id": "BIGINT"}})
    for database in (DB_NAME, IMPORT_DB_NAME):
        result = pipeline.answer("Which database?", "session", database)
        assert result.data["name"].tolist() == [database]
        assert pipeline.run_edited("Which?", "SELECT CURRENT_CATALOG AS name", database).data["name"][0] == database
    entries = [json.loads(line) for line in audit.AUDIT_LOG.read_text(encoding="utf-8").splitlines()]
    assert ["result" in entry for entry in entries] == [True, False, False, False]


def test_passwords_are_added_once_and_nothing_else_changes(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(f"# a note\nGROQ_API_KEY=a$b c\n{NAMES[0]}=\nLLM_CACHE=1", encoding="utf-8")
    assert add_passwords(env_file) == list(NAMES)
    values = dotenv_values(env_file, interpolate=False)
    assert len({values[name] for name in NAMES}) == 2 and all(len(values[name]) > 40 for name in NAMES)
    assert (values["GROQ_API_KEY"], values["LLM_CACHE"]) == ("a$b c", "1")
    before = env_file.read_bytes()
    assert b"# a note" in before
    assert add_passwords(env_file) == [] and env_file.read_bytes() == before


def test_a_password_that_is_already_there_stays(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(f"{NAMES[1]}=mine\n", encoding="utf-8")
    assert add_passwords(env_file) == [NAMES[0]]
    assert dotenv_values(env_file)[NAMES[1]] == "mine"
